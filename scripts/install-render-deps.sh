#!/usr/bin/env bash
# Install the Typst CLI and the Noto Sans TC fonts the resume PDF needs, on a Linux host (CI
# runners, a fork's server). The versions and sha256 checksums are read from the Dockerfile, so
# there is one place to bump them. On macOS use `brew install typst` and copy the two .otf files
# (see README); this script refuses to run there.
#
#   scripts/install-render-deps.sh            # to ~/.local/bin and ~/.cache/jobagent-fonts
#   PREFIX=/opt/jobagent scripts/install-render-deps.sh
#
# In GitHub Actions it also puts typst on PATH and sets JOBAGENT_FONT_DIR for later steps.
set -euo pipefail

cd "$(dirname "$0")/.."
dockerfile="Dockerfile"
prefix="${PREFIX:-$HOME/.local}"
font_dir="${JOBAGENT_FONT_DIR:-$HOME/.cache/jobagent-fonts/noto-sans-tc}"

[ "$(uname -s)" = Linux ] || { echo "Linux only (macOS: brew install typst)" >&2; exit 1; }
case "$(uname -m)" in
  x86_64) arch=amd64 ;;
  aarch64 | arm64) arch=arm64 ;;
  *) echo "unsupported architecture $(uname -m)" >&2; exit 1 ;;
esac

typst_version="$(sed -n 's/^ARG TYPST_VERSION=//p' "$dockerfile")"
commit="$(sed -n 's/^ARG NOTO_CJK_COMMIT=//p' "$dockerfile")"
[ -n "$typst_version" ] && [ -n "$commit" ] || { echo "cannot read versions from $dockerfile" >&2; exit 1; }

# The checksum on the first line after "FROM ... AS typst-<arch>" that has one.
typst_sha="$(awk -v stage="AS typst-$arch" '
  index($0, stage) { found = 1; next }
  found && match($0, /sha256:[0-9a-f]{64}/) { print substr($0, RSTART + 7, 64); exit }' "$dockerfile")"
case "$arch" in amd64) triple=x86_64 ;; arm64) triple=aarch64 ;; esac

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

fetch() { # url sha256 destination
  curl -fsSL --retry 3 -o "$3" "$1"
  echo "$2  $3" | sha256sum -c --quiet - || { echo "checksum mismatch for $1" >&2; exit 1; }
}

echo "typst $typst_version ($arch)"
fetch "https://github.com/typst/typst/releases/download/v${typst_version}/typst-${triple}-unknown-linux-musl.tar.xz" \
  "$typst_sha" "$work/typst.tar.xz"
mkdir -p "$work/typst" "$prefix/bin"
tar -xJf "$work/typst.tar.xz" -C "$work/typst"
install -m 0755 "$work"/typst/*/typst "$prefix/bin/typst"
"$prefix/bin/typst" --version | grep -qx "typst ${typst_version} .*"

echo "Noto Sans TC (commit ${commit:0:7})"
mkdir -p "$font_dir"
# "ADD --checksum=sha256:<hash> \" is followed by the line with the file's path in the repository.
awk '
  match($0, /sha256:[0-9a-f]{64}/) { hash = substr($0, RSTART + 7, 64); next }
  hash != "" { print hash, $1; hash = "" }' "$dockerfile" |
  while read -r hash path; do
    case "$path" in
      *NotoSansTC-Regular.otf | *NotoSansTC-Bold.otf) ;;
      *) continue ;;
    esac
    name="$(basename "$path")"
    fetch "https://raw.githubusercontent.com/notofonts/noto-cjk/${commit}/${path#*NOTO_CJK_RAW\}/}" \
      "$hash" "$font_dir/$name"
  done
[ -s "$font_dir/NotoSansTC-Regular.otf" ] && [ -s "$font_dir/NotoSansTC-Bold.otf" ] ||
  { echo "fonts were not installed" >&2; exit 1; }

echo "installed: $prefix/bin/typst, $font_dir"
if [ -n "${GITHUB_PATH:-}" ]; then echo "$prefix/bin" >>"$GITHUB_PATH"; fi
if [ -n "${GITHUB_ENV:-}" ]; then echo "JOBAGENT_FONT_DIR=$font_dir" >>"$GITHUB_ENV"; fi
echo "add to your shell:  export PATH=\"$prefix/bin:\$PATH\" JOBAGENT_FONT_DIR=\"$font_dir\""
