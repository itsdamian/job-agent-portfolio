"""tech_grounded: every technology a bullet names appears in the tags or text of a cited item.

The vocabulary is open (Task 37b): a technology is not only what the lexicon lists.

- block: a name the lexicon (core/lexicon/tech_terms.json) or the catalog of well-known names
  (tech_catalog.json) knows, or a token that is shaped like a technology name (CamelCase such as
  FastAPI, a dot, plus or hash inside such as Node.js, C++ or C#, letters and digits such as EC2),
  when no cited item mentions it. The lexicon and the catalog give aliases (k8s = Kubernetes).
- warn: a capitalised word in the middle of a sentence that nothing explains (not a known name,
  not in the cited items, not the organisation): possibly a technology we do not know. A warning
  does not stop the resume.

General concepts (資料庫, 後端 ...) are not checked. Words that are also ordinary English ("Go",
"Node", "TS", "Swift", "Spark") count only when written as names, and a capital "Go" that starts
a sentence or is followed by "live" or "to market" is not the language. The source side is
lenient (any case): a bullet is never blamed for what the source says in another case.
"""

import re
import unicodedata

from jobagent.core.lexicon.terms import TechTerm, english_stopwords, tech_catalog, tech_terms
from jobagent.core.requirements import normalize_for_match

from .types import Context, Finding, ResumeDraft, SourceItems, cited_items, shown

NAME = "tech_grounded"

# Spellings that are ordinary words or letters too: only the capitalised forms are names.
_AMBIGUOUS = frozenset({"go", "node", "ts", "js", "c", "r"})
# After a capital "Go" these words make it a phrase, not the language: "Go live", "Go to market".
_GO_PHRASE = re.compile(
    r"Go(?:-(?=[a-z])|\s+(?:live|to|ahead|back|through|beyond|forward|further|public)\b)"
)
# What follows a capitalised sentence-initial name to show it is the technology.
_CODE_CONTEXT = (
    r"\s*[,;:)]|\s+(?:and|or|with|services?|microservices?|code|backend|tooling|tools?|"
    r"developers?|engineers?|apps?|apis?|programs?|binaries|modules?|packages?|jobs?|"
    r"clusters?|pipelines?)\b"
)
_SENTENCE_START = re.compile(r"(?:^|[.!?:;\n•\-–—*]\s*|\(\s*)$")

_CAMEL = re.compile(
    r"(?<![A-Za-z0-9])(?:[A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*)+|[a-z]+(?:[A-Z][A-Za-z0-9]*)+)(?![A-Za-z0-9])"
)
_DOTTED = re.compile(
    r"(?<![\w.])(?:[A-Za-z][A-Za-z0-9]*(?:\.[A-Za-z0-9]+)+|[A-Za-z][A-Za-z0-9]*(?:\+\+|\+|#))(?![\w])"
)
_LETTERS_DIGITS = re.compile(r"(?<![\w.-])[A-Za-z]{2,}[0-9]+[A-Za-z0-9]*(?![\w])")
_CAPITALISED = re.compile(r"(?<![A-Za-z0-9])[A-Z][a-z]{2,}(?![A-Za-z0-9])")
_PLACES = frozenset(
    "taiwan taipei taichung tainan kaohsiung hsinchu taoyuan keelung singapore japan tokyo "
    "korea seoul china asia europe america india london berlin sydney melbourne".split()
)
_MONTHS_DAYS = frozenset(
    "january february march april may june july august september october november december "
    "monday tuesday wednesday thursday friday saturday sunday".split()
)


def _spelling_pattern(spelling: str, case_sensitive: bool) -> str:
    """Regex for one spelling of a name: whole word at ASCII edges; any case unless the name is
    an ordinary word too (then the spelling as written or capitalised)."""
    escaped = re.escape(spelling)
    if not spelling.isascii():
        return escaped
    if case_sensitive:
        if spelling.isupper():
            forms = {spelling}  # REST, not "Rest in peace"
        else:
            forms = {spelling.capitalize(), spelling.upper()}
            if spelling != spelling.lower():
                forms.add(spelling)  # a lower-case spelling of an ordinary word is not a name
        escaped = "|".join(re.escape(f) for f in sorted(forms))
    return rf"(?<![A-Za-z0-9])(?:{escaped})(?![A-Za-z0-9])"


def _mentions(term: TechTerm, text: str, lenient: bool) -> bool:
    folded = normalize_for_match(text)
    for spelling in term.spellings:
        word = normalize_for_match(spelling)
        if word.isascii() and (word in _AMBIGUOUS or (term.case_sensitive and not lenient)):
            if lenient:
                after = r"(?![a-z0-9])"
                if re.search(rf"(?<![a-z0-9]){re.escape(word)}{after}", folded):
                    return True
                continue
            pattern = _spelling_pattern(spelling, True)
            for match in re.finditer(pattern, text):
                if _is_go(term, match, text):
                    return True
        elif word.isascii():
            after = r"(?![a-z])" if len(word) >= 3 and "." not in word else r"(?![a-z0-9])"
            if re.search(rf"(?<![a-z0-9]){re.escape(word)}{after}", folded):
                return True
        elif word in folded:
            return True
    return False


