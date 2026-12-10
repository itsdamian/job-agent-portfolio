"""Which features work right now, and what is missing for the rest (spec R3, plan P1).

One answer shared by ``jobagent config check``, ``GET /api/capabilities`` (the home page
banner) and later MCP, so they never disagree. ``compute_capabilities`` is pure: the checks
that touch the outside world (is the embedder up, is there a Gmail token, was the API key
rejected) are made by the probes below and passed in.
"""

import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

import httpx
from pydantic import BaseModel

from jobagent.agents.claim import JudgeConfigError, choose_judge
from jobagent.ingest.gmail import GmailAuthError, load_credentials
from jobagent.llm.base import (
    Effort,
    LLMProvider,
    LLMStatusError,
    StructuredResult,
    UserBlock,
)
from jobagent.llm.keycheck import KeyStatus, check_anthropic_key, check_openai_key
from jobagent.settings import GmailSettings, LLMSettings, Settings
from jobagent.storage.files import LocalFileStore

Status = Literal["available", "degraded", "unavailable"]
Probe = Literal["ok", "not_configured", "unreachable", "invalid"]

ANTHROPIC_KEY = "ANTHROPIC_API_KEY"
OPENAI_KEY = "OPENAI_API_KEY"
EMBEDDER_URL = "JOBAGENT_EMBEDDER_URL"
GMAIL_TOKEN = "JOBAGENT_GMAIL_TOKEN_JSON"


@dataclass(frozen=True, slots=True)
class Feature:
    id: str
    status: Status
    missing: tuple[str, ...] = ()  # environment variables (or steps) that would fix it
    detail: str = ""


@dataclass(frozen=True, slots=True)
class Capabilities:
    features: tuple[Feature, ...]

    def get(self, feature_id: str) -> Feature:
        return next(f for f in self.features if f.id == feature_id)

    @property
    def llm_enabled(self) -> bool:
        """The main model can be called: the LLM features are on, not just the fallbacks."""
        return self.get("jd_parse").status == "available"

    @property
    def all_available(self) -> bool:
        return all(f.status == "available" for f in self.features)


def key_variable(model: str) -> str:
    """The environment variable that holds the key for ``model``'s vendor."""
    return ANTHROPIC_KEY if model.startswith("claude-") else OPENAI_KEY


def _key_set(llm: LLMSettings, variable: str) -> bool:
    key = llm.anthropic_api_key if variable == ANTHROPIC_KEY else llm.openai_api_key
    return key is not None


def _model_access(
    llm: LLMSettings, model: str, rejected: frozenset[str]
) -> tuple[bool, tuple[str, ...], str]:
    """(usable, what is missing, why not) for calling ``model``."""
    variable = key_variable(model)
    if not _key_set(llm, variable):
        return False, (variable,), f"{variable} is not set"
    if variable in rejected:
        return False, (variable,), f"{variable} was rejected by the API"
    return True, (), ""


def compute_capabilities(
    llm: LLMSettings,
    *,
    embedder: Probe,
    gmail: Probe,
    rejected_keys: frozenset[str] = frozenset(),
) -> Capabilities:
    """``embedder`` and ``gmail`` are probe results; ``rejected_keys`` are the key variables an
    online check found invalid (empty when none was made)."""
    main_ok, main_missing, main_why = _model_access(llm, llm.main_model, rejected_keys)
    small_ok, small_missing, small_why = _model_access(llm, llm.small_model, rejected_keys)

    embedder_missing = (EMBEDDER_URL,) if embedder == "not_configured" else ()
    embedder_why = {
        "not_configured": f"{EMBEDDER_URL} is not set",
        "unreachable": "the embedder service does not answer",
        "invalid": "the embedder answers but is not ready",
        "ok": "",
    }[embedder]

    features: list[Feature] = []

    # Screening always works: without the small model the reason comes from a template.
    features.append(
        Feature("screening_reason", "available")
        if small_ok
        else Feature(
            "screening_reason", "degraded", small_missing, f"{small_why}; a template reason is used"
        )
    )
    features.append(
        Feature("jd_parse", "available")
        if main_ok
        else Feature("jd_parse", "unavailable", main_missing, main_why)
    )
    features.append(_feature_needing("retrieval", embedder == "ok", embedder_missing, embedder_why))

    fit_missing = main_missing + embedder_missing
    fit_why = _join(main_why, embedder_why)
    features.append(
        _feature_needing("fit_assessment", main_ok and embedder == "ok", fit_missing, fit_why)
    )

    judge_ok, judge_missing, judge_why = _judge_access(llm, rejected_keys)
    features.append(_feature_needing("claim_judge", judge_ok, judge_missing, judge_why))

    resume_ok = main_ok and embedder == "ok" and judge_ok
    resume_missing = tuple(dict.fromkeys(main_missing + embedder_missing + judge_missing))
    resume_why = _join(main_why, embedder_why, judge_why)
    features.append(_feature_needing("resume_generation", resume_ok, resume_missing, resume_why))

    gmail_missing = (GMAIL_TOKEN,) if gmail == "not_configured" else ()
    gmail_why = {
        "not_configured": "no Gmail token yet; run `jobagent gmail auth`",
        "invalid": "the Gmail token is unusable; run `jobagent gmail auth` again",
        "unreachable": "",
        "ok": "",
    }[gmail]
    features.append(_feature_needing("alert_import", gmail == "ok", gmail_missing, gmail_why))
    return Capabilities(tuple(features))


def _join(*reasons: str) -> str:
    """The reasons, each once: the main model and the judge can lack the same key."""
    return "; ".join(dict.fromkeys(r for r in reasons if r))


