"""Every LLM call site: its effort and max_tokens, and why the limit is enough.

Thinking tokens count against max_tokens, and a cut-off answer is thrown away (the screening
reasons were cut off for two thirds of the postings in the first real import: Haiku thought for
450-600 tokens at the default effort, the limit was 300). The "measured" numbers below come from
real calls on realistic input (Task 25f: fixture JDs, the demo experience, fake alert emails with
long tracking links); a limit must stay a safe multiple of the worst case the code allows.

Token use differs between model families, so the measurements are kept per family. A site's
limit has to hold for the family of the model it runs on by default, and for every other family
that has numbers (so switching a model with one environment variable stays safe).

Sonnet and Opus were measured on the whole flow in task P5b (2026-12-15: five demo JDs, the demo
experience, real answers from the API; see specs/portfolio-fork-ready/progress.md). A first run of
the resume draft with an 8,000-token limit was cut off at exactly 8,000 output tokens: the model
had spent them thinking about line counts, which is why revisions now run at low effort.
"""

import pytest

from jobagent.agents import claim, fit, parse, resume, screen
from jobagent.core.resume import MAX_BULLETS_PER_ENTRY, MAX_ENTRIES
from jobagent.ingest.parsers import fallback
from jobagent.settings import LLMSettings

# site: (effort, limit, most units the code allows, headroom, which setting names its model)
SITES = {
    "parse_jd": ("low", parse.MAX_TOKENS, parse.MAX_REQUIREMENTS, 2.0, "main"),
    "fit_judge": ("medium", fit.JUDGE_MAX_TOKENS, parse.MAX_REQUIREMENTS, 2.0, "main"),
    "fit_summary": ("medium", fit.SUMMARY_MAX_TOKENS, 1, 5.0, "main"),
    # the largest draft the schema allows: every entry full of bullets
    "resume_draft": (
        "medium",
        resume.MAX_TOKENS,
        MAX_ENTRIES * MAX_BULLETS_PER_ENTRY,
        2.0,
        "main",
    ),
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
    # medium effort: 2,173-2,242 tokens for 18-21 bullets, thinking included (about 110 each)
    "resume_draft": 120,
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
    "sonnet": {
        # low effort: 582-623 tokens for 6-11 requirements
        "parse_jd": 62,
        # medium effort: 926-1,018 tokens for 10 requirements
        "fit_judge": 105,
        # medium effort: 300-356 tokens
        "fit_summary": 360,
        # medium effort: 1,187-2,203 tokens for 14-21 bullets; low effort for revisions
        "resume_draft": 120,
    },
}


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


def test_sonnet_has_its_own_measurements_not_copies_of_opus():
    assert set(PER_UNIT["sonnet"]) == set(OPUS)
    assert PER_UNIT["sonnet"] != OPUS


def test_the_small_tasks_do_not_think_before_answering():
    # "low" effort kept Haiku from writing a thinking block; the main model is asked to judge,
    # so it may think
    assert [SITES[s][0] for s in ("screen_reason", "alert_fallback", "claim_judge")] == ["low"] * 3


def test_the_claim_judge_limit_is_the_chunk_not_the_whole_resume():
    assert claim.CHUNK * HAIKU["claim_judge"] * 2.5 <= claim.MAX_TOKENS
    assert claim.MAX_BULLETS > claim.CHUNK  # a full resume takes several calls


# What was measured (task P5b), as lower bounds: a number below one of these would make the limits
# and the cost estimate smaller than what real calls were seen to use.
MEASURED_OUTPUT_PER_UNIT = {
    "parse_jd": 55,
    "fit_judge": 100,
    "fit_summary": 300,
    "resume_draft": 110,
}


@pytest.mark.parametrize("fam", ["opus", "sonnet"])
def test_the_numbers_are_not_below_what_was_measured(fam):
    for site, floor in MEASURED_OUTPUT_PER_UNIT.items():
        assert PER_UNIT[fam][site] >= floor, (fam, site)


def test_the_flow_estimate_covers_what_real_runs_used():
    from decimal import Decimal

    from jobagent.core.pricing import PriceTable
    from jobagent.services import budget

    steps = {s.name: s for s in budget.FLOW_STEPS}
    # per call, rounded up from the measured averages (parse 2.2k/0.6k, judge 7.6k/1.0k,
    # summary 1.7k/0.3k, draft 9.7k/2.2k, claim judge 3.4k/1.7k)
    floor = {
        "parse_jd": (2_200, 600),
        "judge_requirements": (7_600, 1_000),
        "assessment_summary": (1_700, 300),
        "resume_draft": (9_700, 2_200),
        "claim_judge": (3_400, 1_700),
    }
    for name, (tokens_in, tokens_out) in floor.items():
        assert steps[name].input_tokens >= tokens_in and steps[name].output_tokens >= tokens_out
    # the most calls a successful run made: 3 drafts, 8 judge rounds (22 calls in all in 4 runs)
    assert steps["resume_draft"].max_calls >= 3 and steps["claim_judge"].max_calls >= 8
    llm = LLMSettings(main_model="claude-sonnet-5-5", judge_model="claude-haiku-5-5")
    worst = budget.estimate_prepare(PriceTable(), llm)
    assert Decimal("0.30") <= worst <= Decimal("0.60")  # about twice the 0.17-0.25 that runs cost
