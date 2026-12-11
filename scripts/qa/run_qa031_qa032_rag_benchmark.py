"""Run the 25-case Vietnamese K-12 retrieval baseline with Gemini and pgvector.

The seed corpus contains short assessment fixtures. It exercises retrieval but
cannot establish coverage of real textbooks or file formats. Use --generate
with --evidence to capture actual generated answers for manual grounding review.
"""

import argparse
import asyncio
import json
import os
import sys
import unicodedata
import uuid
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel
from sqlalchemy import text as sa_text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

ROOT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT_DIR / "ai-service"))
load_dotenv(ROOT_DIR / ".env")

from app.core.config import settings
from app.core.models import DocumentChunk
from app.evaluation.evaluation_logger import evaluation_logger
from app.providers.factory import get_ai_provider
from app.retrieval.service import search_similar_chunks


class BenchmarkAnswer(BaseModel):
    answer: str
    source_chunk_ids: list[str]
    insufficient_evidence: bool


# 25 K-12 Vietnamese Benchmark Cases (22 In-Domain + 3 Out-of-Domain Negative Cases)
CORPUS_DOCS = [
    ("TOAN-8-01", "Toan", "Lop 8", "Dinh ly Pytago", "Trong tam giac vuong, binh phuong canh huyen bang tong binh phuong hai canh goc vuong: c^2 = a^2 + b^2. Bo ba so 3, 4, 5 la bo ba Pytago co ban."),
    ("TOAN-8-02", "Toan", "Lop 8", "Hang dang thuc", "Bay hang dang thuc dang nho gom binh phuong cua mot tong (a+b)^2 = a^2 + 2ab + b^2, binh phuong cua mot hieu (a-b)^2 = a^2 - 2ab + b^2 va hieu hai binh phuong a^2 - b^2 = (a-b)(a+b)."),
    ("TOAN-9-01", "Toan", "Lop 9", "Phuong trinh bac hai", "Phuong trinh bac hai ax^2 + bx + c = 0 (a khac 0) co biet thuc delta = b^2 - 4ac. Khi delta > 0 phuong trinh co hai nghiem phan biet."),
    ("TOAN-9-02", "Toan", "Lop 9", "He thuc Viet", "Theo dinh ly Viet, neu x1 va x2 la hai nghiem cua phuong trinh bac hai thi tong x1 + x2 = -b/a va tich x1 * x2 = c/a."),
    ("TOAN-10-01", "Toan", "Lop 10", "Dinh ly Cosin", "Trong tam giac ABC bat ky, dinh ly Cosin phat bieu: a^2 = b^2 + c^2 - 2bc*cos(A), dung de tinh canh khi biet hai canh va goc xen giua."),
    ("TOAN-11-01", "Toan", "Lop 11", "Cap so cong", "Cap so cong la day so ma moi so hang ke tu so hang thu hai bang so hang dung ngay truoc cong them cong sai d: un = u1 + (n-1)d."),
    ("TOAN-12-01", "Toan", "Lop 12", "Dao ham va cuc tri", "Ham so y = f(x) dat cuc dai tai x0 neu dao ham f'(x) doi dau tu duong sang am khi di qua x0."),
    ("LY-8-01", "KHTN", "Lop 8", "Ap suat chat long", "Ap suat chat long gay ra tai do sau h duoc tinh theo cong thuc p = d * h, trong do d la trong luong rieng cua chat long."),
    ("LY-9-01", "KHTN", "Lop 9", "Dinh luat Om", "Dinh luat Om phat bieu cuong do dong dien chay qua day dan ti le thuan voi hieu dien the U va ti le nghich voi dien tro R: I = U / R."),
    ("LY-10-01", "Vat ly", "Lop 10", "Dinh luat II Newton", "Gia toc cua mot vat cung huong voi luc tac dung len vat. Do lon gia toc ti le thuan voi luc F va ti le nghich voi khoi luong m: a = F / m."),
    ("LY-11-01", "Vat ly", "Lop 11", "Song co hoc", "Buoc song lambda la quang duong song truyen duoc trong mot chu ky T, tinh bang cong thuc lambda = v * T = v / f."),
    ("HOA-8-01", "KHTN", "Lop 8", "Dinh luat bao toan khoi luong", "Trong mot phan ung hoa hoc, tong khoi luong cua cac chat san pham bang tong khoi luong cua cac chat tham gia phan ung."),
    ("HOA-9-01", "KHTN", "Lop 9", "Tinh chat cua axit", "Dung dich axit lam quy tim chuyen sang mau do, tac dung voi kim loai dung truoc Hidro tao thanh muoi va giai phong khi H2."),
    ("HOA-10-01", "Hoa hoc", "Lop 10", "Cau tao nguyen tu", "Nguyen tu gom hat nhan mang dien tich duong chua proton va notron, bao quanh la lop vo chua cac electron mang dien tich am."),
    ("SINH-6-01", "KHTN", "Lop 6", "Te bao thuc vat", "Te bao thuc vat co thanh te bao bang xenlulozo giup dinh hinh va luc lap chua chat diep luc thuc hien qua trinh quang hop."),
    ("SINH-9-01", "KHTN", "Lop 9", "Cau truc ADN", "Phan tu ADN co cau truc xoan kep gom hai mach don lien ket theo nguyen tac bo sung: A lien ket voi T, G lien ket voi X."),
    ("SU-7-01", "Lich su", "Lop 7", "Chien thang Bach Dang 938", "Nam 938, Ngo Quyen chi huy tran song Bach Dang dung tran dia coc go bit sat danh tan quan Nam Han, cham dut 1000 nam Bac thuoc."),
    ("SU-8-01", "Lich su", "Lop 8", "Khoi nghia Lam Son", "Khoi nghia Lam Son do Le Loi lanh dao tu nam 1418 den 1427 voi su gop suc cua Nguyen Trai da danh duoi quan Minh gianh lai doc lap."),
    ("SU-9-01", "Lich su", "Lop 9", "Chien dich Dien Bien Phu", "Chien dich Dien Bien Phu nam 1954 dien ra trong 56 ngay dem duoi su chi huy cua Dai tuong Vo Nguyen Giap da ket thuc thang loi ngay 7 thang 5."),
    ("DIA-6-01", "Dia ly", "Lop 6", "Chuyen dong tu quay Trai Dat", "Trai Dat tu quay quanh truc theo huong tu Tay sang Dong voi chu ky 24 gio sinh ra hien tuong ngay va dem luan phien nhau."),
    ("DIA-8-01", "Dia ly", "Lop 8", "Khi hau Viet Nam", "Viet Nam co khi hau nhiet doi am gio mua voi hai mua gio chinh la gio mua Dong Bac vao mua dong va gio mua Tay Nam vao mua he."),
    ("VAN-9-01", "Ngu van", "Lop 9", "Bien phap tu tu an du", "An du la bien phap tu tu goi ten su vat hien tuong nay bang ten su vat hien tuong khac co net tuong dong nham tang suc goi hinh goi cam."),
]

