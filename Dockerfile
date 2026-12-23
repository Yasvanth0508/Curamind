# CuraMind web application: FastAPI API + background worker + built React app on one origin.
# Build:  docker build -t curamind:<version> .
# Run:    docker run --env-file curamind.env -p 8000:8000 curamind:<version>
# Secrets come from environment variables (see .env.test.example); nothing secret is baked in.

# ---- 1. Web app -------------------------------------------------------------------------------
FROM node:22-slim AS web
WORKDIR /build/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
# src/api/schema.ts is generated from the API and verified in CI (npm run check:api).
RUN npx tsc -b && npx vite build

# ---- 2. API runtime ---------------------------------------------------------------------------
FROM python:3.13-slim AS app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    CURAMIND_WEB_DIST=/app/web/dist \
    CURAMIND_ENV_FILE=/app/config/none.env \
    CURAMIND_EMBEDDED_WORKER=1
WORKDIR /app
RUN useradd --create-home --uid 10001 curamind
COPY requirements.txt ./
RUN pip install torch --index-url https://download.pytorch.org/whl/cpu \
 && pip install -r requirements.txt
COPY src/ src/
COPY config/ config/
COPY scripts/apply_app_migrations.py scripts/
COPY supabase/ supabase/
# Pinned evidence snapshot, BM25 index and the offline embedding model (verified at startup).
COPY data/corpus/metadata/ data/corpus/metadata/
COPY data/corpus/remediation/phase2/ data/corpus/remediation/phase2/
COPY storage/bm25/ storage/bm25/
COPY models/huggingface/ models/huggingface/
COPY --from=web /build/web/dist web/dist
USER curamind
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/live', timeout=4).status == 200 else 1)"
CMD ["uvicorn", "src.api.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*", "--no-server-header"]
