"""Unit tests for scripts/check_pdf_glyphs.py on small synthetic PDFs (no typst needed)."""

import importlib.util
import zlib
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[2] / "scripts" / "check_pdf_glyphs.py"
_spec = importlib.util.spec_from_file_location("check_pdf_glyphs", _PATH)
checker = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(checker)


def _hex(text: str) -> str:
    return text.encode("utf-16-be").hex().upper()


def _pdf(fonts: list[str], cmap_body: str) -> bytes:
    cmap = (
        "/CIDInit /ProcSet findresource begin\nbegincmap\n"
        "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
        f"{cmap_body}\nendcmap\n"
    ).encode()
    parts = [b"%PDF-1.7\n"]
    for name in fonts:
        parts.append(f"1 0 obj\n<< /Type /Font /BaseFont /ABCDEF+{name}-Identity-H >>\n".encode())
    parts.append(b"2 0 obj\n<< /Filter /FlateDecode >>\nstream\n")
    parts.append(zlib.compress(cmap))
    parts.append(b"\nendstream\nendobj\n%%EOF\n")
    return b"".join(parts)


def _bfchar(chars: str) -> str:
    lines = [f"<{i + 1:04X}> <{_hex(c)}>" for i, c in enumerate(chars)]
    return f"{len(lines)} beginbfchar\n" + "\n".join(lines) + "\nendbfchar"


@pytest.fixture
def write(tmp_path):
    def _write(data: bytes) -> str:
        path = tmp_path / "doc.pdf"
        path.write_bytes(data)
        return str(path)

    return _write


def test_passes_when_fonts_embedded_and_all_chars_mapped(write, capsys):
    pdf = write(_pdf(["NotoSansTC-Regular", "NotoSansTC-Bold"], _bfchar("王小明臺灣")))
    fonts = ["--font", "NotoSansTC-Regular", "--font", "NotoSansTC-Bold"]
    assert checker.main([pdf, *fonts, "--text", "王小明 臺灣"]) == 0
    assert "OK" in capsys.readouterr().out


def test_fails_on_character_without_glyph(write, capsys):
    pdf = write(_pdf(["NotoSansTC-Regular"], _bfchar("王小")))
    assert checker.main([pdf, "--text", "王小明"]) == 1
    assert "no glyph for: 明" in capsys.readouterr().err


def test_fails_when_required_font_not_embedded(write, capsys):
    pdf = write(_pdf(["LibertinusSerif-Regular"], _bfchar("Ab")))
    assert checker.main([pdf, "--font", "NotoSansTC-Bold", "--text", "Ab"]) == 1
    assert "fonts not embedded: ['NotoSansTC-Bold']" in capsys.readouterr().err


def test_bfrange_entries_count_as_mapped(write):
    body = f"1 beginbfrange\n<0010> <0012> <{_hex('臺')}>\nendbfrange"
    pdf = write(_pdf(["NotoSansTC-Regular"], body))
    expected = "".join(chr(ord("臺") + k) for k in range(3))
    assert checker.main([pdf, "--text", expected]) == 0
    assert checker.main([pdf, "--text", chr(ord("臺") + 3)]) == 1


def test_codespacerange_is_not_mistaken_for_mapped_chars(write):
    pdf = write(_pdf(["NotoSansTC-Regular"], _bfchar("A")))
    assert checker.main([pdf, "--text", "￿"]) == 1


def test_rejects_non_pdf(write, capsys):
    assert checker.main([write(b"hello"), "--text", "x"]) == 1
    assert "not a PDF" in capsys.readouterr().err
