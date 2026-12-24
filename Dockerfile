# Multi-stage source for the exact pinned uv binary used by CI.
FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM python:3.14-slim

# Keep the locked runtime environment outside the application tree and put
# its python/gunicorn entrypoints on PATH for the container entrypoint.
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV UV_COMPILE_BYTECODE=1
ENV UV_LINK_MODE=copy
ENV UV_PROJECT_ENVIRONMENT=/opt/venv
ENV PATH="/opt/venv/bin:$PATH"
# Default the runtime image to production settings so entrypoint/gunicorn
# never fall back to development SQLite/DEBUG=True when an operator omits the
# variable. Host/Compose environments may still override it explicitly.
ENV DJANGO_SETTINGS_MODULE=config.settings.production

COPY --from=uv /uv /usr/local/bin/uv

WORKDIR /app

# Copy project metadata and the committed lockfile before application source
# so the dependency layer is cached until dependencies change.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --extra production

COPY . .

# Collect static files at build time with build-only placeholder settings so
# the image needs no runtime secrets or cloud credentials to build.
RUN SECRET_KEY=build-only-placeholder-key-0123456789-abcdefghij \
    DATABASE_URL=postgres://build:build@localhost:5432/build \
    DJANGO_SETTINGS_MODULE=config.settings.production \
    python manage.py collectstatic --noinput

EXPOSE 8000

ENTRYPOINT ["/app/entrypoint.sh"]