def _is_go(term: TechTerm, match: re.Match[str], text: str) -> bool:
    """The match is the technology, not the ordinary word: not the verb or phrase "Go live" for
    Go, and not a capitalised sentence start ("Swift migration of ...") for names that are
    ordinary words, unless a comma, "and" or a word like "services" or "code" follows."""
    is_go = term.name == "Go"
    if not (is_go or term.case_sensitive):
        return True
    if is_go and match.group(0) != "Go":
        return True  # GO / GOLANG / golang forms are not the ordinary word
    tail = text[match.start() :]
    if is_go and _GO_PHRASE.match(tail):
        return False
    if _SENTENCE_START.search(text[max(0, match.start() - 8) : match.start()]):
        continuation = _CODE_CONTEXT
        return re.match(rf"{re.escape(match.group(0))}(?:{continuation})", tail) is not None
    return True


def technologies_in(text: str, *, lenient: bool = False) -> set[str]:
    """Names of the (non-concept) lexicon and catalog terms the text mentions."""
    nfkc = unicodedata.normalize("NFKC", text)
    return {
        term.name
        for term in (*tech_terms(), *tech_catalog())
        if not term.concept and _mentions(term, nfkc, lenient)
    }


def shaped_like_technologies(text: str) -> set[str]:
    """Tokens that look like technology names whether or not any list knows them."""
    nfkc = unicodedata.normalize("NFKC", text)
    found = set(_CAMEL.findall(nfkc))
    for token in _DOTTED.findall(nfkc):
        trimmed = token.rstrip(".")
        parts = [p for p in re.split(r"[.+#]+", trimmed) if p]
        if len(parts) >= 2 and all(len(p) <= 1 for p in parts):
            continue  # e.g., i.e.
        if len(trimmed) >= 2 and not trimmed.isdigit():
            found.add(trimmed)
    found |= set(_LETTERS_DIGITS.findall(nfkc))
    return found


def _in_source(token: str, source: str) -> bool:
    """The token is in the source, or is a name in the source with a version ("Python3")."""
    folded = normalize_for_match(source)
    word = normalize_for_match(token)
    candidates = {word, word.rstrip("0123456789.")} - {""}
    return any(re.search(rf"(?<![a-z0-9]){re.escape(c)}(?![a-z0-9])", folded) for c in candidates)


def _unknown_capitalised(
    text: str, known: set[str], shaped: set[str], source: str, organisations: str
) -> set[str]:
    """Capitalised words in the middle of a sentence that no list, cited item or organisation
    explains."""
    nfkc = unicodedata.normalize("NFKC", text)
    stop = english_stopwords()
    explained = normalize_for_match(f"{source} {organisations}")
    spellings = {sp for name in known for sp in spellings_of(name)}
    known_words = {
        w for name in (*spellings, *shaped) for w in re.findall(r"[a-z0-9]+", name.casefold())
    }
    unknown = set()
    for match in _CAPITALISED.finditer(nfkc):
        word = match.group(0)
        lowered = word.casefold()
        if (
            lowered in stop
            or lowered in _MONTHS_DAYS
            or lowered in _PLACES
            or lowered in known_words
            or _SENTENCE_START.search(nfkc[max(0, match.start() - 8) : match.start()])
            or re.search(rf"(?<![a-z0-9]){re.escape(lowered)}(?![a-z0-9])", explained)
        ):
            continue
        unknown.add(word)
    return unknown


def tech_grounded(draft: ResumeDraft, items: SourceItems, context: Context) -> list[Finding]:
    findings = []
    for index, bullet in enumerate(draft.bullets):
        cited = cited_items(bullet.source_item_ids, items)
        source = " ".join(part for item in cited for part in (item.text, *item.tags))
        organisations = " ".join(item.org for item in cited if item.org)
        grounded = technologies_in(f"{source} {organisations}", lenient=True)
        named = technologies_in(bullet.text)
        ungrounded = sorted(named - grounded)
        explained = {sp.casefold() for name in named for sp in spellings_of(name)}
        shaped = sorted(
            token
            for token in shaped_like_technologies(bullet.text)
            if token.casefold() not in explained
            and not _in_source(token, f"{source} {organisations}")
        )
        if ungrounded or shaped:
            names = [*ungrounded, *[t for t in shaped if t not in ungrounded]]
            shown_names = ", ".join(shown(n) if n in shaped else n for n in names)
            findings.append(
                Finding(
                    NAME,
                    index,
                    "block",
                    f"the bullet names {shown_names}, which the cited "
                    "items mention in neither tags nor text",
                )
            )
        unknown = sorted(
            _unknown_capitalised(bullet.text, named, set(shaped), source, organisations)
            - set(shaped)
        )
        if unknown:
            findings.append(
                Finding(
                    NAME,
                    index,
                    "warn",
                    f"the bullet has {', '.join(shown(u) for u in unknown)}, which the cited items "
                    "do not mention: check that it is not a technology the resume cannot claim",
                )
            )
    return findings


def spellings_of(name: str) -> tuple[str, ...]:
    for term in (*tech_terms(), *tech_catalog()):
        if term.name == name:
            return term.spellings
    return (name,)
