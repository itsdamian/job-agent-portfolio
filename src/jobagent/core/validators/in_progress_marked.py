"""in_progress_marked: a bullet citing an in-progress item must say it is in progress."""

import re
import unicodedata

from .types import Context, Finding, ResumeDraft, SourceItems, cited_items

NAME = "in_progress_marked"

_MARKER = re.compile(
    r"\bin[\s-]progress\b|\bongoing\b|\bcurrently\b|\bpresently\b|\bunderway\b|\bwip\b"
    r"|\bworking\s+on\b|\bin\s+development\b|\bunder\s+development\b|\bbeing\s+(?:built|developed)\b"
    r"|\bactively\s+(?:building|developing)\b|\bto\s+present\b|[-–—]\s*present\b"
    r"|進行中|開發中|建置中|實作中|規劃中|研發中|籌備中|持續進行|目前(?!為止|爲止)|現正|正在|尚未完成|未完成",
    re.IGNORECASE,
)


def marks_in_progress(text: str) -> bool:
    return _MARKER.search(unicodedata.normalize("NFKC", text)) is not None


def in_progress_marked(draft: ResumeDraft, items: SourceItems, context: Context) -> list[Finding]:
    findings = []
    for index, bullet in enumerate(draft.bullets):
        in_progress = [
            i.id for i in cited_items(bullet.source_item_ids, items) if i.status == "in_progress"
        ]
        if in_progress and not marks_in_progress(bullet.text):
            findings.append(
                Finding(
                    NAME,
                    index,
                    "block",
                    f"the bullet cites in-progress item(s) {', '.join(in_progress)} but does not "
                    "say the work is in progress (e.g. 'currently', 'ongoing', '進行中')",
                )
            )
    return findings
