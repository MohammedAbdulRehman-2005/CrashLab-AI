# Multi-stage single-container architecture for CrashLab AI v3 (Cloud Run ready)
# Note: Do NOT deploy publicly without explicit user approval, auth, and egress controls.

# --- Stage 1: Build React + Vite + TypeScript frontend ---
FROM node:22-bookworm-slim AS frontend-builder
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci --no-audit --no-fund || npm install --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# --- Stage 2: Python 3.13 + Playwright Chromium + FastAPI runtime ---
FROM python:3.13-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    CRASHLAB_ENV=production \
    CRASHLAB_DATA_DIR=/app/data \
    CRASHLAB_STATIC_DIR=/app/frontend/dist \
    CRASHLAB_LOG_LEVEL=INFO \
    CRASHLAB_RATE_LIMIT_ENABLED=true \
    CRASHLAB_MAX_CONCURRENT_EXPENSIVE=4 \
    PORT=8080

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    libatomic1 \
    && rm -rf /var/lib/apt/lists/*

# Create non-root runtime user
RUN groupadd --system crashlab && useradd --system --gid crashlab --create-home crashlab

WORKDIR /app

COPY pyproject.toml ./
COPY backend/ ./backend/
COPY eval/ ./eval/
COPY data/README.md ./data/README.md
COPY data/registry.db ./data/registry.db
COPY data/documents/ ./data/documents/
COPY --from=frontend-builder /build/frontend/dist ./frontend/dist

RUN pip install --upgrade pip \
    && pip install --no-cache-dir . \
    && python -m playwright install --with-deps chromium \
    && mkdir -p /app/data/documents /app/data/pages /app/data/reports /app/data/tmp \
    && chown -R crashlab:crashlab /app /ms-playwright

USER crashlab

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${PORT:-8080}/api/health" || exit 1

# Single Uvicorn worker (matches local SQLite WAL + in-process concurrency guard)
# with bounded HTTP concurrency, keep-alive timeout, and suppressed Server banner.
CMD ["sh", "-c", "exec uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8080} --workers 1 --limit-concurrency 20 --timeout-keep-alive 30 --no-server-header"]
