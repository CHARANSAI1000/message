# One small image: builds the React client, then serves it and the API from FastAPI.

# ---- 1. build the web client
FROM node:22-alpine AS web
WORKDIR /web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY apps/web/ ./
RUN npm run build

# ---- 2. runtime
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PORT=8000
WORKDIR /app
COPY apps/api/requirements.txt .
RUN pip install -r requirements.txt
COPY apps/api/alembic.ini ./
COPY apps/api/migrations ./migrations
COPY apps/api/app ./app
COPY --from=web /web/dist ./static
RUN useradd --system --uid 10001 --no-create-home app
USER app
EXPOSE 8000
# WEB_CONCURRENCY workers (default 1 for small free tiers). More than 1 needs REDIS_URL (shared state).
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers ${WEB_CONCURRENCY:-1} --no-server-header --timeout-graceful-shutdown 10"]
