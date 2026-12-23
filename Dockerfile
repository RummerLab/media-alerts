# syntax=docker/dockerfile:1

FROM python:3.15.3-alpine3.25@sha256:13776e2caf0d34b5e76aedb7cec8682d4912b694e2cfda15ec7391124c1d211b AS build

WORKDIR /src

COPY --from=ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f /uv /usr/local/bin/uv

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

RUN --mount=type=bind,source=requirements.lock,target=requirements.lock \
    uv pip install --python /opt/venv/bin/python --require-hashes --exclude-newer 3d -r requirements.lock

FROM python:3.15.3-alpine3.25@sha256:13776e2caf0d34b5e76aedb7cec8682d4912b694e2cfda15ec7391124c1d211b AS runtime

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Australia/Brisbane \
    PATH="/opt/venv/bin:$PATH"

# uid/gid 1000 matches the usual first host user, so the ./data bind mount stays
# writable; compose can override it via APP_UID/APP_GID when the host differs.
RUN --mount=type=cache,target=/etc/apk/cache,sharing=locked \
    apk add tzdata \
    && addgroup -S -g 1000 appgroup \
    && adduser -S -u 1000 -G appgroup appuser \
    && mkdir -p /app/data \
    && chown appuser:appgroup /app/data

COPY --from=build --chown=appuser:appgroup /opt/venv /opt/venv
COPY --chown=appuser:appgroup src ./src

USER appuser

CMD ["python", "-m", "src", "--schedule"]
