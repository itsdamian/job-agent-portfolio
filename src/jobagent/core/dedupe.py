"""Cross-source de-duplication key: company + job title (plan D5, spec 4.1).

The same opening arrives from LinkedIn and from Indeed with different IDs. Two postings are
the same only when their normalised company *and* title are identical. Precision comes
first (spec: at least 95%): a missed duplicate costs one extra list row, a wrong merge hides
a real job. So the normalisation only removes noise that cannot change the meaning, and never
guesses ("Sr." is not "Senior", "Backend Engineer" is not "Senior Backend Engineer").

Company: NFKC, lower case, legal-form and "Taiwan" words removed ("Acme Co., Ltd." and
"Acme Taiwan" are "acme"; 艾克米股份有限公司 is 艾克米). Title: NFKC, lower case, punctuation
removed. ``+`` and ``#`` are kept so "C#" and "C++" stay different from each other and from "C".
"""

import re
import unicodedata

# Trailing English words that only name the legal form or the local branch.
_LEGAL_WORDS = frozenset(
    {
        "inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited", "llc",
        "llp", "plc", "gmbh", "ag", "pte", "pty", "bv", "sa", "branch", "taiwan",
    }
)  # fmt: skip
# Same for Chinese names, longest first: 有限公司 must go before 公司.
_LEGAL_SUFFIXES = ("股份有限公司", "有限公司", "分公司", "公司", "台灣", "臺灣", "台湾")
_LEGAL_PREFIXES = ("台灣", "臺灣", "台湾")
_LEADING_WORDS = frozenset({"the"})

_KEPT_SYMBOLS = frozenset("+#")
# Deleted without leaving a gap: "U.S." -> "us", "O'Reilly" -> "oreilly", "Node.js" -> "nodejs".
_DELETED = frozenset(".'’‘`")
_SPACES = re.compile(r"\s+")


def _words(text: str) -> str:
    """NFKC, lower case, punctuation and symbols (except + and #) turned into spaces."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    out = []
    for char in folded:
        if char in _DELETED:
            continue
        if char in _KEPT_SYMBOLS or not unicodedata.category(char).startswith(("P", "S", "Z", "C")):
            out.append(char)
        else:
            out.append(" ")
    return _SPACES.sub(" ", "".join(out)).strip()


def normalize_title(title: str) -> str:
    """The title as compared for de-duplication; "" when nothing meaningful is left."""
    if not isinstance(title, str):
        raise TypeError("title must be a string")
    return _words(title)


def normalize_company(company: str) -> str:
    """The company name as compared for de-duplication; "" when only legal words are left."""
    if not isinstance(company, str):
        raise TypeError("company must be a string")
    words = _words(company).split()
    while words and words[0] in _LEADING_WORDS:
        words.pop(0)
    # Peel legal-form and branch words off the end, whatever order they come in.
    while words and words[-1] in _LEGAL_WORDS:
        words.pop()
    name = " ".join(words)
    changed = True
    while changed and name:
        if name in _LEGAL_SUFFIXES:  # nothing but a legal form, e.g. "股份有限公司" or "台灣"
            return ""
        changed = False
        for suffix in _LEGAL_SUFFIXES:
            if name.endswith(suffix) and name != suffix:
                name = name[: -len(suffix)].rstrip()
                changed = True
        for prefix in _LEGAL_PREFIXES:
            if name.startswith(prefix) and name != prefix:
                name = name[len(prefix) :].lstrip()
                changed = True
        trailing = name.rsplit(" ", 1)
        if len(trailing) == 2 and trailing[1] in _LEGAL_WORDS:
            name = trailing[0]
            changed = True
    return "" if name in _LEGAL_SUFFIXES else name


def dedupe_key(company: str | None, title: str | None) -> str | None:
    """``"<company>|<title>"`` for cross-source matching, or None when either part is empty
    after normalisation (such a posting is never merged with anything)."""
    name = normalize_company(company or "")
    role = normalize_title(title or "")
    if not name or not role:
        return None
    return f"{name}|{role}"
