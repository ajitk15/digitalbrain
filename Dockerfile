# syntax=docker/dockerfile:1.7
#
# One image, one process per container. By default (DIGITAL_BRAIN_ROLE=all)
# `scripts/serve.py` runs the WSGI listener and hosts the document worker as a
# thread inside it. DIGITAL_BRAIN_ROLE=migrate, =web and =worker run the same
# image as a one-shot migration job and separate containers instead
# (docker-compose.scale.yaml). More than one web replica needs that migration
# job (each container would otherwise apply migrations as it starts - safely,
# under a lock, but while the others serve) and Redis or shared_streams: without
# either, the API rate limit and the stream registry in
# platform_core/agent_runtime/streaming.py are counted in process memory, and a
# second process makes Stop silently fail to cancel a provider call the
# application is still being billed for.
#
# The Claude Code CLI is NOT installed here. It arrives inside the
# claude-agent-sdk wheel (_bundled/claude) and agent_runtime/claude_runtime.py
# addresses it by that path. Installing a second one on PATH would not be used,
# and a host login must never be reachable - credentials.py blanks HOME and
# CLAUDE_CONFIG_DIR precisely so a run cannot inherit one.

ARG PYTHON_VERSION=3.12-slim-bookworm

# ---------------------------------------------------------------- dependencies
FROM python:${PYTHON_VERSION} AS deps
COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv
# Seconds uv waits on one download (its own default is 30). Some wheels here are
# large - claude-agent-sdk carries the CLI - and a slow link timed the build out;
# `--build-arg UV_HTTP_TIMEOUT=...` changes it. The lock still decides what is fetched.
ARG UV_HTTP_TIMEOUT=300
COPY pyproject.toml uv.lock ./
# --frozen: the lock decides, and a lock that no longer matches pyproject fails
# the build rather than quietly resolving something else.
# --no-install-project: this repository is deployed as source, not as a wheel.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

# ------------------------------------------------------------------- static
# collectstatic needs settings, and settings read a signing key in every mode.
# It runs in its own stage with a throwaway key so that key cannot reach the
# image that gets shipped - only the built staticfiles directory is copied on.
FROM deps AS static
COPY . /app
RUN set -eu; \
    mkdir -p /tmp/build-secrets; \
    head -c 64 /dev/urandom | base64 | tr -d '\n' > /tmp/build-secrets/django_secret_key; \
    chmod 600 /tmp/build-secrets/django_secret_key; \
    printf 'mode = "development"\nhosts = ["localhost"]\nsecret_directory = "/tmp/build-secrets"\n' \
      > /tmp/build.toml; \
    DIGITAL_BRAIN_CONFIG=/tmp/build.toml /app/.venv/bin/python manage.py collectstatic --noinput; \
    rm -rf /tmp/build-secrets /tmp/build.toml

# ------------------------------------------------------------------ runtime
FROM python:${PYTHON_VERSION} AS runtime-base

