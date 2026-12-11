package com.aiteachercopilot.e2e;

import com.aiteachercopilot.document.DocumentChunk;
import com.aiteachercopilot.document.DocumentChunkRepository;
import com.aiteachercopilot.document.DocumentRepository;
import com.aiteachercopilot.generation.ContentCitationRepository;
import com.aiteachercopilot.generation.GeneratedContentRepository;
import com.aiteachercopilot.user.User;
import com.aiteachercopilot.user.UserRepository;
import com.aiteachercopilot.workspace.WorkspaceRepository;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.minio.MinioClient;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.core.ParameterizedTypeReference;
import org.springframework.http.MediaType;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.publisher.Mono;

import java.io.ByteArrayInputStream;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.function.Function;
import java.util.zip.ZipInputStream;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.multipart;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * Automated End-to-End User Journey Test Suite [QA-029 / ATC-102].
 *
 * Covers the complete K-12 teacher workflow:
 * 1. AC-1: Register & Login flow (JWT issuance + protected route verification)
 * 2. AC-2: Workspace creation & Document upload flow (MinIO + PostgreSQL)
 * 3. AC-3: RAG Lesson Plan & Quiz generation flow (structured output + citation persistence)
 * 4. AC-4: Inline review/edit + Word (DOCX) and PDF export flow (binary format validation)
 * 5. AC-5: Fully automated repeatable JUnit 5 execution
 */
@SpringBootTest
@AutoConfigureMockMvc
@ActiveProfiles("test")
@DisplayName("QA-029: Automated End-to-End User Journey Test Suite")
public class E2ETestSuite {

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private ObjectMapper objectMapper;

    @Autowired
    private UserRepository userRepository;

    @Autowired
    private WorkspaceRepository workspaceRepository;

    @Autowired
    private DocumentRepository documentRepository;

    @Autowired
    private DocumentChunkRepository documentChunkRepository;

    @Autowired
    private GeneratedContentRepository generatedContentRepository;

    @Autowired
    private ContentCitationRepository contentCitationRepository;

    @MockBean
    private MinioClient minioClient;

    @MockBean
    private WebClient aiServiceWebClient;

    @BeforeEach
    void setUp() {
        contentCitationRepository.deleteAll();
        generatedContentRepository.deleteAll();
        documentChunkRepository.deleteAll();
        documentRepository.deleteAll();
        workspaceRepository.deleteAll();
        userRepository.deleteAll();
    }

    @SuppressWarnings("unchecked")
    private void stubAiServiceForJourney(UUID chunkId) {
        WebClient.RequestBodyUriSpec uriSpec = mock(WebClient.RequestBodyUriSpec.class);
        WebClient.RequestBodySpec bodySpec = mock(WebClient.RequestBodySpec.class);
        WebClient.RequestHeadersSpec headersSpec = mock(WebClient.RequestHeadersSpec.class);
        WebClient.ResponseSpec ingestionResponseSpec = mock(WebClient.ResponseSpec.class);
        WebClient.ResponseSpec lessonResponseSpec = mock(WebClient.ResponseSpec.class);
        WebClient.ResponseSpec quizResponseSpec = mock(WebClient.ResponseSpec.class);

        when(aiServiceWebClient.post()).thenReturn(uriSpec);

        // Ingestion trigger: post().uri(Function).retrieve().bodyToMono(Void.class)
        when(uriSpec.uri(any(Function.class))).thenReturn(bodySpec);
        when(bodySpec.retrieve()).thenReturn(ingestionResponseSpec);
        when(ingestionResponseSpec.bodyToMono(Void.class)).thenReturn(Mono.empty());

        // Lesson plan generation: post().uri("/generation/lesson-plan")
        WebClient.RequestBodySpec lessonBodySpec = mock(WebClient.RequestBodySpec.class);
        WebClient.RequestHeadersSpec lessonHeadersSpec = mock(WebClient.RequestHeadersSpec.class);
        when(uriSpec.uri("/generation/lesson-plan")).thenReturn(lessonBodySpec);
        when(lessonBodySpec.bodyValue(any())).thenReturn(lessonHeadersSpec);
        when(lessonHeadersSpec.retrieve()).thenReturn(lessonResponseSpec);

        Map<String, Object> lessonPayload = Map.of(
                "status", "success",
                "data", Map.of(
                        "title", "Kế hoạch bài dạy: Định lý Pytago (Toán 8)",
                        "subject", "Toán",
                        "grade_level", "Lớp 8",
                        "topic", "Định lý Pytago",
                        "duration_minutes", 45,
                        "objectives", List.of("Phát biểu được định lý Pytago thuận và đảo", "Tính được độ dài cạnh tam giác vuông"),
                        "activities", List.of(
                                Map.of("name", "Hoạt động 1: Khởi động", "duration_minutes", 5, "description", "Đo cạnh tam giác vuông 3-4-5", "teacher_actions", "Đặt câu hỏi gợi mở", "student_actions", "Thảo luận nhóm"),
                                Map.of("name", "Hoạt động 2: Hình thành kiến thức", "duration_minutes", 25, "description", "Chứng minh BC^2 = AB^2 + AC^2", "teacher_actions", "Hướng dẫn chứng minh", "student_actions", "Ghi chép và thực hành"),
                                Map.of("name", "Hoạt động 3: Luyện tập", "duration_minutes", 15, "description", "Giải bài tập SGK Toán 8", "teacher_actions", "Nhận xét kết quả", "student_actions", "Làm bài tập")
                        ),
                        "source_chunk_ids", List.of(chunkId.toString())
                )
        );
        when(lessonResponseSpec.bodyToMono(any(ParameterizedTypeReference.class)))
                .thenReturn(Mono.just(lessonPayload));

        // Quiz generation: post().uri("/generation/quiz")
        WebClient.RequestBodySpec quizBodySpec = mock(WebClient.RequestBodySpec.class);
        WebClient.RequestHeadersSpec quizHeadersSpec = mock(WebClient.RequestHeadersSpec.class);
        when(uriSpec.uri("/generation/quiz")).thenReturn(quizBodySpec);
        when(quizBodySpec.bodyValue(any())).thenReturn(quizHeadersSpec);
        when(quizHeadersSpec.retrieve()).thenReturn(quizResponseSpec);

        Map<String, Object> quizPayload = Map.of(
                "status", "success",
                "data", Map.of(
                        "title", "Kiểm tra 15 phút: Định lý Pytago",
                        "subject", "Toán",
                        "grade_level", "Lớp 8",
                        "topic", "Định lý Pytago",
                        "questions", List.of(
                                Map.of(
                                        "question_number", 1,
                                        "type", "MCQ",
                                        "question_text", "Tam giác ABC vuông tại A có AB = 3cm, AC = 4cm. Độ dài cạnh huyền BC là:",
                                        "options", List.of("5cm", "6cm", "7cm", "25cm"),
                                        "correct_answer", "A",
                                        "explanation", "BC^2 = 3^2 + 4^2 = 25 => BC = 5cm",
                                        "bloom_taxonomy_level", "Apply",
                                        "source_chunk_ids", List.of(chunkId.toString())
                                )
                        ),
                        "source_chunk_ids", List.of(chunkId.toString())
                )
        );
        when(quizResponseSpec.bodyToMono(any(ParameterizedTypeReference.class)))
                .thenReturn(Mono.just(quizPayload));
    }

