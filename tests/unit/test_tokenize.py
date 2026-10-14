import hashlib
import re
from importlib.resources import files

import pytest
from zh_tokenize_cases import CASES

from jobagent.core.lexicon.terms import TechTerm, tech_terms
from jobagent.retrieval import tokenize as tokenize_module
from jobagent.retrieval.tokenize import (
    DICTIONARY,
    DICTIONARY_SHA256,
    DictionaryError,
    _safe_spellings,
    index_tokens,
    search_text,
    tokenize,
)


@pytest.mark.parametrize(
    ("text", "whole"),
    [
        ("使用FastAPI與pgvector建立語意搜尋", ["fastapi", "pgvector"]),
        ("Built with FastAPI, pgvector and PostgreSQL.", ["fastapi", "pgvector", "postgresql"]),
        ("以 Celery 與 RabbitMQ 建立", ["celery", "rabbitmq"]),
        ("Node.js and C++ services", ["nodejs", "cpp"]),
        ("Models trained with scikit-learn", ["scikit-learn"]),
        ("k8s 與 OAuth2 與 p95", ["k8s", "oauth2", "p95"]),
    ],
)
def test_tech_terms_stay_whole(text, whole):
    tokens = tokenize(text)
    indexed = index_tokens(text)

    for term in whole:
        assert term in tokens, (term, tokens)
        assert term in indexed, (term, indexed)


@pytest.mark.parametrize(
    ("word", "token"),
    [
        ("analysts", "analyst"),
        ("contents", "content"),
        ("going", "going"),
        ("cargo", "cargo"),
        ("nodes", "node"),
    ],
)
def test_short_aliases_do_not_split_ordinary_words(word, token):
    # "ts", "go", "node" and "js" are aliases; they must not cut English words apart.
    assert tokenize(f"Used by 150 {word} daily") == ["used", "150", token, "daily"]


def test_chinese_is_segmented_and_compounds_index_their_parts():
    text = "建立非同步佇列處理運單"

    assert "非同步佇列" in tokenize(text)
    indexed = index_tokens(text)
    for token in ("非同步佇列", "非同步", "佇列", "運單"):
        assert token in indexed, indexed


def test_tokens_are_lowercase_and_punctuation_is_dropped():
    assert tokenize("Kafka, RabbitMQ; (Celery)!  —  「佇列」") == [
        "kafka",
        "rabbitmq",
        "celery",
        "佇列",
    ]


def test_tokenize_is_deterministic():
    text = "以 Celery 與 RabbitMQ 建立非同步佇列處理運單 PDF"

    assert tokenize(text) == tokenize(text)
    assert search_text(text) == search_text(text)


def test_search_text_joins_parts_and_skips_empty():
    # Hyphenated tags split like PostgreSQL's own parser would; queries tokenize the same way.
    assert search_text("Demo Freight Co.", None, "", "kafka async-queue") == (
        "demo freight co kafka async queue"
    )
    assert tokenize("async-queue") == ["async", "queue"]


def test_empty_text():
    assert tokenize("") == []
    assert search_text() == ""


def test_lexicon_loads_with_unique_names():
    terms = tech_terms()
    names = [t.name.lower() for t in terms]

    assert len(terms) > 30
    assert len(names) == len(set(names))
    assert all(isinstance(t, TechTerm) and t.name for t in terms)


def test_lexicon_spellings_include_aliases():
    kubernetes = next(t for t in tech_terms() if t.name == "Kubernetes")

    assert kubernetes.spellings == ("Kubernetes", "k8s")


# --- Task 10b: Traditional Chinese quality and PostgreSQL-safe spellings ---------------------

_SINGLE_CJK = re.compile(r"[\u4e00-\u9fff]")


def _hits(sentence: str, term: str) -> bool:
    tokens = tokenize(term)
    indexed = set(index_tokens(sentence))
    return (
        bool(tokens)
        and not any(_SINGLE_CJK.fullmatch(t) for t in tokens)
        and all(t in indexed for t in tokens)
    )


def test_traditional_chinese_hit_rate_meets_threshold():
    results = [(term, _hits(sentence, term)) for sentence, terms in CASES for term in terms]
    misses = [term for term, hit in results if not hit]

    assert len(results) == 28
    assert len(results) - len(misses) >= 26, misses


