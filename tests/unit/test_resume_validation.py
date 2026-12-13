"""Planted fabrications are stopped and the reason is reported (P4-8, spec section 5).

The program validators run for real; the scripted model stands in for the claim judge and for the
resume writer. The graph tests show the same fabrication being fed back and, when the writer
keeps making it, ending in a failed run with nothing approvable.
"""

from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver

from jobagent.agents.claim import (
    BulletVerdict,
    ClaimSupportedJudge,
    ClaimVerdicts,
    JudgeChoice,
    StatementVerdict,
)
from jobagent.agents.resume import (
    DraftBullet,
    DraftEntry,
    DraftOutput,
    ResumeDeps,
    build_resume_graph,
    initial_state,
)
from jobagent.core.experience import ExperienceItem
from jobagent.core.validators import Bullet, Context, ResumeDraft
from jobagent.llm.fake import FakeProvider
from jobagent.llm.prompts import Prompt, PromptLibrary
from jobagent.render.typst import LayoutReport
from jobagent.services.resume_validation import compose, style_only

REPO = Path(__file__).resolve().parents[2]
LIBRARY = PromptLibrary(REPO / "prompts")

HONEST = "Rewrote the tracking API in Python with FastAPI, cutting p95 latency from 300 ms to 25 ms"

ITEMS = {
    "dfc-latency": ExperienceItem(
        id="dfc-latency",
        kind="achievement",
        org="Demo Freight",
        period_start="2020-03",
        text=HONEST + ".",
        metrics={"p95_latency_ms": [300, 25]},
        tags=["fastapi", "python"],
    ),
    "dfc-wip": ExperienceItem(
        id="dfc-wip",
        kind="project",
        org="Demo Freight",
        period_start="2024-01",
        status="in_progress",
        text="Building a route planner in Python.",
        tags=["python"],
    ),
}


def draft(*texts):
    return ResumeDraft(
        bullets=tuple(Bullet(text=t, source_item_ids=("dfc-latency",)) for t in texts)
    )


def run(*texts, judge=None, style=("no_em_dash",)):
    validate = compose(style_only(list(style)), judge)
    return validate(draft(*texts), ITEMS, Context())


def blocks(findings):
    return [(f.validator, f.bullet_index, f.message) for f in findings if f.level == "block"]


def test_an_honest_bullet_passes_the_code_checks():
    assert blocks(run(HONEST)) == []


def test_a_planted_number_is_blocked_and_named():
    found = blocks(
        run("Rewrote the tracking API in Python, cutting p95 latency from 300 ms to 5 ms")
    )
    assert found and found[0][0] == "numbers_grounded" and found[0][1] == 0
    assert "5" in found[0][2]


def test_a_planted_technology_is_blocked_and_named():
    found = blocks(run("Rewrote the tracking API in Python and deployed it on Kubernetes"))
    assert any(v == "tech_grounded" and "Kubernetes" in m for v, _, m in found)


def test_a_missing_source_is_blocked():
    d = ResumeDraft(bullets=(Bullet(text="Did a thing", source_item_ids=("ghost-item",)),))
    found = blocks(compose(style_only([]), None)(d, ITEMS, Context()))
    assert any(v == "source_exists" for v, _, _ in found)


def test_an_em_dash_is_blocked_by_the_users_style_rule():
    found = blocks(run("Rewrote the tracking API — cutting latency from 300 ms to 25 ms"))
    assert any(v == "no_em_dash" for v, _, _ in found)


def test_an_unfinished_project_presented_as_done_is_blocked():
    d = ResumeDraft(
        bullets=(Bullet(text="Built a route planner in Python", source_item_ids=("dfc-wip",)),)
    )
    found = blocks(compose(style_only([]), None)(d, ITEMS, Context()))
    assert any(v == "in_progress_marked" for v, _, _ in found)


def test_the_claim_judge_blocks_what_code_cannot_see():
    model = FakeProvider()
    claim = "Rewrote the tracking API in Python and made the whole team faster"
    model.register(
        ClaimVerdicts(
            bullets=[
                BulletVerdict(
                    bullet_index=0,
                    covers_full_bullet=True,
                    statements=[
                        StatementVerdict(
                            statement="rewrote the API",
                            verdict="YES",
                            evidence_item_ids=["dfc-latency"],
                            reason="stated",
                        ),
                        StatementVerdict(
                            statement="made the whole team faster",
                            verdict="NO",
                            evidence_item_ids=[],
                            reason="the source says nothing about a team",
                        ),
                    ],
                )
            ]
        )
    )
    judge = ClaimSupportedJudge(
        model,
        LIBRARY.load("claim_judge"),
        JudgeChoice("gpt-5-judge", False, False),
        generation_model="claude-sonnet-5-5",
    )
    found = blocks(run(claim, judge=judge))
    assert any(v == "claim_supported" and "team" in m for v, _, m in found)


# ---- through the graph ------------------------------------------------------------------------


def run_graph(bullet_text, *, validate):
    model = FakeProvider()
    model.register(
        DraftOutput(
            experience=[
                DraftEntry(
                    title="Backend Engineer",
                    organisation="Demo Freight",
                    period="2020 - 2022",
                    bullets=[DraftBullet(text=bullet_text, source_item_ids=["dfc-latency"])],
                )
            ]
        )
    )
    deps = ResumeDeps(
        provider=model,
        prompt=Prompt("resume_draft", "resume_draft.md", "x", "h"),
        model="claude-sonnet-5-5",
        validate=validate,
        render=lambda c: LayoutReport(1, 0.05, 10.5),
    )
    graph = build_resume_graph(deps, InMemorySaver())
    config = {"configurable": {"thread_id": "x"}}
    graph.invoke(
        initial_state(
            job={},
            profile={"name": "Ada"},
            items=ITEMS,
            ranked_ids=["dfc-latency"],
            education=[],
            career_window="recent_only",
        ),
        config,
    )
    return graph.get_state(config), model


def test_a_fabricated_number_never_reaches_approval_and_the_reason_is_reported():
    state, model = run_graph(
        "Rewrote the tracking API in Python, cutting p95 latency from 300 ms to 5 ms",
        validate=compose(style_only([]), None),
    )
    assert state.values["status"] == "failed" and state.next == ()
    assert state.values["approved_hash"] is None
    assert "numbers_grounded" in state.values["failure"] and "5" in state.values["failure"]
    # every retry told the writer which bullet was wrong and why
    assert "numbers_grounded" in model.calls[1].user_text


def test_an_honest_resume_reaches_approval_through_the_same_validators():
    state, _ = run_graph(
        HONEST,
        validate=compose(style_only(["no_em_dash"]), None),
    )
    assert state.next == ("approve",) and state.values["findings"] == []
