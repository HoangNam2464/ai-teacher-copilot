"""
HA Failover & Replication Verification Suite for AI Teacher Copilot.
Tests the live Docker HA stack (`https://localhost:20443`) with zero mocks:
  1. Active-Active Load Balancing across web-1/web-2 and backend-1/backend-2.
  2. PostgreSQL 16 + pgvector Streaming Replication health & lag check.
  3. Web/App Node 1 shutdown failover (traffic served by Node 2, zero data loss/duplicates).
  4. Web/App Node 2 shutdown failover (traffic served by Node 1, zero data loss/duplicates).
  5. Controlled PostgreSQL Primary failover -> Standby promotion via HAProxy pg-router,
     verifying pre-failover data & pgvector embeddings survive and post-failover writes succeed.
"""

import argparse
import io
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

HTTPS_BASE = os.environ.get("ATC_HA_HTTPS_BASE", "https://localhost:20443").rstrip("/")
API_BASE = f"{HTTPS_BASE}/api"
PG_USER = os.environ.get("POSTGRES_USER", "aiteacher")
PG_DB = os.environ.get("POSTGRES_DB", "aiteachercopilot")


def run_cmd(cmd: list[str], check: bool = True) -> str:
    res = subprocess.run(cmd, check=check, capture_output=True, text=True)
    return res.stdout.strip()


def psql_query(container: str, sql: str) -> str:
    return run_cmd(["docker", "exec", container, "psql", "-v", "ON_ERROR_STOP=1", "-U", PG_USER, "-d", PG_DB, "-tAc", sql])


