"""
QA-040 & QA-041: Final System Acceptance Test Suite for All 11 MVP Features + End-to-End Product Demo Walkthrough.
Executes 100% live through the Production HTTPS Nginx Gateway (`https://localhost`) backed by:
  - Spring Boot 3 Gateway (`atc-prod-backend`)
  - FastAPI AI/RAG Microservice (`atc-prod-ai-service`)
  - PostgreSQL 16 + pgvector (`atc-prod-postgres`)
  - MinIO Object Storage (`atc-prod-minio`)
  - Real Google Gemini LLM & 768-dim Embedding API (zero mocks)
"""

import argparse
import io
import json
import os
import subprocess
import sys
import time
import uuid
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

HTTPS_BASE = os.environ.get("ATC_QA_HTTPS_BASE", "https://localhost").rstrip("/")
POSTGRES_CONTAINER = os.environ.get("ATC_QA_POSTGRES_CONTAINER", "atc-prod-postgres")
POSTGRES_DB = os.environ.get("ATC_QA_POSTGRES_DB", "aiteachercopilot")
POSTGRES_USER = os.environ.get("ATC_QA_POSTGRES_USER", "aiteacher")
API_BASE = f"{HTTPS_BASE}/api"


def post_with_gemini_retry(url: str, headers: dict, payload: dict, retries: int = 4) -> requests.Response:
    resp = None
    for attempt in range(min(retries, max(1, int(os.environ.get("ATC_QA_LLM_ATTEMPTS", "4"))))):
        resp = requests.post(url, headers=headers, json=payload, verify=False, timeout=120)
        if resp.status_code not in (429, 502, 503):
            return resp
        time.sleep(4 * (attempt + 1))
    return resp


def activate_user(email: str):
    subprocess.run(
        [
            "docker", "exec", POSTGRES_CONTAINER, "psql",
            "-v", "ON_ERROR_STOP=1", "-U", POSTGRES_USER, "-d", POSTGRES_DB,
            "-c", f"UPDATE users SET is_active = true WHERE email = '{email}';",
        ],
        check=True,
        capture_output=True,
    )


