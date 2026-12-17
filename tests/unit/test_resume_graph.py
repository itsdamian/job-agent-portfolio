"""The resume graph (P4-7): every route, with a scripted model and stub validators/renderer.

The checkpointer is in memory here; tests/integration/test_resume_graph_postgres.py resumes a
paused run from a different connection to show the Postgres checkpointer does the same.
"""

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from jobagent.agents.resume import (
    MAX_LAYOUT_TRIES,
    MAX_REVISIONS,
    DraftBullet,
    DraftEntry,
    DraftOutput,
    ResumeDeps,
    build_resume_graph,
    initial_state,
)
from jobagent.core.experience import ExperienceItem
from jobagent.core.resume import ResumeContent, ResumeEntry
from jobagent.core.validators import Finding
from jobagent.llm.base import LLMRefusalError, LLMResponseError
from jobagent.llm.fake import FakeProvider
from jobagent.llm.prompts import Prompt
from jobagent.render.typst import LayoutReport

PROMPT = Prompt("resume_draft", "resume_draft.md", "Write a resume.", "abc123")


def item(id_, text="Cut import time from 40 to 12 minutes.", kind="achievement"):
    return ExperienceItem(
        id=id_,
        kind=kind,
        org="Acme",
        period_start="2021-01",
        text=text,
        tags=["python"],
        metrics={"a": [40, 12]} if kind == "achievement" else {},
    )


ITEMS = {
    "acme-import": item("acme-import"),
    "acme-role": item("acme-role", "Backend engineer.", "role"),
}


def draft(text="Cut the nightly import from 40 to 12 minutes", entries=1, *, ids=("acme-import",)):
    return DraftOutput(
        headline="Backend engineer",
        skills=["Python"],
        experience=[
            DraftEntry(
                title=f"Backend Engineer {n}",
                organisation="Acme",
                period="2021 - 2023",
                bullets=[DraftBullet(text=text, source_item_ids=list(ids))],
            )
            for n in range(entries)
        ],
    )


def report(**kw):
    base = dict(pages=1, foot_whitespace=0.05, body_pt=10.5)
    base.update(kw)
    problems = kw.pop("problems", ())
    return LayoutReport(**{**base, "problems": tuple(problems)})


class Harness:
    def __init__(self, *, validate=None, render=None):
        self.model = FakeProvider()
        self.validate_calls = 0
        self.render_calls = 0
        self._validate = validate or (lambda d, i, c: [])
        self._render = render or (lambda c: report())
        deps = ResumeDeps(
            provider=self.model,
            prompt=PROMPT,
            model="claude-sonnet-5-5",
            validate=self._counting_validate,
            render=self._counting_render,
        )
        self.graph = build_resume_graph(deps, InMemorySaver())
        self.config = {"configurable": {"thread_id": "t1"}}

    def _counting_validate(self, d, i, c):
        self.validate_calls += 1
        return self._validate(d, i, c)

    def _counting_render(self, c):
        self.render_calls += 1
        return self._render(c)

    def start(self):
        state = initial_state(
            job={"title": "Backend Engineer", "company": "Initech", "hard_keywords": ["python"]},
            profile={"name": "Ada Lovelace", "contact": ["ada@example.com"]},
            items=ITEMS,
            ranked_ids=["acme-import"],
            education=[ResumeEntry(title="BSc Maths", organisation="Uni")],
            career_window="recent_only",
        )
        return self.graph.invoke(state, self.config)

    def resume(self, **answer):
        return self.graph.invoke(Command(resume=answer), self.config)

    def state(self):
        return self.graph.get_state(self.config)

    @property
    def paused(self):
        return self.state().next == ("approve",)


def block(msg="bad", index=0):
    return Finding("numbers_grounded", index, "block", msg)


def test_a_clean_draft_goes_straight_to_approval_and_nothing_is_approved_yet():
    h = Harness()
    h.model.register(draft())
    h.start()
    assert h.paused
    values = h.state().values
    assert values["status"] == "working"  # not approved by anything but a person
    assert values["approved_hash"] is None
    assert h.state().tasks[0].interrupts[0].value["can_approve"] is True
    assert (h.validate_calls, h.render_calls) == (1, 1)
    # the program, not the model, supplies the name, contact and education
    content = ResumeContent.model_validate(values["content"])
    assert content.name == "Ada Lovelace" and content.education[0].title == "BSc Maths"


def test_approve_ends_the_run_approved_with_the_content_hash():
    h = Harness()
    h.model.register(draft())
    h.start()
    h.resume(action="approve")
    values = h.state().values
    assert values["status"] == "approved"
    assert values["approved_hash"] == ResumeContent.model_validate(values["content"]).content_hash()
    assert h.state().next == ()


