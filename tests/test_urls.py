from urllib.parse import quote

import pytest

from src.filters import is_own_site
from src.models import Article
from src.normalize import canonicalize_url
from src.state import article_keys

TARGET = "https://www.abc.net.au/news/story"


def _bing(target: str, host: str = "www.bing.com", path: str = "/news/apiclick.aspx") -> str:
    return f"http://{host}{path}?ref=FexRss&aid=&tid=abc123&url={quote(target, safe='')}&mkt=en-us"


@pytest.mark.parametrize(
    "wrapped",
    [
        _bing(TARGET),
        _bing(TARGET, host="bing.com"),
        _bing(TARGET, host="WWW.BING.COM", path="/News/ApiClick.aspx"),
        _bing(f"{TARGET}?utm_source=bing&ocid=x&utm_id=y"),
        f"https://www.google.com/url?url={quote(TARGET, safe='')}",
        f"https://www.google.com/url?q=&url={quote(TARGET, safe='')}",
    ],
)
def test_unwraps_redirects(wrapped):
    assert canonicalize_url(wrapped) == TARGET


@pytest.mark.parametrize(
    "url",
    [
        _bing(TARGET, host="evilbing.com"),
        _bing(TARGET, host="bing.com.evil.example"),
        _bing(TARGET, path="/news/other"),
        _bing("javascript:alert(1)"),
        _bing("httpevil://example.com/x"),
        _bing("http://[bad"),
        _bing("/relative/path"),
        "https://www.google.com/url?url=javascript%3Aalert(1)",
    ],
)
def test_keeps_wrapper_for_lookalikes_and_bad_targets(url):
    assert canonicalize_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "",
        None,
        "   ",
        "http://[bad",
        "http://example.com:port/x",
        "http://example\uff03.com/",
        "https://",
        "https:///path",
        "javascript:alert(1)",
        "data:text/html,hi",
        "file:///etc/passwd",
        "mailto:someone@example.com",
        "ftp://example.com/file",
        "//example.com/a",
        "example.com/a",
        5,
        b"https://example.com/",
        ["https://example.com/"],
    ],
)
def test_unusable_urls_become_empty(url):
    assert canonicalize_url(url) == ""


@pytest.mark.parametrize(
    "url",
    [
        "http://WWW.Example.com/Story/",
        "https://example.com",
        "https://news.google.com/rss/articles/CBMiEXAMPLE?oc=5",
    ],
)
def test_existing_seen_keys_are_unchanged(url):
    assert canonicalize_url(url) == url


def test_own_site_behind_bing_redirect_is_detected():
    assert is_own_site(canonicalize_url(_bing("https://rummerlab.com/news/x")))


def test_bad_url_is_not_a_dedupe_key():
    article = Article(title="Story", url="http://[bad", source="x", extra_urls=["javascript:1"])
    assert article_keys(article) == {"title:story"}
