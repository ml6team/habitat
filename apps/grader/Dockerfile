# syntax=docker/dockerfile:1.7
# The gate grader (trust zone A). Build from the repository root:
#   docker build -f apps/grader/Dockerfile -t habitat-grader .
#   docker build -f apps/grader/Dockerfile --target test .     # offline suite in the image
# τ's data is not baked in: mount a tau2-bench v2.0.0 clone's data folder read-only at
# /data/tau2-bench, which is where TAU2_DATA_DIR points.

ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.12.0-python3.12-trixie-slim@sha256:837853d0f4703dbada56fd0807ea1db01eccca02db0af3b1f0cee5e902077107
ARG PYTHON_IMAGE=python:3.12.14-slim-trixie@sha256:f77ac9e44ae96ef2c90b8053ea08c31f8be030f824196b0ae4db6d462c84e51f

FROM ${UV_IMAGE} AS builder
# git fetches tau2 from its pinned commit; it stays in this stage.
RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates \
 && rm -rf /var/lib/apt/lists/*
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src/apps/grader
COPY packages/habitat-core /src/packages/habitat-core
COPY packages/habitat-sdk /src/packages/habitat-sdk
COPY packs/tau /src/packs/tau
COPY packs/mcp_sqlite_example /src/packs/mcp_sqlite_example
COPY apps/grader/pyproject.toml apps/grader/uv.lock apps/grader/README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --no-install-project
COPY apps/grader/src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable

FROM builder AS test
ENV PYTHON_DOTENV_DISABLED=1 \
    LITELLM_LOCAL_MODEL_COST_MAP=True \
    PYTHONHASHSEED=0
COPY apps/grader/tests ./tests
COPY apps/grader/features ./features
COPY examples/commerce-demo/constitution /src/examples/commerce-demo/constitution
COPY fixtures/library-desk /src/fixtures/library-desk
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-editable
RUN uv run --locked --no-sync pytest -q -p no:cacheprovider

FROM ${PYTHON_IMAGE} AS runtime
RUN useradd --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin grader
COPY --from=builder /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHON_DOTENV_DISABLED=1 \
    LITELLM_LOCAL_MODEL_COST_MAP=True \
    PYTHONHASHSEED=0 \
    TAU2_DATA_DIR=/data/tau2-bench
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=2)"]
# HABITAT_WORKSPACE names the mounted workspace; without it the grader serves its health check only.
CMD ["uvicorn", "habitat_grader.api:create_app_from_environ", "--factory", "--host", "0.0.0.0", "--port", "8080"]