def wait_container_healthy(container: str, timeout_s: int = 90):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        status = run_cmd(["docker", "inspect", "-f", "{{.State.Health.Status}}", container], check=False)
        if status == "healthy":
            return
        time.sleep(2)
    raise RuntimeError(f"Container {container} did not become healthy within {timeout_s}s")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, help="Path to write JSON evidence report")
    parser.add_argument("--skip-db-failover", action="store_true", help="Skip destructive primary stop/promote step")
    args = parser.parse_args()

    results = []

    def record(test_id: str, name: str, passed: bool, details: dict):
        results.append({"id": test_id, "name": name, "passed": passed, "details": details})
        print(f"[{'PASS' if passed else 'FAIL'}] {test_id} {name}: {json.dumps(details, ensure_ascii=False)}")

    # 1. Verify Active-Active Load Balancing (2 Web + 2 App Servers)
    web_nodes = set()
    app_upstreams = set()
    for _ in range(8):
        rw = requests.get(f"{HTTPS_BASE}/", verify=False, timeout=10)
        if rw.status_code == 200 and rw.headers.get("X-Web-Node"):
            web_nodes.add(rw.headers["X-Web-Node"])
        ra = requests.get(f"{API_BASE}/actuator/health", verify=False, timeout=10)
        if ra.status_code == 200 and ra.headers.get("X-LB-Upstream"):
            app_upstreams.add(ra.headers["X-LB-Upstream"])
    record(
        "HA-01",
        "Active-Active Load Balancing (2 Web + 2 App Servers)",
        len(web_nodes) == 2 and len(app_upstreams) >= 2,
        {"web_nodes_seen": sorted(web_nodes), "app_upstreams_seen": sorted(app_upstreams)},
    )

    # 2. Verify PostgreSQL Streaming Replication & Lag
    repl_row = psql_query(
        "atc-ha-pg-primary",
        "SELECT state || '|' || COALESCE(sync_state,'async') || '|' || COALESCE(pg_wal_lsn_diff(pg_current_wal_lsn(), replay_lsn)::text,'0') FROM pg_stat_replication LIMIT 1;",
    )
    standby_recovery = psql_query("atc-ha-pg-standby", "SELECT pg_is_in_recovery();")
    parts = repl_row.split("|") if repl_row else []
    repl_state = parts[0] if len(parts) > 0 else ""
    lag_bytes = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else -1
    record(
        "HA-02",
        "PostgreSQL 16 Streaming Replication Active & Low Lag",
        repl_state == "streaming" and standby_recovery == "t" and 0 <= lag_bytes < 10_485_760,
        {"replication_state": repl_state, "standby_in_recovery": standby_recovery, "lag_bytes": lag_bytes},
    )

    # Setup authenticated user + workspace + uploaded document (shared DB + MinIO + pgvector)
    suffix = uuid.uuid4().hex[:8]
    email = f"ha.teacher.{suffix}@aiteacher.edu.vn"
    password = "HaVerify!2026"
    r_reg = requests.post(
        f"{API_BASE}/auth/register",
        json={"email": email, "password": password, "fullName": "Co HA Test", "schoolName": "THCS HA", "subject": "Toan hoc"},
        verify=False,
        timeout=15,
    )
    psql_query("atc-ha-pg-primary", f"UPDATE users SET is_active = true WHERE email = '{email}';")
    r_login = requests.post(f"{API_BASE}/auth/login", json={"email": email, "password": password}, verify=False, timeout=15)
    token = (r_login.json().get("data") or r_login.json()).get("token")
    headers = {"Authorization": f"Bearer {token}"}

    r_ws1 = requests.post(
        f"{API_BASE}/workspaces",
        headers=headers,
        json={"name": f"HA Baseline Workspace {suffix}", "description": "Pre-failover data", "subject": "Toan hoc", "gradeLevel": "Lop 8"},
        verify=False,
        timeout=15,
    )
    ws1_id = (r_ws1.json().get("data") or r_ws1.json())["id"]

    doc_bytes = (
        "CHUONG III: DINH LY PYTAGO (HA TEST)\n"
        "Trong tam giac vuong ABC vuong tai A, BC^2 = AB^2 + AC^2. Bo ba Pytago 3-4-5.\n"
    ).encode("utf-8")
    r_up = requests.post(
        f"{API_BASE}/workspaces/{ws1_id}/documents",
        headers=headers,
        files={"file": ("HA_Pytago.txt", io.BytesIO(doc_bytes), "text/plain")},
        data={"subject": "Toan hoc", "gradeLevel": "Lop 8", "topic": "Dinh ly Pytago"},
        verify=False,
        timeout=30,
    )
    doc_id = (r_up.json().get("data") or r_up.json())["id"]
    doc_status = "PENDING"
    for _ in range(30):
        rd = requests.get(f"{API_BASE}/workspaces/{ws1_id}/documents", headers=headers, verify=False, timeout=10)
        for item in rd.json().get("data", []):
            if item["id"] == doc_id:
                doc_status = item.get("processingStatus")
        if doc_status in ("READY", "FAILED"):
            break
        time.sleep(1.5)

    # Confirm pgvector chunk replicated to pg-standby
    time.sleep(1)
    standby_chunks = int(psql_query("atc-ha-pg-standby", f"SELECT count(*) FROM document_chunks WHERE document_id = '{doc_id}';") or "0")
    record(
        "HA-03",
        "Shared MinIO + pgvector Chunk Replicated to Standby",
        r_reg.status_code in (200, 201) and r_login.status_code == 200 and doc_status == "READY" and standby_chunks >= 1,
        {"ws_id": ws1_id, "doc_id": doc_id, "doc_status": doc_status, "standby_chunk_count": standby_chunks},
    )

    # 4. Stop Web Server 1 + App Server 1 -> Verify seamless failover to Node 2
    run_cmd(["docker", "stop", "atc-ha-web-1", "atc-ha-backend-1"])
    try:
        rw_n2 = requests.get(f"{HTTPS_BASE}/", verify=False, timeout=15)
        r_ws_list_n2 = requests.get(f"{API_BASE}/workspaces", headers=headers, verify=False, timeout=15)
        r_ws2 = requests.post(
            f"{API_BASE}/workspaces",
            headers=headers,
            json={"name": f"HA Node1-Down Workspace {suffix}", "description": "Created via node 2", "subject": "Toan hoc", "gradeLevel": "Lop 8"},
            verify=False,
            timeout=15,
        )
        ws_ids_n2 = [w["id"] for w in (r_ws_list_n2.json().get("data") or [])]
        record(
            "HA-04",
            "Web/App Server 1 Outage -> Automatic Failover to Node 2",
            rw_n2.status_code == 200 and rw_n2.headers.get("X-Web-Node") == "web-2" and r_ws_list_n2.status_code == 200 and ws1_id in ws_ids_n2 and r_ws2.status_code in (200, 201),
            {"web_node": rw_n2.headers.get("X-Web-Node"), "list_http": r_ws_list_n2.status_code, "write_http": r_ws2.status_code},
        )
    finally:
        run_cmd(["docker", "start", "atc-ha-web-1", "atc-ha-backend-1"])
        wait_container_healthy("atc-ha-web-1")
        wait_container_healthy("atc-ha-backend-1")

    # 5. Stop Web Server 2 + App Server 2 -> Verify seamless failover to Node 1
    run_cmd(["docker", "stop", "atc-ha-web-2", "atc-ha-backend-2"])
    try:
        rw_n1 = requests.get(f"{HTTPS_BASE}/", verify=False, timeout=15)
        r_ws_list_n1 = requests.get(f"{API_BASE}/workspaces", headers=headers, verify=False, timeout=15)
        r_ws3 = requests.post(
            f"{API_BASE}/workspaces",
            headers=headers,
            json={"name": f"HA Node2-Down Workspace {suffix}", "description": "Created via node 1", "subject": "Toan hoc", "gradeLevel": "Lop 8"},
            verify=False,
            timeout=15,
        )
        all_ws_after_n2 = requests.get(f"{API_BASE}/workspaces", headers=headers, verify=False, timeout=15).json().get("data") or []
        names = [w["name"] for w in all_ws_after_n2]
        no_dups = len(names) == len(set(names))
        record(
            "HA-05",
            "Web/App Server 2 Outage -> Automatic Failover to Node 1 (Zero Loss/Duplicates)",
            rw_n1.status_code == 200 and rw_n1.headers.get("X-Web-Node") == "web-1" and r_ws_list_n1.status_code == 200 and r_ws3.status_code in (200, 201) and len(all_ws_after_n2) == 3 and no_dups,
            {"web_node": rw_n1.headers.get("X-Web-Node"), "workspace_count": len(all_ws_after_n2), "no_duplicates": no_dups},
        )
    finally:
        run_cmd(["docker", "start", "atc-ha-web-2", "atc-ha-backend-2"])
        wait_container_healthy("atc-ha-web-2")
        wait_container_healthy("atc-ha-backend-2")

    # 6. Controlled PostgreSQL Primary Failover -> Standby Promotion
    if not args.skip_db_failover:
        t0 = time.perf_counter()
        run_cmd(["docker", "stop", "atc-ha-pg-primary"])
        psql_query("atc-ha-pg-standby", "SELECT pg_promote(true, 60);")

        # Wait for pg-router to route writes to promoted pg-standby
        failover_ok = False
        post_ws_id = None
        for _ in range(15):
            r_post = requests.post(
                f"{API_BASE}/workspaces",
                headers=headers,
                json={"name": f"HA Post-DB-Failover Workspace {suffix}", "description": "Written to promoted standby", "subject": "Toan hoc", "gradeLevel": "Lop 8"},
                verify=False,
                timeout=15,
            )
            if r_post.status_code in (200, 201):
                post_ws_id = (r_post.json().get("data") or r_post.json()).get("id")
                failover_ok = True
                break
            time.sleep(2)

        failover_sec = round(time.perf_counter() - t0, 2)
        post_list = requests.get(f"{API_BASE}/workspaces", headers=headers, verify=False, timeout=15).json().get("data") or []
        post_chunks = int(psql_query("atc-ha-pg-standby", f"SELECT count(*) FROM document_chunks WHERE document_id = '{doc_id}';") or "0")
        standby_is_primary = psql_query("atc-ha-pg-standby", "SELECT pg_is_in_recovery();") == "f"
        record(
            "HA-06",
            "PostgreSQL Primary Outage -> Fenced Standby Promotion & Data Integrity",
            failover_ok and standby_is_primary and len(post_list) == 4 and post_chunks >= 1,
            {
                "failover_seconds": failover_sec,
                "standby_now_primary": standby_is_primary,
                "workspaces_preserved_plus_new": len(post_list),
                "post_failover_ws_id": post_ws_id,
                "pgvector_chunks_preserved": post_chunks,
            },
        )

    all_passed = all(r["passed"] for r in results)
    summary = {"gateway": HTTPS_BASE, "total_checks": len(results), "all_passed": all_passed, "results": results}
    if args.evidence:
        args.evidence.parent.mkdir(parents=True, exist_ok=True)
        args.evidence.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\n=== HA FAILOVER SUMMARY ===")
    print(json.dumps({"total_checks": len(results), "all_passed": all_passed}, indent=2))
    return 0 if all_passed else 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main())
