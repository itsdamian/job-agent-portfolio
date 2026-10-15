from datetime import date

import pytest

from jobagent.core.experience import (
    Document,
    ExperienceItem,
    LintIssue,
    lint_documents,
    lint_item,
    numbers_in_text,
    numbers_missing_from_metrics,
)

MAX = 300


def item(**overrides):
    base = {
        "id": "demo-kafka-events",
        "kind": "achievement",
        "org": "Demo Freight Co.",
        "period_start": "2020-10",
        "period_end": "2021-06",
        "text": "Introduced Kafka to stream shipment events.",
        "tags": ["kafka"],
    }
    base.update(overrides)
    return {k: v for k, v in base.items() if v is not ...}


def problems(**overrides):
    return lint_item(item(**overrides), MAX)


def test_valid_item_has_no_problems():
    assert problems() == []


def test_valid_item_parses_with_defaults():
    parsed = ExperienceItem.model_validate(item())

    assert parsed.period_start == date(2020, 10, 1)
    assert parsed.period_end == date(2021, 6, 1)
    assert parsed.status == "done"
    assert parsed.visibility == "public"
    assert parsed.metrics == {}
    assert parsed.counts_toward_tenure is True


# --- counts_toward_tenure ----------

ROLE = {"kind": "role", "org": "Demo Freight Co.", "period_start": "2020-10", "text": "Engineer."}


@pytest.mark.parametrize("value", [True, False])
def test_a_role_may_set_counts_toward_tenure(value):
    assert problems(**ROLE, counts_toward_tenure=value) == []
    parsed = ExperienceItem.model_validate(item(**ROLE, counts_toward_tenure=value))
    assert parsed.counts_toward_tenure is value


@pytest.mark.parametrize("kind", ["achievement", "project", "skill", "education", "certification"])
@pytest.mark.parametrize("value", [True, False])
def test_other_kinds_must_not_set_counts_toward_tenure(kind, value):
    found = problems(kind=kind, counts_toward_tenure=value)

    assert any("counts_toward_tenure can only be set on a role" in p for p in found)


@pytest.mark.parametrize("value", ["false", "no", 0, 1, None, "true"])
def test_counts_toward_tenure_must_be_a_real_boolean(value):
    assert problems(**ROLE, counts_toward_tenure=value) != []


def test_an_unset_flag_on_a_non_role_is_fine():
    assert problems(kind="achievement") == []


# --- id format --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_id",
    [
        "Demo-Kafka",
        "kafka",
        "demo_kafka",
        "demo--kafka",
        "-demo-kafka",
        "demo-kafka-",
        "demo kafka",
        "demo-kafkä",
        "a-" + "b" * 63,
    ],
)
def test_id_format_rejected(bad_id):
    found = problems(id=bad_id)

    assert any(p.startswith("id") for p in found), found


def test_non_string_id_rejected():
    assert any(p.startswith("id") for p in problems(id=42))


@pytest.mark.parametrize("good_id", ["acme-rag-eval-01", "a-b", "x1-2y-z3"])
def test_id_format_accepted(good_id):
    assert problems(id=good_id) == []


def test_duplicate_id_across_files_reports_first_location():
    docs = [
        Document("a.yaml", [item()]),
        Document("b.yaml", [item(text="Another fact.")]),
    ]

    issues = lint_documents(docs, MAX)

    assert issues == [
        LintIssue("b.yaml", "duplicate id, first used in a.yaml", item="demo-kafka-events")
    ]


def test_duplicate_id_within_one_file():
    issues = lint_documents([Document("a.yaml", [item(), item()])], MAX)

    assert [i.message for i in issues] == ["duplicate id, first used in a.yaml"]


# --- dates ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value", ["2024-13", "2024-00", "2024-3", "24-03", "2024/03", "March 2024"]
)
def test_invalid_month_rejected(value):
    found = problems(period_start=value, period_end=...)

    assert any("period_start" in p and "YYYY-MM" in p for p in found), found


def test_full_date_rejected_with_hint():
    found = problems(period_start=date(2024, 3, 1), period_end=...)

    assert any("not a full date" in p for p in found), found