def run_qa040_qa041() -> dict:
    suffix = uuid.uuid4().hex[:8]
    email = f"demo.teacher.{suffix}@aiteacher.edu.vn"
    email_other = f"other.teacher.{suffix}@aiteacher.edu.vn"
    password = "MvpDemo!2026"

    features = []
    demo_steps = []

    def record_feature(fid: str, name: str, passed: bool, elapsed_ms: float, evidence: str, status: str | None = None):
        resolved_status = status or ("PASS" if passed else "FAIL")
        is_passed = resolved_status == "PASS"
        features.append({
            "feature_id": fid,
            "feature_name": name,
            "status": resolved_status,
            "passed": is_passed,
            "elapsed_ms": round(elapsed_ms, 1),
            "evidence": evidence,
        })
        demo_steps.append(f"{fid} ({name}): {resolved_status} in {round(elapsed_ms, 1)}ms — {evidence}")
        print(f"[{resolved_status}] {fid} {name} ({round(elapsed_ms, 1)}ms): {evidence}")

    # ==========================================================================
    # MVP-01: Authentication & User Management
    # ==========================================================================
    t0 = time.perf_counter()
    r_reg = requests.post(
        f"{API_BASE}/auth/register",
        json={
            "email": email,
            "password": password,
            "fullName": "Co Nguyen Thi Minh Chau",
            "schoolName": "THCS Trung Vuong",
            "subject": "Toan hoc",
        },
        verify=False,
        timeout=15,
    )
    activate_user(email)
    r_login = requests.post(
        f"{API_BASE}/auth/login",
        json={"email": email, "password": password},
        verify=False,
        timeout=15,
    )
    token = (r_login.json().get("data") or r_login.json()).get("token")
    headers = {"Authorization": f"Bearer {token}"}
    r_me = requests.get(f"{API_BASE}/users/me", headers=headers, verify=False, timeout=10)
    r_upd = requests.put(
        f"{API_BASE}/users/me",
        headers=headers,
        json={"fullName": "Co Nguyen Thi Minh Chau", "school": "THCS Trung Vuong - Da Nang", "subject": "Toan hoc"},
        verify=False,
        timeout=10,
    )
    record_feature(
        "MVP-01",
        "Authentication & User Profile Management",
        r_reg.status_code in (200, 201) and r_login.status_code == 200 and bool(token) and r_me.status_code == 200 and r_upd.status_code == 200,
        (time.perf_counter() - t0) * 1000,
        f"register={r_reg.status_code}, login={r_login.status_code}, profile_get={r_me.status_code}, profile_put={r_upd.status_code}",
    )

    # Secondary user for workspace isolation check
    requests.post(
        f"{API_BASE}/auth/register",
        json={"email": email_other, "password": password, "fullName": "Thay Tran B", "schoolName": "THCS B", "subject": "Dia ly"},
        verify=False,
        timeout=15,
    )
    activate_user(email_other)
    token_other = (requests.post(f"{API_BASE}/auth/login", json={"email": email_other, "password": password}, verify=False, timeout=15).json().get("data") or {}).get("token")
    headers_other = {"Authorization": f"Bearer {token_other}"}

    # ==========================================================================
    # MVP-02: Teacher Workspace & Multi-Tenant Isolation
    # ==========================================================================
    t0 = time.perf_counter()
    r_ws = requests.post(
        f"{API_BASE}/workspaces",
        headers=headers,
        json={
            "name": "Toan Hinh Hoc Lop 8 - Hoc Ky I",
            "description": "Hoc lieu Dinh ly Pytago va Tu giac",
            "subject": "Toan hoc",
            "gradeLevel": "Lop 8",
        },
        verify=False,
        timeout=15,
    )
    ws_id = (r_ws.json().get("data") or r_ws.json())["id"]
    r_ws_list = requests.get(f"{API_BASE}/workspaces", headers=headers, verify=False, timeout=10)
    r_ws_iso = requests.get(f"{API_BASE}/workspaces/{ws_id}", headers=headers_other, verify=False, timeout=10)
    record_feature(
        "MVP-02",
        "Teacher Workspace CRUD & Tenant Isolation",
        r_ws.status_code in (200, 201) and r_ws_list.status_code == 200 and r_ws_iso.status_code == 403,
        (time.perf_counter() - t0) * 1000,
        f"ws_id={ws_id}, list={r_ws_list.status_code}, cross_tenant_status={r_ws_iso.status_code}",
    )

    # ==========================================================================
    # MVP-03 & MVP-04: Document Upload (MinIO) & Async Processing (768-dim pgvector)
    # ==========================================================================
    t0 = time.perf_counter()
    curriculum_text = (
        "CHUONG III: DINH LY PYTAGO TRONG TAM GIAC VUONG (SGK TOAN 8)\n\n"
        "1. Dinh ly Pytago thuan:\n"
        "Trong mot tam giac vuong, binh phuong do dai cua canh huyen bang tong cac binh phuong do dai cua hai canh goc vuong.\n"
        "Cong thuc: Neu tam giac ABC vuong tai A thi BC^2 = AB^2 + AC^2.\n"
        "Vi du 1: Cho tam giac ABC vuong tai A co AB = 3 cm, AC = 4 cm. Khi do BC^2 = 3^2 + 4^2 = 9 + 16 = 25, suy ra BC = 5 cm.\n\n"
        "2. Dinh ly Pytago dao:\n"
        "Neu mot tam giac co binh phuong cua mot canh bang tong cac binh phuong cua hai canh kia thi tam giac do la tam giac vuong.\n"
        "Vi du 2: Tam giac MNP co MN = 6 cm, MP = 8 cm, NP = 10 cm. Vi 6^2 + 8^2 = 36 + 64 = 100 = 10^2 nen tam giac MNP vuong tai M.\n\n"
        "3. Ung dung thuc tiễn:\n"
        "Nguoi tho xay dung bo ba Pytago (3 - 4 - 5) de kiem tra goc vuong khi giang day mong nha.\n"
        "Bai tap van dung: Mot chiec thang dai 5 m dua vao tuong thang dung, chan thang cach chan tuong 3 m. "
        "Do cao tu chan tuong den diem thang cham tuong la h = sqrt(5^2 - 3^2) = 4 m.\n"
    ).encode("utf-8")

    r_up = requests.post(
        f"{API_BASE}/workspaces/{ws_id}/documents",
        headers=headers,
        files={"file": ("SGK_Toan8_Dinh_Ly_Pytago.txt", io.BytesIO(curriculum_text), "text/plain")},
        data={"subject": "Toan hoc", "gradeLevel": "Lop 8", "topic": "Dinh ly Pytago"},
        verify=False,
        timeout=30,
    )
    doc_data = (r_up.json().get("data") or r_up.json())
    doc_id = doc_data["id"]
    record_feature(
        "MVP-03",
        "Document Upload & MinIO Knowledge Base Persistence",
        r_up.status_code in (200, 201) and bool(doc_id),
        (time.perf_counter() - t0) * 1000,
        f"doc_id={doc_id}, initial_status={doc_data.get('processingStatus')}",
    )

    t0 = time.perf_counter()
    doc_ready = None
    for _ in range(30):
        r_docs = requests.get(f"{API_BASE}/workspaces/{ws_id}/documents", headers=headers, verify=False, timeout=10)
        for d in r_docs.json().get("data", []):
            if d["id"] == doc_id:
                doc_ready = d
        if doc_ready and doc_ready.get("processingStatus") in ("READY", "FAILED"):
            break
        time.sleep(1.5)
    record_feature(
        "MVP-04",
        "Document Parsing, Chunking & 768-dim Gemini pgvector Indexing",
        bool(doc_ready) and doc_ready.get("processingStatus") == "READY" and doc_ready.get("chunkCount", 0) >= 1,
        (time.perf_counter() - t0) * 1000,
        f"status={doc_ready.get('processingStatus') if doc_ready else None}, chunkCount={doc_ready.get('chunkCount') if doc_ready else 0}",
    )

    # ==========================================================================
    # MVP-05: RAG Retrieval & Explicit Insufficient Evidence Guardrail
    # ==========================================================================
    t0 = time.perf_counter()
    r_oob = requests.post(
        f"{API_BASE}/workspaces/{ws_id}/generate/lesson-plan",
        headers=headers,
        json={
            "topic": "Lap trinh Smart Contract Solidity tren mang Ethereum Blockchain",
            "subject": "Tin hoc",
            "gradeLevel": "Dai hoc",
            "durationMinutes": 45,
            "documentIds": [doc_id],
        },
        verify=False,
        timeout=60,
    )
    oob_rejected = r_oob.status_code in (400, 422) or "insufficient_evidence" in r_oob.text.lower() or "không đủ" in r_oob.text.lower()
    record_feature(
        "MVP-05",
        "RAG Semantic Retrieval & Insufficient Evidence Guardrail",
        oob_rejected,
        (time.perf_counter() - t0) * 1000,
        f"out_of_domain_http={r_oob.status_code}, blocked_ungrounded={oob_rejected}",
    )

    # ==========================================================================
    # MVP-06: AI Lesson Planner (Structured Output + Citations via Real Gemini)
    # ==========================================================================
    time.sleep(2)
    t0 = time.perf_counter()
    r_lp = post_with_gemini_retry(
        f"{API_BASE}/workspaces/{ws_id}/generate/lesson-plan",
        headers=headers,
        payload={
            "topic": "Dinh ly Pytago va ung dung thuc tien",
            "subject": "Toan hoc",
            "gradeLevel": "Lop 8",
            "durationMinutes": 45,
            "documentIds": [doc_id],
        },
    )
    lp_data = (r_lp.json().get("data") or {}) if r_lp.status_code in (200, 201) else {}
    lp_id = lp_data.get("id")
    raw_lp_content = lp_data.get("contentData") or lp_data.get("content") or {}
    lp_content = json.loads(raw_lp_content) if isinstance(raw_lp_content, str) else raw_lp_content
    sections = lp_content.get("sections") or []
    record_feature(
        "MVP-06",
        "AI Lesson Planner (Structured 45-min Plan with Grounding)",
        r_lp.status_code in (200, 201) and bool(lp_id) and len(sections) >= 3,
        (time.perf_counter() - t0) * 1000,
        f"lesson_id={lp_id}, title='{lp_data.get('title', '')[:45]}', sections={len(sections)}",
    )

    # ==========================================================================
    # MVP-07: Quiz Generator (MCQ + Short Answer + Bloom Taxonomy Tagging)
    # ==========================================================================
    time.sleep(3)
    t0 = time.perf_counter()
    r_qz = post_with_gemini_retry(
        f"{API_BASE}/workspaces/{ws_id}/generate/quiz",
        headers=headers,
        payload={
            "topic": "Dinh ly Pytago thuan va dao",
            "subject": "Toan hoc",
            "gradeLevel": "Lop 8",
            "numQuestions": 3,
            "questionTypes": ["MCQ", "SHORT_ANSWER"],
            "bloomLevels": ["REMEMBER", "UNDERSTAND", "APPLY"],
            "documentIds": [doc_id],
        },
    )
    qz_data = (r_qz.json().get("data") or {}) if r_qz.status_code in (200, 201) else {}
    qz_id = qz_data.get("id")
    raw_qz_content = qz_data.get("contentData") or qz_data.get("content") or {}
    qz_content = json.loads(raw_qz_content) if isinstance(raw_qz_content, str) else raw_qz_content
    questions = qz_content.get("questions") or []
    bloom_tags = [q.get("bloom_taxonomy_level") or q.get("bloom_level") or q.get("bloomLevel") for q in questions]
    record_feature(
        "MVP-07",
        "AI Quiz Generator (MCQ + Short Answer + Bloom Taxonomy)",
        r_qz.status_code in (200, 201) and bool(qz_id) and len(questions) >= 2 and all(bloom_tags),
        (time.perf_counter() - t0) * 1000,
        f"quiz_id={qz_id}, questions={len(questions)}, bloom_tags={bloom_tags}",
    )

    # ==========================================================================
    # MVP-08: Rubric Generator (Should-Have Bonus Feature)
    # ==========================================================================
    time.sleep(3)
    t0 = time.perf_counter()
    r_rb = post_with_gemini_retry(
        f"{API_BASE}/workspaces/{ws_id}/generate/rubric",
        headers=headers,
        payload={
            "topic": "Bai tap thuc hanh do goc vuong va tinh chieu cao thang bang Dinh ly Pytago",
            "subject": "Toan hoc",
            "gradeLevel": "Lop 8",
            "numCriteria": 3,
            "scaleType": "POINTS",
            "documentIds": [doc_id],
        },
    )
    rb_data = (r_rb.json().get("data") or {}) if r_rb.status_code in (200, 201) else {}
    rb_id = rb_data.get("id")
    record_feature(
        "MVP-08",
        "AI Assessment Rubric Generator (Scoring Matrix)",
        r_rb.status_code in (200, 201) and bool(rb_id),
        (time.perf_counter() - t0) * 1000,
        f"rubric_id={rb_id}, status={r_rb.status_code}",
    )

    # ==========================================================================
    # MVP-09: Citation Traceability (End-to-End Chunk & Document Provenance)
    # ==========================================================================
    t0 = time.perf_counter()
    if not lp_id:
        record_feature(
            "MVP-09",
            "End-to-End Citation Traceability & Source Provenance",
            False,
            (time.perf_counter() - t0) * 1000,
            "Blocked: prerequisite lesson_id from MVP-06 is missing",
            status="BLOCKED",
        )
    else:
        r_cit = requests.get(f"{API_BASE}/workspaces/{ws_id}/generate/{lp_id}/citations", headers=headers, verify=False, timeout=15)
        cits = (r_cit.json().get("data") or []) if r_cit.status_code == 200 else []
        first_doc_name = cits[0].get("documentName") or cits[0].get("fileName") if cits else None
        record_feature(
            "MVP-09",
            "End-to-End Citation Traceability & Source Provenance",
            r_cit.status_code == 200 and len(cits) >= 1,
            (time.perf_counter() - t0) * 1000,
            f"citations_count={len(cits)}, source_file={first_doc_name}",
        )

    # ==========================================================================
    # MVP-10: Inline Review/Edit, Regenerate (Versioning) & History Tree
    # ==========================================================================
    t0 = time.perf_counter()
    if not lp_id:
        record_feature(
            "MVP-10",
            "Inline Edit, Approval Status, Regeneration Versioning & History Tree",
            False,
            (time.perf_counter() - t0) * 1000,
            "Blocked: prerequisite lesson_id from MVP-06 is missing",
            status="BLOCKED",
        )
    else:
        time.sleep(3)
        edited_content = dict(lp_content)
        edited_content["teacher_note"] = "Da duyet boi To Toan THCS Trung Vuong"
        r_edit = requests.put(
            f"{API_BASE}/workspaces/{ws_id}/generate/{lp_id}",
            headers=headers,
            json={
                "title": (lp_data.get("title") or "Giao an Pytago") + " (Ban chinh thuc)",
                "contentData": edited_content,
                "content": edited_content,
                "status": "APPROVED",
            },
            verify=False,
            timeout=15,
        )
        r_regen = post_with_gemini_retry(
            f"{API_BASE}/workspaces/{ws_id}/generate/{lp_id}/regenerate",
            headers=headers,
            payload={"instruction": "Bo sung them cau hoi khoi dong thuc te ve chiec thang 5m dua vao tuong."},
        )
        regen_data = (r_regen.json().get("data") or {}) if r_regen.status_code in (200, 201) else {}
        v2_id = regen_data.get("id")
        r_hist = requests.get(f"{API_BASE}/workspaces/{ws_id}/history", headers=headers, verify=False, timeout=10)
        r_tree = requests.get(f"{API_BASE}/workspaces/{ws_id}/history/{lp_id}/tree", headers=headers, verify=False, timeout=10)
        record_feature(
            "MVP-10",
            "Inline Edit, Approval Status, Regeneration Versioning & History Tree",
            r_edit.status_code == 200 and r_regen.status_code in (200, 201) and bool(v2_id) and r_hist.status_code == 200 and r_tree.status_code == 200,
            (time.perf_counter() - t0) * 1000,
            f"edit={r_edit.status_code}, regen_v2_id={v2_id}, history={r_hist.status_code}, tree={r_tree.status_code}",
        )

    # ==========================================================================
    # MVP-11: Professional Word (DOCX) & PDF Export (Lesson Plan + Student/Teacher Quiz)
    # ==========================================================================
    t0 = time.perf_counter()
    if not lp_id or not qz_id:
        missing = [name for name, val in (("lesson_id (MVP-06)", lp_id), ("quiz_id (MVP-07)", qz_id)) if not val]
        record_feature(
            "MVP-11",
            "Word (DOCX) & PDF Export (Lesson Plan + Student/Teacher Quiz)",
            False,
            (time.perf_counter() - t0) * 1000,
            f"Blocked: missing prerequisite {', '.join(missing)}",
            status="BLOCKED",
        )
    else:
        r_lp_docx = requests.get(f"{API_BASE}/workspaces/{ws_id}/export/{lp_id}?format=docx", headers=headers, verify=False, timeout=30)
        r_lp_pdf = requests.get(f"{API_BASE}/workspaces/{ws_id}/export/{lp_id}?format=pdf", headers=headers, verify=False, timeout=30)
        r_qz_stu = requests.get(f"{API_BASE}/workspaces/{ws_id}/export/{qz_id}?format=docx&includeAnswers=false", headers=headers, verify=False, timeout=30)
        r_qz_tea = requests.get(f"{API_BASE}/workspaces/{ws_id}/export/{qz_id}?format=pdf&includeAnswers=true", headers=headers, verify=False, timeout=30)

        docx_valid = False
        if r_lp_docx.status_code == 200 and len(r_lp_docx.content) > 1000:
            with zipfile.ZipFile(io.BytesIO(r_lp_docx.content)) as zf:
                xml_bytes = zf.read("word/document.xml")
                ElementTree.fromstring(xml_bytes)
                docx_valid = b"SGK_Toan8_Dinh_Ly_Pytago.txt" in xml_bytes or len(xml_bytes) > 2000

        pdf_valid = r_lp_pdf.status_code == 200 and r_lp_pdf.content.startswith(b"%PDF-")
        quiz_exports_valid = (
            r_qz_stu.status_code == 200
            and len(r_qz_stu.content) > 1000
            and r_qz_tea.status_code == 200
            and r_qz_tea.content.startswith(b"%PDF-")
        )
        record_feature(
            "MVP-11",
            "Word (DOCX) & PDF Export (Lesson Plan + Student/Teacher Quiz)",
            docx_valid and pdf_valid and quiz_exports_valid,
            (time.perf_counter() - t0) * 1000,
            f"lp_docx={len(r_lp_docx.content)}B, lp_pdf={len(r_lp_pdf.content)}B, qz_student_docx={len(r_qz_stu.content)}B, qz_teacher_pdf={len(r_qz_tea.content)}B",
        )

    all_passed = all(f["passed"] for f in features)
    return {
        "gateway": HTTPS_BASE,
        "total_features_tested": len(features),
        "all_passed": all_passed,
        "features": features,
        "demo_walkthrough_steps": demo_steps,
    }


if __name__ == "__main__":
    # Preserve Vietnamese AI output when stdout is redirected on Windows.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, help="Optional JSON output path")
    args = parser.parse_args()
    report = run_qa040_qa041()
    if args.evidence:
        args.evidence.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\n=== QA-040 & QA-041 SUMMARY ===")
    print(json.dumps({"total_features_tested": report["total_features_tested"], "all_passed": report["all_passed"]}, indent=2))
    sys.exit(0 if report["all_passed"] else 1)
