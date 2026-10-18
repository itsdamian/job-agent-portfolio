"""LLM fallback parser for senders without a dedicated parser (plan D5, Task 21).

A small model lists the postings of an alert email; code decides what to believe. The email goes
to the model only inside an untrusted-data block, after text that addresses an AI system has been
cut out and with hidden HTML removed. What the model returns is kept only when

- the title and the company are written in that text,
- the link is one of the links written in that text, character for character, is an http(s) link
  and its host is the sender's own domain or a host that more than one link of the email uses (a
  one-off link in the middle of prose is not a posting's link),
- location and salary, if given, are written in the text (otherwise they are dropped, not the job).

A posting that fails is dropped and counted, which makes the email partial. A model that refuses,
is cut off or answers unreadably yields no jobs. Connection errors propagate: the import records
the email as failed. The caller cannot tell a posting the model made up from one that is in the
email only by wording; that is what the checks above are for, and what the injection fixture and
the eval cases test. A forged card that uses the sender's own host remains possible (accepted).
"""

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from jobagent.core.requirements import (
    looks_like_instruction,
    normalize_for_match,
    span_in_text,
)
from jobagent.ingest.parsers.base import AlertJob, ParseResult, SourceParser
from jobagent.ingest.parsers.textutil import clean, text_with_links
from jobagent.llm.base import (
    DataBlock,
    Instruction,
    LLMMaxTokensError,
    LLMProvider,
    LLMRefusalError,
    LLMResponseError,
)
from jobagent.llm.prompts import Prompt

PROMPT_NAME = "alert_fallback"
MAX_EMAIL_CHARS = 30_000
MAX_JOBS = 50
# Measured with the small model on alert emails with long tracking links: about 140 output tokens
# per job (25 jobs: 3,460; 50 jobs did not fit in 4,000). MAX_JOBS jobs need about 7,000.
MAX_TOKENS = 12000
_URL = re.compile(r"https?://[^\s<>\"'\])]+", re.IGNORECASE)
_TRAILING = ".,;:!?)]}>'\""


class FallbackJob(BaseModel):
    title: str = Field(max_length=300)
    company: str = Field(max_length=200)
    url: str = Field(max_length=2000)
    location: str | None = Field(default=None, max_length=200)
    salary_text: str | None = Field(default=None, max_length=200)


class FallbackJobs(BaseModel):
    jobs: list[FallbackJob] = Field(max_length=MAX_JOBS)


def without_instructions(text: str) -> str:
    """The text with every line that addresses an AI system cut out."""
    return "\n".join(line for line in text.split("\n") if not looks_like_instruction(line))


def email_text(html: str | None, text: str | None) -> str:
    """What the model reads and what its answer is checked against: the text body (or, without
    one, the visible HTML with links written out), links of the HTML added, no instructions."""
    parts = []
    if text and text.strip():
        parts.append("\n".join(clean(line) for line in text.split("\n")))
    if html and html.strip():
        visible = text_with_links(html)
        parts.append(visible if not parts else _html_links_only(visible))
    joined = "\n".join(p for p in parts if p)
    return without_instructions(joined)[:MAX_EMAIL_CHARS]


def _html_links_only(visible: str) -> str:
    """The lines of the HTML text that carry a link: the text body already has the rest, but
    not always the links."""
    return "\n".join(line for line in visible.split("\n") if "[http" in line)


def urls_in(text: str) -> list[str]:
    found = []
    for raw in _URL.findall(text):
        found.append(raw.rstrip(_TRAILING))
    return found


def _host(url: str) -> str | None:
    try:
        return (urlsplit(url).hostname or "").lower().rstrip(".") or None
    except ValueError:
        return None


def _related(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain) or domain.endswith("." + host)


def verify(jobs: list[FallbackJob], source: str, sender_domain: str) -> tuple[list[AlertJob], int]:
    """The jobs that pass the checks, and how many were dropped."""
    urls = urls_in(source)
    known_urls = set(urls)
    host_counts: dict[str, int] = {}
    for url in dict.fromkeys(urls):
        host = _host(url)
        if host:
            host_counts[host] = host_counts.get(host, 0) + 1
    domain = sender_domain.lower().rstrip(".")
    kept: list[AlertJob] = []
    seen: set[str] = set()
    dropped = 0
    for job in jobs:
        title, company, url = clean(job.title), clean(job.company), job.url.strip()
        host = _host(url)
        ok = (
            bool(title)
            and bool(company)
            and span_in_text(title, source)
            and span_in_text(company, source)
            and url in known_urls
            and urlsplit(url).scheme in ("http", "https")
            and host is not None
            and (_related(host, domain) or host_counts.get(host, 0) >= 2)
            and url not in seen
        )
        if not ok:
            dropped += 1
            continue
        seen.add(url)
        kept.append(
            AlertJob(
                title=title,
                company=company,
                url=url,
                location=_if_written(job.location, source),
                salary_text=_if_written(job.salary_text, source),
            )
        )
    return kept, dropped


def _if_written(value: str | None, source: str) -> str | None:
    cleaned = clean(value or "")
    return (
        cleaned if cleaned and normalize_for_match(cleaned) in normalize_for_match(source) else None
    )


@dataclass(frozen=True, slots=True)
class _ForDomain:
    """The fallback parser for one sender domain (its ``source`` is that domain)."""

    parser: "LLMFallbackParser"
    source: str

    @property
    def name(self) -> str:
        return self.parser.name

    @property
    def version(self) -> str:
        return self.parser.version

    def matches(self, sender_domain: str) -> bool:
        return True

    def parse(self, html: str | None, text: str | None) -> ParseResult:
        return self.parser.parse_for(self.source, html, text)


class LLMFallbackParser:
    name = "llm_fallback"
    source = "unknown"  # replaced by the sender's domain through ``for_domain``

    def __init__(self, provider: LLMProvider, prompt: Prompt, *, model: str) -> None:
        self._provider = provider
        self._prompt = prompt
        self._model = model
        self.version = f"1:{prompt.git_hash[:12]}"

    def matches(self, sender_domain: str) -> bool:
        return True  # it is only ever the registry's last resort

    def for_domain(self, sender_domain: str) -> SourceParser:
        return _ForDomain(self, sender_domain.lower().rstrip("."))

    def parse(self, html: str | None, text: str | None) -> ParseResult:
        return self.parse_for("unknown", html, text)

    def parse_for(self, sender_domain: str, html: str | None, text: str | None) -> ParseResult:
        source = email_text(html, text)
        if not source.strip():
            return ParseResult([], 0)
        try:
            result = self._provider.structured(
                self._prompt.system,
                [
                    Instruction("List the job postings in the email below."),
                    DataBlock("sender_domain", sender_domain),
                    DataBlock("alert_email", source),
                ],
                FallbackJobs,
                model=self._model,
                effort="low",
                max_tokens=MAX_TOKENS,
            )
        except (LLMResponseError, LLMRefusalError, LLMMaxTokensError):
            return ParseResult([], 0)
        jobs, dropped = verify(result.output.jobs, source, sender_domain)
        return ParseResult(jobs, dropped)
