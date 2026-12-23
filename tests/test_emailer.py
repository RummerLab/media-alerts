import smtplib
import ssl

import pytest

from src import emailer
from src.models import Article


class FakeSMTP:
    """Records calls; `errors` maps a method name to the exception it raises."""

    def __init__(self):
        self.calls = []
        self.errors = {}
        self.refused = {}
        self.context = None
        self.sent = None

    def _record(self, name):
        self.calls.append(name)
        if name in self.errors:
            raise self.errors[name]

    def plain(self, host, port, timeout=None):
        self._record("SMTP")
        return self

    def implicit_tls(self, host, port, timeout=None, context=None):
        self.context = context
        self._record("SMTP_SSL")
        return self

    def starttls(self, context=None):
        self.context = context
        self._record("starttls")

    def login(self, user, password):
        self._record("login")

    def send_message(self, message, from_addr=None, to_addrs=None):
        self._record("send_message")
        message.as_bytes()
        self.sent = (message, from_addr, to_addrs)
        return self.refused

    def quit(self):
        self._record("quit")

    def close(self):
        self._record("close")


@pytest.fixture
def smtp(monkeypatch):
    fake = FakeSMTP()
    monkeypatch.setattr(emailer.smtplib, "SMTP", fake.plain)
    monkeypatch.setattr(emailer.smtplib, "SMTP_SSL", fake.implicit_tls)
    settings = {
        "SMTP_HOST": "smtp.example.org",
        "SMTP_PORT": 587,
        "SMTP_USER": "sender@example.org",
        "SMTP_PASSWORD": "not-a-real-password",
        "MAIL_FROM": "sender@example.org",
        "MAIL_TO": ["to@example.org"],
        "MAIL_CC": ["cc@example.org"],
    }
    for name, value in settings.items():
        monkeypatch.setattr(emailer, name, value)
    return fake


def _article(title="Reef sharks", url="https://example.org/a?x=1&y=2", **fields):
    return Article(title=title, url=url, source="Test", feed="Feed", **fields)


def _part(message, subtype):
    return message.get_body((subtype,)).get_content()


def _assert_verifying(context):
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname


def test_starttls_verifies_certificate_before_login(smtp):
    emailer.send_digest([_article()])

    assert smtp.calls == ["SMTP", "starttls", "login", "send_message", "quit", "close"]
    _assert_verifying(smtp.context)


def test_port_465_uses_implicit_tls(smtp, monkeypatch):
    monkeypatch.setattr(emailer, "SMTP_PORT", 465)

    emailer.send_digest([_article()])

    assert smtp.calls == ["SMTP_SSL", "login", "send_message", "quit", "close"]
    _assert_verifying(smtp.context)


def test_headers_and_envelope(smtp):
    emailer.send_digest([_article()])

    message, from_addr, to_addrs = smtp.sent
    assert from_addr == "sender@example.org"
    assert to_addrs == ["to@example.org", "cc@example.org"]
    assert message["To"] == "to@example.org"
    assert message["Cc"] == "cc@example.org"
    assert message["Date"].datetime.tzinfo is not None
    assert message["Message-ID"].endswith("@example.org>")


@pytest.mark.parametrize(("count", "wording"), [(1, "1 new result ("), (2, "2 new results (")])
def test_subject_singular_and_plural(smtp, count, wording):
    emailer.send_digest([_article()] * count)

    assert smtp.sent[0]["Subject"].startswith(f"RummerLab media digest — {wording}")


def test_both_parts_and_escaping(smtp):
    emailer.send_digest([_article(title="<b>Sharks</b>", snippet="A & B")])

    message = smtp.sent[0]
    assert message.get_content_type() == "multipart/alternative"
    plain = _part(message, "plain")
    assert "<b>Sharks</b>" in plain
    assert "https://example.org/a?x=1&y=2" in plain
    html = _part(message, "html")
    assert "&lt;b&gt;Sharks&lt;/b&gt;" in html
    assert "A &amp; B" in html
    assert "href='https://example.org/a?x=1&amp;y=2'" in html
    assert all(part["Content-Transfer-Encoding"] != "8bit" for part in message.iter_parts())


@pytest.mark.parametrize(
    "url", ["javascript:alert(1)", "data:text/html,x", "/relative", "http://[broken", ""]
)
def test_only_http_urls_are_linked(smtp, url):
    emailer.send_digest([_article(url=url)])

    html = _part(smtp.sent[0], "html")
    assert "<a " not in html
    assert "<strong>Reef sharks</strong>" in html


def test_lone_surrogates_do_not_crash(smtp):
    emailer.send_digest([_article(title="Reef \ud83d sharks", snippet="\udc00")])

    assert "Reef ? sharks" in _part(smtp.sent[0], "plain")
    assert "Reef ? sharks" in _part(smtp.sent[0], "html")


@pytest.mark.parametrize("setting", ["SMTP_USER", "SMTP_PASSWORD", "MAIL_TO"])
def test_missing_settings_raise_before_connecting(smtp, monkeypatch, setting):
    monkeypatch.setattr(emailer, setting, [] if setting == "MAIL_TO" else "")

    with pytest.raises(RuntimeError):
        emailer.send_digest([_article()])

    assert smtp.calls == []


def test_success_log_has_no_addresses(smtp, caplog):
    caplog.set_level("INFO")

    emailer.send_digest([_article()])

    assert "2 recipient(s)" in caplog.text
    assert "@" not in caplog.text


def test_partial_refusal_is_warned_without_addresses(smtp, caplog):
    caplog.set_level("INFO")
    smtp.refused = {"cc@example.org": (550, b"no such user")}

    emailer.send_digest([_article()])

    assert [r.getMessage() for r in caplog.records if r.levelname == "WARNING"] == [
        "1 recipient(s) refused by the SMTP server"
    ]
    assert "1 recipient(s)" in caplog.records[-1].getMessage()
    assert "@" not in caplog.text


def test_total_refusal_raises_without_addresses(smtp):
    smtp.errors["send_message"] = smtplib.SMTPRecipientsRefused(
        {"to@example.org": (550, b"no"), "cc@example.org": (550, b"no")}
    )

    with pytest.raises(RuntimeError) as error:
        emailer.send_digest([_article()])

    assert "@" not in str(error.value)
    assert error.value.__suppress_context__
    assert smtp.calls[-1] == "close"


@pytest.mark.parametrize(
    "failure",
    [smtplib.SMTPResponseException(421, b"bye"), smtplib.SMTPServerDisconnected(), OSError()],
)
def test_quit_failure_after_acceptance_is_ignored(smtp, failure):
    smtp.errors["quit"] = failure

    emailer.send_digest([_article()])

    assert smtp.calls[-2:] == ["quit", "close"]


@pytest.mark.parametrize("step", ["starttls", "login", "send_message"])
def test_failure_before_acceptance_raises_and_closes(smtp, step):
    failure = smtplib.SMTPDataError(554, b"rejected")
    smtp.errors[step] = failure
    smtp.errors["quit"] = smtplib.SMTPServerDisconnected()

    with pytest.raises(smtplib.SMTPDataError) as error:
        emailer.send_digest([_article()])

    assert error.value is failure
    assert smtp.calls[-1] == "close"
