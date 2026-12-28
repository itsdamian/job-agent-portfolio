# shellcheck shell=bash
# Everything about .env: fill in only what is missing, never overwrite what the person set, never
# print a secret. The file is rebuilt in a temporary file next to it and swapped in with one rename.

FULL_MODEL="BAAI/bge-m3"
FULL_REVISION="5617a9f61b028005a4858fdac845db406aefb181"
LIGHT_MODEL="intfloat/multilingual-e5-small"
LIGHT_REVISION="614241f622f53c4eeff9890bdc4f31cfecc418b3"

ENV_FILE=""
ENV_TEMPLATE=""
ENV_STAGE=""        # the file being prepared
ENV_FRESH=0
OLD_UMASK=022

env_init() {
  ENV_FILE="$ROOT/.env"
  ENV_TEMPLATE="$ROOT/.env.example"
  [ -f "$ENV_TEMPLATE" ] || die ".env.example is missing from $ROOT." "run the setup from the root of a complete clone"
  OLD_UMASK="$(umask)"
  umask 077
  ENV_STAGE="$(mktemp "$ROOT/.env.setup.XXXXXX")"
  register_tmp "$ENV_STAGE"
  if [ -f "$ENV_FILE" ]; then
    cat "$ENV_FILE" >"$ENV_STAGE"
  else
    ENV_FRESH=1
    # keys this script asks for or generates are dropped from the copy, so they count as missing
    grep -v -E '^(POSTGRES_PASSWORD|JOBAGENT_DATABASE_URL|JOBAGENT_API_TOKEN|ANTHROPIC_API_KEY|JOBAGENT_TIMEZONE|JOBAGENT_INGEST_TIME|JOBAGENT_GMAIL_LABEL|JOBAGENT_GMAIL_SENDER_DOMAINS|JOBAGENT_UID|JOBAGENT_GID)=' \
      "$ENV_TEMPLATE" >"$ENV_STAGE" || true
  fi
}

# The last value of KEY in .env (the file as it will be), empty when absent. No shell evaluation.
env_get() {
  local file=""
  # the file being prepared; after it is swapped in, .env; before any .env exists, the template
  if [ -n "$ENV_STAGE" ] && [ -f "$ENV_STAGE" ]; then
    file="$ENV_STAGE"
  elif [ -f "$ROOT/.env" ]; then
    file="$ROOT/.env"
  elif [ -f "$ROOT/.env.example" ]; then
    file="$ROOT/.env.example"
  fi
  [ -n "$file" ] || return 0
  sed -n "s/^$1=//p" "$file" | tail -n 1
}

# env_fill KEY VALUE : set KEY only when it is missing or empty. Returns 0 when it changed.
env_fill() {
  local key="$1" value="$2" current
  case "$value" in *$'\n'*|*$'\r'*) die "a value for $key contains a line break." "remove the line break and run again" ;; esac
  current="$(sed -n "s/^$key=//p" "$ENV_STAGE" | tail -n 1)"
  [ -z "$current" ] || return 1
  [ -n "$value" ] || return 1
  local tmp
  tmp="$(mktemp "$ROOT/.env.setup.XXXXXX")"
  register_tmp "$tmp"
  if grep -q "^$key=" "$ENV_STAGE"; then
    # replace the (empty) assignment; the value travels through the environment, so no quoting issue
    VALUE="$value" awk -v key="$key" 'BEGIN { FS = OFS = "=" }
      $1 == key { print key "=" ENVIRON["VALUE"]; next } { print }' "$ENV_STAGE" >"$tmp"
  else
    cat "$ENV_STAGE" >"$tmp"
    printf '%s=%s\n' "$key" "$value" >>"$tmp"
  fi
  mv "$tmp" "$ENV_STAGE"
  return 0
}

# Is this value one that must be replaced (empty, or the template's placeholder)?
env_needs() {
  local v
  v="$(env_get "$1")"
  [ -z "$v" ] || [ "$v" = "change-me" ]
}

env_force() { # KEY VALUE : replace even a placeholder (the template's change-me)
  local tmp
  tmp="$(mktemp "$ROOT/.env.setup.XXXXXX")"
  register_tmp "$tmp"
  VALUE="$2" awk -v key="$1" 'BEGIN { FS = OFS = "=" }
    $1 == key { print key "=" ENVIRON["VALUE"]; seen = 1; next } { print }
    END { if (!seen) print key "=" ENVIRON["VALUE"] }' "$ENV_STAGE" >"$tmp"
  mv "$tmp" "$ENV_STAGE"
}

