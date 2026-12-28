"""jobagent command-line entry point.

Commands import the service they use inside the command: `jobagent config check` (the container's
healthcheck) and `--help` must not load SQLAlchemy, Alembic, the Gmail client and the other
libraries behind the other commands, which takes seconds on a slow disk.
"""

import sys
from importlib.metadata import version as package_version
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

from jobagent.settings import (
    SettingsError,
    load_experience_settings,
    load_gmail_settings,
    load_llm_settings,
    load_settings,
)

if TYPE_CHECKING:
    from jobagent.services import preference

app = typer.Typer(help="Personal job-search agent.", no_args_is_help=True)
config_app = typer.Typer(help="Inspect configuration.", no_args_is_help=True)
app.add_typer(config_app, name="config")
db_app = typer.Typer(help="Manage the database schema.", no_args_is_help=True)
app.add_typer(db_app, name="db")
experience_app = typer.Typer(help="Work with the experience YAML files.", no_args_is_help=True)
app.add_typer(experience_app, name="experience")
embeddings_app = typer.Typer(help="The model behind the stored vectors.", no_args_is_help=True)
app.add_typer(embeddings_app, name="embeddings")
eval_app = typer.Typer(help="Measure quality on the demo data.", no_args_is_help=True)
app.add_typer(eval_app, name="eval")
preference_app = typer.Typer(help="Job-search preferences (job_preference).", no_args_is_help=True)
app.add_typer(preference_app, name="preference")
gmail_app = typer.Typer(help="Gmail connection for job-alert emails.", no_args_is_help=True)
app.add_typer(gmail_app, name="gmail")
demo_app = typer.Typer(help="Try the app without your own data.", no_args_is_help=True)
app.add_typer(demo_app, name="demo")


@app.command("mcp")
def mcp_command() -> None:
    """Run the MCP server on standard input and output (for Claude Code, Claude Desktop).

    It opens no network port: the client starts this process and talks to it over stdio.
    """
    try:
        load_settings()
        load_llm_settings()
    except SettingsError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from None
    from jobagent.mcp.server import StartupError, serve

    try:
        serve()
    except StartupError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from None


resume_app = typer.Typer(help="Tailored one-page resumes.", no_args_is_help=True)
app.add_typer(resume_app, name="resume")


@app.callback()
def main() -> None:
    """Personal job-search agent."""


@app.command()
def version() -> None:
    """Print the installed jobagent version."""
    typer.echo(package_version("jobagent"))


@config_app.command("check")
def config_check(
    features: Annotated[
        bool,
        typer.Option(
            "--features",
            help="Also list which features work and what is missing; exit 1 if any cannot run.",
        ),
    ] = False,
    online: Annotated[
        bool,
        typer.Option(
            "--online",
            help="With --features: ask the vendors whether the API keys are accepted "
            "(a free request, no tokens spent).",
        ),
    ] = False,
) -> None:
    """Validate settings from JOBAGENT_* environment variables.

    Plain `config check` (the container healthcheck) only validates and never needs a key.
    """
    try:
        settings = load_settings()
        load_llm_settings()  # a malformed model or price setting would crash the app at start
    except SettingsError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from None
    typer.echo("Configuration OK")
    if features or online:
        _print_features(settings, online=online)


_MARK = {"available": "ok     ", "degraded": "DEGRADED", "unavailable": "OFF    "}


def _print_features(settings, *, online: bool) -> None:
    from jobagent.services import capabilities

    try:
        llm = load_llm_settings()
        gmail = load_gmail_settings()
    except SettingsError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from None

    rejected: frozenset[str] = frozenset()
    if online:
        results = capabilities.check_keys_online(llm)
        rejected = capabilities.rejected_keys(results)
        for variable, status in results.items():
            typer.echo(f"{variable}: {status.replace('_', ' ')}")
        if not results:
            typer.echo("No API key is set, nothing to check online.")

    caps = capabilities.capabilities(settings, llm, gmail, rejected_keys=rejected)
    typer.echo("")
    for feature in caps.features:
        line = f"{_MARK[feature.status]} {feature.id}"
        if feature.detail:
            line += f": {feature.detail}"
        if feature.missing:
            line += f"  (needs {', '.join(feature.missing)})"
        typer.echo(line)
    if not online and (llm.anthropic_api_key or llm.openai_api_key):
        typer.echo(
            "\nA key being set does not mean it works: add --online to ask the vendor "
            "(a free request)."
        )
    if not caps.llm_enabled:
        typer.echo(
            "\nThe language-model features are off; the daily list still works, with template "
            "reasons. Set ANTHROPIC_API_KEY to turn them on."
        )
    if any(f.status == "unavailable" for f in caps.features):
        raise typer.Exit(code=1)