def test_year_only_integer_rejected():
    assert any("period_end" in p for p in problems(period_end=2024))


def test_end_before_start_rejected():
    assert (
        "period_end is before period_start"
        in problems(period_start="2021-06", period_end="2021-05")[0]
    )


def test_same_month_start_and_end_accepted():
    assert problems(period_start="2021-06", period_end="2021-06") == []


def test_end_without_start_rejected():
    found = problems(kind="skill", org=..., period_start=..., period_end="2021-06")

    assert any("period_start is missing" in p for p in found), found


def test_in_progress_must_not_have_end():
    found = problems(status="in_progress")

    assert any("in_progress item must not have a period_end" in p for p in found), found


def test_in_progress_without_end_accepted():
    assert problems(status="in_progress", period_end=...) == []


# --- required and unknown fields -----------------------------------------------------------


@pytest.mark.parametrize("field", ["id", "kind", "text", "tags"])
def test_required_field_missing(field):
    found = problems(**{field: ...})

    assert f"{field} is required" in found


@pytest.mark.parametrize("kind", ["role", "achievement", "project", "education"])
def test_org_and_start_required_for_dated_kinds(kind):
    found = problems(kind=kind, org=..., period_start=..., period_end=...)

    assert any(f"org is required for kind '{kind}'" in p for p in found), found
    assert any(f"period_start is required for kind '{kind}'" in p for p in found), found


@pytest.mark.parametrize("kind", ["skill", "certification"])
def test_org_and_dates_optional_for_skills_and_certifications(kind):
    assert problems(kind=kind, org=..., period_start=..., period_end=...) == []


def test_unknown_field_rejected():
    assert "unknown field 'tag'" in problems(tag=["kafka"])


def test_blank_text_rejected():
    assert any("text" in p for p in problems(text="   "))


# --- enums --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("kind", "job"),
        ("kind", "Role"),
        ("status", "done!"),
        ("status", "wip"),
        ("visibility", "secret"),
        ("visibility", "PUBLIC"),
    ],
)
def test_invalid_enum_value_rejected(field, value):
    found = problems(**{field: value})

    assert any(p.startswith(field) for p in found), found


@pytest.mark.parametrize(
    ("field", "value"),
    [("kind", k) for k in ("skill", "certification")]
    + [("status", "done"), ("visibility", "public"), ("visibility", "private")],
)
def test_valid_enum_values_accepted(field, value):
    assert problems(**{field: value}) == []


# --- text length --------------------------------------------------------------------------


def test_text_at_limit_accepted():
    assert problems(text="a" * MAX) == []


def test_text_over_limit_rejected():
    found = problems(text="a" * (MAX + 1))

    assert found == ["text has 301 characters (max 300); split it into one item per fact"]


def test_text_limit_is_configurable():
    assert lint_item(item(text="a" * 120), max_text_chars=100) != []
    assert lint_item(item(text="a" * 120), max_text_chars=120) == []


# --- numbers must be in metrics ------------------------------------------------------------


def test_number_in_text_without_metrics_rejected():
    found = problems(text="Cut latency from 300 ms to 25 ms.")

    assert found == ["text mentions '300', '25' but metrics has no matching value"]


@pytest.mark.parametrize(
    ("text", "metrics"),
    [
        ("Cut latency from 300 ms to 25 ms.", {"latency_ms": [300, 25]}),
        ("Cut latency from 300ms to 25ms.", {"before": 300, "after": 25}),
        ("Handled 12,000 jobs per hour.", {"jobs": 12000}),
        ("Raised coverage to 80%.", {"coverage_pct": 80}),
        ("Made it 3x faster.", {"speedup": 3}),
        ("Served 10k users.", {"users": 10000}),
        ("Served 10k users.", {"users_k": 10}),
        ("Saved 2.5 hours per week.", {"hours": 2.5}),
        ("每小時處理12,000筆，延遲降到25ms。", {"jobs": 12000, "ms": 25}),
    ],
)
def test_numbers_backed_by_metrics_accepted(text, metrics):
    assert problems(text=text, metrics=metrics) == []


