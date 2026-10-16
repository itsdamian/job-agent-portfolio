"""tech_grounded with an open vocabulary: lexicon, catalog and technology-shaped tokens (37b)."""

import pytest

from jobagent.core.experience import ExperienceItem
from jobagent.core.lexicon.terms import tech_catalog, tech_terms
from jobagent.core.validators import Bullet, Context, ResumeDraft
from jobagent.core.validators.in_progress_marked import in_progress_marked, marks_in_progress
from jobagent.core.validators.tech_grounded import (
    shaped_like_technologies,
    tech_grounded,
    technologies_in,
)


def source(text="Built a Kafka pipeline in Python.", tags=("kafka", "python"), org="Example Corp"):
    return ExperienceItem(
        id="src-item",
        kind="achievement",
        org=org,
        period_start="2022-01",
        text=text,
        tags=list(tags),
    )


def check(bullet, **kwargs):
    items = {"src-item": source(**kwargs)}
    draft = ResumeDraft(bullets=(Bullet(text=bullet, source_item_ids=("src-item",)),))
    return tech_grounded(draft, items, Context())


def levels(bullet, **kwargs):
    return [f.level for f in check(bullet, **kwargs)]


# --- the technologies QA found being invented ----------


@pytest.mark.parametrize(
    "bullet",
    [
        "Built the UI in Angular.",
        "Processed events with Spark.",
        "Wrote the importer in Kotlin.",
        "Moved the pipeline to Snowflake and dbt.",
        "Deployed with Ansible and Jenkins.",
    ],
)
def test_well_known_technologies_the_item_does_not_mention_are_blocked(bullet):
    found = check(bullet)

    assert [f.level for f in found] == ["block"]
    assert "neither tags nor text" in found[0].message


@pytest.mark.parametrize(
    ("bullet", "text"),
    [
        ("Built the UI in Angular.", "Built the UI in Angular for the portal."),
        ("Processed events with Spark.", "Processed events with Apache Spark."),
        ("Wrote the importer in Kotlin.", "Wrote an importer; the tag says kotlin."),
        ("Used RoR for the admin.", "Used Ruby on Rails for the admin."),
    ],
)
def test_the_same_technologies_pass_when_a_cited_item_mentions_them(bullet, text):
    assert check(bullet, text=text, tags=("kafka",)) == []


def test_a_catalog_name_in_the_tags_is_enough():
    assert check("Built it with Kotlin.", tags=("kotlin",)) == []


def test_a_technology_of_another_item_does_not_count():
    other = source(text="Used Angular.", tags=("angular",))
    items = {"src-item": source(), "other-item": other}
    draft = ResumeDraft(
        bullets=(Bullet(text="Built it in Angular.", source_item_ids=("src-item",)),)
    )

    assert tech_grounded(draft, items, Context())
    cited_both = ResumeDraft(
        bullets=(Bullet(text="Built it in Angular.", source_item_ids=("src-item", "other-item")),)
    )
    assert tech_grounded(cited_both, items, Context()) == []


# --- tokens that are shaped like technology names ----------


@pytest.mark.parametrize(
    "token",
    ["FooBarDB", "QuxFlow", "Fizz.js", "Zork+", "Bazz#", "Fluxion2", "eZorp", "Next.NET"],
)
def test_an_unknown_token_shaped_like_a_technology_is_blocked(token):
    found = check(f"Built the service on {token}.")

    assert [f.level for f in found] == ["block"] and repr(token) in found[0].message


@pytest.mark.parametrize("token", ["FooBarDB", "Fizz.js", "Fluxion2"])
def test_and_passes_when_the_item_spells_it_out(token):
    assert check(f"Built the service on {token}.", text=f"Used {token} for the service.") == []


@pytest.mark.parametrize(
    "bullet",
    [
        "Cut p95 latency to 30 ms.",
        "Reached p99 under load.",
        "Fixed it, e.g. the importer, i.e. nightly.",
        "Upgraded to 3.12 and v2.",
        "Served 10k users on a 24x7 rota.",
        "Wrote the 1st version in 2 weeks.",
        "Worked with the QA team in Taipei.",
    ],
)
def test_ordinary_prose_with_numbers_and_abbreviations_is_not_a_technology(bullet):
    assert check(bullet) == []


def test_a_versioned_name_is_grounded_by_the_name():
    assert check("Moved to Python3 and Kafka2.") == []
    assert check("Moved to Python3 and Flarn2.")  # Flarn is not in the source


def test_the_organisation_of_the_item_explains_a_camel_case_name():
    assert check("Worked at McKinleyCo on the pipeline.", org="McKinleyCo") == []
    assert check("Worked at McKinleyCo on the pipeline.", org="Example Corp")


def test_shaped_tokens_are_found_without_a_list():
    found = shaped_like_technologies("FastAPI on Node.js with EC2, C++, C# and e.g. x. p95 10k")

    assert {"FastAPI", "Node.js", "EC2", "C++", "C#"} <= found
    assert "e.g" not in found and "p95" not in found and "10k" not in found


# --- unknown capitalised words only warn ----------


def test_a_capitalised_word_nothing_explains_is_a_warning_not_a_block():
    found = check("Built the service with Flarnix and Python.")

    assert [(f.level, "Flarnix" in f.message) for f in found] == [("warn", True)]


