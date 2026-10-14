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


def _clean(tokens: list[str]) -> list[str]:
    """Drop blanks, punctuation and English stop words; map unsafe spellings to aliases."""
    safe = _safe_spellings()
    stop = english_stopwords()
    cleaned = []
    for token in tokens:
        token = token.strip()
        if token and _WORDLIKE.search(token) and token not in stop:
            cleaned.append(safe.get(token, token))
    return cleaned


def _normalize(text: str) -> str:
    """NFKC then lowercase: full-width input from Taiwanese IMEs ("Ｃ＃", "ｃ＋＋",
    "ＦａｓｔＡＰＩ") becomes the ASCII spelling the lexicon and PostgreSQL expect."""
    return unicodedata.normalize("NFKC", text).lower()


def tokenize(text: str) -> list[str]:
    """Query tokens: lowercased, precise segmentation, punctuation dropped, PostgreSQL-unsafe
    technical spellings replaced by their plain alias."""
    return _clean(_tokenizer().lcut(_normalize(text), HMM=True))


def index_tokens(text: str) -> list[str]:
    """Index tokens: like tokenize() but compound words also yield their parts, so a query
    for "佇列" finds text that says "非同步佇列"."""
    return _clean(_tokenizer().lcut_for_search(_normalize(text), HMM=True))


def search_text(*parts: str | None) -> str:
    """Space-separated index tokens of all non-empty parts, stored in ``search_text``."""
    return " ".join(token for part in parts if part for token in index_tokens(part))