detect_timezone() {
  local link tz
  if [ -n "${TZ:-}" ] && [ -f "/usr/share/zoneinfo/$TZ" ]; then printf '%s' "$TZ"; return; fi
  link="$(readlink /etc/localtime 2>/dev/null || true)"
  tz="${link##*zoneinfo/}"
  if [ -n "$tz" ] && [ "$tz" != "$link" ]; then printf '%s' "$tz"; return; fi
  if [ -f /etc/timezone ]; then tr -d ' \n' </etc/timezone; return; fi
  printf 'Asia/Taipei'
}

valid_time() { printf '%s' "$1" | grep -Eq '^([01][0-9]|2[0-3]):[0-5][0-9]$'; }
valid_label() { printf '%s' "$1" | grep -Eq '^[A-Za-z0-9_-]+$'; }
valid_domains() { printf '%s' "$1" | grep -Eq '^[A-Za-z0-9.-]+(,[A-Za-z0-9.-]+)*$'; }

ask_valid() { # VAR question default validator "what a good answer looks like"
  local var="$1" question="$2" default="$3" check="$4" hint="$5" tries=0
  while :; do
    ask "$var" "$question" "$default"
    if "$check" "${!var}"; then return; fi
    tries=$((tries + 1))
    if ! is_interactive || [ "$tries" -ge 3 ] || [ -n "$(printenv "JOBAGENT_SETUP_$var" 2>/dev/null || true)" ]; then
      die "'${!var}' is not valid for $var ($hint)." "give a valid value and run again"
    fi
    warn "not valid ($hint); try again"
  done
}

env_configure() {
  # upper-case names: ask() looks for JOBAGENT_SETUP_<NAME> in the environment first
  local password port db user url TIMEZONE INGEST_TIME GMAIL_LABEL GMAIL_SENDER_DOMAINS ANTHROPIC_API_KEY

  # secrets: generated, never asked for
  if env_needs POSTGRES_PASSWORD; then
    env_guard_old_database
    env_force POSTGRES_PASSWORD "$(random_hex 24)"
  fi
  user="$(env_get POSTGRES_USER)"; user="${user:-jobagent}"
  db="$(env_get POSTGRES_DB)"; db="${db:-jobagent}"
  port="$(env_get POSTGRES_HOST_PORT)"; port="${port:-5432}"
  password="$(env_get POSTGRES_PASSWORD)"
  url="postgresql+psycopg://$user:$password@127.0.0.1:$port/$db"
  # the host-side URL follows the password; replace only a missing value or the template's placeholder
  case "$(env_get JOBAGENT_DATABASE_URL)" in ''|*change-me*) env_force JOBAGENT_DATABASE_URL "$url" ;; esac
  if env_needs JOBAGENT_API_TOKEN; then env_fill JOBAGENT_API_TOKEN "$(random_hex 24)" || true; fi

  # Linux: containers write ./data as you
  if [ "$ENV_FRESH" = 1 ] && [ "$(uname -s)" = Linux ]; then
    env_fill JOBAGENT_UID "$(id -u)" || true
    env_fill JOBAGENT_GID "$(id -g)" || true
  fi

  # asked: only what is missing (every key on a fresh .env), each with a default
  if env_needs JOBAGENT_TIMEZONE; then
    ask_valid TIMEZONE "Time zone for the daily import" "$(detect_timezone)" valid_tz "an IANA name such as Asia/Taipei"
    env_fill JOBAGENT_TIMEZONE "$TIMEZONE" || true
  fi
  if env_needs JOBAGENT_INGEST_TIME; then
    ask_valid INGEST_TIME "Time of day for the import (HH:MM)" "06:30" valid_time "24-hour HH:MM"
    env_fill JOBAGENT_INGEST_TIME "$INGEST_TIME" || true
  fi
  if env_needs JOBAGENT_GMAIL_LABEL; then
    ask_valid GMAIL_LABEL "Gmail label that holds your job alerts" "job-alerts" valid_label "letters, digits, - and _"
    env_fill JOBAGENT_GMAIL_LABEL "$GMAIL_LABEL" || true
  fi
  if env_needs JOBAGENT_GMAIL_SENDER_DOMAINS; then
    ask_valid GMAIL_SENDER_DOMAINS "Sender domains to read (comma separated)" "linkedin.com,indeed.com" valid_domains "domain names separated by commas"
    env_fill JOBAGENT_GMAIL_SENDER_DOMAINS "$GMAIL_SENDER_DOMAINS" || true
  fi
  if env_needs ANTHROPIC_API_KEY; then
    ask_secret ANTHROPIC_API_KEY "Anthropic API key (needed for reasons, assessment and resumes)"
    if [ -n "$ANTHROPIC_API_KEY" ]; then
      case "$ANTHROPIC_API_KEY" in sk-ant-*) ;; *) warn "that does not look like an Anthropic key (sk-ant-...); saved anyway" ;; esac
      env_fill ANTHROPIC_API_KEY "$ANTHROPIC_API_KEY" || true
    else
      warn "no Anthropic key: the daily list and scores work, AI reasons and resumes stay off until you set ANTHROPIC_API_KEY in .env"
    fi
    ANTHROPIC_API_KEY=""
  fi

  env_embedding_mode
}