def _db_errors() -> tuple[type[Exception], ...]:
    from jobagent.services import database

    return (SettingsError, database.InvalidDatabaseURLError, database.DatabaseCommandError)


def _fail(message: str) -> typer.Exit:
    typer.echo(f"Error: {message}", err=True)
    return typer.Exit(code=1)


@db_app.command("upgrade")
def db_upgrade(revision: str = typer.Argument("head", help="Target revision.")) -> None:
    """Apply migrations up to REVISION (default: head)."""
    from jobagent.services import database

    try:
        database.upgrade(revision)
        now = database.current_revision()
    except _db_errors() as exc:
        raise _fail(str(exc)) from None
    typer.echo(f"Database at revision {now}")


@db_app.command("downgrade")
def db_downgrade(revision: str = typer.Argument(..., help="Target revision, e.g. base.")) -> None:
    """Revert migrations down to REVISION."""
    from jobagent.services import database

    try:
        database.downgrade(revision)
        now = database.current_revision()
    except _db_errors() as exc:
        raise _fail(str(exc)) from None
    typer.echo(f"Database at revision {now or 'base'}")


@db_app.command("current")
def db_current() -> None:
    """Print the database's current revision."""
    from jobagent.services import database

    try:
        revision = database.current_revision()
    except _db_errors() as exc:
        raise _fail(str(exc)) from None
    typer.echo(revision or "base")


@demo_app.command("load")
def demo_load() -> None:
    """Fill an empty job list with invented postings (no Gmail, no model calls, no cost)."""
    from jobagent.services import demo

    try:
        result = demo.load_demo_postings(load_settings(), load_llm_settings())
    except (SettingsError, demo.DemoError) as exc:
        raise _fail(str(exc)) from None
    except _db_errors() as exc:
        raise _fail(str(exc)) from None
    typer.echo(f"loaded {result.loaded} sample postings ({result.filtered_out} filtered out)")


@experience_app.command("lint")
def experience_lint(
    path: Annotated[
        Path | None,
        typer.Argument(help="A .yaml file or a directory (default: JOBAGENT_EXPERIENCE_DIR)."),
    ] = None,
) -> None:
    """Check the experience YAML files and list every problem."""
    from jobagent.services import experience

    try:
        settings = load_experience_settings()
    except SettingsError as exc:
        raise _fail(str(exc)) from None
    target = path or settings.experience_dir
    issues = experience.lint_experience(target, settings.experience_max_text_chars)
    for issue in issues:
        typer.echo(str(issue), err=issue.severity == "error")
    errors = sum(issue.severity == "error" for issue in issues)
    warnings = len(issues) - errors
    if errors:
        typer.echo(f"{errors} error(s), {warnings} warning(s)", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"OK: {target} ({warnings} warning(s))")


@experience_app.command("import")
def experience_import(
    directory: Annotated[
        Path | None,
        typer.Option("--dir", help="Directory or .yaml file (default: JOBAGENT_EXPERIENCE_DIR)."),
    ] = None,
) -> None:
    """Lint the experience YAML, then sync it into the database (one transaction)."""
    from jobagent.services import experience

    try:
        settings = load_settings()
        result = experience.import_experience(directory or settings.experience_dir, settings)
    except experience.ExperienceLintError as exc:
        for issue in exc.issues:
            typer.echo(str(issue), err=issue.severity == "error")
        raise _fail(str(exc)) from None
    except experience.EmbedderError as exc:
        raise _fail(f"embedder: {exc}; nothing was imported") from None
    except (SettingsError, experience.ExperienceImportError) as exc:
        raise _fail(str(exc)) from None
    for issue in result.warnings:
        typer.echo(str(issue))
    typer.echo(
        f"added {result.added}, updated {result.updated}, unchanged {result.unchanged}, "
        f"deactivated {result.deactivated}, deleted {result.deleted} "
        f"(embedded {result.embedded})"
    )


