"""Chinese numerals in running text: 三年, 十二個月, 兩百人, 三萬用戶, 百分之三十.

Only a numeral that is clearly a quantity counts: it must stand before a counting word
(年, 個月, 人, 倍 ...) or contain a magnitude (百 千 萬 億) after a digit. Idioms such as 十分,
統一, 唯一, 萬一 and ordinals (第三) are left alone."""

import re

_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "兩": 2, "三": 3, "四": 4, "五": 5, "六": 6,
           "七": 7, "八": 8, "九": 9}  # fmt: skip
_SMALL = {"十": 10, "百": 100, "千": 1000}
_BIG = {"萬": 10_000, "億": 100_000_000}
_NUMERAL = "".join([*_DIGITS, *_SMALL, *_BIG])
# Counting words that make a numeral a quantity. 分 (十分) and 月 (三月) are left out on
# purpose; 一 alone (a / one) only counts before the long units below.
_MEASURES = (
    "年|個月|個|位|人|倍|次|項|天|週|周|小時|分鐘|秒|成|筆|台|套|名|間|家|場|層|種|條|件|組|款|%"
)
_LONG_UNITS = re.compile(r"年|個月|倍|天|週|周|小時|分鐘|秒|成")
_RUN = re.compile(rf"(?<![第{_NUMERAL}])([{_NUMERAL}]+)(?=(?P<measure>{_MEASURES})|(?!{_NUMERAL}))")
_PERCENT = re.compile(rf"百分之([{_NUMERAL}]+)")


def cjk_value(numeral: str) -> int | None:
    """二十五 -> 25, 一百零五 -> 105, 三萬五千 -> 35000, 二零二四 -> 2024 (digits only: positional).
    None for an empty or malformed numeral."""
    if not numeral:
        return None
    if all(c in _DIGITS for c in numeral):
        if len(numeral) == 1:
            return _DIGITS[numeral]
        return int("".join(str(_DIGITS[c]) for c in numeral))
    total = section = digit = 0
    for char in numeral:
        if char in _DIGITS:
            digit = _DIGITS[char]
        elif char in _SMALL:
            section += (digit or 1) * _SMALL[char]
            digit = 0
        else:  # 萬 / 億
            section += digit
            total += (section or 1) * _BIG[char]
            section = digit = 0
    return total + section + digit


_MEASURE_CLASS = {
    "年": "years", "個月": "years", "倍": "multiple", "人": "people", "位": "people",
    "名": "people", "成": "percent", "%": "percent", "天": "time", "週": "time", "周": "time",
    "小時": "time", "分鐘": "time", "秒": "time",
}  # fmt: skip
_FRACTION = re.compile(rf"([{_NUMERAL}]+)分之([{_NUMERAL}]+)")


def cjk_quantities(text: str) -> list[tuple[str, list[float], str]]:
    """Quantities written in Chinese numerals as (as written, candidate values, unit class).

    The class is "percent", "time", "multiple", "years", "people" or "count". 三成 is 3 tenths:
    30 percent (and 3); 十分之三 is 30 percent (and 0.3); 百分之三十 is 30 percent.
    ``text`` should already be NFKC-normalised."""
    found: list[tuple[str, list[float], str]] = []
    taken: list[tuple[int, int]] = []
    for match in _PERCENT.finditer(text):
        value = cjk_value(match.group(1))
        if value is not None:
            found.append((match.group(0), [float(value)], "percent"))
            taken.append(match.span())
    for match in _FRACTION.finditer(text):
        denominator, numerator = cjk_value(match.group(1)), cjk_value(match.group(2))
        if denominator and numerator is not None:
            ratio = numerator / denominator
            found.append((match.group(0), [ratio * 100, ratio], "percent"))
            taken.append(match.span())
    for match in _RUN.finditer(text):
        if any(start <= match.start() < end for start, end in taken):
            continue
        numeral = match.group(1)
        measure = match.group("measure")
        has_magnitude = any(c in _SMALL or c in _BIG for c in numeral)
        starts_with_digit = numeral[0] in _DIGITS and numeral[0] not in "零〇"
        if measure is None and not (has_magnitude and starts_with_digit and len(numeral) > 1):
            continue
        if numeral == "一" and not (measure and _LONG_UNITS.fullmatch(measure)):
            continue  # "一個系統", "一次性": an article, not a count
        value = cjk_value(numeral)
        if value is None:
            continue
        if measure == "年" and len(numeral) == 4 and all(c in _DIGITS for c in numeral):
            continue  # 二零二四年: a calendar year
        unit_class = _MEASURE_CLASS.get(measure or "", "count")
        candidates = [float(value)] + ([float(value * 10)] if measure == "成" else [])
        found.append((numeral, candidates, unit_class))
    return found


def cjk_numbers(text: str) -> list[tuple[str, list[float]]]:
    """Quantities written in Chinese numerals, as (as written, candidate values)."""
    return [(written, values) for written, values, _ in cjk_quantities(text)]
