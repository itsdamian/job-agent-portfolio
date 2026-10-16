"""What a source parser is and what it returns (plan D5).

A parser is a pure function of the message body: no network, no database, no clock. The
import picks one by the sender's domain; a source without a parser goes to the LLM fallback
(Task 21), and without that the email is recorded as failed.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

# Why the email shows a job: a job-alert match, a "similar jobs" suggestion, a saved job, or the
# job the user has just applied to. The import does not create a posting for an applied one.
ListedAs = Literal["alert", "similar", "saved", "applied"]


@dataclass(frozen=True, slots=True)
class AlertJob:
    """One job as an alert email lists it (fields the email does not give are None)."""

    title: str
    company: str
    url: str
    location: str | None = None
    salary_text: str | None = None
    snippet: str | None = None
    listed_as: ListedAs = "alert"


@dataclass(frozen=True, slots=True)
class ParseResult:
    jobs: list[AlertJob]
    # Entries the parser found but could not read completely; they make the email "partial".
    dropped: int = 0


class SourceParser(Protocol):
    name: str  # recorded with every email it parsed, with the version
    version: str
    source: str  # "linkedin", "indeed", ... or the sender domain for a fallback parser

    def matches(self, sender_domain: str) -> bool: ...

    def parse(self, html: str | None, text: str | None) -> ParseResult: ...


class ParserRegistry:
    """The parsers in order, plus an optional fallback for senders nobody else handles."""

    def __init__(
        self, parsers: Sequence[SourceParser] = (), fallback: SourceParser | None = None
    ) -> None:
        self._parsers = tuple(parsers)
        self._fallback = fallback

    def for_sender(self, sender_domain: str) -> SourceParser | None:
        for parser in self._parsers:
            if parser.matches(sender_domain):
                return parser
        if self._fallback is None:
            return None
        bind = getattr(self._fallback, "for_domain", None)  # a fallback that knows the domain
        return bind(sender_domain) if callable(bind) else self._fallback
