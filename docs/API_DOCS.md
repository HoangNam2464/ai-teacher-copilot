# AI Teacher Copilot — Đặc Tả OpenAPI 3.0 & Kiến Trúc Backend (`[BE-037]`)

> **Nguồn sinh tự động 100% từ OpenAPI Runtime**: [docs/openapi.json](./openapi.json) (`OpenAPI 3.0.1`)  
> **Độ bao phủ**: **68 đường dẫn URL** / **81 HTTP operations** / **41 DTO Schemas** trên toàn bộ 8 REST Controllers.

---

## 1. Truy Cập Interactive Swagger UI & OpenAPI JSON

| Môi trường | Swagger UI (Trực quan) | OpenAPI 3.0 JSON Spec |
| --- | --- | --- |
| **Production (`docker-compose.prod.yml`)** | `https://localhost/api/swagger-ui/index.html` | `https://localhost/api/v3/api-docs` |
| **Local Full Docker (`docker-compose.full.yml`)** | `http://localhost:8081/api/swagger-ui/index.html` | `http://localhost:8081/api/v3/api-docs` |
| **Local Dev (`mvnw spring-boot:run`)** | `http://localhost:8080/api/swagger-ui/index.html` | `http://localhost:8080/api/v3/api-docs` |

---

## 2. Kiến Trúc Phân Tầng Spring Boot 3 Core Backend (`backend/`)

```mermaid
flowchart TD
    Client["React 18 SPA / Swagger UI"] -->|"HTTPS + Authorization: Bearer JWT"| Filter["JwtAuthenticationFilter & SecurityConfig"]
    Filter --> Controllers["8 Feature REST Controllers\n(auth, user, workspace, document, generation, history, citation, export)"]
    Controllers --> Services["Domain Services & Workspace Ownership Guard"]
    Services -->|"JPA / Hibernate / Flyway V1-V4"| PG[("PostgreSQL 16 + pgvector")]
    Services -->|"MinIO S3 SDK"| MINIO[("MinIO Buckets: documents, exports")]
    Services -->|"WebClient + X-API-Key"| AI["FastAPI Internal AI/RAG Service\n(/ingestion, /retrieval, /generation)"]
```

### Cấu trúc Package-by-Feature (`com.aiteachercopilot.*`):
- `auth/`: Đăng ký, xác thực email, quên/đặt lại mật khẩu, đăng nhập JWT & OAuth (Google/Apple/Facebook), `JwtTokenProvider`, `JwtAuthenticationFilter`.
- `user/`: Quản lý hồ sơ giáo viên (`/users/me`), đổi mật khẩu, cài đặt thông báo và gói dịch vụ.
- `workspace/`: Quản lý không gian làm việc theo môn/khối lớp K-12, kiểm soát quyền sở hữu đa thuê bao (`403 Forbidden` khi truy cập chéo).
- `document/`: Kiểm tra định dạng/magic-bytes tệp tải lên (PDF/DOCX/TXT ≤ 50MB), lưu trữ MinIO và kích hoạt bất đồng bộ pipeline bóc tách - nhúng vector sau khi transaction commit.
- `generation/`: Điều phối sinh Giáo án (`LESSON_PLAN`), Đề kiểm tra tích hợp Bloom (`QUIZ`), Thang điểm (`RUBRIC`), chỉnh sửa inline, phê duyệt (`DRAFT`/`REVIEWED`/`APPROVED`), tái tạo phiên bản (`regenerate`) và điều hướng lịch sử/cây phiên bản (`HistoryController`).
- `citation/`: Truy vết nguồn trích dẫn từ học liệu AI ngược về đoạn văn bản gốc (`document_chunks`), số trang, tên tệp và điểm tương đồng cosine.
- `export/`: Kết xuất học liệu ra tệp Word OpenXML (`.docx` qua Apache POI) và `.pdf` (qua OpenPDF) kèm phụ lục trích dẫn nguồn; hỗ trợ tách riêng phiếu bài làm học sinh và đáp án giáo viên.
- `config/` & `common/`: `SecurityConfig`, `CorsConfig`, `OpenApiConfig`, `MinioConfig`, `WebClientConfig`, `GlobalExceptionHandler` và khung phản hồi chuẩn `ApiResponse<T>`.

