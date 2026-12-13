"""render/typst.py: a one-page PDF, every glyph present, layout trouble reported (P4-5).

Needs the Typst CLI and the pinned Noto Sans TC fonts. The app image has both; on a laptop run
``brew install typst`` and point JOBAGENT_FONT_DIR at a folder with NotoSansTC-Regular/Bold.otf
(or copy them to ~/.cache/jobagent-fonts/noto-sans-tc). Without them these tests skip locally and
fail in CI, so the check never silently disappears.
"""

import tempfile
from pathlib import Path

import pytest
from render_support import FONT_DIR, MISSING

from jobagent.core.resume import ResumeBullet, ResumeContent, ResumeEntry
from jobagent.render.labels import language_of
from jobagent.render.pdf_glyphs import embedded_fonts
from jobagent.render.typst import MIN_BODY_PT, RenderError, render_pdf

pytestmark = pytest.mark.skipif(MISSING, reason="typst or the Noto Sans TC fonts are not installed")


def bullet(text, ids=("x-1",)):
    return ResumeBullet(text=text, source_item_ids=ids)


def resume(entries=3, bullets=4, *, text=None, **kw):
    def line(n, k):
        return text or f"Cut the nightly import from 40 to 12 minutes and added retries {n}-{k}"

    return ResumeContent(
        name=kw.pop("name", "Ada Lovelace"),
        contact=("ada@example.com", "London"),
        headline=kw.pop("headline", "Backend engineer"),
        skills=("Python", "PostgreSQL", "Docker"),
        experience=tuple(
            ResumeEntry(
                title=f"Engineer {n}",
                organisation="Acme",
                period="2021 - 2023",
                bullets=tuple(bullet(line(n, k)) for k in range(bullets)),
            )
            for n in range(entries)
        ),
        education=(
            ResumeEntry(title="BSc Mathematics", organisation="University", period="2015 - 2019"),
        ),
        **kw,
    )


def test_a_resume_that_fits_is_one_page_and_ships():
    out = render_pdf(resume(6, 6), font_dir=FONT_DIR)  # measured: 11% empty, inside the 12%
    assert out.pdf.startswith(b"%PDF-")
    assert out.report.pages == 1
    assert out.report.missing_glyphs == ""
    assert {"NotoSansTC-Regular", "NotoSansTC-Bold"} <= embedded_fonts(out.pdf)
    assert out.report.foot_whitespace <= 0.12, out.report
    assert out.report.ok, out.report.problems


def test_chinese_text_has_glyphs_and_uses_chinese_headings():
    content = resume(
        2, 3, text="把每晚的匯入流程由四十分鐘縮短到十二分鐘", name="王小明", headline="後端工程師"
    )
    assert language_of(content) == "zh"
    out = render_pdf(content, font_dir=FONT_DIR)
    assert out.report.missing_glyphs == ""
    assert out.report.pages == 1


def test_too_much_content_is_reported_not_shipped_silently():
    long_line = (
        "Cut the nightly import from 40 to 12 minutes by batching writes and adding retries " * 2
    )
    out = render_pdf(resume(6, 6, text=long_line), font_dir=FONT_DIR)
    assert out.report.pages >= 2
    assert out.report.overflows and not out.report.ok
    assert any("pages; it must be exactly one" in p for p in out.report.problems)


def test_a_nearly_empty_page_is_reported():
    out = render_pdf(resume(1, 1), font_dir=FONT_DIR)
    assert out.report.pages == 1 and out.report.too_empty
    assert any("empty below the content" in p for p in out.report.problems)


def test_a_character_no_font_has_is_reported():
    # Typst exits 0 and draws a blank for this; the glyph check is what catches it.
    out = render_pdf(resume(6, 6, headline="Engineer \U0001f600"), font_dir=FONT_DIR)
    assert "\U0001f600" in out.report.missing_glyphs
    assert any("no font has a glyph" in p for p in out.report.problems)
    assert not out.report.ok


def test_markup_in_the_content_is_printed_not_interpreted():
    nasty = '#panic("boom") *bold* _it_ $x^2$ \\ #import "x" @ref <label> `raw`'
    out = render_pdf(resume(6, 6, headline=nasty[:150]), font_dir=FONT_DIR)
    assert out.report.pages == 1 and out.report.missing_glyphs == ""


def test_the_body_size_cannot_go_below_the_minimum():
    with pytest.raises(ValueError, match="shorten the content"):
        render_pdf(resume(), font_dir=FONT_DIR, body_pt=MIN_BODY_PT - 0.5)


def test_a_missing_binary_is_a_clear_error():
    with pytest.raises(RenderError, match="was not found"):
        render_pdf(resume(), font_dir=FONT_DIR, binary="typst-does-not-exist")


def test_without_the_fonts_the_report_says_so():
    empty = Path(tempfile.mkdtemp())
    out = render_pdf(resume(6, 6), font_dir=empty)
    assert not out.report.ok
    assert out.report.missing_fonts or out.report.missing_glyphs


def test_the_minimum_body_size_is_ten_points():
    assert MIN_BODY_PT == 10.0
    with pytest.raises(ValueError):
        render_pdf(resume(), font_dir=FONT_DIR, body_pt=9.9)
