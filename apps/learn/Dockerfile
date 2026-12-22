# syntax=docker/dockerfile:1
# habitat-learn image (design note 009). Build from the repository root:
#
#   docker build -f apps/learn/Dockerfile --target test .      # offline suite
#   docker build -f apps/learn/Dockerfile -t habitat-learn .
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
    PYTHON_DOTENV_DISABLED=1 \
    LITELLM_LOCAL_MODEL_COST_MAP=True
WORKDIR /src/apps/learn
COPY packages/habitat-core /src/packages/habitat-core
COPY packages/habitat-sdk /src/packages/habitat-sdk
COPY apps/learn/pyproject.toml apps/learn/uv.lock apps/learn/README.md ./
RUN uv sync --locked --no-dev --no-editable --no-install-project
COPY apps/learn/src ./src
RUN uv sync --locked --no-dev --no-editable

FROM builder AS test
COPY apps/learn/tests ./tests
COPY apps/learn/features ./features
COPY fixtures/library-desk/plugins /src/fixtures/library-desk/plugins
COPY fixtures/library-desk/constitution/plugins /src/fixtures/library-desk/constitution/plugins
COPY examples/commerce-demo/plugins /src/examples/commerce-demo/plugins
# Design note 159: the sandbox's interpreter server and its framing, loaded by path by the
# stand-in of the sandbox's API (tests/sandbox_api.py); without them its scenarios skip.
COPY apps/sandbox/src/habitat_sandbox/interpreter.py apps/sandbox/src/habitat_sandbox/session.py apps/sandbox/src/habitat_sandbox/pool_worker.py /src/apps/sandbox/src/habitat_sandbox/
RUN uv sync --locked --no-editable
RUN uv run --no-sync pytest -p no:cacheprovider

FROM ${PYTHON_IMAGE} AS runtime
RUN groupadd --gid 10001 habitat \
 && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin habitat
COPY --from=builder /opt/venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHON_DOTENV_DISABLED=1 \
    LITELLM_LOCAL_MODEL_COST_MAP=True
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=2)"]
CMD ["uvicorn", "habitat_learn.api:app", "--host", "0.0.0.0", "--port", "8080"]
