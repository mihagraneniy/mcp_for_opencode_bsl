# onec-mcp: Python 3.12 + Java 21 + BSL Language Server в одном образе

FROM eclipse-temurin:21-jre AS jre

FROM python:3.12-slim

ARG BSL_LS_VERSION=1.0.7

ENV JAVA_HOME=/opt/java/openjdk \
    PATH=/opt/java/openjdk/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    BSL_LS_VERSION=${BSL_LS_VERSION} \
    BSL_LS_JAR=/opt/bsl-ls/bsl-language-server.jar \
    ONEC_MCP_HOST=0.0.0.0 \
    ONEC_MCP_PORT=8000

COPY --from=jre /opt/java/openjdk /opt/java/openjdk

ADD https://github.com/1c-syntax/bsl-language-server/releases/download/v${BSL_LS_VERSION}/bsl-language-server-${BSL_LS_VERSION}-exec.jar \
    /opt/bsl-ls/bsl-language-server.jar

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir . \
    && chmod 644 /opt/bsl-ls/bsl-language-server.jar \
    && useradd --create-home --uid 10001 app

COPY config ./config

USER app
EXPOSE 8000
CMD ["onec-mcp", "serve"]
