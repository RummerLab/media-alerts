from dataclasses import dataclass, field


@dataclass(slots=True)
class Article:
    title: str
    url: str
    source: str
    snippet: str = ""
    published: str = ""
    feed: str = ""
    trusted: bool = False
    extra_urls: list[str] = field(default_factory=list)
    # Outlet homepage, only for own-site exclusion: every story from the outlet shares it.
    source_url: str = ""
    # Other outlets' copies of this story, filled in for the email.
    also: list[Article] = field(default_factory=list)