### Khung Phản Hồi Chuẩn (`ApiResponse<T>`) & Mã Trạng Thái HTTP:
```json
{
  "success": true,
  "message": "Operation completed successfully",
  "data": { },
  "timestamp": "2026-12-11T01:30:00Z"
}
```
- `200 OK` / `201 Created`: Thành công.
- `400 Bad Request` / `422 Unprocessable Entity`: Dữ liệu đầu vào không hợp lệ, tệp rỗng/hỏng hoặc `insufficient_evidence` (tài liệu không đủ căn cứ RAG).
- `401 Unauthorized`: Thiếu hoặc sai chữ ký/hết hạn JWT.
- `403 Forbidden`: Vi phạm cách ly đa thuê bao (truy cập Workspace / Document / Generation của giáo viên khác).
- `404 Not Found`: Không tìm thấy tài nguyên.
- `502 Bad Gateway`: Lỗi tạm thời từ nhà cung cấp LLM bên ngoài.

---

## 3. Danh Mục Đầy Đủ 100% REST API Endpoints

### 1. Authentication

| Method | Endpoint | Auth | Params | Request Body | Responses |
| :---: | :--- | :---: | :--- | :--- | :---: |
| `POST` | `/api/auth/apple` | Public | - | `AppleLoginRequest` (application/json) | `200` |
| `POST` | `/api/auth/facebook` | Public | - | `FacebookLoginRequest` (application/json) | `200` |
| `POST` | `/api/auth/forgot-password` | Public | - | `ForgotPasswordRequest` (application/json) | `200` |
| `POST` | `/api/auth/google` | Public | - | `GoogleLoginRequest` (application/json) | `200` |
| `POST` | `/api/auth/login` | Public | - | `LoginRequest` (application/json) | `200` |
| `POST` | `/api/auth/register` | Public | - | `RegisterRequest` (application/json) | `200` |
| `POST` | `/api/auth/resend-verification` | Public | - | `ResendVerificationRequest` (application/json) | `200` |
| `POST` | `/api/auth/reset-password` | Public | - | `ResetPasswordRequest` (application/json) | `200` |
| `POST` | `/api/auth/verify-email` | Public | - | `VerifyEmailRequest` (application/json) | `200` |

### 2. User Profile

| Method | Endpoint | Auth | Params | Request Body | Responses |
| :---: | :--- | :---: | :--- | :--- | :---: |
| `GET` | `/api/users/me` | Bearer JWT | - | - | `200` |
| `PUT` | `/api/users/me` | Bearer JWT | - | `UpdateProfileRequest` (application/json) | `200` |
| `DELETE` | `/api/users/me` | Bearer JWT | - | - | `200` |
| `PATCH` | `/api/users/me` | Bearer JWT | - | `UpdateProfileRequest` (application/json) | `200` |
| `PUT` | `/api/users/me/notifications` | Bearer JWT | - | `UpdateNotificationsRequest` (application/json) | `200` |
| `PUT` | `/api/users/me/password` | Bearer JWT | - | `ChangePasswordRequest` (application/json) | `200` |
| `PUT` | `/api/users/me/plan` | Bearer JWT | - | `UpdatePlanRequest` (application/json) | `200` |

### 3. Teacher Workspaces

| Method | Endpoint | Auth | Params | Request Body | Responses |
| :---: | :--- | :---: | :--- | :--- | :---: |
| `GET` | `/api/workspaces` | Bearer JWT | - | - | `200` |
| `POST` | `/api/workspaces` | Bearer JWT | - | `CreateRequest` (application/json) | `200` |
| `GET` | `/api/workspaces/{id}` | Bearer JWT | `id` (path) | - | `200` |
| `PUT` | `/api/workspaces/{id}` | Bearer JWT | `id` (path) | `UpdateRequest` (application/json) | `200` |
| `DELETE` | `/api/workspaces/{id}` | Bearer JWT | `id` (path) | - | `200` |

### 4. Documents & Knowledge Base

| Method | Endpoint | Auth | Params | Request Body | Responses |
| :---: | :--- | :---: | :--- | :--- | :---: |
| `GET` | `/api/workspaces/{workspaceId}/documents` | Bearer JWT | `workspaceId` (path) | - | `200` |
| `POST` | `/api/workspaces/{workspaceId}/documents` | Bearer JWT | `workspaceId` (path), `subject` (query), `gradeLevel` (query), `topic` (query) | `object` (multipart/form-data) | `200` |
| `POST` | `/api/workspaces/{workspaceId}/documents/upload` | Bearer JWT | `workspaceId` (path), `subject` (query), `gradeLevel` (query), `topic` (query) | `object` (multipart/form-data) | `200` |
| `DELETE` | `/api/workspaces/{workspaceId}/documents/{documentId}` | Bearer JWT | `workspaceId` (path), `documentId` (path) | - | `200` |

