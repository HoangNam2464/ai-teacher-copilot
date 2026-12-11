# ==============================================================================
# Stage 1: Maven Dependency & Application Build
# ==============================================================================
FROM eclipse-temurin:17-jdk-alpine AS build

WORKDIR /app
RUN apk add --no-cache maven

# Cache dependencies separately from source changes
COPY pom.xml .
RUN mvn dependency:go-offline -B -q

COPY src ./src
RUN mvn package -DskipTests -B -q

# ==============================================================================
# Stage 2: Minimal Hardened JRE Runtime (Non-Root, Zero Build Tools) [OPS-007]
# ==============================================================================
FROM eclipse-temurin:17-jre-alpine AS runtime

RUN addgroup -S -g 10001 atc && \
    adduser -S -u 10001 -G atc -H -s /sbin/nologin atc

WORKDIR /app
COPY --from=build --chown=10001:10001 /app/target/*.jar /app/app.jar

USER 10001:10001

EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=5s --start-period=60s --retries=5 \
  CMD wget -qO- http://127.0.0.1:8080/api/actuator/health || exit 1

ENTRYPOINT ["java", "-Djava.net.preferIPv4Stack=true", "-XX:+UseContainerSupport", "-XX:MaxRAMPercentage=75.0", "-jar", "/app/app.jar"]
