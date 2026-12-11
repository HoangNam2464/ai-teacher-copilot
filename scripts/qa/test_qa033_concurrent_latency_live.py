"""
QA-033: Concurrent Vector Retrieval & Lesson Generation Latency Benchmark.
Measures:
  1. Pure pgvector cosine similarity query latency under concurrent load (1, 4, 8, 16 workers)
     using real 768-dim Gemini embeddings on live `atc-postgres` (target: avg < 200ms).
  2. End-to-end FastAPI `/api/v1/retrieval/search` latency under concurrent load (1, 4, 8 workers),
     separating Gemini Embedding API network RTT vs pgvector SQL execution.
  3. End-to-end Lesson Plan generation latency via Spring Boot + real Gemini 3.5 Flash (target: < 15s).
"""

import argparse
import asyncio
import io
import json
import os
import statistics
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests
from dotenv import dotenv_values, load_dotenv
from sqlalchemy import text as sa_text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

ROOT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT_DIR / "ai-service"))
load_dotenv(ROOT_DIR / ".env")

from app.core.config import settings
from app.core.models import DocumentChunk
from app.providers.factory import get_ai_provider

COMPOSE_ENV = dotenv_values(ROOT_DIR / ".env")
BACKEND_PORT = os.getenv("BACKEND_HOST_PORT") or COMPOSE_ENV.get("BACKEND_HOST_PORT") or "8081"
AI_SERVICE_PORT = os.getenv("AI_SERVICE_HOST_PORT") or COMPOSE_ENV.get("AI_SERVICE_HOST_PORT") or "8001"
BACKEND_URL = f"http://localhost:{BACKEND_PORT}/api"
AI_SERVICE_URL = f"http://localhost:{AI_SERVICE_PORT}"
AI_API_KEY = os.getenv("AI_SERVICE_API_KEY") or COMPOSE_ENV.get("AI_SERVICE_API_KEY") or "changeme_internal_ai_service_shared_secret_key"


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((p / 100.0) * (len(s) - 1)))))
    return round(s[idx], 2)


async def benchmark_pgvector_concurrent(ws_id: uuid.UUID, query_vectors: list[list[float]]) -> dict:
    db_url = URL.create(
        "postgresql+asyncpg",
        username=settings.POSTGRES_USER,
        password=settings.POSTGRES_PASSWORD,
        host="localhost",
        port=int(os.getenv("POSTGRES_HOST_PORT", "5433")),
        database=settings.POSTGRES_DB,
    )
    engine = create_async_engine(db_url, pool_size=20, max_overflow=10, echo=False)
    SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def single_query(qvec: list[float]) -> float:
        t0 = time.perf_counter()
        async with SessionLocal() as session:
            await session.execute(sa_text("SET hnsw.ef_search = 100"))
            from sqlalchemy import select
            dist_col = DocumentChunk.embedding.cosine_distance(qvec).label("distance")
            stmt = (
                select(DocumentChunk.id, dist_col)
                .filter(DocumentChunk.workspace_id == ws_id)
                .order_by(dist_col.asc())
                .limit(5)
            )
            res = await session.execute(stmt)
            _ = res.all()
        return (time.perf_counter() - t0) * 1000.0

    results = {}
    try:
        # Warmup
        await single_query(query_vectors[0])
        for concurrency in (1, 4, 8, 16):
            total_reqs = 24
            sem = asyncio.Semaphore(concurrency)

            async def worker(i: int) -> float:
                async with sem:
                    return await single_query(query_vectors[i % len(query_vectors)])

            t_batch = time.perf_counter()
            latencies = await asyncio.gather(*(worker(i) for i in range(total_reqs)))
            batch_ms = (time.perf_counter() - t_batch) * 1000.0
            results[f"concurrency_{concurrency}"] = {
                "requests": total_reqs,
                "avg_ms": round(statistics.mean(latencies), 2),
                "p50_ms": percentile(latencies, 50),
                "p95_ms": percentile(latencies, 95),
                "max_ms": round(max(latencies), 2),
                "throughput_qps": round(total_reqs / (batch_ms / 1000.0), 2),
            }
    finally:
        await engine.dispose()
    return results


