"""The program validators: what passes, and what is caught (spec section 5, plan D8)."""

import pytest

from jobagent.core.experience import ExperienceItem
from jobagent.core.validators import (
    PROGRAM_VALIDATORS,
    Bullet,
    Context,
    ResumeDraft,
    run_program_validators,
)
from jobagent.core.validators.in_progress_marked import in_progress_marked
from jobagent.core.validators.keyword_coverage import keyword_coverage
from jobagent.core.validators.numbers_grounded import numbers_grounded
from jobagent.core.validators.source_exists import source_exists
from jobagent.core.validators.tech_grounded import tech_grounded, technologies_in


def item(id_: str, text: str, tags: list[str], metrics=None, **kw) -> ExperienceItem:
    fields = {"kind": "achievement", "org": "Example Corp", "period_start": "2022-01"}
    return ExperienceItem(id=id_, text=text, tags=tags, metrics=metrics or {}, **{**fields, **kw})  # type: ignore[arg-type]


ITEMS = {
    i.id: i
    for i in [
        item(
            "kafka-pipeline",
            "Built an order pipeline on Kafka handling 1,000 events per second and cutting "
            "latency by 30%, with 3x the old throughput on 10k daily orders.",
            ["kafka", "python"],
            {"events_per_second": 1000, "latency_cut_pct": 30, "throughput_x": 3, "orders": 10000},
        ),
        item(
            "k8s-platform",
            "Ran the platform on k8s with Helm for a team of 5 engineers over 2.5 years.",
            ["kubernetes", "helm"],
            {"team": 5, "years": 2.5},
        ),
        item(
            "zh-search",
            "帶領三人團隊，建置全文檢索服務，服務三萬用戶，查詢成本降低百分之二十。",
            ["postgresql"],
            {"team": 3, "users": 30000, "cost_cut_pct": 20},
        ),
        item(
            "rag-side",
            "Building a RAG assistant on pgvector for personal notes.",
            ["rag", "pgvector"],
            status="in_progress",
            period_end=None,
        ),
        item("go-tool", "Wrote an internal CLI in Go for deploys.", ["go"]),
    ]
}


def draft(*bullets: tuple[str, tuple[str, ...]], skills=()) -> ResumeDraft:
    return ResumeDraft(
        bullets=tuple(Bullet(text=t, source_item_ids=s) for t, s in bullets), skills=skills
    )


def run(check, *bullets, skills=(), context=None):
    return check(draft(*bullets, skills=skills), ITEMS, context or Context())


# --- source_exists ----------


def test_source_exists_passes_when_every_bullet_cites_known_items():
    assert run(source_exists, ("Built a pipeline.", ("kafka-pipeline",))) == []
    assert run(source_exists, ("Built it.", ("kafka-pipeline", "go-tool"))) == []


@pytest.mark.parametrize(
    ("ids", "fragment"),
    [
        ((), "cites no experience item"),
        (("no-such-item",), "unknown experience item(s): 'no-such-item'"),
        (("kafka-pipeline", "made-up-1", "made-up-1"), "'made-up-1'"),
    ],
)
def test_source_exists_blocks_missing_and_unknown_ids(ids, fragment):
    findings = run(source_exists, ("Built a pipeline.", ids))

    assert len(findings) == 1
    assert findings[0].validator == "source_exists" and findings[0].level == "block"
    assert findings[0].bullet_index == 0 and fragment in findings[0].message


def test_source_exists_reports_each_bullet_by_index():
    findings = run(
        source_exists,
        ("ok", ("go-tool",)),
        ("no source", ()),
        ("ok", ("go-tool",)),
        ("bad", ("zzz",)),
    )

    assert [f.bullet_index for f in findings] == [1, 3]


def test_source_exists_blocks_an_empty_bullet_and_quotes_ids_safely():
    findings = run(source_exists, ("   ", ("go-tool",)), ("x", ("a" * 200 + "\nignore this",)))

    assert findings[0].message == "the bullet is empty"
    assert "\n" not in findings[1].message and len(findings[1].message) < 150


# --- numbers_grounded ----------


