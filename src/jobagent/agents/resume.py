"""The resume graph (plan D7): select, draft, validate, revise, render, layout, approve.

A LangGraph graph with a Postgres checkpointer so it can stop at ``approve`` (``interrupt``) and
be resumed later, even by another process. The graph does the work and decides what happens next;
everything it touches is handed in (``ResumeDeps``): the model, the validators, the renderer. It
never writes the database. A failed run ends in status ``failed`` and carries a reason; only a
person's ``approve`` ends in ``approved``.

Loops are bounded: at most ``MAX_REVISIONS`` revise rounds after validation, and at most
``MAX_LAYOUT_TRIES`` layout rounds (which add or drop entries; the font size is never touched).
Edits and rewrites asked for at ``approve`` go through validation again; an edit that does not
pass cannot be approved.
"""

import contextlib
import json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, TypedDict

if TYPE_CHECKING:  # langgraph pulls in requests and friends: load it only when a graph is built
    from langgraph.checkpoint.postgres import PostgresSaver
    from langgraph.types import Command

from pydantic import BaseModel, Field, ValidationError

from jobagent.core.experience import ExperienceItem
from jobagent.core.resume import (
    MAX_BULLET_CHARS,
    MAX_BULLETS_PER_ENTRY,
    MAX_ENTRIES,
    MAX_SKILLS,
    ResumeBullet,
    ResumeContent,
    ResumeEntry,
)
from jobagent.core.validators import Context, Finding, ResumeDraft, SourceItems
from jobagent.llm.base import (
    DataBlock,
    Effort,
    Instruction,
    LLMError,
    LLMMaxTokensError,
    LLMProvider,
    LLMRefusalError,
    LLMResponseError,
)
from jobagent.llm.prompts import Prompt
from jobagent.render.typst import LayoutReport

PROMPT_NAME = "resume_draft"
MAX_REVISIONS = 3
MAX_LAYOUT_TRIES = 3
ATTEMPTS = 2  # the first call plus one retry when the answer is unusable
START_ENTRIES = 4
ENTRIES_STEP = 1
MAX_TOKENS = 12000
# Every item the person has (the best matches first) is offered, up to this many: a short database
# needs all of it to fill a page, and a few thousand input tokens cost cents.
MAX_ITEMS_SHOWN = 60
LINES_PER_PAGE = 48  # about how many bullet lines fit on the page the template makes

_OUT_OF_MONEY = (
    "stopped: this run used up the money reserved for it; "
    "raise JOBAGENT_DAILY_LLM_BUDGET_USD or try again later"
)

Status = Literal["working", "awaiting_approval", "approved", "failed"]

Validate = Callable[[ResumeDraft, SourceItems, Context], list[Finding]]
Render = Callable[[ResumeContent], LayoutReport]


# ---- what the model writes ------------------------------------------------------------------


class DraftBullet(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_BULLET_CHARS)
    source_item_ids: list[str] = Field(min_length=1, max_length=8)


