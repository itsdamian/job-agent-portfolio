"""The claim_supported judge, built from the settings (plan D2, D8)."""

from jobagent.agents.claim import (
    PROMPT_NAME,
    ClaimSupportedJudge,
    JudgeConfigError,
    choose_judge,
)
from jobagent.llm.base import LLMProvider
from jobagent.llm.prompts import PromptLibrary
from jobagent.settings import LLMSettings

__all__ = ["JudgeConfigError", "build_claim_judge"]


def build_claim_judge(
    provider: LLMProvider, library: PromptLibrary, settings: LLMSettings
) -> ClaimSupportedJudge:
    """The judge for resumes written by ``settings.main_model``: ``JOBAGENT_JUDGE_MODEL`` if set,
    else the small model (reported in every report). Raises ``JudgeConfigError`` when no model
    different from the generating one is available."""
    choice = choose_judge(settings.main_model, settings.judge_model, settings.small_model)
    return ClaimSupportedJudge(
        provider, library.load(PROMPT_NAME), choice, generation_model=settings.main_model
    )