def _feature_needing(feature_id: str, usable: bool, missing: tuple[str, ...], why: str) -> Feature:
    if usable:
        return Feature(feature_id, "available")
    return Feature(feature_id, "unavailable", missing, why)


def _judge_access(llm: LLMSettings, rejected: frozenset[str]) -> tuple[bool, tuple[str, ...], str]:
    try:
        choice = choose_judge(llm.main_model, llm.judge_model, llm.small_model)
    except JudgeConfigError as exc:
        return False, ("JOBAGENT_JUDGE_MODEL",), str(exc)
    return _model_access(llm, choice.model, rejected)


# --- probes: the only parts that look outside the process -------------------------------------


def probe_embedder(settings: Settings, *, timeout: float = 2.0) -> Probe:
    """One GET /healthz: 200 means the model is loaded and ready."""
    if settings.embedder_url is None:
        return "not_configured"
    try:
        response = httpx.get(settings.embedder_url.rstrip("/") + "/healthz", timeout=timeout)
    except httpx.HTTPError:
        return "unreachable"
    return "ok" if response.status_code == 200 else "invalid"


def probe_gmail(gmail: GmailSettings) -> Probe:
    """Is there a usable gmail.readonly token (env or file)? No network call is made."""
    token = gmail.gmail_token_json
    try:
        load_credentials(
            token_json=token.get_secret_value() if token else None,
            store=LocalFileStore(gmail.data_dir),
        )
    except GmailAuthError as exc:
        return "not_configured" if "no Gmail token" in str(exc) else "invalid"
    return "ok"


def capabilities(
    settings: Settings,
    llm: LLMSettings,
    gmail: GmailSettings,
    *,
    rejected_keys: frozenset[str] = frozenset(),
) -> Capabilities:
    """The real answer: probes the embedder and the Gmail token."""
    return compute_capabilities(
        llm,
        embedder=probe_embedder(settings),
        gmail=probe_gmail(gmail),
        rejected_keys=rejected_keys,
    )


# --- the online key check ----------------------------------------------------------------------


def check_keys_online(llm: LLMSettings, *, timeout: float = 15.0) -> dict[str, KeyStatus]:
    """Ask each vendor whose key is set (and that a configured model uses) whether it accepts
    it. Keyed by the key's variable name; a key that is not set is not in the result. The
    request is a free model lookup, so no tokens are spent."""
    models = [m for m in (llm.main_model, llm.small_model, llm.judge_model) if m]
    results: dict[str, KeyStatus] = {}
    for variable, check in ((ANTHROPIC_KEY, check_anthropic_key), (OPENAI_KEY, check_openai_key)):
        key = llm.anthropic_api_key if variable == ANTHROPIC_KEY else llm.openai_api_key
        used = [m for m in models if key_variable(m) == variable]
        if key is not None and used:
            results[variable] = check(key.get_secret_value(), used[0], timeout=timeout)
    return results


def rejected_keys(results: dict[str, KeyStatus]) -> frozenset[str]:
    return frozenset(variable for variable, status in results.items() if status == "rejected")


# --- what the API remembers about the keys ------------------------------------------------------


class KeyHealth:
    """Whether each API key was last seen working. Fed by an online check (``refresh``) and by
    real calls (``KeyWatchingProvider``), so a key that stops working is noticed without
    anyone running a command. In memory only: a restart starts from "unknown"."""

    def __init__(self, ttl: timedelta = timedelta(minutes=10)) -> None:
        self._lock = threading.Lock()
        self._ttl = ttl
        self._status: dict[str, KeyStatus] = {}
        self._checked_at: datetime | None = None

    def refresh(self, llm: LLMSettings, now: datetime, *, force: bool = False) -> None:
        """Run the online check unless one ran within the last ``ttl`` (a free request, but
        the home page must not make a vendor call on every visit)."""
        with self._lock:
            if not force and self._checked_at and now - self._checked_at < self._ttl:
                return
        results = check_keys_online(llm)
        with self._lock:
            for variable, status in results.items():
                # A key a real call found rejected stays rejected until a check finds it
                # working: "rate limited" or "unreachable" now says nothing about that.
                if self._status.get(variable) == "rejected" and status != "ok":
                    continue
                self._status[variable] = status
            for variable in set(self._status) - set(results):
                del self._status[variable]  # the key is no longer set
            self._checked_at = now

    def mark(self, variable: str, status: KeyStatus) -> None:
        with self._lock:
            self._status[variable] = status

    @property
    def status(self) -> dict[str, KeyStatus]:
        with self._lock:
            return dict(self._status)

    @property
    def checked_at(self) -> datetime | None:
        with self._lock:
            return self._checked_at

    def rejected(self) -> frozenset[str]:
        return rejected_keys(self.status)


class KeyWatchingProvider(LLMProvider):
    """Tells ``KeyHealth`` what real calls find out: HTTP 401/403 means the key is rejected,
    a call that completes means it works. Errors pass through unchanged."""

    def __init__(self, inner: LLMProvider, health: KeyHealth) -> None:
        self._inner = inner
        self._health = health

    def structured[T: BaseModel](
        self,
        system: str,
        user_blocks: Sequence[UserBlock],
        schema: type[T],
        *,
        model: str,
        effort: Effort | None = None,
        max_tokens: int,
    ) -> StructuredResult[T]:
        try:
            result = self._inner.structured(
                system, user_blocks, schema, model=model, effort=effort, max_tokens=max_tokens
            )
        except LLMStatusError as exc:
            if exc.status_code == 401:  # a 403 can be about one model, not the key
                self._health.mark(key_variable(model), "rejected")
            raise
        self._health.mark(key_variable(model), "ok")
        return result


ProbeFn = Callable[[], Probe]