def test_a_blocked_draft_is_sent_back_with_the_reasons_then_passes():
    answers = iter([[block("the number 99 is not in the sources")], []])
    h = Harness(validate=lambda d, i, c: next(answers))
    h.model.register(draft("Cut it to 99 minutes"), times=1)
    h.model.register(draft())
    h.start()
    assert h.paused and h.state().values["revisions"] == 1
    second_call = h.model.calls[1].user_text
    assert "the number 99 is not in the sources" in second_call
    assert "Cut it to 99 minutes" in second_call  # the bullet is named so the model can fix it


def test_warnings_do_not_send_the_draft_back():
    h = Harness(validate=lambda d, i, c: [Finding("claim_supported", None, "warn", "judge note")])
    h.model.register(draft())
    h.start()
    assert h.paused and len(h.model.calls) == 1
    assert h.state().values["findings"][0]["level"] == "warn"


def test_validation_that_never_passes_fails_after_the_revision_limit():
    h = Harness(validate=lambda d, i, c: [block("fabricated number")])
    h.model.register(draft())
    h.start()
    values = h.state().values
    assert values["status"] == "failed"
    assert (
        "still failing validation after" in values["failure"]
        and "fabricated number" in values["failure"]
    )
    assert len(h.model.calls) == MAX_REVISIONS + 1
    assert h.state().next == ()  # nothing to approve


def test_an_overflowing_page_drops_entries_and_the_font_is_never_touched():
    sizes = []

    def render(content):
        n = len(content.experience)
        sizes.append(n)
        return report(pages=2, problems=["2 pages"], foot_whitespace=0.0) if n > 2 else report()

    h = Harness(render=render)
    h.model.register(draft(entries=4), contains='"entries": 4')
    h.model.register(draft(entries=3), contains='"entries": 3')
    h.model.register(draft(entries=2), contains='"entries": 2')
    h.start()
    assert sizes == [4, 3, 2] and h.paused
    assert h.state().values["layout_tries"] == 2
    assert "exactly one page" in h.model.calls[1].user_text
    assert all(c.max_tokens > 0 for c in h.model.calls)


def test_a_page_that_is_too_empty_asks_for_more():
    reports = iter([report(foot_whitespace=0.5, problems=["50% empty"]), report()])
    h = Harness(render=lambda c: next(reports))
    h.model.register(draft(entries=4), contains='"entries": 4')
    h.model.register(draft(entries=5), contains='"entries": 5')
    h.start()
    assert h.paused
    asked = h.model.calls[1].user_text
    assert "50% empty at the bottom" in asked and "add about 24 more lines" in asked
    assert "Items you have not used yet: acme-import" not in asked  # that one is already cited


def test_a_layout_that_never_fits_fails_after_the_limit():
    h = Harness(render=lambda c: report(pages=2, problems=["2 pages"]))
    h.model.register(draft())
    h.start()
    values = h.state().values
    assert values["status"] == "failed" and "layout still failed" in values["failure"]
    assert values["layout_tries"] == MAX_LAYOUT_TRIES
    assert h.state().next == ()


def test_a_missing_glyph_is_fed_back_to_the_model():
    reports = iter([report(missing_glyphs="X", problems=["no font has a glyph for: X"]), report()])
    h = Harness(render=lambda c: next(reports))
    h.model.register(draft())
    h.start()
    assert h.paused and "These characters cannot be printed: X" in h.model.calls[1].user_text


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (LLMRefusalError("p", "refusal"), "declined"),
    ],
)
def test_a_refusal_fails_the_run(error, expected):
    h = Harness()
    h.model.register(error, schema=DraftOutput)
    h.start()
    assert h.state().values["status"] == "failed" and expected in h.state().values["failure"]


def test_an_unusable_answer_is_retried_once_then_fails():
    h = Harness()
    h.model.register(LLMResponseError("p", "not json"), schema=DraftOutput)
    h.start()
    assert h.state().values["status"] == "failed"
    assert len(h.model.calls) == 2


def test_an_answer_that_breaks_a_limit_is_retried_with_the_reason():
    # the schema already holds the model to the limits; a provider that does not enforce it can
    # still hand back too much, and the content type is the last line of defence
    too_many = DraftOutput.model_construct(
        headline=None,
        skills=[],
        experience=[
            DraftEntry.model_construct(
                title="T",
                organisation=None,
                period=None,
                bullets=[DraftBullet(text="x", source_item_ids=["a-b"])] * 8,
            )
        ],
    )
    h = Harness()
    h.model.register(too_many, times=1)
    h.model.register(draft())
    h.start()
    assert h.paused and "broke a limit" in h.model.calls[1].user_text


