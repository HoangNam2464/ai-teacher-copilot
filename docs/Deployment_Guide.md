# AI Teacher Copilot — Hướng Dẫn Triển Khai DevOps & Bảng Tra Cứu Biến Môi Trường (`[OPS-012]`)

> **Phạm vi**: Triển khai 1-Click Production (`docker-compose.prod.yml`), All-in-One Local Demo (`docker-compose.full.yml`), chế độ phát triển Hot-Reload, tự động sao lưu Cron và bảng tra cứu đầy đủ biến môi trường.

---

## 1. Kiến trúc Triển khai Production (5 Containers + Mạng Nội Bộ Cô Lập)

```mermaid
flowchart LR
    Internet(("Internet / Giáo viên\nHTTPS :443 / HTTP :80")) --> NGINX["atc-prod-nginx\nNginx 1.27 + React 18 SPA\n(Non-root UID 101, TLS 1.2/1.3,\nGrade-A Security Headers)"]

    subgraph IsolatedNetwork ["Mạng Nội Bộ Cô Lập: atc-prod-network (Không mở cổng ra Internet)"]
        NGINX -- "/api/* proxy_pass" --> BE["atc-prod-backend\nSpring Boot 3 / JRE 17\n(Non-root UID 10001, :8080)"]
        BE -- "X-API-Key" --> AI["atc-prod-ai-service\nFastAPI / Python 3.12\n(Non-root UID 10001, :8000)"]
        BE --> PG[("atc-prod-postgres\nPostgreSQL 16 + pgvector\n(:5432, HNSW Tuned)")]
        BE --> MINIO[("atc-prod-minio\nMinIO Object Storage\n(:9000)")]
        AI --> PG
        AI --> MINIO
    end

    AI -- "HTTPS Outbound" --> GEMINI["Google Gemini / OpenAI API"]
```

> **Giới hạn topology**: Đây là triển khai single-host, một backend và một PostgreSQL. Restart policy và backup/restore không phải failover HA; không mô tả cấu hình này là hai web server/hai database độc lập. Kiến trúc HA cần triển khai và nghiệm thu riêng.

### Đặc tính an toàn Production (`[OPS-007]`, `[OPS-008]`, `[OPS-009]`):
- **Cô lập cổng mạng tuyệt đối**: `postgres`, `minio`, `ai-service` và `backend` dùng `expose` nội bộ, **0 cổng mở ra host/Internet**. Chỉ duy nhất `atc-prod-nginx` mở cổng `80` (tự động `301` sang HTTPS) và `443` (TLS 1.2/1.3).
- **Non-Root Containers & Multi-Stage Builds**:
  - `backend`: JRE 17 Alpine tối giản, chạy dưới UID `10001`, không chứa JDK/Maven.
  - `ai-service`: Python 3.12 Slim 2-stage, chạy dưới UID `10001`, không chứa `build-essential`/`gcc`.
  - `nginx`: Nginx 1.27 Alpine chạy dưới non-root `USER nginx` (UID `101`) với capability `cap_net_bind_service`.
- **Giới hạn tài nguyên (`deploy.resources.limits`)**: Ngăn rò rỉ bộ nhớ hoặc nghẽn CPU làm ảnh hưởng toàn máy chủ.

---

## 2. Triển Khai Nhanh 1-Click (Production & Demo)

### Bước 1: Chuẩn bị tệp `.env`
```bash
cp .env.example .env
chmod 600 .env
```
Điền tối thiểu các khóa bắt buộc trong `.env`: `POSTGRES_PASSWORD`, `MINIO_SECRET_KEY`, `JWT_SECRET` (≥ 32 ký tự), `AI_SERVICE_API_KEY` và `GEMINI_API_KEY`.