@pytest.mark.parametrize(
    ("text", "metrics"),
    [
        ("處理１２，０００筆資料。", {"jobs": 12000}),
        ("處理12,000筆資料。", {"jobs": 12000}),
        ("將延遲降低３０％。", {"pct": 30}),
        ("Served １０ｋ users.", {"users": 10000}),
        ("延遲從３００ｍｓ降到２５ｍｓ。", {"latency_ms": [300, 25]}),
        ("完成了３／４的服務。", {"ratio": 0.75}),
    ],
)
def test_full_width_numbers_match_metrics(text, metrics):
    assert problems(text=text, metrics=metrics) == []


@pytest.mark.parametrize(
    ("text", "metrics", "reported"),
    [
        ("處理１２，０００筆資料。", {}, "'12,000'"),
        ("處理１２，０００筆資料。", {"jobs": 12}, "'12,000'"),
        ("將延遲降低３０％。", {"pct": 3}, "'30%'"),
        ("Served １０ｋ users.", {"users": 5}, "'10k'"),
    ],
)
def test_full_width_numbers_not_in_metrics_are_still_reported(text, metrics, reported):
    found = problems(text=text, metrics=metrics)

    assert found == [f"text mentions {reported} but metrics has no matching value"]


def test_full_width_year_lookalike_count_is_still_reported():
    found = problems(text="處理２０００筆資料。")

    assert len(found) == 1
    assert found[0].startswith("text mentions '2000' but metrics has no matching value")


def test_full_width_year_is_still_a_year():
    assert problems(text="自２０１９年起負責後端。") == []
    assert problems(text="Since ２０１９ owned the backend.") == []


def test_numbers_in_text_reports_the_normalised_form():
    assert numbers_in_text("處理１２，０００筆") == [("12,000", [12000.0])]


def test_only_unmatched_numbers_are_reported():
    found = problems(text="Moved 12 services to 3 clusters.", metrics={"services": 12})

    assert found == ["text mentions '3' but metrics has no matching value"]


@pytest.mark.parametrize(
    "text",
    [
        "Joined in 2019 and left in 2022.",
        "Tracked p95 latency.",
        "Added OAuth2 login.",
        "Ran K8s and k3s clusters on S3 storage.",
        "Served HTTP/2 traffic 24/7.",
        "Won 1st place at the hackathon.",
        "沒有數字的中文句子。",
    ],
)
def test_years_identifiers_and_ordinals_are_not_quantities(text):
    assert problems(text=text) == []


def test_boolean_metric_does_not_count_as_number():
    assert numbers_missing_from_metrics("Shipped 1 feature.", {"flag": True}) == ["1"]


def test_numbers_in_text_values():
    assert numbers_in_text("from 1,500 to 3.5k, 40%, 5M") == [
        ("1,500", [1500.0]),
        ("3.5k", [3.5, 3500.0]),
        ("40%", [40.0]),
        ("5M", [5.0, 5_000_000.0]),
    ]


# --- tags and metrics types ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("tags", "fragment"),
    [
        ([], "tags"),
        (["kafka", " "], "blank"),
        (["Kafka", "kafka"], "more than once"),
        ("kafka", "tags"),
        ([1], "tags"),
    ],
)
def test_bad_tags_rejected(tags, fragment):
    found = problems(tags=tags)

    assert any(fragment in p for p in found), found


@pytest.mark.parametrize(
    "metrics",
    [{"latency": "300ms"}, {"flag": True}, {"nested": {"a": 1}}, [1, 2], {"xs": [1, "2"]}],
)
def test_bad_metrics_rejected(metrics):
    found = problems(metrics=metrics)

    assert any(p.startswith("metrics") for p in found), found


# --- document level and reporting -----------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (None, "file has no items"),
        ([], "file has no items"),
        ({"items": []}, "top level must be a list of items"),
        ("text", "top level must be a list of items"),
    ],
)
def test_bad_document_shapes(data, message):
    assert lint_documents([Document("a.yaml", data)], MAX) == [LintIssue("a.yaml", message)]


