"""The frontend's mock responses must be valid responses of the real api (no contract drift)."""

import json
from pathlib import Path

import pytest

from jobagent.api.schemas import CapabilitiesOut, IngestStatusOut, JobListOut, LLMUsageOut

SAMPLES = Path(__file__).resolve().parents[2] / "frontend" / "src" / "test" / "samples"


@pytest.mark.parametrize(
    ("name", "schema"),
    [
        ("jobs.json", JobListOut),
        ("jobs-with-filtered.json", JobListOut),
        ("ingest-status.json", IngestStatusOut),
        ("capabilities.json", CapabilitiesOut),
        ("llm-usage.json", LLMUsageOut),
    ],
)
def test_the_sample_is_a_valid_api_response(name, schema):
    data = json.loads((SAMPLES / name).read_text(encoding="utf-8"))

    parsed = schema.model_validate(data)  # the schemas forbid extra fields

    assert json.loads(parsed.model_dump_json()) is not None


def test_the_list_samples_carry_no_recommendation_field():
    for name in ("jobs.json", "jobs-with-filtered.json"):
        text = (SAMPLES / name).read_text(encoding="utf-8").lower()
        assert "recommend" not in text and "apply" not in text and "skip" not in text
