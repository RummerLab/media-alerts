"""GET with a few delayed retries for failures that are usually over in seconds.

Only the time retrying adds (waits and repeat requests) is limited, per request
and across a run, so a digest is not held up for long when every source is down.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from email.utils import parsedate_to_datetime

import requests

logger = logging.getLogger(__name__)

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
BACKOFF_SECONDS = (2.0, 8.0)  # one entry per retry
MAX_RETRY_AFTER_SECONDS = 30.0
REQUEST_BUDGET_SECONDS = 60.0
RUN_BUDGET_SECONDS = 180.0
# Not worth sending a retry that has less than this long to answer.
MIN_ATTEMPT_SECONDS = 5.0
# GDELT allows one request every five seconds.
_MIN_DELAY_SECONDS = {"GDELT": 6.0}
# These have daily quotas, so their 429 normally lasts until tomorrow.
_NO_429_RETRY = frozenset({"Guardian API", "NewsAPI", "NewsAPI.ai"})
_TRANSIENT_ERRORS = (
    requests.ConnectionError,
    requests.Timeout,
    requests.exceptions.ChunkedEncodingError,
)

_sleep = time.sleep
_clock = time.monotonic
_now = time.time
_run_spent = 0.0
_stopping = False


def start_run() -> None:
    """Give a new digest run its full retry budget."""
    global _run_spent
    _run_spent = 0.0


def stop_retrying() -> None:
    """Cut waits short and retry nothing more, so the process can stop in time.

    Safe to call from a signal handler.
    """
    global _stopping
    _stopping = True


def with_retries(
    name: str, send: Callable[[float], requests.Response], *, timeout: float
) -> requests.Response:
    """Call send(timeout) and raise_for_status, retrying brief failures.

    Raises the last error. The caller makes the request itself, so URLs and API
    keys never pass through here and cannot end up in these logs.
    """
    global _run_spent
    added = 0.0
    attempt_timeout = timeout
    for retry in range(len(BACKOFF_SECONDS) + 1):
        started = _clock()
        try:
            response = send(attempt_timeout)
            response.raise_for_status()
            return response
        except requests.HTTPError as exc:
            error = exc
            status = exc.response.status_code
            if status not in RETRY_STATUSES or (status == 429 and name in _NO_429_RETRY):
                raise
            reason = f"HTTP {status}"
            asked = _retry_after(exc.response.headers.get("Retry-After"))
        except _TRANSIENT_ERRORS as exc:
            error = exc
            reason = type(exc).__name__
            asked = None
        finally:
            # The first request would have been made anyway.
            if retry:
                elapsed = _clock() - started
                added += elapsed
                _run_spent += elapsed

        if retry == len(BACKOFF_SECONDS) or (asked or 0) > MAX_RETRY_AFTER_SECONDS:
            raise error
        delay = BACKOFF_SECONDS[retry] if asked is None else asked
        delay = max(delay, _MIN_DELAY_SECONDS.get(name, 0.0))
        left = min(REQUEST_BUDGET_SECONDS - added, RUN_BUDGET_SECONDS - _run_spent) - delay
        if left < MIN_ATTEMPT_SECONDS:
            raise error
        logger.info("%s: %s; retrying in %.0f seconds", name, reason, delay)
        if not _wait(delay):
            raise error
        added += delay
        _run_spent += delay
        attempt_timeout = min(timeout, left)


def _retry_after(value: str | None) -> float | None:
    """Return the seconds a Retry-After header asks for, or None if it says nothing usable."""
    if not value:
        return None
    value = value.strip()
    if value.isascii() and value.isdigit():
        return float(value)
    try:
        return max(0.0, parsedate_to_datetime(value).timestamp() - _now())
    except TypeError, ValueError, OverflowError:
        return None


def _wait(seconds: float) -> bool:
    """Sleep unless told to stop; a signal handler returning does not end a sleep."""
    while seconds > 0 and not _stopping:
        step = min(1.0, seconds)
        _sleep(step)
        seconds -= step
    return not _stopping
