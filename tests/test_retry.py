"""Brief source failures are retried, within limits. Time is faked throughout."""

import logging
import signal
from email.utils import formatdate

import pytest
import requests

from src import digest
from src.sources import _retry, rss
from src.sources._http import fetch_json

SECRET = "s3cret-api-key"
URL = f"https://api.example.com/search?api-key={SECRET}"
FEED = b'<rss version="2.0"><channel><title>t</title></channel></rss>'


class Clock:
    """Stands in for time: sleeping and slow requests only move the clock."""

    def __init__(self):
        self.now = 1000.0
        self.slept = 0.0

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        self.slept += seconds


@pytest.fixture
def clock(monkeypatch):
    fake = Clock()
    monkeypatch.setattr(_retry, "_clock", fake.time)
    monkeypatch.setattr(_retry, "_sleep", fake.sleep)
    return fake


def response(status=200, body="{}", **headers):
    result = requests.Response()
    result.status_code = status
    result.url = URL
    result.encoding = "utf-8"
    result._content = body.encode()
    result.headers.update(headers)
    return result


def serve(monkeypatch, *outcomes, clock=None, takes=0):
    """Answer each request with the next outcome, repeating the last one."""
    calls = []

    def get(url, **kwargs):
        calls.append(kwargs["timeout"])
        if clock:
            clock.now += min(takes, kwargs["timeout"])
        outcome = outcomes[min(len(calls), len(outcomes)) - 1]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(requests, "get", get)
    return calls


def fetch(name="Example"):
    return fetch_json(name, "https://api.example.com/search", params={"api-key": SECRET})


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_transient_status_is_retried(monkeypatch, clock, status):
    calls = serve(monkeypatch, response(status), response(body='{"a": 1}'))

    assert fetch() == {"a": 1}
    assert len(calls) == 2
    assert clock.slept > 0


@pytest.mark.parametrize(
    "error", [requests.ConnectionError, requests.ConnectTimeout, requests.ReadTimeout]
)
def test_connection_trouble_is_retried(monkeypatch, clock, error):
    calls = serve(monkeypatch, error(URL), response(body='{"a": 1}'))

    assert fetch() == {"a": 1}
    assert len(calls) == 2


@pytest.mark.parametrize("status", [400, 401, 403, 404, 426, 501])
def test_other_statuses_are_not_retried(monkeypatch, clock, status):
    calls = serve(monkeypatch, response(status))

    assert fetch() is None
    assert len(calls) == 1
    assert clock.slept == 0


def test_bad_request_setup_is_not_retried(monkeypatch, clock):
    calls = serve(monkeypatch, requests.exceptions.InvalidHeader(URL))

    assert fetch() is None
    assert len(calls) == 1


def test_gives_up_after_two_retries_without_logging_the_key(monkeypatch, clock, caplog):
    calls = serve(monkeypatch, requests.ConnectionError(URL))

    with caplog.at_level(logging.INFO):
        assert fetch() is None

    assert len(calls) == 3
    assert "Example" in caplog.text
    assert SECRET not in caplog.text


def test_status_failure_after_retries_logs_the_status(monkeypatch, clock, caplog):
    serve(monkeypatch, response(503))

    assert fetch() is None
    assert "503" in caplog.text
    assert SECRET not in caplog.text


@pytest.mark.parametrize("name", ["Guardian API", "NewsAPI"])
def test_quota_apis_do_not_retry_429_but_do_retry_outages(monkeypatch, clock, name):
    calls = serve(monkeypatch, response(429))
    assert fetch(name) is None
    assert len(calls) == 1

    calls = serve(monkeypatch, response(503), response())
    assert fetch(name) == {}
    assert len(calls) == 2


def test_retry_after_seconds_is_respected(monkeypatch, clock):
    serve(monkeypatch, response(429, **{"Retry-After": "20"}), response())

    assert fetch() == {}
    assert clock.slept == 20


def test_retry_after_date_is_respected(monkeypatch, clock):
    monkeypatch.setattr(_retry, "_now", lambda: 1_700_000_000.0)
    later = formatdate(1_700_000_025.0, usegmt=True)
    serve(monkeypatch, response(503, **{"Retry-After": later}), response())

    assert fetch() == {}
    assert clock.slept == 25