### Bước 2A: Khởi chạy Cụm Production Chuẩn Bảo Mật (Khuyên dùng trên Server / Nghiệm thu Hạ tầng)
```bash
docker compose --env-file .env \
  -f infrastructure/docker-compose/docker-compose.prod.yml \
  -p atc-prod up -d --build
```
- **Giao diện Web (HTTPS)**: `https://localhost` *(HTTP `http://localhost` tự động chuyển hướng 301 sang HTTPS)*
- **Health Check**: `https://localhost/healthz` và `https://localhost/api/actuator/health`
- **Swagger UI / OpenAPI**: `https://localhost/api/swagger-ui/index.html` và `https://localhost/api/v3/api-docs`
- **TLS local demo** (`ATC_TLS_MODE=local-demo`, mặc định): chỉ sử dụng cho kiểm thử cục bộ; nếu chưa có cả hai file chứng chỉ/khóa, entrypoint sinh chứng chỉ self-signed có SAN localhost. Không phải chứng chỉ tin cậy công khai.
- **TLS public**: đặt `ATC_TLS_MODE=public`, `ATC_TLS_HOSTNAME=<tên miền thật>`, `FRONTEND_URL=https://<tên miền thật>` và `CORS_ALLOWED_ORIGINS=https://<tên miền thật>`. Cung cấp full chain của CA được hệ điều hành tin cậy (ví dụ Let's Encrypt) tại `/etc/nginx/ssl/server.crt` và private key tại `/etc/nginx/ssl/server.key` (volume `prod_nginx_ssl`, đọc được bởi UID 101, không public key riêng). Container từ chối khởi chạy nếu thiếu file, chuỗi CA/hostname không hợp lệ hoặc `nginx -t` thất bại. Kiểm thử bằng `curl https://<tên miền thật>/healthz` **không dùng `-k`**. Cloudflare Origin CA không phải chứng chỉ trình duyệt tin cậy trực tiếp. Cấu hình DNS, cấp và gia hạn chứng chỉ là trách nhiệm vận hành trên VPS.

### Bước 2B: Khởi chạy All-in-One Local Demo / Kiểm thử Trực tiếp Các Service (`docker-compose.full.yml`)
Dùng khi cần truy cập trực tiếp từng cổng host để debug cục bộ:
```bash
docker compose -f docker-compose.full.yml up -d --build
```
- Web UI: `http://localhost:3000` | Backend: `http://localhost:8081/api` | FastAPI: `http://localhost:8001` | Postgres: `localhost:5433` | MinIO Console: `http://localhost:9003`.

---

## 3. Bảng Tra Cứu Toàn Bộ Biến Môi Trường (Environment Variables Cheat-Sheet)

| Biến môi trường | Dịch vụ sử dụng | Mặc định / Ví dụ | Bắt buộc (Prod) | Mô tả chi tiết |
| --- | --- | --- | :---: | --- |
| `POSTGRES_HOST` | Backend, AI Service | `postgres` (Docker) / `localhost` | ✅ | Tên host hoặc container của PostgreSQL 16. |
| `POSTGRES_PORT` | Backend, AI Service | `5432` | ✅ | Cổng kết nối PostgreSQL nội bộ. |
| `POSTGRES_DB` | Postgres, Backend, AI | `aiteachercopilot` | ✅ | Tên cơ sở dữ liệu chính (chứa pgvector). |
| `POSTGRES_USER` | Postgres, Backend, AI | `aiteacher` | ✅ | Tài khoản truy cập PostgreSQL. |
| `POSTGRES_PASSWORD` | Postgres, Backend, AI | *(bí mật)* | ✅ | Mật khẩu PostgreSQL (tối thiểu 16 ký tự mạnh trên Prod). |
| `MINIO_ENDPOINT` | Backend, AI Service | `http://minio:9000` | ✅ | Địa chỉ S3-compatible của MinIO nội bộ. |
| `MINIO_ACCESS_KEY` | MinIO, Backend, AI | `minioadmin` | ✅ | Access Key quản trị MinIO. |
| `MINIO_SECRET_KEY` | MinIO, Backend, AI | *(bí mật)* | ✅ | Secret Key của MinIO. |
| `MINIO_BUCKET_DOCUMENTS` | Backend, AI Service | `documents` | ❌ | Bucket lưu trữ tài liệu gốc (PDF, DOCX, TXT). |
| `MINIO_BUCKET_EXPORTS` | Backend | `exports` | ❌ | Bucket lưu đệm tài liệu xuất Word/PDF. |
| `JWT_SECRET` | Backend | *(chuỗi ≥ 32 ký tự)* | ✅ | Khóa bí mật ký HMAC-SHA256 cho JWT Access Token. |
| `JWT_EXPIRATION_MS` | Backend | `86400000` (24 giờ) | ❌ | Thời hạn hiệu lực của JWT tính bằng mili-giây. |
| `AI_SERVICE_URL` | Backend | `http://ai-service:8000` | ✅ | Địa chỉ nội bộ của FastAPI AI Service. |
| `AI_SERVICE_API_KEY` | Backend, AI Service | *(shared secret)* | ✅ | Khóa xác thực nội bộ truyền qua header `X-API-Key`. |
| `AI_PROVIDER` | AI Service | `gemini` | ✅ | Nhà cung cấp AI chính (`gemini` hoặc `openai`). |
| `GEMINI_API_KEY` | AI Service | `AQ...` / `AIza...` | ✅ | Khóa API Google AI Studio cho Gemini & Embedding. |
| `GEMINI_MODEL` | AI Service | `gemini-3.5-flash` | ❌ | Model sinh học liệu có cấu trúc (`gemini-3.5-flash` / `gemini-3.5-flash-lite`). |
| `GEMINI_EMBEDDING_MODEL` | AI Service | `gemini-embedding-001` | ❌ | Model tạo vector nhúng 768 chiều cho pgvector. |
| `OPENAI_API_KEY` | AI Service | `sk-...` | ❌ | Khóa dự phòng OpenAI (nếu bật fallback hoặc chọn `AI_PROVIDER=openai`). |
| `OPENAI_MODEL` | AI Service | `gpt-4o-mini` | ❌ | Model sinh văn bản phía OpenAI. |
| `DEFAULT_SIMILARITY_THRESHOLD` | AI Service | `0.75` | ❌ | Ngưỡng cosine similarity tối thiểu cho Gemini RAG (lọc ngoài chủ đề). |
| `FRONTEND_URL` | Backend | `https://localhost` | ❌ | Địa chỉ gốc của Web Client dùng trong email xác thực/khôi phục mật khẩu. |
| `CORS_ALLOWED_ORIGINS` | Backend | `https://localhost,http://localhost` | ❌ | Danh sách origin được phép gọi API (phân tách bằng dấu phẩy). |
| `MAIL_HOST` / `MAIL_PORT` | Backend | `smtp.gmail.com` / `587` | ❌ | Máy chủ SMTP gửi mã xác thực đăng ký và đặt lại mật khẩu. |
| `MAIL_USERNAME` / `MAIL_PASSWORD` | Backend | *(App Password)* | ❌ | Tài khoản & mật khẩu ứng dụng SMTP. |
| `ATC_TLS_MODE` / `ATC_TLS_HOSTNAME` | Nginx | `local-demo` / tên miền thật | Public: ✅ | `public` bắt buộc kiểm tra chứng chỉ CA và hostname. |
| `NGINX_HTTP_PORT` / `NGINX_HTTPS_PORT` | Nginx (Prod) | `80` / `443` | ❌ | Cổng public mở trên máy chủ host cho Nginx Reverse Proxy. |

---

## 4. Vận hành, Sao lưu & Xử lý Sự cố Thường gặp

### Kiểm tra trạng thái & tài nguyên cụm Production
```bash
docker compose -f infrastructure/docker-compose/docker-compose.prod.yml -p atc-prod ps
docker stats --no-stream atc-prod-nginx atc-prod-backend atc-prod-ai-service atc-prod-postgres atc-prod-minio
```

### Sao lưu & Khôi phục dữ liệu (`[OPS-010]`, `[OPS-011]`)
- **Sao lưu trong cửa sổ bảo trì đã duyệt**: `ALLOW_MAINTENANCE_DOWNTIME=true ./scripts/backup/backup_db.sh ./backups` (tạm dừng writer/MinIO, sau đó khởi động lại và đợi health check; không chạy trong thời gian demo).
- **Khôi phục thảm họa**: Xem quy trình chi tiết từng bước tại [Disaster_Recovery_Runbook.md](file:///d:/DU_AN_2026/Python/ai-teacher-copilot/docs/Disaster_Recovery_Runbook.md).

### Xử lý sự cố nhanh
1. **Lỗi `429 Quota Exceeded` từ Gemini Free Tier**: Model `gemini-3.5-flash` giới hạn 20 request/ngày ở gói miễn phí. Chuyển `GEMINI_MODEL=gemini-3.5-flash-lite` trong `.env` (hoặc nâng cấp gói Paid Billing trên Google AI Studio) rồi chạy `docker compose ... up -d ai-service`.
2. **Lỗi `403 Invalid CORS request`**: Kiểm tra domain thực tế của trình duyệt đã có mặt trong biến `CORS_ALLOWED_ORIGINS` của `.env` hay chưa.
3. **Tài liệu PDF chuyển sang trạng thái `FAILED`**: Mở chi tiết lỗi trên giao diện; nếu thông báo *"Tài liệu PDF không chứa nội dung văn bản"*, tệp gốc là bản scan ảnh chưa qua OCR — cần chuyển sang PDF có lớp văn bản hoặc DOCX/TXT.