@pytest.mark.parametrize(
    "term", ["排程", "後端", "前端", "微服務", "訊息佇列", "權限", "驗證", "報表", "雲端"]
)
def test_core_traditional_terms_stay_whole(term):
    assert tokenize(f"負責{term}相關工作")[1] == term


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("C#", ["csharp"]),
        ("C++", ["cpp"]),
        ("C", ["c"]),
        (".NET", ["dotnet"]),
        ("ASP.NET Core", ["aspnet", "core"]),
        ("Node.js", ["nodejs"]),
        ("Next.js", ["nextjs"]),
    ],
)
def test_postgres_unsafe_spellings_become_plain_aliases(text, expected):
    assert tokenize(text) == expected
    assert search_text(text) == " ".join(expected)


def test_csharp_and_cpp_do_not_share_tokens():
    assert set(tokenize("C#")).isdisjoint(index_tokens("C++ and C services"))
    assert set(tokenize("C++")).isdisjoint(index_tokens("C# services"))


def test_every_unsafe_spelling_in_the_lexicon_has_a_plain_alias():
    mapping = _safe_spellings()

    assert mapping["c#"] == "csharp"
    assert all(re.fullmatch(r"[a-z0-9]+", alias) for alias in mapping.values())


def test_packaged_dictionary_matches_pinned_hash():
    data = files("jobagent.retrieval.resources").joinpath(DICTIONARY).read_bytes()

    assert hashlib.sha256(data).hexdigest() == DICTIONARY_SHA256
    assert len(data.splitlines()) > 500_000


def test_dictionary_hash_mismatch_is_refused(monkeypatch):
    monkeypatch.setattr(tokenize_module, "DICTIONARY_SHA256", "0" * 64)
    tokenize_module._tokenizer.cache_clear()
    try:
        with pytest.raises(DictionaryError, match="pinned SHA-256"):
            tokenize("排程")
    finally:
        monkeypatch.undo()
        tokenize_module._tokenizer.cache_clear()


def test_licence_ships_with_the_dictionary():
    licence = files("jobagent.retrieval.resources").joinpath("JIEBA_LICENSE.txt").read_text()

    assert "MIT License" in licence


# --- Task 10c: full-width input (Taiwanese IMEs) ---------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("C＃", ["csharp"]),
        ("Ｃ＃", ["csharp"]),
        ("Ｃ#", ["csharp"]),
        ("ｃ＋＋", ["cpp"]),
        ("Ｎｏｄｅ．ｊｓ", ["nodejs"]),
        ("ＦａｓｔＡＰＩ", ["fastapi"]),
        ("．ＮＥＴ", ["dotnet"]),
        ("處理１２０００筆", ["處理", "12000", "筆"]),
    ],
)
def test_full_width_input_is_normalized(text, expected):
    assert tokenize(text) == expected
    assert all(token in index_tokens(text) for token in expected)


def test_full_width_and_half_width_give_the_same_tokens():
    half = "以 Celery 與 C# 建立非同步佇列，處理 12000 筆"
    full = "以 Ｃｅｌｅｒｙ 與 Ｃ＃ 建立非同步佇列，處理 １２０００ 筆"

    assert tokenize(full) == tokenize(half)
    assert index_tokens(full) == index_tokens(half)
    assert search_text(full) == search_text(half)


# --- Task 11 review: English stop words ---------------------------------------------------------


@pytest.mark.parametrize("text", ["and", "with", "the", "And the with of to", "it is", "It is"])
def test_stop_words_only_give_no_tokens(text):
    assert tokenize(text) == []
    assert index_tokens(text) == []


def test_stop_words_are_removed_but_meaningful_words_kept():
    assert tokenize("Mentoring junior engineers and code review") == [
        "mentoring",
        "junior",
        "engineer",
        "code",
        "review",
    ]


def test_tech_terms_that_look_like_short_words_survive():
    assert tokenize("Go and C and R") == ["go", "c", "r"]


def test_chinese_function_words_are_not_filtered_yet():
    assert "與" in tokenize("Celery 與 RabbitMQ")


def test_stop_word_list_is_postgres_english():
    from jobagent.core.lexicon.terms import english_stopwords

    words = english_stopwords()
    assert len(words) == 127
    assert {"and", "with", "the", "of"} <= words
    assert "go" not in words and "kafka" not in words