@pytest.mark.parametrize(
    "bullet",
    [
        "Flarnix migration of the billing service.",  # a sentence start
        "Built it in Python; Kafka did the rest.",  # explained by the item
        "Shipped the pipeline in October.",  # a month
        "Built it. Then it grew.",  # a sentence start
    ],
)
def test_no_warning_for_sentence_starts_known_words_months_and_the_item_itself(bullet):
    assert check(bullet) == []


def test_a_warning_never_comes_with_a_block_for_the_same_word():
    found = check("Built the service with FooBarDB.")

    assert [f.level for f in found] == ["block"]


# --- the words that are also ordinary English ----------


@pytest.mark.parametrize(
    "bullet",
    [
        "Go live in Q3 with the new importer.",
        "Planned the Go-live of the importer.",
        "Prepared the go to market plan.",
        "Ready to Go live on time.",
        "Swift migration of the billing service.",
        "Spark a culture of review.",
    ],
)
def test_phrases_that_look_like_a_language_are_not_one(bullet):
    assert technologies_in(bullet) == set()
    assert check(bullet) == []


@pytest.mark.parametrize(
    "bullet",
    [
        "Wrote services in Go.",
        "Go services replaced the old importer.",
        "Go, Python and Rust.",
        "Go and Python tooling.",
        "Wrote iOS apps in Swift.",
        "Swift and Kotlin apps.",
        "Ran Spark jobs nightly.",
        "Spark jobs ran nightly.",
    ],
)
def test_the_same_words_as_languages_are_technologies(bullet):
    assert technologies_in(bullet)


def test_lower_case_ordinary_words_are_never_technologies():
    assert technologies_in("a swift spark; go to the node and ray of hive") == set()


# --- the catalog ----------


def test_the_catalog_is_well_formed_and_does_not_repeat_the_lexicon():
    lexicon = {s.casefold() for t in tech_terms() for s in t.spellings}
    catalog = tech_catalog()

    assert len(catalog) > 300
    assert len({t.name for t in catalog}) == len(catalog)
    assert not [t.name for t in catalog if t.name.casefold() in lexicon]
    assert all(t.name.strip() and not t.concept for t in catalog)


@pytest.mark.parametrize(
    "name", ["Angular", "Kotlin", "Spark", "Swift", "Ruby", "Snowflake", "Ansible"]
)
def test_the_catalog_knows_the_names_qa_used(name):
    assert name in {t.name for t in tech_catalog()}


def test_names_that_are_ordinary_words_are_marked_case_sensitive():
    by_name = {t.name: t for t in tech_catalog()}

    assert all(by_name[n].case_sensitive for n in ("Swift", "Spark", "Ruby", "Ray", "Dart"))
    assert not by_name["Angular"].case_sensitive


# --- in_progress_marked: 目前 ----------


@pytest.mark.parametrize(
    "text",
    [
        "目前正在開發 RAG 助理。",
        "目前負責搜尋服務。",
        "RAG 助理目前開發中。",
        "Currently building it.",
    ],
)
def test_now_marks_work_in_progress(text):
    assert marks_in_progress(text)


@pytest.mark.parametrize(
    "text",
    [
        "目前為止完成了三個服務。",
        "到目前爲止已上線。",
        "目前為止累積了許多經驗。",
        "完成 RAG 助理。",
    ],
)
def test_so_far_does_not_mark_work_in_progress(text):
    assert not marks_in_progress(text)


def test_so_far_with_a_real_marker_still_counts():
    assert marks_in_progress("目前為止已完成，後續持續進行。")


def test_a_bullet_citing_an_in_progress_item_with_only_so_far_is_blocked():
    item = ExperienceItem(
        id="now-project",
        kind="project",
        org="Example Corp",
        period_start="2025-01",
        text="Building a RAG assistant.",
        tags=["rag"],
        status="in_progress",
    )
    draft = ResumeDraft(
        bullets=(Bullet(text="目前為止完成 RAG 助理的檢索。", source_item_ids=("now-project",)),)
    )

    assert len(in_progress_marked(draft, {"now-project": item}, Context())) == 1


# --- all of QA's Task 37 fabrications through the whole validator set ----------


def test_every_fabrication_qa_listed_is_blocked_and_the_true_bullet_is_not():
    from jobagent.core.validators import run_program_validators

    item = ExperienceItem(
        id="svc-lead",
        kind="achievement",
        org="Example Corp",
        period_start="2022-01",
        text=(
            "Led a team of 3 on the search service, cut p95 latency to 30 ms and doubled "
            "throughput, using Kafka and Python."
        ),
        tags=["kafka", "python"],
        metrics={"team": 3, "latency_ms": 30, "throughput_x": 2},
    )
    items = {"svc-lead": item}
    ids = ("svc-lead",)
    fabricated = [
        "Led the search service for 3 years.",  # team of 3 -> 3 years
        "Cut latency by 30%.",  # 30 ms -> 30%
        "Led twelve engineers on the search service.",
        "Tripled throughput on the search service.",
        "Built the search UI in Angular.",
        "Processed events with Spark.",
        "Wrote the importer in Kotlin.",
    ]
    true_bullet = (
        "Led a team of 3 on the search service, cut p95 latency to 30 ms and doubled throughput "
        "with Kafka and Python."
    )

    for text in fabricated:
        draft = ResumeDraft(bullets=(Bullet(text=text, source_item_ids=ids),))
        blocks = [f for f in run_program_validators(draft, items) if f.level == "block"]
        assert blocks, text
    clean = ResumeDraft(bullets=(Bullet(text=true_bullet, source_item_ids=ids),))
    assert run_program_validators(clean, items) == []