def test_the_draft_schema_stops_a_model_from_going_over_the_limits():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        DraftEntry(title="T", bullets=[DraftBullet(text="x", source_item_ids=["a-b"])] * 7)
    with pytest.raises(ValidationError):
        DraftOutput(skills=[str(n) for n in range(25)], experience=[draft().experience[0]])


def test_without_items_the_run_fails_before_asking_the_model():
    h = Harness()
    state = initial_state(
        job={},
        profile={"name": "A"},
        items={},
        ranked_ids=[],
        education=[],
        career_window="recent_only",
    )
    h.graph.invoke(state, h.config)
    assert h.state().values["status"] == "failed" and h.model.calls == []


# ---- approve: edit and rewrite ----------------------------------------------------------------


def edited(text):
    base = ResumeContent.model_validate(
        {
            "name": "Ada Lovelace",
            "experience": [
                {
                    "title": "Backend Engineer 0",
                    "bullets": [{"text": text, "source_item_ids": ["acme-import"]}],
                }
            ],
        }
    )
    return base.model_dump(mode="json")


def test_an_edit_is_validated_again_and_returns_for_approval():
    h = Harness()
    h.model.register(draft())
    h.start()
    h.resume(action="edit", content=edited("Cut the import to 12 minutes"))
    assert h.paused
    assert (h.validate_calls, h.render_calls) == (2, 2)
    shown = ResumeContent.model_validate(h.state().values["content"])
    assert shown.bullets()[0].text == "Cut the import to 12 minutes"
    assert len(h.model.calls) == 1  # an edit never asks the model again


def test_an_edit_that_fails_validation_cannot_be_approved():
    h = Harness(
        validate=lambda d, i, c: [block("number 7 is invented")] if "7" in d.bullets[0].text else []
    )
    h.model.register(draft())
    h.start()
    h.resume(action="edit", content=edited("Cut the import by 7 minutes"))
    assert h.paused
    payload = h.state().tasks[0].interrupts[0].value
    assert payload["can_approve"] is False and payload["findings"][0]["level"] == "block"
    assert h.render_calls == 1  # a blocked edit is not rendered

    h.resume(action="approve")  # refused: still waiting, nothing approved
    assert h.paused and h.state().values["status"] != "approved"
    assert "cannot be approved" in h.state().tasks[0].interrupts[0].value["notice"]

    h.resume(action="edit", content=edited("Cut the import to 12 minutes"))
    h.resume(action="approve")
    assert h.state().values["status"] == "approved"


def test_an_edit_that_breaks_the_page_cannot_be_approved_and_is_not_trimmed():
    h = Harness(
        render=lambda c: (
            report(pages=2, problems=["2 pages"]) if "long" in c.bullets()[0].text else report()
        )
    )
    h.model.register(draft())
    h.start()
    h.resume(action="edit", content=edited("a long long bullet"))
    payload = h.state().tasks[0].interrupts[0].value
    assert payload["can_approve"] is False and len(h.model.calls) == 1
    h.resume(action="approve")
    assert h.state().values["status"] != "approved"


def test_an_invalid_edit_is_refused_with_a_notice_and_the_old_content_stays():
    h = Harness()
    h.model.register(draft())
    h.start()
    before = h.state().values["content"]
    h.resume(action="edit", content={"name": ""})
    assert h.paused and h.state().values["content"] == before
    assert "the edit is not valid" in h.state().tasks[0].interrupts[0].value["notice"]


def test_a_rewrite_asks_the_model_again_with_the_note():
    h = Harness()
    h.model.register(draft(), times=1)
    h.model.register(draft("Cut the import from 40 to 12 minutes with batching"))
    h.start()
    h.resume(action="rewrite", note="lead with the performance work")
    assert h.paused and len(h.model.calls) == 2
    assert "lead with the performance work" in h.model.calls[1].user_text
    assert h.state().values["revisions"] == 0


def test_an_unknown_action_changes_nothing():
    h = Harness()
    h.model.register(draft())
    h.start()
    h.resume(action="shrug")
    assert h.paused and h.state().values["status"] != "approved"


def test_a_run_stops_when_it_has_used_the_money_reserved_for_it():
    h = Harness()
    h.model.register(draft())
    allowed = iter([True, False])  # the first draft may run; the next round may not
    h.graph = build_resume_graph(
        ResumeDeps(
            provider=h.model, prompt=PROMPT, model="claude-sonnet-5-5",
            validate=lambda d, i, c: [block("bad")], render=lambda c: report(),
            within_budget=lambda: next(allowed, False),
        ),
        InMemorySaver(),
    )  # fmt: skip
    h.start()
    values = h.state().values
    assert values["status"] == "failed" and "used up the money" in values["failure"]
    assert len(h.model.calls) == 1


