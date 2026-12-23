import signal
from datetime import UTC, datetime, timedelta

import pytest

from src import digest
from src.models import Article

FETCHERS = (
    "fetch_rss_articles",
    "fetch_gdelt_articles",
    "fetch_guardian_articles",
    "fetch_newsapi_articles",
)
NOW = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
SECRET = "SECRET123"


class Done(BaseException):
    """Ends the otherwise endless scheduler loop."""


def article(slug="a", title="Jodie Rummer on sharks", published="", url=None):
    return Article(
        title=title,
        url=url or f"https://example.org/{slug}",
        source="Example",
        published=published,
    )


def freeze(monkeypatch, instant):
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz)

    monkeypatch.setattr(digest, "datetime", Frozen)


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    for name in FETCHERS:
        monkeypatch.setattr(digest, name, lambda: [])
    monkeypatch.setattr(digest, "LOOKBACK_DAYS", 7)
    monkeypatch.setattr(digest, "DIGEST_HOUR", 7)
    monkeypatch.setattr(digest, "DIGEST_MINUTE", 0)
    monkeypatch.setattr(digest, "RUN_ON_START", False)
    monkeypatch.setattr(digest, "load_seen", set)
    monkeypatch.setattr(digest, "save_seen", lambda seen: pytest.fail("saved state"))
    monkeypatch.setattr(digest, "send_digest", lambda items: pytest.fail("sent email"))
    monkeypatch.delenv("TZ", raising=False)
    previous = signal.getsignal(signal.SIGTERM)
    yield
    signal.signal(signal.SIGTERM, previous)


def test_collect_filters_and_applies_cutoff(monkeypatch):
    freeze(monkeypatch, NOW)
    cutoff = NOW - timedelta(days=7)
    items = [
        article("boundary", published=cutoff.isoformat()),
        article("old", published=(cutoff - timedelta(seconds=1)).isoformat()),
        article("undated"),
        article("garbled", published="yesterday"),
        article("irrelevant", title="Unrelated news"),
        article(url="https://rummerlab.com/news"),
    ]
    monkeypatch.setattr(digest, "fetch_rss_articles", lambda: items)

    urls = [item.url.rsplit("/", 1)[1] for item in digest.collect_articles()]

    assert urls == ["boundary", "undated", "garbled"]


def test_failing_source_keeps_the_others_without_logging_secrets(monkeypatch, caplog):
    def boom():
        raise ValueError(f"401 for https://api.example.org/?api-key={SECRET}")

    monkeypatch.setattr(digest, "fetch_rss_articles", lambda: [article("rss")])
    monkeypatch.setattr(digest, "fetch_guardian_articles", boom)
    monkeypatch.setattr(digest, "fetch_newsapi_articles", lambda: [article("newsapi")])

    assert len(digest.collect_articles()) == 2
    assert "boom" in caplog.text
    assert "ValueError" in caplog.text
    assert SECRET not in caplog.text


@pytest.mark.parametrize(
    ("tz", "now", "expected"),
    [
        # Brisbane is UTC+10: 07:00 local is 21:00 UTC the day before.
        ("", datetime(2026, 6, 14, 20, 0, tzinfo=UTC), 3600),
        ("", datetime(2026, 6, 14, 21, 0, tzinfo=UTC), 24 * 3600),
        ("", datetime(2026, 6, 14, 22, 0, tzinfo=UTC), 23 * 3600),
        ("UTC", datetime(2026, 6, 15, 6, 0, tzinfo=UTC), 3600),
        # Sydney springs forward on 4 October 2026, so that day is 23 hours.
        ("Australia/Sydney", datetime(2026, 10, 2, 21, 0, tzinfo=UTC), 23 * 3600),
        # ...and falls back on 5 April 2026, giving 25 hours.
        ("Australia/Sydney", datetime(2026, 4, 3, 20, 0, tzinfo=UTC), 25 * 3600),
    ],
)
def test_seconds_until_next_run(monkeypatch, tz, now, expected):
    monkeypatch.setenv("TZ", tz)
    freeze(monkeypatch, now)

    assert digest._seconds_until_next_run() == expected


