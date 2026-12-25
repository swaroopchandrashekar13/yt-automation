# Optional AI video worker. UNTESTED ON A GPU: build and try it on your own provider account.
FROM pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /worker
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY generate.py handler.py server.py ./
# Model weights come from RunPod's model cache when the endpoint has one (/runpod-volume/huggingface-cache);
# otherwise they download here, on the container disk, when a worker starts (PRELOAD_MODELS) or on first use.
ENV HF_HOME=/root/.cache/huggingface
# MODE=serverless (RunPod Serverless) or MODE=http (an hourly machine; needs WORKER_TOKEN).
# PRELOAD_MODELS=<model id,...> loads models while a serverless worker starts (creator-os gpu-setup sets it).
ENV MODE=serverless
EXPOSE 8000
CMD ["sh", "-c", "if [ \"$MODE\" = http ]; then uvicorn server:app --host 0.0.0.0 --port 8000; else python -u handler.py; fi"]
