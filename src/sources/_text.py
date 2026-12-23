"""Turn the HTML in feed and API summaries into plain text."""

from __future__ import annotations

from html.parser import HTMLParser

# Tags that do not separate words; any other tag becomes a space.
_INLINE_TAGS = {"a", "abbr", "b", "cite", "code", "em", "i", "span", "strong", "sub", "sup", "u"}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in _INLINE_TAGS:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag not in _INLINE_TAGS:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def plain_text(markup: str) -> str:
    parser = _TextExtractor()
    parser.feed(markup)
    parser.close()
    return " ".join("".join(parser.parts).split())
