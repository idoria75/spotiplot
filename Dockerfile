# Stage 1: build the React dashboard. Its output is plain static files, so it is
# built once on the build machine's own platform, even for a multi-arch image.
FROM --platform=$BUILDPLATFORM node:24-alpine AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# Stage 2: the Python service, which also serves the dashboard.
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    SPOTIPLOT_DATA_DIR=/data \
    SPOTIPLOT_STATIC_DIR=/app/static

WORKDIR /app
COPY backend/pyproject.toml backend/
COPY backend/spotiplot backend/spotiplot
RUN pip install ./backend
COPY --from=frontend /frontend/dist /app/static
COPY LICENSE THIRD_PARTY_NOTICES.md ./

RUN useradd --system --uid 10001 --no-create-home spotiplot \
    && mkdir -p /data && chown spotiplot /data
USER spotiplot
VOLUME /data
EXPOSE 8000

HEALTHCHECK --interval=60s --timeout=5s --start-period=10s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/status', timeout=4)"

# --proxy-headers: behind the HTTPS reverse proxy, trust X-Forwarded-* from it.
CMD ["uvicorn", "spotiplot.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "*"]