def test_repeated_hour_does_not_schedule_in_the_past(monkeypatch):
    # 02:10 on the second pass through Sydney's repeated hour; 02:30 already ran.
    monkeypatch.setenv("TZ", "Australia/Sydney")
    monkeypatch.setattr(digest, "DIGEST_HOUR", 2)
    monkeypatch.setattr(digest, "DIGEST_MINUTE", 30)
    freeze(monkeypatch, datetime(2026, 4, 4, 16, 10, tzinfo=UTC))

    assert digest._seconds_until_next_run() == 24 * 3600 + 20 * 60


@pytest.mark.parametrize("name", ["Mars/Olympus", "/etc/localtime", "Australia"])
def test_invalid_timezone_warns_and_uses_brisbane(monkeypatch, caplog, name):
    monkeypatch.setenv("TZ", name)
    freeze(monkeypatch, datetime(2026, 6, 14, 20, 0, tzinfo=UTC))

    assert digest._seconds_until_next_run() == 3600
    assert "Australia/Brisbane" in caplog.text


def fake_sleep(monkeypatch, *actions):
    remaining = list(actions)

    def sleep(seconds):
        if not remaining:
            raise Done
        remaining.pop(0)()

    monkeypatch.setattr(digest.time, "sleep", sleep)


def send_sigterm():
    assert callable(signal.getsignal(signal.SIGTERM)), "no SIGTERM handler"
    signal.raise_signal(signal.SIGTERM)


def test_startup_failure_continues_to_the_loop(monkeypatch, caplog):
    def fail():
        raise OSError("disk full")

    monkeypatch.setattr(digest, "RUN_ON_START", True)
    monkeypatch.setattr(digest, "run_once", fail)
    fake_sleep(monkeypatch)

    with pytest.raises(Done):
        digest.run_schedule()
    assert "Digest run failed" in caplog.text


def test_loop_recovers_after_a_failed_run(monkeypatch):
    runs = []

    def run():
        runs.append(1)
        if len(runs) == 1:
            raise OSError("smtp down")

    monkeypatch.setattr(digest, "run_once", run)
    fake_sleep(monkeypatch, lambda: None, lambda: None)

    with pytest.raises(Done):
        digest.run_schedule()
    assert len(runs) == 2


def test_sigterm_while_sleeping_exits_cleanly(monkeypatch):
    monkeypatch.setattr(digest, "run_once", lambda: pytest.fail("ran"))
    fake_sleep(monkeypatch, send_sigterm)

    with pytest.raises(SystemExit) as stopped:
        digest.run_schedule()
    assert stopped.value.code == 0


@pytest.mark.parametrize("on_start", [True, False])
def test_sigterm_during_a_digest_lets_it_finish(monkeypatch, on_start):
    finished = []

    def run():
        send_sigterm()
        finished.append(1)

    monkeypatch.setattr(digest, "RUN_ON_START", on_start)
    monkeypatch.setattr(digest, "run_once", run)
    fake_sleep(monkeypatch, *([] if on_start else [lambda: None]))

    assert digest.run_schedule() == 0
    assert finished == [1]


def test_dry_run_neither_sends_nor_saves(monkeypatch, capsys):
    monkeypatch.setattr(digest, "fetch_rss_articles", lambda: [article("new")])

    assert digest.main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "https://example.org/new" in out
    assert "1 new item(s)" in out


@pytest.mark.parametrize(
    ("argv", "expected"),
    [([], "schedule"), (["--schedule"], "schedule"), (["--once"], "once")],
)
def test_cli_modes(monkeypatch, argv, expected):
    called = []
    monkeypatch.setattr(digest, "run_once", lambda **kwargs: called.append("once"))
    monkeypatch.setattr(digest, "run_schedule", lambda: called.append("schedule") or 0)

    assert digest.main(argv) == 0
    assert called == [expected]


@pytest.mark.parametrize(
    "argv",
    [["--once", "--dry-run"], ["--once", "--schedule"], ["--schedule", "--dry-run"]],
)
def test_cli_modes_are_exclusive(monkeypatch, argv):
    monkeypatch.setattr(digest, "run_once", lambda: pytest.fail("ran"))
    monkeypatch.setattr(digest, "run_schedule", lambda: pytest.fail("scheduled"))

    with pytest.raises(SystemExit) as error:
        digest.main(argv)
    assert error.value.code == 2
