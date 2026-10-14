#!/usr/bin/env bash
# Smoke test for Typst in the app container (needs `docker compose up -d app`):
#   1. the pinned Typst version compiles a one-line document to a PDF;
#   2. a resume-like document with a Chinese name and paragraph embeds Noto Sans TC
#      (Regular + Bold) and has a glyph for every character (Task 40b);
#   3. negative control: the same text in a Latin-only font must FAIL the glyph check,
#      so step 2 cannot pass vacuously.
# Usage: scripts/smoke-typst.sh
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
dockerfile="$here/../Dockerfile"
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

# --- Traditional Chinese -------------------------------------------------------------------
cjk_text='王小明 (Wang Hsiao-Ming) 資深後端工程師 · Senior Backend Engineer 於臺灣負責以 FastAPI 與 PostgreSQL 開發高流量訂單系統，導入 Kafka 非同步佇列，將延遲由 300 毫秒降至 25 毫秒。'

app() { docker compose exec -T app "$@"; }
work="$(app mktemp -d)"
trap 'app rm -rf "$work" >/dev/null 2>&1 || true' EXIT

# Latin text in the default serif, CJK falling back to Noto Sans TC; bold heading + body.
app sh -c "cat > '$work/cjk.typ'" <<'TYP'
#set text(font: ("Libertinus Serif", "Noto Sans TC"), size: 10.5pt)
= 王小明 (Wang Hsiao-Ming)
*資深後端工程師* · Senior Backend Engineer

於臺灣負責以 FastAPI 與 PostgreSQL 開發高流量訂單系統，導入 Kafka 非同步佇列，將延遲由 300 毫秒降至 25 毫秒。
TYP
app sh -c "cat > '$work/latin-only.typ'" <<'TYP'
#set text(font: "Libertinus Serif", fallback: false)
王小明 資深後端工程師
TYP

app typst compile "$work/cjk.typ" "$work/cjk.pdf"
app typst compile "$work/latin-only.typ" "$work/latin-only.pdf"

app python - "$work/cjk.pdf" --font NotoSansTC-Regular --font NotoSansTC-Bold \
  --text "$cjk_text" < "$here/check_pdf_glyphs.py"

if app python - "$work/latin-only.pdf" --text "王小明" \
  < "$here/check_pdf_glyphs.py" >/dev/null 2>&1; then
  echo "FAIL: glyph check passed for a Latin-only font; the check is not working" >&2
  exit 1
fi
echo "OK: negative control (Latin-only font) correctly fails the glyph check"
echo "OK: Noto Sans TC embedded with no missing glyphs"