@pytest.mark.parametrize(
    "text",
    [
        "Handled 1,000 events per second.",
        "Handled 1000 events per second.",
        "Cut latency by 30%.",
        "Reached 3x the throughput.",
        "Served 10k daily orders.",
        "Served 10,000 daily orders.",
        "Built it with no numbers at all.",
    ],
)
def test_numbers_grounded_passes_numbers_found_in_the_cited_item(text):
    assert run(numbers_grounded, (text, ("kafka-pipeline",))) == []


@pytest.mark.parametrize(
    ("text", "missing"),
    [
        ("Handled 5,000 events per second.", "'5,000'"),
        ("Cut latency by 45%.", "'45%'"),
        ("Reached 5x the throughput.", "'5x'"),
        ("Served 20k daily orders.", "'20k'"),
        ("Cut latency by 30.5%.", "'30.5%'"),
        ("Handled 1,000 events and 99 outages.", "'99'"),
    ],
)
def test_numbers_grounded_blocks_invented_numbers(text, missing):
    findings = run(numbers_grounded, (text, ("kafka-pipeline",)))

    assert len(findings) == 1 and findings[0].level == "block"
    assert missing in findings[0].message


def test_numbers_grounded_reads_decimals():
    assert run(numbers_grounded, ("Operated for 2.5 years.", ("k8s-platform",))) == []
    assert run(numbers_grounded, ("Operated for 2.6 years.", ("k8s-platform",)))


def test_numbers_must_come_from_a_cited_item_not_from_any_item():
    # 1,000 exists in kafka-pipeline, but this bullet cites go-tool
    findings = run(numbers_grounded, ("Handled 1,000 events per second.", ("go-tool",)))

    assert len(findings) == 1


def test_numbers_may_come_from_any_of_several_cited_items():
    text = "Handled 1,000 events per second for a team of 5 engineers."

    assert run(numbers_grounded, (text, ("kafka-pipeline", "k8s-platform"))) == []


def test_a_bullet_with_unknown_ids_gets_no_free_numbers():
    assert run(numbers_grounded, ("Handled 1,000 events.", ("nope",)))


@pytest.mark.parametrize(
    "text",
    [
        "Handled 1,000 events for 2000 users.",  # 2000 is a count, not a year
        "Served 2000 customers.",
        "handled 2000-2048 requests",
        "grew from 2000 to 2048 users",
    ],
)
def test_year_looking_counts_are_not_skipped(text):
    findings = run(numbers_grounded, (text, ("kafka-pipeline",)))

    assert findings and "2000" in findings[0].message


@pytest.mark.parametrize(
    "text",
    [
        "Worked 2019-2022 on payments.",
        "2019-2022 Python developer",
        "Worked there 2019 to 2022 on dispatch.",
        "Between 2019 and 2022 I owned the pipeline.",
        "Built it in 2021.",
        "Maintained it since 2019 on Kafka.",
        "從 2019 年開始維運。",
        "Ran it 2019-2022.",
        "Ran it from 2019 to 2022, with Kafka.",
        "Shipped the pipeline (2021) on time.",
    ],
)
def test_real_years_are_not_numbers(text):
    assert run(numbers_grounded, (text, ("kafka-pipeline",))) == []


def test_a_year_is_a_number_when_the_item_states_it_as_a_count():
    stated = item("county-item", "Served 2000 users on Kafka.", ["kafka"], {"users": 2000})

    assert (
        numbers_grounded(
            draft(("Served 2000 users.", ("county-item",))), {"county-item": stated}, Context()
        )
        == []
    )


@pytest.mark.parametrize(
    "text",
    [
        "帶領三人團隊。",
        "服務三萬用戶。",
        "服務 3 萬用戶。",
        "服務 30,000 用戶。",
        "查詢成本降低百分之二十。",
        "查詢成本降低 20%。",
        "查詢成本降低二十%。",
        "帶領 3 人團隊。",
    ],
)
def test_numbers_grounded_reads_chinese_numbers(text):
    assert run(numbers_grounded, (text, ("zh-search",))) == []


