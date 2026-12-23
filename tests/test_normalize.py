from src.models import Article
from src.normalize import canonicalize_url, unwrap_google_url
from src.state import article_keys, unseen_articles


def test_unwraps_google_redirect():
    wrapped = "https://www.google.com/url?q=https://www.abc.net.au/news/story&sa=D"
    assert unwrap_google_url(wrapped) == "https://www.abc.net.au/news/story"


def test_rejects_lookalike_google_host():
    # endswith("google.com") alone would treat this as Google.
    spoofed = "https://evilgoogle.com/url?q=https://www.abc.net.au/news/story"
    assert unwrap_google_url(spoofed) == spoofed


def test_rejects_non_http_google_target():
    wrapped = "https://www.google.com/url?q=httpevil://example.com/payload"
    assert unwrap_google_url(wrapped) == wrapped


def test_strips_utm():
    url = "https://www.theguardian.com/environment/story?utm_source=rss&utm_medium=feed"
    assert canonicalize_url(url) == "https://www.theguardian.com/environment/story"


def _walking_sharks(title: str, url: str) -> Article:
    return Article(title=title, url=url, source="Oceanographic Magazine")


def test_dedupes_same_url_under_different_headlines():
    url = "https://oceanographicmagazine.com/features/walking-sharks/"
    first = _walking_sharks("Walking sharks", url)
    second = _walking_sharks("The sharks that walk", f"{url}?utm_source=bing")
    assert unseen_articles([first, second], set()) == [first]
    assert unseen_articles([second], article_keys(first)) == []


def test_dedupes_same_headline_under_different_urls():
    first = _walking_sharks("Walking sharks", "https://oceanographicmagazine.com/walking-sharks/")
    second = _walking_sharks("  Walking   SHARKS ", "https://example.com/syndicated/sharks")
    assert unseen_articles([first, second], set()) == [first]
    assert unseen_articles([second], article_keys(first)) == []
