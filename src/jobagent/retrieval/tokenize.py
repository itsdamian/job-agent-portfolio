"""Tokenizing mixed Chinese/English text for PostgreSQL full-text search (plan D3).

PostgreSQL's parser does not segment Chinese, so text is cut with jieba first and stored
space-separated in ``search_text``; ``to_tsvector('simple', search_text)`` then indexes the
tokens. Queries must go through the same function.
"""

import logging
import re
from functools import cache

import jieba

from jobagent.core.lexicon.terms import tech_terms

# jieba keeps runs of these characters together and consults its dictionary inside them;
# terms containing anything else (spaces, '/') cannot be kept whole and are skipped.
_JIEBA_BLOCK = re.compile(r"[一-鿕a-z0-9+#&._%\-]+")
# Plain ASCII words already stay whole. Adding them to the dictionary would make jieba split
# ordinary words around them ("analysts" -> "analys" + "ts"), so they are left out.
_PLAIN_ASCII = re.compile(r"[a-z0-9]+")
# Tokens that are only punctuation or symbols carry no meaning for search.
_WORDLIKE = re.compile(r"[\w+#]", re.UNICODE)


@cache
def _tokenizer() -> jieba.Tokenizer:
    jieba.setLogLevel(logging.WARNING)
    tokenizer = jieba.Tokenizer()
    for term in tech_terms():
        for spelling in term.spellings:
            word = spelling.lower()
            if _JIEBA_BLOCK.fullmatch(word) and not _PLAIN_ASCII.fullmatch(word):
                tokenizer.add_word(word, freq=1_000_000)
    return tokenizer


def _clean(tokens: list[str]) -> list[str]:
    return [t for t in (token.strip() for token in tokens) if t and _WORDLIKE.search(t)]


def tokenize(text: str) -> list[str]:
    """Query tokens: lowercased, precise segmentation, punctuation dropped."""
    return _clean(_tokenizer().lcut(text.lower(), HMM=True))


def index_tokens(text: str) -> list[str]:
    """Index tokens: like tokenize() but compound words also yield their parts, so a query
    for "佇列" finds text that says "非同步佇列"."""
    return _clean(_tokenizer().lcut_for_search(text.lower(), HMM=True))


def search_text(*parts: str | None) -> str:
    """Space-separated index tokens of all non-empty parts, stored in ``search_text``."""
    return " ".join(token for part in parts if part for token in index_tokens(part))