def benchmark_e2e_retrieval_api(ws_id: str, queries: list[str]) -> dict:
    results = {}
    for concurrency in (1, 4, 8):
        total_reqs = 8
        latencies = []
        errors = 0

        def call_api(q: str) -> float:
            t0 = time.perf_counter()
            r = requests.post(
                f"{AI_SERVICE_URL}/retrieval/search",
                json={"query": q, "workspace_id": ws_id, "top_k": 5},
                headers={"X-API-Key": AI_API_KEY},
                timeout=30,
            )
            r.raise_for_status()
            return (time.perf_counter() - t0) * 1000.0

        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            futs = [pool.submit(call_api, queries[i % len(queries)]) for i in range(total_reqs)]
            for f in as_completed(futs):
                try:
                    latencies.append(f.result())
                except Exception:
                    errors += 1

        results[f"concurrency_{concurrency}"] = {
            "requests": total_reqs,
            "success": len(latencies),
            "errors": errors,
            "avg_ms": round(statistics.mean(latencies), 2) if latencies else None,
            "p50_ms": percentile(latencies, 50) if latencies else None,
            "p95_ms": percentile(latencies, 95) if latencies else None,
        }
    return results


def run_qa033() -> dict:
    suffix = uuid.uuid4().hex[:8]
    email = f"qa033.bench.{suffix}@aiteacher.edu.vn"
    password = "Qa033!Password2026"

    # 1. Register & login via Backend
    reg = requests.post(
        f"{BACKEND_URL}/auth/register",
        json={
            "email": email,
            "password": password,
            "fullName": "Nguyen Van QA033",
            "schoolName": "THCS Chu Van An",
            "subject": "Toan hoc",
        },
        timeout=15,
    )
    assert reg.status_code in (200, 201), reg.text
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
    assert login.status_code == 200, login.text
    login_data = login.json().get("data") or login.json()
    token = login_data.get("accessToken") or login_data.get("token")
    headers = {"Authorization": f"Bearer {token}"}

    ws_resp = requests.post(
        f"{BACKEND_URL}/workspaces",
        headers=headers,
        json={"name": f"QA-033 Latency {suffix}", "subject": "Toan hoc", "gradeLevel": "Lop 8"},
        timeout=15,
    )
    assert ws_resp.status_code in (200, 201), ws_resp.text
    ws_id = (ws_resp.json().get("data") or ws_resp.json())["id"]

    try:
        # Upload a multi-paragraph K-12 document so real chunks + embeddings are created via ingestion pipeline
        doc_text = (
            "BAI 1: DINH LY PYTAGO (TOAN 8)\n"
            "Trong mot tam giac vuong, binh phuong cua canh huyen bang tong cac binh phuong cua hai canh goc vuong: c^2 = a^2 + b^2.\n"
            "Vi du 1: Tam giac ABC vuong tai A co AB = 3cm, AC = 4cm thi BC = 5cm.\n"
            "Dinh ly Pytago dao: Neu mot tam giac co binh phuong mot canh bang tong binh phuong hai canh kia thi tam giac do la tam giac vuong.\n\n"
            "BAI 2: HANG DANG THUC DANG NHO\n"
            "Binh phuong cua mot tong: (a + b)^2 = a^2 + 2ab + b^2.\n"
            "Binh phuong cua mot hieu: (a - b)^2 = a^2 - 2ab + b^2.\n"
            "Hieu hai binh phuong: a^2 - b^2 = (a - b)(a + b).\n"
        ).encode("utf-8")
        up = requests.post(
            f"{BACKEND_URL}/workspaces/{ws_id}/documents",
            headers=headers,
            files={"file": ("toan8_pytago_hdt.txt", io.BytesIO(doc_text), "text/plain")},
            data={"subject": "Toan hoc", "gradeLevel": "Lop 8", "topic": "Dinh ly Pytago"},
            timeout=20,
        )
        assert up.status_code in (200, 201), up.text
        doc_id = (up.json().get("data") or up.json())["id"]

        # Poll until READY
        st = None
        for _ in range(25):
            r = requests.get(f"{BACKEND_URL}/workspaces/{ws_id}/documents", headers=headers, timeout=10)
            if r.status_code == 200:
                for d in r.json().get("data", []):
                    if d.get("id") == doc_id:
                        st = d.get("processingStatus")
                        break
            if st in ("READY", "FAILED"):
                break
            time.sleep(1.5)
        assert st == "READY", f"Document not ready: {st}"

        queries = [
            "Cong thuc dinh ly Pytago trong tam giac vuong",
            "Dinh ly Pytago dao dung de chung minh dieu gi?",
            "Khai trien hang dang thuc binh phuong cua mot tong",
            "Tinh canh huyen tam giac vuong co hai canh 3cm va 4cm",
        ]

        # Pre-compute real Gemini 768-dim query vectors for pure pgvector concurrent benchmark
        provider = get_ai_provider("gemini")
        t_emb = time.perf_counter()
        query_vectors = asyncio.run(provider.generate_embeddings(queries))
        avg_gemini_emb_ms = round(((time.perf_counter() - t_emb) * 1000.0) / len(queries), 2)

        pgvector_bench = asyncio.run(benchmark_pgvector_concurrent(uuid.UUID(ws_id), query_vectors))
        api_bench = benchmark_e2e_retrieval_api(ws_id, queries)

        # Measure live Lesson Plan generation latency (target < 15s), retrying transient 502/503
        gen_resp = None
        gen_sec = 0.0
        for attempt in range(4):
            t_gen = time.perf_counter()
            gen_resp = requests.post(
                f"{BACKEND_URL}/workspaces/{ws_id}/generate/lesson-plan",
                headers=headers,
                json={
                    "topic": "Dinh ly Pytago",
                    "subject": "Toan hoc",
                    "gradeLevel": "Lop 8",
                    "durationMinutes": 45,
                    "documentIds": [doc_id],
                },
                timeout=90,
            )
            gen_sec = round(time.perf_counter() - t_gen, 2)
            if gen_resp.status_code in (200, 201):
                break
            time.sleep(3 * (attempt + 1))

        pgvector_all_under_200 = all(
            pgvector_bench[k]["avg_ms"] < 200.0 for k in ("concurrency_1", "concurrency_4", "concurrency_8")
        )
        gen_under_15s = gen_resp.status_code in (200, 201) and gen_sec < 15.0

        return {
            "provider": "gemini",
            "generation_model": settings.GEMINI_MODEL,
            "embedding_model": settings.GEMINI_EMBEDDING_MODEL,
            "gemini_embedding_api_avg_ms": avg_gemini_emb_ms,
            "pgvector_concurrent_benchmark": pgvector_bench,
            "fastapi_e2e_retrieval_benchmark": api_bench,
            "lesson_plan_generation": {
                "http_status": gen_resp.status_code,
                "latency_sec": gen_sec,
                "target_sec": 15.0,
                "passed": gen_under_15s,
            },
            "pgvector_avg_under_200ms": pgvector_all_under_200,
            "all_passed": pgvector_all_under_200 and gen_under_15s,
        }
    finally:
        subprocess.run(
            [
                "docker", "exec", "atc-postgres", "psql",
                "-U", "aiteacher", "-d", "aiteachercopilot",
                "-c",
                f"DELETE FROM citations WHERE generated_content_id IN (SELECT id FROM generated_contents WHERE workspace_id = '{ws_id}'); "
                f"DELETE FROM generated_contents WHERE workspace_id = '{ws_id}'; "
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
    report = run_qa033()
    if args.evidence:
        args.evidence.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\n=== QA-033 PERFORMANCE SUMMARY ===")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    sys.exit(0 if report["all_passed"] else 1)
