"""Shared request and payload handling for the JSON news APIs."""

from __future__ import annotations

import logging

import requests

from ..config import USER_AGENT
from ..health import reports_outcome
from ..normalize import canonicalize_url
from ._retry import with_retries

logger = logging.getLogger(__name__)


@reports_outcome
def fetch_json(
    name: str,
    url: str,
    *,
    params: dict[str, object],
    headers: dict[str, str] | None = None,
    timeout: float = 30,
    log_body: bool = False,
) -> dict | None:
    """GET a JSON object, returning None (and logging why) on any failure.

    Exception messages and URLs are never logged because they can carry API keys.
    Only set log_body for requests that send no key, as APIs may echo it back.
    """
    try:
        response = with_retries(
            name,
            lambda seconds: requests.get(
                url,
                params=params,
                headers={"User-Agent": USER_AGENT, **(headers or {})},
                timeout=seconds,
            ),
            timeout=timeout,
        )
    except requests.HTTPError as exc:
        logger.warning("%s failed: HTTP %s", name, exc.response.status_code)
        return None
    except (requests.RequestException, ValueError) as exc:
        logger.warning("%s failed: %s", name, type(exc).__name__)
        return None

    if not response.text.strip():
        logger.info("%s: empty response", name)
        return {}
    try:
        payload = response.json()
    except ValueError as exc:
        excerpt = " ".join(response.text.split())[:200] if log_body else ""
        logger.warning("%s failed: %s %s", name, type(exc).__name__, excerpt)
        return None
    if not isinstance(payload, dict):
        logger.warning("%s failed: unexpected %s payload", name, type(payload).__name__)
        return None
    if "error" in payload:
        # newsapi.ai sends these with HTTP 200. The text is not logged: it could quote the key.
        logger.warning("%s failed: the response was an error object", name)
        return None
    return payload


def dict_items(value: object) -> list[dict]:
    """Return the objects in a JSON array, dropping anything else."""
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def text_field(value: object) -> str:
    return value if isinstance(value, str) else ""


def url_field(value: object) -> str:
    return canonicalize_url(text_field(value))
