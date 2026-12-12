FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data \
    HOST=0.0.0.0 \
    PORT=5005

WORKDIR /app

# Install optional runtime libs for PyAV (ffmpeg) and mDNS
RUN apt-get update && apt-get install -y --no-install-recommends \
    libavformat-dev libavcodec-dev libavutil-dev libswresample-dev \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY bridge ./bridge

RUN pip install --no-cache-dir ".[all]"

VOLUME ["/data"]
EXPOSE 5005

CMD ["gunicorn", "--workers", "1", "--threads", "16", "--timeout", "0", "--bind", "0.0.0.0:5005", "bridge.server:app"]