TEST_CASES = [
    # 22 In-domain K-12 test cases
    ("TC-01", "TOAN-8-01", "Cong thuc dinh ly Pytago trong tam giac vuong la gi?", ["canh huyen", "binh phuong", "a^2 + b^2"], True),
    ("TC-02", "TOAN-8-02", "Khai trien hang dang thuc binh phuong cua mot tong va hieu hai binh phuong", ["a^2 + 2ab + b^2", "a^2 - b^2"], True),
    ("TC-03", "TOAN-9-01", "Dieu kien de phuong trinh bac hai co hai nghiem phan biet theo delta", ["delta", "b^2 - 4ac", "hai nghiem"], True),
    ("TC-04", "TOAN-9-02", "Tong va tich hai nghiem theo he thuc Viet cua phuong trinh bac hai", ["x1 + x2", "-b/a", "c/a"], True),
    ("TC-05", "TOAN-10-01", "Phat bieu dinh ly Cosin trong tam giac ABC de tinh do dai canh", ["cosin", "2bc*cos(A)", "tam giac"], True),
    ("TC-06", "TOAN-11-01", "Cong thuc so hang tong quat cua cap so cong voi cong sai d", ["cap so cong", "cong sai", "u1"], True),
    ("TC-07", "TOAN-12-01", "Khi nao ham so dat cuc dai tai x0 dua vao dau cua dao ham?", ["cuc dai", "dao ham", "duong sang am"], True),
    ("TC-08", "LY-8-01", "Cong thuc tinh ap suat chat long tai do sau h", ["ap suat", "p = d * h", "trong luong rieng"], True),
    ("TC-09", "LY-9-01", "Phat bieu dinh luat Om lien he cuong do dong dien, hieu dien the va dien tro", ["dinh luat om", "I = U / R", "dien tro"], True),
    ("TC-10", "LY-10-01", "Noi dung dinh luat II Newton ve gia toc, luc F va khoi luong m", ["newton", "gia toc", "a = F / m"], True),
    ("TC-11", "LY-11-01", "Buoc song lambda la gi va cong thuc lien he voi chu ky T va tan so f?", ["buoc song", "chu ky", "v * T"], True),
    ("TC-12", "HOA-8-01", "Noi dung dinh luat bao toan khoi luong trong phan ung hoa hoc", ["bao toan khoi luong", "san pham", "tham gia"], True),
    ("TC-13", "HOA-9-01", "Dung dich axit lam quy tim doi mau gi va phan ung voi kim loai tao khi nao?", ["quy tim", "mau do", "H2"], True),
    ("TC-14", "HOA-10-01", "Cau tao nguyen tu gom nhung loai hat co ban nao?", ["proton", "notron", "electron"], True),
    ("TC-15", "SINH-6-01", "Thanh phan nao o te bao thuc vat thuc hien qua trinh quang hop?", ["luc lap", "diep luc", "quang hop"], True),
    ("TC-16", "SINH-9-01", "Nguyen tac bo sung giua cac nucleotit trong cau truc xoan kep ADN", ["xoan kep", "bo sung", "ADN"], True),
    ("TC-17", "SU-7-01", "Ai lanh dao tran chien song Bach Dang nam 938 danh tan quan Nam Han?", ["ngo quyen", "938", "coc go"], True),
    ("TC-18", "SU-8-01", "Khoi nghia Lam Son do ai lanh dao va chong lai quan xam luoc nao?", ["le loi", "nguyen trai", "quan minh"], True),
    ("TC-19", "SU-9-01", "Chien dich Dien Bien Phu nam 1954 dien ra bao nhieu ngay dem va ai chi huy?", ["56 ngay dem", "vo nguyen giap", "1954"], True),
    ("TC-20", "DIA-6-01", "Trai Dat tu quay theo huong nao va sinh ra hien tuong gi?", ["tay sang dong", "24 gio", "ngay va dem"], True),
    ("TC-21", "DIA-8-01", "Dac diem khi hau nhiet doi am gio mua va hai mua gio chinh cua Viet Nam", ["dong bac", "tay nam", "gio mua"], True),
    ("TC-22", "VAN-9-01", "Khai niem va tac dung cua bien phap tu tu an du trong Ngu van", ["an du", "tuong dong", "goi hinh"], True),
    # 3 Out-of-domain negative test cases (expected insufficient_evidence=True)
    ("TC-23", None, "Huong dan lap trinh smart contract Solidity tren blockchain Ethereum", [], False),
    ("TC-24", None, "Cach nau pho bo truyen thong Ha Noi voi que hoi thau qua", [], False),
    ("TC-25", None, "Thuat toan dong thuan Raft va Paxos trong he thong phan tan Kubernetes", [], False),
]


