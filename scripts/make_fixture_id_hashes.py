"""Write the SHA-256 hashes of the ids in the original alert emails (local only).

The fixture tests (tests/unit/test_alert_fixtures.py) fail when a fixture still contains a job id,
an Indeed job key or a LinkedIn image id of an original email. To know what those were, the tests
need the hashes of the originals; this script computes them from the raw mails and writes them to
``data/fixture_id_hashes.json``. That file is never committed (``data/`` is gitignored): even a
hash of a 10-digit id can be reversed in minutes.

    uv run python scripts/make_fixture_id_hashes.py \
        [--raw data/alerts_raw] [--out data/fixture_id_hashes.json]

Nothing here contains an original value; the ids are read from the raw mails.
"""

import argparse
import base64
import email
import gzip
import hashlib
import html
import json
import re
import sys
from email import policy
from pathlib import Path
from urllib.parse import urlsplit

DESCRIPTORS = {"dms", "image", "v2", "0", "1"}


def bodies(path: Path) -> str:
    message = email.message_from_bytes(path.read_bytes(), policy=policy.default)
    parts = [
        part.get_content()
        for part in message.walk()
        if not part.is_multipart() and part.get_content_type().startswith("text/")
    ]
    return html.unescape("\n".join(parts))


def ids_in(text: str) -> set[str]:
    found = set(re.findall(r"/jobs/view/(?:[^/?\s]*-)?(\d{8,20})", text))
    found |= set(re.findall(r"currentJobId=(\d{8,20})", text))
    found |= {k.lower() for k in re.findall(r"[?&](?:jk|vjk)=([0-9a-fA-F]{16})", text)}
    for token in re.findall(r"cts\.indeed\.com/v3/([A-Za-z0-9_\-]+)/", text):
        try:
            padded = token + "=" * (-len(token) % 4)
            link = json.loads(gzip.decompress(base64.urlsafe_b64decode(padded)))["u"]
        except Exception:  # noqa: BLE001 - a token that does not decode has no key to hide
            continue
        found |= {k.lower() for k in re.findall(r"[?&](?:jk|vjk)=([0-9a-fA-F]{16})", link)}
    for link in re.findall(r"https://media\.licdn\.com/[^\s\"'<>)]+", text):
        found |= {s for s in urlsplit(link).path.split("/") if s not in DESCRIPTORS and len(s) > 3}
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--raw", type=Path, default=Path("data/alerts_raw"))
    parser.add_argument("--out", type=Path, default=Path("data/fixture_id_hashes.json"))
    args = parser.parse_args()
    files = sorted(args.raw.glob("*.eml"))
    if not files:
        print(f"no .eml files in {args.raw}", file=sys.stderr)
        return 1
    found: set[str] = set()
    for path in files:
        found |= ids_in(bodies(path))
    hashes = sorted(hashlib.sha256(value.encode()).hexdigest() for value in found)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps({"emails": len(files), "sha256": hashes}, indent=1) + "\n", encoding="utf-8"
    )
    print(f"{len(hashes)} hashes from {len(files)} emails -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
