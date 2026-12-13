"""Checks on a Typst PDF: which fonts it embeds and whether every character has a glyph.

Typst exits 0 even when no font has a character (it draws a blank box and says nothing), so the exit
status is not enough. This reads the ToUnicode CMaps of the embedded fonts: Typst maps every glyph
it really draws, and a character without a glyph never appears there. Standard library only.
"""

import re
import zlib

_STREAM = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.S)
_BASEFONT = re.compile(rb"/BaseFont\s*/([A-Za-z0-9+_.-]+)")
_SECTION = re.compile(rb"begin(bfchar|bfrange)(.*?)endbf(?:char|range)", re.S)
_HEX = re.compile(rb"<([0-9A-Fa-f]*)>")


def _utf16(hexstr: bytes) -> str:
    return bytes.fromhex(hexstr.decode()).decode("utf-16-be", errors="replace")


def embedded_fonts(pdf: bytes) -> set[str]:
    """BaseFont names without the 6-letter subset prefix, e.g. NotoSansTC-Bold."""
    names = {m.decode() for m in _BASEFONT.findall(pdf)}
    return {n.split("+", 1)[-1].removesuffix("-Identity-H") for n in names}


def mapped_text(pdf: bytes) -> set[str]:
    """Every character some embedded font maps in its ToUnicode CMap."""
    chars: set[str] = set()
    for match in _STREAM.finditer(pdf):
        try:
            stream = zlib.decompress(match.group(1))
        except zlib.error:
            continue
        if b"begincmap" not in stream:
            continue
        for kind, body in _SECTION.findall(stream):
            hexes = _HEX.findall(body)
            if kind == b"bfchar":
                chars.update("".join(_utf16(h) for h in hexes[1::2]))
            else:  # bfrange: <lo> <hi> <dst> triples; an array destination is not produced by Typst
                for lo, hi, dst in zip(hexes[0::3], hexes[1::3], hexes[2::3], strict=False):
                    start = ord(_utf16(dst)[0])
                    count = int(hi, 16) - int(lo, 16) + 1
                    chars.update(chr(start + i) for i in range(count))
    return chars


def missing_characters(pdf: bytes, text: str) -> list[str]:
    """The non-space characters of ``text`` that no embedded font has a glyph for."""
    have = mapped_text(pdf)
    return sorted({c for c in text if not c.isspace()} - have)
