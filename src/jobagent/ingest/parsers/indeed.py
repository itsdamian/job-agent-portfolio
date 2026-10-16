"""Indeed job-match emails (plan D5, Task 20): one job per email, sent by a *.indeed.com sender.

The plain-text body shows the card as three lines above the ``View job`` link::

    Title
    Company
    Location

    View job: https://cts.indeed.com/v3/<token>/<signature>

and the HTML body repeats it, with an extra tag line sometimes ("Responsive employer") and the
employer's "Job description preview", which becomes ``snippet``. The link is Indeed's click
tracker; ``core.urls`` decodes the job key from it (Task 16b). Text elsewhere in the email, the
"Apply now" link, the feedback and settings links, is never read as a job: a card needs a
``View job`` link on an indeed.com host.
"""

import html as html_module
import re
from urllib.parse import urlsplit

from jobagent.ingest.parsers.base import AlertJob, ParseResult
from jobagent.ingest.parsers.textutil import clean, strip_hidden, visible_lines

_LINK_LINE = re.compile(r"^(?:View job|查看職缺|查看工作)\s*[:：]\s*(?P<url>https?://\S+)\s*$")
_HOST = re.compile(r"(?:^|\.)indeed\.com$")
_SALARY = re.compile(
    r"^(?:NT\$|US\$|S\$|\$|[A-Z]{3}[\s\xa0]?)[\s\xa0]?\d[\d.,]*.*"
    r"(?:a|per|/)\s*(?:hour|day|week|month|year|yr)|^.*每(?:小時|日|天|週|月|年).*\d.*$",
    re.IGNORECASE,
)
_PREVIEW_START = re.compile(
    r"^(?:job description preview|職缺說明預覽|職位說明預覽)$", re.IGNORECASE
)
_PREVIEW_END = re.compile(r"^(?:learn more|瞭解更多|了解更多)$", re.IGNORECASE)
# Tag lines Indeed puts under the location in the HTML.
_BADGE = re.compile(
    r"^(?:responsive employer|urgently hiring|easily apply|hiring multiple candidates|new|"
    r"actively hiring|回應迅速的雇主|急徵|輕鬆應徵)$",
    re.IGNORECASE,
)
MAX_SNIPPET_CHARS = 1500


def _is_indeed_link(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    return parts.scheme in ("http", "https") and _HOST.search(host) is not None


def _text_card(text: str) -> tuple[list[str], str, bool] | None:
    """(the lines of the card, its link, whether the card is readable) for the first card."""
    lines = [clean(raw) for raw in text.split("\n")]
    for index, line in enumerate(lines):
        link = _LINK_LINE.match(line)
        if link is None:
            continue
        block: list[str] = []
        for previous in reversed(lines[:index]):
            if not previous:
                if block:
                    break
                continue  # the blank line between the card and its link
            block.append(previous)
        block.reverse()
        return block, link.group("url"), len(block) >= 3 and _is_indeed_link(link.group("url"))
    return None


def _html_card(html: str) -> tuple[list[str], str | None]:
    """The card lines above the description preview, and the preview itself (or None)."""
    lines = visible_lines(html)
    start = next((i for i, line in enumerate(lines) if _PREVIEW_START.match(line)), None)
    if start is None:
        return [], None
    above = [x for x in lines[:start] if not _BADGE.match(x) and x.strip("​").strip()]
    end = next((i for i in range(start + 1, len(lines)) if _PREVIEW_END.match(lines[i])), None)
    preview_lines = lines[start + 1 : end] if end is not None else lines[start + 1 : start + 2]
    preview = clean(" ".join(preview_lines))[:MAX_SNIPPET_CHARS] or None
    return above[-3:], preview


def _html_links(html: str) -> list[tuple[int, str]]:
    """(position, href) of every visible "View job" link (a link nobody can see is not the
    card's link)."""
    visible = strip_hidden(html)
    found = []
    for match in re.finditer(
        r"""<a\b[^>]*\bhref=["']([^"']+)["'][^>]*>(.*?)</a>""", visible, re.S | re.I
    ):
        label = clean(html_module.unescape(re.sub(r"<[^>]+>", "", match.group(2)))).strip("\u200b ")
        if re.fullmatch(r"(?i)view job|查看職缺|查看工作", label):
            found.append((match.start(), html_module.unescape(match.group(1))))
    return found


def _html_link(html: str) -> str | None:
    """The "View job" link closest to the card (the description preview sits right under it):
    an email may carry more than one, and the first is not always the card's."""
    links = _html_links(html)
    if not links:
        return None
    visible = strip_hidden(html)
    anchor = None
    for marker in (r"job description preview", r"職缺說明預覽", r"職位說明預覽"):
        hit = re.search(marker, visible, re.I)
        if hit:
            anchor = hit.start()
            break
    if anchor is None:
        return links[0][1]
    return min(links, key=lambda link: abs(link[0] - anchor))[1]


class IndeedParser:
    name = "indeed"
    version = "1"
    source = "indeed"

    def matches(self, sender_domain: str) -> bool:
        domain = sender_domain.lower().rstrip(".")
        return domain == "indeed.com" or domain.endswith(".indeed.com")

    def parse(self, html: str | None, text: str | None) -> ParseResult:
        card = _text_card(text) if text and text.strip() else None
        html_lines, preview = _html_card(html) if html and html.strip() else ([], None)
        if card is not None:
            block, url, readable = card
            if not readable:
                return ParseResult([], 1)
            title, company, location = block[0], block[1], block[2]
            salary = next((x for x in block[3:] if _SALARY.match(x)), None)
            # The card shows these same lines in the HTML: when the text lines disagree, the
            # HTML is what the email displays.
            if len(html_lines) == 3 and clean(title).casefold() != clean(html_lines[0]).casefold():
                title, company, location = html_lines
            return ParseResult([AlertJob(title, company, url, location or None, salary, preview)])
        if len(html_lines) == 3:
            url = _html_link(html or "")
            if url is None or not _is_indeed_link(url):
                return ParseResult([], 1)
            title, company, location = html_lines
            return ParseResult([AlertJob(title, company, url, location or None, None, preview)])
        # No readable card: a "View job" link without one is a card we could not read (counted),
        # an email with neither simply has no job in it.
        return ParseResult([], 1 if html and _html_links(html) else 0)
