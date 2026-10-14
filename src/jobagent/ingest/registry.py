"""The parsers the import uses."""

from jobagent.ingest.parsers.base import ParserRegistry


def default_registry() -> ParserRegistry:
    """LinkedIn and Indeed parsers (Tasks 19 and 20) and the LLM fallback (Task 21) are
    registered here as they are written. Until then every email is recorded as failed with
    parser "none", which the failure alert reports."""
    return ParserRegistry()
