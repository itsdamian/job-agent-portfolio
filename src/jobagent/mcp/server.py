"""The MCP server: stdio only (R6.3, AC8).

It speaks over the process's standard input and output, so there is no port to open and nothing to
reach from another machine: whoever can start the process (a client configured on this computer)
is the only one who can talk to it. Run it with ``jobagent mcp``.

Every tool says in its description what it writes and whether it spends money, and carries MCP
annotations (``readOnlyHint`` and friends) so a client can ask the person before running one.
"""

import logging
import sys
from collections.abc import Callable
from datetime import UTC, datetime

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from jobagent.mcp.tools import McpDeps, Tools
from jobagent.services import daily, rules
from jobagent.services.runtime import build_runtime
from jobagent.settings import load_gmail_settings, load_llm_settings, load_settings

INSTRUCTIONS = (
    "Tools over a personal job-search database. Experience items are the only source of truth for "
    "resumes: every resume line cites the items it comes from. Tools that write say so in their "
    "description. Tools that call the language model are limited by a daily budget: when one asks "
    "for confirmation, tell the person the estimated cost and call again with confirm=true only if "
    "they agree."
)

_READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)


def _write(*, idempotent: bool, open_world: bool = False) -> ToolAnnotations:
    # Rows are added or updated, never deleted: not destructive.
    return ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=idempotent,
        openWorldHint=open_world,
    )


def build_server(deps: McpDeps) -> MCPServer:
    """The server with the nine tools. ``deps`` is what they use; tests pass scripted ones."""
    tools = Tools(deps)
    server = MCPServer("jobagent", instructions=INSTRUCTIONS)

    server.add_tool(
        tools.search_experience,
        name="search_experience",
        description=(
            "Hybrid (keyword and meaning) search of the person's experience items. Returns the "
            "best matches with their text and tags. Read only; changes nothing."
        ),
        annotations=_READ,
    )
    server.add_tool(
        tools.parse_job,
        name="parse_job",
        description=(
            "Parse a full job description into checked requirements and store it. WRITES: "
            "job_posting (the posting and its jd text) and job_requirement. Pass posting_id for "
            "an existing posting, or company and title to create one. SPENDS model tokens."
        ),
        annotations=_write(idempotent=False, open_world=True),
    )
    server.add_tool(
        tools.evaluate_fit,
        name="evaluate_fit",
        description=(
            "Assess how well the experience fits a parsed posting and return the gap matrix "
            "(per requirement: met, partial or gap, with evidence ids). WRITES: fit_assessment "
            "and requirement_match. SPENDS model tokens. Run parse_job first."
        ),
        annotations=_write(idempotent=False, open_world=True),
    )
    server.add_tool(
        tools.generate_resume,
        name="generate_resume",
        description=(
            "Draft a one-page resume for an assessed posting and stop before approval: returns "
            "the bullets (each with its source item ids), the validation findings and whether it "
            "can be approved. WRITES: resume_version (a draft). SPENDS model tokens."
        ),
        annotations=_write(idempotent=False, open_world=True),
    )
    server.add_tool(
        tools.approve_resume,
        name="approve_resume",
        description=(
            "Approve a draft that passed every check: renders the PDF and DOCX and freezes them "
            "as an immutable snapshot. WRITES: resume_version (becomes approved, cannot change "
            "again) and the files in the snapshots folder. Ask the person first."
        ),
        annotations=_write(idempotent=False),
    )
    server.add_tool(
        tools.log_application,
        name="log_application",
        description=(
            "Record that a posting was applied to (or take it back), with the date, a note and "
            "the resume used. The AI score of that day is frozen with the record. WRITES: "
            "application. The system never sends an application."
        ),
        annotations=_write(idempotent=True),
    )
    server.add_tool(
        tools.gap_report,
        name="gap_report",
        description=(
            "Summarise what postings ask for that the experience does not show: counts by verdict "
            "and category and the requirements missed by the most postings. Read only."
        ),
        annotations=_READ,
    )
    server.add_tool(
        tools.ingest_job_alerts,
        name="ingest_job_alerts",
        description=(
            "Import job-alert emails from Gmail now and screen the new postings. WRITES: "
            "alert_email, job_posting, job_screening, ingest_run. Reads the person's Gmail "
            "(needs the token) and may call the model for screening reasons."
        ),
        annotations=_write(idempotent=False, open_world=True),
    )
    server.add_tool(
        tools.list_daily_jobs,
        name="list_daily_jobs",
        description=(
            "The postings first seen in the last N days, best first-pass score first, with the "
            "score and one-sentence reason. Read only."
        ),
        annotations=_READ,
    )
    return server


def default_deps() -> McpDeps:
    """Dependencies from the environment (what ``jobagent mcp`` uses)."""
    settings = load_settings()
    llm_settings = load_llm_settings()
    gmail_settings = load_gmail_settings()
    runtime = build_runtime(settings, llm_settings)
    rules.ensure_rules(runtime.engine)  # a rule without its function stops the start
    daily_deps = daily.build_daily_deps(
        settings, llm_settings, gmail_settings, engine=runtime.engine, key_health=runtime.key_health
    )

    def run_ingest() -> object:
        return daily.run_daily(settings, llm_settings, daily_deps, trigger="manual")

    return McpDeps(
        settings=settings,
        llm_settings=llm_settings,
        provider=runtime.provider,
        library=runtime.library,
        get_embedder=runtime.get_embedder,
        engine=runtime.engine,
        run_ingest=run_ingest,
        now=lambda: datetime.now(UTC),
    )


def serve(make_deps: Callable[[], McpDeps] = default_deps) -> None:
    """Run the server on standard input and output until the client disconnects. Logs go to
    standard error: standard output carries the protocol and nothing else may write to it."""
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    build_server(make_deps()).run(transport="stdio")
