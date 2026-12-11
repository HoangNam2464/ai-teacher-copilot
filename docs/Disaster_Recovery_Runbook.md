# AI Teacher Copilot — Disaster Recovery (DR) Runbook & Restoration Procedures

> **Task**: `[OPS-011]` (`ATC-121`) — Disaster Recovery Runbook  
> **Target Environment**: Production Multi-Container Docker Compose (`infrastructure/docker-compose/docker-compose.prod.yml`)  
> **Recovery Objectives**: **RPO target ≤ 24 hours** (successful daily backup) | **RTO target ≤ 15 minutes** (must be measured on the actual recovery host)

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
2. Cài đặt lịch Cron tự động hàng ngày lúc `02:00 UTC` (theo múi giờ máy chủ; đặt host UTC). Backup tạm dừng Nginx, backend, AI service và MinIO để tránh ghi đồng thời, rồi khởi động lại những container vốn đang chạy. Chỉ bật lịch Cron sau khi phê duyệt cửa sổ bảo trì. Đây là cửa sổ bảo trì có gián đoạn; không cho phép writer bên ngoài ghi vào PostgreSQL/MinIO trong thời gian này. Kiểm tra log, trạng thái healthy và backup hoàn chỉnh sau mỗi lần chạy; thư mục `.partial-*` không dùng để restore. Sao chép backup đã xác minh sang kho riêng được mã hóa, kiểm soát truy cập.
   ```bash
   sudo mkdir -p /var/backups/ai-teacher-copilot
   sudo cp infrastructure/cron/atc-backup.cron /etc/cron.d/atc-backup
   sudo chmod 0644 /etc/cron.d/atc-backup
   ```
3. Kiểm tra chạy thử thủ công ngay sau khi cài đặt:
   ```bash
   ALLOW_MAINTENANCE_DOWNTIME=true ./scripts/backup/backup_db.sh /var/backups/ai-teacher-copilot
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
Chỉ bật PostgreSQL; không bật backend/AI/Nginx. Khôi phục MinIO vào volume mới, không gắn với container đang tồn tại. Giữ nguyên volume cũ cho đến khi nghiệm thu.
```bash
docker compose --env-file .env \
  -f infrastructure/docker-compose/docker-compose.prod.yml \
  -p atc-prod up -d postgres
```
Chờ PostgreSQL đạt trạng thái `healthy`:
```bash
docker ps --filter "name=atc-prod-" --format "table {{.Names}}\t{{.Status}}"
```

### Bước 3: Kiểm tra Toàn vẹn SHA-256 & Thực thi Khôi phục (≈ 5 phút)
Chạy script khôi phục tự động [restore_db.sh](file:///d:/DU_AN_2026/Python/ai-teacher-copilot/scripts/backup/restore_db.sh):
```bash
docker volume create atc-recovered-minio
RESTORE_MINIO=true MINIO_TARGET_VOLUME=atc-recovered-minio \
  ./scripts/backup/restore_db.sh /var/backups/ai-teacher-copilot/<TIMESTAMP_DIR> aiteachercopilot_recovered
```
Script tự động thực hiện:
1. Kiểm chứng `sha256sum -c SHA256SUMS.txt` (dừng ngay nếu file backup bị lỗi truyền tải).
2. Từ chối database đã tồn tại; tạo database mới và phục hồi schema/extension từ dump trong transaction.
3. Nạp toàn bộ dữ liệu quan hệ, vector 768 chiều và tái lập chỉ mục HNSW (`m=16, ef_construction=64`).
4. Giải nén cây bucket MinIO vào volume mới, trống, chưa gắn với container. Không ghi đè volume đang phục vụ.

### Bước 4: Đối soát Toàn vẹn Dữ liệu & Chỉ mục Vector pgvector (≈ 2 phút)
1. So sánh số lượng bản ghi sau phục hồi với `backup_manifest.json`:
   ```bash
   cat /var/backups/ai-teacher-copilot/<TIMESTAMP_DIR>/backup_manifest.json
   docker exec atc-prod-postgres psql -U aiteacher -d aiteachercopilot_recovered -c "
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
   docker exec atc-prod-postgres psql -U aiteacher -d aiteachercopilot_recovered -c "
   SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'document_chunks';"
   ```

### Bước 5: Khởi động Toàn bộ Cụm Ứng dụng & Smoke Test (≈ 3 phút)
1. Sau khi đối soát DB và object trên MinIO phục hồi độc lập, đặt `POSTGRES_DB=aiteachercopilot_recovered` trong `.env` và tạo file override `recovery.override.yml` tại thư mục gốc với nội dung:
   ```yaml
   volumes:
     prod_minio_data:
       external: true
       name: atc-recovered-minio
   ```
   Chỉ chuyển traffic sau khi nghiệm thu; giữ DB/volume cũ để rollback. Bật các service với override (không dùng `down -v`):
   ```bash
   docker compose --env-file .env \
     -f infrastructure/docker-compose/docker-compose.prod.yml \
     -f recovery.override.yml -p atc-prod up -d --build
   ```
2. Kiểm tra điểm cuối sức khỏe qua cổng HTTPS Nginx:
   ```bash
   curl -sk https://localhost/healthz
   curl -sk https://localhost/api/actuator/health
   ```

---

## 4. Quy trình Diễn tập Khôi phục Database Cô lập (Isolated DR Drill)

Để kiểm chứng bản sao lưu định kỳ mà **không ảnh hưởng** cơ sở dữ liệu đang chạy:
```bash
RESTORE_MINIO=false ./scripts/backup/restore_db.sh ./backups/<TIMESTAMP_DIR> aiteachercopilot_dr_verify
```
Lệnh trên khôi phục bản backup vào database độc lập `aiteachercopilot_dr_verify` trên cùng cụm PostgreSQL để đối chiếu 100% số dòng, vector cosine distance (`<=>`) và khóa ngoại, sau đó xóa database tạm:
```bash
docker exec atc-prod-postgres psql -U aiteacher -d postgres -c "DROP DATABASE aiteachercopilot_dr_verify;"
```


## 5. An toàn vận hành

Khôi phục mặc định chỉ phục hồi DB mới (`RESTORE_MINIO=false`). Không sử dụng tên DB hiện hữu hoặc volume MinIO đang gắn với container. Nếu restore thất bại, giữ hệ thống hiện tại nguyên trạng và dùng đích mới sau khi điều tra. Không chạy backup/restore đồng thời với thao tác cutover. Các mục tiêu RPO/RTO, thời gian gián đoạn và nhất quán liên hệ DB/object phải được xác nhận trên môi trường triển khai thực tế. Kiến trúc Compose này là single-host, không phải HA.
