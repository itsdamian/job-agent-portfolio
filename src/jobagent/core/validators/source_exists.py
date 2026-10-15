"""source_exists: every bullet cites at least one experience item, and each id exists."""

from .types import Context, Finding, ResumeDraft, SourceItems, shown

NAME = "source_exists"


def source_exists(draft: ResumeDraft, items: SourceItems, context: Context) -> list[Finding]:
    findings = []
    for index, bullet in enumerate(draft.bullets):
        if not bullet.text.strip():
            findings.append(Finding(NAME, index, "block", "the bullet is empty"))
        ids = [i for i in bullet.source_item_ids]
        if not ids:
            findings.append(Finding(NAME, index, "block", "the bullet cites no experience item"))
            continue
        unknown = [i for i in dict.fromkeys(ids) if i not in items]
        if unknown:
            names = ", ".join(shown(i) for i in unknown)
            findings.append(
                Finding(
                    NAME, index, "block", f"the bullet cites unknown experience item(s): {names}"
                )
            )
    return findings