def test_an_edit_that_runs_out_of_money_keeps_the_draft_and_cannot_be_approved():
    h = Harness()
    h.model.register(draft())
    h.start()
    ok = {"value": True}
    h.graph = build_resume_graph(
        ResumeDeps(
            provider=h.model, prompt=PROMPT, model="claude-sonnet-5-5",
            validate=lambda d, i, c: [], render=lambda c: report(),
            within_budget=lambda: ok["value"],
        ),
        h.graph.checkpointer,
    )  # fmt: skip
    ok["value"] = False
    h.resume(action="edit", content=edited("Cut the import to 12 minutes"))
    assert h.paused
    payload = h.state().tasks[0].interrupts[0].value
    assert payload["can_approve"] is False and payload["findings"][0]["validator"] == "budget"


def test_a_retry_shows_the_model_the_draft_it_is_asked_to_change():
    h = Harness()
    h.model.register(draft("Cut the nightly import from 40 to 12 minutes"), times=1)
    h.model.register(draft("Cut the import from 40 to 12 minutes with batching"))
    reports = iter([report(foot_whitespace=0.4, problems=["40% empty"]), report()])
    h.graph = build_resume_graph(
        ResumeDeps(
            provider=h.model, prompt=PROMPT, model="claude-sonnet-5-5",
            validate=lambda d, i, c: [], render=lambda c: next(reports),
        ),
        InMemorySaver(),
    )  # fmt: skip
    h.start()
    first, second = h.model.calls[0].user_text, h.model.calls[1].user_text
    assert "previous_draft" not in first
    assert "previous_draft" in second and "Cut the nightly import from 40 to 12 minutes" in second


def test_thinking_effort_follows_who_asked_for_the_draft():
    h = Harness()
    h.model.register(draft("Cut the nightly import from 40 to 12 minutes"), times=1)
    h.model.register(draft("Cut the import from 40 to 12 minutes with batching"), times=1)
    h.model.register(draft("A different draft of the same work in other words entirely"))
    reports = iter([report(foot_whitespace=0.4, problems=["40% empty"]), report(), report()])
    h.graph = build_resume_graph(
        ResumeDeps(
            provider=h.model, prompt=PROMPT, model="claude-sonnet-5-5",
            validate=lambda d, i, c: [], render=lambda c: next(reports),
        ),
        InMemorySaver(),
    )  # fmt: skip
    h.start()
    h.resume(action="rewrite", note="a different approach")
    efforts = [c.effort for c in h.model.calls]
    # first draft: full effort; the layout retry changes a draft on the page: low;
    # a rewrite asked for by a person is a new draft: full effort again
    assert efforts == ["medium", "low", "medium"]


def test_the_page_feedback_lists_the_items_not_used_yet_and_only_achievements_and_projects():
    items = {
        **ITEMS,
        "acme-extra": item("acme-extra", "Built a billing report in SQL."),
        "acme-side": item("acme-side", "Open-source side work.", "project"),
        "acme-skill": item("acme-skill", "Knows Python well.", "skill"),
    }
    model = FakeProvider()
    model.register(draft(), times=1)
    model.register(draft())
    reports = iter([report(foot_whitespace=0.4, problems=["40% empty"]), report()])
    graph = build_resume_graph(
        ResumeDeps(
            provider=model, prompt=PROMPT, model="claude-sonnet-5-5",
            validate=lambda d, i, c: [], render=lambda c: next(reports),
        ),
        InMemorySaver(),
    )  # fmt: skip
    graph.invoke(
        initial_state(
            job={}, profile={"name": "A"}, items=items,
            ranked_ids=["acme-import", "acme-extra", "acme-side", "acme-skill", "acme-role"],
            education=[], career_window="recent_only",
        ),
        {"configurable": {"thread_id": "t"}},
    )  # fmt: skip
    asked = model.calls[1].user_text
    assert "Items you have not used yet: acme-extra, acme-side." in asked
    assert "acme-skill" not in asked.split("Items you have not used yet:")[1].split(".")[0]


def test_a_badly_shaped_answer_is_described_to_the_model_on_the_retry():
    h = Harness()
    h.model.register(
        LLMResponseError("p", "answer was not valid JSON"), schema=DraftOutput, times=1
    )
    h.model.register(draft())
    h.start()
    assert h.paused and "did not fit the format" in h.model.calls[1].user_text
