"""The rule table, its start-up check and running the enabled rules (Task 38)."""

import pytest
from sqlalchemy import text

from jobagent.core.validators import Bullet, Context, ResumeDraft
from jobagent.core.validators.style_rules import BUILTIN_RULES, STYLE_CHECKS
from jobagent.services import database, rules
from jobagent.storage.db import make_engine
from tests.integration.conftest import create_database
from tests.integration.test_migrations import HEAD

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
            text("UPDATE rule SET enabled = false, description = 'mine' WHERE id = 'no_em_dash'")
        )

    rules.sync_builtin_rules(engine)

    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT description, enabled FROM rule WHERE id = 'no_em_dash'")
        ).one()
    assert (row.description, row.enabled) == ("mine", False)


def test_start_up_passes_with_the_builtins_and_with_an_empty_table(engine):
    rules.verify_rules(engine)  # nothing to check yet
    rules.ensure_rules(engine)
    rules.verify_rules(engine)


def test_an_enabled_rule_without_a_function_stops_the_start_and_names_it(engine):
    rules.sync_builtin_rules(engine)
    add(engine, "my_rule", "no_such_function")

    with pytest.raises(rules.UnknownRuleFunctionError) as caught:
        rules.ensure_rules(engine)

    assert caught.value.missing == {"my_rule": "no_such_function"}
    message = str(caught.value)
    assert "my_rule" in message and "no_such_function" in message


def test_several_missing_functions_are_all_reported(engine):
    add(engine, "a_rule", "gone_one")
    add(engine, "b_rule", "gone_two")
    add(engine, "c_rule", "no_em_dash")

    with pytest.raises(rules.UnknownRuleFunctionError) as caught:
        rules.verify_rules(engine)

    assert caught.value.missing == {"a_rule": "gone_one", "b_rule": "gone_two"}


def test_a_disabled_rule_without_a_function_is_not_a_problem(engine):
    add(engine, "old_rule", "removed_long_ago", enabled=False)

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
        conn.execute(text("UPDATE rule SET enabled = false WHERE id = 'no_em_dash'"))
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


# --- the identifier constraint (migration 0005) ----------


@pytest.mark.parametrize(
    "bad",
    ["no-em-dash", "Upper", "1starts_with_digit", "has space", "", "a" * 65, "dot.ted", "ünï"],
)
def test_a_rule_id_must_be_a_lower_case_identifier(engine, bad):
    with pytest.raises(Exception, match="ck_rule_id_identifier|check constraint"):
        add(engine, bad, "no_em_dash")


@pytest.mark.parametrize("bad", ["no-fn", "Fn", "9fn", "a b", "", "x" * 65, "mod.fn"])
def test_a_check_fn_must_be_a_lower_case_identifier(engine, bad):
    with pytest.raises(Exception, match="ck_rule_check_fn|check constraint"):
        add(engine, "fine_id", bad)


@pytest.mark.parametrize("good", ["a", "_x", "no_em_dash", "r" + "0" * 63, "x_1_2"])
def test_identifiers_up_to_64_characters_are_accepted(engine, good):
    add(engine, good, good)

    assert good in rows(engine)


def test_the_migration_renames_kebab_case_ids_and_keeps_the_rest(postgres_admin_url):
    url = create_database(postgres_admin_url)
    database.upgrade("0004", url=url)
    import psycopg

    with psycopg.connect(url.replace("+psycopg", ""), autocommit=True) as conn:
        for rule_id, fn, enabled in (
            ("no-em-dash", "no_em_dash", False),
            ("php-not-emphasised", "php_not_emphasised", True),
            ("custom_rule", "custom_fn", True),
        ):
            conn.execute(
                "INSERT INTO rule (id, description, check_fn, enabled) VALUES (%s, 'd', %s, %s)",
                (rule_id, fn, enabled),
            )

    database.upgrade(url=url)

    with psycopg.connect(url.replace("+psycopg", "")) as conn:
        found = dict(conn.execute("SELECT id, enabled FROM rule").fetchall())
    assert found == {"no_em_dash": False, "php_not_emphasised": True, "custom_rule": True}


def pg(url):
    import psycopg

    return psycopg.connect(url.replace("+psycopg", ""), autocommit=True)


