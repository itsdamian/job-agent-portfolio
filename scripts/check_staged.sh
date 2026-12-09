#!/usr/bin/env bash
# Refuses to commit files that hold real credentials or personal data (spec R8.6).
# Usage: check_staged.sh [path ...]   (no args: checks what is staged)
# Works on macOS's bash 3.2: no ${var,,}, no mapfile.
set -euo pipefail

files=()
if [ "$#" -gt 0 ]; then
  files=("$@")
else
  # -z and core.quotepath=off: paths with CJK or other non-ASCII characters stay intact.
  while IFS= read -r -d '' f; do files+=("$f"); done \
    < <(git -c core.quotepath=off diff --cached --name-only --diff-filter=ACMR -z)
fi

lower() { printf '%s' "$1" | tr '[:upper:]' '[:lower:]'; }

blocked=0
for f in ${files[@]+"${files[@]}"}; do
  # macOS filesystems are case-insensitive by default, so ".ENV" and "Data/" are the same files.
  path="$(lower "${f#./}")"
  reason=""

  case "$path" in
    data|data/*) reason="data/ holds real experience, contacts and tokens" ;;
  esac

  # Every path component is checked, so ".env/foo" is caught as well as "a/.env".
  old_ifs="$IFS"; IFS='/'
  # shellcheck disable=SC2086  # splitting on "/" is the point
  set -- $path
  IFS="$old_ifs"
  for part in "$@"; do
    case "$part" in
      .env.example) ;;
      .env|.env.*|.envrc) reason="environment file with real keys" ;;
      client_secret*) reason="Google OAuth client secret" ;;
      *token*.json*|*token*.pickle|*token*.pkl) reason="OAuth/API token file" ;;
      *credentials*.json*|*credentials*.yml|*credentials*.yaml) reason="credentials file" ;;
      service*account*.json*|secrets.json|secrets.yml|secrets.yaml) reason="secrets file" ;;
    esac
  done

  if [ -n "$reason" ]; then
    echo "BLOCKED: $f ($reason)" >&2
    blocked=1
  fi
done

if [ "$blocked" -ne 0 ]; then
  echo "Remove these from the commit (git restore --staged <file>). Never bypass with --no-verify." >&2
  exit 1
fi
