"""Typst smoke test: a one-line document compiles to a PDF (plan D9, R13).

Runs wherever a `typst` binary is on PATH: inside the app image (pinned in the Dockerfile) or
on a host after `brew install typst`. Skipped otherwise; scripts/smoke-typst.sh runs the same
check in the app container from the host.
"""

import shutil
import subprocess

import pytest

TYPST = shutil.which("typst")

pytestmark = pytest.mark.skipif(TYPST is None, reason="typst is not installed on this host")


def test_one_line_document_compiles_to_pdf(tmp_path):
    source = tmp_path / "smoke.typ"
    source.write_text("Hello from *jobagent* typst smoke test.\n", encoding="utf-8")
    output = tmp_path / "smoke.pdf"

    subprocess.run([TYPST, "compile", str(source), str(output)], check=True, timeout=60)

    assert output.read_bytes().startswith(b"%PDF-")


def _load_glyph_checker():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "scripts" / "check_pdf_glyphs.py"
    spec = importlib.util.spec_from_file_location("check_pdf_glyphs", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_traditional_chinese_has_glyphs_when_font_installed(tmp_path):
    fonts = subprocess.run([TYPST, "fonts"], capture_output=True, text=True, check=True).stdout
    if "Noto Sans TC" not in fonts:
        pytest.skip("Noto Sans TC is not installed for this typst (the app image ships it)")
    source = tmp_path / "cjk.typ"
    text = "王小明 資深後端工程師 於臺灣負責開發高流量訂單系統"
    source.write_text(
        f'#set text(font: ("Libertinus Serif", "Noto Sans TC"))\n*王小明* {text}\n',
        encoding="utf-8",
    )
    output = tmp_path / "cjk.pdf"
    subprocess.run([TYPST, "compile", str(source), str(output)], check=True, timeout=60)

    checker = _load_glyph_checker()
    argv = [str(output), "--font", "NotoSansTC-Regular", "--font", "NotoSansTC-Bold"]
    assert checker.main([*argv, "--text", text]) == 0
