"""jobagent command-line entry point."""

from importlib.metadata import version as package_version

import typer

from jobagent.settings import SettingsError, load_settings

app = typer.Typer(help="Personal job-search agent.", no_args_is_help=True)
config_app = typer.Typer(help="Inspect configuration.", no_args_is_help=True)
app.add_typer(config_app, name="config")


@app.callback()
def main() -> None:
    """Personal job-search agent."""


@app.command()
def version() -> None:
    """Print the installed jobagent version."""
    typer.echo(package_version("jobagent"))


@config_app.command("check")
def config_check() -> None:
    """Validate settings from JOBAGENT_* environment variables."""
    try:
        load_settings()
    except SettingsError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from None
    typer.echo("Configuration OK")
