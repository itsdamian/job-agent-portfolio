"""The user's style rules: what each passes and what each blocks (Task 38)."""

import re

import pytest

from jobagent.core.validators import Bullet, Context, ResumeDraft, RoleHeading
from jobagent.core.validators.style_rules import (
    BUILTIN_RULES,
    STYLE_CHECKS,
    career_window_format,
    no_em_dash,
    no_tech_in_role_title,
    parse_period,
    php_not_emphasised,
    run_style_rules,
)

NO_PHP_JD = "We need a backend engineer with Python and Kubernetes experience."
PHP_JD = "We need a backend engineer with PHP and MySQL experience."


def draft(*bullets, skills=(), headline=None, roles=()):
    return ResumeDraft(
        bullets=tuple(Bullet(text=b) for b in bullets),
        skills=tuple(skills),
        headline=headline,
        roles=tuple(roles),
    )


def role(title="Backend Engineer", period=None, org="Acme"):
    return RoleHeading(title=title, organisation=org, period=period)


# --- no em dash ----------


@pytest.mark.parametrize("dash", ["—", "―"])
def test_an_em_dash_anywhere_is_blocked(dash):
    where = {
        "bullet": draft(f"Built it {dash} fast."),
        "skills": draft("ok", skills=[f"Python {dash} Go"]),
        "headline": draft("ok", headline=f"Engineer {dash} backend"),
        "title": draft("ok", roles=[role(title=f"Engineer {dash} Lead")]),
        "organisation": draft("ok", roles=[role(org=f"Acme {dash} EU")]),
        "period": draft("ok", roles=[role(period=f"2021 {dash} 2023")]),
    }
    for name, d in where.items():
        found = no_em_dash(d, {}, Context())
        assert [f.level for f in found] == ["block"], name
        assert found[0].validator == "no_em_dash"


def test_the_bullet_index_is_reported_for_a_bullet_only():
    found = no_em_dash(draft("fine", "bad — here", "fine"), {}, Context())

    assert [f.bullet_index for f in found] == [1]
    assert no_em_dash(draft("ok", headline="a — b"), {}, Context())[0].bullet_index is None


@pytest.mark.parametrize("text", ["2021-2023", "2021 – 2023", "well-known", "a - b", "ー", "一"])
def test_hyphens_en_dashes_and_cjk_dashes_are_not_em_dashes(text):
    assert no_em_dash(draft(text), {}, Context()) == []


# --- no technologies in the title ----------


@pytest.mark.parametrize(
    "title",
    [
        "Backend Engineer (Python, Django)",
        "Software Engineer (Kafka)",
        "後端工程師（Python、Docker）",
        "Engineer [Go and Rust]",
        "Backend Engineer (PHP/MySQL)",
    ],
)
def test_technologies_in_parentheses_under_a_title_are_blocked(title):
    found = no_tech_in_role_title(draft("x", roles=[role(title=title)]), {}, Context())

    assert [f.level for f in found] == ["block"]
    assert "Technical Skills" in found[0].message


@pytest.mark.parametrize(
    "title",
    [
        "Backend Engineer",
        "Senior Engineer (Platform Team)",
        "Engineer (Contract)",
        "工程師（台北）",
        "Engineer (Part-time)",
    ],
)
def test_parentheses_without_technologies_are_fine(title):
    assert no_tech_in_role_title(draft("x", roles=[role(title=title)]), {}, Context()) == []


def test_technologies_in_bullets_and_skills_are_not_this_rules_business():
    d = draft("Built it with Python (Django).", skills=["Python (Django)"], roles=[role()])

    assert no_tech_in_role_title(d, {}, Context()) == []


def test_one_finding_per_role_even_with_two_parentheses():
    d = draft("x", roles=[role(title="Engineer (Python) (Go)")])

    assert len(no_tech_in_role_title(d, {}, Context())) == 1


# --- PHP ----------


def test_php_leading_the_resume_is_blocked_when_the_posting_does_not_mention_it():
    d = draft("PHP services for a logistics platform.", "Built APIs.")

    found = php_not_emphasised(d, {}, Context(jd_text=NO_PHP_JD))

    assert [(f.level, f.bullet_index) for f in found] == [("block", 0)]


@pytest.mark.parametrize(
    "first", ["PHP developer on dispatch.", "php services.", "  (PHP) tools.", "PHP, Python."]
)
def test_every_way_of_starting_with_php(first):
    found = php_not_emphasised(draft(first, "ok"), {}, Context(jd_text=NO_PHP_JD))

    assert any(f.level == "block" and f.bullet_index == 0 for f in found)


