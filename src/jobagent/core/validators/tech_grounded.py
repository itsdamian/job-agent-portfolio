"""tech_grounded: every technology a bullet names appears in the tags or text of a cited item.

The vocabulary is the packaged lexicon (core/lexicon/tech_terms.json) with its aliases, so
"k8s" and "Kubernetes" are the same technology. General concepts in the lexicon (資料庫,
後端 ...) are not checked. A technology the lexicon does not know is not seen: the lexicon
has to grow with the experience database. The bullet side is strict about words that are also
ordinary English ("Go", "Node", "TS"): they count only when capitalised as names; the source
side is lenient (any case), so a bullet is never blamed for what the source says in other case.
"""

import re
import unicodedata

from jobagent.core.lexicon.terms import tech_terms
from jobagent.core.requirements import normalize_for_match, terms_in

from .types import Context, Finding, ResumeDraft, SourceItems, cited_items

NAME = "tech_grounded"

# Spellings that are ordinary words or letters too: only the capitalised forms are names.
_AMBIGUOUS = frozenset({"go", "node", "ts", "js", "c", "r"})


def technologies_in(text: str) -> set[str]:
    """Names of the (non-concept) lexicon terms the text mentions."""
    nfkc = unicodedata.normalize("NFKC", text)
    folded = normalize_for_match(nfkc)
    found = set()
    for term in tech_terms():
        if term.concept:
            continue
        for spelling in term.spellings:
            word = normalize_for_match(spelling)
            if word in _AMBIGUOUS:
                forms = {spelling, spelling.capitalize(), spelling.upper()} - {word}
                alternatives = "|".join(re.escape(f) for f in sorted(forms | {term.name}))
                if re.search(rf"(?<![A-Za-z0-9])(?:{alternatives})(?![A-Za-z0-9])", nfkc):
                    found.add(term.name)
            elif word.isascii():
                after = r"(?![a-z])" if len(word) >= 3 else r"(?![a-z0-9])"
                if re.search(rf"(?<![a-z0-9]){re.escape(word)}{after}", folded):
                    found.add(term.name)
            elif word in folded:
                found.add(term.name)
    return found


def tech_grounded(draft: ResumeDraft, items: SourceItems, context: Context) -> list[Finding]:
    findings = []
    for index, bullet in enumerate(draft.bullets):
        cited = cited_items(bullet.source_item_ids, items)
        source = " ".join(part for item in cited for part in (item.text, *item.tags))
        ungrounded = sorted(technologies_in(bullet.text) - terms_in(source))
        if ungrounded:
            findings.append(
                Finding(
                    NAME,
                    index,
                    "block",
                    f"the bullet names {', '.join(ungrounded)}, which the cited items "
                    "mention in neither tags nor text",
                )
            )
    return findings