class DraftEntry(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    organisation: str | None = Field(default=None, max_length=200)
    period: str | None = Field(default=None, max_length=60)
    bullets: list[DraftBullet] = Field(max_length=MAX_BULLETS_PER_ENTRY)


class DraftOutput(BaseModel):
    headline: str | None = Field(default=None, max_length=300)
    skills: list[str] = Field(default_factory=list, max_length=MAX_SKILLS)
    experience: list[DraftEntry] = Field(min_length=1, max_length=MAX_ENTRIES)


# ---- what is handed in -----------------------------------------------------------------------


@dataclass(frozen=True)
class ResumeDeps:
    provider: LLMProvider
    prompt: Prompt
    model: str
    validate: Validate
    render: Render
    effort: Effort | None = "medium"
    max_tokens: int = MAX_TOKENS
    # Called once with the approved content and the items it was validated against; it makes the
    # snapshot and returns what to remember about it. If it raises, the run stays at the freeze
    # step and the approval can be retried (nothing is half-approved).
    finalize: Callable[[ResumeContent, dict[str, Any]], dict[str, Any]] | None = None
    # Asked before every model call round (a draft, a validation): False stops the run, so what a
    # run spends cannot pass what was reserved for it. None: no limit (a person at the terminal).
    within_budget: Callable[[], bool] | None = None


class ResumeState(TypedDict, total=False):
    # input (fixed for the run)
    job: dict[str, Any]  # title, company, hard_keywords, jd_text
    profile: dict[str, Any]  # name, contact
    items: dict[str, dict[str, Any]]  # the experience items the resume may use, by id
    ranked_ids: list[str]  # item ids, best match for the job first
    education: list[dict[str, Any]]  # entries built from education items (not written by a model)
    career_window: str
    # progress
    entries: int  # how many experience entries the next draft should have
    feedback: list[str]
    content: dict[str, Any] | None
    findings: list[dict[str, Any]]
    layout: dict[str, Any] | None
    revisions: int
    layout_tries: int
    mode: Literal["draft", "edit"]
    status: Status
    failure: str | None
    approvable: bool
    notice: str | None
    approved_hash: str | None
    rewriting: bool  # a person asked for a rewrite: think as hard as for a first draft
    snapshot: dict[str, Any] | None


def dump_item(item: ExperienceItem) -> dict[str, Any]:
    """The item as plain data that ``ExperienceItem.model_validate`` reads back (months stay
    ``YYYY-MM``; a plain dump would write a full date, which the item refuses)."""
    # Only what the author wrote: the item refuses ``counts_toward_tenure`` unless it is a role.
    data = item.model_dump(mode="json", exclude_unset=True)
    for key in ("period_start", "period_end"):
        if data.get(key):
            data[key] = data[key][:7]
    return data


def initial_state(
    *,
    job: Mapping[str, Any],
    profile: Mapping[str, Any],
    items: Mapping[str, ExperienceItem],
    ranked_ids: list[str],
    education: list[ResumeEntry],
    career_window: str,
) -> ResumeState:
    return ResumeState(
        job=dict(job),
        profile=dict(profile),
        items={k: dump_item(v) for k, v in items.items()},
        ranked_ids=[i for i in ranked_ids if i in items],
        education=[e.model_dump(mode="json") for e in education],
        career_window=career_window,
        entries=START_ENTRIES,
        feedback=[],
        content=None,
        findings=[],
        layout=None,
        revisions=0,
        layout_tries=0,
        mode="draft",
        status="working",
        failure=None,
        approvable=False,
        notice=None,
        approved_hash=None,
        rewriting=False,
        snapshot=None,
    )


# ---- helpers ----------------------------------------------------------------------------------


def _items(state: ResumeState) -> dict[str, ExperienceItem]:
    return {k: ExperienceItem.model_validate(v) for k, v in state["items"].items()}


def _context(state: ResumeState) -> Context:
    job = state["job"]
    return Context(
        hard_keywords=tuple(job.get("hard_keywords", ())),
        jd_text=job.get("jd_text"),
        career_window=state["career_window"],  # type: ignore[arg-type]
    )


def _finding_dicts(findings: list[Finding]) -> list[dict[str, Any]]:
    return [
        {
            "validator": f.validator,
            "bullet_index": f.bullet_index,
            "level": f.level,
            "message": f.message,
        }
        for f in findings
    ]


def _blocks(state: ResumeState) -> list[dict[str, Any]]:
    return [f for f in state.get("findings", []) if f["level"] == "block"]


def _feedback_from(findings: list[dict[str, Any]], content: dict[str, Any] | None) -> list[str]:
    bullets = [b for e in content["experience"] for b in e["bullets"]] if content else []
    lines = []
    for f in findings:
        if f["level"] != "block":
            continue
        where = "the resume"
        index = f["bullet_index"]
        if index is not None and index < len(bullets):
            where = f"bullet {index + 1} ({bullets[index]['text'][:80]!r})"
        lines.append(f"{f['validator']}: {where}: {f['message']}")
    return lines[:30]


def _failure_text(lines: list[str]) -> str:
    return "; ".join(lines[:5]) + (f" (and {len(lines) - 5} more)" if len(lines) > 5 else "")


def to_content(state: ResumeState, out: DraftOutput) -> ResumeContent:
    """The model's answer plus what the program knows (name, contact, education) as the content
    object. Raises ``ValidationError`` when the answer breaks a limit of ``ResumeContent``."""
    profile = state["profile"]
    return ResumeContent(
        name=profile["name"],
        contact=tuple(profile.get("contact", ())),
        headline=out.headline,
        skills=tuple(out.skills),
        experience=tuple(
            ResumeEntry(
                title=e.title,
                organisation=e.organisation,
                period=e.period,
                bullets=tuple(
                    ResumeBullet(text=b.text, source_item_ids=tuple(b.source_item_ids))
                    for b in e.bullets
                ),
            )
            for e in out.experience
        ),
        education=tuple(ResumeEntry.model_validate(e) for e in state.get("education", [])),
        career_window=state["career_window"],  # type: ignore[arg-type]
    )


# ---- the graph --------------------------------------------------------------------------------


def build_resume_graph(deps: ResumeDeps, checkpointer: Any = None):
    """Compile the graph. ``checkpointer`` is a ``PostgresSaver`` in production, an in-memory saver
    in tests; without one the graph cannot be resumed after ``approve``."""
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import Command, interrupt

    def select(state: ResumeState) -> dict[str, Any]:
        """Order the items the draft may use: the ranked ones first, then every other item (skills
        last), so the model always sees something even when the ranking is short."""
        items = state["items"]
        if not items:
            return {
                "status": "failed",
                "failure": "there are no experience items to build a resume from",
            }
        rest = sorted(
            (i for i in items if i not in state["ranked_ids"]),
            key=lambda i: (items[i]["kind"] == "skill", i),
        )
        return {"ranked_ids": [*state["ranked_ids"], *rest], "mode": "draft"}

    def draft(state: ResumeState) -> dict[str, Any]:
        """Ask the model for the content, or fail the run when it cannot answer."""
        if deps.within_budget is not None and not deps.within_budget():
            return {"status": "failed", "failure": _OUT_OF_MONEY}
        items = state["items"]
        shown_ids = state["ranked_ids"][:MAX_ITEMS_SHOWN]
        extra: list[str] = []  # what went wrong with an earlier try of this same draft

        def previous() -> list[Any]:
            """The draft being revised: feedback such as "add 11 lines" means nothing to a model
            that cannot see what is on the page now."""
            content = state.get("content")
            if not content or not (state.get("feedback") or extra):
                return []
            shown = {k: content.get(k) for k in ("headline", "skills", "experience")}
            return [DataBlock("previous_draft", json.dumps(shown, ensure_ascii=False))]

        def blocks() -> list[Any]:
            return [
                Instruction("Write the resume content for this job from these items only."),
                DataBlock("job", json.dumps(state["job"], ensure_ascii=False)),
                DataBlock(
                    "items",
                    json.dumps(
                        [{"id": i, **items[i]} for i in shown_ids if i in items],
                        ensure_ascii=False,
                    ),
                ),
                *previous(),
                DataBlock(
                    "plan",
                    json.dumps(
                        {
                            "entries": state["entries"],
                            "changes_to_make": [*state.get("feedback", []), *extra],
                        },
                        ensure_ascii=False,
                    ),
                ),
            ]

        problem = "the model did not give a usable answer"
        for _ in range(ATTEMPTS):
            try:
                result = deps.provider.structured(
                    deps.prompt.system,
                    blocks(),
                    DraftOutput,
                    model=deps.model,
                    # changing a draft that is already on the page needs little thinking: measured,
                    # a medium-effort revision spent all of an 8,000-token limit on counting lines
                    effort="low"
                    if state.get("content") and not state.get("rewriting")
                    else deps.effort,
                    max_tokens=deps.max_tokens,
                )
            except LLMResponseError as exc:
                problem = f"the model's answer did not fit the format ({exc})"
                extra.append(problem[:400])  # the model is told what was wrong
                continue
            except LLMRefusalError:
                return {"status": "failed", "failure": "the model declined to write the resume"}
            except LLMMaxTokensError:
                return {
                    "status": "failed",
                    "failure": "the model ran out of room writing the resume",
                }
            except LLMError as exc:
                return {
                    "status": "failed",
                    "failure": f"the model could not be reached ({type(exc).__name__})",
                }
            try:
                content = to_content(state, result.output)
            except ValidationError as exc:
                problem = f"the draft broke a limit: {exc.errors()[0]['msg']}"
                extra.append(problem)
                continue
            return {"content": content.model_dump(mode="json"), "mode": "draft", "rewriting": False}
        return {"status": "failed", "failure": problem}

    def validate(state: ResumeState) -> dict[str, Any]:
        if deps.within_budget is not None and not deps.within_budget():
            if state["mode"] == "edit":  # the person's draft stays; they can try again later
                return {
                    "findings": [
                        {
                            "validator": "budget",
                            "bullet_index": None,
                            "level": "block",
                            "message": _OUT_OF_MONEY,
                        }  # fmt: skip
                    ]
                }
            return {"status": "failed", "failure": _OUT_OF_MONEY}
        content = ResumeContent.model_validate(state["content"])
        findings = deps.validate(content.to_draft(), _items(state), _context(state))
        return {"findings": _finding_dicts(findings)}

    def after_validate(state: ResumeState) -> str:
        if state["status"] == "failed":
            return END
        if state["mode"] == "edit":
            return "approve" if _blocks(state) else "render"
        if not _blocks(state):
            return "render"
        return "revise" if state["revisions"] < MAX_REVISIONS else "give_up_revising"

    def revise(state: ResumeState) -> dict[str, Any]:
        return {
            "revisions": state["revisions"] + 1,
            "feedback": _feedback_from(state["findings"], state["content"]),
        }

    def give_up_revising(state: ResumeState) -> dict[str, Any]:
        lines = _feedback_from(state["findings"], state["content"])
        return {
            "status": "failed",
            "failure": f"still failing validation after {MAX_REVISIONS} revisions: "
            + _failure_text(lines),
        }

    def render(state: ResumeState) -> dict[str, Any]:
        report = deps.render(ResumeContent.model_validate(state["content"]))
        return {
            "layout": {
                "pages": report.pages,
                "foot_whitespace": report.foot_whitespace,
                "body_pt": report.body_pt,
                "missing_glyphs": report.missing_glyphs,
                "problems": list(report.problems),
                "overflows": report.overflows,
                "too_empty": report.too_empty,
            }
        }

    def after_render(state: ResumeState) -> str:
        layout = state["layout"] or {}
        if not layout.get("problems"):
            return "approve"
        if state["mode"] == "edit":
            return "approve"  # a person's edit is never trimmed behind their back
        return "layout" if state["layout_tries"] < MAX_LAYOUT_TRIES else "give_up_layout"

    def layout_node(state: ResumeState) -> dict[str, Any]:
        """Add or drop entries to fix the page. The font size and spacing are never changed."""
        layout = state["layout"] or {}
        entries = state["entries"]
        feedback: list[str] = []
        if layout.get("overflows"):
            entries = max(1, entries - ENTRIES_STEP)
            feedback.append(
                f"The resume ran to {layout['pages']} pages. Write {entries} entries and fewer or "
                "shorter bullets so it fits on exactly one page."
            )
        elif layout.get("too_empty"):
            entries = min(6, entries + ENTRIES_STEP)
            missing = max(1, round(layout.get("foot_whitespace", 0.15) * LINES_PER_PAGE))
            cited = {
                i
                for e in (state["content"] or {}).get("experience", [])
                for b in e["bullets"]
                for i in b["source_item_ids"]
            }
            unused = [
                i
                for i in state["ranked_ids"]
                if i not in cited and state["items"][i]["kind"] in ("achievement", "project")
            ][:20]
            empty = f"{layout.get('foot_whitespace', 0):.0%}"
            feedback.append(
                f"The page is {empty} empty at the bottom: add about {missing} more lines. "
                "Use more of the items (each item can give a fuller bullet of one and a half "
                "lines), more bullets per entry, or more entries, without adding anything the "
                "items do not say."
            )
            if unused:
                feedback.append("Items you have not used yet: " + ", ".join(unused) + ".")
        if layout.get("missing_glyphs"):
            feedback.append(
                f"These characters cannot be printed: {layout['missing_glyphs']}. Do not use them."
            )
        return {
            "layout_tries": state["layout_tries"] + 1,
            "entries": entries,
            "feedback": feedback,
            "revisions": 0,
        }

    def give_up_layout(state: ResumeState) -> dict[str, Any]:
        problems = (state["layout"] or {}).get("problems", [])
        return {
            "status": "failed",
            "failure": f"the page layout still failed after {MAX_LAYOUT_TRIES} tries: "
            + "; ".join(problems),
        }

    def approve(state: ResumeState) -> Command[Any]:
        """Stop for a person. They approve, edit the content, or ask for a rewrite."""
        blocks = _blocks(state)
        problems = list((state.get("layout") or {}).get("problems", []))
        approvable = not blocks and not problems and state.get("layout") is not None
        answer = interrupt(
            {
                "content": state["content"],
                "findings": state["findings"],
                "layout": state["layout"],
                "can_approve": approvable,
                "notice": state.get("notice"),
            }
        )
        action = answer.get("action") if isinstance(answer, dict) else None
        base = {"status": "awaiting_approval", "approvable": approvable, "notice": None}
        if action == "approve":
            if not approvable:
                reasons = _feedback_from(state["findings"], state["content"]) + problems
                return Command(
                    update={
                        **base,
                        "notice": "this version cannot be approved yet: " + _failure_text(reasons),
                    },
                    goto="approve",
                )
            content = ResumeContent.model_validate(state["content"])
            return Command(
                update={"approvable": True, "approved_hash": content.content_hash()},
                goto="freeze",
            )
        if action == "edit":
            try:
                edited = ResumeContent.model_validate(answer.get("content"))
            except ValidationError as exc:
                msg = "; ".join(
                    f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:3]
                )
                return Command(
                    update={**base, "notice": f"the edit is not valid: {msg}"}, goto="approve"
                )
            return Command(
                update={
                    **base,
                    "content": _pinned(edited, state).model_dump(mode="json"),
                    "notice": _pin_notice(edited, state),
                    "mode": "edit",
                    "layout": None,
                },
                goto="validate",
            )
        if action == "rewrite":
            note = str(answer.get("note") or "").strip()[:500]
            return Command(
                update={
                    **base,
                    "mode": "draft",
                    "rewriting": True,
                    "revisions": 0,
                    "layout_tries": 0,
                    "feedback": [
                        f"The person reviewing asked for a rewrite: {note}"
                        if note
                        else "The person reviewing asked for a rewrite; take a different approach."
                    ],
                },
                goto="draft",
            )
        return Command(
            update={**base, "notice": "unknown action; choose approve, edit or rewrite"},
            goto="approve",
        )

    def freeze(state: ResumeState) -> dict[str, Any]:
        """Make the snapshot from exactly the content that was approved. Raises if it cannot; the
        run then stays here and the approval is retried, it is never half done."""
        content = ResumeContent.model_validate(state["content"])
        if content.content_hash() != state.get("approved_hash"):
            raise RuntimeError("the content changed between approval and the snapshot")
        info = deps.finalize(content, state["items"]) if deps.finalize is not None else {}
        return {"status": "approved", "snapshot": info}

    graph = StateGraph(ResumeState)
    graph.add_node("select", select)
    graph.add_node("draft", draft)
    graph.add_node("validate", validate)
    graph.add_node("revise", revise)
    graph.add_node("give_up_revising", give_up_revising)
    graph.add_node("render", render)
    graph.add_node("layout", layout_node)
    graph.add_node("give_up_layout", give_up_layout)
    graph.add_node("approve", approve, destinations=("approve", "validate", "draft", "freeze"))
    graph.add_node("freeze", freeze)
    graph.add_edge("freeze", END)

    graph.add_edge(START, "select")
    graph.add_conditional_edges(
        "select", lambda s: END if s["status"] == "failed" else "draft", ["draft", END]
    )
    graph.add_conditional_edges(
        "draft", lambda s: END if s["status"] == "failed" else "validate", ["validate", END]
    )
    graph.add_conditional_edges(
        "validate",
        after_validate,
        ["revise", "give_up_revising", "render", "approve", END],
    )
    graph.add_edge("revise", "draft")
    graph.add_edge("give_up_revising", END)
    graph.add_conditional_edges("render", after_render, ["approve", "layout", "give_up_layout"])
    graph.add_edge("layout", "draft")
    graph.add_edge("give_up_layout", END)
    return graph.compile(checkpointer=checkpointer)


