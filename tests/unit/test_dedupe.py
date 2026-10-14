import pytest

from jobagent.core.dedupe import dedupe_key, normalize_company, normalize_title


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # English legal forms and punctuation
        ("Acme", "acme"),
        ("Acme Inc.", "acme"),
        ("Acme, Inc", "acme"),
        ("ACME INC", "acme"),
        ("Acme Incorporated", "acme"),
        ("Acme Corp.", "acme"),
        ("Acme Corporation", "acme"),
        ("Acme Co., Ltd.", "acme"),
        ("Acme Co Ltd", "acme"),
        ("Acme Limited", "acme"),
        ("Acme LLC", "acme"),
        ("Acme GmbH", "acme"),
        ("The Acme Company", "acme"),
        ("  Acme   Inc.  ", "acme"),
        ("Acme\tInc.\n", "acme"),
        # local branches
        ("Acme Taiwan", "acme"),
        ("Acme Taiwan Ltd.", "acme"),
        ("Acme Inc. Taiwan Branch", "acme"),
        ("Acme (Taiwan) Co., Ltd.", "acme"),
        # full-width and mixed width
        ("ＡＣＭＥ　ＩＮＣ．", "acme"),
        ("Ａｃｍｅ Ｃｏ．，Ｌｔｄ．", "acme"),
        # Chinese names
        ("艾克米股份有限公司", "艾克米"),
        ("艾克米有限公司", "艾克米"),
        ("艾克米公司", "艾克米"),
        ("艾克米台灣股份有限公司", "艾克米"),
        ("艾克米(台灣)股份有限公司", "艾克米"),
        ("艾克米（台灣）股份有限公司", "艾克米"),
        ("台灣艾克米股份有限公司", "艾克米"),
        ("臺灣艾克米有限公司", "艾克米"),
        ("艾克米台灣分公司", "艾克米"),
        ("艾克米 股份有限公司", "艾克米"),
        ("艾克米　股份有限公司", "艾克米"),
        ("艾克米", "艾克米"),
        # mixed
        ("Acme 艾克米 股份有限公司", "acme 艾克米"),
        # words that merely contain a legal word are kept whole
        ("Incubator Labs", "incubator labs"),
        ("Company Kitchen", "company kitchen"),
        ("Corporate Travel", "corporate travel"),
        ("Cosmos", "cosmos"),
        ("Taiwan Semiconductor Manufacturing Co., Ltd.", "taiwan semiconductor manufacturing"),
        # a legal word in the middle is not removed
        ("Acme Ltd Labs", "acme ltd labs"),
        # nothing but legal words
        ("Inc.", ""),
        ("Co., Ltd.", ""),
        ("Taiwan", ""),
        ("股份有限公司", ""),
        ("有限公司", ""),
        ("台灣", ""),
        ("", ""),
        ("   ", ""),
        ("...", ""),
    ],
)
def test_normalize_company(raw, expected):
    assert normalize_company(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Senior Backend Engineer", "senior backend engineer"),
        ("SENIOR BACKEND ENGINEER", "senior backend engineer"),
        ("  Senior   Backend\tEngineer  ", "senior backend engineer"),
        ("Senior Backend Engineer.", "senior backend engineer"),
        ("Senior Backend Engineer,", "senior backend engineer"),
        ("Senior-Backend Engineer", "senior backend engineer"),
        ("Senior / Backend (Engineer)", "senior backend engineer"),
        ("ＳＥＮＩＯＲ　Ｂａｃｋｅｎｄ　Ｅｎｇｉｎｅｅｒ", "senior backend engineer"),
        ("Sr. Backend Engineer", "sr backend engineer"),
        ("Node.js Developer", "nodejs developer"),
        ("NodeJS Developer", "nodejs developer"),
        ("O'Reilly Engineer", "oreilly engineer"),
        ("C# Developer", "c# developer"),
        ("Ｃ＃ Developer", "c# developer"),
        ("C++ Developer", "c++ developer"),
        ("後端工程師", "後端工程師"),
        ("後端工程師（遠端）", "後端工程師 遠端"),
        ("後端工程師 - 遠端", "後端工程師 遠端"),
        ("Java | Backend", "java backend"),
        ("", ""),
        ("---", ""),
    ],
)
def test_normalize_title(raw, expected):
    assert normalize_title(raw) == expected


def test_same_opening_from_two_sources_gets_the_same_key():
    linkedin = dedupe_key("Acme Taiwan Co., Ltd.", "Senior Backend Engineer (Python)")
    indeed = dedupe_key("ACME", "senior backend engineer  python")

    assert linkedin == indeed == "acme|senior backend engineer python"


