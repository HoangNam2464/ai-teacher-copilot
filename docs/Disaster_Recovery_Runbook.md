# AI Teacher Copilot — Disaster Recovery (DR) Runbook & Restoration Procedures

> **Task**: `[OPS-011]` (`ATC-121`) — Disaster Recovery Runbook  
> **Target Environment**: Production Multi-Container Docker Compose (`infrastructure/docker-compose/docker-compose.prod.yml`)  
> **Recovery Objectives**: **RPO ≤ 24 hours** (daily automated cron backup) | **RTO ≤ 15 minutes** (clean-host bootstrap + automated restoration)

---

## 1. Kiến trúc Sao lưu & Thành phần Bảo vệ

Hệ thống lưu trữ hai nhóm dữ liệu trạng thái (stateful data) cần bảo toàn đồng bộ:

| Thành phần | Container | Định dạng Backup | Nội dung bảo vệ |
| --- | --- | --- | --- |
| **PostgreSQL 16 + pgvector** | `atc-prod-postgres` | `postgres_<db>_<UTC>.sql.gz` | Schema Flyway (`V1`–`V4`), tài khoản giáo viên, workspaces, metadata tài liệu, vector embeddings 768 chiều (`document_chunks`), HNSW index (`idx_chunks_embedding_hnsw`), lịch sử giáo án/quiz/rubric & trích dẫn (`content_citations`). |
| **MinIO Object Storage** | `atc-prod-minio` | `minio_objects_<UTC>.tar.gz` | Toàn bộ tệp gốc PDF/DOCX/TXT do giáo viên tải lên bucket `documents` và các tệp xuất khẩu trong bucket `exports`. |
| **Manifest & Checksum** | Máy chủ Backup | `SHA256SUMS.txt`, `backup_manifest.json` | Mã băm SHA-256 chống hỏng bit và số lượng bản ghi đối soát (`row_counts`) tại thời điểm sao lưu. |

---

## 2. Cấu hình Sao lưu Tự động Hàng ngày (`[OPS-010]`)

1. Cấp quyền thực thi cho bộ script sao lưu/khôi phục:
   ```bash
   chmod +x scripts/backup/backup_db.sh scripts/backup/restore_db.sh
   ```
2. Cài đặt lịch Cron tự động hàng ngày lúc `02:00 UTC`:
   ```bash
   sudo mkdir -p /var/backups/ai-teacher-copilot
   sudo cp infrastructure/cron/atc-backup.cron /etc/cron.d/atc-backup
   sudo chmod 0644 /etc/cron.d/atc-backup
   ```
3. Kiểm tra chạy thử thủ công ngay sau khi cài đặt:
   ```bash
   ./scripts/backup/backup_db.sh /var/backups/ai-teacher-copilot
   ls -lh /var/backups/ai-teacher-copilot/
   ```

---

## 3. Quy trình Khôi phục Thảm họa trên Máy chủ Trắng (Clean-Host Bare-Metal Recovery)

Áp dụng khi máy chủ chính gặp sự cố phần cứng, hỏng ổ đĩa hoặc cần di chuyển sang VPS/VM mới.

### Bước 1: Chuẩn bị Máy chủ Mới & Mã nguồn (≈ 3 phút)
1. Cài đặt Docker Engine (≥ 24.x) và Docker Compose Plugin (≥ v2.20).
2. Clone mã nguồn nhánh ổn định và khôi phục tệp biến môi trường `.env` từ kho lưu trữ bí mật (Secret Vault):
   ```bash
   git clone https://github.com/HoangNam2464/ai-teacher-copilot.git /opt/ai-teacher-copilot
   cd /opt/ai-teacher-copilot
   git checkout main # hoặc develop tùy môi trường
   cp /path/to/secure-vault/.env .env
   chmod 600 .env
   ```
3. Sao chép thư mục bản sao lưu gần nhất (ví dụ `/var/backups/ai-teacher-copilot/20261211T013000Z`) về máy chủ mới.

