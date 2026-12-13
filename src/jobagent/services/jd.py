"""Paste a full job description for a posting: parse it, store the verified requirements and,
when nothing needs a person's eye, assess the fit (spec 4.1, 4.2, 4.3).

The pasted JD is saved first, so it is not lost if a later step fails. Parsing and assessing
each use the model; either can stop with an LLM error and be repeated later (the stored JD
and requirements stay). Only requirements that passed the grounding checks are stored.
"""

import unicodedata
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from sqlalchemy import Engine

from jobagent.agents.parse import MAX_JD_CHARS, PROMPT_NAME, JDTooLongError, ParsedJD, parse_jd
from jobagent.core.fit import IdentifiedRequirement
from jobagent.core.requirements import has_visible_text
from jobagent.llm.base import LLMProvider
from jobagent.llm.prompts import PromptLibrary
from jobagent.llm.recording import for_posting
from jobagent.retrieval.embedder import Embedder
from jobagent.services.assess import AssessmentRecord, PostingNotFoundError, assess_posting
from jobagent.settings import LLMSettings, Settings
from jobagent.storage.db import make_engine
from jobagent.storage.repos import fit as fit_repo
from jobagent.storage.repos import jd as repo
from jobagent.storage.repos.jd import JDChangedError

EXCERPT_CHARS = 120

__all__ = [
    "JDChangedError",
    "JDTooLongError",
    "NotInReviewError",
    "NothingToAcceptError",
    "PastedJD",
    "PostingNotFoundError",
    "accept_requirements",
    "clean_jd",
    "submit_jd",
]


class NotInReviewError(RuntimeError):
    """The posting's parse is not waiting for a person (only needs_review can be accepted)."""


class NothingToAcceptError(RuntimeError):
    """The parse found no verified requirement: there is nothing to accept."""


@dataclass(frozen=True, slots=True)
class PastedJD:
    parse_status: str  # parsed | needs_review
    requirements: list[IdentifiedRequirement]
    issues: list[dict[str, Any]]  # why a person must look (empty when parsed)
    assessment: AssessmentRecord | None  # None unless an assessment was made by this call
    assessment_id: int | None = None  # the posting's latest assessment, made now or before
    reused: bool = False  # the same JD was pasted again: nothing was parsed or replaced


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

    Pasting the same text again (whitespace and line endings aside) changes nothing and
    calls no model: the stored requirements, issues and latest assessment are returned
    (``reused``), unless the earlier parse never finished (pending), which is parsed again.
    A parse that needed a person (some requirement was refused, or none was found) is stored
    as ``needs_review`` with its reasons and is not assessed automatically: a partial list
    would give a misleading score. A new JD replaces the posting's requirements and its
    earlier assessments.
    """
    text = clean_jd(jd_text)
    own_engine = engine is None
    engine = engine or make_engine(settings.database_url)
    try:
        reuse: PastedJD | None = None
        with engine.begin() as conn:
            posting = repo.get_posting(conn, posting_id)
            if posting is None:
                raise PostingNotFoundError(f"no job posting with id {posting_id}")
            if not repo.save_jd(conn, posting_id, text):
                # The same JD again. The row is locked by save_jd, so this read is current.
                posting = repo.get_posting(conn, posting_id)
                assert posting is not None
                if posting.jd_parse_status in ("parsed", "needs_review"):
                    reuse = PastedJD(
                        posting.jd_parse_status,
                        fit_repo.list_requirements(conn, posting_id),
                        posting.jd_parse_issues,
                        None,
                        fit_repo.latest_assessment_id(conn, posting_id),
                        reused=True,
                    )
        if reuse is not None:
            # Nothing to parse. A clean parse that was never assessed (the earlier assessment
            # failed) still gets its assessment.
            if assess and reuse.parse_status == "parsed" and reuse.assessment_id is None:
                record = _assess(
                    settings, llm_settings, provider, library, embedder, posting_id,
                    as_of, include_private, engine,
                )  # fmt: skip
                return replace(reuse, assessment=record, assessment_id=record.assessment_id)
            return reuse

        with for_posting(posting_id):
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

        record = None
        if assess and status == "parsed":
            record = _assess(
                settings, llm_settings, provider, library, embedder, posting_id,
                as_of, include_private, engine,
            )  # fmt: skip
        return PastedJD(
            status, requirements, issues, record, record.assessment_id if record else None
        )
    finally:
        if own_engine:
            engine.dispose()


def _assess(
    settings: Settings,
    llm_settings: LLMSettings,
    provider: LLMProvider,
    library: PromptLibrary,
    embedder: Embedder,
    posting_id: int,
    as_of: date,
    include_private: bool,
    engine: Engine,
) -> AssessmentRecord:
    return assess_posting(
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


def clean_jd(jd_text: str) -> str:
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


def accept_requirements(
    settings: Settings,
    llm_settings: LLMSettings,
    provider: LLMProvider,
    library: PromptLibrary,
    embedder: Embedder,
    posting_id: int,
    *,
    as_of: date,
    assess: bool = True,
    include_private: bool = False,
    engine: Engine | None = None,
) -> AssessmentRecord | None:
    """A person accepts the verified requirements of a ``needs_review`` parse as they are
    (the refused ones stay refused), then the fit is assessed from them. Returns the
    assessment, or None with ``assess=False``."""
    own_engine = engine is None
    engine = engine or make_engine(settings.database_url)
    try:
        with engine.begin() as conn:
            if repo.get_posting(conn, posting_id) is None:
                raise PostingNotFoundError(f"no job posting with id {posting_id}")
            outcome = repo.accept_requirements(conn, posting_id)
        if outcome == "not_in_review":
            raise NotInReviewError("the requirements are not waiting for review")
        if outcome == "no_requirements":
            raise NothingToAcceptError("no requirement was verified, so there is nothing to accept")
        if not assess:
            return None
        return _assess(
            settings, llm_settings, provider, library, embedder, posting_id,
            as_of, include_private, engine,
        )  # fmt: skip
    finally:
        if own_engine:
            engine.dispose()
