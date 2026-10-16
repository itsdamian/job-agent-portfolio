"""The technical-term lexicon packaged with jobagent (core/lexicon/tech_terms.json)."""

import json
from dataclasses import dataclass
from functools import cache
from importlib.resources import files


@dataclass(frozen=True)
class TechTerm:
    name: str
    aliases: tuple[str, ...] = ()
    concept: bool = False  # a general idea such as 資料庫, not a product or language
    case_sensitive: bool = False  # an ordinary English word too (Swift, Spark): capitalised only

    @property
    def spellings(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)


@cache
def tech_terms() -> tuple[TechTerm, ...]:
    """All terms, in file order. Raises ValueError if the packaged file is malformed."""
    raw = json.loads(files("jobagent.core.lexicon").joinpath("tech_terms.json").read_text("utf-8"))
    terms = []
    for entry in raw["terms"]:
        name = entry["name"]
        aliases = entry.get("aliases", [])
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"tech term with a blank name: {entry!r}")
        if not isinstance(aliases, list) or not all(isinstance(a, str) and a for a in aliases):
            raise ValueError(f"tech term {name!r} has invalid aliases")
        terms.append(TechTerm(name, tuple(aliases), entry.get("concept") is True))
    return tuple(terms)


@cache
def tech_catalog() -> tuple[TechTerm, ...]:
    """Well-known technology names that are not in tech_terms.json (core/lexicon/tech_catalog.json),
    for the tech_grounded validator only; they are not used for search."""
    raw = json.loads(
        files("jobagent.core.lexicon").joinpath("tech_catalog.json").read_text("utf-8")
    )
    terms = []
    for entry in raw["terms"]:
        name = entry["name"]
        aliases = entry.get("aliases", [])
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"catalog term with a blank name: {entry!r}")
        if not isinstance(aliases, list) or not all(isinstance(a, str) and a for a in aliases):
            raise ValueError(f"catalog term {name!r} has invalid aliases")
        terms.append(TechTerm(name, tuple(aliases), False, entry.get("case_sensitive") is True))
    return tuple(terms)


@cache
def english_stopwords() -> frozenset[str]:
    """PostgreSQL's english stop-word list (tsearch_data/english.stop, 127 words, PostgreSQL
    licence), copied from the pinned pgvector image. Function words such as "and", "with"
    and "the" carry no meaning for search and would otherwise dominate OR-ed queries."""
    raw = files("jobagent.core.lexicon").joinpath("english_stopwords.txt").read_text("utf-8")
    return frozenset(line.strip() for line in raw.splitlines() if line.strip())
