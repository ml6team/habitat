# syntax=docker/dockerfile:1
# habitat-dataset image (design note 159 §4): the `interactions`, `traces`, `metrics` and
# `memory` servers, one process each on one database address, and the loader with its shipped
# adapters (design note 163). Build from the repository root:
#
#   docker build -f apps/dataset/Dockerfile --target test .      # offline suite
#   docker build -f apps/dataset/Dockerfile -t habitat-dataset .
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
COPY packages/habitat-core /src/packages/habitat-core
WORKDIR /src/apps/dataset
COPY apps/dataset/pyproject.toml apps/dataset/uv.lock apps/dataset/README.md ./
RUN uv sync --locked --no-dev --no-editable --no-install-project
COPY apps/dataset/src ./src
RUN uv sync --locked --no-dev --no-editable

FROM builder AS test
COPY adapters /src/adapters
COPY templates/adapter /src/templates/adapter
COPY apps/dataset/tests ./tests
COPY apps/dataset/features ./features
RUN uv sync --locked --no-editable
RUN uv run --no-sync pytest -p no:cacheprovider

FROM ${PYTHON_IMAGE} AS runtime
RUN groupadd --gid 10001 habitat \
 && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin habitat
COPY --from=builder /opt/venv /opt/venv
# The shipped adapters (design note 163 §8): reviewed in a pull request, run by the loader.
COPY adapters /opt/habitat/adapters
ENV PATH=/opt/venv/bin:$PATH \
    HABITAT_ADAPTERS_DIR=/opt/habitat/adapters \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHON_DOTENV_DISABLED=1
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=2)"]
# One server a container: compose names it (interactions, traces, metrics or memory) and gives it its
# one address (HABITAT_DATABASE_URL, HABITAT_DATABASE_PASSWORD_FILE).
ENTRYPOINT ["habitat-dataset"]
CMD ["serve", "traces"]
