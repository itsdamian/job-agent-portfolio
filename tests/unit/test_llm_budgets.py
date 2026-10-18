"""Every LLM call site: its effort and max_tokens, and why the limit is enough.

Thinking tokens count against max_tokens, and a cut-off answer is thrown away (the screening
reasons were cut off for two thirds of the postings in the first real import: Haiku thought for
450-600 tokens at the default effort, the limit was 300). The "measured" numbers below come from
real calls on realistic input (Task 25f: fixture JDs, the demo experience, fake alert emails with
long tracking links); a limit must stay a safe multiple of the worst case the code allows.
"""

import pytest

from jobagent.agents import claim, fit, parse, screen
from jobagent.ingest.parsers import fallback

# site: (effort, limit, output tokens per unit measured, most units the code allows, headroom)
SITES = {
    # Opus, low effort: 19 requirements took 1,050 tokens
    "parse_jd": ("low", parse.MAX_TOKENS, 55, parse.MAX_REQUIREMENTS, 2.0),
    # Opus, medium effort: 19 requirements took 2,430 tokens (the judge answers for all of them)
    "fit_judge": ("medium", fit.JUDGE_MAX_TOKENS, 130, parse.MAX_REQUIREMENTS, 2.0),
    # Opus, medium effort: 300-350 tokens for a summary
    "fit_summary": ("medium", fit.SUMMARY_MAX_TOKENS, 350, 1, 5.0),
    # Haiku, low effort: 25 jobs took 3,460 tokens and 50 jobs 6,900 (long tracking links)
    "alert_fallback": ("low", fallback.MAX_TOKENS, 140, fallback.MAX_JOBS, 1.5),
    # Haiku, low effort: ten two-clause bullets took 3,300-4,700 tokens
    "claim_judge": ("low", claim.MAX_TOKENS, 470, claim.CHUNK, 2.5),
    # Haiku, low effort: one sentence is about 70 tokens; at the default effort it thinks first
    "screen_reason": (screen.EFFORT, screen.MAX_TOKENS, 70, 1, 10.0),
}


@pytest.mark.parametrize("site", SITES)
def test_the_limit_is_a_safe_multiple_of_the_largest_answer_the_code_allows(site):
    _, limit, per_unit, units, headroom = SITES[site]

    assert limit >= per_unit * units * headroom, site


def test_the_small_tasks_do_not_think_before_answering():
    # "low" effort kept Haiku from writing a thinking block; Opus is asked to judge, so it may
    assert [SITES[s][0] for s in ("screen_reason", "alert_fallback", "claim_judge")] == ["low"] * 3


def test_the_claim_judge_limit_is_the_chunk_not_the_whole_resume():
    assert claim.CHUNK * 470 * 2.5 <= claim.MAX_TOKENS
    assert claim.MAX_BULLETS > claim.CHUNK  # a full resume takes several calls
