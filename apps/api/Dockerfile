FROM python:3.15-slim AS builder
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY src/ src/
# Keep build toolchain only in builder for source distributions.
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g; s|http://security.debian.org|https://security.debian.org|g' /etc/apt/sources.list.d/debian.sources \
 && apt-get update \
 && apt-get install -y --no-install-recommends build-essential \
 && rm -rf /var/lib/apt/lists/*
# Install reproducibly from uv.lock instead of unpinned pip backtracking.
RUN pip install --no-cache-dir setuptools wheel uv \
 && uv export --frozen --no-dev --no-emit-project -o /tmp/requirements.txt \
 && UV_HTTP_TIMEOUT=180 UV_CONCURRENT_DOWNLOADS=4 uv pip install --system --no-cache -r /tmp/requirements.txt \
 && uv pip install --system --no-cache --no-deps --no-build-isolation . \
 && rm -f /tmp/requirements.txt

FROM python:3.15-slim AS runner
WORKDIR /app
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g; s|http://security.debian.org|https://security.debian.org|g' /etc/apt/sources.list.d/debian.sources \
 && apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && apt-get install -y --no-install-recommends curl tesseract-ocr \
 && rm -rf /var/lib/apt/lists/*
COPY --from=builder /usr/local/bin /usr/local/bin
COPY --from=builder /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=builder /app/src/api/ ./api/
COPY alembic/ alembic/
COPY pyproject.toml .

# Bake headless Chromium and Linux system dependencies directly into the runner image,
# then strip build/install-only Python tools (pip, uv, uvx, wheel) from runtime.
RUN playwright install --with-deps chromium \
 && rm -rf /var/lib/apt/lists/* \
           /usr/local/bin/pip /usr/local/bin/pip3 /usr/local/bin/pip3.12 \
           /usr/local/bin/uv /usr/local/bin/uvx /usr/local/bin/wheel \
           /usr/local/lib/python3.12/site-packages/pip \
           /usr/local/lib/python3.12/site-packages/pip-*.dist-info \
           /usr/local/lib/python3.12/site-packages/uv \
           /usr/local/lib/python3.12/site-packages/uv-*.dist-info \
           /usr/local/lib/python3.12/site-packages/wheel \
           /usr/local/lib/python3.12/site-packages/wheel-*.dist-info
RUN groupadd --system --gid 10001 vaeloom \
 && useradd --system --uid 10001 --gid vaeloom --home-dir /app --shell /usr/sbin/nologin vaeloom \
 && chown -R vaeloom:vaeloom /app /ms-playwright

# CMD runs `alembic upgrade head`; without alembic.ini (script_location)
# in the image it fails immediately. Placed after the Playwright layer
# so the expensive cache above is preserved.
COPY alembic.ini .

ENV PYTHONPATH=/app
ENV SERVICE_ENVIRONMENT=production
# This image is the trusted deployment runtime, and its default CMD runs
# `alembic upgrade head` before uvicorn. The Alembic remote-host guard remains
# active for workstations/CLI; the deployed container explicitly opts in so its
# startup migration can reach the managed database (see docs/showcase-deploy.md).
ENV ALLOW_REMOTE_DDL=1
USER vaeloom
# NOTE: For multi-replica deploys, run `alembic upgrade head` once in a
# pre-deploy job/init container rather than inside every replica CMD.
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn api.main:app --workers 4 --host 0.0.0.0 --port 8000 --no-server-header"]
