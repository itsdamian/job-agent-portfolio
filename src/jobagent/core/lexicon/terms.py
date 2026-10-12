"""The technical-term lexicon packaged with jobagent (core/lexicon/tech_terms.json)."""

import json
from dataclasses import dataclass
from functools import cache
from importlib.resources import files


@dataclass(frozen=True)
class TechTerm:
    name: str
    aliases: tuple[str, ...] = ()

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
        terms.append(TechTerm(name, tuple(aliases)))
    return tuple(terms)
