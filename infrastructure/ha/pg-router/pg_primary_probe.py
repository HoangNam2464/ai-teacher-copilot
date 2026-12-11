"""
Lightweight PostgreSQL Primary Role Probe for HAProxy TCP Routing.
Exposes:
  - Port 8008 -> 200 OK iff `pg-primary` is reachable AND pg_is_in_recovery() is FALSE (RW Primary)
  - Port 8009 -> 200 OK iff `pg-standby` is reachable AND pg_is_in_recovery() is FALSE (RW Primary)
  - GET /status on either port -> JSON role summary of both nodes.
"""

import asyncio
import json
import os
import asyncpg

PG_USER = os.environ.get("POSTGRES_USER", "aiteacher")
PG_PASSWORD = os.environ.get("POSTGRES_PASSWORD", "")
PG_DB = os.environ.get("POSTGRES_DB", "aiteachercopilot")
PRIMARY_HOST = os.environ.get("POSTGRES_PRIMARY_HOST", "pg-primary")
STANDBY_HOST = os.environ.get("POSTGRES_STANDBY_HOST", "pg-standby")


async def check_node_role(host: str) -> str:
    """Return 'PRIMARY', 'STANDBY', or 'DOWN'."""
    try:
        conn = await asyncio.wait_for(
            asyncpg.connect(
                host=host,
                port=5432,
                user=PG_USER,
                password=PG_PASSWORD,
                database=PG_DB,
            ),
            timeout=2.0,
        )
        try:
            in_recovery = await asyncio.wait_for(conn.fetchval("SELECT pg_is_in_recovery()"), timeout=1.5)
            return "STANDBY" if in_recovery else "PRIMARY"
        finally:
            await conn.close()
    except Exception:
        return "DOWN"


def make_handler(target_host: str):
    async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            raw = await asyncio.wait_for(reader.read(1024), timeout=2.0)
            first_line = raw.decode("utf-8", errors="ignore").splitlines()[0] if raw else ""
            path = first_line.split(" ")[1] if len(first_line.split(" ")) >= 2 else "/health"

            if path == "/status":
                roles = {
                    PRIMARY_HOST: await check_node_role(PRIMARY_HOST),
                    STANDBY_HOST: await check_node_role(STANDBY_HOST),
                }
                body = json.dumps(roles).encode("utf-8")
                resp = (
                    b"HTTP/1.1 200 OK\r\n"
                    b"Content-Type: application/json\r\n"
                    + f"Content-Length: {len(body)}\r\n".encode()
                    + b"Connection: close\r\n\r\n"
                    + body
                )
            else:
                role = await check_node_role(target_host)
                status_line = b"HTTP/1.1 200 OK\r\n" if role == "PRIMARY" else b"HTTP/1.1 503 Service Unavailable\r\n"
                body = f"{target_host}:{role}\n".encode("utf-8")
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
    print(f"[pg-probe] Listening on :8008 ({PRIMARY_HOST}) and :8009 ({STANDBY_HOST})", flush=True)
    async with srv_primary, srv_standby:
        await asyncio.gather(srv_primary.serve_forever(), srv_standby.serve_forever())


if __name__ == "__main__":
    asyncio.run(main())
