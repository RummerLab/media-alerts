from __future__ import annotations

import argparse
import logging
import os
import signal
import time
import traceback
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import history
from .config import DIGEST_HOUR, DIGEST_MINUTE, LOOKBACK_DAYS, RUN_ON_START
from .emailer import send_digest
from .filters import is_own_site, is_relevant
from .health import finish_run, record_items
from .healthcheck import beat
from .models import Article
from .sources import (
    fetch_gdelt_articles,
    fetch_guardian_articles,
    fetch_newsapi_ai_articles,
    fetch_newsapi_articles,
    fetch_rss_articles,
)
from .sources._retry import start_run, stop_retrying
from .state import (
    ensure_state_writable,
    load_seen,
    mark_seen,
    save_seen,
    unseen_articles,
)
from .stories import group_stories

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

DEFAULT_TIMEZONE = "Australia/Brisbane"


def _parse_published(value: str) -> datetime | None:
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=UTC)
        return stamp.astimezone(UTC)
    except ValueError:
        return None


def _fetch_all() -> list[Article]:
    items: list[Article] = []
    for fetch in (
        fetch_rss_articles,
        fetch_gdelt_articles,
        fetch_guardian_articles,
        fetch_newsapi_articles,
        fetch_newsapi_ai_articles,
    ):
        try:
            items.extend(fetch())
        except Exception as error:
            # Not logger.exception: request errors quote the URL, API key included.
            logger.error(
                "%s failed with %s\n%s",
                fetch.__name__,
                type(error).__name__,
                "".join(traceback.format_tb(error.__traceback__)),
            )
    record_items(items)
    return items


def collect_articles() -> list[Article]:
    start_run()
    items = _fetch_all()
    cutoff = datetime.now(UTC) - timedelta(days=LOOKBACK_DAYS)
    kept: list[Article] = []
    for article in items:
        if is_own_site(article.url) or is_own_site(article.source_url):
            continue
        if not is_relevant(article):
            continue
        published = _parse_published(article.published)
        if published and published < cutoff:
            continue
        kept.append(article)
    return kept


def run_once(*, require_saved: bool = False) -> int:
    """Run one digest and return the number of new items.

    require_saved raises if the history could not be saved. The scheduler leaves it off
    because it retries with the keys it still holds in memory.
    """
    articles = collect_articles()
    finish_run()
    seen = load_seen(set_aside_corrupt=True)
    fresh = unseen_articles(articles, seen)
    logger.info("Fetched %s relevant items, %s new", len(articles), len(fresh))
    if not fresh:
        saved = save_seen(mark_seen(articles, seen))
        logger.info("No new items; email not sent")
        if require_saved and not saved:
            raise RuntimeError(
                "No new items, so nothing was emailed, but the history was not saved"
            )
        return 0
    ensure_state_writable()
    send_digest(group_stories(fresh, articles, seen))
    saved = save_seen(mark_seen(articles, seen))
    history.record_sent(fresh, articles, seen)
    if require_saved and not saved:
        raise RuntimeError(
            f"{len(fresh)} new item(s) were emailed but not saved; the next run will send them again"
        )
    return len(fresh)


def _seconds_until_next_run() -> float:
    tz = _schedule_timezone()
    now = datetime.now(tz)
    target = now.replace(hour=DIGEST_HOUR, minute=DIGEST_MINUTE, second=0, microsecond=0, fold=0)
    # Compare and subtract in UTC: same-zone arithmetic ignores DST offset changes.
    if target.astimezone(UTC) <= now.astimezone(UTC):
        target += timedelta(days=1)
    return max(1.0, (target.astimezone(UTC) - now.astimezone(UTC)).total_seconds())


def _schedule_timezone() -> ZoneInfo:
    name = os.environ.get("TZ", "").strip() or DEFAULT_TIMEZONE
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError, ValueError, OSError:
        logger.warning("Invalid TZ %r; using %s", name, DEFAULT_TIMEZONE)
        return ZoneInfo(DEFAULT_TIMEZONE)


def _run_guarded() -> None:
    try:
        run_once()
    except Exception:
        logger.exception("Digest run failed")


def run_schedule() -> int:
    stopping = sleeping = False

    def stop(signum, frame) -> None:
        nonlocal stopping
        stopping = True
        # A retry wait must not outlast the container's stop grace period.
        stop_retrying()
        # Exit at once only when idle, so an email being sent is never cut off.
        if sleeping:
            raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    beat(0)
    if RUN_ON_START:
        _run_guarded()
    while True:
        sleeping = True
        if stopping:
            return 0
        wait = _seconds_until_next_run()
        beat(wait)
        logger.info("Sleeping %.0f seconds until next digest", wait)
        time.sleep(wait)
        sleeping = False
        _run_guarded()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RummerLab media digest")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="Run one digest and exit")
    mode.add_argument("--schedule", action="store_true", help="Run daily at DIGEST_HOUR (default)")
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch and print new items without sending email",
    )
    mode.add_argument("--export", choices=("csv", "json"), help="Print the mention history")
    mode.add_argument(
        "--summary", choices=("month", "year"), help="Print mentions per outlet as CSV"
    )
    for name, help_text in (("--since", "first"), ("--until", "last")):
        parser.add_argument(
            name,
            type=date.fromisoformat,
            metavar="YYYY-MM-DD",
            help=f"With --export or --summary: the {help_text} day to include",
        )
    args = parser.parse_args(argv)

    if args.export:
        history.export(args.export, args.since, args.until)
        return 0
    if args.summary:
        history.summarise(args.summary, args.since, args.until)
        return 0
    if args.since or args.until:
        parser.error("--since and --until need --export or --summary")

    if args.dry_run:
        articles = unseen_articles(collect_articles(), load_seen())
        for article in articles:
            print(f"{article.source}\t{article.title}\t{article.url}")
        print(f"{len(articles)} new item(s)")
        return 0
    if args.once:
        run_once(require_saved=True)
        return 0
    return run_schedule()