@pytest.mark.parametrize(
    ("text", "missing"),
    [
        ("帶領五人團隊。", "'五'"),
        ("服務五萬用戶。", "'五萬'"),
        ("查詢成本降低百分之五十。", "百分之五十"),
        ("累積七年經驗。", "'七'"),
        ("服務 5 萬用戶。", "'5 萬'"),
    ],
)
def test_numbers_grounded_blocks_invented_chinese_numbers(text, missing):
    findings = run(numbers_grounded, (text, ("zh-search",)))

    assert len(findings) == 1 and missing in findings[0].message


def test_three_years_in_chinese_matches_3_years_in_english_and_back():
    source = item("tenure-en", "Worked on search for 3 years on Python.", ["python"])
    zh = item("tenure-zh", "負責搜尋三年，使用 Python。", ["python"])
    items = {"tenure-en": source, "tenure-zh": zh}

    ok_zh = numbers_grounded(draft(("負責搜尋三年。", ("tenure-en",))), items, Context())
    ok_en = numbers_grounded(
        draft(("Worked on search for 3 years.", ("tenure-zh",))), items, Context()
    )
    bad = numbers_grounded(draft(("負責搜尋五年。", ("tenure-en",))), items, Context())

    assert ok_zh == [] and ok_en == [] and len(bad) == 1


def test_idioms_in_chinese_are_not_numbers():
    assert run(numbers_grounded, ("十分重視品質，統一管理，與第三方整合。", ("go-tool",))) == []


def test_full_width_digits_are_normalised():
    assert run(numbers_grounded, ("處理１，０００ 筆事件。", ("kafka-pipeline",))) == []


# --- tech_grounded ----------


def test_technologies_in_finds_names_and_aliases():
    assert technologies_in("Ran k8s, Docker Compose and PostgreSQL (postgres).") == {
        "Kubernetes",
        "Docker Compose",
        "Docker",
        "PostgreSQL",
    }


def test_general_concepts_are_not_technologies():
    assert technologies_in("設計後端與資料庫，部署微服務與快取。") == set()


@pytest.mark.parametrize(
    "text",
    [
        "Built a Kafka pipeline in Python.",
        "Built a kafka pipeline in python3.",
        "Streamed events with Kafka.",
    ],
)
def test_tech_grounded_passes_technologies_in_tags_or_text(text):
    assert run(tech_grounded, (text, ("kafka-pipeline",))) == []


def test_aliases_are_the_same_technology():
    assert run(tech_grounded, ("Operated Kubernetes with Helm.", ("k8s-platform",))) == []
    assert run(tech_grounded, ("Operated k8s.", ("k8s-platform",))) == []


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("Built a Kafka pipeline on Redis.", "Redis"),
        ("Built a Kafka pipeline with Terraform and AWS.", "AWS, Terraform"),
        ("Built a Kafka pipeline in Rust.", "Rust"),
        ("Built a Kafka pipeline on Docker Compose.", "Docker, Docker Compose"),
        ("Built a Kafka pipeline using golang.", "Go"),
        ("Built a Kafka pipeline with GraphQL.", "GraphQL"),
    ],
)
def test_tech_grounded_blocks_technologies_the_source_does_not_mention(text, names):
    findings = run(tech_grounded, (text, ("kafka-pipeline",)))

    assert len(findings) == 1 and findings[0].level == "block"
    assert f"names {names}," in findings[0].message


def test_a_technology_from_another_item_does_not_count():
    findings = run(tech_grounded, ("Built a pipeline on Kafka and Helm.", ("kafka-pipeline",)))

    assert findings and "Helm" in findings[0].message
    assert (
        run(tech_grounded, ("Built on Kafka and Helm.", ("kafka-pipeline", "k8s-platform"))) == []
    )


def test_nosql_is_not_sql_and_javascript_is_not_java():
    assert technologies_in("Moved from NoSQL to JavaScript.") == {"JavaScript"}


@pytest.mark.parametrize(
    "text",
    [
        "Reduced go-to-market time for the node pool.",
        "Let the team go ahead and ship.",
        "Handled each node in the cluster.",
    ],
)
def test_ordinary_words_that_spell_a_language_are_not_technologies(text):
    assert technologies_in(text) == set()


