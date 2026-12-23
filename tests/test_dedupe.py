import json

import pytest

from src import state
from src.models import Article
from src.normalize import comparison_url


def _article(title, url="", source="ABC News", extra_urls=()):
    return Article(title=title, url=url, source=source, extra_urls=list(extra_urls))


RECORDED = "https://www.example.org/Reef/Story?id=1"


@pytest.mark.parametrize(
    "variant",
    [
        "http://www.example.org/Reef/Story?id=1",
        "https://example.org/Reef/Story?id=1",
        "https://WWW.Example.org/Reef/Story/?id=1",
    ],
)
def test_url_variants_are_the_same_story(variant):
    first = _article("First headline", RECORDED)
    second = _article("Second headline", variant)

    assert state.unseen_articles([second], {RECORDED}) == []
    assert state.unseen_articles([first], {variant}) == []
    assert state.unseen_articles([first, second], set()) == [first]
    assert second.url == variant


@pytest.mark.parametrize(
    "other",
    [
        "https://www.example.org/reef/story?id=1",
        "https://www.example.org/Reef/Story?id=2",
        "https://www.example.org/Reef/Story?ID=1",
        "https://www.example.org/Reef/Story",
        "https://www.example.org:8443/Reef/Story?id=1",
        "https://www2.example.org/Reef/Story?id=1",
    ],
)
def test_different_pages_stay_distinct(other):
    article = _article("Another headline", other)

    assert state.unseen_articles([article], {RECORDED}) == [article]


@pytest.mark.parametrize("bad", ["http://[bad", "http://example.com:port/x", "nonsense", ""])
def test_unusable_legacy_keys_are_left_alone(bad):
    assert comparison_url(bad) == bad
    article = _article("Reef sharks", RECORDED)

    assert state.unseen_articles([article], {bad}) == [article]


@pytest.mark.parametrize("title", ["Media release", "  MEDIA   Release: ", "News"])
def test_generic_headline_does_not_block_other_stories(title):
    old = _article(title, "https://example.org/old")
    new = _article(title, "https://example.org/new", source="JCU")
    seen = state.mark_seen([old], set())

    assert state.unseen_articles([new], seen) == [new]
    assert state.unseen_articles([old, new], set()) == [old, new]


def test_generic_headline_is_still_deduped_within_an_outlet():
    first = _article("Media release", "https://example.org/a")
    second = _article("media release", "https://example.org/b", source="abc news")

    assert state.unseen_articles([first, second], set()) == [first]
    assert state.unseen_articles([second], state.mark_seen([first], set())) == []


def test_generic_headline_without_url_still_matches_legacy_title():
    article = _article("Media release")

    assert state.unseen_articles([article], {"title:media release"}) == []


@pytest.mark.parametrize("title", ["Walking sharks", "Reef news"])
def test_normal_headline_still_dedupes_across_outlets(title):
    first = _article(title, "https://example.org/a")
    second = _article(title, "https://example.net/b", source="Mirage News")

    assert state.unseen_articles([second], state.mark_seen([first], set())) == []


def test_legacy_file_upgrade_and_rollback(tmp_path, monkeypatch):
    path = tmp_path / "data" / "seen.json"
    monkeypatch.setattr(state, "SEEN_PATH", str(path))
    legacy = [
        "http://www.example.org/walking-sharks/",
        "https://example.org/release",
        "title:media release",
        "title:walking sharks",
    ]
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(legacy), encoding="utf-8")
    moved = _article("Sharks that walk", "https://example.org/walking-sharks")
    recorded_release = _article("Media release", "https://example.org/release")
    new_release = _article("Media release", "https://www.example.org/next-release/", source="JCU")

    seen = state.load_seen()
    fresh = state.unseen_articles([moved, recorded_release, new_release], seen)
    state.save_seen(state.mark_seen([moved, recorded_release, new_release], seen))

    assert fresh == [new_release]
    saved = set(json.loads(path.read_text(encoding="utf-8")))
    assert saved >= set(legacy)
    # The old code only knows the exact canonical URL and the plain title key.
    assert {moved.url, new_release.url, "title:sharks that walk", "title:media release"} <= saved