# Which embedding model: asked once, on a fresh .env. An existing .env is only changed when
# JOBAGENT_SETUP_EMBEDDING_MODE says so.
env_embedding_mode() {
  local EMBEDDING_MODE before
  if [ "$ENV_FRESH" != 1 ] && [ -z "${JOBAGENT_SETUP_EMBEDDING_MODE:-}" ]; then return 0; fi
  ask_valid EMBEDDING_MODE "Embedding model: full (BGE-M3, about 4 GB of memory) or light (multilingual-e5-small, under 1.5 GB)" "full" valid_mode "full or light"
  before="$(env_get JOBAGENT_EMBEDDER_MODEL)"
  if [ "$EMBEDDING_MODE" = light ]; then
    env_force JOBAGENT_EMBEDDER_MODEL "$LIGHT_MODEL"
    env_force JOBAGENT_EMBEDDER_MODEL_REVISION "$LIGHT_REVISION"
    env_force JOBAGENT_EMBEDDER_QUERY_PREFIX '"query: "'
    env_force JOBAGENT_EMBEDDER_PASSAGE_PREFIX '"passage: "'
    env_force JOBAGENT_EMBEDDER_MEM_LIMIT 1536m
  elif [ "$before" = "$LIGHT_MODEL" ]; then
    env_force JOBAGENT_EMBEDDER_MODEL "$FULL_MODEL"
    env_force JOBAGENT_EMBEDDER_MODEL_REVISION "$FULL_REVISION"
    env_force JOBAGENT_EMBEDDER_QUERY_PREFIX ""
    env_force JOBAGENT_EMBEDDER_PASSAGE_PREFIX ""
    env_force JOBAGENT_EMBEDDER_MEM_LIMIT 4g
  else
    return 0
  fi
  if [ "$ENV_FRESH" != 1 ] && [ "$before" != "$(env_get JOBAGENT_EMBEDDER_MODEL)" ]; then
    warn "the embedding model changed: if experience is already imported, run 'docker compose exec app jobagent embeddings rebuild --confirm' once the services are up"
  fi
}

valid_mode() { case "$1" in full|light) return 0 ;; *) return 1 ;; esac; }

valid_tz() {
  [ -f "/usr/share/zoneinfo/$1" ] || [ ! -d /usr/share/zoneinfo ]
}

# Swap the prepared file in, atomically and readable only by you. Nothing changes when there is
# nothing new, so a second run leaves the file (and its timestamp) alone.
# A database volume made by an earlier run keeps its old password: a new one would lock the app out.
env_guard_old_database() {
  local volume
  volume="$(compose_project_name)_pgdata"
  if docker volume ls -q 2>/dev/null | grep -qx "$volume"; then
    die "The database volume '$volume' already exists, and .env has no real password for it (empty or the template's change-me counts as none). A new password would lock the app out of it." \
        "if this is a second copy of the project, give it its own name and ports in .env (COMPOSE_PROJECT_NAME=jobagent2, WEB_HOST_PORT=8081, ...) so it does not share that database; if the volume is yours, put its password in .env as POSTGRES_PASSWORD=...; delete it (docker volume rm $volume) only if that database is disposable"
  fi
}

env_commit() {
  chmod 600 "$ENV_STAGE"
  if [ -f "$ENV_FILE" ] && cmp -s "$ENV_STAGE" "$ENV_FILE"; then
    chmod 600 "$ENV_FILE"
    ok ".env already complete (nothing changed)"
    export ENV_COMMITTED=1
    umask "$OLD_UMASK"
    return
  fi
  local created=0
  [ -f "$ENV_FILE" ] || created=1
  mv "$ENV_STAGE" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  export ENV_COMMITTED=1
  umask "$OLD_UMASK"
  if [ "$created" = 1 ]; then ok ".env created (readable only by you; secrets generated)"; else ok ".env updated: only missing values were added"; fi
}
