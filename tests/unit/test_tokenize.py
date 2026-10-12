import pytest

from jobagent.core.lexicon.terms import TechTerm, tech_terms
from jobagent.retrieval.tokenize import index_tokens, search_text, tokenize


@pytest.mark.parametrize(
    ("text", "whole"),
    [
        ("使用FastAPI與pgvector建立語意搜尋", ["fastapi", "pgvector"]),
        ("Built with FastAPI, pgvector and PostgreSQL.", ["fastapi", "pgvector", "postgresql"]),
        ("以 Celery 與 RabbitMQ 建立", ["celery", "rabbitmq"]),
        ("Node.js and C++ services", ["node.js", "c++"]),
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


@pytest.mark.parametrize("word", ["analysts", "contents", "going", "cargo", "nodes"])
def test_short_aliases_do_not_split_ordinary_words(word):
    # "ts", "go", "node" and "js" are aliases; they must not cut English words apart.
    assert tokenize(f"Used by 150 {word} daily") == ["used", "by", "150", word, "daily"]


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
