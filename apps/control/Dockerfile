# syntax=docker/dockerfile:1
# habitat-control image (design note 009). Build from the repository root:
#
#   docker build -f apps/control/Dockerfile --target test .      # offline suite
#   docker build -f apps/control/Dockerfile -t habitat-control .
#
# Base images are pinned by digest and at least seven days old when pinned (design note 000).
# The web stage builds the Next.js static export; the runtime image serves it with no Node.
ARG NODE_IMAGE=node:24.20.0-trixie-slim@sha256:50c3b2f6988dfc307b86e5301d69611af31f4789bdf232863b07d3b02fe55ae0
ARG PYTHON_IMAGE=python:3.12.14-slim-trixie@sha256:f77ac9e44ae96ef2c90b8053ea08c31f8be030f824196b0ae4db6d462c84e51f
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.12.19@sha256:04d046b13e60d6bcec73cbc5e1cad25d680dea90c8573340950a0ac2d1aef424

FROM ${NODE_IMAGE} AS web
WORKDIR /web
RUN corepack enable
COPY web/package.json web/pnpm-lock.yaml* web/.npmrc* web/pnpm-workspace.yaml* ./
RUN pnpm install --frozen-lockfile
COPY web/ ./
RUN pnpm build

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS builder
COPY --from=uv /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PYTHON_DOTENV_DISABLED=1 \
    LITELLM_LOCAL_MODEL_COST_MAP=True
WORKDIR /src/apps/control
COPY packages/habitat-core /src/packages/habitat-core
COPY packages/habitat-sdk /src/packages/habitat-sdk
COPY apps/control/pyproject.toml apps/control/uv.lock apps/control/README.md ./
RUN uv sync --locked --no-dev --no-editable --no-install-project
COPY apps/control/src ./src
RUN uv sync --locked --no-dev --no-editable

# Design note 097: evalsync, the `langfuse` judge host, in its own environment from its own
# lock (notes 000 and 080); control starts it as a subprocess with the request on stdin.
FROM ${PYTHON_IMAGE} AS evalsync
COPY --from=uv /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/evalsync \
    PYTHON_DOTENV_DISABLED=1
WORKDIR /src/apps/evalsync
COPY packages/habitat-core /src/packages/habitat-core
COPY apps/evalsync/pyproject.toml apps/evalsync/uv.lock apps/evalsync/README.md ./
RUN uv sync --locked --no-dev --no-editable --no-install-project
COPY apps/evalsync/src ./src
RUN uv sync --locked --no-dev --no-editable

# Design note 100: envsearch, the environment search, in its own environment from its own lock
# (notes 000 and 027), as evalsync's; control starts it as a subprocess with the request on
# stdin. Its EnvHarness dependency is a git source, which uv fetches with git.
FROM ${PYTHON_IMAGE} AS envsearch
COPY --from=uv /uv /uvx /bin/
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/envsearch \
    PYTHON_DOTENV_DISABLED=1 \
    LITELLM_LOCAL_MODEL_COST_MAP=True
WORKDIR /src/apps/envsearch
COPY packages/habitat-core /src/packages/habitat-core
COPY apps/envsearch/pyproject.toml apps/envsearch/uv.lock apps/envsearch/README.md ./
RUN uv sync --locked --no-dev --no-editable --no-install-project
COPY apps/envsearch/src ./src
RUN uv sync --locked --no-dev --no-editable

FROM builder AS test
COPY apps/control/tests ./tests
COPY apps/control/features ./features
COPY examples /src/examples
COPY fixtures /src/fixtures
COPY apps/sandbox/src/habitat_sandbox /src/apps/sandbox/src/habitat_sandbox
COPY web/src/domain/reduce.ts /src/web/src/domain/reduce.ts
COPY web/tests/fixtures/workbench /src/web/tests/fixtures/workbench
RUN uv sync --locked --no-editable
# Design note 066: scenarios marked `checkout` start other apps from the repository checkout,
# which this image does not hold; they run natively (`make check`, CI's Python job).
RUN uv run --no-sync pytest -p no:cacheprovider \
    -m "not live and not training and not eval and not docker and not tau and not checkout"

FROM ${PYTHON_IMAGE} AS runtime
RUN groupadd --gid 10001 habitat \
 && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin habitat
COPY --from=builder /opt/venv /opt/venv
COPY --from=evalsync /opt/evalsync /opt/evalsync
COPY --from=envsearch /opt/envsearch /opt/envsearch
ENV PATH=/opt/venv/bin:$PATH \
    HABITAT_EVALSYNC_PYTHON=/opt/evalsync/bin/python \
    HABITAT_ENVSEARCH_PYTHON=/opt/envsearch/bin/python \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHON_DOTENV_DISABLED=1 \
    LITELLM_LOCAL_MODEL_COST_MAP=True
ENV HABITAT_DATA_DIR=/data \
    HABITAT_WEB_DIR=/app/web/out
WORKDIR /app
COPY --from=web /web/out /app/web/out
# The whole sample run: its log, and the archives and artefacts its views open (note 057).
COPY fixtures/sample-run /app/fixtures/sample-run
COPY examples/commerce-demo /app/examples/commerce-demo
COPY LICENSE THIRD_PARTY_NOTICES /app/
RUN mkdir -p /data && chown 10001:10001 /data
VOLUME ["/data"]
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=2)"]
ENTRYPOINT ["habitat"]
CMD ["replay", "--host", "0.0.0.0", "--port", "8080", "--web-dir", "/app/web/out"]
