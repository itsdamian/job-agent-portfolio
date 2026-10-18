from jobagent.retrieval.search import SearchHit
from jobagent.services.screening import _hit


def test_a_search_hit_keeps_its_similarity_and_kind_for_screening():
    found = SearchHit(
        id="gcp-cert",
        kind="certification",
        org=None,
        text="Certified",
        tags=("gcp",),
        status="done",
        visibility="public",
        score=0.03,
        lexical_rank=1,
        vector_rank=2,
        similarity=0.61,
    )

    hit = _hit(found)

    assert (hit.id, hit.score, hit.tags, hit.lexical_rank, hit.vector_rank) == (
        "gcp-cert",
        0.03,
        ("gcp",),
        1,
        2,
    )
    assert (hit.similarity, hit.kind) == (0.61, "certification")
