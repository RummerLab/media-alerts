import json
from unittest.mock import patch

import pytest
import requests

from src.config import QUERY
from src.sources.newsapi import fetch_newsapi_articles

SECRET = "newsapi-secret-key"


def make_response(body: object, status: int = 200) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    # What requests would put in an HTTPError message if the key were in the query.
    response.url = f"https://newsapi.org/v2/everything?apiKey={SECRET}"
    response.encoding = "utf-8"
    response._content = json.dumps(body).encode()
    return response


@pytest.fixture(autouse=True)
def api_key(monkeypatch):
    monkeypatch.setattr("src.sources.newsapi.NEWS_API_ORG_KEY", SECRET)


@patch("requests.get")
def test_newsapi_searches_everything(mock_get):
    mock_get.return_value = make_response(
        {
            "status": "ok",
            "articles": [
                {
                    "title": "Jodie Rummer on reef sharks",
                    "url": "https://example.com/story",
                    "description": "Lab research",
                    "publishedAt": "2026-08-12T01:00:00Z",
                    "source": {"name": "Example News"},
                }
            ],
        }
    )

    (article,) = fetch_newsapi_articles()

    assert article.title == "Jodie Rummer on reef sharks"
    assert article.url == "https://example.com/story"
    assert article.source == "Example News"
    assert article.snippet == "Lab research"
    assert article.published == "2026-08-12T01:00:00Z"
    assert article.feed == "NewsAPI"
    assert mock_get.call_args.args[0] == "https://newsapi.org/v2/everything"
    params = mock_get.call_args.kwargs["params"]
    assert "from" not in params
    assert params["pageSize"] == 100
    # Only /v2/everything documents quoted phrases and OR.
    assert params["q"] == QUERY
    assert SECRET not in params.values()
    assert mock_get.call_args.kwargs["headers"]["X-Api-Key"] == SECRET


@patch("requests.get")
def test_newsapi_skips_without_key(mock_get, monkeypatch):
    monkeypatch.setattr("src.sources.newsapi.NEWS_API_ORG_KEY", "")

    assert fetch_newsapi_articles() == []
    mock_get.assert_not_called()


@pytest.mark.parametrize(
    "payload",
    [
        [],
        None,
        {"articles": None},
        {"articles": {"url": "x"}},
        {"articles": [None]},
        {"articles": [1, "x", [], {"url": 5}, {"url": None}, {"url": "http://[bad"}]},
    ],
)
@patch("requests.get")
def test_bad_payloads_return_empty(mock_get, payload):
    mock_get.return_value = make_response(payload)
    assert fetch_newsapi_articles() == []


@patch("requests.get")
def test_wrong_field_types_fall_back(mock_get):
    mock_get.return_value = make_response(
        {
            "articles": [
                None,
                {
                    "url": "https://example.com/a",
                    "title": 7,
                    "description": ["x"],
                    "publishedAt": 2026,
                    "source": "nope",
                },
                {"url": "https://example.com/b", "source": {"name": 3}},
            ]
        }
    )

    articles = fetch_newsapi_articles()

    assert [(a.title, a.snippet, a.published, a.source) for a in articles] == [
        ("Untitled", "", "", "NewsAPI")
    ] * 2


@pytest.mark.parametrize("failure", ["http", "connection"])
@patch("requests.get")
def test_key_never_logged(mock_get, failure, caplog):
    if failure == "http":
        mock_get.return_value = make_response({}, status=426)
    else:
        mock_get.side_effect = requests.ConnectionError(f"?apiKey={SECRET}")

    assert fetch_newsapi_articles() == []
    assert "NewsAPI" in caplog.text
    assert SECRET not in caplog.text
