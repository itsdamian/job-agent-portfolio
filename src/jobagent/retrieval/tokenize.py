"""Tokenizing mixed Chinese/English text for PostgreSQL full-text search (plan D3).

PostgreSQL's parser does not segment Chinese, so text is cut with jieba first and stored
space-separated in ``search_text``; ``to_tsvector('simple', search_text)`` then indexes the
tokens. Queries must go through the same functions.

jieba runs on its "big" dictionary (packaged, SHA-256 pinned), which covers Traditional
Chinese far better than the default Simplified one, plus the technical-term lexicon.
"""

import hashlib
import logging
import re
import unicodedata
from functools import cache
from importlib.resources import as_file, files

import jieba

from jobagent.core.lexicon.terms import english_stopwords, tech_terms
from jobagent.retrieval.stem import reduce_plural

DICTIONARY = "jieba_dict.txt.big"
DICTIONARY_SHA256 = "b16011275c42955ccd81fc1adecc93a59dbb7926af69d93fc95d4943d40f6aad"

# jieba keeps runs of these characters together and consults its dictionary inside them;
# terms containing anything else (spaces, '/') cannot be kept whole and are skipped.
_JIEBA_BLOCK = re.compile(r"[一-鿕a-z0-9+#&._%\-]+")
# Plain ASCII words already stay whole. Adding them to the dictionary would make jieba split
# ordinary words around them ("analysts" -> "analys" + "ts"), so they are left out.
_PLAIN_ASCII = re.compile(r"[a-z0-9]+")
# Characters that PostgreSQL's parser treats as word breaks inside a token ("c#" -> "c").
_PG_UNSAFE = re.compile(r"[#+./&%]")
# Tokens that are only punctuation or symbols carry no meaning for search.
_WORDLIKE = re.compile(r"[\w+#]", re.UNICODE)


class DictionaryError(RuntimeError):
    """The packaged jieba dictionary is missing or does not match its pinned hash."""


@cache
def _safe_spellings() -> dict[str, str]:
    """Lexicon spellings PostgreSQL would split, mapped to the term's plain ASCII alias.

    "c#" -> "csharp", "c++" -> "cpp", "node.js" -> "nodejs", so C# no longer matches C++.
    """
    mapping: dict[str, str] = {}
    for term in tech_terms():
        plain = next((s.lower() for s in term.spellings if _PLAIN_ASCII.fullmatch(s.lower())), None)
        for spelling in term.spellings:
            word = spelling.lower()
            if _PG_UNSAFE.search(word):
                if plain is None:
                    raise ValueError(f"tech term {term.name!r} needs a plain [a-z0-9] alias")
                mapping[word] = plain
    return mapping


@cache
def _tokenizer() -> jieba.Tokenizer:
    jieba.setLogLevel(logging.WARNING)
    resource = files("jobagent.retrieval.resources").joinpath(DICTIONARY)
    try:
        digest = hashlib.sha256(resource.read_bytes()).hexdigest()
    except OSError as exc:
        raise DictionaryError(f"cannot read the jieba dictionary {DICTIONARY}") from exc
    if digest != DICTIONARY_SHA256:
        raise DictionaryError(f"{DICTIONARY} does not match its pinned SHA-256")
    with as_file(resource) as path:
        tokenizer = jieba.Tokenizer(dictionary=str(path))
        tokenizer.initialize()
    for term in tech_terms():
        for spelling in term.spellings:
            word = spelling.lower()
            if _JIEBA_BLOCK.fullmatch(word) and not _PLAIN_ASCII.fullmatch(word):
                tokenizer.add_word(word, freq=1_000_000)
    return tokenizer


# "IT" (information technology) is also the stop word "it"; only the upper-case spelling is
# kept, so "It works" is still dropped but "IT support" is searchable.
_UPPERCASE_IT = "IT"


def _clean(pairs: list[tuple[str, str]]) -> list[str]:
    """Drop blanks, punctuation and English stop words; map unsafe spellings to aliases;
    reduce English plurals. Each pair is (lowercase token, the token as written)."""
    safe = _safe_spellings()
    stop = english_stopwords()
    cleaned = []
    for token, written in pairs:
        token = token.strip()
        if not token or not _WORDLIKE.search(token):
            continue
        if token in stop and not (token == "it" and written == _UPPERCASE_IT):
            continue
        cleaned.append(reduce_plural(safe.get(token, token)))
    return cleaned


def _normalize(text: str) -> str:
    """NFKC: full-width input from Taiwanese IMEs ("Ｃ＃", "ｃ＋＋", "ＦａｓｔＡＰＩ") becomes
    the ASCII spelling the lexicon and PostgreSQL expect."""
    return unicodedata.normalize("NFKC", text)


def _lower(text: str) -> str:
    # Same length as the input (str.lower() can change it, e.g. "İ"), so jieba's offsets
    # still point into the original spelling.
    return "".join(c.lower() if len(c.lower()) == 1 else c for c in text)


def _segment(text: str, mode: str) -> list[tuple[str, str]]:
    normalized = _normalize(text)
    return [
        (word, normalized[start:end])
        for word, start, end in _tokenizer().tokenize(_lower(normalized), mode=mode, HMM=True)
    ]


def tokenize(text: str) -> list[str]:
    """Query tokens: lowercased, precise segmentation, punctuation dropped, PostgreSQL-unsafe
    technical spellings replaced by their plain alias, English plurals reduced."""
    return _clean(_segment(text, "default"))


def index_tokens(text: str) -> list[str]:
    """Index tokens: like tokenize() but compound words also yield their parts, so a query
    for "佇列" finds text that says "非同步佇列"."""
    return _clean(_segment(text, "search"))


def search_text(*parts: str | None) -> str:
    """Space-separated index tokens of all non-empty parts, stored in ``search_text``."""
    return " ".join(token for part in parts if part for token in index_tokens(part))
