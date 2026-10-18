"""Place names in Taiwan job postings: 台 and 臺, Chinese and English, one spelling.

A preference of "台北" must match "臺北市", "Taipei" and "Taipei City, Taiwan"; a preference of
"Taipei" must match "台北市". Both sides are rewritten to the same code per city before they are
compared. "New Taipei" is a different city from Taipei and is matched first, so Taipei never
matches New Taipei (and the other way round).
"""

import re
import unicodedata
from functools import cache

# (code, aliases). Aliases are matched after 臺 -> 台; longer ones win over shorter ones.
CITIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("newtaipei", ("new taipei", "newtaipei", "新北")),
    ("taipei", ("taipei", "台北", "neihu", "內湖", "内湖", "nangang", "南港")),
    ("taoyuan", ("taoyuan", "桃園")),
    ("hsinchu", ("hsinchu", "zhubei", "新竹", "竹北")),
    ("taichung", ("taichung", "台中")),
    ("tainan", ("tainan", "台南")),
    ("kaohsiung", ("kaohsiung", "高雄")),
    ("keelung", ("keelung", "基隆")),
)


# Countries, and which country a city is in. A wanted "台灣" fits a posting in Kaohsiung; a wanted
# "Taipei" fits Taipei only (not every other Taiwanese city).
COUNTRIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("singapore", ("singapore", "新加坡", "星加坡")),
    ("taiwan", ("taiwan", "台灣", "台湾")),
    ("australia", ("australia", "澳洲", "澳大利亞", "澳大利亚")),
)
AUSTRALIAN_CITIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("sydney", ("sydney", "雪梨", "悉尼")),
    ("melbourne", ("melbourne", "墨爾本", "墨尔本")),
    ("brisbane", ("brisbane", "布里斯本")),
    ("perth", ("perth", "伯斯", "珀斯")),
    ("adelaide", ("adelaide", "阿得雷德")),
    ("canberra", ("canberra", "坎培拉")),
)
PARENT: dict[str, str] = {
    **{code: "taiwan" for code, _ in CITIES if code not in ("newtaipei",)},
    "newtaipei": "taiwan",
    **{code: "australia" for code, _ in AUSTRALIAN_CITIES},
}
_ALL: tuple[tuple[str, tuple[str, ...]], ...] = (*CITIES, *AUSTRALIAN_CITIES, *COUNTRIES)


@cache
def _pattern() -> tuple[re.Pattern[str], dict[str, str]]:
    code_of = {alias: code for code, aliases in _ALL for alias in aliases}
    ordered = sorted(code_of, key=len, reverse=True)  # "new taipei" before "taipei"
    parts = [
        rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])" if a.isascii() else re.escape(a)
        for a in ordered
    ]
    return re.compile("|".join(parts)), code_of


def canonical_place(text: str) -> str:
    """Lower-cased text with 臺 as 台 and every known Taiwanese city replaced by its code."""
    folded = unicodedata.normalize("NFKC", text).casefold().replace("臺", "台")
    pattern, code_of = _pattern()
    return pattern.sub(lambda m: f" {code_of[m.group(0)]} ", folded)


def place_codes(text: str) -> tuple[frozenset[str], frozenset[str]]:
    """(the cities and countries the text names, those plus the countries of the cities). A
    wanted place is compared by the first with the second of the posting."""
    folded = unicodedata.normalize("NFKC", text).casefold().replace("臺", "台")
    pattern, code_of = _pattern()
    named = frozenset(code_of[m.group(0)] for m in pattern.finditer(folded))
    return named, named | {PARENT[c] for c in named if c in PARENT}
