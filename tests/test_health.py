"""Failing sources are recorded and warned about; the scheduler leaves a heartbeat."""

import json
import smtplib
import time
from datetime import date, timedelta
from pathlib import Path

import pytest
import requests

from src import config, digest, emailer, health, healthcheck
from src.models import Article
from src.sources import rss
from src.sources._http import fetch_json

DAY = date(2026, 3, 1)


def item(feed):
    return Article(title="Jodie Rummer", url="https://example.org/a", source="x", feed=feed)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(health, "_outcomes", {})
    monkeypatch.setattr(health, "_found", set())


@pytest.fixture
def mails(monkeypatch):
    sent = []

    def deliver(message, sender, recipients):
        sent.append((message, recipients))
        return {}

    monkeypatch.setattr(emailer, "_deliver", deliver)
    monkeypatch.setattr(health, "SMTP_USER", "sender@example.com")
    monkeypatch.setattr(health, "SMTP_PASSWORD", "not-a-real-password")
    monkeypatch.setattr(health, "ALERT_TO", ["alerts@example.com"])
    return sent


def run(monkeypatch, day, *, found=(), **outcomes):
    """One digest run on the given day, with each named source working or not."""
    monkeypatch.setattr(health, "_today", lambda: DAY + timedelta(days=day))
    for name, ok in outcomes.items():
        health.record_outcome(name, ok)
    health.record_items([item(feed) for feed in found])
    health.finish_run()


def state():
    return json.loads(Path(config.DATA_DIR, "health.json").read_text(encoding="utf-8"))


def body(mail):
    return mail[0].get_content()


def test_records_successes_results_and_failures(monkeypatch, mails):
    run(monkeypatch, 0, found=["GDELT"], GDELT=True, NewsAPI=True)
    run(monkeypatch, 1, GDELT=False, NewsAPI=True)

    sources = state()["sources"]
    assert sources["GDELT"]["last_success"] == "2026-03-01"
    assert sources["GDELT"]["last_nonempty"] == "2026-03-01"
    assert sources["GDELT"]["failed_runs"] == 1
    assert sources["NewsAPI"]["last_success"] == "2026-03-02"
    assert sources["NewsAPI"]["last_nonempty"] is None
    assert mails == []


def test_one_warning_after_three_failed_runs_then_monthly(monkeypatch, mails):
    for day in range(2):
        run(monkeypatch, day, found=["NewsAPI"], GDELT=False, NewsAPI=True)
    assert mails == []

    for day in range(2, 32):
        run(monkeypatch, day, found=["NewsAPI"], GDELT=False, NewsAPI=True)

    assert len(mails) == 1
    message, recipients = mails[0]
    assert recipients == ["alerts@example.com"]
    assert message["To"] == "alerts@example.com"
    assert "GDELT" in body(mails[0])
    assert "NewsAPI" not in body(mails[0])

    run(monkeypatch, 32, found=["NewsAPI"], GDELT=False, NewsAPI=True)
    assert len(mails) == 2


def test_recovery_is_reported_once(monkeypatch, mails):
    for day in range(3):
        run(monkeypatch, day, found=["NewsAPI"], GDELT=False, NewsAPI=True)
    run(monkeypatch, 3, found=["NewsAPI"], GDELT=True, NewsAPI=True)
    run(monkeypatch, 4, found=["NewsAPI"], GDELT=True, NewsAPI=True)

    assert len(mails) == 2
    assert "GDELT is working again" in body(mails[1])
    assert state()["sources"]["GDELT"]["failed_runs"] == 0


def test_several_runs_on_one_day_count_once(monkeypatch, mails):
    for _ in range(5):
        run(monkeypatch, 0, GDELT=False)

    assert state()["sources"]["GDELT"]["failed_runs"] == 1
    assert mails == []


def test_a_quiet_week_for_one_source_is_normal(monkeypatch, mails):
    for day in range(30):
        run(monkeypatch, day, found=["NewsAPI"], GDELT=True, NewsAPI=True)

    assert mails == []


def test_nothing_from_any_source_for_a_week_warns_once(monkeypatch, mails):
    run(monkeypatch, 0, found=["GDELT"], GDELT=True)
    for day in range(1, 7):
        run(monkeypatch, day, GDELT=True)
    assert mails == []

    for day in range(7, 12):
        run(monkeypatch, day, GDELT=True)
    assert len(mails) == 1
    assert "7 days" in body(mails[0])

    run(monkeypatch, 12, found=["GDELT"], GDELT=True)
    assert len(mails) == 2
    assert "again" in body(mails[1])


def test_a_warning_that_could_not_be_sent_is_tried_again(monkeypatch, mails, caplog):
    working = emailer._deliver

    def refuse(*args):
        raise smtplib.SMTPRecipientsRefused({"alerts@example.com": (550, b"no")})

    monkeypatch.setattr(emailer, "_deliver", refuse)
    for day in range(3):
        run(monkeypatch, day, GDELT=False)
    assert "alerts@example.com" not in caplog.text

    monkeypatch.setattr(emailer, "_deliver", working)
    run(monkeypatch, 3, GDELT=False)
    assert len(mails) == 1


def test_no_email_if_it_could_not_be_remembered(monkeypatch, mails):
    def fail(*args):
        raise PermissionError("read-only")

    for day in range(2):
        run(monkeypatch, day, GDELT=False)
    monkeypatch.setattr(health, "_write_atomic", fail)
    run(monkeypatch, 2, GDELT=False)

    assert mails == []


