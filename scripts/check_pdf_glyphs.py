"""Check that a Typst PDF embeds the given fonts and has a glyph for every expected character.

Standard library only, so it runs inside the app image (no poppler there):

    python scripts/check_pdf_glyphs.py FILE.pdf --font NotoSansTC-Regular --text "臺灣"

Typst exits 0 even when a font lacks a character, so exit status is not enough. Instead this
reads the ToUnicode CMaps of the embedded fonts: Typst maps every glyph it actually draws, and
a character with no glyph in any font never appears there. Exit 1 lists what is missing.
"""

import argparse
import re
import sys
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
                for dst in hexes[1::2]:
                    chars.update(_utf16(dst))
            else:  # bfrange: <lo> <hi> <dst> (array form is not emitted by Typst)
                for i in range(0, len(hexes) - 2, 3):
                    lo, hi = int(hexes[i], 16), int(hexes[i + 1], 16)
                    start = ord(_utf16(hexes[i + 2])[0])
                    chars.update(chr(start + k) for k in range(hi - lo + 1))
    return chars


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pdf")
    parser.add_argument("--font", action="append", default=[], help="must be embedded")
    parser.add_argument("--text", required=True, help="every non-space char needs a glyph")
    args = parser.parse_args(argv)

    with open(args.pdf, "rb") as fh:
        pdf = fh.read()
    if not pdf.startswith(b"%PDF-"):
        print(f"{args.pdf}: not a PDF", file=sys.stderr)
        return 1

    fonts = embedded_fonts(pdf)
    missing_fonts = [f for f in args.font if f not in fonts]
    have = mapped_text(pdf)
    missing_chars = sorted({c for c in args.text if not c.isspace()} - have)

    if missing_fonts:
        print(f"fonts not embedded: {missing_fonts} (embedded: {sorted(fonts)})", file=sys.stderr)
    if missing_chars:
        print(f"no glyph for: {''.join(missing_chars)}", file=sys.stderr)
    if missing_fonts or missing_chars:
        return 1
    print(f"OK: {len(args.text)} chars covered; fonts {sorted(args.font)} embedded")
    return 0


if __name__ == "__main__":
    sys.exit(main())
