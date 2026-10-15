"""keyword_coverage: how many keywords of the posting's hard requirements the resume contains.

A warning only: the resume may honestly lack a keyword. A keyword the lexicon knows matches
any of its spellings (k8s = Kubernetes); any other keyword matches as a phrase."""

import unicodedata

from jobagent.core.requirements import normalize_for_match, span_in_text, terms_in

from .types import Context, Finding, ResumeDraft, SourceItems

NAME = "keyword_coverage"


def covered(keyword: str, resume_text: str, resume_terms: set[str]) -> bool:
    known = terms_in(keyword)
    if known:
        return bool(known & resume_terms)
    return span_in_text(keyword, resume_text)


def keyword_coverage(draft: ResumeDraft, items: SourceItems, context: Context) -> list[Finding]:
    keywords = [k for k in dict.fromkeys(context.hard_keywords) if normalize_for_match(k)]
    if not keywords:
        return []
    text = unicodedata.normalize(
        "NFKC", " ".join([*(b.text for b in draft.bullets), *draft.skills])
    )
    resume_terms = terms_in(text)
    missing = [k for k in keywords if not covered(k, text, resume_terms)]
    coverage = (len(keywords) - len(missing)) / len(keywords)
    if coverage >= context.min_keyword_coverage:
        return []
    return [
        Finding(
            NAME,
            None,
            "warn",
            f"the resume covers {len(keywords) - len(missing)} of {len(keywords)} hard-requirement "
            f"keywords ({coverage:.0%}); missing: {', '.join(missing)}",
        )
    ]
