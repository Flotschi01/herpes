# ── Stage 1: build wheels (keeps the final image lean) ──────────────────────
FROM python:3.11-slim AS builder

# libolm is required by matrix-nio[e2e] for E2EE support
RUN apt-get update && apt-get install -y --no-install-recommends \
    libolm-dev \
    gcc \
    g++ \
    libffi-dev \
    libssl-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build
COPY requirements.txt .
RUN pip install --upgrade pip && \
    pip wheel --no-cache-dir --wheel-dir /wheels -r requirements.txt


# ── Stage 2: runtime image ───────────────────────────────────────────────────
FROM python:3.11-slim

LABEL org.opencontainers.image.title="matrix-ollama-bot"
LABEL org.opencontainers.image.description="Matrix bot powered by Ollama LLMs with E2EE support"

# libolm runtime (no -dev headers needed)
RUN apt-get update && apt-get install -y --no-install-recommends \
    libolm3 \
    && rm -rf /var/lib/apt/lists/*

# Non-root user for security
RUN useradd -m -u 1000 -s /bin/bash botuser

WORKDIR /app

# Install wheels from builder
COPY --from=builder /wheels /wheels
RUN pip install --no-cache-dir --no-index --find-links=/wheels /wheels/* && \
    rm -rf /wheels

COPY bot.py config.py database.py ./

# Persistent data volume (DB + E2EE key store)
RUN mkdir -p /data && chown botuser:botuser /data
VOLUME ["/data"]

USER botuser

CMD ["python", "-u", "bot.py"]
