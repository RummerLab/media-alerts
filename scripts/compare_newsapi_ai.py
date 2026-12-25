"""Compare newsapi.ai with the free sources and save a dated report.

Run as `python -m scripts.compare_newsapi_ai`. It asks for the API key without
showing or storing it, sends no email and leaves the digest's own data alone.
"""

import csv
import getpass
import os
import sys
import tempfile
from datetime import date
from pathlib import Path

OUTPUT = Path(__file__).resolve().parents[1] / "docs" / "evaluations"
DAYS = 30  # As far back as free access reaches.
FEED = "NewsAPI.ai"
COLUMNS = ("found_by", "published", "outlet", "title", "url", "feed", "named_in")


def compare(articles):
    """Return one row per article, saying which side found it."""
    from src.config import RELEVANCE_PHRASES
    from src.filters import _mentions, _normalise
    from src.state import _match_keys

    keys = {True: set(), False: set()}
    for article in articles:
        keys[article.feed == FEED] |= _match_keys(article)
    rows = []
    for article in articles:
        paid = article.feed == FEED
        if _match_keys(article) & keys[not paid]:
            found_by = "both"
        else:
            found_by = "newsapi.ai only" if paid else "free sources only"
        text = _normalise(f"{article.title} {article.snippet}")
        named = any(_mentions(phrase, text) for phrase in RELEVANCE_PHRASES)
        # Metadata only: newsapi.ai's terms rule out sharing raw data or article text.
        rows.append(
            {
                "found_by": found_by,
                "published": article.published[:10],
                "outlet": article.source,
                "title": article.title,
                "url": article.url,
                "feed": article.feed,
                "named_in": "title or opening" if named else "article body only",
            }
        )
    return sorted(rows, key=lambda row: (row["found_by"], row["published"], row["url"]))


def report(rows, problems, today):
    lines = [f"# newsapi.ai comparison, {today}", ""]
    lines += [f"Stories published in the {DAYS} days before this date.", ""]
    if problems:
        lines += ["**Some sources failed, so this comparison is incomplete:**", ""]
        lines += [f"- {problem}" for problem in problems] + [""]
    for found_by in ("newsapi.ai only", "both", "free sources only"):
        group = [row for row in rows if row["found_by"] == found_by]
        lines += [f"## Found by {found_by}: {len(group)}", ""]
        for row in group:
            title = " ".join(row["title"].split()).replace("[", "(").replace("]", ")")
            lines.append(
                f"- {row['published'] or 'undated'}, {row['outlet']}: [{title}](<{row['url']}>)"
                f" ({row['feed']}; named in {row['named_in']})"
            )
        lines += [""] if group else []
    return "\n".join(lines).rstrip() + "\n"


def save(rows, problems, today, folder):
    from src.history import _safe_cell

    folder.mkdir(parents=True, exist_ok=True)
    base = folder / f"newsapi-ai-{today}"
    text = report(rows, problems, today)
    base.with_suffix(".md").write_text(text, encoding="utf-8")
    with base.with_suffix(".csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(COLUMNS)
        writer.writerows([_safe_cell(row[name]) for name in COLUMNS] for row in rows)
    return text, base


def main():
    key = getpass.getpass("newsapi.ai key (hidden, not saved): ").strip()
    if not key:
        sys.exit("No key entered.")
    # Set before src is imported, because src.config reads the environment once.
    os.environ.update(NEWSAPI_AI_KEY=key, LOOKBACK_DAYS=str(DAYS), NEWS_API_ORG_KEY="")
    with tempfile.TemporaryDirectory() as folder:
        os.environ["DATA_DIR"] = folder
        from src import digest, health

        print("Searching. This can take a minute or two.")
        articles = digest.collect_articles()
        problems = [f"{name} failed" for name, ok in health._outcomes.items() if not ok]
        # Its errors can arrive as a successful response, which health cannot see.
        if not any(article.feed == FEED for article in articles):
            problems.append(f"{FEED} returned no stories: check the log above for an error")
        text, base = save(compare(articles), problems, date.today().isoformat(), OUTPUT)
    print(f"\n{text}\nSaved {base}.md and {base}.csv")


if __name__ == "__main__":
    main()
