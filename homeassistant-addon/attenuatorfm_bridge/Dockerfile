ARG BUILD_FROM=ghcr.io/home-assistant/aarch64-base-python:3.12-alpine3.20
FROM ${BUILD_FROM}

RUN apk add --no-cache \
    bash \
    jq \
    ffmpeg-libs \
    ffmpeg-dev \
    gcc \
    musl-dev \
    pkgconf

WORKDIR /app

# When built from the repository root context or release archive, copy bridge package
COPY pyproject.toml ./
COPY bridge ./bridge
RUN pip install --no-cache-dir ".[all]"

COPY homeassistant-addon/attenuatorfm_bridge/run.sh /run.sh
RUN chmod a+x /run.sh

CMD ["/run.sh"]
