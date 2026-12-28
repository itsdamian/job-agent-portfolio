"""Sample postings for trying the app without Gmail: ``jobagent demo load``.

They go through the same cleaning as an alert email's jobs and the real first-pass screening, with
template reasons: no model is called, so loading them costs nothing.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import yaml
from pydantic import BaseModel
from sqlalchemy import Engine

from jobagent.ingest.parsers.base import AlertJob
from jobagent.llm.base import Effort, LLMConfigError, LLMProvider, StructuredResult, UserBlock
from jobagent.llm.prompts import prompt_library
from jobagent.retrieval.embedder import EmbedderError, embedder_from_settings
from jobagent.services.ingest import prepare_jobs
from jobagent.services.screening import screen_postings
from jobagent.settings import LLMSettings, Settings
from jobagent.storage.db import make_engine
from jobagent.storage.repos import experience as experience_repo
from jobagent.storage.repos import ingest as repo

DEFAULT_FILE = Path("seed/demo/postings.yaml")
SOURCE = "demo"


class DemoError(Exception):
    """Nothing was loaded; the message says why."""


@dataclass(frozen=True, slots=True)
class DemoResult:
    loaded: int
    filtered_out: int


class _NoModel(LLMProvider):
    """Stands in for the model, so screening writes its template reasons."""

    def structured[T: BaseModel](
        self,
        system: str,
        user_blocks: Sequence[UserBlock],
        schema: type[T],
        *,
        model: str,
        effort: Effort | None = None,
        max_tokens: int,
    ) -> StructuredResult[T]:
        raise LLMConfigError("sample postings are screened without a model")


def read_jobs(path: Path) -> list[AlertJob]:
    try:
        entries = yaml.safe_load(path.read_text(encoding="utf-8"))
        return [
            AlertJob(
                title=e["title"],
                company=e["company"],
                url=f"https://example.com/jobs/{number}",
                location=e.get("location"),
                salary_text=e.get("salary"),
                snippet=e.get("snippet"),
            )
            for number, e in enumerate(entries, start=1)
        ]
    except OSError:
        raise DemoError(f"cannot read {path}") from None
    except (yaml.YAMLError, KeyError, TypeError, AttributeError):
        raise DemoError(f"{path} is not a list of postings with a title and a company") from None


def load_demo_postings(
    settings: Settings,
    llm_settings: LLMSettings,
    path: Path = DEFAULT_FILE,
    *,
    engine: Engine | None = None,
) -> DemoResult:
    """Store the sample postings and screen them, only into an empty job list: they cannot be
    told apart from real ones on screen, and there is no command that removes them."""
    jobs = prepare_jobs(read_jobs(path), SOURCE)
    try:
        embedder = embedder_from_settings(settings)
        embedder.info()  # before storing anything: without the embedder they could not be screened
    except EmbedderError as exc:
        raise DemoError(f"embedder: {exc}; nothing was loaded") from None
    own_engine = engine is None
    engine = engine or make_engine(settings.database_url)
    try:
        # the import's lock, held until the samples are screened: an import must neither fill the
        # list between the check and the insert, nor pick up unscreened samples (with a real model)
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as lock:
            if not repo.try_lock(lock):
                raise DemoError("an import is running; try again when it has finished")
            try:
                with engine.begin() as conn:
                    if repo.has_postings(conn):
                        raise DemoError(
                            "there are postings already: sample postings go into an empty list only"
                        )
                    if not experience_repo.list_active_items(conn, include_private=False):
                        raise DemoError(
                            "no experience imported yet: run `jobagent experience import` first, "
                            "or the sample postings get meaningless scores"
                        )
                    ids = [
                        repo.insert_posting(conn, replace(job, alert_email_id=None)) for job in jobs
                    ]
                try:
                    summary = screen_postings(
                        settings,
                        llm_settings,
                        _NoModel(),
                        prompt_library(llm_settings),
                        embedder,
                        ids,
                        engine=engine,
                    )
                except BaseException:
                    # an unscreened sample left behind would later be screened with a real model
                    with engine.begin() as conn:
                        repo.delete_postings(conn, ids)
                    raise
            finally:
                repo.unlock(lock)
        return DemoResult(len(ids), summary.filtered_out)
    finally:
        if own_engine:
            engine.dispose()
