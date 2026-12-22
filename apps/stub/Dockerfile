# syntax=docker/dockerfile:1
# habitat-stub image (design note 068): the stub model behind the `fake` backend, compose's
# `fake-llm` service in the `test` profile. Build from the repository root:
#
#   docker build -f apps/stub/Dockerfile --target test .      # offline suite
#   docker build -f apps/stub/Dockerfile -t habitat-stub .
#
# Base images are pinned by digest and at least seven days old when pinned (design note 000).

ARG PYTHON_IMAGE=python:3.12.14-slim-trixie@sha256:f77ac9e44ae96ef2c90b8053ea08c31f8be030f824196b0ae4db6d462c84e51f
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.12.19@sha256:04d046b13e60d6bcec73cbc5e1cad25d680dea90c8573340950a0ac2d1aef424

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS builder
COPY --from=uv /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PYTHON_DOTENV_DISABLED=1
WORKDIR /src/apps/stub
COPY apps/stub/pyproject.toml apps/stub/uv.lock apps/stub/README.md ./
RUN uv sync --locked --no-dev --no-editable --no-install-project
COPY apps/stub/src ./src
RUN uv sync --locked --no-dev --no-editable

FROM builder AS test
COPY apps/stub/tests ./tests
COPY apps/stub/features ./features
RUN uv sync --locked --no-editable
RUN uv run --no-sync pytest -p no:cacheprovider

FROM ${PYTHON_IMAGE} AS runtime
RUN groupadd --gid 10001 habitat \
 && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin habitat
COPY --from=builder /opt/venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHON_DOTENV_DISABLED=1
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"]
# The script and its options come from the environment (HABITAT_STUB_*), as compose sets them.
CMD ["uvicorn", "--factory", "habitat_stub.api:create_app_from_environ", "--host", "0.0.0.0", "--port", "8000"]
