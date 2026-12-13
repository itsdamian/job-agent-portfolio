"""Application settings, read only from environment variables (plan D14).

No .env file is loaded and no host-specific default (localhost, absolute paths)
is baked in, so the same code runs locally and on a cloud host.
"""

import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    Field,
    SecretStr,
    StringConstraints,
    ValidationError,
    ValidationInfo,
    field_validator,
)
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

ENV_PREFIX = "JOBAGENT_"
_DB_SCHEMES = ("postgresql", "postgres", "postgresql+psycopg")
_ENCODE_HINT = "special characters in the password (@ / : # %) must be percent-encoded"

# Empty or blank values count as unset: docker compose turns an unset ${VAR} into "".
NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def _refuse_json_constant(name: str) -> None:
    """json.loads accepts NaN and Infinity by default; a price must be a real number."""
    raise ValueError(name)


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
    # Sonnet by default: a fork pays for every run. Opus is a one-variable switch away.
    main_model: NonEmptyStr = "claude-sonnet-5-5"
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
    # "Prepare application" refuses to start when today's spend plus its estimated cost would
    # pass this (USD); once this many runs started today, the next one needs an explicit
    # confirmation. Provisional defaults until measured on the real flow (task P5b-3).
    daily_llm_budget_usd: Decimal = Field(default=Decimal("3"), ge=0, le=100000)
    prepare_confirm_after: int = Field(default=3, ge=0, le=1000)
    # JSON {"model-id": {"input": 3, "output": 15}}, USD per million tokens. Replaces the
    # built-in price of those models, for when the published prices change.
    price_overrides: Annotated[dict[str, dict[str, float]], NoDecode] | None = None

    @field_validator("price_overrides", mode="before")
    @classmethod
    def _price_overrides_json(cls, value: object) -> object:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        shape = 'a JSON object such as {"model": {"input": 3, "output": 15}}'
        if isinstance(value, str):
            try:
                value = json.loads(value, parse_constant=_refuse_json_constant)
            except ValueError:  # includes JSONDecodeError
                raise ValueError(f"must be {shape}") from None
        if not isinstance(value, dict):
            raise ValueError(f"must be {shape}")
        for entry in value.values():
            if not isinstance(entry, dict) or set(entry) != {"input", "output"}:
                raise ValueError(f"every model needs exactly input and output: {shape}")
            for price in entry.values():
                is_number = isinstance(price, int | float) and not isinstance(price, bool)
                if not is_number or not 0 <= price <= 100000:  # False for NaN too
                    raise ValueError("prices are numbers from 0 to 100000 USD per million tokens")
        return value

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
    # Who the resume is for: name and contact lines (data/profile.yaml). Demo mode falls back to
    # seed/demo/profile.yaml so a fresh fork can generate a resume without writing anything.
    profile_file: Path = Path("data/profile.yaml")
    # Folder with NotoSansTC-Regular.otf and -Bold.otf, and the Typst CLI, for the PDF resume.
    font_dir: Path = Path("/usr/local/share/fonts/noto-sans-tc")
    typst_bin: NonEmptyStr = "typst"
    timezone: NonEmptyStr = "Asia/Taipei"
    auth_mode: Literal["none", "token"] = "none"
    # Bearer token for the API when auth_mode is "token" (plan D10, D14).
    api_token: SecretStr | None = Field(default=None, validate_default=True)
    # Demo mode hides private experience items everywhere (plan D3), whatever callers ask.
    demo_mode: bool = False
    # Embedder service base URL, e.g. http://embedder:8000 inside compose. Optional here
    # because not every command needs it; retrieval raises a clear error when it is unset.
    embedder_url: str | None = None
    embedder_timeout: float = Field(default=180.0, gt=0, le=600)
    # Must not exceed the embedder service's JOBAGENT_EMBEDDER_MAX_BATCH (64 by default).
    embedder_batch_size: int = Field(default=16, ge=1, le=64)
    # Daily import time in `timezone` (HH:MM) and how stale the last success may get before the
    # worker catches up at start (plan D5, R3: the laptop may have slept through the schedule).
    ingest_time: str = "06:30"
    ingest_catch_up_hours: int = Field(default=20, ge=1, le=72)
    # First-pass screening: how much relevance counts against the search direction (0-1).
    screen_relevance_weight: float = Field(default=0.6, ge=0, le=1)

    @field_validator("database_url")
    @classmethod
    def _database_url_parses(cls, value: str) -> str:
        # Messages must never include the URL: it carries the password. SQLAlchemy is loaded here,
        # not at import time: `jobagent --help` and `jobagent version` never need it.
        from sqlalchemy.engine import make_url
        from sqlalchemy.exc import ArgumentError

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

    @field_validator("api_token", mode="before")
    @classmethod
    def _blank_token_is_unset(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("api_token")
    @classmethod
    def _token_when_required(
        cls, value: SecretStr | None, info: ValidationInfo
    ) -> SecretStr | None:
        if info.data.get("auth_mode") == "token":
            if value is None:
                raise ValueError("is required when JOBAGENT_AUTH_MODE=token")
            if len(value.get_secret_value()) < 16:
                raise ValueError(
                    "must be at least 16 characters (generate one with `openssl rand -hex 24`)"
                )
        return value

    @field_validator("ingest_time")
    @classmethod
    def _ingest_time_is_hh_mm(cls, value: str) -> str:
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value.strip()):
            raise ValueError("must be a time written HH:MM, e.g. 06:30")
        return value.strip()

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


