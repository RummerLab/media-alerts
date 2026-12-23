import os
from urllib.parse import quote_plus

from dotenv import load_dotenv

load_dotenv()

QUERY = '"Jodie Rummer" OR RummerLab OR "Rummer Lab" OR Physioshark OR "Athletes of the Reef"'
ENCODED_QUERY = quote_plus(QUERY)

GOOGLE_NEWS_AU = f"https://news.google.com/rss/search?q={ENCODED_QUERY}&hl=en-AU&gl=AU&ceid=AU:en"
GOOGLE_NEWS_US = f"https://news.google.com/rss/search?q={ENCODED_QUERY}&hl=en&gl=US&ceid=US:en"
GOOGLE_NEWS_GB = f"https://news.google.com/rss/search?q={ENCODED_QUERY}&hl=en-GB&gl=GB&ceid=GB:en"
BING_NEWS = f"https://www.bing.com/news/search?q={ENCODED_QUERY}&format=rss"
CONVERSATION_ATOM = "https://theconversation.com/profiles/jodie-l-rummer-711270/articles.atom"

RSS_FEEDS: list[dict[str, str | bool]] = [
    {"name": "Google News AU", "url": GOOGLE_NEWS_AU},
    {"name": "Google News US", "url": GOOGLE_NEWS_US},
    {"name": "Google News UK", "url": GOOGLE_NEWS_GB},
    {"name": "Bing News", "url": BING_NEWS},
    {
        "name": "The Conversation",
        "url": CONVERSATION_ATOM,
        "trusted": True,
    },
]

# Matched against normalised text (no dots). Single words match anywhere, so
# handles and URLs count; multi-word names must match on word boundaries.
RELEVANCE_PHRASES = (
    "jodie rummer",
    "jodie l rummer",
    "dr rummer",
    "prof rummer",
    "professor rummer",
    "rummerlab",
    "rummer lab",
    "physioshark",
    "athletes of the reef",
    "physiologyfish",
)

# These search the full article text, which we never see, so trust their matches.
FULL_TEXT_SEARCH_FEEDS = frozenset(
    {"Google News AU", "Google News US", "Google News UK", "GDELT", "Guardian API"}
)

EXCLUDED_HOST_SUFFIXES = (
    "rummerlab.com",
    "jodierummer.com",
    "physioshark.org",
)


def _env(name: str, default: str = "") -> str:
    """Return the stripped variable, treating blank the same as unset."""
    return os.environ.get(name, "").strip() or default


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    """Return a range-checked integer. Errors never echo the value: it may be a secret."""
    try:
        value = int(_env(name, str(default)))
    except ValueError:
        raise ValueError(f"{name} must be a whole number") from None
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


DATA_DIR = _env("DATA_DIR", "data")
SEEN_PATH = os.path.join(DATA_DIR, "seen.json")

SMTP_HOST = _env("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = _env_int("SMTP_PORT", 587, 1, 65535)
SMTP_USER = _env("SMTP_USER")
SMTP_PASSWORD = _env("SMTP_PASSWORD")
MAIL_FROM = _env("MAIL_FROM", SMTP_USER)
MAIL_TO = [
    address.strip()
    for address in os.environ.get("MAIL_TO", "athletesofthereef@gmail.com").split(",")
    if address.strip()
]
MAIL_CC = [
    address.strip() for address in os.environ.get("MAIL_CC", "").split(",") if address.strip()
]

GUARDIAN_API_KEY = os.environ.get("THE_GUARDIAN_API_KEY", "").strip()
NEWS_API_ORG_KEY = os.environ.get("NEWS_API_ORG_KEY", "").strip()

DIGEST_HOUR = _env_int("DIGEST_HOUR", 7, 0, 23)
DIGEST_MINUTE = _env_int("DIGEST_MINUTE", 0, 0, 59)
LOOKBACK_DAYS = _env_int("LOOKBACK_DAYS", 7, 1, 90)
RUN_ON_START = _env("RUN_ON_START").lower() in {"1", "true", "yes", "on"}
USER_AGENT = "RummerLabMediaAlerts/1.0 (+https://rummerlab.com)"
