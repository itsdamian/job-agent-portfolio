"""Light English plural reduction for search tokens (Task 11b).

PostgreSQL's ``simple`` configuration does no stemming, so "engineers" never matched
"engineer" and "queues" never matched "queue". Index and query tokens both pass through
``reduce_plural``, which keeps the stored form readable: it only strips plural endings
(queries -> query, batches -> batch, queues -> queue) and leaves -ing/-ed alone.

Technical terms are never touched: a token in the lexicon (kubernetes, redis, postgres,
aws, node ...) is returned as is, and the plural of one ("nodes", "pods") reduces to the
lexicon spelling. Words that merely end in s (analysis, status, css, ios) are protected.
"""

import re
from functools import cache

from jobagent.core.lexicon.terms import tech_terms

_WORD = re.compile(r"[a-z]{4,}")
_MIN_SINGULAR = 3

# Endings that are almost never plurals: -ss (class, css) and -us (status, focus; "menus"
# is lost on purpose). Other endings need the explicit list below.
_NOT_PLURAL_ENDINGS = ("ss", "us")
# Words ending in s/is/os/as that are not plurals, or whose reduction would collide with
# another word ("news" -> "new", "lens" -> "len").
_NOT_PLURAL = frozenset(
    """
    analysis basis axis thesis emphasis diagnosis hypothesis synopsis crisis oasis synthesis
    genesis paralysis tennis chassis iris
    ios macos tvos watchos ipados chaos cosmos kudos pathos ethos
    canvas bias atlas alias christmas
    news lens always perhaps series species
    """.split()
)
# Endings where "es" is the plural (batches, wishes, indexes, classes); anywhere else only
# the "s" goes, because the "e" belongs to the stem (database, case, service).
_ES_AFTER = ("ches", "shes", "xes", "sses")
_ES_STEMS = {"caches": "cache"}  # the one common -ches word whose stem ends in e
_IRREGULAR = {"cookies": "cookie", "movies": "movie", "zombies": "zombie"}


@cache
def _lexicon_words() -> frozenset[str]:
    return frozenset(
        s.lower() for term in tech_terms() for s in term.spellings if s.isascii() and s.isalpha()
    )


def _singular(word: str) -> str:
    if word in _NOT_PLURAL or word.endswith(_NOT_PLURAL_ENDINGS) or not word.endswith("s"):
        return word
    if word in _IRREGULAR:
        return _IRREGULAR[word]
    if word in _ES_STEMS:
        return _ES_STEMS[word]
    if word.endswith("ies") and len(word) >= 5:
        return word[:-3] + "y"
    if word.endswith(_ES_AFTER):
        return word[:-2]
    return word[:-1]


def reduce_plural(token: str) -> str:
    """``token`` (already lowercase) reduced to its singular; anything that is not a plain
    word of four or more letters, and every lexicon term, comes back unchanged."""
    if not _WORD.fullmatch(token) or token in _lexicon_words():
        return token
    singular = _singular(token)
    if len(singular) < _MIN_SINGULAR:
        return token
    return singular