GMAIL_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_DOMAIN = re.compile(r"(?=.{1,253}$)[a-z0-9-]{1,63}(?:\.[a-z0-9-]{1,63})+")


class GmailSettings(BaseSettings):
    """Gmail alert import (plan D5, D14): label, look-back window, sender allow-list and the
    OAuth material, all from the environment. Needs no database."""

    model_config = SettingsConfigDict(env_prefix=ENV_PREFIX, extra="ignore")

    # Only mail under this label is read (spec 4.1); the system never changes labels.
    gmail_label: NonEmptyStr = "job-alerts"
    # Overlapping windows are harmless: processed message ids are skipped (also catches up
    # after a laptop slept through the schedule, risk R3).
    gmail_newer_than_days: int = Field(default=3, ge=1, le=30)
    # Only mail from these domains (and their subdomains) is downloaded; v1 has parsers for
    # LinkedIn and Indeed only. Comma separated.
    gmail_sender_domains: Annotated[list[str], NoDecode] = ["linkedin.com", "indeed.com"]
    # Require Gmail's own DKIM pass for one of those domains (the From header alone is forgeable).
    gmail_require_dkim: bool = True
    # Authorised-user token JSON as a secret (cloud hosts, plan D14). Unset = the token file
    # in the data directory written by `jobagent gmail auth`.
    gmail_token_json: SecretStr | None = None
    # The OAuth desktop-client file downloaded from Google Cloud; only `gmail auth` needs it.
    gmail_client_secret_file: Path | None = None
    data_dir: Path = Path("data")

    @field_validator("gmail_label")
    @classmethod
    def _label_is_plain(cls, value: str) -> str:
        if not GMAIL_LABEL.fullmatch(value):
            raise ValueError("must be letters, digits, '-' or '_' (no spaces or search operators)")
        return value

    @field_validator("gmail_sender_domains", mode="before")
    @classmethod
    def _split_domains(cls, value: object) -> object:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value

    @field_validator("gmail_sender_domains")
    @classmethod
    def _domains_are_hostnames(cls, value: list[str]) -> list[str]:
        domains = [d.lower().strip(".") for d in value]
        if not domains:
            raise ValueError("needs at least one domain")
        for domain in domains:
            if not _DOMAIN.fullmatch(domain):
                raise ValueError("entries must be bare domains such as linkedin.com")
        return domains

    @field_validator("gmail_token_json", "gmail_client_secret_file", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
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


def load_gmail_settings() -> GmailSettings:
    return _load(GmailSettings)


def load_experience_settings() -> ExperienceSettings:
    """Only the experience settings, so linting YAML does not require a database URL."""
    return _load(ExperienceSettings)


def load_llm_settings() -> LLMSettings:
    return _load(LLMSettings)
