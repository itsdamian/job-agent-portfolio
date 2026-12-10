import pytest

from jobagent.settings import SettingsError, load_llm_settings

KEY = "sk-ant-secret-0123456789"
VARS = (
    "JOBAGENT_MAIN_MODEL",
    "JOBAGENT_SMALL_MODEL",
    "JOBAGENT_JUDGE_MODEL",
    "JOBAGENT_LLM_TIMEOUT",
    "JOBAGENT_PRICE_OVERRIDES",
    "JOBAGENT_DAILY_LLM_BUDGET_USD",
    "JOBAGENT_PREPARE_CONFIRM_AFTER",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in VARS:
        monkeypatch.delenv(name, raising=False)


def test_defaults_follow_plan_d2():
    settings = load_llm_settings()

    assert settings.main_model == "claude-sonnet-5-5"
    assert settings.small_model == "claude-haiku-5-5"
    assert settings.judge_model is None
    assert settings.anthropic_api_key is None
    assert settings.openai_api_key is None
    assert settings.llm_timeout == 300.0


def test_models_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("JOBAGENT_MAIN_MODEL", "claude-sonnet-5-5")
    monkeypatch.setenv("JOBAGENT_SMALL_MODEL", "claude-haiku-4-5")
    monkeypatch.setenv("JOBAGENT_JUDGE_MODEL", "gpt-5")

    settings = load_llm_settings()

    assert (settings.main_model, settings.small_model, settings.judge_model) == (
        "claude-sonnet-5-5",
        "claude-haiku-4-5",
        "gpt-5",
    )


def test_keys_use_the_vendor_variable_names(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-secret")

    settings = load_llm_settings()

    assert settings.anthropic_api_key.get_secret_value() == KEY
    assert settings.openai_api_key.get_secret_value() == "sk-openai-secret"


def test_keys_never_appear_in_repr_or_dump(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)

    settings = load_llm_settings()

    assert KEY not in repr(settings)
    assert KEY not in str(settings)
    assert KEY not in settings.model_dump_json()


@pytest.mark.parametrize("name", ["JOBAGENT_JUDGE_MODEL", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"])
def test_blank_optional_values_count_as_unset(monkeypatch, name):
    # docker compose passes an unset ${VAR} as "".
    monkeypatch.setenv(name, "  ")

    settings = load_llm_settings()

    assert settings.judge_model is None
    assert settings.anthropic_api_key is None
    assert settings.openai_api_key is None


def test_blank_required_model_names_the_variable(monkeypatch):
    monkeypatch.setenv("JOBAGENT_MAIN_MODEL", "")

    with pytest.raises(SettingsError, match="JOBAGENT_MAIN_MODEL is set but empty"):
        load_llm_settings()


@pytest.mark.parametrize("value", ["0", "-1", "99999", "abc"])
def test_bad_timeout_is_rejected_with_the_variable_name(monkeypatch, value):
    monkeypatch.setenv("JOBAGENT_LLM_TIMEOUT", value)

    with pytest.raises(SettingsError, match="JOBAGENT_LLM_TIMEOUT"):
        load_llm_settings()


def test_price_overrides_are_unset_by_default_and_blank_means_unset(monkeypatch):
    assert load_llm_settings().price_overrides is None
    monkeypatch.setenv("JOBAGENT_PRICE_OVERRIDES", "  ")  # compose turns an unset ${VAR} into ""
    assert load_llm_settings().price_overrides is None


def test_price_overrides_come_from_a_json_variable(monkeypatch):
    monkeypatch.setenv(
        "JOBAGENT_PRICE_OVERRIDES", '{"claude-sonnet-5-5": {"input": 3, "output": 15}}'
    )

    assert load_llm_settings().price_overrides == {"claude-sonnet-5-5": {"input": 3, "output": 15}}


def test_price_overrides_that_are_not_json_are_refused_without_echoing_the_value(monkeypatch):
    monkeypatch.setenv("JOBAGENT_PRICE_OVERRIDES", "not-json-SECRETMARK")

    with pytest.raises(SettingsError) as exc_info:
        load_llm_settings()

    assert "JOBAGENT_PRICE_OVERRIDES" in str(exc_info.value)
    assert "SECRETMARK" not in str(exc_info.value)


def test_budget_defaults_and_environment(monkeypatch):
    from decimal import Decimal

    settings = load_llm_settings()
    assert settings.daily_llm_budget_usd == Decimal("3") and settings.prepare_confirm_after == 3

    monkeypatch.setenv("JOBAGENT_DAILY_LLM_BUDGET_USD", "1.25")
    monkeypatch.setenv("JOBAGENT_PREPARE_CONFIRM_AFTER", "0")
    settings = load_llm_settings()
    assert settings.daily_llm_budget_usd == Decimal("1.25") and settings.prepare_confirm_after == 0


@pytest.mark.parametrize(
    ("name", "bad"),
    [
        ("JOBAGENT_DAILY_LLM_BUDGET_USD", "-1"),
        ("JOBAGENT_DAILY_LLM_BUDGET_USD", "abc"),
        ("JOBAGENT_PREPARE_CONFIRM_AFTER", "-1"),
        ("JOBAGENT_PREPARE_CONFIRM_AFTER", "1.5"),
    ],
)
def test_bad_budget_values_are_refused_by_name(monkeypatch, name, bad):
    monkeypatch.setenv(name, bad)

    with pytest.raises(SettingsError) as exc_info:
        load_llm_settings()

    assert name in str(exc_info.value)


@pytest.mark.parametrize(
    "bad",
    [
        '{"m": {"input": Infinity, "output": 1}}',
        '{"m": {"input": NaN, "output": 1}}',
        '{"m": {"input": 1e30, "output": 1}}',
        '{"m": {"input": true, "output": 1}}',
        '{"m": {"input": -1, "output": 1}}',
        '{"m": {"input": 1}}',
        '{"m": 5}',
        "[1, 2]",
    ],
)
def test_price_overrides_that_cannot_be_priced_are_refused_at_startup(monkeypatch, bad):
    monkeypatch.setenv("JOBAGENT_PRICE_OVERRIDES", bad)

    with pytest.raises(SettingsError) as exc_info:
        load_llm_settings()

    assert "JOBAGENT_PRICE_OVERRIDES" in str(exc_info.value)
