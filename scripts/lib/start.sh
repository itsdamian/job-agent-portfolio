# shellcheck shell=bash
# Build, start, wait until everything is healthy, check the configuration, say where to go.

start_stack() {
  info "Building and starting (the first time downloads the embedding model, about 2.3 GB;"
  info "expect 5 to 15 minutes)."
  if ! docker compose up -d --build --wait --wait-timeout "${JOBAGENT_SETUP_WAIT_SECONDS:-900}"; then
    printf '\n' >&2
    docker compose ps >&2 || true
    die "the services did not all become healthy." \
        "look at the log of the one that failed: docker compose logs --tail 50 <service> (embedder is the slow one; give it more time and run this script again)"
  fi
  ok "all services are healthy"
}

check_config() {
  if docker compose exec -T app jobagent config check >/dev/null 2>&1; then
    ok "configuration check passed"
  else
    warn "the configuration check reported a problem; run: docker compose exec app jobagent config check"
  fi
}

print_done() {
  local port bind
  port="$(printenv WEB_HOST_PORT 2>/dev/null || true)"
  [ -n "$port" ] || port="$(env_get WEB_HOST_PORT)"
  port="${port:-8080}"
  bind="$(env_get JOBAGENT_BIND_ADDR)"; bind="${bind:-127.0.0.1}"
  [ "$bind" = 0.0.0.0 ] && bind=127.0.0.1
  cat <<TXT

${C_GREEN}${C_BOLD}Done.${C_OFF}

  Open        http://$bind:$port
  Status      docker compose ps
  Settings    docker compose exec app jobagent config check --features
  Logs        docker compose logs -f worker
  Stop        docker compose down            (your data stays in ./data and the database volume)

  The first import runs at the time you chose; to run it now, use "Import now" on the home page.
  Your secrets are in .env (readable only by you). Never commit it; git ignores it.
TXT
}