### 5. AI Content Generation & Editing

| Method | Endpoint | Auth | Params | Request Body | Responses |
| :---: | :--- | :---: | :--- | :--- | :---: |
| `GET` | `/api/workspaces/{workspaceId}/generate` | Bearer JWT | `workspaceId` (path), `contentType` (query) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generate/history` | Bearer JWT | `workspaceId` (path), `contentType` (query) | - | `200` |
| `POST` | `/api/workspaces/{workspaceId}/generate/lesson-plan` | Bearer JWT | `workspaceId` (path) | `GenerationRequestDto` (application/json) | `200` |
| `POST` | `/api/workspaces/{workspaceId}/generate/quiz` | Bearer JWT | `workspaceId` (path) | `GenerationRequestDto` (application/json) | `200` |
| `POST` | `/api/workspaces/{workspaceId}/generate/rubric` | Bearer JWT | `workspaceId` (path) | `GenerationRequestDto` (application/json) | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generate/{contentId}/citations` | Bearer JWT | `workspaceId` (path), `contentId` (path) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generate/{id}` | Bearer JWT | `workspaceId` (path), `id` (path) | - | `200` |
| `PUT` | `/api/workspaces/{workspaceId}/generate/{id}` | Bearer JWT | `workspaceId` (path), `id` (path) | `UpdateLessonContentRequestDto` (application/json) | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generate/{id}/lineage` | Bearer JWT | `workspaceId` (path), `id` (path) | - | `200` |
| `POST` | `/api/workspaces/{workspaceId}/generate/{id}/regenerate` | Bearer JWT | `workspaceId` (path), `id` (path) | `RegenerateRequestDto` (application/json) | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generate/{id}/tree` | Bearer JWT | `workspaceId` (path), `id` (path) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generate/{id}/version-tree` | Bearer JWT | `workspaceId` (path), `id` (path) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generate/{id}/versions` | Bearer JWT | `workspaceId` (path), `id` (path) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generation` | Bearer JWT | `workspaceId` (path), `contentType` (query) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generation/history` | Bearer JWT | `workspaceId` (path), `contentType` (query) | - | `200` |
| `POST` | `/api/workspaces/{workspaceId}/generation/lesson-plan` | Bearer JWT | `workspaceId` (path) | `GenerationRequestDto` (application/json) | `200` |
| `POST` | `/api/workspaces/{workspaceId}/generation/quiz` | Bearer JWT | `workspaceId` (path) | `GenerationRequestDto` (application/json) | `200` |
| `POST` | `/api/workspaces/{workspaceId}/generation/rubric` | Bearer JWT | `workspaceId` (path) | `GenerationRequestDto` (application/json) | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generation/{contentId}/citations` | Bearer JWT | `workspaceId` (path), `contentId` (path) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generation/{id}` | Bearer JWT | `workspaceId` (path), `id` (path) | - | `200` |
| `PUT` | `/api/workspaces/{workspaceId}/generation/{id}` | Bearer JWT | `workspaceId` (path), `id` (path) | `UpdateLessonContentRequestDto` (application/json) | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generation/{id}/lineage` | Bearer JWT | `workspaceId` (path), `id` (path) | - | `200` |
| `POST` | `/api/workspaces/{workspaceId}/generation/{id}/regenerate` | Bearer JWT | `workspaceId` (path), `id` (path) | `RegenerateRequestDto` (application/json) | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generation/{id}/tree` | Bearer JWT | `workspaceId` (path), `id` (path) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generation/{id}/version-tree` | Bearer JWT | `workspaceId` (path), `id` (path) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generation/{id}/versions` | Bearer JWT | `workspaceId` (path), `id` (path) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generations` | Bearer JWT | `workspaceId` (path), `contentType` (query) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generations/history` | Bearer JWT | `workspaceId` (path), `contentType` (query) | - | `200` |
| `POST` | `/api/workspaces/{workspaceId}/generations/lesson-plan` | Bearer JWT | `workspaceId` (path) | `GenerationRequestDto` (application/json) | `200` |
| `POST` | `/api/workspaces/{workspaceId}/generations/quiz` | Bearer JWT | `workspaceId` (path) | `GenerationRequestDto` (application/json) | `200` |
| `POST` | `/api/workspaces/{workspaceId}/generations/rubric` | Bearer JWT | `workspaceId` (path) | `GenerationRequestDto` (application/json) | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generations/{contentId}/citations` | Bearer JWT | `workspaceId` (path), `contentId` (path) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generations/{id}` | Bearer JWT | `workspaceId` (path), `id` (path) | - | `200` |
| `PUT` | `/api/workspaces/{workspaceId}/generations/{id}` | Bearer JWT | `workspaceId` (path), `id` (path) | `UpdateLessonContentRequestDto` (application/json) | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generations/{id}/lineage` | Bearer JWT | `workspaceId` (path), `id` (path) | - | `200` |
| `POST` | `/api/workspaces/{workspaceId}/generations/{id}/regenerate` | Bearer JWT | `workspaceId` (path), `id` (path) | `RegenerateRequestDto` (application/json) | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generations/{id}/tree` | Bearer JWT | `workspaceId` (path), `id` (path) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generations/{id}/version-tree` | Bearer JWT | `workspaceId` (path), `id` (path) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/generations/{id}/versions` | Bearer JWT | `workspaceId` (path), `id` (path) | - | `200` |

### 6. Generation History & Versioning

| Method | Endpoint | Auth | Params | Request Body | Responses |
| :---: | :--- | :---: | :--- | :--- | :---: |
| `GET` | `/api/history/{id}` | Bearer JWT | `id` (path) | - | `200` |
| `DELETE` | `/api/history/{id}` | Bearer JWT | `id` (path) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/history` | Bearer JWT | `workspaceId` (path), `contentType` (query) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/history/{id}` | Bearer JWT | `workspaceId` (path), `id` (path) | - | `200` |
| `DELETE` | `/api/workspaces/{workspaceId}/history/{id}` | Bearer JWT | `workspaceId` (path), `id` (path) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/history/{id}/lineage` | Bearer JWT | `workspaceId` (path), `id` (path) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/history/{id}/tree` | Bearer JWT | `workspaceId` (path), `id` (path) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/history/{id}/version-tree` | Bearer JWT | `workspaceId` (path), `id` (path) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/history/{id}/versions` | Bearer JWT | `workspaceId` (path), `id` (path) | - | `200` |

### 7. Citation Traceability

| Method | Endpoint | Auth | Params | Request Body | Responses |
| :---: | :--- | :---: | :--- | :--- | :---: |
| `GET` | `/api/workspaces/{workspaceId}/citation/content/{contentId}` | Bearer JWT | `workspaceId` (path), `contentId` (path) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/citation/resolve` | Bearer JWT | `workspaceId` (path), `chunkIds` (query), `citationIds` (query) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/citation/{citationId}` | Bearer JWT | `workspaceId` (path), `citationId` (path) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/citations/content/{contentId}` | Bearer JWT | `workspaceId` (path), `contentId` (path) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/citations/resolve` | Bearer JWT | `workspaceId` (path), `chunkIds` (query), `citationIds` (query) | - | `200` |
| `GET` | `/api/workspaces/{workspaceId}/citations/{citationId}` | Bearer JWT | `workspaceId` (path), `citationId` (path) | - | `200` |

### 8. Document Export (DOCX & PDF)

| Method | Endpoint | Auth | Params | Request Body | Responses |
| :---: | :--- | :---: | :--- | :--- | :---: |
| `GET` | `/api/workspaces/{workspaceId}/export/{generationId}` | Bearer JWT | `workspaceId` (path), `generationId` (path), `format` (query), `exportMode` (query), `includeCitations` (query) | - | `200` |
| `POST` | `/api/workspaces/{workspaceId}/export/{generationId}` | Bearer JWT | `workspaceId` (path), `generationId` (path), `format` (query), `exportMode` (query) | `ExportRequestDto` (application/json) | `200` |

---

## 4. Danh Mục DTO Schemas (`components.schemas` — 41 Schemas)

| Schema Name | Type | Các trường dữ liệu chính (Properties) |
| :--- | :---: | :--- |
| `ApiResponseAuthResponse` | `object` | `success`, `message`, `data`, `error`, `timestamp` |
| `ApiResponseCitationResolutionDto` | `object` | `success`, `message`, `data`, `error`, `timestamp` |
| `ApiResponseGenerationResponseDto` | `object` | `success`, `message`, `data`, `error`, `timestamp` |
| `ApiResponseListCitationResolutionDto` | `object` | `success`, `message`, `data`, `error`, `timestamp` |
| `ApiResponseListGenerationResponseDto` | `object` | `success`, `message`, `data`, `error`, `timestamp` |
| `ApiResponseListListResponse` | `object` | `success`, `message`, `data`, `error`, `timestamp` |
| `ApiResponseListResponse` | `object` | `success`, `message`, `data`, `error`, `timestamp` |
| `ApiResponseMessageResponse` | `object` | `success`, `message`, `data`, `error`, `timestamp` |
| `ApiResponseProfileResponse` | `object` | `success`, `message`, `data`, `error`, `timestamp` |
| `ApiResponseResponse` | `object` | `success`, `message`, `data`, `error`, `timestamp` |
| `ApiResponseUploadResponse` | `object` | `success`, `message`, `data`, `error`, `timestamp` |
| `ApiResponseVersionTreeDto` | `object` | `success`, `message`, `data`, `error`, `timestamp` |
| `ApiResponseVoid` | `object` | `success`, `message`, `data`, `error`, `timestamp` |
| `AppleLoginRequest` | `object` | `idToken`, `fullName` |
| `AuthResponse` | `object` | `token`, `email`, `fullName`, `role`, `avatarUrl`, `requiresEmailVerification`, `message` |
| `ChangePasswordRequest` | `object` | `oldPassword`, `newPassword` |
| `CitationResolutionDto` | `object` | `citationId`, `contentId`, `chunkId`, `documentId`, `fileName`, `sourcePage`, `sourceLocation`, `excerpt`, `citationText`, `relevanceScore`, … (+4) |
| `CreateRequest` | `object` | `name`, `description`, `subject`, `gradeLevel` |
| `ExportRequestDto` | `object` | `includeCitations`, `fileName`, `exportMode`, `contentType`, `contentData` |
| `FacebookLoginRequest` | `object` | `accessToken` |
| `ForgotPasswordRequest` | `object` | `email` |
| `GenerationRequestDto` | `object` | `subject`, `gradeLevel`, `topic`, `objectives`, `durationMinutes`, `instructions`, `documentIds`, `numQuestions`, `questionTypes`, `difficulty`, … (+3) |
| `GenerationResponseDto` | `object` | `id`, `workspaceId`, `contentType`, `title`, `contentData`, `reviewStatus`, `version`, `parentId`, `createdAt`, `updatedAt` |
| `GoogleLoginRequest` | `object` | `credential` |
| `ListResponse` | `object` | `id`, `fileName`, `fileType`, `fileSize`, `processingStatus`, `errorMessage`, `subject`, `gradeLevel`, `topic`, `chunkCount`, … (+1) |
| `LoginRequest` | `object` | `email`, `password` |
| `MessageResponse` | `object` | `message`, `token` |
| `ProfileResponse` | `object` | `id`, `email`, `fullName`, `role`, `isActive`, `avatarUrl`, `educationLevel`, `subjects`, `notificationPreferences`, `plan`, … (+1) |
| `RegenerateRequestDto` | `object` | `instructions` |
| `RegisterRequest` | `object` | `email`, `password`, `fullName` |
| `ResendVerificationRequest` | `object` | `email` |
| `ResetPasswordRequest` | `object` | `token`, `newPassword` |
| `Response` | `object` | `id`, `name`, `description`, `subject`, `gradeLevel`, `createdAt`, `updatedAt` |
| `UpdateLessonContentRequestDto` | `object` | `contentData`, `reviewStatus`, `title` |
| `UpdateNotificationsRequest` | `object` | `notificationPreferences` |
| `UpdatePlanRequest` | `object` | `plan` |
| `UpdateProfileRequest` | `object` | `fullName`, `avatarUrl`, `educationLevel`, `subjects` |
| `UpdateRequest` | `object` | `name`, `description`, `subject`, `gradeLevel` |
| `UploadResponse` | `object` | `id`, `workspaceId`, `fileName`, `fileType`, `fileSize`, `processingStatus`, `errorMessage`, `createdAt` |
| `VerifyEmailRequest` | `object` | `token` |
| `VersionTreeDto` | `object` | `rootId`, `currentId`, `currentVersion`, `latestVersion`, `totalVersions`, `versions` |
