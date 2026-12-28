#!/usr/bin/env bash
# CI entry point, shared by GitHub Actions and local runs (plan D13, R15).
#
#   scripts/ci.sh            # checks + frontend + lint-ci + compose
#   scripts/ci.sh checks     # uv sync, ruff, import-linter, pytest
#   scripts/ci.sh compose    # postgres + app from environment variables only
#   scripts/ci.sh frontend   # npm ci, tsc -b, lint, test, build (needs Node, see frontend/package.json engines)
#   scripts/ci.sh e2e        # the built front end in a real browser (Playwright, api mocked)
#   scripts/ci.sh secrets    # gitleaks over the whole git history (needs a full clone, not --depth 1)
#   scripts/ci.sh lint-ci    # actionlint (workflows) + shellcheck (scripts), in containers
#
# CI defaults to true, so integration tests FAIL (not skip) when Docker is unavailable.
# Set CI=false to let them skip on a machine without Docker.
set -euo pipefail

cd "$(dirname "$0")/.."
export CI="${CI:-true}"

step() { printf '\n==> %s\n' "$*"; }

# Linters run from pinned images, so no host install is needed.
ACTIONLINT_IMAGE="rhysd/actionlint:1.7.12@sha256:b1934ee5f1c509618f2508e6eb47ee0d3520686341fec936f3b79331f9315667"
GITLEAKS_IMAGE="zricethezav/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f"
SHELLCHECK_IMAGE="koalaman/shellcheck:v0.11.0@sha256:61862eba1fcf09a484ebcc6feea46f1782532571a34ed51fedf90dd25f925a8d"

run_checks() {
  step "uv sync --frozen"
  uv sync --frozen
  step "ruff check"
  uv run ruff check .
  step "ruff format --check"
  uv run ruff format --check .
  step "import-linter"
  uv run lint-imports
  step "README lists the environment variables the program reads"
  uv run python scripts/check_env_table.py
  step "pytest (CI=$CI)"
  uv run pytest
}

run_frontend() {
  # Node itself comes from the environment: CI pins it with actions/setup-node, locally use
  # the version in frontend/package.json "engines" (npm ci warns when it differs).
  step "frontend: npm ci"
  npm --prefix frontend ci
  step "frontend: tsc -b"
  (cd frontend && npx --no-install tsc -b)
  step "frontend: npm run lint"
  npm --prefix frontend run lint
  step "frontend: npm test"
  npm --prefix frontend test
  step "frontend: npm run build"
  npm --prefix frontend run build
}

# Start postgres + app in a clean environment: no .env file (--env-file /dev/null), no
# inherited shell variables (env -i), its own project name and a random host port, so it
# neither depends on nor disturbs a local dev stack. The embedder is not started (model ~2.3 GB).
# Globals (not locals): the EXIT trap runs after run_compose has returned.
COMPOSE_CMD=()
CI_DATA_DIR=""

# Leaves nothing behind: containers, volumes, the locally built app image, the temp data dir.
cleanup_compose() {
  if [ "${#COMPOSE_CMD[@]}" -gt 0 ]; then
    step "compose down -v --rmi local"
    "${COMPOSE_CMD[@]}" down -v --remove-orphans --rmi local >/dev/null 2>&1 || true
  fi
  if [ -n "$CI_DATA_DIR" ]; then
    rm -rf "$CI_DATA_DIR"
  fi
}