def test_non_mapping_item_is_reported_with_position():
    issues = lint_documents([Document("a.yaml", [item(), "oops"])], MAX)

    assert issues == [LintIssue("a.yaml", "must be a mapping of fields, got str", item="item #2")]


def test_all_problems_are_reported_at_once_with_file_and_id():
    bad = item(
        kind="job",
        period_start="2021-13",
        text="Did 5 things. " + "x" * MAX,
        tags=[],
        extra="?",
    )
    issues = lint_documents([Document("work.yaml", [item(id="ok-item"), bad])], MAX)

    assert len(issues) >= 5
    assert {i.file for i in issues} == {"work.yaml"}
    assert {i.item for i in issues} == {"demo-kafka-events"}
    messages = " | ".join(i.message for i in issues)
    for fragment in ("kind", "period_start", "tags", "unknown field 'extra'", "characters", "'5'"):
        assert fragment in messages


def test_item_without_valid_id_is_labelled_by_position():
    issues = lint_documents([Document("a.yaml", [item(id=...)])], MAX)

    assert issues == [LintIssue("a.yaml", "id is required", item="item #1")]


def test_issue_string_format():
    assert str(LintIssue("a.yaml", "boom", item="x-y")) == "error: a.yaml: x-y: boom"
    assert str(LintIssue("a.yaml", "boom", severity="warning")) == "warning: a.yaml: boom"


# --- Task 9b: tighter number rules (reused by numbers_grounded in M4) ------------------------


@pytest.mark.parametrize(
    ("text", "tags"),
    [
        ("Upgraded services to Python 3.12.", ["python"]),
        ("Ran PostgreSQL 17.4 with pgvector.", ["PostgreSQL", "pgvector"]),
        ("Ran PostgreSQL v17 with pgvector.", ["postgresql"]),
        ("Ran PostgreSQL 17.x with pgvector.", ["postgresql"]),
        ("Migrated the frontend to Vue v3.", ["vue"]),
    ],
)
def test_dotted_or_prefixed_version_after_a_tag_is_not_a_quantity(text, tags):
    assert problems(text=text, tags=tags, metrics={}) == []


def test_version_after_an_untagged_word_is_still_checked():
    found = problems(text="Upgraded services to Python 3.12.", tags=["backend"], metrics={})

    assert found == ["text mentions '3.12' but metrics has no matching value"]


def test_quantity_with_unit_after_a_tag_is_still_checked():
    found = problems(text="Kafka 300ms end-to-end latency.", tags=["kafka"], metrics={})

    assert found == ["text mentions '300ms' but metrics has no matching value"]


@pytest.mark.parametrize(
    ("text", "metrics"),
    [
        ("Moved 3/4 of services.", {"share": 0.75}),
        ("Moved 3/4 of services.", {"share_pct": 75}),
        ("Served 2000 requests per second.", {"rps": 2000}),
        ("Reduced to 300/s at peak.", {"rate_per_s": 300}),
    ],
)
def test_reported_quantities_are_satisfied_by_metrics(text, metrics):
    assert problems(text=text, metrics=metrics) == []


def test_zero_denominator_is_always_reported():
    assert numbers_missing_from_metrics("Ratio 3/0.", {"x": 0}) == ["3/0"]


def test_numbers_in_text_values_with_fraction_and_context():
    assert numbers_in_text(
        "Since 2019, 3/4 of 2000 calls ran Python 3.12 24/7", tags=["python"]
    ) == [("3/4", [0.75, 75.0]), ("2000", [2000.0])]


# --- Task 9b review: integers after tags and years by context only ----------------------------


def test_integer_after_a_tag_is_fine_when_in_metrics():
    assert problems(text="Ran Kafka 1000 topics.", tags=["kafka"], metrics={"topics": 1000}) == []


def test_unit_value_after_a_tag_has_no_version_hint():
    assert problems(text="Kafka 300ms end-to-end latency.", tags=["kafka"], metrics={}) == [
        "text mentions '300ms' but metrics has no matching value"
    ]