def test_php_in_the_headline_is_blocked():
    d = draft("Built APIs.", headline="PHP and Python backend engineer")

    found = php_not_emphasised(d, {}, Context(jd_text=NO_PHP_JD))

    assert [(f.level, f.bullet_index) for f in found] == [("block", None)]


def test_php_in_most_bullets_is_a_warning():
    d = draft("Built APIs.", "Maintained PHP services.", "Migrated PHP code.", "Ran PHP jobs.")

    found = php_not_emphasised(d, {}, Context(jd_text=NO_PHP_JD))

    assert [f.level for f in found] == ["warn"]


def test_one_php_bullet_among_many_is_fine():
    d = draft("Built APIs.", "Led a team.", "Maintained PHP services.", "Ran jobs.")

    assert php_not_emphasised(d, {}, Context(jd_text=NO_PHP_JD)) == []


def test_two_php_bullets_among_six_are_still_fine():
    d = draft("a", "b", "c", "d", "PHP x.", "PHP y.")

    assert php_not_emphasised(d, {}, Context(jd_text=NO_PHP_JD)) == []


def test_php_is_fine_when_the_posting_asks_for_it():
    d = draft("PHP services.", "PHP jobs.", "PHP APIs.", headline="PHP engineer")

    assert php_not_emphasised(d, {}, Context(jd_text=PHP_JD)) == []


def test_the_rule_is_silent_when_the_posting_is_not_known():
    assert php_not_emphasised(draft("PHP services."), {}, Context(jd_text=None)) == []


@pytest.mark.parametrize("jd", ["We use PHP.", "php", "Laravel (PHP)", "PHP/MySQL"])
def test_any_mention_of_php_in_the_posting_counts(jd):
    assert php_not_emphasised(draft("PHP services."), {}, Context(jd_text=jd)) == []


@pytest.mark.parametrize("jd", ["We use phpunit.", "Graphpad", "Sphpinx", "phpx"])
def test_a_word_that_merely_contains_php_is_not_a_mention(jd):
    found = php_not_emphasised(draft("PHP services."), {}, Context(jd_text=jd))

    assert found  # the posting does not mention PHP: the rule applies


# --- the career window ----------


@pytest.mark.parametrize(
    "period",
    [
        "2021",
        "2021 - 2023",
        "2021-2023",
        "2021 – 2023",
        "2024 - Present",
        "2024 至今",
        "2021年 - 2023年",
        "2019 to 2022",
    ],
)
def test_a_full_history_prints_years_only(period):
    d = draft("x", roles=[role(period=period)])

    assert career_window_format(d, {}, Context(career_window="full_history")) == []


@pytest.mark.parametrize(
    "period",
    [
        "2021-03 - 2023-05",
        "Mar 2021 - May 2023",
        "03/2021 - 05/2023",
        "2021年3月 - 2023年5月",
        "March 2021",
        "2021.03 - 2023.05",
    ],
)
def test_months_in_a_full_history_are_blocked(period):
    d = draft("x", roles=[role(period=period)])

    found = career_window_format(d, {}, Context(career_window="full_history"))

    assert [f.level for f in found] == ["block"] and "years only" in found[0].message


@pytest.mark.parametrize(
    "period", ["2024 - Present", "2025", "2024 - 2026", "2022 - Present", "2024 至今"]
)
def test_a_recent_only_resume_lists_roles_that_run_into_2024_or_later(period):
    d = draft("x", roles=[role(period=period)])

    found = career_window_format(d, {}, Context(career_window="recent_only"))

    assert not [f for f in found if f.level == "block"]


@pytest.mark.parametrize("period", ["2019 - 2022", "2023", "2020 - 2023", "2021 至 2023"])
def test_a_recent_only_resume_does_not_list_roles_that_ended_before_2024(period):
    d = draft("x", roles=[role(period=period)])

    found = career_window_format(d, {}, Context(career_window="recent_only"))

    assert [f.level for f in found] == ["block"] and "before 2024" in found[0].message


def test_a_role_that_started_earlier_but_runs_on_only_warns():
    d = draft("x", roles=[role(period="2022 - Present")])

    found = career_window_format(d, {}, Context(career_window="recent_only"))

    assert [f.level for f in found] == ["warn"]


def test_the_boundary_year_is_included_and_can_be_moved():
    since_2024 = Context(career_window="recent_only")
    assert [
        f.level
        for f in career_window_format(
            draft("x", roles=[role(period="2023 - 2024")]), {}, since_2024
        )
    ] == ["warn"]
    older = draft("x", roles=[role(period="2022 - 2023")])
    assert [f.level for f in career_window_format(older, {}, since_2024)] == ["block"]
    moved = Context(career_window="recent_only", recent_since=2022)
    assert career_window_format(older, {}, moved) == []
    assert [
        f.level
        for f in career_window_format(
            older, {}, Context(career_window="recent_only", recent_since=2023)
        )
    ] == ["warn"]


