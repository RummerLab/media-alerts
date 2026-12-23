import json
import logging
import os
import stat
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

from .config import SEEN_PATH
from .models import Article
from .normalize import canonicalize_url, comparison_url

logger = logging.getLogger(__name__)

# Headlines that unrelated stories share, so they only identify a story per outlet.
_GENERIC_TITLES = frozenset(
    {
        "home",
        "latest news",
        "media release",
        "media releases",
        "media statement",
        "news",
        "news release",
        "press release",
        "statement",
    }
)

# Keys that could not be written. Kept so this process does not email them again.
_unsaved: set[str] = set()


def load_seen(*, set_aside_corrupt: bool = False) -> set[str]:
    """Return the seen keys.

    An unreadable file raises OSError. A corrupt one counts as empty, and is only
    moved out of the way when set_aside_corrupt is true (dry runs must not write).
    """
    path = Path(SEEN_PATH)
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return set(_unsaved)
    try:
        payload = json.loads(data.decode("utf-8"))
        if not isinstance(payload, list):
            raise ValueError("not a JSON list")
    except ValueError as exc:
        logger.error("Corrupt state file %s: %s", path, exc)
        if set_aside_corrupt:
            _set_aside(path)
        return set(_unsaved)
    return {str(item) for item in payload} | _unsaved


def _set_aside(path: Path) -> None:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    target = path.with_name(f"{path.name}.corrupt-{stamp}")
    path.replace(target)
    logger.error("Moved corrupt state file to %s; starting with empty history", target)


def ensure_state_writable() -> None:
    """Raise before anything is emailed if the state could not be recorded."""
    directory = Path(SEEN_PATH).parent
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=directory):
            pass
    except OSError as exc:
        raise RuntimeError(f"State directory {directory} is not writable: {exc}") from exc


def save_seen(seen: set[str]) -> bool:
    """Write the seen keys and say whether that worked.

    A failure is logged and the keys are retried next time.
    """
    try:
        _write_atomic(Path(SEEN_PATH), json.dumps(sorted(seen), indent=2) + "\n")
    except OSError:
        _unsaved.update(seen)
        logger.exception("Could not save %s; will retry on the next run", SEEN_PATH)
        return False
    _unsaved.clear()
    return True


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    # Not mkstemp: its 0600 mode would replace the permissions of the old file.
    handle = temp.open("x", encoding="utf-8")
    try:
        with handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if path.exists():
            os.chmod(temp, stat.S_IMODE(path.stat().st_mode))
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def article_keys(article: Article) -> set[str]:
    keys = {canonicalize_url(article.url)} if article.url else set()
    keys.update(canonicalize_url(url) for url in article.extra_urls if url)
    title_key = " ".join(article.title.lower().split())
    # A placeholder title would make unrelated articles look like duplicates.
    if title_key and not (keys and title_key == "untitled"):
        # Kept for generic titles too: older versions only know this form.
        keys.add(f"title:{title_key}")
        if _is_generic(title_key):
            outlet = " ".join(article.source.lower().split())
            keys.add(f"outlet-title:{outlet}|{title_key}")
    return {key for key in keys if key}


def _is_generic(title_key: str) -> bool:
    return title_key.strip(" .:-|") in _GENERIC_TITLES


def _match_keys(article: Article) -> set[str]:
    keys = article_keys(article)
    # With no URL the plain title is all there is to go on.
    if any(not key.startswith(("title:", "outlet-title:")) for key in keys):
        keys = {k for k in keys if not (k.startswith("title:") and _is_generic(k[6:]))}
    return {comparison_url(key) for key in keys}


def unseen_articles(articles: list[Article], seen: set[str]) -> list[Article]:
    fresh: list[Article] = []
    claimed: set[str] = set()
    recorded = {comparison_url(key) for key in seen}
    for article in articles:
        keys = _match_keys(article)
        if not keys & recorded and not keys & claimed:
            fresh.append(article)
        # Duplicates claim their keys too, so a chain of them is caught.
        claimed.update(keys)
    return fresh


def mark_seen(articles: list[Article], seen: set[str]) -> set[str]:
    updated = set(seen)
    for article in articles:
        updated.update(article_keys(article))
    return updated
