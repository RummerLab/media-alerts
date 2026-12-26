import json
from datetime import UTC, datetime
from unittest.mock import patch

import pytest
import requests

from src import health
from src.filters import is_relevant
from src.models import Article
from src.sources import newsapi_ai
from src.sources.newsapi_ai import fetch_newsapi_ai_articles

SECRET = "newsapi-ai-secret-key"


def make_response(body: object, status: int = 200) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response.url = f"https://eventregistry.org/api/v1/article/getArticles?apiKey={SECRET}"
    response.encoding = "utf-8"
    response._content = json.dumps(body).encode()
    return response


def results(*items: object) -> dict:
    return {"articles": {"totalResults": len(items), "page": 1, "pages": 1, "results": [*items]}}


class FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 6, 15, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    monkeypatch.setattr(newsapi_ai, "NEWSAPI_AI_KEY", SECRET)
    monkeypatch.setattr(newsapi_ai, "LOOKBACK_DAYS", 7)
    monkeypatch.setattr(newsapi_ai, "datetime", FrozenDatetime)


@patch("requests.get")
def test_sends_one_request_with_the_documented_parameters(mock_get):
    mock_get.return_value = make_response(results())

    fetch_newsapi_ai_articles()

    mock_get.assert_called_once()
    assert mock_get.call_args.args == ("https://eventregistry.org/api/v1/article/getArticles",)
    assert mock_get.call_args.kwargs["params"] == {
        "keyword": [
            "Jodie Rummer",
            "Jodie L. Rummer",
            "RummerLab",
            "Rummer Lab",
            "Physioshark",
            "Athletes of the Reef",
        ],
        "keywordOper": "or",
        "keywordSearchMode": "phrase",
        "dateStart": "2026-06-08",
        "isDuplicateFilter": "skipDuplicates",
        "articlesSortBy": "date",
        "articlesCount": 100,
        "articleBodyLen": 300,
    }
    assert mock_get.call_args.kwargs["headers"]["X-Api-Key"] == SECRET


@patch("requests.get")
def test_long_lookback_stays_within_the_last_30_days(mock_get, monkeypatch):
    # Older searches cost archive tokens and the free plan cannot make them.
    monkeypatch.setattr(newsapi_ai, "LOOKBACK_DAYS", 90)
    mock_get.return_value = make_response(results())

    fetch_newsapi_ai_articles()

    assert mock_get.call_args.kwargs["params"]["dateStart"] == "2026-05-16"


@patch("requests.get")
def test_maps_fields(mock_get):
    mock_get.return_value = make_response(
        results(
            {
                "url": "https://example.com/story?utm_source=x",
                "title": "Warmer oceans affect baby sharks",
                "body": "Researchers\n\nsay " + "x" * 500,
                "dateTime": "2026-06-14T05:00:00Z",
                "dateTimePub": "2026-06-14T01:00:00Z",
                "source": {"uri": "example.com", "title": "Example News"},
            }
        )
    )

    (article,) = fetch_newsapi_ai_articles()

    assert article.title == "Warmer oceans affect baby sharks"
    assert article.url == "https://example.com/story"
    assert article.source == "Example News"
    assert article.published == "2026-06-14T01:00:00Z"
    assert article.snippet.startswith("Researchers say x")
    assert len(article.snippet) == 300
    assert article.feed == "NewsAPI.ai"
    # The lab is often named only in the body, which the API searches and we never keep.
    assert is_relevant(article)


@patch("requests.get")
def test_missing_and_wrong_fields_fall_back(mock_get):
    mock_get.return_value = make_response(
        results(
            {"url": "https://example.com/a"},
            {
                "url": "https://example.com/b",
                "title": 7,
                "body": ["x"],
                "dateTime": "2026-06-14T05:00:00Z",
                "dateTimePub": None,
                "source": {"uri": "example.org"},
            },
            {"url": "https://example.com/c", "source": "nope"},
        )
    )

    articles = fetch_newsapi_ai_articles()

    assert [(a.title, a.source, a.snippet, a.published) for a in articles] == [
        ("Untitled", "NewsAPI.ai", "", ""),
        ("Untitled", "example.org", "", "2026-06-14T05:00:00Z"),
        ("Untitled", "NewsAPI.ai", "", ""),
    ]


@pytest.mark.parametrize(
    "url", ["ftp://example.com/a", "javascript:alert(1)", "/relative", "http://[bad", 5, "", None]
)
@patch("requests.get")
def test_non_web_links_are_dropped(mock_get, url):
    mock_get.return_value = make_response(results({"url": url, "title": "Physioshark"}))
    assert fetch_newsapi_ai_articles() == []


@pytest.mark.parametrize(
    "payload",
    [
        [],
        None,
        {},
        {"articles": None},
        {"articles": []},
        {"articles": {"results": "nope"}},
        {"articles": {"results": [None, 1, "x", []]}},
    ],
)
@patch("requests.get")
def test_bad_payloads_return_empty(mock_get, payload):
    mock_get.return_value = make_response(payload)
    assert fetch_newsapi_ai_articles() == []


@patch("requests.get")
def test_error_object_with_http_200_counts_as_a_failure(mock_get, monkeypatch, caplog):
    monkeypatch.setattr(health, "_outcomes", {})
    mock_get.return_value = make_response({"error": f"Unrecognized key {SECRET}"})

    assert fetch_newsapi_ai_articles() == []
    assert health._outcomes == {"NewsAPI.ai": False}
    assert "NewsAPI.ai failed" in caplog.text
    assert SECRET not in caplog.text


@pytest.mark.parametrize("failure", [401, 403, 429, "connection"])
@patch("requests.get")
def test_key_never_logged(mock_get, failure, caplog):
    if failure == "connection":
        mock_get.side_effect = requests.ConnectionError(f"?apiKey={SECRET}")
    else:
        mock_get.return_value = make_response({"error": SECRET}, status=failure)

    assert fetch_newsapi_ai_articles() == []
    assert "NewsAPI.ai failed" in caplog.text
    assert SECRET not in caplog.text


@patch("requests.get")
def test_no_key_means_no_request(mock_get, monkeypatch):
    monkeypatch.setattr(newsapi_ai, "NEWSAPI_AI_KEY", "")

    assert fetch_newsapi_ai_articles() == []
    mock_get.assert_not_called()


def test_digest_collects_from_this_source(monkeypatch):
    from src import digest

    for name in ("rss", "gdelt", "guardian", "newsapi"):
        monkeypatch.setattr(digest, f"fetch_{name}_articles", lambda: [])
    article = Article(title="t", url="https://example.com/a", source="s", feed="NewsAPI.ai")
    monkeypatch.setattr(digest, "fetch_newsapi_ai_articles", lambda: [article])

    assert digest._fetch_all() == [article]
