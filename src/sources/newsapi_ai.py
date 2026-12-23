from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from ..config import LOOKBACK_DAYS, NEWSAPI_AI_KEY, SEARCH_PHRASES
from ..models import Article
from ._http import dict_items, fetch_json, text_field, url_field
from ._text import plain_text

logger = logging.getLogger(__name__)

# A search of the last 30 days costs one token. Older ones cost more, and the
# free plan cannot reach them.
RECENT_DAYS = 30
SNIPPET_LENGTH = 300


def fetch_newsapi_ai_articles() -> list[Article]:
    """Search newsapi.ai (Event Registry), which matches the full article text."""
    if not NEWSAPI_AI_KEY:
        logger.info("NewsAPI.ai skipped (no NEWSAPI_AI_KEY)")
        return []

    since = datetime.now(UTC) - timedelta(days=min(LOOKBACK_DAYS, RECENT_DAYS))
    payload = fetch_json(
        "NewsAPI.ai",
        "https://eventregistry.org/api/v1/article/getArticles",
        params={
            # Each keyword is matched as an exact phrase, so no quote marks.
            "keyword": [phrase.strip('"') for phrase in SEARCH_PHRASES],
            "keywordOper": "or",
            "keywordSearchMode": "phrase",
            "dateStart": since.date().isoformat(),
            "isDuplicateFilter": "skipDuplicates",
            "articlesSortBy": "date",
            "articlesCount": 100,
            "articleBodyLen": SNIPPET_LENGTH,
        },
        # Header rather than query string, so the key stays out of URLs.
        headers={"X-Api-Key": NEWSAPI_AI_KEY},
    )
    if payload is None:
        return []
    if "error" in payload:
        # Sent with HTTP 200. The text is not logged: it could quote the key.
        logger.warning("NewsAPI.ai failed: the response was an error object")
        return []

    found = payload.get("articles")
    articles: list[Article] = []
    for item in dict_items(found.get("results") if isinstance(found, dict) else None):
        url = url_field(item.get("url"))
        if not url:
            continue
        outlet = item.get("source")
        if not isinstance(outlet, dict):
            outlet = {}
        articles.append(
            Article(
                title=text_field(item.get("title")) or "Untitled",
                url=url,
                source=text_field(outlet.get("title"))
                or text_field(outlet.get("uri"))
                or "NewsAPI.ai",
                # The API may not cut exactly, and only a short excerpt may be shown.
                snippet=plain_text(text_field(item.get("body")))[:SNIPPET_LENGTH],
                # dateTime is when the article was indexed, not when it was published.
                published=text_field(item.get("dateTimePub")) or text_field(item.get("dateTime")),
                feed="NewsAPI.ai",
            )
        )
    logger.info("NewsAPI.ai: %s entries", len(articles))
    return articles
