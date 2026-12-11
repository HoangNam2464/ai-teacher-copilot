package com.aiteachercopilot.config;

import io.swagger.v3.oas.models.Components;
import io.swagger.v3.oas.models.OpenAPI;
import io.swagger.v3.oas.models.info.Contact;
import io.swagger.v3.oas.models.info.Info;
import io.swagger.v3.oas.models.security.SecurityRequirement;
import io.swagger.v3.oas.models.security.SecurityScheme;
import io.swagger.v3.oas.models.servers.Server;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import java.util.List;

/**
 * OpenAPI 3.0 & Swagger UI Configuration [BE-037].
 * Exposes interactive documentation at /api/swagger-ui/index.html and JSON spec at /api/v3/api-docs.
 */
@Configuration
public class OpenApiConfig {

    private static final String SECURITY_SCHEME_NAME = "bearerAuth";

    @Bean
    public OpenAPI aiTeacherCopilotOpenAPI() {
        return new OpenAPI()
                .info(new Info()
                        .title("AI Teacher Copilot — Core Backend REST API")
                        .version("1.0.0")
                        .description("Curriculum-Grounded AI Teaching Assistant for K-12 Teachers. "
                                + "Provides JWT Authentication, Multi-Tenant Teacher Workspaces, Document Upload & MinIO Ingestion, "
                                + "RAG-Grounded Lesson Plan / Quiz / Rubric Generation, Versioned Review History, "
                                + "End-to-End Citation Traceability, and Word (DOCX) / PDF Export.")
                        .contact(new Contact()
                                .name("AI Teacher Copilot Engineering")
                                .email("noreply@aiteachercopilot.com")))
                .servers(List.of(
                        new Server().url("/api").description("Default API Context Path")
                ))
                .addSecurityItem(new SecurityRequirement().addList(SECURITY_SCHEME_NAME))
                .components(new Components()
                        .addSecuritySchemes(SECURITY_SCHEME_NAME,
                                new SecurityScheme()
                                        .name(SECURITY_SCHEME_NAME)
                                        .type(SecurityScheme.Type.HTTP)
                                        .scheme("bearer")
                                        .bearerFormat("JWT")
                                        .description("Supply the JWT token issued by POST /api/auth/login")));
    }
}
