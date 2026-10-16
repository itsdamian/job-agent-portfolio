"""The parsers the import uses."""

from jobagent.ingest.parsers.base import ParserRegistry
from jobagent.ingest.parsers.indeed import IndeedParser
from jobagent.ingest.parsers.linkedin import LinkedInParser


def default_registry() -> ParserRegistry:
    """The LinkedIn (Task 19) and Indeed (Task 20) parsers; the LLM fallback (Task 21) is
    registered here when it is written. A sender nobody handles is recorded as failed with parser
    "none", which the failure alert reports."""
    return ParserRegistry([LinkedInParser(), IndeedParser()])
