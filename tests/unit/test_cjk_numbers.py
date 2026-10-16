"""Chinese numerals in running text."""

import pytest

from jobagent.core.validators.numbers import cjk_numbers, cjk_value


@pytest.mark.parametrize(
    ("numeral", "value"),
    [
        ("一", 1), ("三", 3), ("兩", 2), ("九", 9), ("十", 10), ("十二", 12), ("二十", 20),
        ("二十五", 25), ("九十九", 99), ("百", 100), ("兩百", 200), ("一百零五", 105),
        ("三百五十", 350), ("一千", 1000), ("五千", 5000), ("一萬", 10000), ("三萬五千", 35000),
        ("十萬", 100000), ("兩億", 200000000), ("二零二四", 2024), ("零", 0),
    ],
)  # fmt: skip
def test_values(numeral, value):
    assert cjk_value(numeral) == value


def test_an_empty_numeral_has_no_value():
    assert cjk_value("") is None


@pytest.mark.parametrize(
    ("text", "written", "value"),
    [
        ("累積三年後端經驗", "三", 3),
        ("負責十二個月的專案", "十二", 12),
        ("帶領兩百人", "兩百", 200),
        ("服務三萬用戶", "三萬", 30000),
        ("提升百分之三十", "百分之三十", 30),
        ("縮短為一半時間，約三成", "三", 3),
        ("效能提高三倍", "三", 3),
        ("維運二十四小時服務", "二十四", 24),
        ("管理五個團隊", "五", 5),
        ("一年內完成", "一", 1),
        ("處理五千筆資料", "五千", 5000),
        ("縮短三十%", "三十", 30),
    ],
)
def test_quantities_are_found(text, written, value):
    found = cjk_numbers(text)

    assert any(w == written and float(value) in values for w, values in found)


@pytest.mark.parametrize(
    "text",
    [
        "十分重視品質",  # very
        "統一管理",
        "唯一的負責人",
        "一起合作",
        "一個系統",  # an article, not a count
        "一次性匯入",
        "萬一失敗",
        "第三方整合",
        "第三名",
        "三月上線",
        "二零二四年導入",  # a calendar year
        "",
    ],
)
def test_idioms_ordinals_and_years_are_not_quantities(text):
    assert cjk_numbers(text) == []
