import pytest

from src import digest, emailer, state, stories
from src.models import Article


def art(title, outlet="ABC News", url=None, **fields):
    url = url or f"https://{outlet.lower().replace(' ', '')}.example/{abs(hash(title))}"
    return Article(title=title, url=url, source=outlet, **fields)


def group(articles, seen=()):
    seen = set(seen)
    fresh = state.unseen_articles(articles, seen)
    return stories.group_stories(fresh, articles, seen)


def outlets(entry):
    return [other.source for other in entry.also]


LONG = "Jodie Rummer warns reef sharks face warming seas"

SAME = [
    (LONG, LONG),
    (LONG, LONG.upper() + "!"),
    ("Why ‘baby’ sharks can't take the heat", "Why 'baby' sharks can’t take the heat"),
    ("Sharks and rays are feeling the heat", "Sharks & rays are feeling the heat"),
    (LONG, f"{LONG} - ABC News"),
    (LONG, f"{LONG} | Cosmos"),
    (
        "Reef sharks: why warming seas threaten their young",
        "Reef sharks : why warming seas threaten their young",
    ),
]

DIFFERENT = [
    (
        "Reef diaries part 1: tagging sharks in Moorea",
        "Reef diaries part 2: tagging sharks in Moorea",
    ),
    (
        "Reef diaries week one with the Physioshark team",
        "Reef diaries week two with the Physioshark team",
    ),
    (
        "Scientists tag 30 reef sharks off Heron Island",
        "Scientists tag 40 reef sharks off Heron Island",
    ),
    (
        "Physioshark field report from Moorea, March 2026",
        "Physioshark field report from Moorea, April 2026",
    ),
    ("Warming seas put sharks at risk in Queensland", "Warming seas put sharks at risk in Tahiti"),
    (
        "Why tiger sharks struggle in warming ocean waters",
        "Why lemon sharks struggle in warming ocean waters",
    ),
    (
        "Newborn sharks can cope with warmer ocean water",
        "Newborn sharks cannot cope with warmer ocean water",
    ),
    (LONG, f"{LONG} - Part 2"),
    # Too short to be sure they are one story.
    ("Sharks in hot water", "Sharks in hot water!"),
    ("Media release", "Media release."),
    ("Latest news", "Latest News - ABC News"),
    ("Statement", "Statement"),
]


@pytest.mark.parametrize(("first", "second"), SAME)
def test_same_story_is_one_entry(first, second):
    [entry] = group([art(first), art(second, "Cosmos")])

    assert len(entry.also) == 1


@pytest.mark.parametrize(("first", "second"), DIFFERENT)
def test_different_stories_stay_separate(first, second):
    entries = group([art(first), art(second, "Cosmos")])

    assert len(entries) == 2
    assert [entry.also for entry in entries] == [[], []]


def test_one_outlet_is_not_grouped_with_itself():
    entries = group([art(LONG), art(f"{LONG}!", url="https://abcnews.example/other")])

    assert len(entries) == 2


def test_exact_copies_name_each_outlet_once():
    entries = group(
        [
            art(LONG, "ABC News"),
            art(LONG, "Cosmos"),
            art(LONG, "cosmos", url="https://cosmos.example/amp"),
            art(LONG, "abcnews.example", url="https://abcnews.example/again"),
        ]
    )

    [entry] = entries
    assert entry.source == "ABC News"
    assert outlets(entry) == ["Cosmos"]


def test_the_same_link_from_two_feeds_is_not_another_outlet():
    url = "https://abcnews.example/a"

    [entry] = group([art(LONG, url=url), art(LONG, "ABC", url=f"{url}/")])

    assert entry.also == []


def test_aggregator_names_are_replaced_by_the_site():
    [entry] = group(
        [art(LONG), art(LONG, "Bing News", url="https://www.cosmos.example/a", feed="Bing News")]
    )

    assert outlets(entry) == ["cosmos.example"]


def test_outlets_sharing_a_portal_are_still_distinct():
    [entry] = group(
        [art(LONG, url="https://msn.com/a"), art(LONG, "Cosmos", url="https://msn.com/b")]
    )

    assert outlets(entry) == ["Cosmos"]


