FROM gradle:8.14.3-jdk21 AS build
WORKDIR /workspace
COPY services/order-kotlin/ .
RUN gradle --no-daemon test bootJar

FROM eclipse-temurin:21.0.9_10-jre-jammy
RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=build /workspace/build/libs/app.jar app.jar
USER 10001:10001
EXPOSE 8080
ENTRYPOINT ["java", "-XX:MaxRAMPercentage=70", "-jar", "/app/app.jar"]
