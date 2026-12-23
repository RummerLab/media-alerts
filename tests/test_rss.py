import logging
import time
from datetime import UTC, datetime
from email.utils import format_datetime

import feedparser
import pytest

from src import digest
from src.sources import rss
from src.state import mark_seen, unseen_articles

GOOGLE_LINK = "https://news.google.com/rss/articles/"


class _Response:
    def __init__(self, content: bytes):
        self.content = content

    def raise_for_status(self):
        pass


def _feed(*items: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<rss version="2.0" xmlns:News="https://www.bing.com/news/search">'
        f"<channel><title>t</title>{''.join(items)}</channel></rss>"
    ).encode()


def _google_item(headline: str, code: str, outlet: str, homepage: str) -> str:
    return (
        f"<item><title>{headline} - {outlet}</title>"
        f"<link>{GOOGLE_LINK}{code}?oc=5</link>"
        f'<guid isPermaLink="false">{code}</guid>'
        f"<pubDate>{format_datetime(datetime.now(UTC))}</pubDate>"
        f'<description>&lt;a href="{GOOGLE_LINK}{code}?oc=5"&gt;{headline}&lt;/a&gt;'
        f'&amp;nbsp;&amp;nbsp;&lt;font color="#6f6f6f"&gt;{outlet}&lt;/font&gt;</description>'
        f'<source url="{homepage}">{outlet}</source></item>'
    )


def _fetch(monkeypatch, content: bytes, name: str = "Google News AU"):
    monkeypatch.setattr(rss.requests, "get", lambda *a, **k: _Response(content))
    return rss.fetch_feed(name, "https://feed.invalid/rss")


ABC = ("ABC News", "https://www.abc.net.au")


def test_google_item_uses_article_link_not_outlet_homepage(monkeypatch):
    [article] = _fetch(monkeypatch, _feed(_google_item("Reef sharks", "AAA", *ABC)))
    assert article.url == f"{GOOGLE_LINK}AAA?oc=5"
    assert article.source_url == "https://www.abc.net.au"
    assert article.extra_urls == []
    assert article.title == "Reef sharks"
    assert article.source == "ABC News"
    assert article.snippet == ""


def test_two_stories_from_one_outlet_are_both_new(monkeypatch):
    first = _google_item("Reef sharks", "AAA", *ABC)
    second = _google_item("Warming oceans", "BBB", *ABC)

    same_run = _fetch(monkeypatch, _feed(first, second))
    assert len(unseen_articles(same_run, set())) == 2

    seen = mark_seen(_fetch(monkeypatch, _feed(first)), set())
    later = _fetch(monkeypatch, _feed(second))
    assert unseen_articles(later, seen) == later


def test_own_site_google_story_is_excluded(monkeypatch):
    content = _feed(
        _google_item("Physioshark update", "OWN", "Physioshark", "https://physioshark.org"),
        _google_item("Physioshark in the news", "ABC", *ABC),
    )
    articles = _fetch(monkeypatch, content)
    monkeypatch.setattr(digest, "fetch_rss_articles", lambda: articles)
    for name in ("fetch_gdelt_articles", "fetch_guardian_articles", "fetch_newsapi_articles"):
        monkeypatch.setattr(digest, name, lambda: [])

    assert [a.title for a in digest.collect_articles()] == ["Physioshark in the news"]


def test_only_alternate_links_are_extra_dedupe_keys(monkeypatch):
    content = (
        b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Story</title>'
        b'<link rel="alternate" href="https://example.com/a"/>'
        b'<link rel="alternate" href="https://example.com/a-alt"/>'
        b'<link rel="enclosure" href="https://example.com/logo.png"/>'
        b'<link rel="related" href="https://example.com/other"/>'
        b"</entry></feed>"
    )
    [article] = _fetch(monkeypatch, content)
    assert sorted([article.url, *article.extra_urls]) == [
        "https://example.com/a",
        "https://example.com/a-alt",
    ]


def test_entry_without_link_does_not_fall_back_to_homepage(monkeypatch):
    item = f'<item><title>x</title><source url="{ABC[1]}">{ABC[0]}</source></item>'
    assert _fetch(monkeypatch, _feed(item)) == []


