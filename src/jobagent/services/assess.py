"""Assess a stored job posting against the experience database (spec 4.3)."""

from dataclasses import dataclass
from datetime import date

from sqlalchemy import Engine
from sqlalchemy.exc import IntegrityError

from jobagent.agents.fit import JUDGE_PROMPT, SUMMARY_PROMPT, FitResult, assess_fit
from jobagent.core.fit import AssessmentError
from jobagent.llm.base import LLMProvider
from jobagent.llm.prompts import PromptLibrary
from jobagent.llm.recording import for_posting
from jobagent.retrieval.embedder import Embedder
from jobagent.retrieval.search import SearchHit
from jobagent.services.experience import search
from jobagent.settings import LLMSettings, Settings
from jobagent.storage.db import make_engine
from jobagent.storage.repos import fit as repo
from jobagent.storage.repos import jd as jd_repo


class PostingNotFoundError(LookupError):
    """No job posting with that id."""


class NoRequirementsError(AssessmentError):
    """The posting has no stored requirements: parse its job description first."""


class JDNotParsedError(AssessmentError):
    """The posting's requirements are not in a trusted state (no JD parsed yet, or the parse
    needs a person's review), so no assessment is made from them."""


class RequirementsChangedError(AssessmentError):
    """The posting's requirements were replaced while the assessment ran (a new JD was
    pasted); nothing was stored. Run the assessment again."""


@dataclass(frozen=True, slots=True)
class AssessmentRecord:
    assessment_id: int
    result: FitResult


def assess_posting(
    settings: Settings,
    llm_settings: LLMSettings,
    provider: LLMProvider,
    library: PromptLibrary,
    embedder: Embedder,
    posting_id: int,
    *,
    as_of: date,
    include_private: bool = False,
    engine: Engine | None = None,
) -> AssessmentRecord:
    """Run the fit assessment for ``posting_id`` and store it with its requirement matches.

    Database work happens in short transactions around the slow parts (every search is its
    own transaction), so no connection waits idle while the model thinks. ``as_of`` is the
    date tenure is measured to; ``include_private`` is ignored in demo mode.
    """
    include_private = include_private and not settings.demo_mode
    own_engine = engine is None
    engine = engine or make_engine(settings.database_url)
    try:
        with engine.connect() as conn:
            posting = jd_repo.get_posting(conn, posting_id)
            if posting is None:
                raise PostingNotFoundError(f"no job posting with id {posting_id}")
            if posting.jd_parse_status != "parsed":
                raise JDNotParsedError(
                    f"the job description is {posting.jd_parse_status}; "
                    "assess only after its requirements were parsed cleanly"
                )
            requirements = repo.list_requirements(conn, posting_id)
            roles = repo.list_roles(conn, include_private=include_private)
        if not requirements:
            raise NoRequirementsError("the posting has no parsed requirements yet")

        def find(query: str) -> list[SearchHit]:
            return search(
                settings,
                query,
                k=10,
                include_private=include_private,
                embedder=embedder,
                engine=engine,
            )

        with for_posting(posting_id):
            result = assess_fit(
                provider,
                library.load(JUDGE_PROMPT),
                library.load(SUMMARY_PROMPT),
                requirements,
                find,
                roles,
                model=llm_settings.main_model,
                as_of=as_of,
            )
        assessment_id: int | None = None
        try:
            with engine.begin() as conn:
                assessment_id = repo.insert_assessment(
                    conn,
                    posting_id,
                    overall_score=result.overall_score,
                    recommendation=result.recommendation,
                    summary=result.summary,
                    window=result.career_window,
                    recent_years=result.recent_years,
                    total_years=result.total_years,
                    model=result.model,
                    prompt_version=result.prompt_version,
                    used_private=include_private,
                    matches=result.matches,
                )
        except IntegrityError:
            pass  # the only foreign keys here point at the posting and its requirements
        if assessment_id is None:
            # raised outside the except block: the IntegrityError (it carries the SQL and its
            # parameters) is on neither __cause__ nor __context__
            raise RequirementsChangedError(
                "the posting's requirements changed during the assessment; run it again"
            )
        return AssessmentRecord(assessment_id, result)
    finally:
        if own_engine:
            engine.dispose()
