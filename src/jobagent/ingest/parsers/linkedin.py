"""LinkedIn alert emails (plan D5, Task 19): job-alert digests, "similar jobs" and "saved job"
mails, and application confirmations. Pure string work on the message bodies.

Every job card in the plain-text body looks like::

    Title
    Company
    Location
    [extra lines: Fast growing, 6 connections, Apply with resume & profile, a salary ...]
    View job: https://www.linkedin.com/comm/jobs/view/<id>/?trackingId=...

so a card is found from its ``View job`` link: the lines right above it, minus the known extra
lines, end with title, company and location. The HTML body shows the same cards; it adds the
work mode ("Singapore (On-site)", into ``snippet``), corrects a card whose text lines do not add
up, and is the only source when an email has no text part. In the HTML a card is a title that is
a job link, followed by a "Company · Location" line; text a reader cannot see (display:none,
hidden, zero size ...) is removed first, so a hidden fake card is neither a job nor a reason to
drop the email.

What is read is only what is written in a card. Text elsewhere in the email, however it is
phrased, is never a job: a link counts only when it is a ``linkedin.com`` job link.

Known limits: a forged card (three lines and a View job link to a real LinkedIn job) inside a
DKIM-verified LinkedIn email is accepted (low risk, accepted); with a text body alone, a card
whose lines shifted and whose location does not look like a place is dropped, and the email
becomes partial, rather than stored wrongly.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urlsplit

from jobagent.ingest.parsers.base import AlertJob, ListedAs, ParseResult
from jobagent.ingest.parsers.textutil import clean, strip_hidden, visible_lines

_LINK_LINE = re.compile(r"^(?:View job|查看職缺)\s*[:：]\s*(?P<url>https?://\S+)\s*$")
_JOB_PATH = re.compile(r"^/(?:comm/)?jobs/view/(?:[^/]*-)?\d{8,20}(?:/|$)")
_HOST = re.compile(r"(?:^|\.)linkedin\.com$")
_SEPARATOR = re.compile(r"^-{10,}$")
# Lines between a card's location and its link that are not part of the card's identity.
_EXTRA = re.compile(
    r"^(?:apply with resume (?:&|and) profile|easy apply|be an early applicant|actively "
    r"(?:recruiting|hiring)|this company is actively hiring|fast growing|top applicant|promoted"
    r"|\d+ (?:school alum(?:ni)?|alumni|connections?|people (?:clicked|applied)[^\n]*)"
    r"|viewed|verified|saved|applied|new|reposted|closed|expired"
    r"|(?:posted|viewed|saved|applied|reposted)\s+"
    r"(?:\d+\s+\w+\s+ago|on\s[^\n]*|today|yesterday|just now)"
    r"|\d+\s+(?:minutes?|hours?|days?|weeks?|months?)\s+ago"
    r"|使用履歷與個人檔案應徵|一鍵應徵|簡單申請|搶先應徵|積極招募中|成長快速|已查看|已儲存|已應徵|新職缺"
    r"|\d+\s*位(?:校友|人脈|聯絡人)[^\n]*)$",
    re.IGNORECASE,
)
_SALARY = re.compile(r"^(?:[A-Z]{3}|NT\$|US\$|S\$|A\$|[$€£¥])[\s\xa0]?\d[\d.,]*\s*[kKmM]?\b.*$")
_MODE_TAIL = re.compile(r"^\s*\((?P<mode>[^()]{1,30})\)\s*$")
_BUTTON_LABEL = re.compile(
    r"^(?:view job|apply now|apply|easy apply|see all jobs|查看職缺|立即應徵|一鍵應徵|應徵)$",
    re.IGNORECASE,
)

# What the first lines say the email is about (English and Traditional Chinese).
_APPLIED_HEAD = re.compile(r"^(?:your application was sent to|您的應徵資料已傳送到)", re.IGNORECASE)
_SAVED_HEAD = re.compile(
    r"^(?:your saved job|your other saved jobs|您儲存的職缺|您的其他儲存職缺)", re.IGNORECASE
)
_SIMILAR_HEAD = re.compile(r"^(?:view similar jobs|瀏覽推薦的相似職缺|similar jobs)", re.IGNORECASE)
_OTHER_SAVED = re.compile(r"^(?:your other saved jobs|您的其他儲存職缺)", re.IGNORECASE)

# Does a line look like a place? Used only for a card nothing else confirms (text body alone).
_PLACE_WORDS = re.compile(
    r"remote|on-?site|hybrid|worldwide|anywhere|city|district|region|province|county|area|island|"
    r"state|territory|metropolitan|greater|singapore|taiwan|taipei|taichung|tainan|kaohsiung|"
    r"hsinchu|taoyuan|keelung|hong kong|macau|tokyo|osaka|japan|korea|seoul|china|beijing|"
    r"shanghai|shenzhen|india|bangalore|bengaluru|mumbai|delhi|hyderabad|pune|chennai|thailand|"
    r"bangkok|malaysia|kuala lumpur|indonesia|jakarta|vietnam|hanoi|ho chi minh|philippines|"
    r"manila|australia|sydney|melbourne|brisbane|perth|canberra|new zealand|auckland|"
    r"london|united kingdom|england|ireland|dublin|germany|berlin|munich|france|paris|"
    r"netherlands|amsterdam|spain|madrid|barcelona|italy|milan|switzerland|zurich|sweden|"
    r"stockholm|poland|warsaw|israel|dubai|emirates|saudi|united states|usa|new york|"
    r"san francisco|seattle|austin|boston|chicago|los angeles|canada|toronto|vancouver|"
    r"mexico|brazil|argentina|台灣|臺灣|台北|臺北|新北|桃園|新竹|台中|臺中|台南|臺南|高雄|基隆|"
    r"新加坡|香港|澳門|東京|日本|韓國|首爾|中國|北京|上海|深圳|遠端|遠距|現場|混合|[市縣區省國]",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class _Card:
    title: str
    company: str
    location: str
    url: str
    salary_text: str | None
    listed_as: ListedAs


@dataclass(frozen=True, slots=True)
class _HtmlCard:
    title: str
    company: str
    location: str  # as written, with the work mode: "Singapore (On-site)"
    url: str
    salary_text: str | None


def _is_job_link(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return (
        parts.scheme in ("http", "https")
        and bool(parts.hostname)
        and _HOST.search(parts.hostname.lower().rstrip(".")) is not None
        and _JOB_PATH.match(parts.path) is not None
    )


# "Jurong West", "East Region", "新北 板橋": one to four capitalised words (or CJK words), no digits
_NAME_LIKE = re.compile(
    r"(?:[A-Z][\w.'-]*|[\u4e00-\u9fff]+)(?: (?:[A-Z][\w.'-]*|[\u4e00-\u9fff]+)){0,3}"
)


def _looks_like_place(location: str) -> bool:
    """A comma, a country / city / region word, or a run of two to four capitalised words
    ("Jurong West"). A single word must be a known place: "Viewed", "Verified", "New" and the
    like are capitalised too. Not "Fast growing", "6 connections" or a sentence."""
    return (
        "," in location
        or _PLACE_WORDS.search(location) is not None
        or (
            " " in location
            and _NAME_LIKE.fullmatch(location) is not None
            and not any(c.isdigit() for c in location)
        )
    )


# --- the HTML body ----------------------------------------------------------------------------

_BLOCK = frozenset("p td th tr div h1 h2 h3 h4 h5 h6 li table ul ol br".split())
Item = tuple[str, str, str]  # ("line", text, "") or ("title", text, url)


class _Cards(HTMLParser):
    """The text of an HTML body as lines, where a line that is the whole text of a job link is
    marked as a title with its link."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[Item] = []
        self._buffer: list[str] = []
        self._anchors: list[tuple[str | None, int]] = []  # (href, index in items at its start)

    def _flush(self) -> None:
        line = clean("".join(self._buffer))
        self._buffer = []
        if line:
            self.items.append(("line", line, ""))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _BLOCK:
            self._flush()
        if tag == "a":
            self._flush()
            self._anchors.append((dict(attrs).get("href"), len(self.items)))

    def handle_endtag(self, tag: str) -> None:
        if tag in _BLOCK:
            self._flush()
        if tag == "a" and self._anchors:
            self._flush()
            href, start = self._anchors.pop()
            inside = self.items[start:]
            if href and len(inside) == 1 and inside[0][0] == "line" and _is_job_link(href):
                text = inside[0][1]
                if not _BUTTON_LABEL.match(text):
                    self.items[start:] = [("title", text, href.strip())]

    def handle_data(self, data: str) -> None:
        self._buffer.append(data)

    def close(self) -> None:
        super().close()
        self._flush()