### Bước 2: Khởi động Tầng Lưu trữ Độc lập (≈ 2 phút)
Chỉ bật trước `postgres` và `minio` (không bật `backend` / `ai-service` để tránh ghi đè dữ liệu hoặc chạy Flyway đè lên trạng thái đang phục hồi):
```bash
docker compose --env-file .env \
  -f infrastructure/docker-compose/docker-compose.prod.yml \
  -p atc-prod up -d postgres minio
```
Chờ cả 2 container đạt trạng thái `healthy`:
```bash
docker ps --filter "name=atc-prod-" --format "table {{.Names}}\t{{.Status}}"
```

### Bước 3: Kiểm tra Toàn vẹn SHA-256 & Thực thi Khôi phục (≈ 5 phút)
Chạy script khôi phục tự động [restore_db.sh](file:///d:/DU_AN_2026/Python/ai-teacher-copilot/scripts/backup/restore_db.sh):
```bash
./scripts/backup/restore_db.sh /var/backups/ai-teacher-copilot/<TIMESTAMP_DIR>
```
Script tự động thực hiện:
1. Kiểm chứng `sha256sum -c SHA256SUMS.txt` (dừng ngay nếu file backup bị lỗi truyền tải).
2. Đảm bảo extension `uuid-ossp` và `vector` (pgvector) sẵn sàng.
3. Nạp toàn bộ dữ liệu quan hệ, vector 768 chiều và tái lập chỉ mục HNSW (`m=16, ef_construction=64`).
4. Giải nén toàn bộ cây bucket MinIO (`documents`, `exports`) vào `/data`.

### Bước 4: Đối soát Toàn vẹn Dữ liệu & Chỉ mục Vector pgvector (≈ 2 phút)
1. So sánh số lượng bản ghi sau phục hồi với `backup_manifest.json`:
   ```bash
   cat /var/backups/ai-teacher-copilot/<TIMESTAMP_DIR>/backup_manifest.json
   docker exec atc-prod-postgres psql -U aiteacher -d aiteachercopilot -c "
   SELECT
     (SELECT COUNT(*) FROM users) AS users,
     (SELECT COUNT(*) FROM workspaces) AS workspaces,
     (SELECT COUNT(*) FROM documents) AS documents,
     (SELECT COUNT(*) FROM document_chunks) AS chunks,
     (SELECT COUNT(*) FROM generated_contents) AS generations,
     (SELECT COUNT(*) FROM content_citations) AS citations;"
   ```
2. Kiểm tra chỉ mục HNSW `pgvector` hoạt động bình thường:
   ```bash
   docker exec atc-prod-postgres psql -U aiteacher -d aiteachercopilot -c "
   SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'document_chunks';"
   ```

### Bước 5: Khởi động Toàn bộ Cụm Ứng dụng & Smoke Test (≈ 3 phút)
1. Bật `ai-service`, `backend` và `nginx`:
   ```bash
   docker compose --env-file .env \
     -f infrastructure/docker-compose/docker-compose.prod.yml \
     -p atc-prod up -d --build
   ```
2. Kiểm tra điểm cuối sức khỏe qua cổng HTTPS Nginx:
   ```bash
   curl -sk https://localhost/healthz
   curl -sk https://localhost/api/actuator/health
   ```

---

## 4. Quy trình Diễn tập Khôi phục Không Gián đoạn (Non-Disruptive DR Drill)

Để kiểm chứng bản sao lưu định kỳ mà **không ảnh hưởng** cơ sở dữ liệu đang chạy:
```bash
RESTORE_MINIO=false ./scripts/backup/restore_db.sh ./backups/<TIMESTAMP_DIR> aiteachercopilot_dr_verify
```
Lệnh trên khôi phục bản backup vào database độc lập `aiteachercopilot_dr_verify` trên cùng cụm PostgreSQL để đối chiếu 100% số dòng, vector cosine distance (`<=>`) và khóa ngoại, sau đó xóa database tạm:
```bash
docker exec atc-prod-postgres psql -U aiteacher -d postgres -c "DROP DATABASE aiteachercopilot_dr_verify;"
```
