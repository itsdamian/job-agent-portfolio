import pytest

from jobagent.core.rrf import Fused, rrf


def test_scores_are_sum_of_reciprocal_ranks():
    result = rrf({"lexical": ["a", "b"], "vector": ["b", "c"]}, k=10)

    by_id = {f.id: f for f in result}
    assert by_id["b"].score == pytest.approx(1 / 62 + 1 / 61)
    assert by_id["a"].score == pytest.approx(1 / 61)
    assert by_id["c"].score == pytest.approx(1 / 62)
    assert [f.id for f in result] == ["b", "a", "c"]


def test_ranks_per_route_are_reported():
    result = rrf({"lexical": ["a", "b"], "vector": ["b"]}, k=10)

    assert result[0] == Fused("b", pytest.approx(1 / 62 + 1 / 61), {"lexical": 2, "vector": 1})
    assert result[1].ranks == {"lexical": 1}


def test_item_in_only_one_route_is_kept():
    result = rrf({"lexical": [], "vector": ["x", "y"]}, k=10)

    assert [(f.id, f.ranks) for f in result] == [("x", {"vector": 1}), ("y", {"vector": 2})]


def test_tie_is_broken_by_best_rank_then_id():
    # a: lexical 1 + vector 3; b: lexical 3 + vector 1 -> same score and same best rank.
    # c and d only appear once each at rank 2 -> same score; ordered by id.
    result = rrf({"lexical": ["a", "c", "b"], "vector": ["b", "d", "a"]}, k=10)

    assert result[0].score == pytest.approx(result[1].score)
    assert [f.id for f in result] == ["a", "b", "c", "d"]


def test_tie_prefers_the_better_single_rank():
    # e: ranks 2 and 2; f: ranks 1 and 3 -> 2/62 vs 1/61+1/63; not equal, so check order
    # follows score, and only exact ties fall back to best rank.
    result = rrf({"lexical": ["f", "e"], "vector": ["x", "e", "f"]}, k=10)
    scores = {f.id: f.score for f in result}

    assert scores["e"] == pytest.approx(2 / 62)
    assert scores["f"] == pytest.approx(1 / 61 + 1 / 63)
    assert [f.id for f in result][:2] == sorted(["e", "f"], key=lambda i: -scores[i])


def test_k_larger_than_results_returns_all():
    result = rrf({"lexical": ["a"], "vector": ["b"]}, k=50)

    assert {f.id for f in result} == {"a", "b"}


def test_k_truncates():
    result = rrf({"lexical": ["a", "b", "c", "d"]}, k=2)

    assert [f.id for f in result] == ["a", "b"]


def test_duplicate_within_a_route_counts_once_at_best_position():
    result = rrf({"lexical": ["a", "b", "a"]}, k=10)

    assert result[0] == Fused("a", pytest.approx(1 / 61), {"lexical": 1})


def test_empty_rankings():
    assert rrf({}, k=5) == []
    assert rrf({"lexical": [], "vector": []}, k=5) == []


def test_custom_constant():
    assert rrf({"lexical": ["a"]}, k=1, c=0)[0].score == pytest.approx(1.0)


@pytest.mark.parametrize(("k", "c"), [(0, 60), (-1, 60), (1, -1)])
def test_invalid_arguments(k, c):
    with pytest.raises(ValueError):
        rrf({"lexical": ["a"]}, k=k, c=c)
