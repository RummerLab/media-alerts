"""Notice sources that have stopped working and email a short warning.

Fetchers report outcomes while they run; only a real digest run (never a dry run)
calls finish_run, which records them in DATA_DIR/health.json.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import date, timedelta
from email import policy
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from functools import wraps
from pathlib import Path

from . import emailer
from .config import ALERT_TO, DATA_DIR, MAIL_FROM, SMTP_PASSWORD, SMTP_USER
from .models import Article
from .state import _write_atomic

logger = logging.getLogger(__name__)

FAILED_RUNS_BEFORE_ALERT = 3
QUIET_DAYS_BEFORE_ALERT = 7
REMINDER = timedelta(days=30)

_outcomes: dict[str, bool] = {}
_found: set[str] = set()
_today = date.today


def record_outcome(name: str, ok: bool) -> None:
    """Note a request's result. A source with several requests fails only if all do."""
    _outcomes[name] = _outcomes.get(name, False) or ok


def reports_outcome[**P, T](fetch: Callable[P, T]) -> Callable[P, T]:
    """Record a fetch whose first argument is the source name and None means failure."""

    @wraps(fetch)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> T:
        result = fetch(*args, **kwargs)
        record_outcome(str(args[0]), result is not None)
        return result

    return wrapper


def record_items(articles: list[Article]) -> None:
    _found.update(article.feed for article in articles)


def finish_run() -> None:
    """Save this run's outcomes and send any warning. Never raises."""
    outcomes, found = dict(_outcomes), set(_found)
    _outcomes.clear()
    _found.clear()
    if not outcomes:
        return
    try:
        _update(outcomes, found)
    except Exception as exc:
        # Class only: SMTP errors can quote addresses.
        logger.warning("Source health check failed: %s", type(exc).__name__)


def _update(outcomes: dict[str, bool], found: set[str]) -> None:
    today = _today()
    state = _load()
    sources = state["sources"]
    quiet = state["quiet"]
    lines: list[str] = []
    # What to remember once the email has been accepted: (entry, new alerted date).
    told: list[tuple[dict, str | None]] = []

    for name, ok in outcomes.items():
        entry = sources.setdefault(name, _new_source())
        if name in found:
            entry["last_nonempty"] = today.isoformat()
        if ok:
            entry["last_success"] = today.isoformat()
            entry["failed_runs"] = 0
            entry["last_failed"] = None
            if entry["alerted"]:
                lines.append(f"{name} is working again.")
                told.append((entry, None))
            continue
        # Several manual runs in one day are one failure, not several.
        if entry["last_failed"] != today.isoformat():
            entry["last_failed"] = today.isoformat()
            entry["failed_runs"] += 1
        if entry["failed_runs"] >= FAILED_RUNS_BEFORE_ALERT and _due(entry, today):
            since = entry["last_success"]
            lines.append(
                f"{name} has failed {entry['failed_runs']} times in a row "
                f"({f'last worked {since}' if since else 'never seen working'})."
            )
            told.append((entry, today.isoformat()))

    if found:
        quiet["last_nonempty"] = today.isoformat()
        if quiet["alerted"]:
            lines.append("Sources are returning results again.")
            told.append((quiet, None))
    else:
        quiet["last_nonempty"] = quiet["last_nonempty"] or today.isoformat()
        days = (today - date.fromisoformat(quiet["last_nonempty"])).days
        if days >= QUIET_DAYS_BEFORE_ALERT and _due(quiet, today):
            lines.append(f"No source has returned anything for {days} days.")
            told.append((quiet, today.isoformat()))

    # Saved first: if it cannot be, the same warning would be emailed every run.
    _save(state)
    if lines and _send(lines):
        for entry, alerted in told:
            entry["alerted"] = alerted
        _save(state)


def _due(entry: dict, today: date) -> bool:
    alerted = entry["alerted"]
    return not alerted or today - date.fromisoformat(alerted) >= REMINDER


def _new_source() -> dict:
    keys = ("last_success", "last_nonempty", "last_failed", "alerted")
    return {**dict.fromkeys(keys), "failed_runs": 0}


def _path() -> Path:
    return Path(DATA_DIR, "health.json")


def _load() -> dict:
    empty = {"sources": {}, "quiet": {"last_nonempty": None, "alerted": None}}
    try:
        state = json.loads(_path().read_text(encoding="utf-8"))
        for entry in state["sources"].values():
            if not entry.keys() >= _new_source().keys():
                raise ValueError("missing fields")
        if not state["quiet"].keys() >= empty["quiet"].keys():
            raise ValueError("missing fields")
    except FileNotFoundError:
        return empty
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        logger.warning("Starting the source health record again: %s", type(exc).__name__)
        return empty
    return state


def _save(state: dict) -> None:
    _write_atomic(_path(), json.dumps(state, indent=2) + "\n")


def _send(lines: list[str]) -> bool:
    if not (SMTP_USER and SMTP_PASSWORD and ALERT_TO):
        logger.warning("Source warning not emailed (email is not set up): %s", " ".join(lines))
        return False
    sender = MAIL_FROM or SMTP_USER
    message = EmailMessage(policy=policy.default.clone(cte_type="7bit"))
    message["Subject"] = "RummerLab media digest: source status"
    message["From"] = sender
    message["To"] = ", ".join(ALERT_TO)
    message["Date"] = formatdate(localtime=True)
    domain = parseaddr(sender)[1].rpartition("@")[2] or "localhost"
    message["Message-ID"] = make_msgid(domain=domain)
    message.set_content(
        "\n".join(lines) + "\n\nIf something has stopped working, the digest may be missing news. "
        "Ask whoever looks after the server to run `docker compose logs digest` and look for "
        "warnings naming the source: an expired API key or a changed address are likely causes. "
        "Brief outages fix themselves. A reminder follows in a month if the problem remains.\n"
    )
    emailer._deliver(message, sender, ALERT_TO)
    logger.info("Sent a source warning to %d recipient(s)", len(ALERT_TO))
    return True
