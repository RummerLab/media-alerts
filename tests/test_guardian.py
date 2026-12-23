import json
from unittest.mock import patch

import pytest
import requests

from src.sources.guardian import fetch_guardian_articles

SECRET = "guardian-secret-key"


def make_response(body: object, status: int = 200) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response.url = f"https://content.guardianapis.com/search?api-key={SECRET}"
    response.encoding = "utf-8"
    response._content = json.dumps(body).encode()
    return response


@pytest.fixture(autouse=True)
def api_key(monkeypatch):
    monkeypatch.setattr("src.sources.guardian.GUARDIAN_API_KEY", SECRET)


@patch("requests.get")
def test_maps_fields(mock_get):
    mock_get.return_value = make_response(
        {
            "response": {
                "results": [
                    {
                        "webTitle": "Fallback title",
                        "webUrl": "https://www.theguardian.com/a?utm_source=x",
                        "webPublicationDate": "2026-08-12T01:00:00Z",
                        "fields": {
                            "headline": "Baby sharks",
                            "trailText": "<p><strong>Rummer</strong>&#x27;s lab &amp; sharks</p><br>in <em>warm</em>&nbsp;water",
                        },
                    },
                    {"webTitle": "No fields", "webUrl": "https://www.theguardian.com/b"},
                ]
            }
        }
    )

    first, second = fetch_guardian_articles()

    assert first.title == "Baby sharks"
    assert first.url == "https://www.theguardian.com/a"
    assert first.source == "The Guardian"
    assert first.snippet == "Rummer's lab & sharks in warm water"
    assert first.published == "2026-08-12T01:00:00Z"
    assert first.feed == "Guardian API"
    assert (second.title, second.snippet, second.published) == ("No fields", "", "")
    params = mock_get.call_args.kwargs["params"]
    assert params["api-key"] == SECRET
    assert params["show-fields"] == "headline,trailText"


@patch("requests.get")
def test_skips_without_key(mock_get, monkeypatch):
    monkeypatch.setattr("src.sources.guardian.GUARDIAN_API_KEY", "")

    assert fetch_guardian_articles() == []
    mock_get.assert_not_called()


@pytest.mark.parametrize(
    "payload",
    [
        [],
        None,
        {"response": None},
        {"response": []},
        {"response": {"results": None}},
        {"response": {"results": "nope"}},
        {"response": {"results": [None, 1, "x", [], {"webUrl": 5}, {"webUrl": "http://[bad"}]}},
    ],
)
@patch("requests.get")
def test_bad_payloads_return_empty(mock_get, payload):
    mock_get.return_value = make_response(payload)
    assert fetch_guardian_articles() == []


@patch("requests.get")
def test_wrong_field_types_fall_back(mock_get):
    mock_get.return_value = make_response(
        {
            "response": {
                "results": [
                    {
                        "webUrl": "https://www.theguardian.com/a",
                        "webTitle": 7,
                        "webPublicationDate": 2026,
                        "fields": {"headline": ["x"], "trailText": {"a": 1}},
                    },
                    {"webUrl": "https://www.theguardian.com/b", "fields": "nope"},
                ]
            }
        }
    )

    articles = fetch_guardian_articles()

    assert [(a.title, a.snippet, a.published) for a in articles] == [("Untitled", "", "")] * 2


@pytest.mark.parametrize("failure", ["http", "connection"])
@patch("requests.get")
def test_key_never_logged(mock_get, failure, caplog):
    if failure == "http":
        mock_get.return_value = make_response({}, status=403)
    else:
        mock_get.side_effect = requests.ConnectionError(f"/search?api-key={SECRET}")

    assert fetch_guardian_articles() == []
    assert "Guardian" in caplog.text
    assert SECRET not in caplog.text


@patch("requests.get")
def test_snippet_separates_words_at_block_tags(mock_get):
    item = {"webUrl": "https://www.theguardian.com/a", "fields": {"trailText": "a<p>b</p>c"}}
    mock_get.return_value = make_response({"response": {"results": [item]}})

    [article] = fetch_guardian_articles()

    assert article.snippet == "a b c"
