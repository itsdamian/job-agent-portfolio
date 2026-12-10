"""Every LLM call site: its effort and max_tokens, and why the limit is enough.

Thinking tokens count against max_tokens, and a cut-off answer is thrown away (the screening
reasons were cut off for two thirds of the postings in the first real import: Haiku thought for
450-600 tokens at the default effort, the limit was 300). The "measured" numbers below come from
real calls on realistic input (Task 25f: fixture JDs, the demo experience, fake alert emails with
long tracking links); a limit must stay a safe multiple of the worst case the code allows.

Token use differs between model families, so the measurements are kept per family. A site's
limit has to hold for the family of the model it runs on by default, and for every other family
that has numbers (so switching a model with one environment variable stays safe).

PROVISIONAL: the main model's default is now Sonnet, whose numbers have not been measured yet.
They are copies of the Opus measurements and listed in PROVISIONAL; task P5b-1 measures them on
the real flow and empties that set.
"""

import pytest

from jobagent.agents import claim, fit, parse, screen
from jobagent.ingest.parsers import fallback
from jobagent.settings import LLMSettings

# site: (effort, limit, most units the code allows, headroom, which setting names its model)
SITES = {
    "parse_jd": ("low", parse.MAX_TOKENS, parse.MAX_REQUIREMENTS, 2.0, "main"),
    "fit_judge": ("medium", fit.JUDGE_MAX_TOKENS, parse.MAX_REQUIREMENTS, 2.0, "main"),
    "fit_summary": ("medium", fit.SUMMARY_MAX_TOKENS, 1, 5.0, "main"),
    "alert_fallback": ("low", fallback.MAX_TOKENS, fallback.MAX_JOBS, 1.5, "small"),
    "claim_judge": (
        "low",
        claim.MAX_TOKENS,
        claim.CHUNK,
        2.5,
        "small",
    ),  # the judge: small stands in
    "screen_reason": (screen.EFFORT, screen.MAX_TOKENS, 1, 10.0, "small"),
}

# Output tokens per unit, measured, per model family.
OPUS = {
    # low effort: 19 requirements took 1,050 tokens
    "parse_jd": 55,
    # medium effort: 19 requirements took 2,430 tokens (the judge answers for all of them)
    "fit_judge": 130,
    # medium effort: 300-350 tokens for a summary
    "fit_summary": 350,
}
HAIKU = {
    # low effort: 25 jobs took 3,460 tokens and 50 jobs 6,900 (long tracking links)
    "alert_fallback": 140,
    # low effort: ten two-clause bullets took 3,300-4,700 tokens
    "claim_judge": 470,
    # low effort: one sentence is about 70 tokens; at the default effort it thinks first
    "screen_reason": 70,
}
PER_UNIT = {
    "opus": OPUS,
    "haiku": HAIKU,
    # PROVISIONAL (see the module docstring): Opus's numbers until P5b-1 measures Sonnet.
    "sonnet": dict(OPUS),
}
PROVISIONAL = {("sonnet", site) for site in OPUS}


def family(model: str) -> str:
    for name in ("opus", "sonnet", "haiku"):
        if f"-{name}-" in model:
            return name
    raise AssertionError(f"no model family for {model!r}")


def default_family(role: str) -> str:
    settings = LLMSettings()
    return family(settings.main_model if role == "main" else settings.small_model)


CASES = [(site, fam) for site in SITES for fam in PER_UNIT if site in PER_UNIT[fam]]


@pytest.mark.parametrize(("site", "fam"), CASES)
def test_the_limit_is_a_safe_multiple_of_the_largest_answer_the_code_allows(site, fam):
    _, limit, units, headroom, _ = SITES[site]

    assert limit >= PER_UNIT[fam][site] * units * headroom, (site, fam)


@pytest.mark.parametrize("site", SITES)
def test_every_site_has_numbers_for_the_family_of_its_default_model(site):
    role = SITES[site][4]

    assert site in PER_UNIT[default_family(role)], (
        f"{site} runs on the default {role} model, whose family has no measurement for it"
    )


def test_the_default_models_are_the_ones_the_numbers_were_made_for():
    assert default_family("main") == "sonnet" and default_family("small") == "haiku"


def test_unmeasured_numbers_are_listed_so_they_cannot_pass_as_measured():
    # Task P5b-1 measures Sonnet on the real flow and then empties PROVISIONAL.
    assert PROVISIONAL == {
        ("sonnet", "parse_jd"),
        ("sonnet", "fit_judge"),
        ("sonnet", "fit_summary"),
    }
    assert all(PER_UNIT[fam][site] == OPUS[site] for fam, site in PROVISIONAL)


def test_the_small_tasks_do_not_think_before_answering():
    # "low" effort kept Haiku from writing a thinking block; the main model is asked to judge,
    # so it may think
    assert [SITES[s][0] for s in ("screen_reason", "alert_fallback", "claim_judge")] == ["low"] * 3


def test_the_claim_judge_limit_is_the_chunk_not_the_whole_resume():
    assert claim.CHUNK * HAIKU["claim_judge"] * 2.5 <= claim.MAX_TOKENS
    assert claim.MAX_BULLETS > claim.CHUNK  # a full resume takes several calls