@pytest.fixture(params=["UTC", "Australia/Brisbane"])
def local_tz(request, monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("needs time.tzset")
    monkeypatch.setenv("TZ", request.param)
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize(
    "date_xml",
    [
        "<pubDate>Mon, 21 Dec 2026 16:00:00 GMT</pubDate>",
        "<pubDate>Tue, 22 Dec 2026 02:00:00 +1000</pubDate>",
    ],
)
def test_dates_are_utc_whatever_the_local_timezone(monkeypatch, local_tz, date_xml):
    item = f"<item><title>x</title><link>https://example.com/a</link>{date_xml}</item>"
    [article] = _fetch(monkeypatch, _feed(item))
    assert article.published == "2026-12-21T16:00:00+00:00"


@pytest.mark.parametrize(
    "title",
    ["Sharks - a love story", "Reef report - Part 2"],
)
def test_dash_in_title_is_not_a_source(monkeypatch, title):
    item = f"<item><title>{title}</title><link>https://example.com/a</link></item>"
    [article] = _fetch(monkeypatch, _feed(item), name="Bing News")
    assert (article.title, article.source) == (title, "Bing News")


def test_bing_news_source_names_the_outlet(monkeypatch):
    item = (
        "<item><title>Sharks - a love story - Mirage News</title>"
        "<link>https://example.com/a</link><News:Source>Mirage News</News:Source></item>"
    )
    [article] = _fetch(monkeypatch, _feed(item), name="Bing News")
    assert (article.title, article.source) == ("Sharks - a love story", "Mirage News")


def test_only_one_outlet_suffix_is_stripped(monkeypatch):
    item = _google_item(
        "For the love of sharks - Oceanographic",
        "AAA",
        "Oceanographic Magazine",
        "https://oceanographicmagazine.com",
    )
    [article] = _fetch(monkeypatch, _feed(item))
    assert article.title == "For the love of sharks - Oceanographic"
    assert article.snippet == ""


def _snippet_of(html: str) -> str:
    return rss._snippet(feedparser.FeedParserDict(summary=html), "Title", "Outlet")


@pytest.mark.parametrize(
    ("html", "text"),
    [
        ("<p>Reef <b>shark</b>s</p><p>are&nbsp;&amp;\n will</p>", "Reef sharks are & will"),
        ("one<br/>two<ul><li>three</li></ul>", "one two three"),
        ('<img src="https://example.com/x.png" />', ""),
        ("Sharks at R&D", "Sharks at R&D"),
        ("Title", ""),
        ("Title - Outlet", ""),
        ("<a href='u'>Title</a>&nbsp;<font>Outlet</font>", ""),
        ("Title and more", "Title and more"),
    ],
)
def test_snippet_is_plain_text(html, text):
    assert _snippet_of(html) == text


def test_snippet_is_truncated_after_tags_are_removed():
    assert _snippet_of(f'<a href="{"u" * 500}">{"word " * 100}</a>') == ("word " * 100)[:400]


def test_non_feed_response_is_warned(monkeypatch, caplog):
    assert _fetch(monkeypatch, b"<html><body>Sorry</body></html>", name="Bing News") == []
    assert any(
        r.levelno == logging.WARNING and "Bing News" in r.getMessage() for r in caplog.records
    )


def test_empty_feed_is_not_warned(monkeypatch, caplog):
    assert _fetch(monkeypatch, _feed()) == []
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_malformed_link_does_not_lose_other_entries(monkeypatch):
    content = _feed(
        "<item><title>bad</title><link>http://[bad/x</link></item>",
        "<item><title>good</title><link>https://example.com/a</link></item>",
    )
    assert "good" in [a.title for a in _fetch(monkeypatch, content)]


def test_failing_entry_is_logged_and_skipped(monkeypatch, caplog):
    real = rss._entry_datetime

    def explode(entry):
        if entry.title == "bad":
            raise RuntimeError("boom")
        return real(entry)

    monkeypatch.setattr(rss, "_entry_datetime", explode)
    content = _feed(
        "<item><title>bad</title><link>https://example.com/bad</link></item>",
        "<item><title>good</title><link>https://example.com/good</link></item>",
    )
    assert [a.title for a in _fetch(monkeypatch, content)] == ["good"]
    assert any(r.levelno == logging.WARNING for r in caplog.records)
