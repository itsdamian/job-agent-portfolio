"""Hand-computed cases for the ranking metrics."""

import math

import pytest

from jobagent.core import metrics

REL = {"a": 2, "b": 1, "c": 0}


def test_recall_counts_relevant_items_in_the_top_k():
    assert metrics.recall_at_k(["a", "x", "b"], REL, 1) == 0.5
    assert metrics.recall_at_k(["a", "x", "b"], REL, 3) == 1.0
    assert metrics.recall_at_k([], REL, 5) == 0.0
    assert metrics.recall_at_k(["c"], REL, 5) == 0.0  # grade 0 is not relevant


def test_reciprocal_rank_of_the_first_relevant_item():
    assert metrics.reciprocal_rank(["x", "c", "b", "a"], REL) == pytest.approx(1 / 3)
    assert metrics.reciprocal_rank(["x"], REL) == 0.0


def test_ndcg_uses_graded_gains():
    # ideal: a (gain 3) then b (gain 1); got b first then a
    ideal = 3 / math.log2(2) + 1 / math.log2(3)
    got = 1 / math.log2(2) + 3 / math.log2(3)
    assert metrics.ndcg_at_k(["b", "a"], REL, 10) == pytest.approx(got / ideal)
    assert metrics.ndcg_at_k(["a", "b"], REL, 10) == 1.0
    assert metrics.ndcg_at_k([], REL, 10) == 0.0


@pytest.mark.parametrize("relevant", [{}, {"a": 0}])
def test_a_query_without_an_answer_has_no_ranking_score(relevant):
    assert metrics.recall_at_k(["a"], relevant, 5) is None
    assert metrics.reciprocal_rank(["a"], relevant) is None
    assert metrics.ndcg_at_k(["a"], relevant, 5) is None


def test_all_relevant_and_the_helpers():
    assert metrics.recall_at_k(["a", "b"], {"a": 1, "b": 1}, 10) == 1.0
    assert metrics.mean([1.0, None, 0.0]) == 0.5
    assert metrics.mean([None]) is None
    assert metrics.percentile([5, 1, 3, 2, 4], 50) == 3
    assert metrics.percentile([5, 1, 3, 2, 4], 95) == 5
    assert metrics.percentile([], 95) is None
