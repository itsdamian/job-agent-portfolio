"""render/docx.py: the DOCX says what the PDF says, nothing more (P4-6, R10.12)."""

import io
import re
import zipfile

import pytest
from docx import Document
from pypdf import PdfReader
from render_support import FONT_DIR, MISSING

from jobagent.core.resume import ResumeBullet, ResumeContent, ResumeEntry
from jobagent.render.docx import render_docx
from jobagent.render.typst import render_pdf


def bullet(text, ids=("x-1",)):
    return ResumeBullet(text=text, source_item_ids=ids)


def sample(zh=False):
    t = (
        "把每晚的匯入流程由四十分鐘縮短到十二分鐘，並加上重試"
        if zh
        else ("Cut the nightly import from 40 to 12 minutes and added retries")
    )
    return ResumeContent(
        name="王小明" if zh else "Ada Lovelace",
        contact=("ada@example.com", "London"),
        headline="後端工程師" if zh else "Backend engineer",
        skills=("Python", "PostgreSQL"),
        experience=tuple(
            ResumeEntry(
                title=f"Engineer {n}",
                organisation="Acme",
                period="2021 - 2023",
                bullets=tuple(bullet(f"{t} {n}-{k}") for k in range(5)),
            )
            for n in range(5)
        ),
        education=(
            ResumeEntry(title="BSc Mathematics", organisation="University", period="2015 - 2019"),
        ),
    )


def docx_paragraphs(data: bytes) -> list[str]:
    return [p.text for p in Document(io.BytesIO(data)).paragraphs]


def squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


@pytest.mark.parametrize("zh", [False, True])
def test_the_docx_opens_and_holds_every_printed_piece_in_order(zh):
    content = sample(zh)
    paragraphs = docx_paragraphs(render_docx(content))
    joined = "\n".join(paragraphs)
    cursor = 0
    for piece in content.printed_text().split("\n"):
        found = joined.find(piece, cursor)
        assert found >= 0, f"{piece!r} is missing or out of order in the DOCX"
        cursor = found


def test_every_bullet_is_its_own_paragraph_with_exactly_its_text():
    content = sample()
    paragraphs = docx_paragraphs(render_docx(content))
    for b in content.bullets():
        assert paragraphs.count(b.text) == 1


def test_the_docx_has_nothing_the_resume_does_not_say():
    content = sample()
    allowed = squash(content.printed_text())
    for paragraph in docx_paragraphs(render_docx(content)):
        # headings are the only words the renderer adds
        if paragraph in {"Technical Skills", "Experience", "Education"} or not paragraph.strip():
            continue
        assert squash(paragraph.replace("|", "").replace(",", "")) in allowed.replace(
            ",", ""
        ).replace("|", ""), paragraph


def test_the_file_is_a_valid_zip_package_with_the_document_part():
    data = render_docx(sample())
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert z.testzip() is None
        assert "word/document.xml" in z.namelist()
    props = Document(io.BytesIO(data)).core_properties
    assert props.author == "Ada Lovelace"


def test_control_characters_cannot_reach_the_file():
    # ResumeContent already tidies text; this pins that the DOCX never sees a NUL (invalid XML).
    b = bullet("done\x00 well")
    content = ResumeContent(name="A", experience=(ResumeEntry(title="T", bullets=(b,)),))
    assert "\x00" not in "".join(docx_paragraphs(render_docx(content)))


@pytest.mark.skipif(MISSING, reason="typst or the Noto Sans TC fonts are not installed")
@pytest.mark.parametrize("zh", [False, True])
def test_bullet_text_matches_the_pdf_word_for_word(zh):
    content = sample(zh)
    pdf_text = squash(
        "".join(
            page.extract_text()
            for page in PdfReader(io.BytesIO(render_pdf(content, font_dir=FONT_DIR).pdf)).pages
        )
    )
    docx_text = squash("\n".join(docx_paragraphs(render_docx(content))))
    for b in content.bullets():
        assert squash(b.text) in pdf_text, f"PDF lacks {b.text!r}"
        assert squash(b.text) in docx_text, f"DOCX lacks {b.text!r}"
    for piece in (content.name, *content.contact, content.headline or ""):
        assert squash(piece) in pdf_text and squash(piece) in docx_text
