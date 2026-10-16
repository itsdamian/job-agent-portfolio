"""String helpers the alert parsers share."""

import html as html_module
import re
from html.parser import HTMLParser

_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
# Styles that hide an element from the reader (an email can carry text no one sees).
_HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?:px|pt|em|rem|%)?\s*(?:;|$|!)"
    r"|(?:max-)?(?:width|height)\s*:\s*0(?:px|pt|em|rem|%)?\s*(?:;|$|!)|opacity\s*:\s*0\s*(?:;|$|!)"
    r"|mso-hide\s*:\s*all|text-indent\s*:\s*-\d{3,}",
    re.IGNORECASE,
)


def clean(line: str) -> str:
    """One line of text with every kind of space (NBSP, tabs, runs) as a single space."""
    return " ".join(line.replace("\xa0", " ").split())


def _hidden(attrs: list[tuple[str, str | None]]) -> bool:
    for name, value in attrs:
        name = name.lower()
        if name == "hidden":
            return True
        if name == "aria-hidden" and (value or "").strip().lower() == "true":
            return True
        if name == "style" and value and _HIDDEN_STYLE.search(value):
            return True
    return False


class _Visible(HTMLParser):
    """Rebuilds an HTML body without the elements a reader cannot see: display:none,
    visibility:hidden, the hidden attribute, aria-hidden, zero font size, width or height, and
    everything inside them. Comments, scripts and styles are dropped too."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.out: list[str] = []
        self._stack: list[tuple[str, bool]] = []  # (tag, hides what is inside)
        self._hidden_depth = 0
        self._skip: str | None = None  # inside <script> or <style>

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skip is not None:
            return
        if tag in ("script", "style", "head"):
            self._skip = tag
            return
        hides = _hidden(attrs)
        if tag not in _VOID:
            self._stack.append((tag, hides))
            if hides:
                self._hidden_depth += 1
        if self._hidden_depth == 0 and not (tag in _VOID and hides):
            self.out.append(self.get_starttag_text() or "")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skip is None and self._hidden_depth == 0 and not _hidden(attrs):
            self.out.append(self.get_starttag_text() or "")

    def handle_endtag(self, tag: str) -> None:
        if self._skip is not None:
            if tag == self._skip:
                self._skip = None
            return
        if tag in _VOID:
            return
        for index in range(len(self._stack) - 1, -1, -1):
            if self._stack[index][0] == tag:
                for _, hides in self._stack[index:]:
                    if hides:
                        self._hidden_depth -= 1
                del self._stack[index:]
                break
        else:
            return  # an end tag without a start tag
        if self._hidden_depth == 0:
            self.out.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if self._skip is None and self._hidden_depth == 0:
            self.out.append(data)

    def handle_entityref(self, name: str) -> None:
        if self._skip is None and self._hidden_depth == 0:
            self.out.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self._skip is None and self._hidden_depth == 0:
            self.out.append(f"&#{name};")


def strip_hidden(html: str) -> str:
    """The HTML without the parts a reader cannot see (see ``_Visible``)."""
    parser = _Visible()
    parser.feed(html)
    parser.close()
    return "".join(parser.out)


def visible_lines(html: str) -> list[str]:
    """The visible text of an HTML body, one block per line: no tags, scripts, styles or hidden
    elements, entities decoded, empty lines left out."""
    text = strip_hidden(html)
    text = re.sub(
        r"(?i)</?(?:p|td|th|tr|div|h\d|li|table|ul|ol)\b[^>]*>|</a>|<br\s*/?>", "\n", text
    )
    text = re.sub(r"<[^>]+>", "", text)
    lines = (clean(html_module.unescape(line)) for line in text.split("\n"))
    return [line for line in lines if line]


_ANCHOR = re.compile(r"""(?is)<a\b[^>]*\bhref\s*=\s*["']([^"']+)["'][^>]*>(.*?)</a>""")


def text_with_links(html: str) -> str:
    """The visible text of an HTML body with every link written out as ``text [url]``."""
    stripped = strip_hidden(html)
    written = _ANCHOR.sub(
        lambda m: (
            f"{re.sub(r'<[^>]+>', ' ', m.group(2))} [{html_module.unescape(m.group(1)).strip()}] "
        ),
        stripped,
    )
    text = re.sub(r"(?i)</?(?:p|td|th|tr|div|h\d|li|table|ul|ol)\b[^>]*>|<br\s*/?>", "\n", written)
    text = re.sub(r"<[^>]+>", "", text)
    lines = (clean(html_module.unescape(line)) for line in text.split("\n"))
    return "\n".join(line for line in lines if line)