def _html_items(html: str) -> list[Item]:
    parser = _Cards()
    parser.feed(strip_hidden(html))
    parser.close()
    return parser.items


def _html_cards(html: str) -> tuple[list[_HtmlCard], int, list[str]]:
    """The cards of the HTML body in order, how many titles had no readable company line, and
    the visible lines (for the kind of email)."""
    items = _html_items(html)
    lines = [text for _, text, _ in items]
    cards: list[_HtmlCard] = []
    dropped = 0
    for index, (kind, title, url) in enumerate(items):
        if kind != "title":
            continue
        following: list[Item] = []
        for item in items[index + 1 :]:
            if item[0] == "title":
                break
            following.append(item)
        pair = next((x for x in following if x[0] == "line" and " · " in x[1]), None)
        if pair is None:
            dropped += 1
            continue
        company, _, location = pair[1].partition(" · ")
        after = following[following.index(pair) + 1 :]
        salary = next((x[1] for x in after if _SALARY.match(x[1]) and not _EXTRA.match(x[1])), None)
        if not company.strip() or not location.strip():
            dropped += 1
            continue
        cards.append(_HtmlCard(title, company.strip(), location.strip(), url, salary))
    return cards, dropped, lines


# --- the text body ----------------------------------------------------------------------------


def _kind(head_lines: Sequence[str]) -> ListedAs:
    """What the first card of the email is: the job applied to, a saved job, or an alert match."""
    for line in head_lines:
        if _APPLIED_HEAD.match(line):
            return "applied"
        if _SAVED_HEAD.match(line):
            return "saved"
    return "alert"


