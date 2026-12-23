from __future__ import annotations

import logging
from datetime import UTC, datetime

from ..config import LOOKBACK_DAYS, QUERY
from ..models import Article
from ._http import dict_items, fetch_json, text_field, url_field

logger = logging.getLogger(__name__)

GDELT_DOC_URL = "https://api.gdeltproject.org/api/v2/doc/doc"


def _timespan(days: int) -> str:
    """Map lookback days to a GDELT DOC timespan value."""
    capped = max(1, min(days, 90))
    return f"{capped}d"


def _normalize_seendate(value: str) -> str:
    """Convert GDELT seendate (YYYYMMDDTHHMMSSZ) to ISO-8601 UTC."""
    if not value:
        return ""
    try:
        stamp = datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    except ValueError:
        return value
    return stamp.isoformat()


def fetch_gdelt_articles() -> list[Article]:
    """Fetch matching articles from the free GDELT DOC 2.0 API (no key required)."""
    payload = fetch_json(
        "GDELT",
        GDELT_DOC_URL,
        params={
            # GDELT rejects OR'd terms that are not wrapped in parentheses.
            "query": f"({QUERY})",
            "mode": "ArtList",
            "maxrecords": 250,
            "timespan": _timespan(LOOKBACK_DAYS),
            "format": "json",
            "sort": "DateDesc",
        },
        timeout=45,
        log_body=True,
    )
    if payload is None:
        return []

    articles: list[Article] = []
    for item in dict_items(payload.get("articles")):
        url = url_field(item.get("url"))
        if not url:
            continue
        domain = text_field(item.get("domain")).strip() or "GDELT"
        articles.append(
            Article(
                title=text_field(item.get("title")) or "Untitled",
                url=url,
                source=domain,
                snippet="",
                published=_normalize_seendate(text_field(item.get("seendate"))),
                feed="GDELT",
            )
        )
    logger.info("GDELT: %s entries", len(articles))
    return articles
