# shellcheck shell=bash
# Shared helpers for scripts/setup.sh. Written for bash 3.2 (macOS /bin/bash): no associative
# arrays, no ${var^^}, no mapfile, no `read -i`.

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
  C_RED=$'\033[31m'; C_GREEN=$'\033[32m'; C_YELLOW=$'\033[33m'; C_BOLD=$'\033[1m'; C_OFF=$'\033[0m'
else
  C_RED=""; C_GREEN=""; C_YELLOW=""; C_BOLD=""; C_OFF=""
fi

step_no=0
step() { step_no=$((step_no + 1)); printf '\n%s[%s] %s%s\n' "$C_BOLD" "$step_no" "$1" "$C_OFF"; }
info() { printf '    %s\n' "$1"; }
ok() { printf '    %s✓%s %s\n' "$C_GREEN" "$C_OFF" "$1"; }
warn() { printf '    %s!%s %s\n' "$C_YELLOW" "$C_OFF" "$1" >&2; }

# die "what went wrong" "what to do next" : both lines are for a person, never secrets.
die() {
  printf '\n%sSetup stopped:%s %s\n' "$C_RED" "$C_OFF" "$1" >&2
  if [ -n "${2:-}" ]; then printf 'Next step: %s\n' "$2" >&2; fi
  printf 'Run scripts/setup.sh again after that: it keeps what is already done and picks up here.\n' >&2
  exit 1
}

# Temporary files are registered here and removed on exit or interrupt, so a Ctrl-C never leaves
# a half-written .env behind (the real file is only replaced by an atomic rename at the end).
TMP_FILES=""
register_tmp() { TMP_FILES="$TMP_FILES $1"; }
SAVED_STTY=""
cleanup() {
  # A Ctrl-C during `IFS= read` can leave IFS empty in newer bash, which would stop the list below
  # from being split into files.
  local IFS=$' \t\n' f
  if [ -n "$SAVED_STTY" ]; then stty "$SAVED_STTY" 2>/dev/null || true; fi
  for f in $TMP_FILES; do rm -f "$f" 2>/dev/null || true; done
}
export ENV_COMMITTED=0
on_interrupt() {
  if [ "$ENV_COMMITTED" = 1 ]; then
    printf '\n\nInterrupted. Your .env is written and complete; run scripts/setup.sh again to continue.\n' >&2
  else
    printf '\n\nInterrupted. No changes were made to your .env.\n' >&2
  fi
  exit 130
}

# The Compose project name this folder will use: the environment, then .env, then the compose file.
compose_project_name() {
  local name="${COMPOSE_PROJECT_NAME:-}"
  [ -n "$name" ] || name="$(env_get COMPOSE_PROJECT_NAME)"
  if [ -z "$name" ] && [ -f "$ROOT/docker-compose.yml" ]; then
    name="$(sed -n 's/^name: *//p' "$ROOT/docker-compose.yml" | head -n 1)" || name=""
  fi
  printf '%s' "$name"
}
trap cleanup EXIT
trap on_interrupt INT TERM

# Non-interactive when asked to, or when there is no terminal to ask on.
is_interactive() {
  [ "${JOBAGENT_SETUP_NONINTERACTIVE:-0}" != 1 ] && [ -t 0 ]
}

# ask VAR "question" "default" : the answer lands in VAR. Priority: JOBAGENT_SETUP_<VAR> from the
# environment, then (if a person is there) a typed answer, then the default.
ask() {
  local var="$1" question="$2" default="$3" preset answer
  preset="$(printenv "JOBAGENT_SETUP_$var" 2>/dev/null || true)"
  if [ -n "$preset" ]; then
    printf -v "$var" '%s' "$preset"
    return
  fi
  if is_interactive; then
    if [ -n "$default" ]; then
      printf '    %s [%s]: ' "$question" "$default" >&2
    else
      printf '    %s: ' "$question" >&2
    fi
    IFS= read -r answer || answer=""
    printf -v "$var" '%s' "${answer:-$default}"
  else
    printf -v "$var" '%s' "$default"
  fi
}

# ask_secret VAR "question" : same, but typing is not shown and nothing is echoed or logged.
ask_secret() {
  local var="$1" question="$2" preset answer
  preset="$(printenv "JOBAGENT_SETUP_$var" 2>/dev/null || true)"
  if [ -n "$preset" ]; then
    printf -v "$var" '%s' "$preset"
    return
  fi
  if is_interactive; then
    # an interrupt during a hidden read can leave the terminal without echo (bash 3.2): remember it
    # (before the prompt is shown, so that what is typed right away is never echoed)
    SAVED_STTY="$(stty -g 2>/dev/null || true)"
    printf '    %s (hidden, Enter to skip): ' "$question" >&2
    IFS= read -r -s answer || answer=""
    if [ -n "$SAVED_STTY" ]; then stty "$SAVED_STTY" 2>/dev/null || true; fi
    SAVED_STTY=""
    printf '\n' >&2
    printf -v "$var" '%s' "$answer"
  else
    printf -v "$var" '%s' ""
  fi
}

# Random hex from the kernel's generator: 2*N characters.
random_hex() {
  od -An -N"$1" -tx1 /dev/urandom | tr -d ' \n'
}
