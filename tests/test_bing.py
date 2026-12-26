import logging
from urllib.parse import parse_qs, urlparse

import pytest
import requests

from src import config, digest
from src.sources import rss
from src.state import unseen_articles

PHRASES = [
    '"Jodie Rummer"',
    '"Jodie L. Rummer"',
    "RummerLab",
    '"Rummer Lab"',
    "Physioshark",
    '"Athletes of the Reef"',
]


class _Response:
    def __init__(self, content: bytes):
        self.content = content

    def raise_for_status(self):
        pass


def _feed(*links: str) -> bytes:
    items = "".join(f"<item><title>{link}</title><link>{link}</link></item>" for link in links)
    return f'<rss version="2.0"><channel><title>t</title>{items}</channel></rss>'.encode()


@pytest.fixture
def bing(monkeypatch):
    """Fake every feed; Bing answers per phrase and the rest are empty."""
    calls: list[str] = []
    sleeps: list[float] = []
    results: dict[str, list[str]] = {}
    failing: set[str] = set()

    def get(url, **kwargs):
        if urlparse(url).hostname != "www.bing.com":
            return _Response(_feed())
        [phrase] = parse_qs(urlparse(url).query)["q"]
        calls.append(phrase)
        if phrase in failing:
            raise requests.ConnectionError("boom")
        return _Response(_feed(*results.get(phrase, [])))

    monkeypatch.setattr(rss.requests, "get", get)
    monkeypatch.setattr(rss.time, "sleep", sleeps.append)
    return calls, sleeps, results, failing


def test_query_is_built_from_the_phrases():
    assert list(config.SEARCH_PHRASES) == PHRASES
    assert config.QUERY == (
        '"Jodie Rummer" OR "Jodie L. Rummer" OR RummerLab OR "Rummer Lab" OR Physioshark OR "Athletes of the Reef"'
    )


def test_one_spaced_request_per_phrase(bing):
    calls, sleeps, _, _ = bing

    rss.fetch_rss_articles()

    assert calls == PHRASES
    assert sleeps == [rss.BING_REQUEST_DELAY_SECONDS] * (len(PHRASES) - 1)


def test_total_counts_a_story_found_by_two_phrases_once(bing, caplog):
    _, _, results, _ = bing
    results['"Jodie Rummer"'] = ["https://example.com/a", "https://example.com/b"]
    results["Physioshark"] = ["https://example.com/a?utm_source=x", "https://example.com/c"]

    with caplog.at_level(logging.INFO):
        articles = rss.fetch_rss_articles()

    assert {a.url for a in articles} == {
        "https://example.com/a",
        "https://example.com/b",
        "https://example.com/c",
    }
    assert {a.feed for a in articles} == {"Bing News"}
    totals = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Bing News:")]
    assert totals == ["Bing News: 3 entries"]


def test_a_failing_phrase_does_not_lose_the_others(bing):
    calls, _, results, failing = bing
    failing.add('"Jodie Rummer"')
    results["RummerLab"] = ["https://example.com/a"]
    results['"Athletes of the Reef"'] = ["https://example.com/b"]

    articles = rss.fetch_rss_articles()

    # The failing phrase is retried before the next one is asked for.
    assert calls == [PHRASES[0]] * 3 + PHRASES[1:]
    assert [a.url for a in articles] == ["https://example.com/a", "https://example.com/b"]


def test_story_is_kept_once_when_only_a_later_copy_looks_relevant(monkeypatch):
    def item(snippet):
        return (
            "<rss version='2.0'><channel><title>t</title><item><title>Reef story</title>"
            f"<link>https://example.com/a</link><description>{snippet}</description>"
            "</item></channel></rss>"
        ).encode()

    def get(url, **kwargs):
        if urlparse(url).hostname != "www.bing.com":
            return _Response(_feed())
        [phrase] = parse_qs(urlparse(url).query)["q"]
        relevant = phrase in ("RummerLab", "Physioshark")
        return _Response(item("Work by Physioshark" if relevant else "Coral news"))

    monkeypatch.setattr(rss.requests, "get", get)
    monkeypatch.setattr(rss.time, "sleep", lambda _: None)
    monkeypatch.setattr(digest, "_fetch_all", rss.fetch_rss_articles)

    fresh = unseen_articles(digest.collect_articles(), set())

    assert [(a.url, a.snippet) for a in fresh] == [("https://example.com/a", "Work by Physioshark")]
