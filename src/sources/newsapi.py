from __future__ import annotations

import logging

from ..config import NEWS_API_ORG_KEY, QUERY
from ..models import Article
from ._http import dict_items, fetch_json, text_field, url_field

logger = logging.getLogger(__name__)


def fetch_newsapi_articles() -> list[Article]:
    """Search NewsAPI.org `/v2/everything`, which matches titles and body text.

    `/v2/top-headlines` only covers current headlines and documents no OR or
    quoted phrases. The free Developer plan is for development use only.
    """
    if not NEWS_API_ORG_KEY:
        logger.info("NewsAPI skipped (no NEWS_API_ORG_KEY)")
        return []

    payload = fetch_json(
        "NewsAPI",
        "https://newsapi.org/v2/everything",
        params={"q": QUERY, "pageSize": 100},
        # Header rather than query string, so the key stays out of URLs.
        headers={"X-Api-Key": NEWS_API_ORG_KEY},
    )
    if payload is None:
        return []

    articles: list[Article] = []
    for item in dict_items(payload.get("articles")):
        url = url_field(item.get("url"))
        if not url:
            continue
        outlet = item.get("source")
        name = text_field(outlet.get("name")) if isinstance(outlet, dict) else ""
        articles.append(
            Article(
                title=text_field(item.get("title")) or "Untitled",
                url=url,
                source=name or "NewsAPI",
                snippet=text_field(item.get("description")),
                published=text_field(item.get("publishedAt")),
                feed="NewsAPI",
            )
        )
    logger.info("NewsAPI: %s entries", len(articles))
    return articles
