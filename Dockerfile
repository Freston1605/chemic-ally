# Multi-stage source for the exact uv binary version used by CI.
FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM public.ecr.aws/lambda/python:3.14

# Install into the Lambda runtime's own Python environment. The base image
# executes /var/lang/bin/python3.14 directly, and --inexact preserves the
# base image's awslambdaric runtime package instead of pruning it.
ENV UV_PROJECT_ENVIRONMENT=/var/lang
ENV UV_COMPILE_BYTECODE=1
ENV UV_LINK_MODE=copy

COPY --from=uv /uv /usr/local/bin/uv

WORKDIR /var/task

# Copy project metadata and the committed lockfile before application source
# so the dependency layer is cached until dependencies change.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --extra lambda --inexact

COPY . .

CMD ["config.asgi.handler"]
