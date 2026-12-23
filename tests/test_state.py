import json
import os
import stat

import pytest

from src import state
from src.models import Article


@pytest.fixture
def seen_path(tmp_path, monkeypatch):
    path = tmp_path / "data" / "seen.json"
    monkeypatch.setattr(state, "SEEN_PATH", str(path))
    monkeypatch.setattr(state, "_unsaved", set(), raising=False)
    return path


def _article(title, url="", extra_urls=()):
    return Article(title=title, url=url, source="Test", extra_urls=list(extra_urls))


def _write(path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def test_missing_file_is_empty(seen_path):
    assert state.load_seen() == set()
    assert not seen_path.parent.exists()


def test_round_trip_leaves_no_temp_files(seen_path):
    state.save_seen({"b", "a"})

    assert state.load_seen() == {"a", "b"}
    assert os.listdir(seen_path.parent) == ["seen.json"]


def test_existing_format_loads_unchanged(seen_path):
    _write(seen_path, b'[\n  "https://example.org/a",\n  "title:a"\n]\n')

    assert state.load_seen() == {"https://example.org/a", "title:a"}


@pytest.mark.parametrize("data", [b'["a", ', b"\xff\xfe\x00", b'{"a": 1}', b""])
def test_corrupt_file_is_set_aside(seen_path, caplog, data):
    _write(seen_path, data)

    assert state.load_seen(set_aside_corrupt=True) == set()

    [aside] = seen_path.parent.glob("seen.json.corrupt-*")
    assert aside.read_bytes() == data
    assert not seen_path.exists()
    assert any(record.levelname == "ERROR" for record in caplog.records)


def test_load_is_read_only_by_default(seen_path):
    _write(seen_path, b"not json")

    assert state.load_seen() == set()
    assert os.listdir(seen_path.parent) == ["seen.json"]
    assert seen_path.read_bytes() == b"not json"


def test_unreadable_file_raises(seen_path):
    seen_path.mkdir(parents=True)

    with pytest.raises(OSError):
        state.load_seen(set_aside_corrupt=True)


@pytest.mark.parametrize("failing", ["fsync", "replace"])
def test_failed_write_keeps_old_file_and_memory(seen_path, monkeypatch, caplog, failing):
    state.save_seen({"old"})

    def fail(*args):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(state.os, failing, fail)
        state.save_seen({"old", "new"})

    assert json.loads(seen_path.read_text(encoding="utf-8")) == ["old"]
    assert os.listdir(seen_path.parent) == ["seen.json"]
    assert state.load_seen() == {"old", "new"}
    assert any(record.levelname == "ERROR" for record in caplog.records)


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_save_keeps_existing_mode(seen_path):
    _write(seen_path, b"[]")
    seen_path.chmod(0o640)

    state.save_seen({"a"})

    assert stat.S_IMODE(seen_path.stat().st_mode) == 0o640


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_new_file_uses_umask_default(seen_path):
    previous = os.umask(0o022)
    try:
        state.save_seen({"a"})
    finally:
        os.umask(previous)

    assert stat.S_IMODE(seen_path.stat().st_mode) == 0o644


def test_unwritable_state_directory_is_reported(seen_path, monkeypatch):
    def fail(*args, **kwargs):
        raise PermissionError("read-only")

    monkeypatch.setattr(state.tempfile, "TemporaryFile", fail)

    with pytest.raises(RuntimeError, match="not writable"):
        state.ensure_state_writable()


@pytest.mark.parametrize("title", ["Untitled", " untitled ", "  "])
def test_placeholder_title_is_not_a_key_when_url_present(title):
    first = _article(title, "https://example.org/a")
    second = _article(title, "https://example.org/b")

    assert state.unseen_articles([first, second], set()) == [first, second]
    assert not any(key.startswith("title:") for key in state.article_keys(first))


def test_placeholder_title_without_url_still_dedupes():
    article = _article("Untitled")

    assert state.unseen_articles([article], state.article_keys(article)) == []


def test_chained_duplicates_are_caught():
    first = _article("Reef sharks", "https://example.org/a")
    same_title = _article("Reef sharks", "https://example.org/b")
    same_url_as_duplicate = _article("Sharks on the reef", "https://example.org/b")

    assert state.unseen_articles([first, same_title, same_url_as_duplicate], set()) == [first]


def test_chained_duplicates_of_seen_article_are_caught():
    same_url = _article("Reef sharks", "https://example.org/a")
    same_title = _article("Reef sharks", "https://example.org/b")
    seen = {"https://example.org/a"}

    assert state.unseen_articles([same_url, same_title], seen) == []
