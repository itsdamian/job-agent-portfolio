"""Where the Typst CLI and the pinned fonts are, for the render tests (P4-5, P4-6).

The app image has both; on a laptop run ``brew install typst`` and point JOBAGENT_FONT_DIR at a
folder with NotoSansTC-Regular/Bold.otf (or copy them to ~/.cache/jobagent-fonts/noto-sans-tc).
Without them the render tests skip locally and fail in CI, so the check never silently disappears.
"""

import os
import shutil
from pathlib import Path

import pytest


def _font_dir() -> Path | None:
    candidates = [
        os.environ.get("JOBAGENT_FONT_DIR"),
        str(Path.home() / ".cache/jobagent-fonts/noto-sans-tc"),
        "/usr/local/share/fonts/noto-sans-tc",
    ]
    for c in candidates:
        if c and (Path(c) / "NotoSansTC-Regular.otf").exists():
            return Path(c)
    return None


FONT_DIR = _font_dir()
MISSING = shutil.which("typst") is None or FONT_DIR is None
if MISSING and os.environ.get("CI", "").lower() in {"1", "true", "yes"}:
    pytest.fail("CI needs typst and the Noto Sans TC fonts for the render tests", pytrace=False)
