import re
import unicodedata

from .config import EXCLUDED_HOST_SUFFIXES, FULL_TEXT_SEARCH_FEEDS, RELEVANCE_PHRASES
from .models import Article
from .normalize import host_of


def is_own_site(url: str) -> bool:
    host = host_of(url)
    if not host:
        return False
    return any(host == suffix or host.endswith(f".{suffix}") for suffix in EXCLUDED_HOST_SUFFIXES)


def _normalise(text: str) -> str:
    # Dots become spaces so "Dr.Rummer" matches like "Dr. Rummer".
    text = unicodedata.normalize("NFKC", text).casefold().replace(".", " ")
    return " ".join(text.split())


def _mentions(phrase: str, text: str) -> bool:
    if " " not in phrase:
        return phrase in text
    return re.search(rf"\b{re.escape(phrase)}\b", text) is not None


def is_relevant(article: Article) -> bool:
    if article.trusted or article.feed in FULL_TEXT_SEARCH_FEEDS:
        return True
    blob = _normalise(
        " ".join(
            part for part in (article.title, article.snippet, article.source, article.url) if part
        )
    )
    return any(_mentions(phrase, blob) for phrase in RELEVANCE_PHRASES)