@pytest.mark.parametrize("value", ["31", "86400", "Fri, 01 Jan 2100 00:00:00 GMT"])
def test_long_retry_after_gives_up_at_once(monkeypatch, clock, value):
    calls = serve(monkeypatch, response(429, **{"Retry-After": value}))

    assert fetch() is None
    assert len(calls) == 1
    assert clock.slept == 0


@pytest.mark.parametrize("value", ["soon", "-5", "1.5"])
def test_unreadable_retry_after_uses_the_backoff(monkeypatch, clock, value):
    serve(monkeypatch, response(429, **{"Retry-After": value}), response())

    assert fetch() == {}
    assert clock.slept == _retry.BACKOFF_SECONDS[0]


@pytest.mark.parametrize("headers", [{}, {"Retry-After": "1"}])
def test_gdelt_waits_longer_than_its_rate_limit(monkeypatch, clock, headers):
    waits = []
    serve(monkeypatch, response(429, **headers))
    total = [0.0]
    original = requests.get

    def get(url, **kwargs):
        waits.append(clock.slept - total[0])
        total[0] = clock.slept
        return original(url, **kwargs)

    monkeypatch.setattr(requests, "get", get)

    assert fetch("GDELT") is None
    assert len(waits) == 3
    assert all(wait > 5 for wait in waits[1:])


def test_slow_failures_are_bounded_per_request(monkeypatch, clock):
    serve(monkeypatch, requests.ReadTimeout(), clock=clock, takes=45)
    started = clock.now

    fetch_json("Example", URL, params={}, timeout=45)

    assert clock.now - started <= 45 + _retry.REQUEST_BUDGET_SECONDS


def test_a_whole_run_with_every_source_down_is_bounded(monkeypatch, clock):
    calls = serve(monkeypatch, requests.ConnectTimeout(), clock=clock, takes=30)
    started = clock.now

    for index in range(12):
        fetch(f"Source {index}")

    added = clock.now - started - 12 * 30
    assert 0 < added <= _retry.RUN_BUDGET_SECONDS
    assert len(calls) < 36


def test_each_digest_run_gets_a_fresh_budget(monkeypatch, clock):
    calls = serve(monkeypatch, response(503, **{"Retry-After": "30"}))
    for index in range(12):
        fetch(f"Source {index}")
    calls.clear()
    fetch()
    assert len(calls) == 1

    monkeypatch.setattr(digest, "_fetch_all", lambda: [fetch()] and [])
    calls.clear()
    digest.collect_articles()

    assert len(calls) > 1


def test_rss_feed_is_retried(monkeypatch, clock):
    calls = serve(monkeypatch, response(503), response(body=FEED.decode()))

    assert rss.fetch_feed("Google News AU", "https://example.com/rss") == []
    assert len(calls) == 2


def test_rss_404_is_not_retried(monkeypatch, clock):
    calls = serve(monkeypatch, response(404))

    assert rss.fetch_feed("Google News AU", "https://example.com/rss") == []
    assert len(calls) == 1


def test_no_retries_once_stopping(monkeypatch, clock):
    calls = serve(monkeypatch, response(503))
    _retry.stop_retrying()

    assert fetch() is None
    assert len(calls) == 1
    assert clock.slept == 0


def test_sigterm_during_a_wait_ends_it_within_a_second(monkeypatch, clock):
    calls = serve(monkeypatch, response(503, **{"Retry-After": "30"}))
    monkeypatch.setattr(digest, "RUN_ON_START", True)
    monkeypatch.setattr(digest, "run_once", lambda: fetch())

    def sleep(seconds):
        clock.sleep(seconds)
        signal.raise_signal(signal.SIGTERM)

    monkeypatch.setattr(_retry, "_sleep", sleep)
    # The scheduler must stop here, not go on to sleep until tomorrow.
    monkeypatch.setattr(digest.time, "sleep", lambda _: pytest.fail("did not stop"))
    previous = signal.getsignal(signal.SIGTERM)
    try:
        assert digest.run_schedule() == 0
    finally:
        signal.signal(signal.SIGTERM, previous)

    assert clock.slept <= 1
    assert len(calls) == 1
