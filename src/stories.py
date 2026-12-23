"""Show one story run by several outlets as a single digest entry.

Two items are one story if today's dedupe already treats them as copies, or if
their headlines are the same words in the same order once case, punctuation and
an outlet suffix are ignored. No fuzzy score: a headline that differs by one
number, date, place or species is a different story, and missing a match only
shows a story twice.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import replace
from datetime import UTC, datetime

from .config import RSS_FEEDS
from .models import Article
from .normalize import comparison_url, host_of
from .state import _match_keys

logger = logging.getLogger(__name__)

# Shorter headlines are too likely to be shared by unrelated stories.
_MIN_WORDS = 6
# Used as the outlet name when a feed does not say who published an item.
_FEED_NAMES = frozenset(
    {str(feed["name"]) for feed in RSS_FEEDS if not feed.get("trusted")}
    | {"GDELT", "NewsAPI", "NewsAPI.ai"}
)
# Sites that carry many outlets' stories, so the host does not identify one.
_PORTALS = frozenset({"news.google.com", "msn.com", "news.yahoo.com", "au.news.yahoo.com"})
_SUFFIX = re.compile(r"(.+)\s+[-–—|]\s+(.+)$")


def group_stories(fresh: list[Article], articles: list[Article], seen: set[str]) -> list[Article]:
    """Return one entry per story in fresh, with the other outlets in `also`.

    articles is everything collected this run; its copies of a fresh item are
    listed too. Never raises: the digest matters more than the grouping.
    """
    try:
        return _group(fresh, articles, seen)
    except Exception:
        logger.exception("Could not group stories; sending them separately")
        return fresh


def _group(fresh: list[Article], articles: list[Article], seen: set[str]) -> list[Article]:
    copies = _exact_copies(fresh, articles, seen)
    suffixes = {
        _squash(name)
        for items in copies
        for item in items
        for name in (item.source, _host(item))
        if name
    }
    groups: list[list[Article]] = []
    by_headline: dict[tuple[str, ...], list[list[Article]]] = {}
    for items in copies:
        words = _headline(items[0].title, suffixes)
        matches = by_headline.setdefault(words, []) if len(words) >= _MIN_WORDS else []
        ids = _outlet_ids(items[0])
        for group in matches:
            if all(ids.isdisjoint(_outlet_ids(member)) for member in group):
                group.extend(items)
                break
        else:
            matches.append(items)
            groups.append(items)
    return [_entry(group) for group in groups]


def _exact_copies(
    fresh: list[Article], articles: list[Article], seen: set[str]
) -> list[list[Article]]:
    """Return each fresh item followed by the copies that dedupe dropped."""
    recorded = {comparison_url(key) for key in seen}
    wanted = {id(article) for article in fresh}
    groups: list[list[Article]] = []
    owner: dict[str, list[Article]] = {}
    for article in articles:
        keys = _match_keys(article)
        if id(article) in wanted:
            group = [article]
            groups.append(group)
        else:
            group = next((owner[key] for key in keys if key in owner), None)
            # A copy with a recorded key was part of an earlier email.
            if group is None or keys & recorded:
                continue
            group.append(article)
        for key in keys:
            owner.setdefault(key, group)
    return groups


def _entry(group: list[Article]) -> Article:
    primary, *others = sorted(group, key=_preference)
    ids = _outlet_ids(primary)
    links = {comparison_url(primary.url)}
    also = []
    for other in others:
        other_ids = _outlet_ids(other)
        link = comparison_url(other.url)
        if link not in links and ids.isdisjoint(other_ids):
            also.append(replace(other, source=_label(other)))
            ids |= other_ids
            links.add(link)
    return replace(primary, also=also) if also else primary


def _preference(article: Article) -> tuple:
    """Order by: The Conversation original, earliest, direct link, then name."""
    # The dot matters: a bare suffix would also match nottheconversation.com.
    original = f".{host_of(article.url)}".endswith(".theconversation.com") or (
        _squash(article.source) == "theconversation"
    )
    try:
        published = datetime.fromisoformat(article.published)
    except ValueError:
        published = None
    if published and published.tzinfo is None:
        published = published.replace(tzinfo=UTC)
    return (
        not original,
        published is None,
        published or datetime.max.replace(tzinfo=UTC),
        host_of(article.url) == "news.google.com",
        _label(article).casefold(),
        article.url,
    )


def _words(text: str) -> tuple[str, ...]:
    text = unicodedata.normalize("NFKC", text).casefold().replace("&", " and ")
    text = text.replace("'", "").replace("’", "")
    # By category rather than \w, which would split words at combining marks.
    return tuple("".join(" " if unicodedata.category(c)[0] in "PSZC" else c for c in text).split())


def _squash(text: str) -> str:
    return "".join(_words(text))


def _headline(title: str, suffixes: set[str]) -> tuple[str, ...]:
    match = _SUFFIX.match(title)
    # Only a known outlet is dropped: "- Part 2" must stay.
    if match and _squash(match[2]) in suffixes:
        title = match[1]
    return _words(title)


def _host(article: Article) -> str:
    # Google News links all share one host, but it names the outlet's homepage.
    host = host_of(article.source_url or article.url).removeprefix("www.")
    return "" if host in _PORTALS else host


def _outlet_ids(article: Article) -> set[str]:
    """Names this outlet goes by; two items sharing one are from the same outlet."""
    name = "" if article.source in _FEED_NAMES else _squash(article.source)
    return {value for value in (name, _host(article)) if value} or {article.url}


def _label(article: Article) -> str:
    if article.source in _FEED_NAMES:
        return _host(article) or article.source
    return article.source