@embeddings_app.command("status")
def embeddings_status() -> None:
    """Show which model made the stored vectors and which one the embedder runs now."""
    from jobagent.services import embeddings

    try:
        state = embeddings.status(load_settings())
    except (SettingsError, embeddings.EmbeddingsDatabaseError) as exc:
        raise _fail(str(exc)) from None
    stored = embeddings.describe(state.stored) if state.stored else "none recorded"
    typer.echo(f"stored:   {stored}; {state.embedded} of {state.items} items have a vector")
    if state.current is None:
        raise _fail(f"embedder: {state.current_error}")
    typer.echo(f"embedder: {embeddings.describe(state.current)}")
    if not state.compatible:
        typer.echo("MISMATCH: retrieval and import are refused until you run")
        typer.echo("  jobagent embeddings rebuild --confirm")
        raise typer.Exit(code=1)
    typer.echo("compatible")


@embeddings_app.command("rebuild")
def embeddings_rebuild(
    confirm: Annotated[
        bool, typer.Option("--confirm", help="Required: replace every stored vector.")
    ] = False,
) -> None:
    """Re-embed all experience items with the running model (one transaction)."""
    from jobagent.services import embeddings

    if not confirm:
        raise _fail(
            "this replaces every stored vector; back up the database, then run it with --confirm"
        )
    try:
        info, count = embeddings.rebuild(load_settings())
    except embeddings.EmbedderError as exc:
        raise _fail(f"embedder: {exc}; nothing changed") from None
    except (SettingsError, embeddings.RebuildError) as exc:
        raise _fail(str(exc)) from None
    typer.echo(f"Re-embedded {count} item(s) with {embeddings.describe(info)}.")


@eval_app.command("retrieval")
def eval_retrieval(
    dataset: Annotated[Path, typer.Option(help="Queries with graded labels.")] = Path(
        "seed/evals/retrieval.yaml"
    ),
    seed: Annotated[Path, typer.Option(help="Experience YAML the labels refer to.")] = Path(
        "seed/demo/experience.yaml"
    ),
    report: Annotated[Path | None, typer.Option(help="Write the Markdown report here.")] = None,
    save: Annotated[Path | None, typer.Option(help="Write the JSON result here.")] = None,
    baseline: Annotated[
        Path | None, typer.Option(help="Fail if a main metric fell more than 0.03 below it.")
    ] = None,
) -> None:
    """Score lexical, vector and fused search on a throw-away database."""
    import json

    from jobagent.eval.runners import retrieval
    from jobagent.services import evaluation

    try:
        queries = retrieval.load_dataset(dataset)
        settings = load_settings()
        with evaluation.seeded_index(settings, seed) as index:
            result = retrieval.run(index, queries)
        failed = (
            retrieval.regressions(result, json.loads(baseline.read_text(encoding="utf-8")))
            if baseline
            else []
        )
    except evaluation.EmbedderError as exc:
        raise _fail(f"embedder: {exc}") from None
    except (SettingsError, retrieval.DatasetError, OSError, ValueError) as exc:
        raise _fail(str(exc)) from None
    except Exception as exc:  # database and import errors: one line, no connection string
        raise _fail(f"evaluation failed ({type(exc).__name__})") from None
    text = retrieval.to_markdown(result)
    typer.echo(text)
    if report:
        report.write_text(text, encoding="utf-8")
    if save:
        save.write_text(retrieval.to_json(result), encoding="utf-8")
    for leak in result["leaks"]:
        typer.echo(f"LEAK: {leak['query']} returned {', '.join(leak['ids'])}", err=True)
    for line in failed:
        typer.echo(f"REGRESSION: {line}", err=True)
    if result["leaks"] or failed:
        raise typer.Exit(code=1)


def _preference_errors() -> tuple[type[Exception], ...]:
    from jobagent.services import preference

    return (
        SettingsError,
        preference.PreferenceDatabaseError,
        preference.PreferenceChangedError,
    )


def _stdin_is_interactive() -> bool:
    """Whether a confirmation prompt can be answered (a pipe or /dev/null cannot)."""
    return sys.stdin.isatty()


def _fail_preference_file(exc: "preference.PreferenceFileError") -> typer.Exit:
    for problem in exc.problems:
        typer.echo(f"error: {exc.path}: {problem}", err=True)
    return _fail(str(exc))


