"""Everything that checks a resume draft, as one function for the resume graph (P4-8, plan D8).

Program validators (sources exist, numbers and technologies come from the sources, unfinished work
is marked, keywords covered), then the user's style rules that are enabled in the ``rule`` table,
then the ``claim_supported`` judge. The result is one list of findings, ordered by bullet.
"""

from collections.abc import Callable

from sqlalchemy import Engine

from jobagent.agents.claim import ClaimSupportedJudge
from jobagent.core.validators import (
    Context,
    Finding,
    ResumeDraft,
    SourceItems,
    Validator,
    run_program_validators,
)
from jobagent.core.validators.style_rules import run_style_rules
from jobagent.llm.base import LLMProvider
from jobagent.llm.prompts import PromptLibrary
from jobagent.services.claims import build_claim_judge
from jobagent.services.rules import run_enabled_style_rules
from jobagent.settings import LLMSettings


def compose(
    style: Callable[[ResumeDraft, SourceItems, Context], list[Finding]],
    judge: Validator | None,
) -> Validator:
    """Program validators, the style rules ``style`` runs, and the judge (when there is one)."""

    def validate(draft: ResumeDraft, items: SourceItems, context: Context) -> list[Finding]:
        findings = [
            *run_program_validators(draft, items, context),
            *style(draft, items, context),
        ]
        if judge is not None:
            findings.extend(judge(draft, items, context))
        return sorted(findings, key=lambda f: (f.bullet_index is None, f.bullet_index or 0))

    return validate


def build_validator(
    engine: Engine,
    provider: LLMProvider,
    library: PromptLibrary,
    settings: LLMSettings,
) -> Validator:
    """The validator for resumes written by ``settings.main_model``. Raises ``JudgeConfigError``
    when no judge different from the writing model can be chosen (it is never skipped)."""
    judge: ClaimSupportedJudge = build_claim_judge(provider, library, settings)
    return compose(
        lambda draft, items, context: run_enabled_style_rules(engine, draft, items, context),
        judge,
    )


def style_only(
    check_fns: list[str],
) -> Callable[[ResumeDraft, SourceItems, Context], list[Finding]]:
    """A style step with a fixed list of rule functions (tests, and runs without a database)."""
    return lambda draft, items, context: run_style_rules(draft, items, context, check_fns)
