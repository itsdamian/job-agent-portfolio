# syntax=docker/dockerfile:1

# Shared image for the api / worker / mcp / cli entry points (plan D1).
# Versions pinned by tag AND digest so rebuilds are reproducible.
ARG PYTHON_IMAGE=python:3.12.15-slim-bookworm@sha256:34386ef0cb081344d7ec1c103ba398e6e9f64e9ab3a1509accc92a4e24a07258
# Typst CLI version; host development should use the same (`brew install typst`).
ARG TYPST_VERSION=0.15.1
# Set by BuildKit (amd64 / arm64); declared here so it can select the typst stage.
ARG TARGETARCH

# uv binary, same version as the host toolchain.
FROM ghcr.io/astral-sh/uv:0.12.23@sha256:61d393e44e249f2e4b526b6c7ddcecce245946826e608e11c93ad4f5bba55b21 AS uv

# ---- typst: pinned static binary from the official GitHub release (plan D9, R13) ----
# One stage per architecture so each has a literal checksum; TARGETARCH picks the one that
# is built. Bump TYPST_VERSION and both checksums together (from the release page).

FROM ${PYTHON_IMAGE} AS typst-amd64
ARG TYPST_VERSION
ADD --checksum=sha256:a6d077d0a95eed5a2eba715b2dae06be954f624ccbf85758a03f389ded33118c \
    https://github.com/typst/typst/releases/download/v${TYPST_VERSION}/typst-x86_64-unknown-linux-musl.tar.xz \
    /tmp/typst.tar.xz

FROM ${PYTHON_IMAGE} AS typst-arm64
ARG TYPST_VERSION
ADD --checksum=sha256:5aa8d74a3d906e60ea12a66ac2f37f8eef1b14cbad7182a745e393a10c23dcee \
    https://github.com/typst/typst/releases/download/v${TYPST_VERSION}/typst-aarch64-unknown-linux-musl.tar.xz \
    /tmp/typst.tar.xz

FROM typst-${TARGETARCH} AS typst
ARG TYPST_VERSION
# Python's tarfile handles .xz, so no extra packages are installed.
RUN python -c "import tarfile; tarfile.open('/tmp/typst.tar.xz').extractall('/tmp/typst', filter='data')" \
    && install -m 0755 /tmp/typst/*/typst /usr/local/bin/typst \
    && typst --version | grep -qx "typst ${TYPST_VERSION} .*"

# ---- builder: install into /app/.venv strictly from uv.lock ----
FROM ${PYTHON_IMAGE} AS builder

COPY --from=uv /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

# 1) Third-party dependencies only; this layer is cached until pyproject.toml / uv.lock change.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --frozen --no-dev --no-install-project

# 2) The project itself, non-editable so the venv is self-contained.
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable

# ---- runtime: only the venv; no uv, no source tree, no data/ ----
FROM ${PYTHON_IMAGE} AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:$PATH"

RUN useradd --create-home --uid 1000 jobagent

WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY --from=typst /usr/local/bin/typst /usr/local/bin/typst

USER jobagent

# No long-running service yet (api / worker arrive in Task 28); compose keeps the container up.
CMD ["jobagent", "--help"]
