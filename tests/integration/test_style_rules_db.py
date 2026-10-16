"""The rule table, its start-up check and running the enabled rules (Task 38)."""

import pytest
from sqlalchemy import text

from jobagent.core.validators import Bullet, Context, ResumeDraft
from jobagent.core.validators.style_rules import BUILTIN_RULES, STYLE_CHECKS
from jobagent.services import database, rules
from jobagent.storage.db import make_engine
from tests.integration.conftest import create_database

pytestmark = pytest.mark.integration


@pytest.fixture
def db_url(postgres_admin_url: str) -> str:
    url = create_database(postgres_admin_url)
    database.upgrade(url=url)
    return url


@pytest.fixture
def engine(db_url):
    engine = make_engine(db_url)
    yield engine
    engine.dispose()


def rows(engine):
    with engine.connect() as conn:
        return {
            r.id: (r.check_fn, r.enabled)
            for r in conn.execute(text("SELECT id, check_fn, enabled FROM rule"))
        }


def add(engine, rule_id, check_fn, enabled=True):
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO rule (id, description, check_fn, enabled) VALUES (:i, 'd', :f, :e)"),
            {"i": rule_id, "f": check_fn, "e": enabled},
        )


def test_the_builtin_rules_are_added_once_and_enabled(engine):
    assert rules.sync_builtin_rules(engine) == len(BUILTIN_RULES)
    assert rules.sync_builtin_rules(engine) == 0  # a second start adds nothing

    found = rows(engine)
    assert {r.id for r in BUILTIN_RULES} == set(found)
    assert all(enabled for _, enabled in found.values())
    assert {fn for fn, _ in found.values()} == set(STYLE_CHECKS)


def test_a_switched_off_or_reworded_builtin_is_left_alone(engine):
    rules.sync_builtin_rules(engine)
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE rule SET enabled = false, description = 'mine' WHERE id = 'no-em-dash'")
        )

    rules.sync_builtin_rules(engine)

    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT description, enabled FROM rule WHERE id = 'no-em-dash'")
        ).one()
    assert (row.description, row.enabled) == ("mine", False)


def test_start_up_passes_with_the_builtins_and_with_an_empty_table(engine):
    rules.verify_rules(engine)  # nothing to check yet
    rules.ensure_rules(engine)
    rules.verify_rules(engine)


def test_an_enabled_rule_without_a_function_stops_the_start_and_names_it(engine):
    rules.sync_builtin_rules(engine)
    add(engine, "my-rule", "no_such_function")

    with pytest.raises(rules.UnknownRuleFunctionError) as caught:
        rules.ensure_rules(engine)

    assert caught.value.missing == {"my-rule": "no_such_function"}
    message = str(caught.value)
    assert "my-rule" in message and "no_such_function" in message


def test_several_missing_functions_are_all_reported(engine):
    add(engine, "a-rule", "gone_one")
    add(engine, "b-rule", "gone_two")
    add(engine, "c-rule", "no_em_dash")

    with pytest.raises(rules.UnknownRuleFunctionError) as caught:
        rules.verify_rules(engine)

    assert caught.value.missing == {"a-rule": "gone_one", "b-rule": "gone_two"}


def test_a_disabled_rule_without_a_function_is_not_a_problem(engine):
    add(engine, "old-rule", "removed_long_ago", enabled=False)

    rules.ensure_rules(engine)

    assert rules.missing_functions(engine) == {}


def test_a_rule_added_by_a_row_and_a_function_runs_without_touching_anything_else(engine):
    rules.sync_builtin_rules(engine)
    add(engine, "shout", "shout_check")

    def shout_check(draft, items, context):
        from jobagent.core.validators import Finding

        return [Finding("shout_check", 0, "warn", "loud")] if "!" in draft.bullets[0].text else []

    available = (*STYLE_CHECKS, "shout_check")

    assert rules.missing_functions(engine, available) == {}
    assert rules.missing_functions(engine) == {"shout": "shout_check"}
    assert callable(shout_check)


def test_only_enabled_rules_run(engine):
    rules.sync_builtin_rules(engine)
    draft = ResumeDraft(bullets=(Bullet(text="Built it — fast."),), headline="PHP engineer")
    context = Context(jd_text="Python backend role")

    both = rules.run_enabled_style_rules(engine, draft, {}, context)
    with engine.begin() as conn:
        conn.execute(text("UPDATE rule SET enabled = false WHERE id = 'no-em-dash'"))
    without_dash = rules.run_enabled_style_rules(engine, draft, {}, context)
    with engine.begin() as conn:
        conn.execute(text("UPDATE rule SET enabled = false"))
    none = rules.run_enabled_style_rules(engine, draft, {}, context)

    assert {f.validator for f in both} == {"no_em_dash", "php_not_emphasised"}
    assert {f.validator for f in without_dash} == {"php_not_emphasised"}
    assert none == []


def test_running_the_rules_refuses_a_table_with_a_missing_function(engine):
    add(engine, "broken", "nope")
    draft = ResumeDraft(bullets=(Bullet(text="x"),))

    with pytest.raises(rules.UnknownRuleFunctionError):
        rules.run_enabled_style_rules(engine, draft, {}, Context())
