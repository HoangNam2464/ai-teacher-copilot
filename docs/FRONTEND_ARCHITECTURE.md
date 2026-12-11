# AI Teacher Copilot — Đặc Tả Kiến Trúc Frontend & Quản Lý Trạng Thái (`[FE-021]`)

> **Stack thực tế (`frontend/`)**: React 18 + Vite 5 + Zustand + React Router v6 + Axios + Tailwind CSS / Design Tokens + `react-i18next` (`vi` / `en`).  
> **Đồng bộ mã nguồn**: Phản ánh 100% cây thư mục thực tế trong `frontend/src/` trên nhánh `develop`.

---

## 1. Nguyên tắc Kiến trúc Cốt lõi

1. **Gateway-Only Communication**: Toàn bộ yêu cầu từ trình duyệt đi qua Axios instance duy nhất ([services/api.js](file:///d:/DU_AN_2026/Python/ai-teacher-copilot/frontend/src/services/api.js)) tới Spring Boot REST Gateway (`/api/*`). Trình duyệt **tuyệt đối không** gọi trực tiếp FastAPI AI Service.
2. **Zustand Reactive State + Cross-Account Isolation**: Trạng thái phiên đăng nhập (`useAuthStore`) và không gian làm việc (`useWorkspaceStore`) được cô lập chặt chẽ; mỗi lần đăng nhập mới hoặc đăng xuất đều tự động gọi `useWorkspaceStore.getState().reset()` để ngăn rò rỉ cache giữa các tài khoản giáo viên.
3. **Single Source of Truth (SSOT) Routing**: Toàn bộ đường dẫn ứng dụng được định nghĩa tập trung tại [routes/paths.js](file:///d:/DU_AN_2026/Python/ai-teacher-copilot/frontend/src/routes/paths.js) và bảo vệ qua [routes/PrivateRoute.jsx](file:///d:/DU_AN_2026/Python/ai-teacher-copilot/frontend/src/routes/PrivateRoute.jsx).
4. **Draft-First & Citation-Grounded UI**: Mọi học liệu AI sinh ra hiển thị kèm `DraftDisclaimerBanner`, huy hiệu trích dẫn (`CitationBadge` + `CitationModal` / `SourceDrawer`), hỗ trợ chỉnh sửa trực tiếp (`InlineLessonEditor`, `QuizCanvas`) và tái tạo cục bộ (`LocalRegenerateModal`).

---

## 2. Bản đồ Cấu trúc Thư mục Thực tế (`frontend/src/`)

```text
frontend/src/
├── App.jsx                                 # Root App bọc QueryProvider, AuthContext, ErrorBoundary & AppRoutes
├── main.jsx                                # Vite Entrypoint nạp i18n & CSS Design Tokens
├── config/
│   ├── api.js                              # API_CONFIG (baseURL = VITE_API_URL || '/api', timeout = 120000ms)
│   ├── appConfig.js                        # Cấu hình giới hạn upload (50MB), định dạng PDF/DOCX/TXT
│   └── sidebarData.js                      # Cấu hình điều hướng Sidebar của DashboardLayout
├── routes/
│   ├── paths.js                            # Từ điển hằng số URL (PATHS.*)
│   ├── AppRoutes.jsx                       # Cây định tuyến PublicLayout / AuthLayout / PrivateRoute + DashboardLayout
│   └── PrivateRoute.jsx                    # Route Guard xác thực JWT
├── layouts/
│   ├── PublicLayout.jsx                    # Layout trang chủ giới thiệu (Header + Footer)
│   ├── AuthLayout.jsx                      # Layout tối giản căn giữa cho Login / Register / Forgot / Verify
│   ├── DashboardLayout.jsx                 # Layout chính cho giáo viên (Sidebar, Header, Workspace Switcher)
│   └── FocusLayout.jsx                     # Layout tập trung khi biên tập học liệu
├── stores/                                 # Tầng Quản lý Trạng thái Toàn cục (Zustand)
│   ├── authStore.js                        # useAuthStore: token, user, isAuthenticated, setAuth, updateUser, logout
│   ├── workspaceStore.js                   # useWorkspaceStore: workspaces, activeWorkspace, CRUD & cache-first sync
│   ├── useNotificationsStore.js            # Quản lý hàng đợi thông báo & trạng thái tiến trình
│   └── gamificationStore.js                # Chuỗi hoạt động và thống kê sử dụng của giáo viên
├── services/                               # Tầng Giao tiếp API (Axios)
│   ├── api.js                              # Axios Client trung tâm + Request JWT Interceptor + 401 Refresh/Redirect
│   ├── auth.js                             # Đăng ký, đăng nhập, OAuth (Google/Apple/Facebook), quên mật khẩu, tokenStorage
│   ├── user.js                             # Hồ sơ giáo viên (/users/me), đổi mật khẩu, cài đặt thông báo & gói cước
│   ├── workspace.js                        # CRUD Workspace (/workspaces)
│   ├── documents.js                        # Upload Multipart PDF/DOCX/TXT, polling trạng thái ingestion, xóa tài liệu
│   ├── generation.js                       # Sinh Lesson Plan, Quiz (Bloom), Rubric, lưu chỉnh sửa inline & regenerate
│   ├── history.js                          # Truy vấn lịch sử học liệu, chuỗi phiên bản (lineage) & cây phiên bản (tree)
│   ├── citation.js                         # Giải nghĩa nguồn trích dẫn (chunk, số trang, độ tương đồng cosine)
│   └── export.js                           # Xuất và tải xuống Blob DOCX / PDF (học sinh & giáo viên)
├── features/                               # Các Module Nghiệp vụ Chuyên sâu
│   ├── workspace/components/               # WorkspaceCreateEditModal, WorkspaceDeleteConfirmModal
│   ├── documents/components/               # DocumentUploadZone, DocumentRow, DocumentDetailModal
│   ├── lesson-planner/components/          # LessonPlanCanvas, ActivityTimelineItem, LocalRegenerateModal
│   ├── quiz-generator/components/          # QuizCanvas, QuestionCard, LocalRegenerateModal
│   └── history/components/                 # HistoryRow, HistoryDetailModal
├── components/                             # Thành phần Giao diện Tái sử dụng
│   ├── ui/                                 # Button, Card, Input, Badge, Alert, Spinner, ErrorBoundary, BloomTaxonomyTag
│   ├── citation/                           # CitationBadge, CitationModal, SourceCitationPanel
│   ├── export/                             # ExportDropdown, ExportModal, QuizExportButtons
│   ├── history/                            # RegenerationModal, VersionCompareView, VersionTreeDrawer
│   ├── lesson-planner/                     # InlineLessonEditor
│   ├── quiz/                               # BloomBadge, BloomFilter, BloomFilterBar
│   ├── rubric/                             # RubricTableView
│   └── landing/                            # HeroSection, FeaturesSection, HowItWorksSection, CTASection...
├── core/components/feedback/               # DraftDisclaimerBanner, InsufficientEvidenceAlert, EmptyState
├── pages/                                  # Các Trang theo Route
│   ├── landing/HomePage.jsx
│   ├── auth/                               # LoginPage, RegisterPage, ForgotPasswordPage, ResetPasswordPage, VerifyEmailPage, OnboardingPage
│   ├── dashboard/                          # DashboardHomePage, AnalyticsPage
│   ├── workspace/WorkspaceListPage.jsx
│   ├── documents/DocumentManagementPage.jsx
│   ├── lesson-planner/LessonPlannerPage.jsx
│   ├── quiz-generator/QuizGeneratorPage.jsx
│   ├── history/HistoryListPage.jsx
│   └── settings/                           # SettingsPage, Profile, Account, Appearance, Notification, Subscription
├── hooks/                                  # useAuth, useWorkspace, useAutoSave, useDebounce
├── lib/                                    # i18n.js (đa ngôn ngữ Việt/Anh), utils.js
└── locales/                                # vi.json, en.json
```

---

## 3. Kiến trúc Quản lý Trạng thái (Zustand Stores)

```mermaid
flowchart LR
    UI["React Pages & Feature Canvases"] --> AUTH["useAuthStore\n(token, user, isAuthenticated)"]
    UI --> WS["useWorkspaceStore\n(workspaces, activeWorkspace)"]
    UI --> NOTIF["useNotificationsStore\n(toasts, async job alerts)"]
    AUTH -- "login / logout -> reset()" --> WS
    WS --> SVC["Domain Services\n(workspace, documents, generation,\nhistory, citation, export)"]
    SVC --> AXIOS["Axios Client (services/api.js)\n• Inject Authorization: Bearer <JWT>\n• Handle 401 Refresh / Logout Redirect"]
    AXIOS --> BE["Spring Boot REST Gateway (/api/*)"]
```

### 3.1. `useAuthStore` ([stores/authStore.js](file:///d:/DU_AN_2026/Python/ai-teacher-copilot/frontend/src/stores/authStore.js))
- **State**: `token`, `user`, `isAuthenticated`.
- **Actions**:
  - `setAuth(token, user)`: Lưu JWT qua `tokenStorage`, lưu `user` vào `localStorage`, gọi `useWorkspaceStore.getState().reset()` để xóa sạch cache workspace cũ.
  - `updateUser(updatedFields)`: Cập nhật thông tin hồ sơ giáo viên đồng bộ giữa RAM và `localStorage`.
  - `logout()`: Xóa token, `active_workspace_id`, reset `workspaceStore` và đưa trạng thái về khách.

### 3.2. `useWorkspaceStore` ([stores/workspaceStore.js](file:///d:/DU_AN_2026/Python/ai-teacher-copilot/frontend/src/stores/workspaceStore.js))
- **State**: `workspaces`, `activeWorkspace`, `currentUserId`, `isLoading`, `isInitialized`, `error`.
- **Chiến lược Cache-First**: `fetchWorkspaces(force = false)` kiểm tra `isInitialized` và đối chiếu `currentUserId` với `authUserId`. Nếu cùng giáo viên và đã tải danh sách, store trả về tức thì không phát sinh request thừa.
- **Khôi phục ngữ cảnh**: Tự động đồng bộ `active_workspace_id` với `localStorage`; khi xóa workspace đang mở sẽ tự động chuyển `activeWorkspace` sang workspace kế tiếp (hoặc `null`).

---

## 4. Luồng Dữ liệu Điển hình: Upload → RAG Generation → Citation → Export

```mermaid
sequenceDiagram
    actor T as Giáo viên (Browser)
    participant P as LessonPlannerPage / QuizGeneratorPage
    participant A as Axios Client (api.js)
    participant SB as Spring Boot (/api)
    participant FA as FastAPI AI Service (Internal)

    T->>P: 1. Tải tài liệu PDF/DOCX vào Active Workspace
    P->>A: POST /api/workspaces/{wsId}/documents (Multipart)
    A->>SB: Kèm Header Authorization: Bearer <JWT>
    SB-->>P: 201 Created (processingStatus = PENDING)
    loop Polling mỗi 1.5–2s
        P->>A: GET /api/workspaces/{wsId}/documents
        SB-->>P: processingStatus = READY (chunkCount > 0)
    end

    T->>P: 2. Nhập Chủ đề / Khối lớp / Thời lượng / Phân bổ Bloom
    P->>A: POST /api/workspaces/{wsId}/generate/lesson-plan (hoặc /quiz)
    A->>SB: Xác thực quyền sở hữu Workspace
    SB->>FA: POST /generation/lesson-plan (X-API-Key nội bộ)
    FA-->>SB: JSON chuẩn Schema + source_chunk_ids (hoặc insufficient_evidence)
    SB-->>P: Lưu generated_contents (v1, DRAFT) + content_citations

    alt Không đủ ngữ cảnh (insufficient_evidence)
        P-->>T: Hiển thị InsufficientEvidenceAlert (không bịa nội dung)
    else Sinh thành công
        P-->>T: Render DraftDisclaimerBanner + Canvas + CitationBadge
        T->>P: 3. Bấm CitationBadge xem trích dẫn hoặc sửa Inline & Lưu
        P->>A: PUT /api/workspaces/{wsId}/generate/{id}
        T->>P: 4. Xuất file Word (DOCX) hoặc PDF
        P->>A: GET /api/workspaces/{wsId}/export/{id}?format=docx (responseType: blob)
        A-->>T: downloadHelper kích hoạt tải tệp về máy
    end
```

---

## 5. Bảo vệ Tuyến đường & Xử lý Lỗi Giao diện (`[FE-020]`)

- **Route Guard ([PrivateRoute.jsx](file:///d:/DU_AN_2026/Python/ai-teacher-copilot/frontend/src/routes/PrivateRoute.jsx))**: Chặn mọi truy cập chưa đăng nhập vào `/dashboard/*`, chuyển hướng an toàn về `/login`.
- **Error Boundary ([ErrorBoundary.jsx](file:///d:/DU_AN_2026/Python/ai-teacher-copilot/frontend/src/components/ui/ErrorBoundary.jsx))**: Bọc toàn ứng dụng để bắt lỗi render không mong muốn, giữ giao diện ổn định không trắng trang.
- **Đa ngôn ngữ (`react-i18next`)**: Khởi tạo tại [lib/i18n.js](file:///d:/DU_AN_2026/Python/ai-teacher-copilot/frontend/src/lib/i18n.js) với hai bộ từ điển đầy đủ Tiếng Việt (`locales/vi.json`) và Tiếng Anh (`locales/en.json`).
