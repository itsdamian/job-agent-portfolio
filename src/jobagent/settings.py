"""Application settings, read only from environment variables (plan D14).

No .env file is loaded and no host-specific default (localhost, absolute paths)
is baked in, so the same code runs locally and on a cloud host.
"""

from pathlib import Path
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import StringConstraints, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_PREFIX = "JOBAGENT_"

# Empty or blank values count as unset: docker compose turns an unset ${VAR} into "".
NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class SettingsError(Exception):
    """Raised when the environment does not form a valid configuration."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix=ENV_PREFIX, extra="ignore")

    database_url: NonEmptyStr
    data_dir: Path = Path("data")
    timezone: NonEmptyStr = "Asia/Taipei"
    auth_mode: Literal["none", "token"] = "none"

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


def load_settings() -> Settings:
    """Build Settings from the environment, turning validation errors into one line.

    Messages never echo the offending value of secrets such as DATABASE_URL.
    """
    try:
        return Settings()
    except ValidationError as exc:
        problems = []
        for err in exc.errors():
            name = ENV_PREFIX + str(err["loc"][0]).upper() if err["loc"] else "?"
            if err["type"] == "missing":
                problems.append(f"{name} is required but not set")
            elif err["type"] == "string_too_short":
                problems.append(f"{name} is set but empty")
            else:
                problems.append(f"{name}: {err['msg'].removeprefix('Value error, ')}")
        raise SettingsError("Invalid configuration: " + "; ".join(problems)) from None
