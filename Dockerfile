# syntax=docker/dockerfile:1.7
# MailMind AI production image.
#   docker build -t mailmind .
#   docker run -p 8000:8000 --env-file .env mailmind
# The API serves the web UI (frontend-web/dist) on the same port when frontend-web/ exists.

# ---------- stage 1: build the web UI (skipped automatically if frontend-web/ has no package.json)
FROM node:22-alpine AS web
WORKDIR /src
COPY . .
RUN if [ -f frontend-web/package.json ]; then \
      cd frontend-web && (npm ci --no-audit --no-fund || npm install --no-audit --no-fund) && npm run build; \
    else \
      mkdir -p frontend-web/dist; \
    fi

# ---------- stage 2: Python dependencies (wheels cached in a separate layer)
FROM python:3.12-slim AS deps
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
# All dependencies ship binary wheels for CPython 3.12 on linux/amd64 and arm64, so no compiler is needed.
COPY requirements.txt /tmp/requirements.txt
RUN python -m venv /opt/venv && /opt/venv/bin/pip install -r /tmp/requirements.txt

# ---------- stage 3: runtime
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    MAILMIND_HOME=/data \
    MAILMIND_ENVIRONMENT=production \
    MAILMIND_LOG_FORMAT=json \
    MAILMIND_LOG_TO_FILE=false \
    PORT=8000
RUN useradd --create-home --uid 10001 mailmind \
    && mkdir -p /data && chown mailmind:mailmind /data
COPY --from=deps /opt/venv /opt/venv
WORKDIR /app
COPY --chown=mailmind:mailmind . .
COPY --from=web --chown=mailmind:mailmind /src/frontend-web/dist /app/frontend-web/dist
RUN chmod +x docker/entrypoint.sh
USER mailmind
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/api/health', timeout=4)" || exit 1
# The entrypoint execs the server, so it runs as PID 1 and receives SIGTERM directly for graceful shutdown.
ENTRYPOINT ["/app/docker/entrypoint.sh"]
CMD ["api"]
