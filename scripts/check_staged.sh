#!/usr/bin/env bash
# Refuses to commit files that hold real credentials or personal data (spec R8.6).
# Usage: check_staged.sh [path ...]   (no args: checks what is staged)
set -euo pipefail

if [ "$#" -gt 0 ]; then
  files=("$@")
else
  files=()
  while IFS= read -r f; do files+=("$f"); done < <(git diff --cached --name-only --diff-filter=ACMR)
fi

blocked=0
for f in ${files[@]+"${files[@]}"}; do
  base="${f##*/}"
  reason=""
  case "$f" in
    data/*|*/data/*) reason="data/ holds real experience, contacts and tokens" ;;
  esac
  case "$base" in
    .env.example) ;;
    .env|.env.*) reason="environment file with real keys" ;;
    client_secret*) reason="Google OAuth client secret" ;;
    *token*.json|*credentials*.json) reason="OAuth/API token file" ;;
  esac
  if [ -n "$reason" ]; then
    echo "BLOCKED: $f ($reason)" >&2
    blocked=1
  fi
done

if [ "$blocked" -ne 0 ]; then
  echo "Remove these from the commit (git restore --staged <file>). Never bypass with --no-verify." >&2
  exit 1
fi
