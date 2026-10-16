"""The parsers the import uses."""

from jobagent.ingest.parsers.base import ParserRegistry, SourceParser
from jobagent.ingest.parsers.indeed import IndeedParser
from jobagent.ingest.parsers.linkedin import LinkedInParser


def default_registry(fallback: SourceParser | None = None) -> ParserRegistry:
    """The LinkedIn (Task 19) and Indeed (Task 20) parsers, then ``fallback`` (the LLM parser of
    Task 21) for any other whitelisted sender. Without a fallback such a sender is recorded as
    failed with parser "none", which the failure alert reports."""
    return ParserRegistry([LinkedInParser(), IndeedParser()], fallback)
