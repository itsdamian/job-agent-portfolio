#!/usr/bin/env bash
# Smoke test: the app container's pinned Typst compiles a one-line document to a PDF.
# Usage: scripts/smoke-typst.sh   (needs `docker compose up -d app`)
set -euo pipefail

dockerfile="$(dirname "$0")/../Dockerfile"
expected="$(sed -n 's/^ARG TYPST_VERSION=//p' "$dockerfile")"
[ -n "$expected" ] || { echo "FAIL: no ARG TYPST_VERSION in Dockerfile" >&2; exit 1; }

out="$(docker compose exec -T app sh -euc '
  work="$(mktemp -d)"
  trap "rm -rf \"$work\"" EXIT
  echo "Hello from *jobagent* typst smoke test." > "$work/smoke.typ"
  typst compile "$work/smoke.typ" "$work/smoke.pdf"
  head -c 5 "$work/smoke.pdf" | grep -q "%PDF-" || { echo "output is not a PDF" >&2; exit 1; }
  typst --version
  echo "pdf bytes: $(wc -c < "$work/smoke.pdf")"
')"
printf '%s\n' "$out"

case "$out" in
  "typst ${expected} "*) echo "OK: typst ${expected} compiled a PDF in the app container" ;;
  *) echo "FAIL: expected typst ${expected}" >&2; exit 1 ;;
esac
