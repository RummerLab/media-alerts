"""Keep what was emailed, as metadata only (no article text, for copyright).

One JSON object per line in DATA_DIR/mentions.jsonl. The whole file is replaced
atomically on each append, which stays cheap at a few mentions a week, and one
damaged line never hides the others.
"""

from __future__ import annotations

import csv
import json
import logging
import sys
from collections import Counter
from datetime import date, datetime
from pathlib import Path

from .config import DATA_DIR
from .models import Article
from .normalize import comparison_url
from .state import _match_keys, _write_atomic

logger = logging.getLogger(__name__)

FIELDS = ("title", "outlet", "url", "published", "feed", "first_seen")
# A spreadsheet may run a cell starting with one of these (full-width forms too).
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r", "\n", "＝", "＋", "－", "＠")


def _path() -> Path:
    return Path(DATA_DIR) / "mentions.jsonl"


def record_sent(fresh: list[Article], articles: list[Article], seen: set[str]) -> None:
    """Record the emailed items and other outlets' copies of them from this run.

    Never raises: the email has gone, and the seen keys matter more than this.
    """
    try:
        _append(_with_copies(fresh, articles, seen))
    except Exception:
        logger.exception("Could not write the mention history; these items are not in it")


def _with_copies(fresh: list[Article], articles: list[Article], seen: set[str]) -> list[Article]:
    recorded = {comparison_url(key) for key in seen}
    wanted = {id(article) for article in fresh}
    claimed: set[str] = set()
    sent = []
    for article in articles:
        keys = _match_keys(article)
        # A copy with a recorded key was part of an earlier email.
        if id(article) in wanted or (keys & claimed and not keys & recorded):
            sent.append(article)
            claimed.update(keys)
    return sent


def _clean(value: str) -> str:
    # Feeds can yield lone surrogates, which cannot be encoded.
    return str(value).encode("utf-8", "replace").decode("utf-8")


def _append(articles: list[Article]) -> None:
    path = _path()
    try:
        existing = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        existing = ""
    if existing and not existing.endswith("\n"):
        existing += "\n"
    # A resend after a failed save must not add the same links again.
    links = {comparison_url(row["url"]) for row in _parse(existing)[0]}
    stories: set[tuple[str, str]] = set()
    today = date.today().isoformat()
    lines = []
    for article in articles:
        link = comparison_url(article.url)
        story = (article.source.casefold(), " ".join(article.title.casefold().split()))
        if link in links or story in stories:
            continue
        links.add(link)
        stories.add(story)
        row = (article.title, article.source, article.url, article.published, article.feed, today)
        lines.append(json.dumps(dict(zip(FIELDS, map(_clean, row))), ensure_ascii=False) + "\n")
    if lines:
        _write_atomic(path, existing + "".join(lines))


def _parse(text: str) -> tuple[list[dict[str, str]], int]:
    """Return the readable records and the number of lines that were not."""
    rows, bad = [], 0
    # Not splitlines(): titles may contain U+2028, which it treats as a line end.
    for line in text.split("\n"):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError:
            item = None
        if isinstance(item, dict):
            rows.append({name: _clean(item.get(name) or "") for name in FIELDS})
        else:
            bad += 1
    return rows, bad


def _mention_date(row: dict[str, str]) -> str:
    """The local publication date, or the day it was first seen if there is none."""
    try:
        return datetime.fromisoformat(row["published"]).astimezone().date().isoformat()
    except ValueError, OverflowError, OSError:
        return row["first_seen"]


def _load(since: date | None, until: date | None) -> list[dict[str, str]]:
    try:
        text = _path().read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        logger.info("No mention history yet")
        return []
    rows, bad = _parse(text)
    if bad:
        logger.warning("Skipped %d unreadable line(s) in %s", bad, _path())
    first = since.isoformat() if since else ""
    last = until.isoformat() if until else "9999-12-31"
    return [row for row in rows if first <= _mention_date(row) <= last]


def _safe_cell(value: str) -> str:
    if value.startswith(_FORMULA_STARTS) or value.lstrip().startswith(_FORMULA_STARTS):
        return f"'{value}"
    return value


def _write_csv(rows) -> None:
    writer = csv.writer(sys.stdout, quoting=csv.QUOTE_ALL, lineterminator="\n")
    writer.writerows([_safe_cell(str(value)) for value in row] for row in rows)


def export(fmt: str, since: date | None = None, until: date | None = None) -> None:
    """Print the recorded mentions as CSV or JSON."""
    rows = _load(since, until)
    if fmt == "json":
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        _write_csv([FIELDS, *(row.values() for row in rows)])


def summarise(period: str, since: date | None = None, until: date | None = None) -> None:
    """Print mentions per outlet for each month or year, as CSV."""
    width = 7 if period == "month" else 4
    counts = Counter((_mention_date(row)[:width], row["outlet"]) for row in _load(since, until))
    ordered = sorted(counts.items(), key=lambda item: (item[0][0], -item[1], item[0][1]))
    _write_csv([(period, "outlet", "mentions"), *((*key, count) for key, count in ordered)])
