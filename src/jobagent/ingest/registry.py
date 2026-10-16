"""The parsers the import uses."""

from jobagent.ingest.parsers.base import ParserRegistry
from jobagent.ingest.parsers.linkedin import LinkedInParser


def default_registry() -> ParserRegistry:
    """The LinkedIn parser (Task 19); the Indeed parser (Task 20) and the LLM fallback (Task 21)
    are registered here as they are written. A sender nobody handles is recorded as failed with
    parser "none", which the failure alert reports."""
    return ParserRegistry([LinkedInParser()])