# --- Task 11b: English plurals and "IT" ---------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "token"),
    [
        ("engineers", "engineer"),
        ("queues", "queue"),
        ("queries", "query"),
        ("policies", "policy"),
        ("batches", "batch"),
        ("indexes", "index"),
        ("classes", "class"),
        ("processes", "process"),
        ("databases", "database"),
        ("caches", "cache"),
        ("services", "service"),
        ("cookies", "cookie"),
        ("apis", "api"),
        ("nodes", "node"),
        ("Engineers", "engineer"),
        ("ENGINEERS", "engineer"),
    ],
)
def test_english_plurals_reduce_to_the_singular(text, token):
    assert tokenize(text) == [token]
    assert index_tokens(text) == [token]


@pytest.mark.parametrize(
    "word",
    [
        # lexicon terms
        "kubernetes",
        "redis",
        "postgres",
        "aws",
        "azure",
        "celery",
        "prometheus",
        "k8s",
        "docker",
        "kafka",
        # words that end in s without being plurals
        "css",
        "class",
        "process",
        "address",
        "status",
        "focus",
        "analysis",
        "basis",
        "ios",
        "macos",
        "news",
        "series",
        "canvas",
        "bus",
        "gas",
        # not plain words at all
        "k3s",
        "web3",
        "s3",
        "async-queue",
    ],
)
def test_technical_terms_and_non_plurals_are_not_reshaped(word):
    expected = tokenize(word)
    assert expected == (["async", "queue"] if word == "async-queue" else [word])
    assert index_tokens(word) == expected


def test_a_lexicon_plural_reduces_to_the_lexicon_spelling():
    assert tokenize("Kafka nodes and pods") == ["kafka", "node", "pod"]


def test_every_single_word_lexicon_spelling_survives_unchanged():
    from jobagent.core.lexicon.terms import tech_terms

    for term in tech_terms():
        for spelling in term.spellings:
            word = spelling.lower()
            if (
                word.isascii()
                and word.isalpha()
                and word not in tokenize_module.english_stopwords()
            ):
                assert tokenize(word) == [word], word


def test_plural_and_singular_give_the_same_tokens_on_both_ends():
    singular = "Mentored a junior engineer on the message queue and the database"
    plural = "Mentored junior engineers on the message queues and the databases"

    assert index_tokens(singular) == index_tokens(plural)
    assert tokenize(singular) == tokenize(plural)
    assert search_text(plural).split() == index_tokens(plural)
    # a query token is always an index token of the same text
    assert set(tokenize(plural)) <= set(index_tokens(plural))


def test_verb_endings_are_left_alone():
    assert tokenize("scheduling scheduled testing") == ["scheduling", "scheduled", "testing"]


def test_short_words_are_not_reduced():
    assert tokenize("gas bus yes ios") == ["gas", "bus", "yes", "ios"]


def test_uppercase_it_is_a_search_term_but_lowercase_it_is_not():
    assert tokenize("IT support") == ["it", "support"]
    assert index_tokens("Worked in IT support") == ["worked", "it", "support"]
    assert tokenize("it works") == ["work"]
    assert tokenize("It works") == ["work"]
    assert tokenize("iT works") == ["work"]


def test_uppercase_it_next_to_chinese_and_full_width_input():
    assert "it" in tokenize("我們做IT產業")
    assert tokenize("ＩＴ support") == ["it", "support"]  # NFKC makes it upper-case ASCII


def test_it_inside_a_longer_word_is_not_the_stop_word():
    assert tokenize("ITIL and IT") == ["itil", "it"]


def test_lowering_keeps_offsets_for_characters_that_change_length():
    # "İ".lower() is two characters; the original spelling must stay aligned with jieba.
    assert tokenize("İstanbul IT team") == tokenize("İstanbul IT team")
    assert "it" in tokenize("İstanbul IT team")


def test_segment_offsets_agree_with_the_plain_cut():
    for text in [
        "IT support and Kafka queues",
        "我們做IT產業 and 非同步佇列",
        "Built Ｃ＃ services",
    ]:
        words = [w for w, _ in tokenize_module._segment(text, "default")]
        normalized = tokenize_module._normalize(text).lower()
        assert words == tokenize_module._tokenizer().lcut(normalized, HMM=True)
        searched = [w for w, _ in tokenize_module._segment(text, "search")]
        assert searched == tokenize_module._tokenizer().lcut_for_search(normalized, HMM=True)
