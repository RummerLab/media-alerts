# syntax=docker/dockerfile:1

FROM python:3.15.2-alpine3.24 AS build

WORKDIR /src

COPY --from=ghcr.io/astral-sh/uv:0.13.7@sha256:96f40d3904aad8d0bd010539001d36c8e2188b981e1334471a90c4a1d93bb490 /uv /usr/local/bin/uv

# No pip in the venv: uv installs into it from outside.
RUN python -m venv --without-pip /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# uv leaves a world-writable .lock behind, which the smoke test rejects.
RUN --mount=type=bind,source=requirements.lock,target=requirements.lock \
    uv pip install --python /opt/venv/bin/python --require-hashes --exclude-newer 3d -r requirements.lock \
    && rm -f /opt/venv/.lock

FROM python:3.15.2-alpine3.24 AS runtime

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

# Code stays root-owned so the app cannot rewrite itself; --chmod keeps it
# readable by any APP_UID even if the checkout has restrictive modes.
COPY --from=build /opt/venv /opt/venv
COPY --chmod=u=rwX,go=rX src ./src

USER appuser

CMD ["python", "-m", "src", "--schedule"]
