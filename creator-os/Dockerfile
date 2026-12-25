# Stage 1: dashboard
FROM node:22-slim AS web
WORKDIR /app/dashboard
COPY dashboard/package*.json ./
RUN npm ci --no-audit --no-fund
COPY dashboard/ ./
RUN npm run build

# Stage 2: API + pipeline
FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg espeak-ng fonts-dejavu-core fonts-inter curl \
    && rm -rf /var/lib/apt/lists/*
RUN useradd -m -u 1000 creator
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/ backend/
COPY seed/ seed/
COPY scripts/ scripts/
COPY --from=web /app/dashboard/dist dashboard/dist
RUN ./scripts/download_models.sh && chown -R creator /app
USER creator
WORKDIR /app/backend
ENV CREATOR_OS_DATA_DIR=/data \
    CREATOR_OS_KOKORO_MODEL_PATH=/app/models/kokoro.onnx \
    CREATOR_OS_KOKORO_VOICES_PATH=/app/models/voices.bin \
    CREATOR_OS_YOUTUBE_CLIENT_SECRETS_FILE=/secrets/client_secret.json
EXPOSE 8000
HEALTHCHECK CMD curl -fs http://localhost:8000/api/health || exit 1
CMD ["uvicorn", "creator_os.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
