"""
QA-034: Live File Ingestion Edge Cases Test Suite (Corrupt, Encrypted, Empty, Unsupported, Image-Only Scanned PDF).
Runs against the live Docker stack on branch `develop`:
  - Spring Boot Backend: http://localhost:8081/api
  - FastAPI AI Service:  http://localhost:8001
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
from dotenv import dotenv_values

COMPOSE_ENV = dotenv_values(Path(__file__).resolve().parents[2] / ".env")
BACKEND_PORT = os.getenv("BACKEND_HOST_PORT") or COMPOSE_ENV.get("BACKEND_HOST_PORT") or "8081"
AI_SERVICE_PORT = os.getenv("AI_SERVICE_HOST_PORT") or COMPOSE_ENV.get("AI_SERVICE_HOST_PORT") or "8001"
BACKEND_URL = os.getenv("BACKEND_URL", f"http://localhost:{BACKEND_PORT}/api")
AI_SERVICE_URL = os.getenv("AI_SERVICE_URL", f"http://localhost:{AI_SERVICE_PORT}")


def build_image_only_pdf() -> bytes:
    """Create a valid PDF with a single page containing only an embedded 1x1 raster image (no text layer)."""
    # Minimal valid PDF 1.4 with a 1-page /XObject image and zero text operators
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << /XObject << /Im0 4 0 R >> >> /Contents 5 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceRGB /BitsPerComponent 8 /Length 3 >>\nstream\n\xff\x00\x00\nendstream\nendobj\n",
        b"5 0 obj\n<< /Length 26 >>\nstream\nq 200 0 0 200 0 0 cm /Im0 Do Q\nendstream\nendobj\n",
    ]
    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets = []
    for obj in objects:
        offsets.append(buf.tell())
        buf.write(obj)
    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets:
        buf.write(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return buf.getvalue()


def build_encrypted_pdf() -> bytes:
    """Create a PDF with an /Encrypt dictionary to simulate a password-protected PDF."""
    try:
        from pypdf import PdfWriter

        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        writer.encrypt("secret123")
        buf = io.BytesIO()
        writer.write(buf)
        return buf.getvalue()
    except Exception:
        # Fallback minimal PDF declaring /Encrypt in trailer
        return (
            b"%PDF-1.4\n"
            b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
            b"2 0 obj\n<< /Type /Pages /Kids [] /Count 0 >>\nendobj\n"
            b"3 0 obj\n<< /Filter /Standard /V 1 /R 2 /O (00000000000000000000000000000000) /U (00000000000000000000000000000000) /P -4 >>\nendobj\n"
            b"trailer\n<< /Root 1 0 R /Encrypt 3 0 R >>\n%%EOF\n"
        )


def poll_document(headers: dict, ws_id: str, doc_id: str, timeout_s: int = 25) -> dict:
    deadline = time.time() + timeout_s
    last_payload = {}
    while time.time() < deadline:
        r = requests.get(f"{BACKEND_URL}/workspaces/{ws_id}/documents", headers=headers, timeout=10)
        if r.status_code == 200:
            docs = r.json().get("data", [])
            for data in docs:
                if data.get("id") == doc_id:
                    last_payload = data
                    status = data.get("processingStatus") or data.get("status")
                    if status in ("READY", "FAILED"):
                        return data
        time.sleep(1.0)
    return last_payload


def run_qa034() -> dict:
    suffix = uuid.uuid4().hex[:8]
    email = f"qa034.teacher.{suffix}@aiteacher.edu.vn"
    password = "Qa034!Password2026"
    report = {"cases": [], "all_passed": False, "services_healthy_after": False}

    # 1. Register & activate
    reg = requests.post(
        f"{BACKEND_URL}/auth/register",
        json={
            "email": email,
            "password": password,
            "fullName": "Nguyen Van QA034",
            "schoolName": "THCS Chu Van An",
            "subject": "Toan hoc",
        },
        timeout=15,
    )
    assert reg.status_code in (200, 201), f"Register failed: {reg.status_code} {reg.text}"

    login = requests.post(f"{BACKEND_URL}/auth/login", json={"email": email, "password": password}, timeout=15)
    if login.status_code == 401 and "chưa được kích hoạt" in login.text:
        subprocess.run(
            [
                "docker", "exec", "atc-postgres", "psql",
                "-U", "aiteacher", "-d", "aiteachercopilot",
                "-c", f"UPDATE users SET is_active = true WHERE email = '{email}';",
            ],
            check=True,
            capture_output=True,
        )
        login = requests.post(f"{BACKEND_URL}/auth/login", json={"email": email, "password": password}, timeout=15)
    assert login.status_code == 200, f"Login failed: {login.status_code} {login.text}"
    login_data = login.json().get("data") or login.json()
    token = login_data.get("accessToken") or login_data.get("token")
    headers = {"Authorization": f"Bearer {token}"}

    # 2. Create Workspace
    ws_resp = requests.post(
        f"{BACKEND_URL}/workspaces",
        headers=headers,
        json={"name": f"QA-034 Edge Cases {suffix}", "subject": "Toan hoc", "gradeLevel": "Lop 8"},
        timeout=15,
    )
    assert ws_resp.status_code in (200, 201), f"Workspace failed: {ws_resp.status_code} {ws_resp.text}"
    ws_id = (ws_resp.json().get("data") or ws_resp.json()).get("id")

    test_files = [
        ("EC-01_corrupt_pdf", "corrupt.pdf", b"NOT_A_REAL_PDF_HEADER_CORRUPTED_BYTES_12345", "application/pdf"),
        ("EC-02_encrypted_pdf", "encrypted.pdf", build_encrypted_pdf(), "application/pdf"),
        ("EC-03_corrupt_docx", "corrupt.docx", b"THIS_IS_NOT_A_ZIP_OR_DOCX_ARCHIVE", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        ("EC-04_empty_file", "empty.txt", b"", "text/plain"),
        ("EC-05_unsupported_ext", "payload.exe", b"MZ\x90\x00\x03\x00\x00\x00", "application/octet-stream"),
        ("EC-06_scanned_image_pdf", "scanned_only.pdf", build_image_only_pdf(), "application/pdf"),
    ]

    try:
        for case_id, fname, content, mime in test_files:
            t0 = time.perf_counter()
            resp = requests.post(
                f"{BACKEND_URL}/workspaces/{ws_id}/documents",
                headers=headers,
                files={"file": (fname, io.BytesIO(content), mime)},
                data={"subject": "Toan hoc", "gradeLevel": "Lop 8", "topic": case_id},
                timeout=20,
            )
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
            no_500 = resp.status_code < 500

            entry = {
                "case_id": case_id,
                "file_name": fname,
                "upload_http_status": resp.status_code,
                "elapsed_ms": elapsed_ms,
                "final_processing_status": None,
                "error_message": None,
                "passed": False,
            }

            if resp.status_code in (400, 415, 422):
                try:
                    body = resp.json()
                    msg = body.get("message") or body.get("error") or str(body)
                except Exception:
                    msg = resp.text[:200]
                entry["error_message"] = msg
                entry["passed"] = no_500 and bool(msg)
            elif resp.status_code in (200, 201):
                doc_data = resp.json().get("data", resp.json())
                doc_id = doc_data.get("id")
                final_doc = poll_document(headers, ws_id, doc_id, timeout_s=25)
                final_status = final_doc.get("processingStatus") or final_doc.get("status")
                err_msg = final_doc.get("errorMessage") or final_doc.get("error_message")
                entry["final_processing_status"] = final_status
                entry["error_message"] = err_msg
                entry["passed"] = (final_status == "FAILED") and bool(err_msg)
            else:
                entry["error_message"] = resp.text[:300]
                entry["passed"] = False

            report["cases"].append(entry)
            print(
                f"[{case_id}] http={entry['upload_http_status']} status={entry['final_processing_status']} "
                f"passed={entry['passed']} msg={str(entry['error_message'])[:90]}"
            )

        # Verify both backend and ai-service are still healthy (no crash)
        be_health = requests.get(f"{BACKEND_URL}/actuator/health", timeout=10)
        ai_health = requests.get(f"{AI_SERVICE_URL}/health", timeout=10)
        report["services_healthy_after"] = (be_health.status_code == 200 and ai_health.status_code == 200)
        report["all_passed"] = all(c["passed"] for c in report["cases"]) and report["services_healthy_after"]
        return report
    finally:
        # Clean up test records from Postgres
        subprocess.run(
            [
                "docker", "exec", "atc-postgres", "psql",
                "-U", "aiteacher", "-d", "aiteachercopilot",
                "-c",
                f"DELETE FROM document_chunks WHERE workspace_id = '{ws_id}'; "
                f"DELETE FROM documents WHERE workspace_id = '{ws_id}'; "
                f"DELETE FROM workspaces WHERE id = '{ws_id}'; "
                f"DELETE FROM users WHERE email = '{email}';",
            ],
            capture_output=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, help="Optional JSON output path")
    args = parser.parse_args()
    result = run_qa034()
    if args.evidence:
        args.evidence.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\n=== QA-034 SUMMARY ===")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    sys.exit(0 if result["all_passed"] else 1)
