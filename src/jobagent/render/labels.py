"""Section headings and the language they are written in, shared by the PDF and the DOCX."""

import re

from jobagent.core.resume import ResumeContent

LABELS = {
    "en": {"skills": "Technical Skills", "experience": "Experience", "education": "Education"},
    "zh": {"skills": "技能", "experience": "經歷", "education": "學歷"},
}

_CJK = re.compile(r"[㐀-鿿豈-﫿]")


def language_of(content: ResumeContent) -> str:
    """ "zh" when the resume is written mostly in Chinese (it picks the section headings)."""
    letters = [c for c in content.printed_text() if c.isalpha()]
    if not letters:
        return "en"
    return "zh" if sum(1 for c in letters if _CJK.match(c)) / len(letters) > 0.3 else "en"
