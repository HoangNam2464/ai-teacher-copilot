package com.aiteachercopilot.auth;

import com.aiteachercopilot.common.service.EmailService;
import com.aiteachercopilot.user.User;
import com.aiteachercopilot.user.UserRepository;
import jakarta.mail.Session;
import jakarta.mail.internet.MimeMessage;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.http.HttpStatus;
import org.springframework.mail.javamail.JavaMailSender;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.server.ResponseStatusException;

import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.Optional;
import java.util.Properties;
import java.util.concurrent.*;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.*;

@SpringBootTest
@ActiveProfiles("test")
class AuthSingleUseAndSecurityIntegrationTest {

    @Autowired
    private AuthService authService;

    @Autowired
    private UserRepository userRepository;

    @Autowired
    private JwtTokenProvider tokenProvider;

    @MockBean
    private EmailService emailService;

    @BeforeEach
    void setUp() {
        reset(emailService);
        userRepository.deleteAll();
    }

    private AuthDto.RegisterRequest regReq(String email, String password, String fullName) {
        AuthDto.RegisterRequest r = new AuthDto.RegisterRequest();
        r.setEmail(email);
        r.setPassword(password);
        r.setFullName(fullName);
        return r;
    }

    private AuthDto.VerifyEmailRequest verifyReq(String token) {
        AuthDto.VerifyEmailRequest r = new AuthDto.VerifyEmailRequest();
        r.setToken(token);
        return r;
    }

    private AuthDto.ResendVerificationRequest resendReq(String email) {
        AuthDto.ResendVerificationRequest r = new AuthDto.ResendVerificationRequest();
        r.setEmail(email);
        return r;
    }

    private AuthDto.ForgotPasswordRequest forgotReq(String email) {
        AuthDto.ForgotPasswordRequest r = new AuthDto.ForgotPasswordRequest();
        r.setEmail(email);
        return r;
    }

    private AuthDto.ResetPasswordRequest resetReq(String token, String newPassword) {
        AuthDto.ResetPasswordRequest r = new AuthDto.ResetPasswordRequest();
        r.setToken(token);
        r.setNewPassword(newPassword);
        return r;
    }

    private String extractToken(String url) {
        return url.substring(url.indexOf("token=") + 6);
    }

    @Test
    void verificationToken_isSingleUse_andOldTokenInvalidatedAfterResend() {
        ArgumentCaptor<String> urlCap = ArgumentCaptor.forClass(String.class);
        authService.register(regReq("verify.qa@example.test", "StrongPass!2026", "Co QA"));
        verify(emailService).sendVerificationEmail(eq("verify.qa@example.test"), eq("Co QA"), urlCap.capture());
        String firstToken = extractToken(urlCap.getValue());

        // Resend generates a new token and invalidates the old one
        authService.resendVerification(resendReq("verify.qa@example.test"));
        verify(emailService, times(2)).sendVerificationEmail(eq("verify.qa@example.test"), eq("Co QA"), urlCap.capture());
        String secondToken = extractToken(urlCap.getValue());
        assertThat(secondToken).isNotEqualTo(firstToken);

        // Old token must fail
        assertThatThrownBy(() -> authService.verifyEmail(verifyReq(firstToken)))
                .isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("Invalid or consumed");

        // Latest token succeeds once
        authService.verifyEmail(verifyReq(secondToken));
        assertThat(userRepository.findByEmail("verify.qa@example.test").orElseThrow().getIsActive()).isTrue();

        // Reuse of consumed token must fail
        assertThatThrownBy(() -> authService.verifyEmail(verifyReq(secondToken)))
                .isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("Invalid or consumed");
    }

    @Test
    void expiredPurposeToken_isRejected() {
        String expiredReset = tokenProvider.generatePurposeToken("expired@example.test", "RESET_PASSWORD", -1000L);
        String expiredVerify = tokenProvider.generatePurposeToken("expired@example.test", "VERIFY_EMAIL", -1000L);

        assertThatThrownBy(() -> authService.resetPassword(resetReq(expiredReset, "NewPass!2026")))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> authService.verifyEmail(verifyReq(expiredVerify)))
                .isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void concurrentResetRequests_allowStrictlyOneSuccess() throws Exception {
        authService.register(regReq("race.qa@example.test", "OldPass!2026", "Co Race"));
        User u = userRepository.findByEmail("race.qa@example.test").orElseThrow();
        u.setIsActive(true);
        userRepository.saveAndFlush(u);

        ArgumentCaptor<String> urlCap = ArgumentCaptor.forClass(String.class);
        authService.forgotPassword(forgotReq("race.qa@example.test"));
        verify(emailService).sendPasswordResetEmail(eq("race.qa@example.test"), eq("Co Race"), urlCap.capture());
        String resetToken = extractToken(urlCap.getValue());

        ExecutorService pool = Executors.newFixedThreadPool(2);
        CountDownLatch startGate = new CountDownLatch(1);
        Callable<Boolean> task = () -> {
            startGate.await(5, TimeUnit.SECONDS);
            try {
                authService.resetPassword(resetReq(resetToken, "NewPass!2026"));
                return true;
            } catch (IllegalArgumentException ex) {
                return false;
            }
        };
        Future<Boolean> f1 = pool.submit(task);
        Future<Boolean> f2 = pool.submit(task);
        startGate.countDown();
        int successes = (f1.get(10, TimeUnit.SECONDS) ? 1 : 0) + (f2.get(10, TimeUnit.SECONDS) ? 1 : 0);
        pool.shutdownNow();

        assertThat(successes).isEqualTo(1);
    }

