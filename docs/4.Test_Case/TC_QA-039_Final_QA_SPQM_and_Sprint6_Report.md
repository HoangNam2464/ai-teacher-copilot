# Báo Cáo Tổng Kết Chất Lượng Phần Mềm (SPQM) & Nghiệm Thu Sprint 6 (`[QA-036]` ➔ `[QA-041]`)

> **Ngày hoàn tất**: 11/12/2026 | **Môi trường kiểm chứng**: Cụm Production 5-Container (`atc-prod` qua `https://localhost`, TLS 1.3, PostgreSQL 16 + pgvector, MinIO, Spring Boot 3, FastAPI AI Service) + **Google Gemini thật** (`gemini-embedding-001` 768 chiều & `gemini-3.5-flash` / `gemini-3.5-flash-lite`).

---

## 1. Tổng Kết Kiểm Thử Hạ Tầng Production & DR (`QA-036`, `QA-037`, `QA-038`)

| Mã QA | Jira | Hạng mục kiểm thử thực tế | Kết quả đo | Kết luận |
| --- | --- | --- | :---: | :---: |
| **QA-036** | [ATC-117](https://hoangnam2005.atlassian.net/browse/ATC-117) | Khởi chạy 5 container (`postgres`, `minio`, `ai-service`, `backend`, `nginx`); giới hạn CPU/RAM; non-root UID (`10001` / `101`); không chứa `mvn`/`gcc`; 0 cổng public trên 4 service nội bộ; DNS nội bộ `atc-prod-network`. | **26 / 26** | **PASS** |
| **QA-037** | [ATC-119](https://hoangnam2005.atlassian.net/browse/ATC-119) | HTTP `:80` ➔ `301` HTTPS `:443`; TLS 1.3 (`TLS_AES_256_GCM_SHA384`); SPA deep-links; `/api/v3/api-docs` (68 paths) & Swagger UI; CORS chặn origin lạ (`403`); Grade-A Security Headers (`HSTS`, `CSP`, `X-Frame-Options: DENY`, `nosniff`, ẩn version Nginx). | **12 / 12** | **PASS** |
| **QA-038** | [ATC-122](https://hoangnam2005.atlassian.net/browse/ATC-122) | Chạy `backup_db.sh` nén `.sql.gz` + `minio_objects_*.tar.gz` + `SHA256SUMS.txt`; chạy `restore_db.sh` sang DB trắng & boot MinIO trắng độc lập: khớp 100% số dòng 6 bảng, chỉ mục HNSW 768 chiều (`0.000000|768`) và khớp 100% SHA-256 tệp S3. | **6 / 6** | **PASS** |

---

## 2. Ma Trận Nghiệm Thu 11 Tính Năng MVP & Kịch Bản Demo (`QA-040`, `QA-041`)

Thực thi trực tiếp từ đầu đến cuối qua cổng HTTPS Production (`https://localhost/api`) bằng [test_qa040_qa041_mvp_acceptance_and_demo.py](file:///d:/DU_AN_2026/Python/ai-teacher-copilot/scripts/qa/test_qa040_qa041_mvp_acceptance_and_demo.py):

| Mã | Tính năng MVP | Thời gian | Bằng chứng nghiệm thu thực tế | Kết quả |
| --- | --- | :---: | --- | :---: |
| **MVP-01** | Authentication & User Profile | 3.680,8 ms | Đăng ký (`201`), kích hoạt, đăng nhập JWT (`200`), đọc/cập nhật hồ sơ `/users/me` (`200`). | **PASS** |
| **MVP-02** | Teacher Workspace & Isolation | 208,8 ms | Tạo workspace Toán 8, liệt kê (`200`), giáo viên khác truy cập chéo bị chặn `403 Forbidden`. | **PASS** |
| **MVP-03** | Document Upload & MinIO KB | 75,0 ms | Tải tệp `SGK_Toan8_Dinh_Ly_Pytago.txt` lên MinIO bucket `documents`, lưu metadata DB. | **PASS** |
| **MVP-04** | Parsing, Chunking & pgvector | 1.606,9 ms | Bóc tách bất đồng bộ, sinh vector 768 chiều qua `gemini-embedding-001`, chuyển `READY`. | **PASS** |
| **MVP-05** | RAG Retrieval & Guardrail | 1.162,6 ms | Truy vấn ngoài chủ đề (*Solidity Blockchain*) trả `422` (`insufficient_evidence`), không bịa đặt. | **PASS** |
| **MVP-06** | AI Lesson Planner (45 phút) | 14.179,1 ms | Sinh giáo án *"Định lí Pytago và ứng dụng"* gồm 4 hoạt động sư phạm có cấu trúc chuẩn. | **PASS** |
| **MVP-07** | Quiz Generator + Bloom | 6.968,8 ms | Sinh đề kiểm tra gồm MCQ + Tự luận, gắn đủ nhãn nhận thức Bloom (`Understand`, `Apply`, `Analyze`). | **PASS** |
| **MVP-08** | Assessment Rubric Generator | 8.699,5 ms | Sinh ma trận thang điểm đánh giá thực hành Pytago (`200 OK`). | **PASS** |
| **MVP-09** | Citation Traceability | 40,8 ms | Truy vết trích dẫn ngược về đúng tệp nguồn `SGK_Toan8_Dinh_Ly_Pytago.txt` & chunk gốc. | **PASS** |
| **MVP-10** | Inline Edit, Regenerate & Tree | 234,1 ms | Sửa inline & duyệt `APPROVED` (`200`), tái tạo phiên bản v2, truy vấn lịch sử & cây phiên bản (`200`). | **PASS** |
| **MVP-11** | Word (DOCX) & PDF Export | 280,8 ms | Xuất Giáo án DOCX (`5.004 B`) & PDF (`30.332 B`); Phiếu Quiz Học sinh DOCX (`3.514 B`) & Đáp án GV PDF (`25.373 B`). | **PASS** |

---

## 3. Báo Cáo Chất Lượng Toàn Dự Án — SPQM Summary (`QA-039` / `ATC-126`)

| Nhóm chỉ số chất lượng | Mục tiêu đề ra | Kết quả đạt được | Tham chiếu |
| --- | :---: | :---: | --- |
| **AI Service Unit & Domain Tests (`pytest`)** | 100% Pass | **281 / 281 Pass** | `ai-service/tests/` |
| **Backend Automated E2E & Integration (`mvnw test`)** | 100% Pass | **Pass (`@ActiveProfiles("test")`)** | `E2ETestSuite.java` |
| **RAG Retrieval Recall@1 / MRR (25 ca K-12)** | Recall@5 ≥ 90% | **Recall@1 = 100%, MRR = 1.0** | `TC_QA_Sprint5_Gemini_Live.md` |
| **Out-of-Domain Hallucination Rejection** | 100% | **100% (`insufficient_evidence=True`)** | PR #72 (`threshold = 0.75`) |
| **RAG Groundedness & Citation Precision** | ≥ 85% / ≥ 90% | **100.0% / 100.0% (22/22 ca)** | `QA-032` |
| **Độ trễ truy vấn pgvector đồng thời (1–8 luồng)** | < 200 ms | **48,54 ms – 93,46 ms** | `QA-033` |
| **Thời gian sinh giáo án 45 phút (Gemini thật)** | < 15 giây | **3,79s – 14,18s** | `QA-033`, `QA-040` |
| **Kiểm thử xâm nhập IDOR & Prompt Injection** | 0 rò rỉ dữ liệu | **17 / 17 ca Pass (403/401)** | `QA-035` |
| **An toàn Container, Mạng & Sao lưu Khôi phục** | Grade-A, 100% DR | **44 / 44 kiểm tra Pass** | `QA-036`, `QA-037`, `QA-038` |
| **Nghiệm thu Chức năng Cốt lõi MVP** | 11 / 11 Features | **11 / 11 Features Pass (100%)** | `QA-040`, `QA-041` |
