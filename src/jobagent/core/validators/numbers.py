"""Chinese numerals in running text: 三年, 十二個月, 兩百人, 三萬用戶, 百分之三十.

Only a numeral that is clearly a quantity counts: it must stand before a counting word
(年, 個月, 人, 倍 ...) or contain a magnitude (百 千 萬 億) after a digit. Idioms such as 十分,
統一, 唯一, 萬一 and ordinals (第三) are left alone."""

import re

from .units import Measure, money_after, rate_denominator

_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "兩": 2, "三": 3, "四": 4, "五": 5, "六": 6,
           "七": 7, "八": 8, "九": 9}  # fmt: skip
_SMALL = {"十": 10, "百": 100, "千": 1000}
_BIG = {"萬": 10_000, "億": 100_000_000}
_NUMERAL = "".join([*_DIGITS, *_SMALL, *_BIG])
# Counting words that make a numeral a quantity. 分 (十分) and 月 (三月) are left out on
# purpose; 一 alone (a / one) only counts before the long units below.
_MEASURES = (
    "年|個月|個|位|人|倍|次|項|天|週|周|小時|分鐘|秒|成|筆|台|套|名|間|家|場|層|種|條|件|組|款|"
    "元|塊|%"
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


_MEASURE = {
    "年": Measure("years"), "個月": Measure("time", 2_592_000.0), "倍": Measure("multiple"),
    "人": Measure("people"),
    "成": Measure("percent"), "%": Measure("percent"), "天": Measure("time", 86_400.0),
    "週": Measure("time", 604_800.0), "周": Measure("time", 604_800.0),
    "小時": Measure("time", 3_600.0), "分鐘": Measure("time", 60.0), "秒": Measure("time", 1.0),
    "元": Measure("money", currency="TWD"), "塊": Measure("money", currency="TWD"),
}  # fmt: skip
_ROLE = re.compile(
    r"(?:工程師|成員|開發者|開發人員|同事|員工|設計師|分析師|主管|經理|實習生|夥伴|組員)"
)
_FRACTION = re.compile(rf"([{_NUMERAL}]+)分之([{_NUMERAL}]+)")


def cjk_quantities(text: str) -> list[tuple[str, list[float], Measure]]:
    """Quantities written in Chinese numerals as (as written, candidate values, unit class).

    The class is "percent", "time", "multiple", "years", "people" or "count". 三成 is 3 tenths:
    30 percent (and 3); 十分之三 is 30 percent (and 0.3); 百分之三十 is 30 percent.
    ``text`` should already be NFKC-normalised."""
    found: list[tuple[str, list[float], Measure]] = []
    taken: list[tuple[int, int]] = []
    for match in _PERCENT.finditer(text):
        value = cjk_value(match.group(1))
        if value is not None:
            found.append((match.group(0), [float(value)], Measure("percent")))
            taken.append(match.span())
    for match in _FRACTION.finditer(text):
        if any(start <= match.start() < end for start, end in taken):
            continue  # 百分之三十 is a percent, not 30 hundredths
        denominator, numerator = cjk_value(match.group(1)), cjk_value(match.group(2))
        if denominator and numerator is not None:
            ratio = numerator / denominator
            found.append((match.group(0), [ratio * 100, ratio], Measure("percent")))
            taken.append(match.span())
    for match in _RUN.finditer(text):
        if any(start <= match.start() < end for start, end in taken):
            continue
        numeral = match.group(1)
        measure = match.group("measure")
        if text[: match.start()].rstrip()[-1:].isdigit():
            continue  # the magnitude of an Arabic number ("3 萬"), read with that number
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
        kind = _MEASURE.get(measure or "")
        if measure in ("位", "名") and _ROLE.match(text, match.end()):
            kind = Measure("people")  # 三位工程師; 三萬名客戶 counts customers
        if kind is None:
            currency = money_after(text, match.end())
            kind = Measure("money", currency=currency) if currency else Measure("count")
        rate = rate_denominator(text, match.start(), match.end())
        if rate is not None and kind.unit in ("count", "money"):
            kind = Measure(kind.unit, None, rate, kind.currency)
        candidates = [float(value)] + ([float(value * 10)] if measure == "成" else [])
        found.append((numeral, candidates, kind))
    return found


def cjk_numbers(text: str) -> list[tuple[str, list[float]]]:
    """Quantities written in Chinese numerals, as (as written, candidate values)."""
    return [(written, values) for written, values, _ in cjk_quantities(text)]