@preference_app.command("init")
def preference_init(
    file: Annotated[
        Path | None,
        typer.Option("--file", help="Preference YAML (default: JOBAGENT_PREFERENCE_FILE)."),
    ] = None,
    force: Annotated[
        bool, typer.Option("--force", help="Overwrite existing database values with the file.")
    ] = False,
    yes: Annotated[bool, typer.Option("--yes", help="Do not ask before overwriting.")] = False,
) -> None:
    """Initialize job_preference from the YAML file when the database has none."""
    from jobagent.services import preference

    try:
        settings = load_settings()
        source = file or settings.preference_file
        if force:
            preview = preference.preview_overwrite(settings, path=source)
            if preview.diff:
                typer.echo(f"{source} would change the database:")
                for line in preview.diff:
                    typer.echo(f"  {line}")
                if not yes:
                    if not _stdin_is_interactive():
                        raise _fail(
                            "not asking for confirmation without a terminal; add --yes to overwrite"
                        )
                    if not typer.confirm("Overwrite?", default=False):
                        typer.echo("Nothing changed.")
                        raise typer.Exit(code=1)
            result = preference.init_preference(
                settings, path=source, force=True, expected_current=preview.current
            )
        else:
            result = preference.init_preference(settings, path=source)
    except preference.PreferenceFileError as exc:
        raise _fail_preference_file(exc) from None
    except _preference_errors() as exc:
        raise _fail(str(exc)) from None
    if result.status == "initialized":
        typer.echo(f"Initialized job_preference from {source}.")
    elif result.status == "unchanged":
        typer.echo(f"job_preference already matches {source}.")
    elif result.status == "overwritten":
        typer.echo(f"Overwrote job_preference with {source}.")
    else:
        typer.echo(
            f"job_preference already exists; {source} was not applied (the database wins). "
            "Differences:"
        )
        for line in result.diff:
            typer.echo(f"  {line}")
        typer.echo("Use --force to overwrite the database with the file.")


@preference_app.command("show")
def preference_show() -> None:
    """Print the preferences stored in the database, as YAML."""
    from jobagent.services import preference

    try:
        current = preference.get_preference(load_settings())
    except _preference_errors() as exc:
        raise _fail(str(exc)) from None
    if current is None:
        typer.echo("No preferences in the database yet; run `jobagent preference init`.")
        raise typer.Exit(code=1)
    typer.echo(preference.to_yaml(current), nl=False)


@experience_app.command("search")
def experience_search(
    query: Annotated[str, typer.Argument(help="Search text, e.g. 'Kafka' or '非同步佇列'.")],
    k: Annotated[int, typer.Option("--k", min=1, max=100, help="Number of results.")] = 10,
    tag: Annotated[
        list[str] | None, typer.Option("--tag", help="Only items with this tag (repeatable).")
    ] = None,
    include_private: Annotated[
        bool, typer.Option("--include-private", help="Also private items (ignored in demo mode).")
    ] = False,
) -> None:
    """Hybrid search over active experience items (full-text + vector, RRF)."""
    from jobagent.services import experience

    try:
        settings = load_settings()
        hits = experience.search(settings, query, tags=tag, k=k, include_private=include_private)
    except experience.EmbedderError as exc:
        raise _fail(f"embedder: {exc}") from None
    except (SettingsError, experience.ExperienceDatabaseError, ValueError) as exc:
        raise _fail(str(exc)) from None
    if not hits:
        typer.echo("no results")
        return
    for position, hit in enumerate(hits, start=1):
        lexical = f"#{hit.lexical_rank}" if hit.lexical_rank else "-"
        vector = f"#{hit.vector_rank}" if hit.vector_rank else "-"
        snippet = hit.text if len(hit.text) <= 80 else hit.text[:77] + "..."
        typer.echo(
            f"{position:>2}. {hit.score:.4f}  {hit.id}  [lexical {lexical}, vector {vector}]  "
            f"{snippet}"
        )