    @Test
    void smtpFailure_rollsBackUserRegistration() {
        doThrow(new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "MAIL_DELIVERY_FAILED"))
                .when(emailService).sendVerificationEmail(anyString(), anyString(), anyString());

        assertThatThrownBy(() -> authService.register(regReq("rollback.qa@example.test", "StrongPass!2026", "Co Rollback")))
                .isInstanceOf(ResponseStatusException.class)
                .hasMessageContaining("MAIL_DELIVERY_FAILED");

        assertThat(userRepository.existsByEmail("rollback.qa@example.test")).isFalse();
    }

    @Test
    void appleAndFacebookLogin_rejectUnverifiedTokensWith503() {
        AuthDto.AppleLoginRequest appleReq = new AuthDto.AppleLoginRequest();
        assertThatThrownBy(() -> authService.appleLogin(appleReq))
                .isInstanceOf(ResponseStatusException.class)
                .extracting(e -> ((ResponseStatusException) e).getStatusCode())
                .isEqualTo(HttpStatus.SERVICE_UNAVAILABLE);

        AuthDto.FacebookLoginRequest fbReq = new AuthDto.FacebookLoginRequest();
        fbReq.setAccessToken("forged.fb.token");
        assertThatThrownBy(() -> authService.facebookLogin(fbReq))
                .isInstanceOf(ResponseStatusException.class)
                .extracting(e -> ((ResponseStatusException) e).getStatusCode())
                .isEqualTo(HttpStatus.SERVICE_UNAVAILABLE);
    }

    @Test
    void emailService_sendsBilingualHtmlAndPlainTextMultipart() throws Exception {
        JavaMailSender mockSender = mock(JavaMailSender.class);
        MimeMessage mimeMessage = new MimeMessage(Session.getInstance(new Properties()));
        when(mockSender.createMimeMessage()).thenReturn(mimeMessage);

        EmailService realEmailService = new EmailService(Optional.of(mockSender));
        ReflectionTestUtils.setField(realEmailService, "mailEnabled", true);
        ReflectionTestUtils.setField(realEmailService, "fromEmail", "noreply@example.test");
        ReflectionTestUtils.setField(realEmailService, "senderName", "AI Teacher Copilot");

        realEmailService.sendVerificationEmail("teacher@example.test", "Co Lan", "https://localhost:21443/verify-email?token=abc");
        verify(mockSender).send(mimeMessage);
        mimeMessage.saveChanges();

        assertThat(mimeMessage.getSubject()).contains("Kích hoạt tài khoản").contains("Activate Your Account");
        ByteArrayOutputStream raw = new ByteArrayOutputStream();
        mimeMessage.writeTo(raw);
        String rawMime = raw.toString(StandardCharsets.UTF_8);
        assertThat(rawMime).contains("text/plain").contains("text/html");
        assertThat(rawMime).contains("Thank you for registering");

        MimeMessage resetMessage = new MimeMessage(Session.getInstance(new Properties()));
        when(mockSender.createMimeMessage()).thenReturn(resetMessage);
        realEmailService.sendPasswordResetEmail("teacher@example.test", "Co Lan", "https://localhost:21443/reset-password?token=abc");
        verify(mockSender).send(resetMessage);
        resetMessage.saveChanges();

        assertThat(resetMessage.getSubject()).contains("Đặt lại mật khẩu").contains("Reset Your Password");
        ByteArrayOutputStream rawReset = new ByteArrayOutputStream();
        resetMessage.writeTo(rawReset);
        assertThat(rawReset.toString(StandardCharsets.UTF_8))
                .contains("text/plain", "text/html", "[VI]", "[EN]", "btn-reset", "Hello <strong>Co Lan</strong>");
    }
}
