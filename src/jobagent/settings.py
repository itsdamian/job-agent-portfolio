"""Application settings, read only from environment variables (plan D14).

No .env file is loaded and no host-specific default (localhost, absolute paths)
is baked in, so the same code runs locally and on a cloud host.
"""

from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, StringConstraints, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

ENV_PREFIX = "JOBAGENT_"
_DB_SCHEMES = ("postgresql", "postgres", "postgresql+psycopg")
_ENCODE_HINT = "special characters in the password (@ / : # %) must be percent-encoded"

# Empty or blank values count as unset: docker compose turns an unset ${VAR} into "".
NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class SettingsError(Exception):
    """Raised when the environment does not form a valid configuration."""


class ExperienceSettings(BaseSettings):
    """Settings for the experience YAML files; needs no database (``experience lint``)."""

    model_config = SettingsConfigDict(env_prefix=ENV_PREFIX, extra="ignore")

    # User-written YAML read straight from this directory (not through FileStore).
    experience_dir: Path = Path("data/experience")
    # One fact per item (plan R7): longer texts usually describe several things.
    experience_max_text_chars: int = Field(default=300, ge=50, le=2000)

    @field_validator("experience_dir", mode="before")
    @classmethod
    def _experience_dir_not_blank(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            raise ValueError("must not be empty")
        return value


class LLMSettings(BaseSettings):
    """Models and API keys for the LLM providers (plan D2); needs no database.

    Models come from JOBAGENT_* variables. The keys use the vendors' own variable names
    (ANTHROPIC_API_KEY, OPENAI_API_KEY) and are only ever read from the environment. They
    are SecretStr, so they never show up in a repr, and error messages never echo them.
    """

    model_config = SettingsConfigDict(env_prefix=ENV_PREFIX, extra="ignore")

    # Parsing, fit assessment and resume generation.
    main_model: NonEmptyStr = "claude-opus-5-5"
    # Many small jobs: screening reasons, alert fallback parsing.
    small_model: NonEmptyStr = "claude-haiku-5-5"
    # claim_supported judge; must differ from the generating model (D2). Unset = the judge
    # falls back to an Anthropic model, which the judge itself decides and reports.
    judge_model: NonEmptyStr | None = None
    anthropic_api_key: SecretStr | None = Field(default=None, validation_alias="ANTHROPIC_API_KEY")
    openai_api_key: SecretStr | None = Field(default=None, validation_alias="OPENAI_API_KEY")
    # Seconds per request; reasoning-heavy calls can take minutes.
    llm_timeout: float = Field(default=300.0, gt=0, le=1800)
    # Version-controlled prompt files (prompts/*.md); the image must carry them (plan D2).
    prompts_dir: Path = Path("prompts")

    @field_validator("prompts_dir", mode="before")
    @classmethod
    def _prompts_dir_not_blank(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("judge_model", "anthropic_api_key", "openai_api_key", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        # compose turns an unset ${VAR} into "".
        if isinstance(value, str) and not value.strip():
            return None
        return value


class Settings(ExperienceSettings):
    database_url: NonEmptyStr
    # Hand-written YAML that seeds job_preference when the database has none (plan D4).
    preference_file: Path = Path("data/preference.yaml")
    data_dir: Path = Path("data")
    timezone: NonEmptyStr = "Asia/Taipei"
    auth_mode: Literal["none", "token"] = "none"
    # Demo mode hides private experience items everywhere (plan D3), whatever callers ask.
    demo_mode: bool = False
    # Embedder service base URL, e.g. http://embedder:8000 inside compose. Optional here
    # because not every command needs it; retrieval raises a clear error when it is unset.
    embedder_url: str | None = None
    embedder_timeout: float = Field(default=180.0, gt=0, le=600)
    # Must not exceed the embedder service's JOBAGENT_EMBEDDER_MAX_BATCH (64 by default).
    embedder_batch_size: int = Field(default=16, ge=1, le=64)

    @field_validator("database_url")
    @classmethod
    def _database_url_parses(cls, value: str) -> str:
        # Messages must never include the URL: it carries the password.
        try:
            url = make_url(value)
        except (ValueError, ArgumentError):
            raise ValueError(f"cannot be parsed ({_ENCODE_HINT})") from None
        if url.drivername not in _DB_SCHEMES:
            raise ValueError("must start with postgresql:// or postgresql+psycopg://")
        if not url.host:
            raise ValueError("has no host")
        # An unencoded '@' or '/' in the password shifts parts into host or database.
        if "@" in url.host or "@" in (url.database or "") or "/" in (url.database or ""):
            raise ValueError(f"looks mis-parsed ({_ENCODE_HINT})")
        if url.port is not None and not 1 <= url.port <= 65535:
            raise ValueError("has a port outside 1-65535")
        return value

    @field_validator("embedder_url", mode="before")
    @classmethod
    def _embedder_url_is_http(cls, value: object) -> object:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None  # compose passes an unset ${VAR} as ""
        if not isinstance(value, str):
            raise ValueError("must be a string")
        value = value.strip()
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("must be an http:// or https:// URL with a host")
        return value.rstrip("/")

    @field_validator("preference_file", mode="before")
    @classmethod
    def _preference_file_not_blank(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("demo_mode", mode="before")
    @classmethod
    def _blank_demo_mode_is_false(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return False  # compose passes an unset ${VAR} as ""
        return value

    @field_validator("data_dir", mode="before")
    @classmethod
    def _data_dir_not_blank(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("timezone")
    @classmethod
    def _timezone_exists(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(f"unknown IANA timezone {value!r}") from None
        return value


def _load[T: BaseSettings](cls: type[T]) -> T:
    """Build ``cls`` from the environment, turning validation errors into one line.

    Messages never echo the offending value of secrets such as DATABASE_URL.
    """
    try:
        return cls()
    except ValidationError as exc:
        problems = []
        for err in exc.errors():
            raw = str(err["loc"][0]) if err["loc"] else ""
            # Fields read through a validation_alias already carry their full env name.
            name = raw if raw.isupper() else ENV_PREFIX + raw.upper() if raw else "?"
            if err["type"] == "missing":
                problems.append(f"{name} is required but not set")
            elif err["type"] == "string_too_short":
                problems.append(f"{name} is set but empty")
            else:
                problems.append(f"{name}: {err['msg'].removeprefix('Value error, ')}")
        raise SettingsError("Invalid configuration: " + "; ".join(problems)) from None


def load_settings() -> Settings:
    return _load(Settings)


def load_experience_settings() -> ExperienceSettings:
    """Only the experience settings, so linting YAML does not require a database URL."""
    return _load(ExperienceSettings)


def load_llm_settings() -> LLMSettings:
    return _load(LLMSettings)