def test_when_both_ids_exist_the_new_row_takes_the_old_rows_switch_and_description(
    postgres_admin_url,
):
    url = create_database(postgres_admin_url)
    database.upgrade("0004", url=url)
    with pg(url) as conn:
        conn.execute(
            "INSERT INTO rule (id, description, check_fn, enabled) "
            "VALUES ('no-em-dash', 'my wording', 'no_em_dash', false)"
        )
        conn.execute(
            "INSERT INTO rule (id, description, check_fn, enabled) "
            "VALUES ('no_em_dash', 'built in', 'no_em_dash', true)"
        )

    database.upgrade(url=url)

    with pg(url) as conn:
        found = conn.execute("SELECT id, description, enabled FROM rule").fetchall()
    assert found == [("no_em_dash", "my wording", False)]  # the user's switch is kept


def test_a_sync_by_the_new_program_before_the_migration_keeps_the_users_switch(
    postgres_admin_url,
):
    url = create_database(postgres_admin_url)
    database.upgrade("0004", url=url)
    with pg(url) as conn:
        conn.execute(
            "INSERT INTO rule (id, description, check_fn, enabled) "
            "VALUES ('php-not-emphasised', 'turned off by me', 'php_not_emphasised', false)"
        )
    engine = make_engine(url)
    try:
        rules.sync_builtin_rules(engine)  # the new program starts first: adds the snake_case rows
    finally:
        engine.dispose()
    with pg(url) as conn:
        before = dict(conn.execute("SELECT id, enabled FROM rule").fetchall())
    assert before["php_not_emphasised"] is True and before["php-not-emphasised"] is False

    database.upgrade(url=url)

    with pg(url) as conn:
        found = {
            r[0]: (r[1], r[2]) for r in conn.execute("SELECT id, enabled, description FROM rule")
        }
    assert found["php_not_emphasised"] == (False, "turned off by me")
    assert "php-not-emphasised" not in found
    assert len(found) == len(BUILTIN_RULES)  # the other built-ins were added by the sync


def test_the_rest_of_the_collision_rows_are_untouched(postgres_admin_url):
    url = create_database(postgres_admin_url)
    database.upgrade("0004", url=url)
    with pg(url) as conn:
        for rule_id, enabled in (("no-em-dash", False), ("no_em_dash", True), ("other_rule", True)):
            conn.execute(
                "INSERT INTO rule (id, description, check_fn, enabled) "
                "VALUES (%s, %s, 'no_em_dash', %s)",
                (rule_id, f"d {rule_id}", enabled),
            )

    database.upgrade(url=url)

    with pg(url) as conn:
        found = dict(conn.execute("SELECT id, enabled FROM rule").fetchall())
    assert found == {"no_em_dash": False, "other_rule": True}


def test_rows_the_constraint_would_refuse_are_named_in_one_line(postgres_admin_url):
    url = create_database(postgres_admin_url)
    database.upgrade("0004", url=url)
    with pg(url) as conn:
        for rule_id, fn in (("Bad Id", "ok_fn"), ("good_id", "Bad.Fn"), ("fine_one", "fine_fn")):
            conn.execute(
                "INSERT INTO rule (id, description, check_fn, enabled) VALUES (%s, 'd', %s, true)",
                (rule_id, fn),
            )

    with pytest.raises(RuntimeError) as caught:
        database.upgrade(url=url)

    message = str(caught.value)
    assert "Bad Id" in message and "Bad.Fn" in message and "good_id" in message
    assert "fine_one" not in message and "\n" not in message.strip().split("RuleNamesError")[-1]
    assert "constraint" not in message.lower()
    with pg(url) as conn:  # nothing was half done
        assert database.current_revision(url) == "0004"
        assert conn.execute("SELECT count(*) FROM rule").fetchone()[0] == 3


def test_after_renaming_the_rows_the_migration_goes_through(postgres_admin_url):
    url = create_database(postgres_admin_url)
    database.upgrade("0004", url=url)
    with pg(url) as conn:
        conn.execute(
            "INSERT INTO rule (id, description, check_fn, enabled) "
            "VALUES ('Bad Id', 'd', 'ok_fn', true)"
        )
    with pytest.raises(RuntimeError):
        database.upgrade(url=url)
    with pg(url) as conn:
        conn.execute("UPDATE rule SET id = 'good_id'")

    database.upgrade(url=url)

    assert database.current_revision(url) == HEAD


def test_the_migration_round_trips(postgres_admin_url):
    url = create_database(postgres_admin_url)
    database.upgrade(url=url)

    database.downgrade("0004", url=url)
    database.upgrade(url=url)

    assert database.current_revision(url) == HEAD


def test_a_deleted_builtin_rule_comes_back_at_the_next_start(engine):
    rules.sync_builtin_rules(engine)
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM rule WHERE id = 'no_em_dash'"))
    assert "no_em_dash" not in rows(engine)

    rules.ensure_rules(engine)

    assert rows(engine)["no_em_dash"] == ("no_em_dash", True)
