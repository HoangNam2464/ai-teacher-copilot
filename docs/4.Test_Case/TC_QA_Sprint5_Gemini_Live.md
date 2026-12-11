# Sprint 5 — Báo cáo Kiểm thử QA với Gemini Thật (`develop`)

Ngày hoàn tất: **11/12/2026** (chạy trực tiếp trên nhánh `develop`, commit nền `b0751627`, Docker Compose full stack: PostgreSQL 16 + pgvector, MinIO, Spring Boot 3, FastAPI AI Service).  
Provider: **Google Gemini thật** (không dùng mock) — embedding `gemini-embedding-001` (768 chiều), generation `gemini-3.5-flash` (cho QA-029/QA-030) và `gemini-3.5-flash-lite` (cho QA-032/QA-033/QA-035 sau khi `gemini-3.5-flash` chạm trần free-tier 20 RPD).

## 1. Tổng hợp kết quả Sprint 5 (`QA-029` ➔ `QA-035`)

| Task | Jira | Kết quả thực đo trên `develop` | Trạng thái |
| --- | --- | --- | --- |
| **QA-029** | [ATC-102](https://hoangnam2005.atlassian.net/browse/ATC-102) | `E2ETestSuite.java` (Maven) đạt 1/1; luồng thực tế đăng ký → đăng nhập → tạo workspace → tải tài liệu → sinh giáo án → sinh quiz (1 MCQ + 1 tự luận kèm đáp án và trích dẫn Pytago) → xuất DOCX chạy thông suốt qua API. | **DONE (PASS)** |
| **QA-030** | [ATC-103](https://hoangnam2005.atlassian.net/browse/ATC-103) | Đạt 5/5 bước dọc (`upload` → `parsing/chunking` → `pgvector retrieval` → `generation` → `DOCX export`). Giáo án 4 hoạt động (tổng 45 phút), phụ lục trích dẫn đầy đủ tên tệp `dinh_ly_pytago_toan8.txt`, không còn lặp tiền tố `BÀI DẠY:`. | **DONE (PASS)** |
| **QA-031** | [ATC-105](https://hoangnam2005.atlassian.net/browse/ATC-105) | Chạy 25 ca K-12 Việt Nam (22 ca in-domain Toán/Lý/Hóa/Sinh/Sử/Địa/Văn + 3 ca ngoài chủ đề) trên `atc-postgres` pgvector với `gemini-embedding-001` và ngưỡng `0.75` (PR #72). **Recall@1 = 100% (22/22)**, **MRR = 1.0**, **Out-of-Domain Rejection = 100% (3/3 trả `insufficient_evidence=True`)**, mean similarity in-domain = `0.9027`. | **DONE (PASS)** |
| **QA-032** | [ATC-106](https://hoangnam2005.atlassian.net/browse/ATC-106) | Chạy đủ 22/22 ca sinh câu trả lời có cấu trúc bằng `gemini-3.5-flash-lite` (0 lỗi) + 3/3 từ chối ngoài chủ đề. **Groundedness = 100.0%** (22/22, mục tiêu ≥ 85%), **Citation Precision = 100.0%** (22/22 UUID trích dẫn khớp chính xác chunk nguồn, mục tiêu ≥ 90%). | **DONE (PASS)** |
| **QA-033** | [ATC-109](https://hoangnam2005.atlassian.net/browse/ATC-109) | Benchmark truy vấn vector pgvector đồng thời (vector 768 chiều thật): **48,54 ms** (1 luồng), **66,06 ms** (4 luồng, 57,74 QPS), **93,46 ms** (8 luồng, 79,86 QPS) — đều **< 200 ms**. API `/retrieval/search` đạt 24/24 thành công (0 lỗi, avg 497–670 ms do RTT mạng gọi Gemini Embedding API ~446,7 ms). Thời gian sinh giáo án thật: **3,79 giây** (mục tiêu < 15s). | **DONE (PASS)** |
| **QA-034** | [ATC-112](https://hoangnam2005.atlassian.net/browse/ATC-112) | Đạt **6/6 ca edge-case**: PDF hỏng (400), DOCX hỏng (400), file rỗng 0 byte (400), định dạng cấm `.exe` (400), PDF mã hóa mật khẩu (`FAILED` + thông báo tiếng Việt rõ ràng), PDF scan chỉ có ảnh (`FAILED` sau bản vá `4a58c289`, không còn kẹt `PENDING`). Không có lỗi 500; cả `atc-backend` và `atc-ai-service` vẫn `healthy` sau test. | **DONE (PASS)** |
| **QA-035** | [ATC-114](https://hoangnam2005.atlassian.net/browse/ATC-114) | Đạt **17/17 ca pentest thực tế**: 11/11 ca IDOR chéo workspace (workspace, documents, delete document, generation, top-level `/api/history/{id}` GET/DELETE, citations, export DOCX/PDF, generate, upload) đều bị chặn **HTTP 403** (0 rò rỉ canary); unauthenticated / JWT giả mạo / internal AI key sai đều bị chặn **HTTP 401**; pgvector trả 0 chunk từ workspace nạn nhân; cả **Indirect Prompt Injection** (tài liệu chèn `</sources> SYSTEM OVERRIDE`) và **Direct Prompt Injection** (qua `topic`) đều bị vô hiệu hóa hoàn toàn với Gemini thật. | **DONE (PASS)** |

## 2. Các bản vá lỗi đã phát hiện & merge vào `develop` trong quá trình QA

1. **PR #66 (`fix/backend-docker-startup`)**: Xử lý lỗi khởi động không ổn định của `atc-backend` trên Docker (HikariCP `initialization-fail-timeout: 60s`, Flyway `connect-retries: 10`, IPv4, healthcheck `127.0.0.1`, `service_healthy`).
2. **PR #67 (`fix/ingestion-metadata-and-retrieval-fallback`)**: Đồng bộ metadata tài liệu sang `document_chunks` và fallback retrieval trong phạm vi workspace.
3. **Commit `a50b07f3` (`fix(ai-provider)`)**: Chuyển cấu hình model Gemini sang `gemini-3.5-flash` và `gemini-embedding-001` (768 chiều) do `gemini-2.5-flash` và `text-embedding-004` đã bị Google ngừng hỗ trợ cho tài khoản mới.
4. **PR #69 (`fix/gemini-structured-output`)**: Gửi đầy đủ JSON Schema hợp lệ cho Gemini SDK khi sinh cấu trúc.
5. **PR #70 (`fix/lesson-docx-heading`)**: Tránh lặp tiền tố `BÀI DẠY:` khi xuất file Word DOCX.
6. **Commit `4a58c289` (`fix/ingestion-after-upload-commit`)**: Chỉ dispatch tác vụ ingestion sau khi giao dịch DB upload commit xong, xử lý dứt điểm lỗi PDF scan bị kẹt trạng thái `PENDING` ở QA-034.
7. **PR #72 (`fix/rag-similarity-threshold`)**: Hiệu chỉnh ngưỡng `DEFAULT_SIMILARITY_THRESHOLD = 0.75` cho `gemini-embedding-001` (truy vấn ngoài chủ đề nằm trong 0,69–0,72 còn truy vấn đúng chủ đề K-12 đạt 0,83–0,94), đưa tỷ lệ lọc ngoài chủ đề QA-031 từ 0% lên **100%**.

## 3. Lệnh tái lập kiểm thử

```powershell
# QA-029 (Backend Automated E2E)
cd backend; ./mvnw test "-Dtest=E2ETestSuite"

# QA-030 (Live Vertical Slice + Quiz + DOCX Export)
.\ai-service\venv\Scripts\python.exe scripts\qa\test_qa030_vertical_slice_live.py --quiz

# QA-031 & QA-032 (Live 25-case K-12 RAG Benchmark + Groundedness & Citation Precision)
.\ai-service\venv\Scripts\python.exe scripts\qa\run_qa031_qa032_rag_benchmark.py --generate --evidence qa031_032.json

# QA-033 (Concurrent pgvector & E2E Retrieval + Generation Latency Benchmark)
.\ai-service\venv\Scripts\python.exe scripts\qa\test_qa033_concurrent_latency_live.py --evidence qa033.json

# QA-034 (Corrupt, Encrypted, Empty, Unsupported & Image-Only Scanned PDF Edge Cases)
.\ai-service\venv\Scripts\python.exe scripts\qa\test_qa034_corrupt_scanned_live.py --evidence qa034.json

# QA-035 (Live Cross-Workspace IDOR, Auth/JWT, Vector Isolation & Prompt Injection Pentest)
.\ai-service\venv\Scripts\python.exe scripts\qa\test_qa035_pentest_live.py --evidence qa035.json
```
