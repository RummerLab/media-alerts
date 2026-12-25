import csv
import io
import json

import pytest

from src import digest, history, state
from src.models import Article

TITLE = "Jodie Rummer warns reef sharks face warming seas"


def art(title=TITLE, outlet="ABC News", url=None, **fields):
    url = url or f"https://{outlet.lower().replace(' ', '')}.example/a"
    return Article(title=title, url=url, source=outlet, **fields)


def rows():
    path = history._path()
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line]


def write(*records):
    path = history._path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{json.dumps(record)}\n" for record in records), encoding="utf-8")


def record(**fields):
    base = dict.fromkeys(history.FIELDS, "")
    return base | {"title": "T", "outlet": "ABC News", "first_seen": "2026-06-15"} | fields


@pytest.fixture
def run(monkeypatch):
    monkeypatch.setattr(state, "_unsaved", set())
    batches = []
    monkeypatch.setattr(digest, "send_digest", batches.append)

    def run_with(*articles):
        monkeypatch.setattr(digest, "collect_articles", lambda: list(articles))
        return digest.run_once()

    run_with.batches = batches
    return run_with


def test_history_path_is_redirected_by_the_tests(tmp_path):
    assert history._path().is_relative_to(tmp_path)
    assert history._path().name == "mentions.jsonl"


def test_sent_items_are_recorded_without_article_text(run):
    run(art(published="2026-06-14T01:00:00+00:00", feed="Bing News", snippet="Article text"))

    [row] = rows()
    assert list(row) == list(history.FIELDS)
    assert row["title"] == TITLE
    assert row["outlet"] == "ABC News"
    assert row["url"] == "https://abcnews.example/a"
    assert row["published"] == "2026-06-14T01:00:00+00:00"
    assert row["feed"] == "Bing News"
    assert len(row["first_seen"]) == 10
    assert "Article text" not in history._path().read_text(encoding="utf-8")


def test_other_outlets_of_the_same_run_are_recorded_once_each(run):
    first = art()
    run(
        first,
        art(outlet="Cosmos"),
        art(outlet="Cosmos", url="https://cosmos.example/amp"),
        art("Retitled", url=first.url),
        art("Retitled", outlet="Nature News"),
    )

    assert [row["outlet"] for row in rows()] == ["ABC News", "Cosmos", "Nature News"]


def test_already_emailed_stories_add_nothing(run):
    run(art())
    run(art(), art(outlet="Cosmos"))

    assert len(rows()) == 1


def test_a_copy_recorded_earlier_is_not_added_with_a_new_story(run):
    old = art("An older headline", "Cosmos")
    run(old)
    run(art(), art(outlet="Cosmos", url=old.url))

    assert [row["title"] for row in rows()] == ["An older headline", TITLE]


def test_failed_send_records_nothing(run, monkeypatch):
    def fail(articles):
        raise RuntimeError("smtp down")

    monkeypatch.setattr(digest, "send_digest", fail)

    with pytest.raises(RuntimeError):
        run(art())

    assert rows() == []


@pytest.mark.parametrize("failure", [OSError("disk full"), ValueError("bad")])
def test_history_failure_keeps_seen_and_does_not_resend(run, monkeypatch, caplog, failure):
    write_atomic = history._write_atomic

    def fail(*args):
        raise failure

    monkeypatch.setattr(history, "_write_atomic", fail)

    assert run(art()) == 1
    assert run(art()) == 0

    monkeypatch.setattr(history, "_write_atomic", write_atomic)
    assert len(run.batches) == 1
    assert "https://abcnews.example/a" in state.load_seen()
    assert "mention history" in caplog.text


def test_resend_after_a_failed_save_is_not_recorded_twice(run, monkeypatch):
    monkeypatch.setattr(digest, "save_seen", lambda seen: False)

    run(art())
    run(art())

    assert len(run.batches) == 2
    assert len(rows()) == 1


def test_damaged_and_unusual_lines_survive_an_append(run):
    path = history._path()
    path.parent.mkdir(parents=True)
    path.write_text("half a li", encoding="utf-8")

    run(art("Sharks\u2028and \ud83d rays"))

    first, second = path.read_text(encoding="utf-8").split("\n")[:2]
    assert first == "half a li"
    assert json.loads(second)["title"] == "Sharks\u2028and ? rays"


