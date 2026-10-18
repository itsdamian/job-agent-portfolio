"""The api and the worker refuse to start when an enabled rule has no function (Task 38)."""

import logging
from types import SimpleNamespace

import pytest

from jobagent.api import app as api_app
from jobagent.services import rules
from jobagent.settings import LLMSettings, Settings
from jobagent.worker import main as worker

DB = "postgresql+psycopg://u:p@db:5432/x"


def missing():
    return rules.UnknownRuleFunctionError({"my-rule": "no_such_function"})


def test_the_worker_exits_with_the_rule_and_function_named(monkeypatch, caplog):
    monkeypatch.setattr(worker, "load_settings", lambda: Settings(database_url=DB))
    monkeypatch.setattr(worker, "load_llm_settings", lambda: LLMSettings())
    monkeypatch.setattr(worker, "load_gmail_settings", lambda: object())
    monkeypatch.setattr(worker.daily, "build_daily_deps", lambda *args: object())

    def refuse(settings):
        raise missing()

    monkeypatch.setattr(worker.rules, "ensure_rules_for", refuse)

    with (
        caplog.at_level(logging.ERROR, logger="jobagent.worker"),
        pytest.raises(SystemExit) as caught,
    ):
        worker.main()

    assert caught.value.code == 1
    assert "my-rule" in caplog.text and "no_such_function" in caplog.text


def test_the_api_factory_raises_before_serving(monkeypatch):
    monkeypatch.setattr(api_app, "load_settings", lambda: Settings(database_url=DB))
    monkeypatch.setattr(api_app, "load_llm_settings", lambda: LLMSettings())
    monkeypatch.setattr(api_app, "load_gmail_settings", lambda: object())
    monkeypatch.setattr(api_app, "build_runtime", lambda *args: SimpleNamespace(engine=object()))

    def refuse(engine):
        raise missing()

    monkeypatch.setattr(api_app.rules, "ensure_rules", refuse)

    with pytest.raises(rules.UnknownRuleFunctionError):
        api_app.default_deps()


def test_a_healthy_table_lets_the_worker_go_on_to_build_the_scheduler(monkeypatch):
    called = []
    monkeypatch.setattr(worker, "load_settings", lambda: Settings(database_url=DB))
    monkeypatch.setattr(worker, "load_llm_settings", lambda: LLMSettings())
    monkeypatch.setattr(worker, "load_gmail_settings", lambda: object())
    monkeypatch.setattr(worker.daily, "build_daily_deps", lambda *args: object())
    monkeypatch.setattr(worker.rules, "ensure_rules_for", lambda settings: called.append("rules"))

    class Stop(Exception):
        pass

    def stop(*args, **kwargs):
        raise Stop

    monkeypatch.setattr(worker, "build_scheduler", stop)

    with pytest.raises(Stop):
        worker.main()

    assert called == ["rules"]
