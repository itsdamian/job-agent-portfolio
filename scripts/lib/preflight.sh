# shellcheck shell=bash
# Checks that run before anything is written. Each failure says what is missing and what to do.

# Docker reports about 97% of the Docker Desktop setting, so the limits sit a little below 5 and 6 GiB.
MIN_DOCKER_MEM_MIB=4600   # a 5 GiB setting; the embedder alone is capped at 4 GiB
LIGHT_MIN_DOCKER_MEM_MIB=2700   # a 3 GiB setting; the light embedder is capped at 1.5 GiB
LIGHT_WARN_DOCKER_MEM_MIB=3700  # a 4 GiB setting
WARN_DOCKER_MEM_MIB=5700  # a 6 GiB setting
MIN_DISK_GIB=10           # images (~4 GB) and the embedding model (~2.3 GB) with some room

preflight_docker() {
  command -v docker >/dev/null 2>&1 ||
    die "Docker is not installed." \
        "install Docker Desktop (macOS, Windows) or Docker Engine with the Compose plugin (Linux): https://docs.docker.com/get-docker/"
  docker info >/dev/null 2>&1 ||
    die "Docker is installed but not running (or this user may not use it)." \
        "start Docker Desktop, or on Linux run the setup as a user in the 'docker' group"
  local compose_version
  compose_version="$(docker compose version --short 2>/dev/null || true)"
  [ -n "$compose_version" ] ||
    die "Docker Compose v2 is missing ('docker compose' does not work)." \
        "install the Compose plugin: https://docs.docker.com/compose/install/"
  case "${compose_version#v}" in
    1.*) die "Docker Compose $compose_version is too old." "upgrade to Compose v2 (the 'docker compose' command)" ;;
  esac
  ok "Docker is running (Compose $compose_version)"
}

# The compose file pins the project name, so a second checkout would take over the containers of
# the first (and mount its volumes). Refuse unless the running project is this very folder.
preflight_project_clash() {
  local name listing config dir mine
  name="$(compose_project_name)"
  [ -n "$name" ] || return 0
  listing="$(docker compose ls -a --format json 2>/dev/null || true)"
  # one project per line, then the one whose name is exactly ours (the quotes make it exact)
  config="$(printf '%s' "$listing" | sed 's/},{/}\
{/g' | grep -F "\"Name\":\"$name\"" | head -n 1 |
    sed -n 's/.*"ConfigFiles":"\([^",]*\).*/\1/p')" || config=""
  [ -n "$config" ] || return 0
  # a folder that no longer exists still owns the containers it started
  dir="$(cd "$(dirname "$config")" 2>/dev/null && pwd -P)" || dir="$(dirname "$config")"
  mine="$(cd "$ROOT" && pwd -P)"
  if [ -n "$dir" ] && [ "$dir" != "$mine" ]; then
    die "A Docker Compose project named '$name' already exists and belongs to another folder: $dir. Starting here would replace its containers and reuse its data volumes." \
        "give this copy its own name and ports in a .env of its own (cp .env.example .env), add the lines COMPOSE_PROJECT_NAME=jobagent2, WEB_HOST_PORT=8081, POSTGRES_HOST_PORT=5433, EMBEDDER_HOST_PORT=8002, then run scripts/setup.sh again (or run the setup from $dir)"
  fi
}

preflight_resources() {
  if [ "${JOBAGENT_SETUP_SKIP_RESOURCE_CHECK:-0}" = 1 ]; then
    warn "skipping the memory and disk checks (JOBAGENT_SETUP_SKIP_RESOURCE_CHECK=1)"
    return
  fi
  local mem_bytes mem_mib mem_gib free_kb free_gib tenths
  mem_bytes="$(docker info --format '{{.MemTotal}}' 2>/dev/null || echo 0)"
  case "$mem_bytes" in ''|*[!0-9]*) mem_bytes=0 ;; esac
  mem_mib=$((mem_bytes / 1048576))
  tenths=$((mem_mib * 10 / 1024))
  [ "$tenths" -ge 10 ] || tenths="0$tenths"
  mem_gib="${tenths%?}.${tenths#"${tenths%?}"}"
  local min="$MIN_DOCKER_MEM_MIB" comfortable="$WARN_DOCKER_MEM_MIB" want=6 cap="4 GiB"
  local mode="${JOBAGENT_SETUP_EMBEDDING_MODE:-}"
  if [ -z "$mode" ]; then
    case "$(env_get JOBAGENT_EMBEDDER_MODEL)" in *e5-small*) mode=light ;; esac
  fi
  if [ "$mode" = light ]; then
    min="$LIGHT_MIN_DOCKER_MEM_MIB" comfortable="$LIGHT_WARN_DOCKER_MEM_MIB" want=4 cap="1.5 GiB"
  fi
  if [ "$mem_bytes" -gt 0 ]; then
    if [ "$mem_mib" -lt "$min" ]; then
      local hint="give Docker at least $want GiB (Docker Desktop: Settings, Resources, Memory) and run again"
      [ "$mode" = light ] || hint="$hint, or use the light model: JOBAGENT_SETUP_EMBEDDING_MODE=light"
      die "Docker has only about ${mem_gib} GiB of memory; the embedder may use $cap on its own." "$hint"
    fi
    if [ "$mem_mib" -lt "$comfortable" ]; then
      warn "Docker has about ${mem_gib} GiB of memory; $want GiB or more is comfortable"
    else
      ok "Docker memory: about ${mem_gib} GiB"
    fi
  fi
  free_kb="$(df -Pk "$ROOT" 2>/dev/null | awk 'NR==2 {print $4}')"
  case "$free_kb" in ''|*[!0-9]*) free_kb=0 ;; esac
  free_gib=$((free_kb / 1048576))
  if [ "$free_kb" -gt 0 ] && [ "$free_gib" -lt "$MIN_DISK_GIB" ]; then
    die "Only about ${free_gib} GiB of disk is free here; the images and the embedding model need about ${MIN_DISK_GIB} GiB." \
        "free some disk space (or run 'docker system prune' if you no longer need old images)"
  fi
  ok "Free disk: about ${free_gib} GiB"
}

# True when something already listens on 127.0.0.1:PORT (a plain connection attempt; bash 3.2
# can do this without extra tools).
port_in_use() {
  (exec 3<>"/dev/tcp/127.0.0.1/$1") >/dev/null 2>&1
}

# This project's own containers may hold the ports on a re-run; that is fine.
own_stack_running() {
  [ -n "$(docker compose ps --status running -q 2>/dev/null || true)" ]
}

preflight_ports() {
  if own_stack_running; then
    ok "this project is already running; its ports are in use by it"
    return
  fi
  local pair name port busy=""
  for pair in "POSTGRES_HOST_PORT:5432" "WEB_HOST_PORT:8080" "EMBEDDER_HOST_PORT:8001"; do
    name="${pair%%:*}"
    # like docker compose, a variable in the environment wins over .env
    port="$(printenv "$name" 2>/dev/null || true)"
    [ -n "$port" ] || port="$(env_get "$name")"
    port="${port:-${pair##*:}}"
    if port_in_use "$port"; then
      busy="$busy $name=$port"
      warn "port $port ($name) is already in use on this computer"
    fi
  done
  [ -z "$busy" ] ||
    die "Some ports this project publishes are taken:$busy." \
        "stop what uses them, or set a different number in .env (for example WEB_HOST_PORT=8081) and run again"
  ok "the ports are free"
}
