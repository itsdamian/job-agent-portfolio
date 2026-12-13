"""Check that a Typst PDF embeds the given fonts and has a glyph for every expected character.

Standard library only, so it runs inside the app image (no poppler there):

    python scripts/check_pdf_glyphs.py FILE.pdf --font NotoSansTC-Regular --text "臺灣"

Typst exits 0 even when a font lacks a character, so exit status is not enough. Instead this
reads the ToUnicode CMaps of the embedded fonts: Typst maps every glyph it actually draws, and
a character with no glyph in any font never appears there. Exit 1 lists what is missing.
"""

import argparse
import sys

from jobagent.render.pdf_glyphs import embedded_fonts, mapped_text

__all__ = ["embedded_fonts", "mapped_text", "main"]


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