# clamav supplies clamscan, which processing.py invokes with
# --fail-if-cvd-older-than=7: signatures older than a week fail the scan closed
# rather than passing a file nobody checked. freshclam keeps them inside that
# window. libmagic backs MarkItDown's type sniffing; git is here for Code
# Graph, which reads a repository by cloning it rather than over the REST API.
# tesseract reads scanned pages and images when `ocr = true`; it is installed
# either way so switching it on is configuration, not a rebuild. English only:
# another language is a deployment's choice of tesseract-ocr-<lang> package.
RUN set -eu; \
    apt-get update; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        clamav \
        libmagic1 \
        git \
        tesseract-ocr \
        tesseract-ocr-eng \
        ca-certificates \
        tini; \
    rm -rf /var/lib/apt/lists/*

# An unprivileged identity, as documentation/engineering/index.html#infrastructure requires. The uid is fixed so
# a bind-mounted secret directory can be chowned to it from the host - read_secret
# refuses any file carrying group or other permission bits.
RUN groupadd --gid 10001 brain \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin brain

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    DIGITAL_BRAIN_CONFIG=/app/.runtime/production.toml

COPY --from=deps  --chown=root:root /app/.venv       /app/.venv

# Written to at runtime: uploaded originals, the event log, and ClamAV's
# signature database. Everything else stays read-only to the service account.
# /run/runtime-secrets is where the migrate job of docker-compose.scale.yaml
# writes the secrets the other containers read: a new volume takes its owner
# and mode from the directory it is first mounted on, so it has to exist here.
RUN set -eu; \
    mkdir -p /app/.runtime /var/lib/clamav /var/lib/digitalbrain/credentials /var/log/clamav \
        /var/lib/digitalbrain/demo /var/lib/digitalbrain/connectors \
        /run/secrets /run/runtime-secrets; \
    chown -R brain:brain /app/.runtime /var/lib/clamav /var/lib/digitalbrain /var/log/clamav \
        /run/secrets /run/runtime-secrets; \
    chmod 700 /var/lib/digitalbrain/credentials /var/lib/digitalbrain/demo \
        /var/lib/digitalbrain/connectors; \
    chmod 700 /run/secrets /run/runtime-secrets

EXPOSE 8000

# tini reaps the Claude CLI subprocesses a run leaves behind; without an init,
# PID 1 is Python and zombies accumulate across runs.
ENTRYPOINT ["/usr/bin/tini", "--", "/app/deploy/entrypoint.sh"]

FROM runtime-base AS runtime
COPY --from=static --chown=root:root /app/staticfiles /app/staticfiles
COPY --chown=root:root . /app
RUN chmod +x /app/deploy/entrypoint.sh
USER brain

# The same image under the name the compose files' DIGITAL_BRAIN_MODE asks for:
# no demo documents, sample application, test tools or browser in it.
FROM runtime AS enterprise

# The current Hostinger deployment is the demo. Keep a runtime target above
# for installations that do not need the demo's browser or sample application.
FROM deps AS demo-deps
RUN --mount=type=cache,target=/root/.cache/uv \
    UV_PROJECT_ENVIRONMENT=/opt/demo-venv uv sync --only-dev --frozen --no-install-project

FROM deps AS carepath-deps
COPY documentation/demo/carepath/pyproject.toml documentation/demo/carepath/uv.lock /carepath/
RUN --mount=type=cache,target=/root/.cache/uv \
    UV_PROJECT_ENVIRONMENT=/opt/carepath-venv uv sync --project /carepath \
      --frozen --no-install-project

FROM runtime-base AS demo-browser
COPY --from=demo-deps /opt/demo-venv /opt/demo-venv
COPY --from=carepath-deps /opt/carepath-venv /opt/carepath-venv
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/playwright \
    DIGITAL_BRAIN_BROWSER_CHANNEL=chromium
RUN printf '/opt/demo-venv/lib/python3.12/site-packages\n' \
      > /app/.venv/lib/python3.12/site-packages/demo.pth \
    && python -m playwright install --with-deps chromium \
    && chmod -R a+rX /opt/playwright \
    && rm -rf /var/lib/apt/lists/*

# Source changes do not invalidate the browser/dependency installation above.
FROM demo-browser AS demo
COPY --from=static --chown=root:root /app/staticfiles /app/staticfiles
COPY --chown=root:root . /app
COPY documentation/demo/docs /opt/digitalbrain/demo-seed/docs
COPY documentation/demo/carepathops-runbooks /opt/digitalbrain/demo-seed/carepathops-runbooks
COPY documentation/demo/carepath /opt/digitalbrain/demo-seed/carepath
COPY documentation/demo/demo-kit/automations.csv /opt/digitalbrain/demo-seed/automations.csv
RUN chmod +x /app/deploy/entrypoint.sh \
    && mkdir -p /var/lib/digitalbrain/demo /var/lib/digitalbrain/connectors \
    && chown brain:brain /var/lib/digitalbrain/demo /var/lib/digitalbrain/connectors \
    && chmod 700 /var/lib/digitalbrain/demo /var/lib/digitalbrain/connectors
USER brain