def test_a_recent_only_resume_may_print_months():
    d = draft("x", roles=[role(period="2024-03 - Present")])

    assert career_window_format(d, {}, Context(career_window="recent_only")) == []


def test_the_rule_is_silent_without_a_window_or_without_dates():
    dated = draft("x", roles=[role(period="2019-03 - 2020-05")])
    undated = draft("x", roles=[role(period=None)])

    assert career_window_format(dated, {}, Context(career_window=None)) == []
    assert career_window_format(undated, {}, Context(career_window="full_history")) == []
    assert career_window_format(undated, {}, Context(career_window=None)) == []


@pytest.mark.parametrize(
    ("period", "expected"),
    [
        ("2021 - 2023", (2021, 2023, False)),
        ("2024 - Present", (2024, None, True)),
        ("2024 至今", (2024, None, True)),
        ("2021", (2021, None, False)),
        ("no dates", (None, None, False)),
    ],
)
def test_period_parsing(period, expected):
    parsed = parse_period(period)

    assert (parsed.start, parsed.end, parsed.ongoing) == expected


# --- the registry ----------


def test_every_builtin_rule_names_a_function_and_every_function_has_a_rule():
    assert {r.check_fn for r in BUILTIN_RULES} == set(STYLE_CHECKS)
    assert len({r.id for r in BUILTIN_RULES}) == len(BUILTIN_RULES)
    assert all(r.description.strip() for r in BUILTIN_RULES)
    assert all(re.fullmatch(r"[a-z_][a-z0-9_]{0,63}", r.id) for r in BUILTIN_RULES)
    assert all(r.id == r.check_fn for r in BUILTIN_RULES)


def test_the_runner_runs_only_the_named_checks_and_puts_resume_wide_findings_last():
    d = draft(
        "bad — one", "PHP services.", headline="PHP engineer", roles=[role(title="E (Python)")]
    )
    context = Context(jd_text=NO_PHP_JD)

    all_findings = run_style_rules(d, {}, context, list(STYLE_CHECKS))
    only_dash = run_style_rules(d, {}, context, ["no_em_dash"])

    assert {f.validator for f in all_findings} >= {
        "no_em_dash",
        "php_not_emphasised",
        "no_tech_in_role_title",
    }
    assert {f.validator for f in only_dash} == {"no_em_dash"}
    indexes = [f.bullet_index for f in all_findings]
    assert indexes == sorted(indexes, key=lambda i: (i is None, i or 0))


def test_a_clean_draft_has_no_findings():
    d = draft(
        "Led a platform migration.",
        skills=["Python", "Kubernetes"],
        headline="Backend engineer",
        roles=[role(title="Backend Engineer", period="2024 - Present")],
    )

    for window in ("recent_only", "full_history", None):
        assert (
            run_style_rules(
                d, {}, Context(jd_text=NO_PHP_JD, career_window=window), list(STYLE_CHECKS)
            )
            == []
        )


# --- QA round: em dashes in disguise ----------


@pytest.mark.parametrize(
    "text",
    [
        "Built it \u2e3a fast.",
        "Built it \u2e3b fast.",
        "Built it \ufe31 fast.",
        "Built it \ufe58 fast.",
        "Built it \u2012 fast.",
        "Built it \uff0d fast.",
        "Built it \u2014 fast.",
        "Built it -- fast.",
        "Built it --- fast.",
        "Built it  --  fast.",
        "Built it\t--\tfast.",
        "Built it \uff0d\uff0d fast.",
    ],
)
def test_look_alikes_of_the_em_dash_are_blocked(text):
    found = no_em_dash(draft(text), {}, Context())

    assert [f.level for f in found] == ["block"], repr(text)


@pytest.mark.parametrize(
    "text",
    [
        "2021-2023",
        "2021 \u2013 2023",
        "a-b",
        "well-known --help",
        "-- flag",
        "x--y",
        "git commit --amend",
        "ー",
        "\u2010",
        "\u2011",
    ],
)
def test_hyphens_en_dashes_and_attached_double_hyphens_are_allowed(text):
    assert no_em_dash(draft(text), {}, Context()) == []


