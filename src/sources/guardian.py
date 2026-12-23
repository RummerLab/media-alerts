from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from ..config import GUARDIAN_API_KEY, LOOKBACK_DAYS, QUERY
from ..models import Article
from ._http import dict_items, fetch_json, text_field, url_field
from ._text import plain_text

logger = logging.getLogger(__name__)


def fetch_guardian_articles() -> list[Article]:
    if not GUARDIAN_API_KEY:
        logger.info("Guardian API skipped (no THE_GUARDIAN_API_KEY)")
        return []

    since = (datetime.now(UTC) - timedelta(days=LOOKBACK_DAYS)).date().isoformat()
    payload = fetch_json(
        "Guardian API",
        "https://content.guardianapis.com/search",
        params={
            "q": QUERY,
            "from-date": since,
            "order-by": "newest",
            "page-size": 50,
            "show-fields": "headline,trailText",
            "api-key": GUARDIAN_API_KEY,
        },
    )
    if payload is None:
        return []

    body = payload.get("response")
    results = body.get("results") if isinstance(body, dict) else None
    articles: list[Article] = []
    for item in dict_items(results):
        fields = item.get("fields")
        if not isinstance(fields, dict):
            fields = {}
        url = url_field(item.get("webUrl"))
        if not url:
            continue
        articles.append(
            Article(
                title=text_field(fields.get("headline"))
                or text_field(item.get("webTitle"))
                or "Untitled",
                url=url,
                source="The Guardian",
                snippet=plain_text(text_field(fields.get("trailText"))),
                published=text_field(item.get("webPublicationDate")),
                feed="Guardian API",
            )
        )
    logger.info("Guardian API: %s entries", len(articles))
    return articles