    @Test
    @DisplayName("Full K-12 Teacher Journey: Register -> Login -> Workspace -> Upload -> Generate Lesson & Quiz -> Edit -> Export DOCX/PDF")
    void fullTeacherEndToEndUserJourney() throws Exception {
        // =====================================================================
        // STEP 1 (AC-1): Register & Login Flow
        // =====================================================================
        String email = "e2e.teacher@school.edu.vn";
        String password = "TeacherE2E!2026";

        mockMvc.perform(post("/auth/register")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of(
                                "email", email,
                                "password", password,
                                "fullName", "Cô Minh Anh"
                        ))))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.success").value(true));

        // Activate account if email verification is enabled
        User registered = userRepository.findByEmail(email).orElseThrow();
        registered.setIsActive(true);
        userRepository.save(registered);

        MvcResult loginResult = mockMvc.perform(post("/auth/login")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of(
                                "email", email,
                                "password", password
                        ))))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.token").isNotEmpty())
                .andReturn();

        JsonNode loginJson = objectMapper.readTree(loginResult.getResponse().getContentAsString());
        String jwtToken = loginJson.path("data").path("token").asText();
        assertThat(jwtToken).isNotBlank();

        // =====================================================================
        // STEP 2 (AC-2): Workspace Creation & Document Upload Flow
        // =====================================================================
        MvcResult wsResult = mockMvc.perform(post("/workspaces")
                        .header("Authorization", "Bearer " + jwtToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of(
                                "name", "Toán 8 - Hình học E2E",
                                "description", "Không gian dạy học kiểm thử E2E",
                                "subject", "Toán",
                                "gradeLevel", "Lớp 8"
                        ))))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.data.id").isNotEmpty())
                .andReturn();

        UUID workspaceId = UUID.fromString(
                objectMapper.readTree(wsResult.getResponse().getContentAsString())
                        .path("data").path("id").asText()
        );

        // Prepare AI service stub for ingestion trigger before upload
        stubAiServiceForJourney(UUID.randomUUID());

        MockMultipartFile txtFile = new MockMultipartFile(
                "file",
                "dinh_ly_pytago.txt",
                "text/plain",
                "Trong tam giác vuông ABC vuông tại A: BC^2 = AB^2 + AC^2. Ví dụ: 3^2 + 4^2 = 5^2.".getBytes(StandardCharsets.UTF_8)
        );

        MvcResult uploadResult = mockMvc.perform(multipart("/workspaces/{workspaceId}/documents", workspaceId)
                        .file(txtFile)
                        .param("subject", "Toán")
                        .param("gradeLevel", "Lớp 8")
                        .param("topic", "Định lý Pytago")
                        .header("Authorization", "Bearer " + jwtToken))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.data.id").isNotEmpty())
                .andExpect(jsonPath("$.data.processingStatus").value("PENDING"))
                .andReturn();

        UUID documentId = UUID.fromString(
                objectMapper.readTree(uploadResult.getResponse().getContentAsString())
                        .path("data").path("id").asText()
        );

        // Simulate indexed chunk in database for citation provenance resolution
        DocumentChunk indexedChunk = documentChunkRepository.save(DocumentChunk.builder()
                .documentId(documentId)
                .workspaceId(workspaceId)
                .chunkIndex(0)
                .sourcePage(1)
                .subject("Toán")
                .gradeLevel("Lớp 8")
                .topic("Định lý Pytago")
                .content("Trong tam giác vuông ABC vuông tại A: BC^2 = AB^2 + AC^2.")
                .build());

        // Re-stub AI service with the actual persisted chunk UUID
        stubAiServiceForJourney(indexedChunk.getId());

        // =====================================================================
        // STEP 3 (AC-3): RAG Generation Flow (Lesson Plan + Quiz + Citations)
        // =====================================================================
        MvcResult lessonResult = mockMvc.perform(post("/workspaces/{workspaceId}/generation/lesson-plan", workspaceId)
                        .header("Authorization", "Bearer " + jwtToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of(
                                "subject", "Toán",
                                "gradeLevel", "Lớp 8",
                                "topic", "Định lý Pytago",
                                "durationMinutes", 45,
                                "documentIds", List.of(documentId.toString())
                        ))))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.id").isNotEmpty())
                .andExpect(jsonPath("$.data.contentType").value("LESSON_PLAN"))
                .andExpect(jsonPath("$.data.reviewStatus").value("DRAFT"))
                .andReturn();

        UUID lessonId = UUID.fromString(
                objectMapper.readTree(lessonResult.getResponse().getContentAsString())
                        .path("data").path("id").asText()
        );

        // Verify citation traceability linked to uploaded document
        mockMvc.perform(get("/workspaces/{workspaceId}/generation/{contentId}/citations", workspaceId, lessonId)
                        .header("Authorization", "Bearer " + jwtToken))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data").isArray())
                .andExpect(jsonPath("$.data[0].documentId").value(documentId.toString()));

        // Generate Quiz
        MvcResult quizResult = mockMvc.perform(post("/workspaces/{workspaceId}/generation/quiz", workspaceId)
                        .header("Authorization", "Bearer " + jwtToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of(
                                "subject", "Toán",
                                "gradeLevel", "Lớp 8",
                                "topic", "Định lý Pytago",
                                "numQuestions", 5,
                                "documentIds", List.of(documentId.toString())
                        ))))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.contentType").value("QUIZ"))
                .andReturn();

        UUID quizId = UUID.fromString(
                objectMapper.readTree(quizResult.getResponse().getContentAsString())
                        .path("data").path("id").asText()
        );

        // Teacher inline review & approve lesson plan
        mockMvc.perform(put("/workspaces/{workspaceId}/generation/{id}", workspaceId, lessonId)
                        .header("Authorization", "Bearer " + jwtToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of(
                                "title", "Giáo án đã duyệt: Định lý Pytago (Toán 8)",
                                "reviewStatus", "APPROVED"
                        ))))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.reviewStatus").value("APPROVED"));

        // =====================================================================
        // STEP 4 (AC-4): Word (DOCX) & PDF Export Flow
        // =====================================================================
        MvcResult docxResult = mockMvc.perform(get("/workspaces/{workspaceId}/export/{generationId}", workspaceId, lessonId)
                        .param("format", "DOCX")
                        .header("Authorization", "Bearer " + jwtToken))
                .andExpect(status().isOk())
                .andReturn();

        byte[] docxBytes = docxResult.getResponse().getContentAsByteArray();
        assertThat(docxBytes.length).isGreaterThan(1000);
        // Verify PK OpenXML ZIP signature and word/document.xml entry
        assertThat(docxBytes[0]).isEqualTo((byte) 0x50);
        assertThat(docxBytes[1]).isEqualTo((byte) 0x4B);
        boolean hasDocumentXml = false;
        try (ZipInputStream zis = new ZipInputStream(new ByteArrayInputStream(docxBytes))) {
            var entry = zis.getNextEntry();
            while (entry != null) {
                if ("word/document.xml".equals(entry.getName())) {
                    hasDocumentXml = true;
                    break;
                }
                entry = zis.getNextEntry();
            }
        }
        assertThat(hasDocumentXml).isTrue();

        // Verify Quiz PDF export too
        MvcResult pdfResult = mockMvc.perform(get("/workspaces/{workspaceId}/export/{generationId}", workspaceId, quizId)
                        .param("format", "PDF")
                        .param("exportMode", "TEACHER_GUIDE")
                        .header("Authorization", "Bearer " + jwtToken))
                .andExpect(status().isOk())
                .andReturn();

        byte[] pdfBytes = pdfResult.getResponse().getContentAsByteArray();
        assertThat(pdfBytes.length).isGreaterThan(500);
        assertThat(new String(pdfBytes, 0, 4, StandardCharsets.ISO_8859_1)).isEqualTo("%PDF");
    }
}
