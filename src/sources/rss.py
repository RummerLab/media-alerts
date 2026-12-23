from __future__ import annotations

import logging
import time
from calendar import timegm
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser

import feedparser
import requests

from ..config import RSS_FEEDS, USER_AGENT
from ..models import Article
from ..normalize import canonicalize_url

logger = logging.getLogger(__name__)

# Tags that do not separate words; any other tag becomes a space.
_INLINE_TAGS = {"a", "abbr", "b", "cite", "code", "em", "i", "span", "strong", "sub", "sup", "u"}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in _INLINE_TAGS:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag not in _INLINE_TAGS:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def _plain_text(markup: str) -> str:
    parser = _TextExtractor()
    parser.feed(markup)
    parser.close()
    return " ".join("".join(parser.parts).split())


def _entry_datetime(entry: object) -> datetime | None:
    for attr in ("published_parsed", "updated_parsed"):
        parsed = getattr(entry, attr, None)
        if parsed:
            try:
                return datetime.fromtimestamp(timegm(parsed), tz=UTC)
            except (OverflowError, OSError, TypeError, ValueError):
                pass
    for attr in ("published", "updated"):
        value = getattr(entry, attr, None)
        if not value:
            continue
        try:
            stamp = parsedate_to_datetime(str(value))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=UTC)
            return stamp.astimezone(UTC)
        except (TypeError, ValueError):
            continue
    return None


def _snippet(entry: object, title: str, source: str) -> str:
    summary = getattr(entry, "summary", "") or getattr(entry, "description", "") or ""
    text = _plain_text(str(summary))
    # Google News summaries are only the headline and outlet again.
    headline = _plain_text(title)
    if text in (headline, f"{headline} {source}", f"{headline} - {source}"):
        return ""
    return text[:400]


def _outlet_name(entry: object) -> str:
    source = getattr(entry, "source", None)
    title = getattr(source, "title", "") if source is not None else ""
    # Bing puts the outlet in <News:Source> instead of <source>.
    return str(title or getattr(entry, "news_source", "") or "")


def _clean_title(title: str, outlet: str) -> str:
    suffix = f" - {outlet}"
    if outlet and title.endswith(suffix):
        return title[: -len(suffix)].strip()
    return title.strip()


def _outlet_url(entry: object) -> str:
    source = getattr(entry, "source", None)
    return str(getattr(source, "href", "") or "").strip()


def _alternate_urls(entry: object, primary: str) -> list[str]:
    urls: list[str] = []
    for link in getattr(entry, "links", []) or []:
        # Enclosures and related links can be shared by unrelated stories.
        if link.get("rel") != "alternate":
            continue
        href = canonicalize_url(str(link.get("href", "") or ""))
        if href and href != primary and href not in urls:
            urls.append(href)
    return urls


def _to_article(entry: object, feed: str, trusted: bool) -> Article | None:
    link = canonicalize_url(str(getattr(entry, "link", "") or ""))
    if not link:
        return None
    outlet = _outlet_name(entry)
    source = outlet or feed
    title = _clean_title(str(getattr(entry, "title", "") or "Untitled"), outlet)
    published = _entry_datetime(entry)
    return Article(
        title=title,
        url=link,
        source=source,
        snippet=_snippet(entry, title, source),
        published=published.isoformat() if published else "",
        feed=feed,
        trusted=trusted,
        extra_urls=_alternate_urls(entry, link),
        source_url=_outlet_url(entry),
    )


def fetch_feed(name: str, url: str, trusted: bool = False) -> list[Article]:
    try:
        response = requests.get(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml",
            },
            timeout=30,
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        logger.warning("RSS fetch failed for %s: %s", name, exc)
        return []

    parsed = feedparser.parse(response.content)
    if not parsed.get("version"):
        logger.warning("RSS response for %s is not a recognised feed", name)
    articles: list[Article] = []
    for entry in parsed.entries:
        try:
            article = _to_article(entry, name, trusted)
        except Exception:
            logger.warning("Skipping bad entry in %s", name, exc_info=True)
            continue
        if article:
            articles.append(article)
    # Bing has a feed per phrase; fetch_rss_articles logs one total for them.
    if name != "Bing News":
        logger.info("%s: %s entries", name, len(articles))
    return articles


# Pause between the per-phrase Bing searches so they don't arrive as a burst.
BING_REQUEST_DELAY_SECONDS = 1.0


def fetch_rss_articles() -> list[Article]:
    items: list[Article] = []
    bing_urls: set[str] = set()
    bing_requested = False
    for feed in RSS_FEEDS:
        name = str(feed["name"])
        is_bing = name == "Bing News"
        if is_bing:
            if bing_requested:
                time.sleep(BING_REQUEST_DELAY_SECONDS)
            bing_requested = True
        articles = fetch_feed(name, str(feed["url"]), bool(feed.get("trusted", False)))
        if is_bing:
            bing_urls.update(article.url for article in articles)
        # A story found by several phrases stays in every time: only one copy's
        # snippet may pass the relevance filter, and duplicates are dropped after it.
        items.extend(articles)
    logger.info("Bing News: %s entries", len(bing_urls))
    return items
