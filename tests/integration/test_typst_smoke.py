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
