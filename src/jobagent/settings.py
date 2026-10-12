"""Application settings, read only from environment variables (plan D14).

No .env file is loaded and no host-specific default (localhost, absolute paths)
is baked in, so the same code runs locally and on a cloud host.
"""

from pathlib import Path
from typing import Literal

from pydantic import ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_PREFIX = "JOBAGENT_"


class SettingsError(Exception):
    """Raised when the environment does not form a valid configuration."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix=ENV_PREFIX, extra="ignore")

    database_url: str
    data_dir: Path = Path("data")
    timezone: str = "Asia/Taipei"
    auth_mode: Literal["none", "token"] = "none"


def load_settings() -> Settings:
    """Build Settings from the environment, turning validation errors into one line."""
    try:
        return Settings()
    except ValidationError as exc:
        problems = []
        for err in exc.errors():
            name = ENV_PREFIX + str(err["loc"][0]).upper() if err["loc"] else "?"
            if err["type"] == "missing":
                problems.append(f"{name} is required but not set")
            else:
                problems.append(f"{name}: {err['msg']}")
        raise SettingsError("Invalid configuration: " + "; ".join(problems)) from None
