"""The graph pauses at ``approve`` and another process resumes it from Postgres (P4-1, P4-7)."""

import subprocess
import sys
import textwrap

import pytest
from langgraph.checkpoint.postgres import PostgresSaver

from jobagent.agents.resume import (
    DraftBullet,
    DraftEntry,
    DraftOutput,
    ResumeDeps,
    build_resume_graph,
    initial_state,
)
from jobagent.core.experience import ExperienceItem
from jobagent.llm.fake import FakeProvider
from jobagent.llm.prompts import Prompt
from jobagent.render.typst import LayoutReport
from tests.integration.conftest import create_database

pytestmark = pytest.mark.integration

PROMPT = Prompt("resume_draft", "resume_draft.md", "Write.", "h")
ITEM = ExperienceItem(
    id="acme-import",
    kind="achievement",
    org="Acme",
    period_start="2021-01",
    text="Cut import time from 40 to 12 minutes.",
    tags=["python"],
    metrics={"m": [40, 12]},
)


def deps(provider):
    return ResumeDeps(
        provider=provider,
        prompt=PROMPT,
        model="claude-sonnet-5-5",
        validate=lambda d, i, c: [],
        render=lambda c: LayoutReport(1, 0.05, 10.5),
    )


def test_a_paused_run_is_resumed_by_a_separate_process(postgres_admin_url):
    url = create_database(postgres_admin_url)
    provider = FakeProvider()
    provider.register(
        DraftOutput(
            experience=[
                DraftEntry(
                    title="Engineer",
                    bullets=[
                        DraftBullet(
                            text="Cut the import from 40 to 12 minutes",
                            source_item_ids=["acme-import"],
                        )
                    ],
                )
            ]
        )
    )
    config = {"configurable": {"thread_id": "posting-1"}}
    with PostgresSaver.from_conn_string(url) as saver:
        saver.setup()
        graph = build_resume_graph(deps(provider), saver)
        graph.invoke(
            initial_state(
                job={"title": "T"},
                profile={"name": "Ada"},
                items={"acme-import": ITEM},
                ranked_ids=["acme-import"],
                education=[],
                career_window="recent_only",
            ),
            config,
        )
        assert graph.get_state(config).next == ("approve",)

    # a brand new interpreter: no state shared with this one except the database
    script = textwrap.dedent(
        """
        import json, sys
        from langgraph.checkpoint.postgres import PostgresSaver
        from langgraph.types import Command
        from jobagent.agents.resume import ResumeDeps, build_resume_graph
        from jobagent.llm.fake import FakeProvider
        from jobagent.llm.prompts import Prompt
        from jobagent.render.typst import LayoutReport

        deps = ResumeDeps(
            provider=FakeProvider(), prompt=Prompt("resume_draft", "resume_draft.md", "x", "h"),
            model="m", validate=lambda d, i, c: [], render=lambda c: LayoutReport(1, 0.05, 10.5),
        )
        config = {"configurable": {"thread_id": "posting-1"}}
        with PostgresSaver.from_conn_string(sys.argv[1]) as saver:
            graph = build_resume_graph(deps, saver)
            assert graph.get_state(config).next == ("approve",)
            graph.invoke(Command(resume={"action": "approve"}), config)
            values = graph.get_state(config).values
            print(json.dumps({"status": values["status"], "hash": values["approved_hash"]}))
        """
    )
    out = subprocess.run(
        [sys.executable, "-c", script, url],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert out.returncode == 0, out.stderr[-1500:]
    result = out.stdout.strip().splitlines()[-1]
    assert '"status": "approved"' in result and '"hash": "' in result
    # the model was asked exactly once: resuming did not re-run the draft
    assert len(provider.calls) == 1