def test_the_conversation_leads_whatever_the_order():
    items = [
        art(LONG, "ABC News", published="2026-12-01T00:00:00+00:00"),
        art(LONG, "The Conversation", published="2026-12-02T00:00:00+00:00"),
        art(f"{LONG}.", "Cosmos", published="2026-11-30T00:00:00+00:00"),
    ]

    for order in (items, items[::-1]):
        [entry] = group(order)
        assert entry.source == "The Conversation"
        assert outlets(entry) == ["Cosmos", "ABC News"]


def test_a_lookalike_domain_does_not_lead():
    title = "Baby sharks struggle in warming reef waters"
    real = art(title, "ABC News", "https://abc.net.au/a", published="2026-01-01T00:00:00+00:00")
    fake = art(
        title,
        "Copycat",
        "https://nottheconversation.com/a",
        published="2026-01-02T00:00:00+00:00",
    )

    [entry] = group([fake, real])

    assert entry.url == "https://abc.net.au/a"


def test_otherwise_the_earliest_leads_and_undated_come_last():
    items = [
        art(LONG, "Undated"),
        art(LONG, "Later", published="2026-12-02T00:00:00"),
        art(LONG, "Earlier", published="2026-12-01T00:00:00+00:00"),
        art(LONG, "Garbled", published="yesterday"),
    ]

    [entry] = group(items)

    assert entry.source == "Earlier"
    assert outlets(entry) == ["Later", "Garbled", "Undated"]


def test_already_emailed_story_is_not_resent_for_another_outlet():
    seen = state.article_keys(art(LONG))

    assert group([art(LONG, "Cosmos")], seen) == []


def test_near_match_of_an_emailed_story_is_still_shown():
    seen = state.article_keys(art(LONG))

    [entry] = group([art(f"{LONG}!", "Cosmos")], seen)

    assert entry.source == "Cosmos"


def test_copy_with_a_recorded_link_is_not_listed():
    old = art("An older headline for this shark story", "Cosmos")

    [entry] = group([art(LONG), art(LONG, "Cosmos", url=old.url)], state.article_keys(old))

    assert entry.also == []


def test_a_grouping_failure_still_sends_the_items(monkeypatch, caplog):
    def boom(*args):
        raise ValueError("bad")

    monkeypatch.setattr(stories, "_group", boom)
    items = [art(LONG), art("Another story about reef sharks", "Cosmos")]

    assert group(items) == items
    assert "Could not group" in caplog.text


def test_run_emails_one_entry_and_records_every_copy(monkeypatch):
    items = [art(LONG), art(LONG, "Cosmos"), art(f"{LONG}!", "Nature News")]
    batches = []
    monkeypatch.setattr(digest, "collect_articles", lambda: items)
    monkeypatch.setattr(digest, "send_digest", batches.append)

    digest.run_once()

    [[entry]] = batches
    assert len(entry.also) == 2
    saved = state.load_seen()
    assert all(item.url in saved for item in items)
    assert digest.run_once() == 0
    assert len(batches) == 1


def _entry():
    also = [
        art(LONG, "<b>Cosmos</b>", url="https://cosmos.example/a?x=1&y=2"),
        art(LONG, "Script", url="javascript:alert(1)"),
    ]
    return art(LONG, also=also)


def test_both_email_bodies_list_the_other_outlets():
    plain = emailer._plain_body([_entry()])
    html = emailer._html_body([_entry()])

    assert "Also covered by: <b>Cosmos</b> (https://cosmos.example/a?x=1&y=2), Script\n" in plain
    assert (
        "Also covered by: <a href='https://cosmos.example/a?x=1&amp;y=2'>"
        "&lt;b&gt;Cosmos&lt;/b&gt;</a>, Script</p>" in html
    )
    assert "javascript:" not in plain + html
    assert "1 new result<" in html
    assert "1 new result ===" in plain


def test_single_entry_has_no_also_line():
    assert "Also covered" not in emailer._plain_body([art(LONG)]) + emailer._html_body([art(LONG)])