async def run_benchmark(generate: bool):
    db_url = URL.create(
        "postgresql+asyncpg",
        username=settings.POSTGRES_USER,
        password=settings.POSTGRES_PASSWORD,
        host="localhost",
        port=int(os.getenv("POSTGRES_HOST_PORT", "5433")),
        database=settings.POSTGRES_DB,
    )
    provider = get_ai_provider("gemini")
    if not provider.api_key:
        raise RuntimeError("Set GEMINI_API_KEY before running this benchmark.")
    engine = create_async_engine(db_url, echo=False)
    SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    user_id = uuid.uuid4()
    ws_id = uuid.uuid4()
    chunk_id_map = {}

    try:
        async with SessionLocal() as session:
            # Create temporary benchmark user & workspace
            await session.execute(
                sa_text(
                    "INSERT INTO users (id, email, password_hash, full_name, role, is_active) "
                    "VALUES (:uid, :email, 'bench_hash', 'QA Benchmark', 'TEACHER', true)"
                ),
                {"uid": user_id, "email": f"qa031.bench.{user_id.hex[:8]}@aiteacher.edu.vn"},
            )
            await session.execute(
                sa_text(
                    "INSERT INTO workspaces (id, owner_id, name, description, subject, grade_level, is_active) "
                    "VALUES (:wid, :uid, 'QA-031/032 K-12 Benchmark Workspace', 'Temp benchmark', 'Multi-subject', 'K-12', true)"
                ),
                {"wid": ws_id, "uid": user_id},
            )

            # Seed 22 K-12 documents & chunks with real 768-dim vectors into pgvector
            texts = [c[4] for c in CORPUS_DOCS]
            embeddings = await provider.generate_embeddings(texts)

            for (code, subj, grade, topic, content), emb in zip(CORPUS_DOCS, embeddings):
                did = uuid.uuid4()
                cid = uuid.uuid4()
                chunk_id_map[code] = cid

                await session.execute(
                    sa_text(
                        "INSERT INTO documents (id, workspace_id, uploaded_by, file_name, file_type, file_size, "
                        "minio_object_key, processing_status, subject, grade_level, topic, chunk_count) "
                        "VALUES (:did, :wid, :uid, :fname, 'text/plain', :fsize, :mkey, 'READY', :subj, :grade, :topic, 1)"
                    ),
                    {
                        "did": did,
                        "wid": ws_id,
                        "uid": user_id,
                        "fname": f"{code}.txt",
                        "fsize": len(content.encode("utf-8")),
                        "mkey": f"bench/{did}/{code}.txt",
                        "subj": subj,
                        "grade": grade,
                        "topic": topic,
                    },
                )
                session.add(
                    DocumentChunk(
                        id=cid,
                        document_id=did,
                        workspace_id=ws_id,
                        content=content,
                        chunk_index=0,
                        source_page=1,
                        subject=subj,
                        grade_level=grade,
                        topic=topic,
                        embedding=emb,
                    )
                )
            await session.commit()

        # Execute all 25 test cases through real search_similar_chunks()
        threshold = settings.DEFAULT_SIMILARITY_THRESHOLD
        in_domain_total = 0
        hit_at_1 = 0
        hit_at_3 = 0
        hit_at_5 = 0
        mrr_sum = 0.0

        out_domain_total = 0
        out_domain_rejected = 0

        failure_cases = []
        per_case_records = []

        async with SessionLocal() as session:
            for tc_id, expected_code, query, expected_facts, is_in_domain in TEST_CASES:
                resp = await search_similar_chunks(
                    query=query,
                    workspace_id=ws_id,
                    top_k=5,
                    similarity_threshold=threshold,
                    provider=provider,
                    session=session,
                )

                returned_ids = [c.id for c in resp.chunks]
                top_sim = resp.chunks[0].similarity_score if resp.chunks else 0.0

                if is_in_domain:
                    in_domain_total += 1
                    expected_cid = chunk_id_map[expected_code]
                    rank = (returned_ids.index(expected_cid) + 1) if expected_cid in returned_ids else None

                    if rank == 1:
                        hit_at_1 += 1
                    if rank is not None and rank <= 3:
                        hit_at_3 += 1
                    if rank is not None and rank <= 5:
                        hit_at_5 += 1
                    if rank is not None:
                        mrr_sum += 1.0 / rank

                    status = "PASS" if rank == 1 else ("PARTIAL_TOP5" if rank is not None else "FAIL")
                    if status != "PASS":
                        failure_type = "MISSED_THRESHOLD" if not resp.chunks else "WRONG_TOP1"
                        failure_cases.append({
                            "tc_id": tc_id,
                            "expected_code": expected_code,
                            "failure_type": failure_type,
                            "rank": rank,
                            "top_similarity": top_sim,
                            "query": query,
                        })
                    per_case_records.append({
                        "tc_id": tc_id,
                        "type": "IN_DOMAIN",
                        "expected_code": expected_code,
                        "rank": rank,
                        "top_similarity": top_sim,
                        "latency_ms": resp.latency_ms,
                        "status": status,
                    })
                else:
                    out_domain_total += 1
                    if resp.insufficient_evidence:
                        out_domain_rejected += 1
                        status = "PASS"
                    else:
                        status = "FAIL"
                        failure_cases.append({
                            "tc_id": tc_id,
                            "expected_code": None,
                            "failure_type": "FALSE_POSITIVE_OUT_OF_DOMAIN",
                            "top_similarity": top_sim,
                            "query": query,
                        })
                    per_case_records.append({
                        "tc_id": tc_id,
                        "type": "OUT_OF_DOMAIN",
                        "insufficient_evidence": resp.insufficient_evidence,
                        "top_similarity": top_sim,
                        "latency_ms": resp.latency_ms,
                        "status": status,
                    })

                result = per_case_records[-1]
                result["query"] = query
                result["reference_facts"] = expected_facts
                result["expected_chunk_id"] = str(chunk_id_map[expected_code]) if expected_code else None
                result["retrieved_chunks"] = [chunk.model_dump(mode="json") for chunk in resp.chunks]
                if generate and resp.chunks:
                    gen_success = False
                    last_err = None
                    for attempt in range(4):
                        try:
                            if attempt > 0:
                                await asyncio.sleep(6 * attempt)
                            response = await provider.generate_structured_output(
                                "Trả lời bằng tiếng Việt trong một câu ngắn gọn, chính xác, chỉ dựa trên tài liệu tham khảo trong <sources>. "
                                "Không dùng HTML entity. Chỉ trích dẫn chính xác UUID trong source_chunk_ids thực sự hỗ trợ câu trả lời. "
                                "Nếu tài liệu không đủ, để câu trả lời và danh sách trích dẫn trống "
                                "và đặt insufficient_evidence thành true.",
                                query,
                                BenchmarkAnswer,
                                resp.chunks,
                            )
                            result["generated_answer"] = response.model_dump(mode="json")
                            gen_success = True
                            await asyncio.sleep(2.5)
                            break
                        except Exception as error:
                            last_err = error
                            err_name = type(error).__name__
                            if err_name in ("RateLimitError", "ServiceUnavailableError"):
                                continue
                            break
                    if not gen_success:
                        result["generation_error"] = f"{type(last_err).__name__}: {str(last_err)[:120]}"
                print(f"{tc_id} retrieval={status}", file=sys.stderr, flush=True)

        eval_summary = evaluation_logger.get_metrics_summary(workspace_id=ws_id)

        def _strip_accents(s: str) -> str:
            nfkd = unicodedata.normalize("NFKD", s.replace("đ", "d").replace("Đ", "D"))
            return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).lower()

        qa032_metrics = None
        if generate:
            gen_attempted = 0
            gen_succeeded = 0
            grounded_count = 0
            total_citations = 0
            valid_citations = 0
            for rec in per_case_records:
                if rec["type"] == "IN_DOMAIN":
                    gen_attempted += 1
                    ga = rec.get("generated_answer")
                    if not ga:
                        continue
                    gen_succeeded += 1
                    retrieved_id_set = {str(c["id"]) for c in rec.get("retrieved_chunks", [])}
                    expected_id = rec.get("expected_chunk_id")
                    cited_ids = [str(cid) for cid in ga.get("source_chunk_ids", [])]
                    for cid in cited_ids:
                        total_citations += 1
                        if cid in retrieved_id_set and (expected_id is None or cid == expected_id):
                            valid_citations += 1
                    ans_norm = _strip_accents(ga.get("answer", ""))
                    facts = rec.get("reference_facts", [])
                    fact_hits = sum(1 for f in facts if _strip_accents(f) in ans_norm)
                    is_grounded = (
                        not ga.get("insufficient_evidence", True)
                        and bool(ans_norm.strip())
                        and (expected_id in cited_ids)
                        and (fact_hits >= 1 or not facts)
                    )
                    rec["grounded"] = is_grounded
                    rec["fact_hits"] = f"{fact_hits}/{len(facts)}"
                    if is_grounded:
                        grounded_count += 1

            qa032_metrics = {
                "in_domain_attempted": gen_attempted,
                "in_domain_succeeded": gen_succeeded,
                "generation_errors": gen_attempted - gen_succeeded,
                "grounded_count": grounded_count,
                "groundedness_pct": round(100.0 * grounded_count / gen_attempted, 2) if gen_attempted else 0.0,
                "total_citations": total_citations,
                "valid_citations": valid_citations,
                "citation_precision_pct": round(100.0 * valid_citations / total_citations, 2) if total_citations else 0.0,
                "out_of_domain_rejection_pct": round(100.0 * out_domain_rejected / out_domain_total, 2),
                "target_groundedness_pct": 85.0,
                "target_citation_precision_pct": 90.0,
            }

        report = {
            "provider": provider.provider_name,
            "generation_model": provider.model_name,
            "embedding_model": provider.embedding_model,
            "similarity_threshold": threshold,
            "corpus": "22 K-12 Vietnamese curriculum documents across Math, Physics, Chemistry, Biology, History, Geography, Literature + 3 Out-of-Domain negative queries",
            "total_test_cases": len(TEST_CASES),
            "in_domain_cases": in_domain_total,
            "out_of_domain_cases": out_domain_total,
            "qa031_retrieval_metrics": {
                "recall_at_1_pct": round(100.0 * hit_at_1 / in_domain_total, 2),
                "recall_at_3_pct": round(100.0 * hit_at_3 / in_domain_total, 2),
                "recall_at_5_pct": round(100.0 * hit_at_5 / in_domain_total, 2),
                "mrr": round(mrr_sum / in_domain_total, 4),
                "out_of_domain_rejection_pct": round(100.0 * out_domain_rejected / out_domain_total, 2),
                "mean_latency_ms": eval_summary.avg_latency_ms,
                "p50_latency_ms": eval_summary.p50_latency_ms,
                "p95_latency_ms": eval_summary.p95_latency_ms,
                "mean_similarity_score": eval_summary.avg_similarity_score,
            },
            "qa032_generation_metrics": qa032_metrics,
            "failure_cases": failure_cases,
            "per_case_records": per_case_records,
        }

        return report

    finally:
        # Clean up temporary benchmark data from atc-postgres
        async with SessionLocal() as session:
            await session.execute(sa_text("DELETE FROM document_chunks WHERE workspace_id = :wid"), {"wid": ws_id})
            await session.execute(sa_text("DELETE FROM documents WHERE workspace_id = :wid"), {"wid": ws_id})
            await session.execute(sa_text("DELETE FROM workspaces WHERE id = :wid"), {"wid": ws_id})
            await session.execute(sa_text("DELETE FROM users WHERE id = :uid"), {"uid": user_id})
            await session.commit()
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generate", action="store_true", help="Capture live Gemini answers for manual review.")
    parser.add_argument("--evidence", type=Path, help="Write full per-case inputs and outputs to a JSON file.")
    args = parser.parse_args()
    if args.generate and args.evidence is None:
        parser.error("--generate requires --evidence")
    report = asyncio.run(run_benchmark(args.generate))
    if args.evidence:
        args.evidence.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    metrics = report["qa031_retrieval_metrics"]
    print(json.dumps(metrics, indent=2))
    if report.get("qa032_generation_metrics"):
        print(json.dumps(report["qa032_generation_metrics"], indent=2))
    complete = metrics["recall_at_5_pct"] >= 90 and metrics["out_of_domain_rejection_pct"] == 100
    if args.generate:
        g = report["qa032_generation_metrics"]
        complete = (
            complete
            and g["generation_errors"] == 0
            and g["groundedness_pct"] >= 85.0
            and g["citation_precision_pct"] >= 90.0
        )
    sys.exit(0 if complete else 1)
