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
# Australian cities, states (full names; the abbreviations are in _STATE_ABBREVIATIONS) and
# well-known suburbs and regions. A suburb name that is also a place elsewhere (Richmond, Newtown,
# Southbank) is left out: "Richmond, VIC" is caught by the state.
AUSTRALIAN_PLACES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("sydney", ("sydney", "雪梨", "悉尼")),
    ("melbourne", ("melbourne", "墨爾本", "墨尔本")),
    ("brisbane", ("brisbane", "布里斯本")),
    ("perth", ("perth", "伯斯", "珀斯")),
    ("adelaide", ("adelaide", "阿得雷德")),
    ("canberra", ("canberra", "坎培拉")),
    ("hobart", ("hobart", "荷巴特")),
    ("darwin", ("darwin", "達爾文")),
    ("goldcoast", ("gold coast", "黃金海岸")),
    ("geelong", ("geelong",)),
    ("wollongong", ("wollongong",)),
    ("sunshinecoast", ("sunshine coast",)),
    ("cairns", ("cairns",)),
    ("townsville", ("townsville",)),
    # states and territories
    ("nsw", ("new south wales", "新南威爾斯", "新南威尔士")),
    ("vic", ("維多利亞州", "维多利亚州")),
    ("qld", ("queensland", "昆士蘭", "昆士兰")),
    ("wa", ("western australia",)),
    ("sa", ("south australia",)),
    ("tas", ("tasmania", "塔斯馬尼亞")),
    ("act", ("australian capital territory",)),
    ("nt", ("northern territory", "北領地")),
    # suburbs and regions
    (
        "melbourne_suburb",
        (
            "docklands",
            "st kilda",
            "south yarra",
            "box hill",
            "footscray",
            "cremorne",
            "collingwood",
            "abbotsford",
            "port melbourne",
        ),
    ),
    (
        "sydney_suburb",
        (
            "parramatta",
            "chatswood",
            "surry hills",
            "barangaroo",
            "pyrmont",
            "macquarie park",
            "north sydney",
            "ultimo",
            "bondi",
            "norwest",
            "sydney olympic park",
        ),
    ),
    (
        "brisbane_suburb",
        (
            "fortitude valley",
            "south brisbane",
            "spring hill",
            "toowong",
            "indooroopilly",
            "eight mile plains",
        ),
    ),
    ("perth_suburb", ("subiaco", "fremantle", "joondalup", "northbridge", "leederville")),
)
# Singapore's towns and districts: "Jurong East" is in Singapore though the text never says so.
SINGAPORE_PLACES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "sg_district",
        (
            "jurong",
            "tampines",
            "changi",
            "yishun",
            "ang mo kio",
            "bishan",
            "toa payoh",
            "bukit merah",
            "bukit timah",
            "bukit batok",
            "clementi",
            "bedok",
            "pasir ris",
            "punggol",
            "sengkang",
            "serangoon",
            "hougang",
            "marina bay",
            "raffles place",
            "one-north",
            "paya lebar",
            "novena",
            "kallang",
            "buona vista",
            "tanjong pagar",
            "harbourfront",
            "sentosa",
            "choa chu kang",
            "geylang",
            "裕廊",
            "淡濱尼",
            "樟宜",
            "烏節路",
            "榜鵝",
            "盛港",
            "實龍崗",
            "大士",
        ),
    ),
)
# Written in capitals after the town: "Carlton, VIC", "Perth WA". The short ones are also US states
# or ordinary words, so they count only when the text does not look American.
_STATE_ABBREVIATIONS = re.compile(r"(?<![A-Za-z])(VIC|NSW|QLD|TAS|ACT|WA|SA|NT)(?![A-Za-z])")
_SHORT_STATES = {"WA", "SA", "NT", "ACT"}
# "Carlton, Victoria" is the state; "Victoria, BC" is not.
_VICTORIA = re.compile(
    r"(?<![a-z0-9])victoria(?!\s*,?\s*(?:bc\b|british columbia|canada|seychelles|hong kong|island))"
)
_US_MARKERS = re.compile(
    r"\b(?:united states|usa|u\.s\.|seattle|bellevue|redmond|tacoma|spokane|washington|"
    r"saudi|south africa|canada)\b",
    re.IGNORECASE,
)
PARENT: dict[str, str] = {
    **{code: "taiwan" for code, _ in CITIES},
    **{code: "australia" for code, _ in AUSTRALIAN_PLACES},
    **{code: "singapore" for code, _ in SINGAPORE_PLACES},
}
_ALL: tuple[tuple[str, tuple[str, ...]], ...] = (
    *CITIES,
    *AUSTRALIAN_PLACES,
    *SINGAPORE_PLACES,
    *COUNTRIES,
)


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
    named = {code_of[m.group(0)] for m in pattern.finditer(folded)}
    if _VICTORIA.search(folded):
        named.add("vic")
    raw = unicodedata.normalize("NFKC", text)
    american = _US_MARKERS.search(raw) is not None
    for found in _STATE_ABBREVIATIONS.finditer(raw):
        if not (american and found.group(1) in _SHORT_STATES):
            named.add(found.group(1).lower())
    named = frozenset(named)
    return named, named | {PARENT[c] for c in named if c in PARENT}
