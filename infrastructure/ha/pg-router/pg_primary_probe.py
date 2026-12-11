"""
Fail-Closed PostgreSQL Primary Role Probe for HAProxy TCP Routing (HA-FIX-01).

Security & Split-Brain Prevention Rules:
  - Every health check inspects BOTH PostgreSQL nodes concurrently.
  - A node receives HTTP 200 OK ONLY when:
      1. Exactly ONE node in the pair reports `PRIMARY` (`pg_is_in_recovery() = false`).
      2. The target node is that single `PRIMARY`.
      3. The peer node is strictly `STANDBY` or `DOWN` (never `PRIMARY` or `UNKNOWN`).
  - If BOTH nodes report `PRIMARY` (dual-primary split-brain), the probe fails closed
    and returns HTTP 503 on BOTH ports (:8008 and :8009) so HAProxy routes zero writes.
"""

import asyncio
import json
import os
from typing import Dict, Tuple

import asyncpg

PG_USER = os.environ.get("POSTGRES_USER", "aiteacher")
PG_PASSWORD = os.environ.get("POSTGRES_PASSWORD", "")
PG_DB = os.environ.get("POSTGRES_DB", "aiteachercopilot")
PRIMARY_HOST = os.environ.get("POSTGRES_PRIMARY_HOST", "pg-primary")
STANDBY_HOST = os.environ.get("POSTGRES_STANDBY_HOST", "pg-standby")
CONNECT_TIMEOUT_SEC = float(os.environ.get("PG_PROBE_CONNECT_TIMEOUT", "2.0"))
QUERY_TIMEOUT_SEC = float(os.environ.get("PG_PROBE_QUERY_TIMEOUT", "1.5"))

VALID_ROLES = {"PRIMARY", "STANDBY", "DOWN", "UNKNOWN"}


async def check_node_role(host: str) -> str:
    """Return 'PRIMARY', 'STANDBY', 'DOWN', or 'UNKNOWN'."""
    conn = None
    try:
        conn = await asyncio.wait_for(
            asyncpg.connect(
                host=host,
                port=5432,
                user=PG_USER,
                password=PG_PASSWORD,
                database=PG_DB,
            ),
            timeout=CONNECT_TIMEOUT_SEC,
        )
        in_recovery = await asyncio.wait_for(
            conn.fetchval("SELECT pg_is_in_recovery()"),
            timeout=QUERY_TIMEOUT_SEC,
        )
        if in_recovery is False:
            return "PRIMARY"
        if in_recovery is True:
            return "STANDBY"
        return "UNKNOWN"
    except (asyncio.TimeoutError, OSError, asyncpg.PostgresError):
        return "DOWN"
    except Exception:
        return "UNKNOWN"
    finally:
        if conn is not None:
            try:
                await conn.close()
            except Exception:
                pass


def evaluate_routing(target_host: str, roles: Dict[str, str]) -> Tuple[bool, str]:
    """
    Pure fail-closed routing decision across both PostgreSQL nodes.
    Returns (allow_writes_to_target, reason_code).
    """
    if target_host not in roles:
        return False, "TARGET_NOT_IN_CLUSTER"

    normalized = {h: (r if r in VALID_ROLES else "UNKNOWN") for h, r in roles.items()}
    primaries = [h for h, r in normalized.items() if r == "PRIMARY"]
    unknowns = [h for h, r in normalized.items() if r == "UNKNOWN"]

    if len(primaries) > 1:
        return False, "SPLIT_BRAIN_DUAL_PRIMARY"
    if unknowns:
        return False, "AMBIGUOUS_NODE_STATE"
    if len(primaries) == 1 and primaries[0] == target_host:
        return True, "SINGLE_WRITABLE_PRIMARY"
    return False, f"NOT_PRIMARY:{normalized[target_host]}"


async def inspect_cluster_roles(
    primary_host: str = PRIMARY_HOST,
    standby_host: str = STANDBY_HOST,
) -> Dict[str, str]:
    """Inspect both PostgreSQL nodes concurrently."""
    r1, r2 = await asyncio.gather(
        check_node_role(primary_host),
        check_node_role(standby_host),
    )
    return {primary_host: r1, standby_host: r2}


def build_status_payload(roles: Dict[str, str]) -> dict:
    primaries = [h for h, r in roles.items() if r == "PRIMARY"]
    split_brain = len(primaries) > 1
    unknowns = [h for h, r in roles.items() if r not in {"PRIMARY", "STANDBY", "DOWN"}]
    routing_target = primaries[0] if (len(primaries) == 1 and not unknowns) else None
    return {
        "roles": roles,
        "writable_primaries": primaries,
        "split_brain": split_brain,
        "routing_target": routing_target,
    }


def make_handler(target_host: str):
    async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            raw = await asyncio.wait_for(reader.read(1024), timeout=2.0)
            first_line = raw.decode("utf-8", errors="ignore").splitlines()[0] if raw else ""
            path = first_line.split(" ")[1] if len(first_line.split(" ")) >= 2 else "/health"

            roles = await inspect_cluster_roles()

            if path == "/status":
                payload = build_status_payload(roles)
                body = json.dumps(payload).encode("utf-8")
                status_line = (
                    b"HTTP/1.1 503 Service Unavailable\r\n"
                    if payload["split_brain"]
                    else b"HTTP/1.1 200 OK\r\n"
                )
                resp = (
                    status_line
                    + b"Content-Type: application/json\r\n"
                    + f"Content-Length: {len(body)}\r\n".encode()
                    + b"Connection: close\r\n\r\n"
                    + body
                )
            else:
                allowed, reason = evaluate_routing(target_host, roles)
                status_line = (
                    b"HTTP/1.1 200 OK\r\n"
                    if allowed
                    else b"HTTP/1.1 503 Service Unavailable\r\n"
                )
                body = f"{target_host}:{reason}\n".encode("utf-8")
                resp = (
                    status_line
                    + b"Content-Type: text/plain\r\n"
                    + f"Content-Length: {len(body)}\r\n".encode()
                    + b"Connection: close\r\n\r\n"
                    + body
                )
            writer.write(resp)
            await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    return handle_client


async def main():
    srv_primary = await asyncio.start_server(make_handler(PRIMARY_HOST), "0.0.0.0", 8008)
    srv_standby = await asyncio.start_server(make_handler(STANDBY_HOST), "0.0.0.0", 8009)
    print(
        f"[pg-probe] Fail-closed primary probe listening on :8008 ({PRIMARY_HOST}) and :8009 ({STANDBY_HOST})",
        flush=True,
    )
    async with srv_primary, srv_standby:
        await asyncio.gather(srv_primary.serve_forever(), srv_standby.serve_forever())


if __name__ == "__main__":
    asyncio.run(main())
