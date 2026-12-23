from urllib.parse import parse_qs, urlparse, urlunparse

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "utm_id",
    "ocid",
}


def _is_google_host(host: str) -> bool:
    # Require an exact google.com label (or subdomain). Plain endswith("google.com")
    # would also match attacker hosts like "evilgoogle.com".
    return host == "google.com" or host.endswith(".google.com")


def _is_bing_host(host: str) -> bool:
    return host == "bing.com" or host.endswith(".bing.com")


def _is_web_url(url: str) -> bool:
    """True for a parseable http(s) URL with a host."""
    try:
        parsed = urlparse(url)
        parsed.port  # noqa: B018 - raises ValueError for a malformed port
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.hostname)


def _query_target(query: str, *names: str) -> str:
    params = parse_qs(query)
    for name in names:
        target = params.get(name, [""])[0]
        if _is_web_url(target):
            return target
    return ""


def unwrap_google_url(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if _is_google_host(host) and parsed.path == "/url":
        return _query_target(parsed.query, "q", "url") or url
    return url


def unwrap_bing_url(url: str) -> str:
    # The redirect's tid changes on every request, so it can never be deduplicated.
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if _is_bing_host(host) and parsed.path.lower() == "/news/apiclick.aspx":
        return _query_target(parsed.query, "url") or url
    return url


def strip_tracking(url: str) -> str:
    parsed = urlparse(url)
    if not parsed.query:
        return urlunparse(parsed._replace(fragment=""))
    kept = []
    for pair in parsed.query.split("&"):
        key = pair.split("=", 1)[0]
        if key.lower() not in TRACKING_PARAMS:
            kept.append(pair)
    query = "&".join(kept)
    return urlunparse(parsed._replace(query=query, fragment=""))


def canonicalize_url(url: str) -> str:
    """Return the dedupe/link form of a URL, or "" if it is not a usable web URL."""
    if not url:
        return ""
    try:
        unwrapped = unwrap_bing_url(unwrap_google_url(str(url).strip()))
        cleaned = strip_tracking(unwrapped)
    except ValueError:
        return ""
    return cleaned if _is_web_url(cleaned) else ""


def comparison_url(url: str) -> str:
    """Return a key that ignores scheme, "www." and a trailing slash.

    Only for matching: the result is never stored or emailed. Anything that is
    not a web URL comes back unchanged.
    """
    if not _is_web_url(url):
        return url
    parsed = urlparse(url)
    netloc = parsed.netloc.lower().removeprefix("www.")
    return urlunparse(parsed._replace(scheme="https", netloc=netloc, path=parsed.path.rstrip("/")))


def host_of(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""