def test_preposition_before_a_count_is_accepted_as_a_year():
    # Known trade-off agreed in review: "in 2000 batches" reads as a year.
    assert problems(text="Processed records in 2000 batches.", metrics={}) == []


# --- Task 9b, strict years: only four written forms are years ----------------------------------

BASE = "but metrics has no matching value"
YEAR_HINT = "if it is a year, write it as 'in 2023' or '2023 年'"
VERSION_HINT = "if it is a version number, write it as v17 or 17.x"


def expected(missing: list[str], *hints: str) -> list[str]:
    message = "text mentions " + ", ".join(repr(m) for m in missing) + " " + BASE
    if hints:
        message += " (" + "; ".join(hints) + "; otherwise put it in metrics)"
    return [message]


@pytest.mark.parametrize(
    ("text", "missing", "year_hint"),
    [
        ("Served 2000 requests per second.", ["2000"], True),
        ("Reduced to 300/s at peak.", ["300"], False),
        ("Moved 3/4 of services to Kubernetes.", ["3/4"], False),
        ("Cut errors by 1/2.", ["1/2"], False),
        ("Handled 2024 tickets.", ["2024"], True),
        ("Ran 1999 jobs nightly.", ["1999"], True),
        ("Reduced it to 2000 requests.", ["2000"], True),
        ("Handled 3/4 of 2000 calls.", ["3/4", "2000"], True),
        # QA round 2: no sentence-start / sentence-end / punctuation exemptions any more
        ("2000 users migrated to the new API.", ["2000"], True),
        ("完成搬遷。2000 筆訂單無遺失。", ["2000"], True),
        ("At peak the gateway served 2000.", ["2000"], True),
        ("Throughput reached 2000", ["2000"], True),
        ("Processed 2048、1024 jobs per batch.", ["2048", "1024"], True),
        ("Served 2020 users in the first month.", ["2020"], True),
        ("The 2020 migration finished early.", ["2020"], True),
        ("處理 2020 筆訂單。", ["2020"], True),
        ("Finished the migration, 2020.", ["2020"], True),
    ],
)
def test_counts_must_be_in_metrics(text, missing, year_hint):
    hints = [YEAR_HINT] if year_hint else []
    assert problems(text=text, metrics={}) == expected(missing, *hints)


@pytest.mark.parametrize(
    "text",
    [
        # (a) after a year preposition
        "Joined the team since 2019.",
        "Shipped it in 2021 and maintained it until 2022.",
        "Moved the dispatch system to PostgreSQL in 2020.",
        "From 2018 the team owned the portal.",
        # (b) followed by 年
        "從 2019 年開始負責。",
        "2019年導入 Kafka。",
        # (c) either end of a year range
        "Worked there 2015 to 2018 on dispatch.",  # the 9b case: a word after the range
        "Worked 2019-2022 on payments.",
        "2019-2022 Python developer",
        "Between 2019 and 2022 the team owned the portal.",
        "2019-2022 Python developer at the dispatch team.",
        "Worked there 2015 to 2018.",
        "Worked there 2015 to 2018, on dispatch.",
        "In 2015-2018 the team owned dispatch.",
        "During 2015 to 2018 we owned dispatch.",
        "從 2015 至 2018 年負責維運。",
        "Owned the portal 2015-2018.",
        "負責 2015 至 2018 的維運。",
        # (d) alone in parentheses
        "Shipped the rewrite (2020) ahead of schedule.",
        "完成改版（2021）。",
        # not years, and not quantities either
        "Kept it running 24/7.",
        "Served HTTP/2 traffic 24/7.",
    ],
)
def test_the_four_year_forms_and_idioms_are_not_quantities(text):
    assert problems(text=text, metrics={}) == []


