import json
import os

import pytest

from src import digest, state
from src.models import Article

ARTICLE = Article(title="Reef sharks", url="https://example.org/a", source="Test")


@pytest.fixture
def seen_path(tmp_path, monkeypatch):
    path = tmp_path / "data" / "seen.json"
    monkeypatch.setattr(state, "SEEN_PATH", str(path))
    monkeypatch.setattr(state, "_unsaved", set(), raising=False)
    return path


@pytest.fixture
def sent(monkeypatch):
    batches = []
    monkeypatch.setattr(digest, "collect_articles", lambda: [ARTICLE])
    monkeypatch.setattr(digest, "send_digest", batches.append)
    return batches


def test_sends_once_and_records(seen_path, sent):
    assert digest.run_once() == 1
    assert digest.run_once() == 0

    assert sent == [[ARTICLE]]
    assert "https://example.org/a" in json.loads(seen_path.read_text(encoding="utf-8"))


def test_failed_send_saves_nothing(seen_path, sent, monkeypatch):
    def fail(articles):
        raise RuntimeError("smtp down")

    monkeypatch.setattr(digest, "send_digest", fail)

    with pytest.raises(RuntimeError, match="smtp down"):
        digest.run_once()

    assert not seen_path.exists()
    assert os.listdir(seen_path.parent) == []


def test_unreadable_state_sends_nothing(seen_path, sent):
    seen_path.mkdir(parents=True)

    with pytest.raises(OSError):
        digest.run_once()

    assert sent == []


def test_unwritable_state_sends_nothing(seen_path, sent, monkeypatch):
    def fail(*args, **kwargs):
        raise PermissionError("read-only")

    monkeypatch.setattr(state.tempfile, "TemporaryFile", fail)

    with pytest.raises(RuntimeError, match="not writable"):
        digest.run_once()

    assert sent == []


def test_corrupt_state_is_set_aside_before_sending(seen_path, sent):
    seen_path.parent.mkdir(parents=True)
    seen_path.write_text("not json", encoding="utf-8")

    assert digest.run_once() == 1

    [aside] = seen_path.parent.glob("seen.json.corrupt-*")
    assert aside.read_text(encoding="utf-8") == "not json"


def test_dry_run_leaves_corrupt_state_alone(seen_path, sent):
    seen_path.parent.mkdir(parents=True)
    seen_path.write_text("not json", encoding="utf-8")

    assert digest.main(["--dry-run"]) == 0

    assert os.listdir(seen_path.parent) == ["seen.json"]
    assert seen_path.read_text(encoding="utf-8") == "not json"


def test_failed_save_does_not_resend_and_is_retried(seen_path, sent, monkeypatch):
    def fail(*args):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(state.os, "replace", fail)
        assert digest.run_once() == 1
        assert digest.run_once() == 0

    assert digest.run_once() == 0
    assert sent == [[ARTICLE]]
    assert "https://example.org/a" in json.loads(seen_path.read_text(encoding="utf-8"))


def _disk_full(*args):
    raise OSError("disk full")


def test_once_succeeds_when_state_is_saved(seen_path, sent):
    assert digest.main(["--once"]) == 0


def test_once_fails_when_sent_items_are_not_saved(seen_path, sent, monkeypatch):
    monkeypatch.setattr(state.os, "replace", _disk_full)

    with pytest.raises(RuntimeError, match="1 new item.*emailed.*not saved"):
        digest.main(["--once"])

    assert sent == [[ARTICLE]]


@pytest.mark.parametrize("articles", [[ARTICLE], []])
def test_once_fails_when_nothing_is_new_and_save_fails(seen_path, sent, monkeypatch, articles):
    if articles:
        digest.run_once()
        sent.clear()
    monkeypatch.setattr(digest, "collect_articles", lambda: articles)
    monkeypatch.setattr(state.os, "replace", _disk_full)

    with pytest.raises(RuntimeError, match="nothing was emailed.*not saved"):
        digest.main(["--once"])

    assert sent == []


class _Done(BaseException):
    pass


def test_scheduler_continues_and_saves_on_the_next_run(seen_path, sent, monkeypatch, caplog):
    patch = pytest.MonkeyPatch()
    patch.setattr(state.os, "replace", _disk_full)
    runs = [patch.undo]

    def sleep(seconds):
        if not runs:
            raise _Done
        runs.pop()()

    monkeypatch.setattr(digest.time, "sleep", sleep)
    monkeypatch.setattr(digest.signal, "signal", lambda *args: None)
    monkeypatch.setattr(digest, "RUN_ON_START", True)

    with pytest.raises(_Done):
        digest.run_schedule()

    assert sent == [[ARTICLE]]
    assert "https://example.org/a" in json.loads(seen_path.read_text(encoding="utf-8"))
    assert "Digest run failed" not in caplog.text