def export(capsys, *argv):
    assert digest.main(list(argv)) == 0
    return capsys.readouterr().out


def test_json_export_and_date_range(capsys):
    write(
        record(title="old", published="2026-01-10T00:00:00+00:00"),
        record(title="undated", first_seen="2026-03-01"),
        record(title="garbled", published="yesterday", first_seen="2026-03-02"),
        record(title="new", published="2026-05-10T12:00:00+00:00"),
    )

    everything = json.loads(export(capsys, "--export", "json"))
    some = json.loads(
        export(capsys, "--export", "json", "--since", "2026-03-01", "--until", "2026-03-02")
    )

    assert [row["title"] for row in everything] == ["old", "undated", "garbled", "new"]
    assert [row["title"] for row in some] == ["undated", "garbled"]


@pytest.mark.parametrize("start", ["=", "+", "-", "@", "\t", "\r", "  =", "＝"])
def test_csv_export_disarms_formulas(capsys, start):
    write(record(title=f'{start}HYPERLINK("x")', outlet=f"{start}1"))

    [row] = csv.DictReader(io.StringIO(export(capsys, "--export", "csv"), newline=""))

    assert row["title"] == f'\'{start}HYPERLINK("x")'
    assert row["outlet"] == f"'{start}1"


def test_csv_export_keeps_ordinary_values(capsys):
    write(record(title='Sharks, "rays" and more', url="https://example.org/a?x=1,2"))

    [row] = csv.DictReader(io.StringIO(export(capsys, "--export", "csv")))

    assert row["title"] == 'Sharks, "rays" and more'
    assert row["url"] == "https://example.org/a?x=1,2"
    assert list(row) == list(history.FIELDS)


@pytest.mark.parametrize(
    ("period", "expected"),
    [
        (
            "month",
            [
                ("2026-01", "ABC News", "2"),
                ("2026-01", "Cosmos", "1"),
                ("2026-02", "ABC News", "1"),
            ],
        ),
        ("year", [("2026", "ABC News", "3"), ("2026", "Cosmos", "1")]),
    ],
)
def test_summary_by_outlet(capsys, period, expected):
    write(
        record(first_seen="2026-02-01"),
        record(first_seen="2026-01-05", outlet="Cosmos"),
        record(first_seen="2026-01-05"),
        record(first_seen="2026-01-06"),
    )

    lines = list(csv.reader(io.StringIO(export(capsys, "--summary", period))))

    assert lines[0] == [period, "outlet", "mentions"]
    assert [tuple(line) for line in lines[1:]] == expected


def test_export_without_history_or_settings_prints_only_a_header(capsys, monkeypatch):
    monkeypatch.setattr(digest, "collect_articles", lambda: pytest.fail("fetched"))

    assert export(capsys, "--export", "csv").strip().split(",")[0] == '"title"'
    assert json.loads(export(capsys, "--export", "json")) == []


def test_bad_lines_are_skipped_and_reported_off_stdout(capsys, caplog):
    path = history._path()
    path.parent.mkdir(parents=True)
    path.write_text(f"nonsense\n[1]\n{json.dumps(record(title='ok'))}\n", encoding="utf-8")

    [row] = json.loads(export(capsys, "--export", "json"))

    assert row["title"] == "ok"
    assert "Skipped 2" in caplog.text


@pytest.mark.parametrize(
    "argv",
    [
        ["--export", "csv", "--once"],
        ["--export", "csv", "--dry-run"],
        ["--export", "csv", "--schedule"],
        ["--summary", "year", "--export", "csv"],
        ["--summary", "week"],
        ["--export", "xml"],
        ["--since", "2026-01-01"],
        ["--once", "--until", "2026-01-01"],
        ["--export", "csv", "--since", "1 May"],
    ],
)
def test_bad_option_combinations(monkeypatch, argv):
    monkeypatch.setattr(digest, "run_once", lambda **kwargs: pytest.fail("ran"))
    monkeypatch.setattr(digest, "run_schedule", lambda: pytest.fail("scheduled"))

    with pytest.raises(SystemExit) as error:
        digest.main(argv)

    assert error.value.code == 2
