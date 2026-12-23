import json
from unittest.mock import MagicMock, patch

import pytest
import requests

from src.config import QUERY
from src.sources.gdelt import _normalize_seendate, _timespan, fetch_gdelt_articles


def test_timespan_maps_lookback_days() -> None:
    assert _timespan(7) == "7d"
    assert _timespan(0) == "1d"
    assert _timespan(120) == "90d"


def test_normalize_seendate() -> None:
    assert _normalize_seendate("20250303T105029Z") == "2025-03-03T10:50:29+00:00"
    assert _normalize_seendate("") == ""
    assert _normalize_seendate("not-a-date") == "not-a-date"


@patch("requests.get")
def test_gdelt_fetches_artlist(mock_get: MagicMock) -> None:
    mock_get.return_value = MagicMock(
        **{
            "text": '{"articles":[]}',
            "raise_for_status.return_value": None,
            "json.return_value": {
                "articles": [
                    {
                        "title": "Jodie Rummer: For the love of sharks",
                        "url": "https://oceanographicmagazine.com/features/jodie-rummer/",
                        "domain": "oceanographicmagazine.com",
                        "seendate": "20250303T105029Z",
                    }
                ]
            },
        }
    )

    articles = fetch_gdelt_articles()

    assert len(articles) == 1
    assert articles[0].feed == "GDELT"
    assert articles[0].source == "oceanographicmagazine.com"
    assert articles[0].published == "2025-03-03T10:50:29+00:00"
    assert mock_get.call_args.args[0] == "https://api.gdeltproject.org/api/v2/doc/doc"
    params = mock_get.call_args.kwargs["params"]
    assert params["mode"] == "ArtList"
    assert params["format"] == "json"
    assert "apiKey" not in params
    assert params["query"] == f"({QUERY})"


@patch("requests.get")
def test_gdelt_returns_empty_on_failure(mock_get: MagicMock) -> None:
    mock_get.side_effect = requests.exceptions.ConnectionError("reset")
    assert fetch_gdelt_articles() == []


def make_response(body: str) -> requests.Response:
    response = requests.Response()
    response.status_code = 200
    response.encoding = "utf-8"
    response._content = body.encode()
    return response


@patch("requests.get")
def test_gdelt_logs_plain_text_error(mock_get: MagicMock, caplog) -> None:
    mock_get.return_value = make_response(
        "Queries containing OR'd terms must be surrounded by ().\n"
    )

    assert fetch_gdelt_articles() == []
    assert "surrounded by ()" in caplog.text
    assert any(record.levelname == "WARNING" for record in caplog.records)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        [],
        None,
        {"articles": None},
        {"articles": "nope"},
        {"articles": [None]},
        {"articles": [1, "x", [], {"url": 5}, {"url": "http://[bad"}]},
    ],
)
@patch("requests.get")
def test_gdelt_bad_payloads_return_empty(mock_get: MagicMock, payload: object) -> None:
    mock_get.return_value = make_response(json.dumps(payload))
    assert fetch_gdelt_articles() == []


@patch("requests.get")
def test_gdelt_wrong_field_types_fall_back(mock_get: MagicMock) -> None:
    item = {"url": "https://example.com/a", "title": 7, "domain": ["x"], "seendate": 2026}
    mock_get.return_value = make_response(json.dumps({"articles": [None, item]}))

    (article,) = fetch_gdelt_articles()

    assert (article.title, article.source, article.published) == ("Untitled", "GDELT", "")
