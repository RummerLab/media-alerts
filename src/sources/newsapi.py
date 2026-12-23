from __future__ import annotations

import logging

from ..config import NEWS_API_ORG_KEY, QUERY
from ..models import Article
from ._http import dict_items, fetch_json, text_field, url_field

logger = logging.getLogger(__name__)


def fetch_newsapi_articles() -> list[Article]:
    """Fetch matching items from NewsAPI.org free-tier `/v2/top-headlines`.

    The Developer plan returns 426 on `/v2/everything`; top-headlines is the
    free-compatible search surface (keyword match within current headlines).
    """
    if not NEWS_API_ORG_KEY:
        logger.info("NewsAPI skipped (no NEWS_API_ORG_KEY)")
        return []

    payload = fetch_json(
        "NewsAPI",
        "https://newsapi.org/v2/top-headlines",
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