@pytest.mark.parametrize(
    ("text", "tags", "written", "version_hint"),
    [
        ("Ran Kafka 1000 topics in production.", ["kafka"], "1000", False),
        ("Python 3000 jobs per day.", ["python"], "3000", False),
        ("Operated Redis 50 nodes.", ["redis"], "50", True),
        ("Ran PostgreSQL 17 with pgvector.", ["postgresql"], "17", True),
        ("Migrated the frontend to Vue 3.", ["vue"], "3", True),
    ],
)
def test_integer_after_a_tag_is_a_quantity(text, tags, written, version_hint):
    hints = [VERSION_HINT] if version_hint else []
    assert problems(text=text, tags=tags, metrics={}) == expected([written], *hints)


@pytest.mark.parametrize(
    ("text", "written"),
    [
        ("handled 2000-2048 requests", ["2000", "2048"]),
        ("grew from 2000 to 2048 users", ["2000", "2048"]),
        ("Served 2000 to 2048 customers daily.", ["2000", "2048"]),
        ("Processed 2000–2048 events per second.", ["2000", "2048"]),
        ("From 2000 to 2048 requests per day.", ["2000", "2048"]),
    ],
)
def test_a_year_range_followed_by_a_noun_is_a_count(text, written):
    assert problems(text=text, metrics={}) == expected(written, YEAR_HINT)


def test_a_year_inside_a_range_is_not_a_year_because_of_a_preposition_before_one_end():
    # "since 2000" alone is a year; in "from 2000 to 2048 users" the range decides
    assert problems(text="Ran it since 2000.", metrics={}) == []
    assert problems(text="grew from 2000 to 2048 users", metrics={}) != []


def test_version_hint_only_for_numbers_after_a_tag():
    assert problems(text="Operated 50 nodes.", tags=["redis"], metrics={}) == expected(["50"])


def test_year_number_after_a_tag_gets_only_the_year_hint():
    found = problems(text="Ran Kafka 2020 topics.", tags=["kafka"], metrics={})

    assert found == expected(["2020"], YEAR_HINT)


def test_both_hints_when_both_apply():
    found = problems(text="Ran PostgreSQL 17 for 2000 tenants.", tags=["postgresql"], metrics={})

    assert found == expected(["17", "2000"], YEAR_HINT, VERSION_HINT)


def test_decimal_after_a_tag_is_a_version_even_with_zero():
    # Agreed trade-off: "1000.0" after a tag reads as a version.
    assert problems(text="Kafka 1000.0 topics.", tags=["kafka"], metrics={}) == []


def years_in(text, max_year=2027):
    return numbers_in_text(text, max_year=max_year)


@pytest.mark.parametrize(
    "text",
    [
        "handled 2000-2048 requests",
        "grew from 2000 to 2048 users",
        "Between 2000 and 2048 users signed up.",
        "Served 2000-2048 customers.",
        "2000-2048 筆資料",
        "從 2000 到 2048 人",
    ],
)
def test_a_range_followed_by_a_counting_noun_is_two_counts_even_when_it_looks_like_years(text):
    assert len(years_in(text, max_year=2099)) == 2


@pytest.mark.parametrize(
    ("text", "max_year", "counted"),
    [
        ("Worked 2019-2022 on payments.", 2027, 0),
        ("Worked 2019-2028 on payments.", 2027, 2),  # ends after next year: not a career span
        ("Worked 2019-2028 on payments.", 2028, 0),
        ("Worked 2022-2019 on payments.", 2027, 2),  # runs backwards
        ("Worked 1960-2020 on payments.", 2027, 2),  # 60 years: too long to be a career span
        ("Worked 1971-2021 on payments.", 2027, 0),  # exactly 50 is still a span
        ("Worked 1969-2021 on payments.", 2027, 2),  # 52 years: counts
        ("Worked 2019-2019 on payments.", 2027, 0),  # a single year written twice
    ],
)
def test_a_year_range_is_years_only_when_it_runs_forward_and_is_a_plausible_span(
    text, max_year, counted
):
    got = years_in(text, max_year=max_year)

    assert len(got) == counted, got


def test_a_range_at_the_edge_of_the_year_limit():
    assert years_in("Worked 2026-2027 on payments.", max_year=2027) == []
    assert len(years_in("Worked 2026-2028 on payments.", max_year=2027)) == 2