run_compose() {
  local project="jobagent-ci-$$"
  local password
  password="$(openssl rand -hex 24)"
  CI_DATA_DIR="$(mktemp -d)"
  trap cleanup_compose EXIT
  local -a clean_env=(
    env -i
    "PATH=$PATH"
    "HOME=$HOME"
    ${DOCKER_HOST:+"DOCKER_HOST=$DOCKER_HOST"}
    ${DOCKER_CONFIG:+"DOCKER_CONFIG=$DOCKER_CONFIG"}
    "POSTGRES_PASSWORD=$password"
    "POSTGRES_HOST_PORT=0"
    "JOBAGENT_HOST_DATA_DIR=$CI_DATA_DIR"
    "JOBAGENT_UID=$(id -u)"
    "JOBAGENT_GID=$(id -g)"
  )
  COMPOSE_CMD=("${clean_env[@]}" docker compose --env-file /dev/null -p "$project")
  local -a compose=("${COMPOSE_CMD[@]}")

  step "compose up postgres app ($project, env vars only)"
  "${compose[@]}" up -d --build --wait postgres app
  step "jobagent config check"
  "${compose[@]}" exec -T app jobagent config check
  # The one-shot migrate service must bring a fresh database up to date by itself: api and
  # worker wait for it, so the worker never starts against missing tables.
  step "compose up api worker web (migrate runs first, on a fresh database)"
  "${compose[@]}" up -d --build --wait api web worker
  step "migrate service ran and exited 0"
  migrate_id="$("${compose[@]}" ps -a -q migrate)"
  [ "$(docker inspect -f '{{.State.ExitCode}}' "$migrate_id")" = 0 ]
  step "worker started without restarting"
  [ "$(docker inspect -f '{{.RestartCount}}' "$("${compose[@]}" ps -q worker)")" = 0 ]
  step "jobagent db upgrade (idempotent)"
  "${compose[@]}" exec -T app jobagent db upgrade
  step "web proxies /api to the api (healthz and /api/jobs through nginx)"
  web_port="$("${compose[@]}" port web 8080 | sed 's/.*://')"
  curl -fsS "http://127.0.0.1:${web_port}/api/healthz" | grep -q '"ok"'
  curl -fsS "http://127.0.0.1:${web_port}/api/jobs" | grep -q '"jobs"'
  step "web serves the built frontend; assets load with the right type, no inline content"
  index="$(curl -fsS "http://127.0.0.1:${web_port}/")"
  printf '%s' "$index" | grep -q '<div id="root">'
  # A Vite build references /assets/index-<hash>.js and .css; the source index.html has /src/main.tsx.
  if printf '%s' "$index" | grep -q '/src/main.tsx'; then echo "FAIL: / is the unbuilt index.html" >&2; exit 1; fi
  # The CSP has no 'unsafe-inline': any inline script, style block or style attribute would be blocked.
  if printf '%s' "$index" | grep -qiE '<script(>| [^>]*)?>[^<]|<script>|<style|style='; then
    echo "FAIL: index.html has inline script or style, which the CSP blocks" >&2; exit 1
  fi
  asset_paths="$(printf '%s' "$index" | grep -oE '/assets/[A-Za-z0-9._-]+\.(js|css)' | sort -u)"
  printf '%s\n' "$asset_paths" | grep -q '\.js$'
  printf '%s\n' "$asset_paths" | grep -q '\.css$'
  for asset in $asset_paths; do
    asset_headers="$(curl -fsS -D - -o /dev/null "http://127.0.0.1:${web_port}${asset}" | tr -d '\r')"
    case "$asset" in
      *.js) want='content-type: \(text\|application\)/javascript' ;;
      *.css) want='content-type: text/css' ;;
    esac
    printf '%s\n' "$asset_headers" | grep -qi "$want" || { echo "FAIL: $asset has the wrong content type" >&2; exit 1; }
  done
  # A missing asset is a 404, not index.html served as a script.
  [ "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:${web_port}/assets/missing.js")" = 404 ]
  step "security headers on / and /api/healthz"
  for path in / /api/healthz; do
    headers="$(curl -fsS -D - -o /dev/null "http://127.0.0.1:${web_port}${path}" | tr -d '\r')"
    for h in 'x-content-type-options: nosniff' 'x-frame-options: DENY' \
             'referrer-policy: no-referrer' "content-security-policy: default-src 'self'"; do
      printf '%s\n' "$headers" | grep -qiF "$h" || { echo "FAIL: $path lacks '$h'" >&2; exit 1; }
    done
  done
  step "index.html is revalidated, so an upgrade reaches open browsers"
  curl -fsS -D - -o /dev/null "http://127.0.0.1:${web_port}/" | grep -qi '^cache-control: no-cache'
  step "worker log shows the next run time"
  for _ in $(seq 1 30); do
    "${compose[@]}" logs worker 2>&1 | grep -q 'worker started; daily import at .* next run ' && break
    sleep 1
  done
  "${compose[@]}" logs worker 2>&1 | grep 'worker started; daily import at .* next run '
  step "prompt library loads in the app container"
  "${compose[@]}" exec -T app python -c \
    "from jobagent.llm import prompt_library; from jobagent.settings import load_llm_settings; print('prompts:', prompt_library(load_llm_settings()).names())"
  # CI runners have no typst on the host, so this is where the pinned binary gets exercised.
  # COMPOSE_PROJECT_NAME / COMPOSE_ENV_FILES are the env-var forms of -p / --env-file.
  step "typst smoke test in the app container"
  "${clean_env[@]}" "COMPOSE_PROJECT_NAME=$project" "COMPOSE_ENV_FILES=/dev/null" \
    scripts/smoke-typst.sh
}

run_lint_ci() {
  step "actionlint"
  docker run --rm -v "$PWD:/repo:ro" -w /repo "$ACTIONLINT_IMAGE" -no-color
  step "shellcheck scripts/*.sh scripts/lib/*.sh"
  docker run --rm -v "$PWD:/mnt:ro" "$SHELLCHECK_IMAGE" scripts/*.sh scripts/lib/*.sh
}

run_secrets() {
  step "gitleaks (all refs, full history)"
  docker run --rm -v "$PWD:/repo:ro" "$GITLEAKS_IMAGE" git /repo \
    --config /repo/.gitleaks.toml --redact --no-banner --log-opts="--all"
}

run_e2e() {
  step "e2e: npm ci and Chromium"
  npm --prefix frontend ci
  # --with-deps installs system packages with sudo: only on the CI runner
  (cd frontend && npx --no-install playwright install ${GITHUB_ACTIONS:+--with-deps} chromium)
  step "e2e: layout at 360 and 1280 px, swipe gestures"
  npm --prefix frontend run e2e
}

case "${1:-all}" in
  checks) run_checks ;;
  frontend) run_frontend ;;
  compose) run_compose ;;
  lint-ci) run_lint_ci ;;
  secrets) run_secrets ;;
  e2e) run_e2e ;;
  all) run_checks; run_frontend; run_e2e; run_lint_ci; run_secrets; run_compose ;;
  *) echo "usage: $0 [checks|frontend|e2e|compose|lint-ci|secrets|all]" >&2; exit 2 ;;
esac

step "OK"
