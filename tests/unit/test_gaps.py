"""Gap aggregation on known data (P8-2)."""

from jobagent.services.gaps import GapRow, aggregate


def row(posting, requirement, verdict, *, category="language", type_="hard"):
    return GapRow(posting, requirement, category, type_, verdict)


ROWS = [
    row(1, "Kubernetes", "gap"),
    row(1, "Python", "met"),
    row(1, "Rust", "gap", type_="preferred", category="language"),
    row(2, "kubernetes ", "gap", category="platform"),  # same requirement, other spelling
    row(2, "Python", "partial"),
    row(3, "Kubernetes", "gap", type_="preferred"),
    row(3, "Eligible to work in Taiwan", "gap", category="visa"),  # never scored
    row(3, "Taipei or remote", "gap", category="location"),
    row(3, "Go", "gap", type_="hard"),
]


def test_counts_by_verdict_leave_out_location_and_visa():
    report = aggregate(ROWS)
    assert report.verdicts == {"met": 1, "partial": 1, "gap": 5}
    assert report.assessed_postings == 3


def test_the_requirement_missed_by_most_postings_is_first_with_its_hard_count():
    top = aggregate(ROWS).top_gaps
    assert top[0].requirement == "Kubernetes" and top[0].postings == 3 and top[0].hard == 2
    assert [t.requirement for t in top[1:]] == ["Go", "Rust"]  # ties: hard first, then A to Z


def test_by_category_counts_each_verdict():
    by = aggregate(ROWS).by_category
    assert by["language"] == {"met": 1, "partial": 1, "gap": 4}
    assert by["platform"] == {"met": 0, "partial": 0, "gap": 1}
    assert "visa" not in by and "location" not in by


def test_the_limit_cuts_the_list_and_an_empty_input_is_an_empty_report():
    assert len(aggregate(ROWS, limit=1).top_gaps) == 1
    empty = aggregate([])
    assert empty.assessed_postings == 0 and empty.top_gaps == [] and empty.by_category == {}
    assert empty.verdicts == {"met": 0, "partial": 0, "gap": 0}