@gmail_app.command("auth")
def gmail_auth(
    host: Annotated[
        str,
        typer.Option(
            "--host",
            help="Address the local login page listens on. Use 0.0.0.0 inside a container "
            "(with the port published to the host); Google always redirects to localhost.",
        ),
    ] = "localhost",
    port: Annotated[
        int,
        typer.Option("--port", min=0, max=65535, help="Port to listen on (0: any free port)."),
    ] = 0,
    no_browser: Annotated[
        bool,
        typer.Option(
            "--no-browser", help="Do not open a browser; print the address to open instead."
        ),
    ] = False,
) -> None:
    """Authorise read-only (gmail.readonly) access in your browser and store the token."""
    from jobagent.services import gmail

    try:
        settings = load_gmail_settings()
        gmail.authorize(settings, bind_addr=host, port=port, open_browser=not no_browser)
        gmail.check_token_scopes(settings)
    except (SettingsError, gmail.GmailError) as exc:
        raise _fail(str(exc)) from None
    typer.echo("Gmail authorised (read-only). Token stored in the data directory.")


@gmail_app.command("check")
def gmail_check() -> None:
    """Check that the stored Gmail token exists and can only read mail (gmail.readonly)."""
    from jobagent.services import gmail

    try:
        gmail.check_token_scopes(load_gmail_settings())
    except (SettingsError, gmail.GmailError) as exc:
        raise _fail(str(exc)) from None
    typer.echo("Gmail token OK: gmail.readonly only.")


# ---- resume ----------------------------------------------------------------------------------


def _resume_context():
    """Settings, the recording provider and prompts, or a clear error and exit code 1."""
    from jobagent.services.runtime import build_runtime

    try:
        settings = load_settings()
        llm = load_llm_settings()
    except SettingsError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from None
    return settings, llm, build_runtime(settings, llm)


def _show(run, as_json: bool) -> None:
    from jobagent.services import resume as resume_service

    typer.echo(resume_service.dump(run) if as_json else resume_service.describe(run))


def _resume_errors() -> tuple[type[Exception], ...]:
    from jobagent.services.resume import HANDLED_ERRORS

    return HANDLED_ERRORS


@resume_app.command("generate")
def resume_generate(
    posting_id: Annotated[int, typer.Argument(help="Posting id; it must have a fit assessment.")],
    include_private: Annotated[
        bool, typer.Option("--include-private", help="Use private items (ignored in demo mode).")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Print the run as JSON.")] = False,
) -> None:
    """Draft a resume for a posting and stop for your review. Costs LLM tokens."""
    from jobagent.services import resume as resume_service

    settings, llm, runtime = _resume_context()
    try:
        run = resume_service.generate_resume(
            settings,
            llm,
            runtime.provider,
            runtime.library,
            runtime.engine,
            posting_id,
            include_private=include_private,
        )
    except _resume_errors() as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from None
    _show(run, as_json)
    if run.status == "failed":
        raise typer.Exit(code=2)


@resume_app.command("show")
def resume_show(
    resume_id: Annotated[int, typer.Argument()],
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Show where a resume version stands (content, findings, page layout)."""
    from jobagent.services import resume as resume_service

    settings, _llm, runtime = _resume_context()
    try:
        run = resume_service.current_run(settings, runtime.engine, resume_id)
    except _resume_errors() as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from None
    _show(run, as_json)


def _act(resume_id: int, **kwargs) -> None:
    from jobagent.services import resume as resume_service

    settings, llm, runtime = _resume_context()
    try:
        run = resume_service.act_on_resume(
            settings, llm, runtime.provider, runtime.library, runtime.engine, resume_id, **kwargs
        )
    except _resume_errors() as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from None
    _show(run, False)
    if kwargs["action"] == "approve" and run.status != "approved":
        raise typer.Exit(code=2)


@resume_app.command("approve")
def resume_approve(resume_id: Annotated[int, typer.Argument()]) -> None:
    """Approve the draft: renders the PDF and DOCX and freezes them as a snapshot."""
    _act(resume_id, action="approve")


@resume_app.command("edit")
def resume_edit(
    resume_id: Annotated[int, typer.Argument()],
    file: Annotated[Path, typer.Argument(help="JSON file with the edited resume content.")],
) -> None:
    """Replace the content with an edited one; it is validated again before it can be approved."""
    import json

    try:
        content = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        typer.echo(f"Error: cannot read {file}: {exc}", err=True)
        raise typer.Exit(code=1) from None
    _act(resume_id, action="edit", content=content)


@resume_app.command("rewrite")
def resume_rewrite(
    resume_id: Annotated[int, typer.Argument()],
    note: Annotated[str, typer.Option("--note", help="What to change.")] = "",
) -> None:
    """Ask for a new draft. Costs LLM tokens."""
    _act(resume_id, action="rewrite", note=note or None)
