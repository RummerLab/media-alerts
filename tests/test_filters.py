from unittest.mock import MagicMock, patch

import pytest

from src.config import FULL_TEXT_SEARCH_FEEDS, RSS_FEEDS
from src.filters import is_own_site, is_relevant
from src.models import Article
from src.normalize import host_of
from src.sources import fetch_gdelt_articles, fetch_guardian_articles


def test_own_sites_are_excluded():
    assert is_own_site("https://rummerlab.com/media")
    assert is_own_site("https://www.physioshark.org/about")
    assert not is_own_site("https://www.theguardian.com/environment/example")


def test_relevance_requires_lab_or_name():
    hit = Article(
        title="Shark cull will not improve beach safety",
        url="https://www.abc.net.au/news/example",
        source="ABC News",
        snippet="Jodie Rummer said culling does not work.",
    )
    miss = Article(
        title="Townsville weather",
        url="https://www.abc.net.au/news/weather",
        source="ABC News",
        snippet="A fine weekend is expected.",
    )
    assert is_relevant(hit)
    assert not is_relevant(miss)


def test_trusted_conversation_feed_is_kept():
    article = Article(
        title="How fish can still be part of a more sustainable food future",
        url="https://theconversation.com/example",
        source="The Conversation",
        trusted=True,
    )
    assert is_relevant(article)


def _article(title: str = "Warmer oceans affect baby sharks", **kwargs: str) -> Article:
    fields = {"url": "https://example.com/story", "source": "Example News", **kwargs}
    return Article(title=title, **fields)


@pytest.mark.parametrize(
    "feed",
    ["Google News AU", "Google News US", "Google News UK", "GDELT", "Guardian API", "NewsAPI"],
)
def test_full_text_search_results_are_trusted_on_body_only_mentions(feed):
    assert is_relevant(_article(feed=feed))


@pytest.mark.parametrize("feed", ["Bing News", ""])
def test_other_feeds_are_still_filtered(feed):
    assert not is_relevant(_article(feed=feed))


@pytest.mark.parametrize(
    "title",
    [
        "Jodie Rummer on sharks",
        "JODIE  RUMMER on sharks",
        "Jodie\u00a0Rummer on sharks",
        "Jodie L Rummer on sharks",
        "Jodie L. Rummer on sharks",
        "Dr Rummer said",
        "Dr. Rummer said",
        "Dr.Rummer said",
        "Prof Rummer said",
        "Prof. Rummer said",
        "Professor Rummer's team",
        "Research from the Rummer Lab.",
        "Thanks @physiologyfish",
        "Fieldwork #physioshark",
        "#PhysiosharkProject update",
        "Follow @rummerlab_jcu",
        "See rummerlab.com",
        "Athletes of the\nReef",
    ],
)
def test_accepted_names(title):
    assert is_relevant(_article(title, feed="Bing News"))


@pytest.mark.parametrize(
    "title",
    [
        "Dr Rummerfield opens clinic",
        "Professor Rummerson retires",
        "A drummer laboratory",
        "Drummer lab opens",
        "Jodie Rummery wins",
        "Rummer glasses for sale",
    ],
)
def test_rejected_names(title):
    assert not is_relevant(_article(title, feed="Bing News"))


def test_url_containing_rummerlab_is_accepted():
    article = _article(url="https://x.com/RummerLabJCU/status/1", feed="Bing News")
    assert is_relevant(article)


@pytest.mark.parametrize(
    ("url", "own"),
    [
        ("https://jodierummer.com/talks", True),
        ("https://www.jodierummer.com/", True),
        ("https://blog.rummerlab.com/post", True),
        ("https://notrummerlab.com/post", False),
        ("https://rummerlab.com.example.org/post", False),
    ],
)
def test_own_site_lookalike_hosts(url, own):
    assert is_own_site(url) is own


def test_full_text_rss_feed_names_match_configured_feeds():
    google = {feed["name"] for feed in RSS_FEEDS if host_of(str(feed["url"])) == "news.google.com"}
    assert google == {name for name in FULL_TEXT_SEARCH_FEEDS if name.startswith("Google News")}


@patch("src.sources.guardian.GUARDIAN_API_KEY", "test-key")
@patch("requests.get")
def test_full_text_api_feed_names_match_sources(mock_get):
    mock_get.return_value = MagicMock(
        text="{}",
        **{
            "json.return_value": {
                "articles": [{"url": "https://example.com/a"}],
                "response": {"results": [{"webUrl": "https://example.com/b"}]},
            }
        },
    )

    articles = [*fetch_gdelt_articles(), *fetch_guardian_articles()]

    assert [article.feed for article in articles] == ["GDELT", "Guardian API"]
    assert {article.feed for article in articles} <= FULL_TEXT_SEARCH_FEEDS