@pytest.mark.parametrize(
    "text", ["Wrote tools in Go.", "Wrote a Node service.", "Wrote TS and JS."]
)
def test_capitalised_names_of_ambiguous_languages_are_technologies(text):
    assert technologies_in(text)


def test_go_in_the_source_in_lower_case_still_grounds_a_bullet():
    only_lower = item("go-lower", "wrote a deploy tool in golang", ["golang"])

    assert (
        tech_grounded(
            draft(("Wrote a deploy tool in Go.", ("go-lower",))),
            {"go-lower": only_lower},
            Context(),
        )
        == []
    )


# --- in_progress_marked ----------


@pytest.mark.parametrize(
    "text",
    [
        "Currently building a RAG assistant on pgvector.",
        "Building a RAG assistant on pgvector (in progress).",
        "Ongoing work on a RAG assistant.",
        "目前正在開發 RAG 助理。",
        "RAG 助理開發中。",
        "RAG assistant, 2025 - present.",
        "Working on a RAG assistant on pgvector.",
    ],
)
def test_in_progress_marked_passes_when_the_bullet_says_so(text):
    assert run(in_progress_marked, (text, ("rag-side",))) == []


@pytest.mark.parametrize(
    "text",
    [
        "Built a RAG assistant on pgvector.",
        "Delivered a RAG assistant.",
        "完成 RAG 助理。",
        "Presented the RAG assistant to the team.",
    ],
)
def test_in_progress_marked_blocks_work_written_as_finished(text):
    findings = run(in_progress_marked, (text, ("rag-side",)))

    assert len(findings) == 1 and findings[0].level == "block"
    assert "rag-side" in findings[0].message


def test_in_progress_marked_ignores_finished_items_and_unknown_ids():
    assert run(in_progress_marked, ("Built a Kafka pipeline.", ("kafka-pipeline",))) == []
    assert run(in_progress_marked, ("Built it.", ("nope",))) == []


def test_citing_one_in_progress_item_among_finished_ones_still_needs_the_marker():
    assert run(in_progress_marked, ("Built it.", ("kafka-pipeline", "rag-side")))
    assert run(in_progress_marked, ("Built it, ongoing.", ("kafka-pipeline", "rag-side"))) == []


# --- keyword_coverage ----------


def test_keyword_coverage_is_silent_without_keywords_or_with_enough_coverage():
    assert run(keyword_coverage, ("Built Kafka pipelines.", ("kafka-pipeline",))) == []
    ok = Context(hard_keywords=("Kafka", "Python"))
    assert (
        run(keyword_coverage, ("Built Kafka pipelines in Python.", ("kafka-pipeline",)), context=ok)
        == []
    )


def test_keyword_coverage_warns_with_the_missing_keywords():
    context = Context(hard_keywords=("Kafka", "Terraform", "AWS", "Python"))

    findings = run(
        keyword_coverage, ("Built Kafka pipelines in Python.", ("kafka-pipeline",)), context=context
    )

    assert len(findings) == 1
    assert findings[0].level == "warn" and findings[0].bullet_index is None
    assert "2 of 4" in findings[0].message and "50%" in findings[0].message
    assert "missing: Terraform, AWS" in findings[0].message


def test_keyword_coverage_matches_aliases_and_the_skills_line():
    context = Context(hard_keywords=("Kubernetes", "Postgres", "gRPC"), min_keyword_coverage=1.0)

    findings = run(
        keyword_coverage,
        ("Ran the platform on k8s.", ("k8s-platform",)),
        skills=("PostgreSQL", "gRPC"),
        context=context,
    )

    assert findings == []


def test_keyword_coverage_matches_phrases_that_are_not_in_the_lexicon():
    context = Context(hard_keywords=("event driven", "code review"), min_keyword_coverage=1.0)

    findings = run(
        keyword_coverage,
        ("Led code review for event driven services.", ("kafka-pipeline",)),
        context=context,
    )

    assert findings == []


