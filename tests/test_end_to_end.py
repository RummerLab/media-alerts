"""A whole digest run with fake sources and fake SMTP, plus checks on the test guards."""

import smtplib
import socket
from datetime import UTC, datetime, timedelta
from email import message_from_bytes, message_from_string, policy
from pathlib import Path

import pytest

from src import config, digest, emailer, state
from src.models import Article

EXPECTED_URLS = [
    "https://example.com/reef-sharks",
    # Ends in "rummerlab.com" but is not the lab's own site.
    "https://notrummerlab.com/story",
    "https://example.org/physioshark",
    "https://example.net/athletes",
]
DROPPED_URLS = [
    "https://www.rummerlab.com/media",
    "https://example.com/weather",
    "https://example.com/old-news",
]


def _fake_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime.now(UTC)

    def article(title: str, url: str, age_days: int = 0) -> Article:
        published = (now - timedelta(days=age_days)).isoformat()
        return Article(title=title, url=url, source="Example News", published=published)

    sources = {
        "fetch_rss_articles": [
            article("Jodie Rummer on reef sharks", EXPECTED_URLS[0]),
            article("RummerLab lookalike", EXPECTED_URLS[1]),
            article("RummerLab media page", DROPPED_URLS[0]),
            article("Townsville weather", DROPPED_URLS[1]),
            article("Jodie Rummer last month", DROPPED_URLS[2], age_days=30),
        ],
        "fetch_gdelt_articles": [
            article("Sharks, syndicated", f"{EXPECTED_URLS[0]}?utm_source=gdelt"),
        ],
        "fetch_guardian_articles": [article("Physioshark in the field", EXPECTED_URLS[2])],
        "fetch_newsapi_articles": [article("Athletes of the Reef", EXPECTED_URLS[3])],
    }
    for name, articles in sources.items():
        monkeypatch.setattr(digest, name, lambda articles=articles: list(articles))


@pytest.fixture
def outbox(monkeypatch: pytest.MonkeyPatch) -> list:
    sent: list = []

    class FakeSMTP:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self, **kwargs):
            pass

        def login(self, *args, **kwargs):
            pass

        def sendmail(self, from_addr, to_addrs, message, *args, **kwargs):
            parse = message_from_bytes if isinstance(message, bytes) else message_from_string
            sent.append(parse(message, policy=policy.default))
            return {}

        def send_message(self, message, *args, **kwargs):
            sent.append(message_from_bytes(message.as_bytes(), policy=policy.default))
            return {}

        def quit(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    settings = {
        "SMTP_USER": "sender@example.com",
        "SMTP_PASSWORD": "not-a-real-password",
        "MAIL_FROM": "sender@example.com",
        "MAIL_TO": ["reader@example.com"],
        "MAIL_CC": [],
    }
    for module in (config, emailer):
        for name, value in settings.items():
            monkeypatch.setattr(module, name, value, raising=False)
    return sent


def test_first_run_sends_and_second_run_is_quiet(monkeypatch, outbox, tmp_path):
    _fake_sources(monkeypatch)
    seen_path = Path(state.SEEN_PATH)
    assert seen_path.is_relative_to(tmp_path)

    assert digest.main(["--once"]) == 0

    assert len(outbox) == 1
    body = outbox[0].get_body(preferencelist=("plain",)).get_content()
    for url in EXPECTED_URLS:
        assert body.count(url) == 1
    for url in DROPPED_URLS:
        assert url not in body
    assert "utm_source" not in body
    saved = seen_path.read_text(encoding="utf-8")
    for url in EXPECTED_URLS:
        assert url in saved

    assert digest.main(["--once"]) == 0

    assert len(outbox) == 1
    assert seen_path.exists()


def test_dry_run_sends_and_writes_nothing(monkeypatch, outbox, tmp_path, capsys):
    _fake_sources(monkeypatch)

    assert digest.main(["--dry-run"]) == 0

    printed = capsys.readouterr().out
    assert f"{len(EXPECTED_URLS)} new item(s)" in printed
    for url in EXPECTED_URLS:
        assert url in printed
    assert outbox == []
    assert not Path(state.SEEN_PATH).exists()
    assert list(tmp_path.rglob("*")) == []


def test_real_network_and_email_are_blocked():
    with pytest.raises(RuntimeError, match="network access is blocked"):
        socket.create_connection(("example.com", 443), timeout=1)
    with socket.socket() as raw, pytest.raises(RuntimeError, match="network access is blocked"):
        raw.connect(("192.0.2.1", 443))
    for smtp_class in (smtplib.SMTP, smtplib.SMTP_SSL):
        with pytest.raises(RuntimeError, match="SMTP is blocked"):
            smtp_class("smtp.example.com", 587, timeout=1)


def test_settings_ignore_the_developer_environment():
    assert config.SMTP_PASSWORD == ""
    assert config.GUARDIAN_API_KEY == ""
    assert config.NEWS_API_ORG_KEY == ""
