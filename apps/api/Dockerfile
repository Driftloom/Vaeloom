FROM python:3.15-slim AS builder
WORKDIR /app
COPY pyproject.toml ./
COPY src/ src/
# Dependencies without a cp315 wheel (zstandard at the time of writing) are
# compiled from source, and the slim image ships without a toolchain. The
# compiler stays in this stage so the runner image keeps no build tooling.
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g; s|http://security.debian.org|https://security.debian.org|g' /etc/apt/sources.list.d/debian.sources \
 && apt-get update \
 && apt-get install -y --no-install-recommends build-essential \
 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir setuptools wheel \
 && pip install --no-cache-dir . --no-build-isolation

FROM python:3.15-slim AS runner
WORKDIR /app
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g; s|http://security.debian.org|https://security.debian.org|g' /etc/apt/sources.list.d/debian.sources \
 && apt-get update && apt-get install -y --no-install-recommends curl tesseract-ocr && rm -rf /var/lib/apt/lists/*
COPY --from=builder /usr/local/bin /usr/local/bin
COPY --from=builder /usr/local/lib/python3.15/site-packages /usr/local/lib/python3.15/site-packages
COPY --from=builder /app/src/api/ ./api/
COPY alembic/ alembic/
COPY pyproject.toml .

# Bake headless Chromium and Linux system dependencies directly into the runner image
RUN playwright install --with-deps chromium && rm -rf /var/lib/apt/lists/*

# CMD runs `alembic upgrade head`; without alembic.ini (script_location)
# in the image it fails immediately. Placed after the Playwright layer
# so the expensive cache above is preserved.
COPY alembic.ini .

ENV PYTHONPATH=/app
ENV SERVICE_ENVIRONMENT=production
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn api.main:app --workers 4 --host 0.0.0.0 --port 8000 --no-server-header"]
