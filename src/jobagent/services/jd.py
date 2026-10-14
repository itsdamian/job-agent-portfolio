"""Paste a full job description for a posting: parse it, store the verified requirements and,
when nothing needs a person's eye, assess the fit (spec 4.1, 4.2, 4.3).

The pasted JD is saved first, so it is not lost if a later step fails. Parsing and assessing
each use the model; either can stop with an LLM error and be repeated later (the stored JD
and requirements stay). Only requirements that passed the grounding checks are stored.
"""

import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import Engine

from jobagent.agents.parse import MAX_JD_CHARS, PROMPT_NAME, JDTooLongError, ParsedJD, parse_jd
from jobagent.core.fit import IdentifiedRequirement
from jobagent.core.requirements import has_visible_text
from jobagent.llm.base import LLMProvider
from jobagent.llm.prompts import PromptLibrary
from jobagent.retrieval.embedder import Embedder
from jobagent.services.assess import AssessmentRecord, PostingNotFoundError, assess_posting
from jobagent.settings import LLMSettings, Settings
from jobagent.storage.db import make_engine
from jobagent.storage.repos import jd as repo
from jobagent.storage.repos.jd import JDChangedError

EXCERPT_CHARS = 120

__all__ = ["JDChangedError", "JDTooLongError", "PastedJD", "PostingNotFoundError", "submit_jd"]


@dataclass(frozen=True, slots=True)
class PastedJD:
    parse_status: str  # parsed | needs_review
    requirements: list[IdentifiedRequirement]
    issues: list[dict[str, Any]]  # why a person must look (empty when parsed)
    assessment: AssessmentRecord | None  # None unless the parse was clean and assess=True


def submit_jd(
    settings: Settings,
    llm_settings: LLMSettings,
    provider: LLMProvider,
    library: PromptLibrary,
    embedder: Embedder,
    posting_id: int,
    jd_text: str,
    *,
    as_of: date,
    assess: bool = True,
    include_private: bool = False,
    engine: Engine | None = None,
) -> PastedJD:
    """Store ``jd_text`` for the posting, parse it and (if the parse is clean) assess the fit.

    A parse that needed a person (some requirement was refused, or none was found) is stored
    as ``needs_review`` with its reasons and is not assessed automatically: a partial list
    would give a misleading score. A new JD replaces the posting's requirements and its
    earlier assessments.
    """
    text = _clean(jd_text)
    own_engine = engine is None
    engine = engine or make_engine(settings.database_url)
    try:
        with engine.begin() as conn:
            posting = repo.get_posting(conn, posting_id)
            if posting is None:
                raise PostingNotFoundError(f"no job posting with id {posting_id}")
            repo.save_jd(conn, posting_id, text)

        parsed = parse_jd(
            provider,
            library.load(PROMPT_NAME),
            text,
            model=llm_settings.main_model,
            company=posting.company,
        )
        status = "parsed" if parsed.status == "ok" else "needs_review"
        issues = _issues(parsed)
        with engine.begin() as conn:
            requirements = repo.replace_requirements(
                conn,
                posting_id,
                parsed.requirements,
                parsed_jd_text=text,
                parse_status=status,
                issues=issues,
            )

        assessment = None
        if assess and status == "parsed":
            assessment = assess_posting(
                settings,
                llm_settings,
                provider,
                library,
                embedder,
                posting_id,
                as_of=as_of,
                include_private=include_private,
                engine=engine,
            )
        return PastedJD(status, requirements, issues, assessment)
    finally:
        if own_engine:
            engine.dispose()


def _clean(jd_text: str) -> str:
    text = jd_text.replace("\r\n", "\n").strip()
    if not has_visible_text(text):
        raise ValueError("the job description is empty")
    if len(text) > MAX_JD_CHARS:
        raise JDTooLongError(f"the job description is longer than {MAX_JD_CHARS} characters")
    if "\x00" in text:
        raise ValueError("the job description contains a NUL character")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("the job description is not valid Unicode text") from None
    return text


def _issues(parsed: ParsedJD) -> list[dict[str, Any]]:
    """Reasons and short excerpts of refused quotes: no requirement text, no other model
    output."""
    issues: list[dict[str, Any]] = [
        {"type": "reason", "message": reason} for reason in parsed.review_reasons
    ]
    for item in parsed.rejected:
        excerpt = " ".join(unicodedata.normalize("NFKC", item.requirement.source_span).split())
        issues.append(
            {
                "type": "refused_requirement",
                "span": excerpt[:EXCERPT_CHARS],
                "problems": list(item.problems),
            }
        )
    return issues
