"""Job-search preferences: YAML file -> database (plan D4).

The database is the source of truth (the frontend edits it). The YAML file only initializes
an empty database, unless the user explicitly forces an overwrite.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import psycopg
import yaml
from pydantic import ValidationError
from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from jobagent.core.preference import JobPreference, preference_diff

# The duplicate-key-rejecting SafeLoader is shared with the experience files.
from jobagent.services.experience import _UniqueKeyLoader, _yaml_error
from jobagent.settings import Settings
from jobagent.storage.db import first_line, make_engine, scrub_password
from jobagent.storage.repos import preference as repo


class PreferenceFileError(Exception):
    """The preference YAML is missing or invalid; ``problems`` lists every issue."""

    def __init__(self, path: Path, problems: list[str]) -> None:
        super().__init__(f"{path}: {len(problems)} problem(s) in the preference file")
        self.path = path
        self.problems = problems


class PreferenceDatabaseError(Exception):
    """A database operation failed. One line, never contains the password."""


@dataclass(frozen=True)
class InitResult:
    status: Literal["initialized", "kept", "overwritten", "unchanged"]
    diff: list[str] = field(default_factory=list)


def load_preference_file(path: Path) -> JobPreference:
    """Parse and validate the YAML file, raising PreferenceFileError with every problem."""
    if not path.is_file():
        raise PreferenceFileError(path, ["file not found"])
    try:
        content = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise PreferenceFileError(path, ["file is not valid UTF-8"]) from None
    except OSError as exc:
        raise PreferenceFileError(path, [f"cannot read file: {exc.strerror or exc}"]) from None
    try:
        data = yaml.load(content, Loader=_UniqueKeyLoader)  # a SafeLoader subclass
    except yaml.YAMLError as exc:
        raise PreferenceFileError(path, [_yaml_error(exc)]) from None
    if not isinstance(data, dict):
        raise PreferenceFileError(path, ["top level must be a mapping of fields"])
    try:
        return JobPreference.model_validate(data)
    except ValidationError as exc:
        raise PreferenceFileError(path, _problems(exc)) from None


def _problems(error: ValidationError) -> list[str]:
    problems = []
    for err in error.errors():
        where = ".".join(str(p) for p in err["loc"])
        msg = err["msg"].removeprefix("Value error, ")
        if err["type"] == "extra_forbidden":
            problems.append(f"unknown field {where!r}")
        else:
            problems.append(f"{where}: {msg}" if where else msg)
    return problems


def _database_error(exc: Exception, settings: Settings) -> PreferenceDatabaseError:
    orig = exc.orig if isinstance(exc, DBAPIError) else exc
    detail = scrub_password(first_line(str(orig)), settings.database_url)
    return PreferenceDatabaseError(f"database error: {detail}")


class PreferenceChangedError(Exception):
    """The stored preferences changed after the diff was shown; nothing was written."""


_NOT_GIVEN = object()


def init_preference(
    settings: Settings,
    *,
    path: Path | None = None,
    force: bool = False,
    expected_current: JobPreference | None | object = _NOT_GIVEN,
    engine: Engine | None = None,
) -> InitResult:
    """Write the YAML into job_preference when the table is empty.

    With an existing row, nothing is written unless ``force``; the diff is returned either
    way so the caller can show what the YAML would change. ``expected_current`` is what the
    user saw when shown the diff: if the stored row differs from it, PreferenceChangedError
    is raised instead of overwriting something they did not review.
    """
    wanted = load_preference_file(path or settings.preference_file)
    own_engine = engine is None
    engine = engine or make_engine(settings.database_url)
    try:
        with engine.begin() as conn:
            current = repo.get(conn, for_update=True)
            if expected_current is not _NOT_GIVEN and current != expected_current:
                raise PreferenceChangedError(
                    "job_preference changed after the differences were shown; nothing was "
                    "written, run the command again"
                )
            if current is None:
                if repo.insert_if_absent(conn, wanted):
                    return InitResult("initialized")
                # Another init won the race; treat its row as the existing one.
                current = repo.get(conn, for_update=True)
                assert current is not None
            diff = preference_diff(current, wanted)
            if not diff:
                return InitResult("unchanged")
            if not force:
                return InitResult("kept", diff)
            repo.save(conn, wanted)
            return InitResult("overwritten", diff)
    except (SQLAlchemyError, psycopg.Error) as exc:
        raise _database_error(exc, settings) from None
    finally:
        if own_engine:
            engine.dispose()


@dataclass(frozen=True)
class Preview:
    """What a forced init would do: the stored row it would replace and the diff."""

    current: JobPreference | None
    diff: list[str]


def preview_overwrite(
    settings: Settings, *, path: Path | None = None, engine: Engine | None = None
) -> Preview:
    wanted = load_preference_file(path or settings.preference_file)
    current = get_preference(settings, engine=engine)
    return Preview(current, [] if current is None else preference_diff(current, wanted))


def get_preference(settings: Settings, *, engine: Engine | None = None) -> JobPreference | None:
    own_engine = engine is None
    engine = engine or make_engine(settings.database_url)
    try:
        with engine.connect() as conn:
            return repo.get(conn)
    except (SQLAlchemyError, psycopg.Error) as exc:
        raise _database_error(exc, settings) from None
    finally:
        if own_engine:
            engine.dispose()


def save_preference(
    settings: Settings, preference: JobPreference, *, engine: Engine | None = None
) -> None:
    """Replace the stored preference (the frontend's edit). The database is the source of
    truth, so this wins over the YAML file, which only ever initialises an empty database."""
    own_engine = engine is None
    engine = engine or make_engine(settings.database_url)
    try:
        with engine.begin() as conn:
            repo.save(conn, preference)
    except (SQLAlchemyError, psycopg.Error) as exc:
        raise _database_error(exc, settings) from None
    finally:
        if own_engine:
            engine.dispose()


def to_yaml(preference: JobPreference) -> str:
    """The preference in the same YAML shape the file uses."""
    return yaml.safe_dump(preference.model_dump(mode="json"), allow_unicode=True, sort_keys=False)