def _text_cards(text: str) -> tuple[list[_Card], int]:
    """Cards found from the ``View job`` links of the text body, and how many were unreadable."""
    lines = [line for raw in text.split("\n") if (line := clean(raw))]
    kind = _kind(lines[:8])
    cards: list[_Card] = []
    dropped = 0
    section: ListedAs = kind
    for index, line in enumerate(lines):
        if _SIMILAR_HEAD.match(line):
            section = "similar"
        elif _OTHER_SAVED.match(line):
            section = "saved"
        link = _LINK_LINE.match(line)
        if link is None:
            continue
        block: list[str] = []
        for previous in reversed(lines[:index]):
            if _SEPARATOR.match(previous) or _LINK_LINE.match(previous):
                break
            block.append(previous)
        block.reverse()
        salary = next((x for x in block if _SALARY.match(x) and not _EXTRA.match(x)), None)
        kept = [x for x in block if not _EXTRA.match(x) and x != salary]
        url = link.group("url")
        listed: ListedAs = section
        if section == "applied":
            section = "similar"  # only the first card of a confirmation is the applied job
        if len(kept) < 3 or not _is_job_link(url):
            dropped += 1
            continue
        title, company, location = kept[-3], kept[-2], kept[-1]
        cards.append(_Card(title, company, location, url, salary, listed))
    return cards, dropped


# --- putting the two together -----------------------------------------------------------------


def _norm(value: str) -> str:
    return clean(value).casefold()


def _strip_mode(location: str) -> str:
    return re.sub(r"\s*\([^()]{1,30}\)\s*$", "", location).strip()


def _work_mode(location: str, written: str) -> str | None:
    """The "(On-site)" that the HTML adds after a location the text gives without it."""
    if not written.startswith(location):
        return None
    tail = _MODE_TAIL.match(written[len(location) :])
    return tail.group("mode").strip() if tail else None


def _enrich(cards: Sequence[_Card], html: str | None) -> tuple[list[AlertJob], int]:
    """Text cards with the HTML's work mode, and the HTML's own reading wherever the text lines
    do not agree with it. The HTML shows the same cards in the same order, so when the two
    bodies have the same number of cards they are matched by position. A card that the HTML
    does not confirm and whose location does not look like a place is dropped (counted)."""
    html_cards = _html_cards(html)[0] if html else []
    by_position = len(html_cards) == len(cards)
    by_key = {(_norm(c.title), _norm(c.company)): c for c in html_cards}
    jobs: list[AlertJob] = []
    dropped = 0
    for index, card in enumerate(cards):
        title, company, location = card.title, card.company, card.location
        seen = by_key.get((_norm(title), _norm(company)))
        if by_position and (seen is None or seen != html_cards[index]):
            candidate = html_cards[index]
            if seen is None:
                # The text lines did not add up for this card: the HTML card at the same
                # position is what the email shows.
                seen = candidate
                title, company, location = seen.title, seen.company, _strip_mode(seen.location)
            elif _norm(candidate.title) == _norm(title):
                seen = candidate  # a job listed twice: the card at this position
        if seen is None and not _looks_like_place(location):
            dropped += 1
            continue
        mode = _work_mode(location, seen.location) if seen else None
        jobs.append(
            AlertJob(
                title=title,
                company=company,
                url=card.url,
                location=location or None,
                # the text body leaves the pay out of some cards that the HTML shows it for
                salary_text=card.salary_text or (seen.salary_text if seen else None),
                snippet=mode,
                listed_as=card.listed_as,
            )
        )
    return jobs, dropped


def _html_only(html: str) -> tuple[list[AlertJob], int]:
    """Cards from an HTML body alone (an email without a text part)."""
    cards, dropped, lines = _html_cards(html)
    kind = _kind(lines[:8])
    jobs = []
    for position, card in enumerate(cards):
        listed: ListedAs = kind
        if kind == "applied":
            listed = "applied" if position == 0 else "similar"
        base = _strip_mode(card.location)
        jobs.append(
            AlertJob(
                card.title,
                card.company,
                card.url,
                base or None,
                card.salary_text,
                _work_mode(base, card.location),
                listed,
            )
        )
    return jobs, dropped


class LinkedInParser:
    name = "linkedin"
    version = "1"
    source = "linkedin"

    def matches(self, sender_domain: str) -> bool:
        domain = sender_domain.lower().rstrip(".")
        return domain == "linkedin.com" or domain.endswith(".linkedin.com")

    def parse(self, html: str | None, text: str | None) -> ParseResult:
        if text and text.strip():
            cards, dropped = _text_cards(text)
            if cards or dropped:
                jobs, more = _enrich(cards, html)
                return ParseResult(jobs, dropped + more)
        if html and html.strip():
            jobs, dropped = _html_only(html)
            return ParseResult(jobs, dropped)
        return ParseResult([], 0)


__all__ = ["LinkedInParser", "visible_lines"]