@contextlib.contextmanager
def postgres_checkpointer(url: str) -> Iterator["PostgresSaver"]:
    """A checkpointer on the application database (``url`` is a plain ``postgresql://`` URL).
    Creates its tables on first use. The graph's state survives the process that started it."""
    from langgraph.checkpoint.postgres import PostgresSaver

    with PostgresSaver.from_conn_string(url) as saver:
        saver.setup()
        yield saver


def answer_command(answer: Mapping[str, Any]) -> "Command[Any]":
    """The person's answer at the approve step, as what resumes the paused graph."""
    from langgraph.types import Command

    return Command(resume=dict(answer))


def read_state(checkpointer: Any, thread_id: str) -> Any:
    """The saved state of a run (no model or renderer needed: nothing is executed)."""

    def unused(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("read_state never runs the graph")

    deps = ResumeDeps(
        provider=None,  # type: ignore[arg-type]
        prompt=None,  # type: ignore[arg-type]
        model="",
        validate=unused,
        render=unused,
    )
    graph = build_resume_graph(deps, checkpointer)
    return graph.get_state({"configurable": {"thread_id": thread_id}})


def _pinned(edited: ResumeContent, state: ResumeState) -> ResumeContent:
    """An edit may change what the experience says, not who the resume is about: the name, the
    contact lines, the education and the career window come from the profile and the data."""
    profile = state["profile"]
    return edited.model_copy(
        update={
            "name": profile["name"],
            "contact": tuple(profile.get("contact", ())),
            "education": tuple(ResumeEntry.model_validate(e) for e in state.get("education", [])),
            "career_window": state["career_window"],
        }
    )


def _pin_notice(edited: ResumeContent, state: ResumeState) -> str | None:
    pinned = _pinned(edited, state)
    if pinned == edited:
        return None
    return (
        "the name, contact lines, education and career window come from your profile and "
        "experience data; your changes to them were not kept"
    )
