# Build context: backend/
FROM ghcr.io/astral-sh/uv:0.13.10@sha256:a3ea1357342c1a4bf9a0c53a3deb1b55379aefa037338d8113d5771efa01774f AS uv

FROM python:3.13.18-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY . .
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.13.18-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f
LABEL org.opencontainers.image.source=https://github.com/viadavyd/vwkanban
RUN useradd --system --uid 10001 --home /app vwk
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY alembic.ini ./
COPY migrations ./migrations
# glibc gives each thread pool worker (argon2, CSV parsing) its own malloc arena and keeps
# it: under load the app's RSS climbed toward its 256m mem_limit. Two arenas keep it flat.
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 MALLOC_ARENA_MAX=2
USER vwk
# No WebSocket compression: --ws-max-size counts one message, but a few KB of compressed
# frames unpack to many of them, even for a socket that is being refused.
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn vwkanban.main:app --host 0.0.0.0 --port 8000 --workers 1 --ws-max-size 131072 --ws-per-message-deflate false --proxy-headers --forwarded-allow-ips '*'"]
