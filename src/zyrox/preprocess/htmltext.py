"""HTML mail to plain text, keeping quoted older mail as `>` lines (ADR-0006).

Built on the standard library parser. Scripts, styles and the head are dropped; blocks become lines;
`<blockquote>` and the wrappers Gmail and Yahoo put around the old thread become `> ` lines,
so the same quote rules work on HTML and plain mail.
"""

import logging
import re
from html.parser import HTMLParser

log = logging.getLogger("zyrox.preprocess")

_SKIP = {"script", "style", "head", "title", "noscript", "template"}
_BLOCK = {
    "p", "div", "tr", "table", "ul", "ol", "li", "blockquote", "pre", "section", "article",
    "header", "footer", "h1", "h2", "h3", "h4", "h5", "h6", "dl", "dt", "dd",
}  # fmt: skip
_PARAGRAPH = {"p", "table", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "pre"}
_VOID = {"br", "hr", "img", "meta", "link", "input", "wbr", "col"}
_QUOTE_CLASSES = ("gmail_quote", "yahoo_quoted", "protonmail_quote")


class _Converter(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lines: list[str] = []
        self._current: list[str] = []
        self._stack: list[tuple[str, bool, bool]] = []  # (tag, is_quote, is_skip)
        self._skip = 0
        self._quote = 0

    def _flush(self, blank: bool = False) -> None:
        text = re.sub(r"[ \t]+", " ", "".join(self._current)).strip()
        self._current = []
        if text:
            self.lines.append((">" * self._quote + " " if self._quote else "") + text)
        if blank and self.lines and self.lines[-1] != "":
            self.lines.append("")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skip and tag not in _SKIP:
            if tag not in _VOID:
                self._stack.append((tag, False, False))
            return
        if tag == "br":
            self._flush()
            return
        if tag == "hr":
            self._flush(blank=True)
            return
        if tag in _VOID:
            return
        classes = dict(attrs).get("class") or ""
        is_quote = tag == "blockquote" or (
            tag == "div" and any(name in classes for name in _QUOTE_CLASSES)
        )
        is_skip = tag in _SKIP
        self._stack.append((tag, is_quote, is_skip))
        if is_skip:
            self._skip += 1
            return
        if is_quote:
            self._flush(blank=True)
            self._quote += 1
        elif tag in _BLOCK:
            self._flush(blank=tag in _PARAGRAPH)
        if tag == "li":
            self._current.append("- ")
        if tag in ("td", "th") and self._current and not self._current[-1].endswith(" "):
            self._current.append(" ")

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self._stack) - 1, -1, -1):
            if self._stack[index][0] == tag:
                popped = self._stack[index:]
                del self._stack[index:]
                break
        else:
            return  # an end tag with no start tag: ignore it
        for _, is_quote, is_skip in reversed(popped):
            if is_skip:
                self._skip -= 1
            elif is_quote:
                self._flush(blank=True)
                self._quote -= 1
        if not self._skip and tag in _BLOCK and not any(q for _, q, _ in popped):
            self._flush(blank=tag in _PARAGRAPH)

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self._current.append(re.sub(r"\s+", " ", data))


def html_to_text(html: str) -> str:
    converter = _Converter()
    try:
        converter.feed(html)
        converter.close()
    except Exception:
        log.debug("html_parse_stopped")  # keep whatever was read before the break
    converter._flush()
    text = "\n".join(converter.lines).replace("\xa0", " ")
    return re.sub(r"\n{3,}", "\n\n", text).strip()
