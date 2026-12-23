# syntax=docker/dockerfile:1

# The one place the uv version is written; CI reads it too. It is a FROM line
# because Dependabot does not update `COPY --from` images.
FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv

FROM python:3.15.3-alpine3.25@sha256:13776e2caf0d34b5e76aedb7cec8682d4912b694e2cfda15ec7391124c1d211b AS build

WORKDIR /src

COPY --from=uv /uv /usr/local/bin/uv

# No pip in the venv: uv installs into it from outside.
RUN python -m venv --without-pip /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# uv leaves a world-writable .lock behind, which the smoke test rejects.
RUN --mount=type=bind,source=requirements.lock,target=requirements.lock \
    uv pip install --python /opt/venv/bin/python --require-hashes --exclude-newer 3d -r requirements.lock \
    && rm -f /opt/venv/.lock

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

# Code stays root-owned so the app cannot rewrite itself; --chmod keeps it
# readable by any APP_UID even if the checkout has restrictive modes.
COPY --from=build /opt/venv /opt/venv
COPY --chmod=u=rwX,go=rX src ./src

USER appuser

CMD ["python", "-m", "src", "--schedule"]
