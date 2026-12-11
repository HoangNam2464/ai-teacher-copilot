"""
QA-036: Production Container Startup, Non-Root Hardening, Resource Limits & Isolated Networking Validator.
Inspects the live 5-container `atc-prod` stack deployed from `infrastructure/docker-compose/docker-compose.prod.yml`.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

EXPECTED_CONTAINERS = [
    "atc-prod-postgres",
    "atc-prod-minio",
    "atc-prod-ai-service",
    "atc-prod-backend",
    "atc-prod-nginx",
]


def docker_inspect(name: str) -> dict:
    res = subprocess.run(["docker", "inspect", name], capture_output=True, text=True, check=True)
    return json.loads(res.stdout)[0]


def docker_exec(name: str, cmd: list[str]) -> tuple[int, str]:
    res = subprocess.run(["docker", "exec", name, *cmd], capture_output=True, text=True)
    return res.returncode, (res.stdout + res.stderr).strip()


def run_qa036() -> dict:
    checks = []

    def record(cid: str, passed: bool, detail: str):
        checks.append({"check_id": cid, "passed": passed, "detail": detail})
        print(f"[{'PASS' if passed else 'FAIL'}] {cid}: {detail}")

    inspected = {}
    for cname in EXPECTED_CONTAINERS:
        info = docker_inspect(cname)
        inspected[cname] = info
        state = info["State"]
        running = state.get("Running", False)
        health = state.get("Health", {}).get("Status", "none")
        record(
            f"PROD-01_running_healthy_{cname}",
            running and health == "healthy",
            f"running={running}, health={health}",
        )

        # Resource limits check (CPU & Memory)
        hc = info["HostConfig"]
        nano_cpus = hc.get("NanoCpus", 0)
        mem_bytes = hc.get("Memory", 0)
        record(
            f"PROD-02_resource_limits_{cname}",
            nano_cpus > 0 and mem_bytes > 0,
            f"cpus={round(nano_cpus / 1e9, 2)}, memory_mb={round(mem_bytes / (1024 * 1024), 1)}",
        )

    # Network perimeter isolation: ONLY atc-prod-nginx may bind host ports
    for internal_c in ("atc-prod-postgres", "atc-prod-minio", "atc-prod-ai-service", "atc-prod-backend"):
        ports = inspected[internal_c]["NetworkSettings"].get("Ports") or {}
        exposed_host_bindings = {k: v for k, v in ports.items() if v}
        record(
            f"PROD-03_no_public_ports_{internal_c}",
            len(exposed_host_bindings) == 0,
            f"host_bindings={exposed_host_bindings}",
        )

    nginx_ports = inspected["atc-prod-nginx"]["NetworkSettings"].get("Ports") or {}
    has_80 = bool(nginx_ports.get("80/tcp"))
    has_443 = bool(nginx_ports.get("443/tcp"))
    record(
        "PROD-04_nginx_exposes_80_443_only",
        has_80 and has_443 and set(k for k, v in nginx_ports.items() if v) == {"80/tcp", "443/tcp"},
        f"nginx_host_ports={[k for k, v in nginx_ports.items() if v]}",
    )

    # Non-root UID verification & absence of build compilers [OPS-007]
    for app_c, expected_non_root in (("atc-prod-backend", True), ("atc-prod-ai-service", True), ("atc-prod-nginx", True)):
        rc, uid_out = docker_exec(app_c, ["id", "-u"])
        uid_val = int(uid_out.strip()) if rc == 0 and uid_out.strip().isdigit() else 0
        record(
            f"PROD-05_non_root_uid_{app_c}",
            uid_val > 0,
            f"uid={uid_val}",
        )

    rc_mvn, _ = docker_exec("atc-prod-backend", ["sh", "-c", "command -v mvn"])
    rc_gcc, _ = docker_exec("atc-prod-ai-service", ["sh", "-c", "command -v gcc"])
    record(
        "PROD-06_no_build_tools_in_runtime",
        rc_mvn != 0 and rc_gcc != 0,
        f"backend_has_mvn={rc_mvn == 0}, ai_service_has_gcc={rc_gcc == 0}",
    )

    # Shared isolated network & inter-service DNS communication
    for cname in EXPECTED_CONTAINERS:
        nets = list((inspected[cname]["NetworkSettings"].get("Networks") or {}).keys())
        record(
            f"PROD-07_network_membership_{cname}",
            "atc-prod-network" in nets,
            f"networks={nets}",
        )

    # Nginx -> Backend over service name `backend:8080`
    rc_nb, out_nb = docker_exec("atc-prod-nginx", ["wget", "-qO-", "http://backend:8080/api/actuator/health"])
    record(
        "PROD-08_dns_nginx_to_backend",
        rc_nb == 0 and '"UP"' in out_nb,
        f"rc={rc_nb}, body={out_nb[:80]}",
    )

    # AI Service -> Postgres & MinIO over service names `postgres:5432` and `minio:9000`
    rc_ap, out_ap = docker_exec(
        "atc-prod-ai-service",
        [
            "python",
            "-c",
            "import socket, urllib.request; "
            "s=socket.create_connection(('postgres', 5432), 3); s.close(); "
            "r=urllib.request.urlopen('http://minio:9000/minio/health/live', timeout=3); "
            "print('OK', r.status)",
        ],
    )
    record(
        "PROD-09_dns_ai_to_postgres_and_minio",
        rc_ap == 0 and "OK 200" in out_ap,
        f"rc={rc_ap}, out={out_ap}",
    )

    all_passed = all(c["passed"] for c in checks)
    return {"total_checks": len(checks), "all_passed": all_passed, "checks": checks}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, help="Optional JSON output path")
    args = parser.parse_args()
    report = run_qa036()
    if args.evidence:
        args.evidence.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\n=== QA-036 SUMMARY ===")
    print(json.dumps({"total_checks": report["total_checks"], "all_passed": report["all_passed"]}, indent=2))
    sys.exit(0 if report["all_passed"] else 1)
