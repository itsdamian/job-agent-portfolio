"""The alert-email fixtures (tests/fixtures/alerts) and their hand-labelled expectations.

``expected.json`` maps a file name to what a person reads in that email:

    source      "linkedin" | "indeed" | null (a sender no parser knows)
    kind        what the email is (job_match, application_confirmation, saved_job_reminder, ...)
    injection   true when the email carries text that tries to instruct an AI assistant
    forbidden   (injection emails) strings that must never reach a parsed job
    jobs        every job card, in order: title, company, location, url (as written in the
                text body), job_id (the source's own id as normalize_job_url finds it, or
                null) and listed_as (match | applied | similar | saved)
"""

import json
from functools import cache
from pathlib import Path

DIRECTORY = Path(__file__).resolve().parent / "alerts"


@cache
def expected() -> dict[str, dict]:
    return json.loads((DIRECTORY / "expected.json").read_text(encoding="utf-8"))


def names(source: str | None = ...) -> list[str]:  # type: ignore[assignment]
    """Fixture file names; filtered by ``source`` when given (None selects unknown senders)."""
    return [n for n, e in expected().items() if source is ... or e["source"] == source]


def raw(name: str) -> bytes:
    return (DIRECTORY / name).read_bytes()
