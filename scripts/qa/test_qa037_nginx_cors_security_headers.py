"""
QA-037: Nginx Reverse Proxy, HTTPS/TLS, SPA Routing, OpenAPI Routing, CORS Preflight & Grade-A Security Headers Audit.
Tests live `atc-prod-nginx` on http://localhost:80 and https://localhost:443.
"""

import argparse
import json
import socket
import ssl
import sys
from pathlib import Path

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

HTTP_BASE = "http://localhost"
HTTPS_BASE = "https://localhost"

REQUIRED_SECURITY_HEADERS = [
    "Strict-Transport-Security",
    "X-Content-Type-Options",
    "X-Frame-Options",
    "Referrer-Policy",
    "Permissions-Policy",
    "Content-Security-Policy",
]


def run_qa037(openapi_out: Path | None = None) -> dict:
    checks = []

    def record(cid: str, passed: bool, detail: str):
        checks.append({"check_id": cid, "passed": passed, "detail": detail})
        print(f"[{'PASS' if passed else 'FAIL'}] {cid}: {detail}")

    # 1. HTTP -> HTTPS 301 Redirect
    r_http = requests.get(f"{HTTP_BASE}/", allow_redirects=False, timeout=10)
    loc = r_http.headers.get("Location", "")
    record(
        "NGX-01_http_to_https_redirect",
        r_http.status_code == 301 and loc.startswith("https://"),
        f"status={r_http.status_code}, Location={loc}",
    )

    # 2. TLS 1.2 / 1.3 Handshake Inspection
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with socket.create_connection(("localhost", 443), timeout=10) as sock:
        with ctx.wrap_socket(sock, server_hostname="localhost") as ssock:
            tls_ver = ssock.version()
            cipher = ssock.cipher()[0]
    record(
        "NGX-02_tls_protocol_strength",
        tls_ver in ("TLSv1.2", "TLSv1.3"),
        f"protocol={tls_ver}, cipher={cipher}",
    )

    # 3. SPA Root & Deep-Link Routing (/dashboard/lesson-planner, /dashboard/quiz-generator)
    for idx, route in enumerate(("/", "/dashboard/lesson-planner", "/dashboard/quiz-generator"), start=1):
        r_spa = requests.get(f"{HTTPS_BASE}{route}", verify=False, timeout=10)
        is_spa_html = r_spa.status_code == 200 and '<div id="root">' in r_spa.text
        record(
            f"NGX-03_{idx}_spa_routing_{route.strip('/') or 'root'}",
            is_spa_html,
            f"status={r_spa.status_code}, has_root_div={'<div id=\"root\">' in r_spa.text}",
        )

    # 4. Reverse Proxy /api/* -> Spring Boot Actuator & OpenAPI 3.0 / Swagger UI [BE-037]
    r_act = requests.get(f"{HTTPS_BASE}/api/actuator/health", verify=False, timeout=10)
    record(
        "NGX-04_api_proxy_health",
        r_act.status_code == 200 and r_act.json().get("status") == "UP",
        f"status={r_act.status_code}, body={r_act.text[:80]}",
    )

    r_oas = requests.get(f"{HTTPS_BASE}/api/v3/api-docs", verify=False, timeout=15)
    oas_ok = False
    path_count = 0
    if r_oas.status_code == 200:
        oas_json = r_oas.json()
        path_count = len(oas_json.get("paths", {}))
        oas_ok = oas_json.get("openapi", "").startswith("3.") and path_count >= 25
        if openapi_out:
            openapi_out.write_text(json.dumps(oas_json, indent=2, ensure_ascii=False), encoding="utf-8")
    record(
        "NGX-05_openapi_spec_via_nginx",
        oas_ok,
        f"status={r_oas.status_code}, documented_paths={path_count}",
    )

    r_swg = requests.get(f"{HTTPS_BASE}/api/swagger-ui/index.html", verify=False, timeout=10)
    record(
        "NGX-06_swagger_ui_via_nginx",
        r_swg.status_code == 200 and "Swagger UI" in r_swg.text,
        f"status={r_swg.status_code}",
    )

    # 5. CORS Preflight Policies (Allowed vs Disallowed Origin)
    r_cors_ok = requests.options(
        f"{HTTPS_BASE}/api/auth/login",
        headers={
            "Origin": "https://localhost",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type,Authorization",
        },
        verify=False,
        timeout=10,
    )
    acao_ok = r_cors_ok.headers.get("Access-Control-Allow-Origin", "")
    record(
        "NGX-07_cors_allowed_origin",
        r_cors_ok.status_code == 200 and acao_ok == "https://localhost",
        f"status={r_cors_ok.status_code}, ACAO={acao_ok}",
    )

    r_cors_bad = requests.options(
        f"{HTTPS_BASE}/api/auth/login",
        headers={
            "Origin": "https://evil-attacker.example.com",
            "Access-Control-Request-Method": "POST",
        },
        verify=False,
        timeout=10,
    )
    acao_bad = r_cors_bad.headers.get("Access-Control-Allow-Origin", "")
    record(
        "NGX-08_cors_blocks_untrusted_origin",
        r_cors_bad.status_code == 403 or not acao_bad,
        f"status={r_cors_bad.status_code}, ACAO='{acao_bad}'",
    )

    # 6. Grade-A Security Headers on both SPA (/) and API (/api/actuator/health) + Server Version Concealment
    for target_label, resp in (("spa_root", requests.get(f"{HTTPS_BASE}/", verify=False, timeout=10)), ("api_endpoint", r_act)):
        missing = [h for h in REQUIRED_SECURITY_HEADERS if not resp.headers.get(h)]
        server_hdr = resp.headers.get("Server", "")
        version_hidden = "/" not in server_hdr  # "nginx" without "/1.27.x"
        record(
            f"NGX-09_grade_a_headers_{target_label}",
            len(missing) == 0 and version_hidden,
            f"missing={missing}, Server='{server_hdr}'",
        )

    all_passed = all(c["passed"] for c in checks)
    return {"total_checks": len(checks), "all_passed": all_passed, "checks": checks}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, help="Optional JSON output path")
    parser.add_argument("--save-openapi", type=Path, help="Optional path to save live /api/v3/api-docs JSON")
    args = parser.parse_args()
    report = run_qa037(args.save_openapi)
    if args.evidence:
        args.evidence.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\n=== QA-037 SUMMARY ===")
    print(json.dumps({"total_checks": report["total_checks"], "all_passed": report["all_passed"]}, indent=2))
    sys.exit(0 if report["all_passed"] else 1)