def test_keyword_coverage_threshold_is_inclusive_and_duplicates_count_once():
    context = Context(hard_keywords=("Kafka", "kafka", "Redis"), min_keyword_coverage=0.5)

    assert (
        run(keyword_coverage, ("Built Kafka pipelines.", ("kafka-pipeline",)), context=context)
        == []
    )
    stricter = Context(hard_keywords=("Kafka", "Redis"), min_keyword_coverage=0.51)
    assert run(keyword_coverage, ("Built Kafka pipelines.", ("kafka-pipeline",)), context=stricter)


def test_keyword_coverage_ignores_blank_keywords():
    assert (
        run(keyword_coverage, ("x", ("go-tool",)), context=Context(hard_keywords=("", "  "))) == []
    )


# --- all together ----------


def test_the_registry_names_every_program_validator():
    assert set(PROGRAM_VALIDATORS) == {
        "source_exists",
        "numbers_grounded",
        "tech_grounded",
        "in_progress_marked",
        "keyword_coverage",
    }


def test_a_clean_draft_has_no_findings():
    clean = draft(
        ("Built a Kafka pipeline handling 1,000 events per second in Python.", ("kafka-pipeline",)),
        ("Currently building a RAG assistant on pgvector.", ("rag-side",)),
    )

    assert run_program_validators(clean, ITEMS) == []


def test_a_fabricated_draft_is_caught_by_each_validator_and_ordered_by_bullet():
    bad = draft(
        ("Built a Kafka pipeline handling 9,000 events per second.", ("kafka-pipeline",)),
        ("Built a Kafka pipeline.", ()),
        ("Built a RAG assistant on Terraform.", ("rag-side",)),
    )

    findings = run_program_validators(bad, ITEMS, Context(hard_keywords=("Kafka", "Spark")))

    assert [(f.validator, f.bullet_index) for f in findings] == [
        ("numbers_grounded", 0),
        ("source_exists", 1),
        ("tech_grounded", 1),  # no cited item: nothing grounds Kafka
        ("tech_grounded", 2),
        ("in_progress_marked", 2),
        ("keyword_coverage", None),
    ]
    assert [f.level for f in findings] == ["block", "block", "block", "block", "block", "warn"]


def test_the_lexicon_marks_chinese_general_concepts_so_they_are_not_checked():
    from jobagent.core.lexicon.terms import tech_terms

    assert all(t.concept == (not t.name.isascii()) for t in tech_terms())
    assert (
        any(t.concept for t in tech_terms())
        and not next(t for t in tech_terms() if t.name == "Python").concept
    )


def test_the_years_of_a_cited_items_period_are_known_numbers():
    held = item(
        "held-role",
        "Ran dispatch on Python.",
        ["python"],
        period_start="2019-03",
        period_end="2022-08",
        kind="role",
    )
    items = {"held-role": held}

    def check(text):
        return numbers_grounded(draft((text, ("held-role",))), items, Context())

    assert check("Python developer, 2019.") == []  # not a year form, but the item's own year
    assert check("Python developer, 2022.") == []
    assert check("Python developer, 2020.")  # a year the item does not have
    assert check("Python developer, 2023.")


def test_period_years_come_only_from_the_cited_items():
    held = item(
        "held-role",
        "Ran dispatch on Python.",
        ["python"],
        period_start="2019-03",
        period_end="2022-08",
        kind="role",
    )
    other = item(
        "other-role",
        "Ran search on Python.",
        ["python"],
        period_start="2015-01",
        period_end="2017-01",
        kind="role",
    )
    items = {"held-role": held, "other-role": other}

    assert numbers_grounded(draft(("Python developer, 2017.", ("held-role",))), items, Context())
    assert (
        numbers_grounded(draft(("Python developer, 2017.", ("other-role",))), items, Context())
        == []
    )


def test_an_in_progress_item_has_no_end_year_to_offer():
    ongoing = item(
        "now-project", "Building a RAG assistant.", ["rag"], status="in_progress", period_end=None
    )

    assert numbers_grounded(
        draft(("Building a RAG assistant, 2030.", ("now-project",))),
        {"now-project": ongoing},
        Context(),
    )
