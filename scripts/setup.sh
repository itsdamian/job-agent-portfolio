#!/usr/bin/env bash
# One-command setup: checks the computer, writes .env (secrets generated), helps with the Gmail
# sign-in, starts the stack and waits until it is healthy. Safe to run again: it only adds what is
# missing and never touches ./data.
#
#   scripts/setup.sh                 interactive (press Enter to accept a default)
#   scripts/setup.sh --yes           no questions: defaults plus JOBAGENT_SETUP_* variables
#
# Variables (all optional): JOBAGENT_SETUP_ANTHROPIC_API_KEY, _TIMEZONE, _INGEST_TIME,
# _EMBEDDING_MODE (full|light), _GMAIL_LABEL, _GMAIL_SENDER_DOMAINS, _GMAIL_CLIENT_SECRET (a path), _AUTH_PORT,
# _SKIP_GMAIL=1, _REAUTH=1, _NONINTERACTIVE=1, _WAIT_SECONDS, _SKIP_RESOURCE_CHECK=1.
# A key passed this way lives in your shell's environment: prefer the hidden prompt.
set -eo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
# shellcheck source=/dev/null
. "$ROOT/scripts/lib/common.sh"
# shellcheck source=/dev/null
. "$ROOT/scripts/lib/preflight.sh"
# shellcheck source=/dev/null
. "$ROOT/scripts/lib/env.sh"
# shellcheck source=/dev/null
. "$ROOT/scripts/lib/gmail.sh"
# shellcheck source=/dev/null
. "$ROOT/scripts/lib/start.sh"

NO_START=${JOBAGENT_SETUP_NO_START:-0}
while [ $# -gt 0 ]; do
  case "$1" in
    -y|--yes|--non-interactive) JOBAGENT_SETUP_NONINTERACTIVE=1 ;;
    --skip-gmail) JOBAGENT_SETUP_SKIP_GMAIL=1 ;;
    --reauth) JOBAGENT_SETUP_REAUTH=1 ;;
    --no-start) NO_START=1 ;;
    -h|--help) sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown option '$1'." "run scripts/setup.sh --help" ;;
  esac
  shift
done
export JOBAGENT_SETUP_NONINTERACTIVE JOBAGENT_SETUP_SKIP_GMAIL JOBAGENT_SETUP_REAUTH

printf '%sjob-agent setup%s\n' "$C_BOLD" "$C_OFF"

step "Checking this computer"
preflight_docker
preflight_project_clash
preflight_resources

step "Writing .env"
env_init
env_configure
env_commit

step "Checking the ports"
preflight_ports

if [ "$NO_START" = 1 ]; then
  info "stopping here (--no-start): .env is ready; run  docker compose up -d --build --wait  yourself"
  exit 0
fi

step "Building the app image"
docker compose build app

step "Connecting Gmail (read-only)"
gmail_step

step "Starting everything"
start_stack
check_config
print_done
