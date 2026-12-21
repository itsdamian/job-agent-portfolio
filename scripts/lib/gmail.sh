# shellcheck shell=bash
# Gmail authorisation (read-only). The OAuth client file comes from the person's own Google Cloud
# project; the login page is served by a container on a fixed port that is published to this
# computer, so the browser here can finish the sign-in.

AUTH_PORT="${JOBAGENT_SETUP_AUTH_PORT:-8765}"

gmail_instructions() {
  cat <<TXT
    To read your job-alert emails the app needs read-only access to your Gmail:

      1. Open https://console.cloud.google.com/ and create (or choose) a project.
      2. APIs & Services > Library: enable "Gmail API".
      3. APIs & Services > OAuth consent screen: type "External", add yourself as a test user.
      4. APIs & Services > Credentials > Create credentials > OAuth client ID,
         application type "Desktop app". Download the JSON file.
      5. Save that file as  data/client_secret.json  in this folder.

    The app only asks for the gmail.readonly permission and checks the result.
TXT
}

# The folder the containers mount as /app/data (JOBAGENT_HOST_DATA_DIR, default ./data).
host_data_dir() {
  local d="${JOBAGENT_HOST_DATA_DIR:-}"
  [ -n "$d" ] || d="$(env_get JOBAGENT_HOST_DATA_DIR)"
  [ -n "$d" ] || d="./data"
  case "$d" in /*) ;; *) d="$ROOT/${d#./}" ;; esac
  printf '%s' "$d"
}

# A client file given by path from elsewhere is copied into the data folder: only that folder is
# visible inside the container.
stage_client_secret() {
  local src="${JOBAGENT_SETUP_GMAIL_CLIENT_SECRET:-}" data named
  [ -n "$src" ] || return 0
  [ -f "$src" ] || die "JOBAGENT_SETUP_GMAIL_CLIENT_SECRET points at '$src', which is not a file." "fix the path or unset it"
  data="$(host_data_dir)"
  mkdir -p "$data"
  case "$(basename "$src")" in client_secret*.json) named=1 ;; *) named=0 ;; esac
  if [ "$(cd "$(dirname "$src")" && pwd -P)" != "$(cd "$data" && pwd -P)" ] || [ "$named" = 0 ]; then
    if [ -e "$data/client_secret.json" ]; then
      warn "$data/client_secret.json already exists; using it, not $src"
    else
      cp "$src" "$data/client_secret.json" && chmod 600 "$data/client_secret.json"
      ok "copied the OAuth client file into the data folder as client_secret.json"
    fi
  fi
}

# The OAuth client file: client_secret.json, or any client_secret*.json, in the data folder.
find_client_secret() {
  local f data
  data="$(host_data_dir)"
  for f in "$data"/client_secret.json "$data"/client_secret*.json; do
    if [ -f "$f" ]; then printf '%s' "$f"; return; fi
  done
}

gmail_fallback() {
  cat >&2 <<TXT

    Gmail is not authorised yet. The rest of the app works without it (the list stays empty
    and the home page says Gmail needs authorising). To finish later, pick one:

      A. In a container, again:   scripts/setup.sh
      B. On this computer (needs uv):
           uv sync
           JOBAGENT_GMAIL_CLIENT_SECRET_FILE=data/client_secret.json uv run jobagent gmail auth
         then run  scripts/setup.sh  again. It will find data/gmail_token.json.
      C. Authorise on another computer with B and copy the resulting gmail_token.json into
         data/ here (keep it private: it can read your mail).
TXT
}

GMAIL_CHECK_OUTPUT=""
gmail_verify_token() {
  GMAIL_CHECK_OUTPUT="$(docker compose run --rm -T app jobagent gmail check 2>&1)"
}

gmail_step() {
  if [ "${JOBAGENT_SETUP_SKIP_GMAIL:-0}" = 1 ]; then
    warn "skipping Gmail (JOBAGENT_SETUP_SKIP_GMAIL=1)"
    return
  fi
  local data
  data="$(host_data_dir)"
  mkdir -p "$data"
  stage_client_secret
  if [ -f "$data/gmail_token.json" ] && [ "${JOBAGENT_SETUP_REAUTH:-0}" != 1 ]; then
    if gmail_verify_token; then
      ok "Gmail token found and it can only read mail (gmail.readonly)"
      return
    fi
    [ -z "$GMAIL_CHECK_OUTPUT" ] || printf '%s\n' "$GMAIL_CHECK_OUTPUT" | sed 's/^/    /' >&2
    die "Could not confirm that data/gmail_token.json is a usable read-only token (see the message above)." \
        "if the message says the token is wrong or too broad, delete it and run this script again to authorise afresh; otherwise fix what it names (for example start Docker) and run again"
  fi

  local client
  client="$(find_client_secret)"
  if [ -z "$client" ]; then
    gmail_instructions
    if is_interactive; then
      local answer
      while [ -z "$client" ]; do
        printf '    Press Enter when data/client_secret.json is in place, or type s to skip Gmail for now: ' >&2
        IFS= read -r answer || answer="s"
        case "$answer" in s|S|skip) gmail_fallback; return ;; esac
        client="$(find_client_secret)"
      done
    else
      warn "no OAuth client file in data/; Gmail is skipped (see the steps above)"
      return
    fi
  fi
  ok "OAuth client file found ($(basename "$client"))"

  if ! is_interactive; then
    warn "Gmail sign-in needs you at a browser: run scripts/setup.sh in a terminal to finish it"
    return
  fi
  if port_in_use "$AUTH_PORT"; then
    warn "port $AUTH_PORT is busy, so the sign-in page cannot start there"
    gmail_fallback
    return
  fi
  info "Starting the sign-in page. Open the address it prints in your browser, sign in, allow"
  info "read-only access. (Google may warn the app is unverified: it is your own project.)"
  local name
  name="$(basename "$client")"
  if docker compose run --rm -T \
       -p "127.0.0.1:$AUTH_PORT:$AUTH_PORT" \
       -e "JOBAGENT_GMAIL_CLIENT_SECRET_FILE=/app/data/$name" \
       app jobagent gmail auth --host 0.0.0.0 --port "$AUTH_PORT" --no-browser &&
     gmail_verify_token; then
    ok "Gmail authorised, read-only (gmail.readonly)"
  else
    warn "the sign-in did not finish"
    gmail_fallback
  fi
}
