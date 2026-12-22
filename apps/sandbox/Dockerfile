# syntax=docker/dockerfile:1
# Sandbox worker image (design note 006). Build from the repository root, so the
# path dependency on packages/habitat-core is in the context:
#
#   docker build -f apps/sandbox/Dockerfile --target test .        # offline suite
#   docker build -f apps/sandbox/Dockerfile -t habitat-sandbox .   # runtime image
#
# Run it only through habitat_sandbox (runsc, no network, read-only root).

ARG PYTHON_IMAGE=python:3.12.14-slim-trixie@sha256:f77ac9e44ae96ef2c90b8053ea08c31f8be030f824196b0ae4db6d462c84e51f
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.12.19@sha256:04d046b13e60d6bcec73cbc5e1cad25d680dea90c8573340950a0ac2d1aef424

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS builder
COPY --from=uv /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src/apps/sandbox
COPY packages/habitat-core /src/packages/habitat-core
COPY apps/sandbox/pyproject.toml apps/sandbox/uv.lock apps/sandbox/README.md ./
# The runner's extra: the image also serves the sandbox pool's dispatcher (design note 074).
RUN uv sync --locked --no-dev --no-editable --no-install-project --extra runner
COPY apps/sandbox/src ./src
RUN uv sync --locked --no-dev --no-editable --extra runner

FROM builder AS test
COPY apps/sandbox/tests ./tests
COPY apps/sandbox/features ./features
COPY fixtures/library-desk/plugins /src/fixtures/library-desk/plugins
COPY fixtures/library-desk/constitution/plugins /src/fixtures/library-desk/constitution/plugins
COPY examples/commerce-demo/plugins /src/examples/commerce-demo/plugins
COPY examples/commerce-demo/constitution/plugins /src/examples/commerce-demo/constitution/plugins
COPY examples/commerce-demo/constitution/plugins-sealed /src/examples/commerce-demo/constitution/plugins-sealed
RUN uv sync --locked --no-editable
RUN uv run --no-sync pytest -p no:cacheprovider

FROM ${PYTHON_IMAGE} AS runtime
RUN groupadd --gid 10001 habitat \
 && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin habitat
COPY --from=builder /opt/venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
USER 10001:10001
CMD ["python", "-I", "-m", "habitat_sandbox.worker"]
