# 🚀 Hướng Dẫn Khởi Chạy Hệ Thống (System Run Guide)

> **Tài liệu ghi nhớ cách vận hành hệ thống AI Teacher Copilot for K-12 Teachers.**

---

## Chạy toàn bộ dự án bằng Docker Compose

Điền cấu hình vào `.env` tại thư mục gốc rồi chạy:

```bash
docker compose up -d --build --wait
```

| Dịch vụ | Địa chỉ |
|---|---|
| Giao diện | [https://localhost:21443](https://localhost:21443) |
| REST API | `https://localhost:21443/api` |
| Mailpit | [http://localhost:21825](http://localhost:21825) |

Project `atc-ui-review` dùng chung cấu hình dịch vụ với bản triển khai. PostgreSQL, MinIO, FastAPI và Spring Boot giao tiếp qua mạng Docker nội bộ. Email xác minh và đặt lại mật khẩu được chuyển vào Mailpit.

HTTPS local dùng chứng chỉ tự ký. Để kiểm thử đăng nhập Google tại URL này, OAuth client đã cấu hình trong `.env` cần cho phép `https://localhost:21443` trong **Authorized JavaScript origins**.

```bash
docker compose ps -a
docker compose logs -f backend ai-service
docker compose stop
```

Lệnh `stop` giữ dữ liệu trong các volume để dùng tiếp ở lần chạy sau.

---


## 🛠️ CÁCH 2: Khởi Chạy Chế Độ Lập Trình (Dev Mode — Hot Reload)
> **Khuyên dùng khi:** Đang code tính năng mới, cần sửa code giao diện hoặc backend và thấy kết quả ngay trong 0.5s.

Cần mở 4 cửa sổ Terminal riêng biệt:

### Terminal 1: Infrastructure (Docker Database & MinIO)
```bash
docker compose --env-file .env -p ai-teacher-copilot -f infrastructure/docker-compose/docker-compose.dev.yml up -d
```
*(Đợi 5 giây cho PostgreSQL và MinIO sẵn sàng)*

### Terminal 2: FastAPI AI Service (Python 3.12)
```bash
cd ai-service
# Windows:
venv\Scripts\activate
# Mac/Linux:
# source venv/bin/activate

uvicorn app.main:app --reload --port 8000
```

### Terminal 3: Spring Boot Core Backend (Java 17)
```bash
cd backend
# Windows:
.\mvnw.cmd spring-boot:run
# Mac/Linux:
# ./mvnw spring-boot:run
```

### Terminal 4: React Frontend (Vite)
```bash
cd frontend
npm run dev
```
*(Truy cập `http://localhost:5173` để code với Hot-Reload)*

---
