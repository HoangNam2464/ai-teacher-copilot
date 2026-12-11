"""
QA-030: Live Full Vertical Slice Validator (Upload -> Ingestion -> pgvector Retrieval -> Generation -> Word DOCX Export)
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
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import requests
from dotenv import dotenv_values

COMPOSE_ENV = dotenv_values(Path(__file__).resolve().parents[2] / ".env")
BACKEND_PORT = os.getenv("BACKEND_HOST_PORT") or COMPOSE_ENV.get("BACKEND_HOST_PORT") or "8081"
AI_SERVICE_PORT = os.getenv("AI_SERVICE_HOST_PORT") or COMPOSE_ENV.get("AI_SERVICE_HOST_PORT") or "8001"
BACKEND_URL = os.getenv("BACKEND_URL", f"http://localhost:{BACKEND_PORT}/api")
AI_SERVICE_URL = os.getenv("AI_SERVICE_URL", f"http://localhost:{AI_SERVICE_PORT}")
AI_API_KEY = os.getenv("AI_SERVICE_API_KEY") or COMPOSE_ENV.get("AI_SERVICE_API_KEY") or "changeme_internal_ai_service_shared_secret_key"
EVIDENCE_DIR = os.getenv("QA030_EVIDENCE_DIR")


def run_vertical_slice(include_quiz=False):
    results = {
        "upload": False,
        "parsing_chunking": False,
        "retrieval": False,
        "generation": False,
        "docx_export": False,
        "errors": [],
        "timings_ms": {},
    }

    suffix = uuid.uuid4().hex[:8]
    email = f"qa030.teacher.{suffix}@aiteacher.edu.vn"
    password = "Qa030!Password2026"

    print(f"[1/6] Registering & logging in teacher: {email}")
    t0 = time.perf_counter()
    reg = requests.post(
        f"{BACKEND_URL}/auth/register",
        json={
            "email": email,
            "password": password,
            "fullName": "Nguyen Van QA030",
            "schoolName": "THCS Chu Van An",
            "subject": "Toan hoc",
        },
        timeout=15,
    )
    print(f"  Register status: {reg.status_code}")
    if reg.status_code not in (200, 201):
        results["errors"].append(f"Register failed: {reg.status_code} {reg.text}")
        return results

    login = requests.post(
        f"{BACKEND_URL}/auth/login",
        json={"email": email, "password": password},
        timeout=15,
    )
    if login.status_code == 401 and "chưa được kích hoạt" in login.text:
        print("  Email verification active in prod profile -> activating QA test account in Postgres...")
        subprocess.run(
            [
                "docker", "exec", "atc-postgres", "psql",
                "-U", "aiteacher", "-d", "aiteachercopilot",
                "-c", f"UPDATE users SET is_active = true WHERE email = '{email}';",
            ],
            check=True,
            capture_output=True,
        )
        login = requests.post(
            f"{BACKEND_URL}/auth/login",
            json={"email": email, "password": password},
            timeout=15,
        )
    print(f"  Login status: {login.status_code}")
    if login.status_code != 200:
        results["errors"].append(f"Login failed: {login.status_code} {login.text}")
        return results

    login_data = login.json().get("data", login.json())
    token = login_data.get("accessToken") or login_data.get("token")
    headers = {"Authorization": f"Bearer {token}"}
    results["timings_ms"]["auth"] = round((time.perf_counter() - t0) * 1000, 2)

    print("[2/6] Creating Workspace...")
    t0 = time.perf_counter()
    ws_resp = requests.post(
        f"{BACKEND_URL}/workspaces",
        headers=headers,
        json={
            "name": f"Toan 8 - Vertical Slice {suffix}",
            "description": "Khong gian kiem thu QA-030",
            "subject": "Toan",
            "gradeLevel": "Lop 8",
        },
        timeout=15,
    )
    print(f"  Workspace status: {ws_resp.status_code}")
    if ws_resp.status_code not in (200, 201):
        results["errors"].append(f"Create workspace failed: {ws_resp.status_code} {ws_resp.text}")
        return results

    workspace_id = ws_resp.json()["data"]["id"]
    results["timings_ms"]["workspace"] = round((time.perf_counter() - t0) * 1000, 2)
    print(f"  workspace_id={workspace_id}")

    print("[3/6] Uploading K-12 document (TXT) to MinIO + DB + triggering AI ingestion...")
    t0 = time.perf_counter()
    doc_content = (
        "CHUONG 1: DINH LY PYTAGO - TOAN LOP 8\n\n"
        "1. Dinh ly Pytago thuan:\n"
        "Trong mot tam giac vuong, binh phuong do dai canh huyen bang tong cac binh phuong do dai hai canh goc vuong.\n"
        "Neu tam giac ABC vuong tai A thi: BC^2 = AB^2 + AC^2.\n\n"
        "2. Vi du ap dung:\n"
        "Cho tam giac ABC vuong tai A co AB = 3cm, AC = 4cm. Tinh do dai canh huyen BC.\n"
        "Giai: Ap dung dinh ly Pytago ta co BC^2 = 3^2 + 4^2 = 9 + 16 = 25 => BC = 5cm.\n\n"
        "3. Dinh ly Pytago dao:\n"
        "Neu mot tam giac co binh phuong cua mot canh bang tong cac binh phuong cua hai canh kia thi tam giac do la tam giac vuong.\n"
        "Vi du: Tam giac co ba canh 6cm, 8cm, 10cm la tam giac vuong vi 6^2 + 8^2 = 36 + 64 = 100 = 10^2.\n"
    ).encode("utf-8")

    up_resp = requests.post(
        f"{BACKEND_URL}/workspaces/{workspace_id}/documents",
        headers=headers,
        files={"file": ("dinh_ly_pytago_toan8.txt", io.BytesIO(doc_content), "text/plain")},
        data={"subject": "Toan", "gradeLevel": "Lop 8", "topic": "Dinh ly Pytago"},
        timeout=30,
    )
    print(f"  Upload status: {up_resp.status_code}")
    if up_resp.status_code not in (200, 201):
        results["errors"].append(f"Upload failed: {up_resp.status_code} {up_resp.text}")
        return results

    doc_data = up_resp.json()["data"]
    document_id = doc_data["id"]
    results["upload"] = True
    results["timings_ms"]["upload"] = round((time.perf_counter() - t0) * 1000, 2)
    print(f"  document_id={document_id}, initial status={doc_data.get('processingStatus')}")

    print("[4/6] Polling document ingestion status (parsing, chunking, embedding, pgvector)...")
    t0 = time.perf_counter()
    final_status = None
    doc_item = None
    ingestion_deadline = t0 + 120
    while time.perf_counter() < ingestion_deadline:
        time.sleep(1.0)
        list_resp = requests.get(
            f"{BACKEND_URL}/workspaces/{workspace_id}/documents",
            headers=headers,
            timeout=15,
        )
        if list_resp.status_code == 200:
            docs = list_resp.json().get("data", [])
            for d in docs:
                if d["id"] == document_id:
                    doc_item = d
                    final_status = d.get("processingStatus")
                    break
        if final_status in ("READY", "COMPLETED", "INDEXED", "FAILED"):
            break
    results["timings_ms"]["ingestion_poll"] = round((time.perf_counter() - t0) * 1000, 2)
    print(f"  Final ingestion status: {final_status}, chunkCount={doc_item.get('chunkCount') if doc_item else None}, error={doc_item.get('errorMessage') if doc_item else None}")
    if final_status in ("READY", "COMPLETED", "INDEXED") and doc_item.get("chunkCount", 0) > 0:
        results["parsing_chunking"] = True
    else:
        results["errors"].append(f"Ingestion did not complete: status={final_status}, detail={doc_item}")
        return results

    print("[5/6] Validating pgvector RAG Retrieval directly on FastAPI AI Service...")
    t0 = time.perf_counter()
    ret_resp = requests.post(
        f"{AI_SERVICE_URL}/retrieval/search",
        headers={"X-API-Key": AI_API_KEY},
        json={
            "query": "Dinh ly Pytago tam giac vuong BC^2 = AB^2 + AC^2",
            "workspace_id": workspace_id,
            "top_k": 5,
            "document_ids": [document_id],
        },
        timeout=90,
    )
    print(f"  Retrieval status: {ret_resp.status_code}")
    results["timings_ms"]["retrieval"] = round((time.perf_counter() - t0) * 1000, 2)
    if ret_resp.status_code == 200:
        ret_json = ret_resp.json()
        chunks = ret_json.get("chunks", [])
        print(f"  Retrieved chunks: {len(chunks)}, insufficient_evidence={ret_json.get('insufficient_evidence')}, latency_ms={ret_json.get('latency_ms')}")
        if chunks and not ret_json.get("insufficient_evidence") and all(
            chunk.get("document_id") == document_id for chunk in chunks
        ):
            results["retrieval"] = True
        else:
            results["errors"].append(f"Retrieval did not return usable chunks from the uploaded document: {ret_json}")
            return results
    else:
        results["errors"].append(f"Retrieval failed: {ret_resp.status_code} {ret_resp.text}")
        return results

    print("[6/6] Validating AI Lesson Plan Generation + Word DOCX Export via Spring Boot...")
    t0 = time.perf_counter()
    gen_resp = requests.post(
        f"{BACKEND_URL}/workspaces/{workspace_id}/generation/lesson-plan",
        headers=headers,
        json={
            "subject": "Toan",
            "gradeLevel": "Lop 8",
            "topic": "Dinh ly Pytago trong tam giac vuong",
            "durationMinutes": 45,
            "objectives": ["Phat bieu duoc dinh ly Pytago thuan va dao", "Tinh duoc canh tam giac vuong"],
            "documentIds": [document_id],
        },
        timeout=180,
    )
    print(f"  Generation status: {gen_resp.status_code}")
    results["timings_ms"]["generation"] = round((time.perf_counter() - t0) * 1000, 2)
    if gen_resp.status_code not in (200, 201):
        results["errors"].append(f"Generation failed: {gen_resp.status_code} {gen_resp.text}")
        return results

    gen_data = gen_resp.json()["data"]
    generation_id = gen_data["id"]
    content = gen_data.get("contentData") or {}
    sections = content.get("sections") or []
    citations_resp = requests.get(
        f"{BACKEND_URL}/workspaces/{workspace_id}/generation/{generation_id}/citations",
        headers=headers,
        timeout=15,
    )
    citations = citations_resp.json().get("data") if citations_resp.ok else []
    if EVIDENCE_DIR:
        output = Path(EVIDENCE_DIR)
        output.mkdir(parents=True, exist_ok=True)
        evidence = {"lesson": gen_data, "retrieved_chunks": chunks, "citations": citations}
        (output / "lesson.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    if (
        content.get("insufficient_evidence")
        or not content.get("objectives")
        or not sections
        or any(not section.get("content", "").strip() for section in sections)
        or not citations
        or any(citation.get("documentId") != document_id for citation in citations)
    ):
        results["errors"].append(f"Lesson lacks structured content or persisted citations to {document_id} (citation HTTP {citations_resp.status_code})")
        return results
    results["generation"] = True
    results["section_count"] = len(sections)
    results["citation_count"] = len(citations)
    print(f"  generation_id={generation_id}, title={gen_data.get('title')}")

    t0 = time.perf_counter()
    exp_resp = requests.get(
        f"{BACKEND_URL}/workspaces/{workspace_id}/export/{generation_id}?format=DOCX",
        headers=headers,
        timeout=30,
    )
    print(f"  DOCX Export status: {exp_resp.status_code}, bytes={len(exp_resp.content)}, content-type={exp_resp.headers.get('Content-Type')}")
    results["timings_ms"]["docx_export"] = round((time.perf_counter() - t0) * 1000, 2)
    if exp_resp.status_code == 200 and exp_resp.content[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(exp_resp.content)) as zf:
            names = zf.namelist()
            if "word/document.xml" in names:
                document = ElementTree.fromstring(zf.read("word/document.xml"))
                doc_text = "".join(document.itertext())
                results["docx_export"] = (
                    bool(gen_data.get("title"))
                    and gen_data["title"].casefold() in doc_text.casefold()
                    and all(citation.get("fileName") and citation["fileName"] in doc_text for citation in citations)
                    and "BÀI DẠY: BÀI DẠY:" not in doc_text
                )
                if not results["docx_export"]:
                    results["errors"].append("DOCX lesson title, references, or heading format did not match")
                if EVIDENCE_DIR:
                    (Path(EVIDENCE_DIR) / "lesson.docx").write_bytes(exp_resp.content)
            else:
                results["errors"].append(f"DOCX zip missing word/document.xml: {names}")
    else:
        results["errors"].append(f"DOCX export failed: {exp_resp.status_code} {exp_resp.text[:300]}")

    if include_quiz and results["docx_export"]:
        quiz_response = requests.post(
            f"{BACKEND_URL}/workspaces/{workspace_id}/generation/quiz",
            headers=headers,
            json={
                "subject": "Toan",
                "gradeLevel": "Lop 8",
                "topic": "Dinh ly Pytago trong tam giac vuong",
                "documentIds": [document_id],
                "numQuestions": 2,
                "questionTypes": ["MCQ", "SHORT_ANSWER"],
            },
            timeout=180,
        )
        quiz = quiz_response.json().get("data", {}) if quiz_response.ok else {}
        quiz_content = quiz.get("contentData") or {}
        questions = quiz_content.get("questions") or []
        results["quiz"] = (
            not quiz_content.get("insufficient_evidence")
            and len(questions) == 2
            and {question.get("type") for question in questions} == {"MCQ", "SHORT_ANSWER"}
            and all(question.get("question_text") and question.get("correct_answer") for question in questions)
            and bool(quiz_content.get("source_chunk_ids"))
        )
        if not results["quiz"]:
            results["errors"].append(f"Expected a grounded two-question quiz with answers; HTTP {quiz_response.status_code}")
        if EVIDENCE_DIR and quiz:
            (Path(EVIDENCE_DIR) / "quiz.json").write_text(json.dumps(quiz, ensure_ascii=False, indent=2), encoding="utf-8")

    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quiz", action="store_true", help="Also verify the live quiz path for QA-029.")
    args = parser.parse_args()
    subprocess.run(
        [
            "docker", "exec", "atc-ai-service", "python", "-c",
            "from app.core.config import settings as s; "
            'assert s.AI_PROVIDER == "gemini" and not s.AI_FALLBACK_PROVIDER and s.GEMINI_API_KEY, '
            '"QA requires a live Gemini provider without fallback"; '
            "print(s.AI_PROVIDER, s.GEMINI_MODEL, s.GEMINI_EMBEDDING_MODEL)",
        ],
        check=True,
    )
    res = run_vertical_slice(include_quiz=args.quiz)
    print("\n=== QA-030 LIVE VERTICAL SLICE SUMMARY ===")
    print(json.dumps(res, indent=2, ensure_ascii=False))
    all_ok = all([res["upload"], res["parsing_chunking"], res["retrieval"], res["generation"], res["docx_export"]])
    sys.exit(0 if all_ok and (not args.quiz or res.get("quiz")) else 1)
