import logging
from unittest.mock import patch

import pytest
import requests

from src.sources._http import fetch_json

SECRET = "s3cret-api-key"


def make_response(body: str, status: int = 200) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response.url = f"https://api.example.com/search?api-key={SECRET}"
    response.encoding = "utf-8"
    response._content = body.encode()
    return response


def fetch(**kwargs):
    return fetch_json(
        "Example", "https://api.example.com/search", params={"api-key": SECRET}, **kwargs
    )


@patch("requests.get")
def test_returns_dict_and_sends_user_agent_and_timeout(mock_get):
    mock_get.return_value = make_response('{"a": 1}')

    assert fetch(headers={"X-Api-Key": SECRET}, timeout=12) == {"a": 1}

    headers = mock_get.call_args.kwargs["headers"]
    assert headers["User-Agent"].startswith("RummerLabMediaAlerts")
    assert headers["X-Api-Key"] == SECRET
    assert mock_get.call_args.kwargs["timeout"] == 12


@patch("requests.get")
def test_empty_body_is_an_empty_result(mock_get):
    mock_get.return_value = make_response("  \n")
    assert fetch() == {}


@patch("requests.get")
def test_http_error_logs_status_only(mock_get, caplog):
    mock_get.return_value = make_response("denied", status=401)

    assert fetch() is None
    assert "Example" in caplog.text
    assert "401" in caplog.text
    assert SECRET not in caplog.text


@pytest.mark.parametrize(
    "error",
    [requests.ConnectionError, requests.Timeout, requests.exceptions.InvalidHeader, UnicodeError],
)
@patch("requests.get")
def test_request_error_logs_class_only(mock_get, error, caplog):
    mock_get.side_effect = error(f"failed for /search?api-key={SECRET}")

    assert fetch() is None
    assert error.__name__ in caplog.text
    assert SECRET not in caplog.text


@pytest.mark.parametrize("body", ["[]", "null", '"text"', "3"])
@patch("requests.get")
def test_non_object_json_returns_none(mock_get, body, caplog):
    mock_get.return_value = make_response(body)

    assert fetch() is None
    assert "Example" in caplog.text


@patch("requests.get")
def test_non_json_body_is_not_logged_by_default(mock_get, caplog):
    mock_get.return_value = make_response(f"bad key {SECRET}")

    assert fetch() is None
    assert "JSONDecodeError" in caplog.text
    assert SECRET not in caplog.text


@patch("requests.get")
def test_non_json_excerpt_is_short_and_single_line(mock_get, caplog):
    mock_get.return_value = make_response("Queries must be\nwrapped." + " x" * 500)

    with caplog.at_level(logging.WARNING):
        assert fetch(log_body=True) is None

    message = caplog.records[-1].getMessage()
    assert "Queries must be wrapped." in message
    assert "\n" not in message
    assert len(message) < 300
