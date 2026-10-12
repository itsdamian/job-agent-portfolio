from pathlib import Path

import pytest
from pydantic import ValidationError

from jobagent.core.preference import JobPreference, MinSalary, preference_diff
from jobagent.services.preference import PreferenceFileError, load_preference_file, to_yaml

REPO = Path(__file__).resolve().parents[2]
DEMO = REPO / "seed" / "demo" / "preference.yaml"


def write(tmp_path: Path, content: str) -> Path:
    path = tmp_path / "preference.yaml"
    path.write_text(content)
    return path


def problems_for(tmp_path: Path, content: str) -> list[str]:
    with pytest.raises(PreferenceFileError) as exc_info:
        load_preference_file(write(tmp_path, content))
    return exc_info.value.problems


# --- model ---------------------------------------------------------------------------------


def test_defaults_are_empty_and_any():
    pref = JobPreference()

    assert pref.title_keywords == [] and pref.hard_filters == []
    assert pref.remote_preference == "any"
    assert pref.min_salary is None


def test_lists_are_stripped():
    assert JobPreference(locations=["  Taipei "]).locations == ["Taipei"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("locations", ["Taipei", "taipei"]),
        ("title_keywords", ["", "Backend"]),
        ("exclude_companies", ["   "]),
        ("preferred_domains", "logistics"),
    ],
)
def test_bad_lists_rejected(field, value):
    with pytest.raises(ValidationError):
        JobPreference(**{field: value})


@pytest.mark.parametrize("value", ["remote", "hybrid", "onsite", "any"])
def test_remote_values_accepted(value):
    assert JobPreference(remote_preference=value).remote_preference == value


@pytest.mark.parametrize(
    "salary",
    [
        {"amount": -1, "currency": "TWD", "period": "month"},
        {"amount": 1.5, "currency": "TWD", "period": "month"},
        {"amount": 1, "currency": "twd", "period": "month"},
        {"amount": 1, "currency": "NT$", "period": "month"},
        {"amount": 1, "currency": "TWD", "period": "week"},
        {"amount": 1, "currency": "TWD"},
        {"amount": 1, "currency": "TWD", "period": "month", "max": 2},
    ],
)
def test_bad_min_salary_rejected(salary):
    with pytest.raises(ValidationError):
        JobPreference(min_salary=salary)


def test_hard_filter_needs_a_value():
    with pytest.raises(ValidationError, match="hard filter 'min_salary' is set"):
        JobPreference(hard_filters=["min_salary"])
    with pytest.raises(ValidationError, match="hard filter 'remote_preference' is set"):
        JobPreference(hard_filters=["remote_preference"])


def test_hard_filter_listed_twice_rejected():
    with pytest.raises(ValidationError, match="more than once"):
        JobPreference(locations=["Taipei"], hard_filters=["locations", "locations"])


def test_diff_lists_changed_fields_only():
    old = JobPreference(locations=["Taipei"], remote_preference="hybrid")
    new = JobPreference(
        locations=["Taipei", "Remote"],
        remote_preference="hybrid",
        min_salary=MinSalary(amount=90000, currency="TWD", period="month"),
    )

    assert preference_diff(old, new) == [
        "locations: ['Taipei'] -> ['Taipei', 'Remote']",
        "min_salary: None -> {'amount': 90000, 'currency': 'TWD', 'period': 'month'}",
    ]
    assert preference_diff(new, new) == []


# --- file ------------------------------------------------------------------------------------


def test_demo_seed_is_valid():
    pref = load_preference_file(DEMO)

    assert "Backend Engineer" in pref.title_keywords
    assert pref.min_salary == MinSalary(amount=90000, currency="TWD", period="month")
    assert set(pref.hard_filters) == {"exclude_keywords", "exclude_companies"}


def test_round_trip_through_yaml(tmp_path):
    pref = load_preference_file(DEMO)

    assert load_preference_file(write(tmp_path, to_yaml(pref))) == pref


def test_unknown_field_rejected(tmp_path):
    assert problems_for(tmp_path, "locations: [Taipei]\nlocation: Taipei\n") == [
        "unknown field 'location'"
    ]


def test_unknown_hard_filter_rejected(tmp_path):
    found = problems_for(tmp_path, "hard_filters: [preferred_domains, salary]\n")

    assert len(found) == 2
    assert all(p.startswith("hard_filters.") for p in found)


def test_wrong_remote_value_rejected(tmp_path):
    found = problems_for(tmp_path, "remote_preference: wfh\n")

    assert len(found) == 1 and found[0].startswith("remote_preference:")


def test_every_problem_is_listed(tmp_path):
    found = problems_for(
        tmp_path,
        "remote_preference: wfh\nhard_filters: [bogus]\nlocation: x\n"
        "min_salary: {amount: 1, currency: twd, period: month}\n",
    )

    assert len(found) == 4


@pytest.mark.parametrize(
    ("content", "problem"),
    [
        ("- a list\n", "top level must be a mapping of fields"),
        ("", "top level must be a mapping of fields"),
        ("locations: [a\n", "cannot parse YAML"),
        ("locations: [a]\nlocations: [b]\n", "duplicate key 'locations'"),
    ],
)
def test_bad_files(tmp_path, content, problem):
    [found] = problems_for(tmp_path, content)

    assert problem in found


def test_missing_file(tmp_path):
    with pytest.raises(PreferenceFileError) as exc_info:
        load_preference_file(tmp_path / "nope.yaml")

    assert exc_info.value.problems == ["file not found"]


def test_min_salary_amount_fits_postgres_integer():
    assert MinSalary(amount=2_147_483_647, currency="TWD", period="year").amount == 2_147_483_647
    with pytest.raises(ValidationError):
        MinSalary(amount=2_147_483_648, currency="TWD", period="year")
