"""Render a ``ResumeContent`` to a Word document (python-docx).

The DOCX is made from the same validated object as the PDF: the same pieces in the same order and
nothing else. Word (or another program) decides the page breaks, so "exactly one page" and the
glyph check are promises about the PDF only; the DOCX is for editing and for sites that want Word.
"""

import io

from docx import Document
from docx.enum.text import WD_TAB_ALIGNMENT
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor

from jobagent.core.resume import ResumeContent, ResumeEntry
from jobagent.render.labels import LABELS, language_of

LATIN_FONT = "Noto Sans TC"
EAST_ASIAN_FALLBACK = "Microsoft JhengHei"
BODY_PT = 10.5
ACCENT = RGBColor(0x1F, 0x3A, 0x5F)


def _font(style_or_run, size: float | None = None, *, bold: bool | None = None) -> None:
    font = style_or_run.font
    font.name = LATIN_FONT
    if size is not None:
        font.size = Pt(size)
    if bold is not None:
        font.bold = bold
    fonts = style_or_run.element.get_or_add_rPr().get_or_add_rFonts()
    fonts.set(qn("w:eastAsia"), EAST_ASIAN_FALLBACK)


def _heading(doc: Document, text: str) -> None:
    paragraph = doc.add_paragraph()
    paragraph.paragraph_format.space_before = Pt(8)
    paragraph.paragraph_format.space_after = Pt(2)
    paragraph.paragraph_format.keep_with_next = True
    run = paragraph.add_run(text)
    _font(run, BODY_PT + 0.5, bold=True)
    run.font.color.rgb = ACCENT


def _entry(doc: Document, entry: ResumeEntry, width_mm: float) -> None:
    head = doc.add_paragraph()
    head.paragraph_format.space_after = Pt(0)
    head.paragraph_format.keep_with_next = bool(entry.bullets)
    head.paragraph_format.tab_stops.add_tab_stop(Mm(width_mm), WD_TAB_ALIGNMENT.RIGHT)
    title = head.add_run(entry.title)
    _font(title, BODY_PT, bold=True)
    if entry.organisation:
        _font(head.add_run(f", {entry.organisation}"), BODY_PT)
    if entry.period:
        _font(head.add_run(f"\t{entry.period}"), BODY_PT)
    for bullet in entry.bullets:
        paragraph = doc.add_paragraph(style="List Bullet")
        paragraph.paragraph_format.space_after = Pt(1)
        _font(paragraph.add_run(bullet.text), BODY_PT)


def render_docx(content: ResumeContent) -> bytes:
    labels = LABELS[language_of(content)]
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Mm(210), Mm(297)
    section.left_margin = section.right_margin = Mm(16)
    section.top_margin = section.bottom_margin = Mm(13)
    width_mm = 210 - 2 * 16

    normal = doc.styles["Normal"]
    _font(normal, BODY_PT)
    normal.paragraph_format.space_after = Pt(2)
    _font(doc.styles["List Bullet"], BODY_PT)

    title = doc.add_paragraph()
    title.alignment = 1
    title.paragraph_format.space_after = Pt(0)
    _font(title.add_run(content.name), BODY_PT * 2, bold=True)
    for line in (" | ".join(content.contact), content.headline):
        if not line:
            continue
        paragraph = doc.add_paragraph()
        paragraph.alignment = 1
        paragraph.paragraph_format.space_after = Pt(0)
        _font(paragraph.add_run(line), BODY_PT, bold=line == content.headline)

    if content.skills:
        _heading(doc, labels["skills"])
        _font(doc.add_paragraph().add_run(", ".join(content.skills)), BODY_PT)
    _heading(doc, labels["experience"])
    for entry in content.experience:
        _entry(doc, entry, width_mm)
    if content.education:
        _heading(doc, labels["education"])
        for entry in content.education:
            _entry(doc, entry, width_mm)

    doc.core_properties.author = content.name
    doc.core_properties.title = f"{content.name} resume"
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()