@pytest.mark.parametrize("content", ["not json", "[1]", '{"sources": {"GDELT": 3}}'])
def test_damaged_record_is_started_again(monkeypatch, mails, content):
    path = Path(config.DATA_DIR, "health.json")
    path.parent.mkdir(parents=True)
    path.write_text(content, encoding="utf-8")

    run(monkeypatch, 0, GDELT=False)

    assert state()["sources"]["GDELT"]["failed_runs"] == 1


def test_dry_run_writes_and_sends_nothing(monkeypatch, mails):
    def fetch():
        health.record_outcome("GDELT", False)
        return []

    for name in ("rss", "gdelt", "guardian", "newsapi"):
        monkeypatch.setattr(digest, f"fetch_{name}_articles", fetch)

    assert digest.main(["--dry-run"]) == 0

    assert mails == []
    assert not Path(config.DATA_DIR).exists()


def test_a_broken_health_check_does_not_stop_the_digest(monkeypatch):
    sent = []
    article = item("GDELT")

    def boom():
        raise KeyError("surprise")

    monkeypatch.setattr(health, "_load", boom)
    health.record_outcome("GDELT", True)
    monkeypatch.setattr(digest, "collect_articles", lambda: [article])
    monkeypatch.setattr(digest, "send_digest", sent.append)

    assert digest.run_once(require_saved=True) == 1
    assert sent == [[article]]


def test_a_run_records_what_the_sources_did(monkeypatch, mails):
    def rss_articles():
        health.record_outcome("Google News AU", True)
        return [item("Google News AU")]

    monkeypatch.setattr(digest, "fetch_rss_articles", rss_articles)
    for name in ("gdelt", "guardian", "newsapi"):
        monkeypatch.setattr(digest, f"fetch_{name}_articles", list)
    monkeypatch.setattr(digest, "send_digest", lambda articles: None)

    digest.run_once()

    assert state()["sources"]["Google News AU"]["last_nonempty"]


class Reply:
    def __init__(self, content=b"", text="{}"):
        self.content = content
        self.text = text

    def raise_for_status(self):
        pass

    def json(self):
        return json.loads(self.text)


FEED = b'<rss version="2.0"><channel><title>t</title></channel></rss>'


@pytest.mark.parametrize(
    ("replies", "ok"),
    [
        ([Reply(FEED)], True),
        ([Reply(b"<html>are you a robot?</html>")], False),
        ([requests.ConnectionError()], False),
        # Bing has one request per phrase: it failed only if every phrase did.
        ([requests.ConnectionError(), Reply(FEED)], True),
        ([Reply(FEED), requests.ConnectionError()], True),
    ],
)
def test_feeds_report_their_outcome(monkeypatch, replies, ok):
    remaining = list(replies)

    def get(url, **kwargs):
        reply = remaining.pop(0) if remaining else replies[-1]
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(time, "sleep", lambda _: None)
    for _ in replies:
        rss.fetch_feed("Bing News", "https://example.com/rss")

    assert health._outcomes == {"Bing News": ok}


@pytest.mark.parametrize(("text", "ok"), [("{}", True), ("", True), ("oops", False)])
def test_json_apis_report_their_outcome(monkeypatch, text, ok):
    monkeypatch.setattr(requests, "get", lambda url, **kwargs: Reply(text=text))

    fetch_json("GDELT", "https://example.com/api", params={})

    assert health._outcomes == {"GDELT": ok}


def test_skipped_sources_are_not_recorded():
    digest.fetch_guardian_articles()
    digest.fetch_newsapi_articles()

    assert health._outcomes == {}


@pytest.mark.parametrize(
    ("alert_to", "expected"),
    [(None, ["a@example.com"]), ("  ", ["a@example.com"]), ("b@example.com", ["b@example.com"])],
)
def test_alerts_go_to_mail_to_without_cc_by_default(monkeypatch, alert_to, expected):
    import importlib

    monkeypatch.setenv("MAIL_TO", "a@example.com")
    monkeypatch.setenv("MAIL_CC", "cc@example.com")
    if alert_to is not None:
        monkeypatch.setenv("ALERT_TO", alert_to)
    try:
        assert importlib.reload(config).ALERT_TO == expected
    finally:
        monkeypatch.undo()
        importlib.reload(config)


def test_heartbeat_is_healthy_until_the_next_run_is_overdue(monkeypatch):
    assert healthcheck.main() == 1

    monkeypatch.setattr(healthcheck.time, "time", lambda: 1000.0)
    healthcheck.beat(3600)
    assert healthcheck.main() == 0

    monkeypatch.setattr(healthcheck.time, "time", lambda: 1000.0 + 3600 + 7200 + 1)
    assert healthcheck.main() == 1


def test_unwritable_heartbeat_does_not_stop_the_scheduler(monkeypatch):
    def fail(*args):
        raise PermissionError("read-only")

    monkeypatch.setattr(healthcheck, "_write_atomic", fail)

    healthcheck.beat(0)


def test_scheduler_beats_before_each_run_and_sleep(monkeypatch):
    class Done(BaseException):
        pass

    beats = []

    def sleep(seconds):
        raise Done

    monkeypatch.setattr(digest, "RUN_ON_START", True)
    monkeypatch.setattr(digest, "run_once", lambda: beats.append("run"))
    monkeypatch.setattr(digest, "_seconds_until_next_run", lambda: 500.0)
    monkeypatch.setattr(digest, "beat", beats.append)
    monkeypatch.setattr(digest.time, "sleep", sleep)
    previous = digest.signal.getsignal(digest.signal.SIGTERM)
    try:
        with pytest.raises(Done):
            digest.run_schedule()
    finally:
        digest.signal.signal(digest.signal.SIGTERM, previous)

    assert beats == [0, "run", 500.0]
