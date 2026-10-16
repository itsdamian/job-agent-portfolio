"""Validators that are plain code (spec section 5, plan D8).

Each is a pure function ``(ResumeDraft, SourceItems, Context) -> list[Finding]``. They check
what code can check; the semantic check (claim_supported) is the LLM judge's job and the user's
style rules are in ``style_rules`` (listed in the ``rule`` table). ``run_program_validators`` runs
the five fixed ones and returns the findings ordered by bullet.
"""

from .in_progress_marked import in_progress_marked
from .keyword_coverage import keyword_coverage
from .numbers_grounded import numbers_grounded
from .source_exists import source_exists
from .tech_grounded import tech_grounded
from .types import (
    Bullet,
    Context,
    Finding,
    Level,
    ResumeDraft,
    RoleHeading,
    SourceItems,
    Validator,
)

PROGRAM_VALIDATORS: dict[str, Validator] = {
    "source_exists": source_exists,
    "numbers_grounded": numbers_grounded,
    "tech_grounded": tech_grounded,
    "in_progress_marked": in_progress_marked,
    "keyword_coverage": keyword_coverage,
}


def run_program_validators(
    draft: ResumeDraft, items: SourceItems, context: Context | None = None
) -> list[Finding]:
    """Every program validator on the draft; resume-wide findings come last."""
    context = context or Context()
    findings = [f for check in PROGRAM_VALIDATORS.values() for f in check(draft, items, context)]
    return sorted(findings, key=lambda f: (f.bullet_index is None, f.bullet_index or 0))


__all__ = [
    "PROGRAM_VALIDATORS",
    "Bullet",
    "Context",
    "Finding",
    "Level",
    "ResumeDraft",
    "RoleHeading",
    "SourceItems",
    "Validator",
    "run_program_validators",
]
