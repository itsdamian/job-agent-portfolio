"""ResumeContent: required fields, limits, tidying, and the views validators and renderers use."""

import pytest
from pydantic import ValidationError

from jobagent.core.resume import (
    MAX_BULLET_CHARS,
    MAX_ENTRIES,
    ResumeBullet,
    ResumeContent,
    ResumeEntry,
)


def bullet(text="Cut the nightly import from 40 to 12 minutes", ids=("acme-import",)):
    return ResumeBullet(text=text, source_item_ids=ids)


def entry(**kw):
    kw.setdefault("title", "Backend Engineer")
    kw.setdefault("bullets", (bullet(),))
    return ResumeEntry(**kw)


def content(**kw):
    kw.setdefault("name", "Ada Lovelace")
    kw.setdefault("experience", (entry(),))
    return ResumeContent(**kw)


def test_a_minimal_resume_is_valid():
    assert content().bullets()[0].source_item_ids == ("acme-import",)


@pytest.mark.parametrize("field", ["name", "experience"])
def test_required_fields(field):
    data = {"name": "Ada", "experience": (entry(),)}
    del data[field]
    with pytest.raises(ValidationError):
        ResumeContent(**data)


def test_a_blank_name_is_refused():
    with pytest.raises(ValidationError):
        content(name="   ")


def test_a_bullet_must_cite_a_source():
    with pytest.raises(ValidationError):
        ResumeBullet(text="Did a thing", source_item_ids=())


def test_a_bullet_that_is_only_whitespace_is_refused():
    with pytest.raises(ValidationError):
        bullet(text=" \n\t ")


def test_a_bullet_is_length_limited():
    with pytest.raises(ValidationError):
        bullet(text="x" * (MAX_BULLET_CHARS + 1))
    assert bullet(text="x" * MAX_BULLET_CHARS)


def test_text_is_one_line_and_has_no_control_characters():
    b = bullet(text="Built\nthe\x00 thing twice")
    assert b.text == "Built the thing twice"


def test_a_resume_with_no_bullets_is_refused():
    with pytest.raises(ValidationError):
        content(experience=(entry(bullets=()),))


def test_too_many_entries_are_refused():
    with pytest.raises(ValidationError):
        content(experience=tuple(entry() for _ in range(MAX_ENTRIES + 1)))


def test_skills_are_deduplicated_and_blanks_dropped():
    assert content(skills=("Python", " ", "Python", "SQL")).skills == ("Python", "SQL")


def test_a_very_long_skill_is_refused():
    with pytest.raises(ValidationError):
        content(skills=("x" * 121,))


def test_the_draft_view_flattens_bullets_in_print_order():
    c = content(
        headline="Backend engineer",
        skills=("Python",),
        experience=(
            entry(title="A", bullets=(bullet("one", ("a-1",)), bullet("two", ("a-2",)))),
            entry(title="B", period="2024 - Present", bullets=(bullet("three", ("b-1",)),)),
        ),
    )
    draft = c.to_draft()
    assert [b.text for b in draft.bullets] == ["one", "two", "three"]
    assert draft.skills == ("Python",)
    assert draft.headline == "Backend engineer"
    assert [r.title for r in draft.roles] == ["A", "B"]
    assert draft.roles[1].period == "2024 - Present"


def test_source_item_ids_are_each_listed_once_in_first_use_order():
    c = content(
        experience=(entry(bullets=(bullet("x", ("b-1", "a-1")), bullet("y", ("a-1", "c-1")))),)
    )
    assert c.source_item_ids() == ("b-1", "a-1", "c-1")


def test_printed_text_lists_everything_a_reader_sees():
    c = content(
        contact=("ada@example.com",),
        headline="Engineer",
        skills=("Python", "SQL"),
        experience=(entry(organisation="Acme", period="2020 - 2023"),),
        education=(ResumeEntry(title="BSc Maths", organisation="Uni"),),
    )
    lines = c.printed_text().split("\n")
    assert lines[:4] == ["Ada Lovelace", "ada@example.com", "Engineer", "Python, SQL"]
    assert "Acme" in lines and "BSc Maths" in lines and "Uni" in lines


def test_the_hash_is_stable_and_changes_with_content():
    assert content().content_hash() == content().content_hash()
    assert content().content_hash() != content(name="Grace").content_hash()