def test_the_look_alikes_are_found_in_every_part_of_the_draft():
    for dash in ("\u2e3a", "\ufe58", "--"):
        where = [
            draft("ok", skills=[f"Python {dash} Go".replace("--", " -- ")]),
            draft("ok", headline=f"A {dash} B".replace("--", " -- ")),
            draft("ok", roles=[role(title=f"Eng {dash} Lead".replace("--", " -- "))]),
        ]
        for d in where:
            assert no_em_dash(d, {}, Context()), (dash, d)


# --- QA round: PHP anywhere in the first bullet, PHP8, frameworks ----------


@pytest.mark.parametrize(
    "first",
    [
        "Built PHP services for a logistics platform.",
        "Rebuilt the PHP monolith.",
        "Led the move away from php.",
        "Maintained PHP8 services.",
        "Ran php7.4 workers.",
        "Built services in Laravel.",
        "Ran the Symfony backend.",
        "Migrated CodeIgniter apps.",
        "Built WordPress plugins.",
        "Themed Drupal sites.",
        "Extended Magento stores.",
    ],
)
def test_any_mention_of_php_or_a_framework_in_the_first_bullet_is_blocked(first):
    found = php_not_emphasised(draft(first, "ok"), {}, Context(jd_text=NO_PHP_JD))

    assert [(f.level, f.bullet_index) for f in found] == [("block", 0)]


def test_php_later_in_the_resume_is_not_the_first_bullets_problem():
    d = draft("Led a platform team.", "Built PHP services.", "Ran jobs.", "Fixed bugs.")

    assert php_not_emphasised(d, {}, Context(jd_text=NO_PHP_JD)) == []


@pytest.mark.parametrize(
    "framework", ["Laravel", "Symfony", "CodeIgniter", "WordPress", "Drupal", "Magento"]
)
def test_a_framework_in_the_headline_is_php_emphasis(framework):
    d = draft("Led a team.", headline=f"{framework} and Python engineer")

    found = php_not_emphasised(d, {}, Context(jd_text=NO_PHP_JD))

    assert [(f.level, f.bullet_index) for f in found] == [("block", None)]


@pytest.mark.parametrize(
    "jd",
    [
        "We use Laravel.",
        "Symfony experience",
        "WordPress plugin work",
        "Drupal 10",
        "Magento 2 stores",
        "CodeIgniter apps",
        "PHP8 required",
        "php7.4",
    ],
)
def test_a_posting_that_names_a_framework_or_php8_does_ask_for_php(jd):
    d = draft("PHP services.", "PHP jobs.", "PHP APIs.", headline="PHP and Laravel engineer")

    assert php_not_emphasised(d, {}, Context(jd_text=jd)) == []


def test_framework_names_inside_other_words_are_not_mentions():
    assert php_not_emphasised(draft("Led a team."), {}, Context(jd_text="Yiiii Laravelish")) == []
    d = draft("Led a team.", headline="Symfonyx expert")
    assert php_not_emphasised(d, {}, Context(jd_text=NO_PHP_JD)) == []


# --- QA round: two technologies in a title, whatever separates them ----------


@pytest.mark.parametrize(
    "title",
    [
        "Backend Engineer | Python | Go",
        "Backend Engineer: Python / Go",
        "Backend Engineer - Python, Go",
        "Backend Engineer, Python and Go",
        "Python Go Engineer",
        "Python/Django Developer",
        "Full-stack Engineer \u2013 React & Node.js",
        "Engineer \u2022 Kafka \u2022 Redis",
        "後端工程師 | Python | Docker",
    ],
)
def test_two_technologies_in_a_title_are_blocked_whatever_the_separator(title):
    found = no_tech_in_role_title(draft("x", roles=[role(title=title)]), {}, Context())

    assert [f.level for f in found] == ["block"], title


@pytest.mark.parametrize(
    "title",
    [
        "Python Developer",
        "Backend Engineer - Platform",
        "Senior Go Engineer",
        "Kubernetes Platform Lead",
    ],
)
def test_one_technology_in_a_title_is_a_job_title_not_a_list(title):
    assert no_tech_in_role_title(draft("x", roles=[role(title=title)]), {}, Context()) == []


# --- QA round: undated roles in a recent-only resume ----------


def test_a_role_without_dates_in_a_recent_only_resume_is_reported():
    d = draft("x", roles=[role(title="Backend Engineer", period=None), role(period="2025")])

    found = career_window_format(d, {}, Context(career_window="recent_only"))

    assert [f.level for f in found] == ["warn"] and "no dates" in found[0].message


def test_a_blank_period_counts_as_no_dates():
    d = draft("x", roles=[role(period="")])

    assert [f.level for f in career_window_format(d, {}, Context(career_window="recent_only"))] == [
        "warn"
    ]
