"""Render a ``ResumeContent`` to a one-page PDF with the Typst CLI.

Every output is checked before it is returned: the fonts the page needs are embedded, every
character printed has a glyph (Typst draws a blank for a missing one and still exits 0), and the
content ends on page one with no more than ``MAX_FOOT_WHITESPACE`` of the page left empty. A
problem comes back as a ``LayoutReport`` the layout loop acts on; it never becomes a bad PDF.

The font size is a template parameter checked here, not something the layout loop may shrink
(a resume that does not fit is shortened, never squeezed).
"""

import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from jobagent.core.resume import ResumeContent
from jobagent.render.labels import LABELS, language_of
from jobagent.render.pdf_glyphs import embedded_fonts, missing_characters

TEMPLATE = Path(__file__).parent / "templates" / "resume.typ"
MIN_BODY_PT = 10.0
DEFAULT_BODY_PT = 10.5
MAX_FOOT_WHITESPACE = 0.12  # at most this share of the page height may be empty below the content
REQUIRED_FONTS = ("NotoSansTC-Regular", "NotoSansTC-Bold")
TIMEOUT_S = 60


class RenderError(Exception):
    """Typst could not produce a PDF at all (missing binary, bad font path, a compile error)."""


@dataclass(frozen=True, slots=True)
class LayoutReport:
    """How the page came out, and what is wrong with it (empty ``problems``: it can be shipped)."""

    pages: int
    foot_whitespace: float  # share of the page height that is empty below the content (last page)
    body_pt: float
    missing_glyphs: str = ""
    missing_fonts: tuple[str, ...] = ()
    problems: tuple[str, ...] = field(default=())

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def overflows(self) -> bool:
        return self.pages > 1

    @property
    def too_empty(self) -> bool:
        return self.pages == 1 and self.foot_whitespace > MAX_FOOT_WHITESPACE


@dataclass(frozen=True, slots=True)
class RenderedPdf:
    pdf: bytes
    report: LayoutReport


def _template_data(content: ResumeContent, body_pt: float) -> dict[str, object]:
    lang = language_of(content)
    data = content.model_dump(mode="json")
    data.update(body_size=body_pt, lang="zh" if lang == "zh" else "en", labels=LABELS[lang])
    return data


def find_typst(binary: str = "typst") -> str:
    path = shutil.which(binary)
    if path is None:
        raise RenderError(
            f"the Typst CLI ({binary!r}) was not found; install it (macOS: brew install typst)"
            " or run inside the app image"
        )
    return path


def render_pdf(
    content: ResumeContent,
    *,
    font_dir: Path | str,
    body_pt: float = DEFAULT_BODY_PT,
    binary: str = "typst",
) -> RenderedPdf:
    """Compile the resume. Raises ``RenderError`` only when Typst itself fails; layout trouble
    (two pages, a missing glyph, too much empty space) is reported in ``report.problems``."""
    if body_pt < MIN_BODY_PT:
        raise ValueError(f"the body text is at least {MIN_BODY_PT} pt; shorten the content instead")
    typst = find_typst(binary)
    with tempfile.TemporaryDirectory(prefix="resume-") as tmp:
        work = Path(tmp)
        shutil.copy(TEMPLATE, work / "resume.typ")
        (work / "data.json").write_text(
            json.dumps(_template_data(content, body_pt), ensure_ascii=False), encoding="utf-8"
        )
        out = work / "resume.pdf"
        base = [typst]
        flags = ["--font-path", str(font_dir), "--ignore-system-fonts"]
        _run([*base, "compile", *flags, "resume.typ", str(out)], work)
        marker = _run(
            [*base, "query", *flags, "resume.typ", "<resume-end>", "--field", "value"], work
        )
        pdf = out.read_bytes()
    where = _parse_marker(marker)
    return RenderedPdf(pdf, _report(content, pdf, where, body_pt))


def _run(command: list[str], cwd: Path) -> str:
    try:
        done = subprocess.run(
            command, cwd=cwd, capture_output=True, text=True, timeout=TIMEOUT_S, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise RenderError(f"typst did not finish in {TIMEOUT_S} s") from exc
    if done.returncode != 0:
        raise RenderError(f"typst failed: {done.stderr.strip()[:600]}")
    return done.stdout


def _parse_marker(raw: str) -> dict[str, float]:
    try:
        values = json.loads(raw)
        return {k: float(v) for k, v in values[-1].items()}
    except (ValueError, IndexError, TypeError, AttributeError) as exc:
        raise RenderError("the template did not report where the content ends") from exc


def _report(
    content: ResumeContent, pdf: bytes, where: dict[str, float], body_pt: float
) -> LayoutReport:
    pages = int(where["pages"])
    usable = where["page_height_pt"] - where["top_margin_pt"] - where["bottom_margin_pt"]
    used = where["y_pt"] - where["top_margin_pt"]
    foot = max(0.0, min(1.0, 1 - used / usable)) if usable > 0 else 0.0

    fonts = embedded_fonts(pdf)
    missing_fonts = tuple(f for f in REQUIRED_FONTS if f not in fonts)
    missing = "".join(missing_characters(pdf, content.printed_text()))

    problems: list[str] = []
    if pages > 1:
        problems.append(f"the resume runs to {pages} pages; it must be exactly one")
    elif foot > MAX_FOOT_WHITESPACE:
        problems.append(
            f"{foot:.0%} of the page is empty below the content (at most {MAX_FOOT_WHITESPACE:.0%})"
        )
    if missing:
        problems.append(f"no font has a glyph for: {missing}")
    if missing_fonts:
        problems.append(f"fonts not embedded: {', '.join(missing_fonts)}")
    return LayoutReport(pages, foot, body_pt, missing, missing_fonts, tuple(problems))
