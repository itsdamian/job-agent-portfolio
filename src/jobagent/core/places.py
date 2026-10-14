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


@cache
def _pattern() -> tuple[re.Pattern[str], dict[str, str]]:
    code_of = {alias: code for code, aliases in CITIES for alias in aliases}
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
