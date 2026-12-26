import csv

from scripts.compare_newsapi_ai import compare, save
from src.models import Article


def art(title, url, feed, **fields):
    return Article(title=title, url=url, source="Outlet", feed=feed, **fields)


ARTICLES = [
    art("Sharks in warm water", "https://a.com/1", "NewsAPI.ai", snippet="Jodie Rummer said"),
    art("Reef heat wave returns", "https://b.com/2", "NewsAPI.ai", snippet="SECRET BODY"),
    art("Reef heat wave returns", "https://c.com/3", "Google News AU"),
    art("=cmd()", "https://d.com/4", "GDELT"),
]


def test_each_story_is_placed_on_the_side_that_found_it():
    rows = {row["url"]: row for row in compare(ARTICLES)}

    assert {url: row["found_by"] for url, row in rows.items()} == {
        "https://a.com/1": "newsapi.ai only",
        "https://b.com/2": "both",
        "https://c.com/3": "both",
        "https://d.com/4": "free sources only",
    }
    assert rows["https://a.com/1"]["named_in"] == "title or opening"
    assert rows["https://b.com/2"]["named_in"] == "article body only"


def test_saved_files_hold_metadata_only_and_name_failures(tmp_path):
    text, base = save(compare(ARTICLES), ["GDELT failed"], "2026-12-26", tmp_path / "new")

    table = base.with_suffix(".csv").read_text(encoding="utf-8")
    assert base.name == "newsapi-ai-2026-12-26"
    assert "GDELT failed" in text
    assert "SECRET BODY" not in text + table
    titles = [row["title"] for row in csv.DictReader(table.splitlines())]
    assert "'=cmd()" in titles