def test_full_width_and_half_width_give_the_same_key():
    assert dedupe_key("ＡＣＭＥ Ｉｎｃ．", "Ｂａｃｋｅｎｄ Ｅｎｇｉｎｅｅｒ") == dedupe_key(
        "Acme Inc.", "Backend Engineer"
    )


def test_chinese_company_forms_get_the_same_key():
    keys = {
        dedupe_key(name, "後端工程師")
        for name in ("艾克米股份有限公司", "艾克米有限公司", "艾克米台灣股份有限公司", "艾克米")
    }
    assert keys == {"艾克米|後端工程師"}


@pytest.mark.parametrize(
    ("a", "b"),
    [
        # different titles at the same company
        (("Acme", "Backend Engineer"), ("Acme", "Senior Backend Engineer")),
        (("Acme", "Backend Engineer"), ("Acme", "Frontend Engineer")),
        (("Acme", "Backend Engineer"), ("Acme", "Backend Engineering Manager")),
        (("Acme", "Data Engineer"), ("Acme", "Data Scientist")),
        (("Acme", "Java Developer"), ("Acme", "JavaScript Developer")),
        (("Acme", "C# Developer"), ("Acme", "C++ Developer")),
        (("Acme", "C# Developer"), ("Acme", "C Developer")),
        (("Acme", "Backend Engineer"), ("Acme", "Backend Engineer II")),
        (("Acme", "Backend Engineer"), ("Acme", "Backend Engineer (Remote)")),
        (("Acme", "後端工程師"), ("Acme", "資深後端工程師")),
        # abbreviations are not guessed
        (("Acme", "Sr. Backend Engineer"), ("Acme", "Senior Backend Engineer")),
        # different companies with the same title
        (("Acme", "Backend Engineer"), ("Acme Labs", "Backend Engineer")),
        (("Acme", "Backend Engineer"), ("Beta", "Backend Engineer")),
        (("Acme Taiwan", "Backend Engineer"), ("Acme Japan", "Backend Engineer")),
        (("艾克米股份有限公司", "後端工程師"), ("貝塔股份有限公司", "後端工程師")),
        (("Incubator Labs", "Engineer"), ("Labs", "Engineer")),
        # title and company are not interchangeable
        (("Backend", "Acme"), ("Acme", "Backend")),
    ],
)
def test_different_jobs_get_different_keys(a, b):
    key_a, key_b = dedupe_key(*a), dedupe_key(*b)

    assert key_a is not None and key_b is not None
    assert key_a != key_b


def test_key_separator_cannot_be_forged_by_the_text():
    # "|" is punctuation, so it never survives normalisation and cannot shift the boundary.
    assert dedupe_key("Acme|Backend", "Engineer") != dedupe_key("Acme", "Backend|Engineer")
    assert "|" not in normalize_company("a|b")
    assert "|" not in normalize_title("a|b")


@pytest.mark.parametrize(
    ("company", "title"),
    [
        ("", "Backend Engineer"),
        ("Acme", ""),
        ("   ", "Backend Engineer"),
        (None, "Backend Engineer"),
        ("Acme", None),
        (None, None),
        ("Inc.", "Backend Engineer"),
        ("股份有限公司", "後端工程師"),
        ("Acme", "..."),
    ],
)
def test_postings_without_a_usable_company_or_title_have_no_key(company, title):
    assert dedupe_key(company, title) is None


def test_two_unusable_postings_are_never_merged_by_key():
    # None means "do not merge"; callers must not treat None == None as a match.
    assert dedupe_key("", "") is None


@pytest.mark.parametrize("bad", [None, 3, b"x", ["a"]])
def test_normalizers_reject_non_strings(bad):
    with pytest.raises(TypeError):
        normalize_company(bad)
    with pytest.raises(TypeError):
        normalize_title(bad)


def test_normalization_is_idempotent():
    for raw in (
        "Acme Taiwan Co., Ltd.",
        "艾克米(台灣)股份有限公司",
        "The Acme Company",
        "Ｃ＃ Dev",
    ):
        once = normalize_company(raw)
        assert normalize_company(once) == once
        title_once = normalize_title(raw)
        assert normalize_title(title_once) == title_once


def test_core_dedupe_imports_only_the_standard_library():
    import ast
    from pathlib import Path

    from jobagent.core import dedupe

    tree = ast.parse(Path(dedupe.__file__).read_text(encoding="utf-8"))
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert imported == {"re", "unicodedata"}
