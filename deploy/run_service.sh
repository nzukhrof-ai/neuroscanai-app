#!/usr/bin/env bash
# Runs one service and starts it again when it ends. Used by start.sh, one tmux window for each service.
#   run_service.sh <redis|ollama|api|worker|web|caddy|tunnel|mailpit>
set -uo pipefail
# shellcheck source=deploy/lib.sh
. "$(dirname "$(readlink -f "$0")")/lib.sh"

name="${1:?which service}"
log="$LOGS/$name.log"
dir="$APP"
case "$name" in
  redis) cmd=(redis-server "$NS_HOME/secrets/redis.conf") ;;
  ollama)
    # The GPU holds the report model and the search model at the same time, for good (D257).
    cmd=("OLLAMA_HOST=127.0.0.1:$PORT_OLLAMA" "OLLAMA_MODELS=$NS_HOME/ollama"
      OLLAMA_MAX_LOADED_MODELS=2 OLLAMA_NUM_PARALLEL=1 OLLAMA_KEEP_ALIVE=-1 ollama serve)
    ;;
  api)
    dir="$APP/backend"
    cmd=("$APP/backend/.venv/bin/uvicorn" app.main:create_app --factory --host 127.0.0.1
      --port "$PORT_API" --no-proxy-headers --no-server-header)
    ;;
  worker)
    dir="$APP/backend"
    cmd=("$APP/backend/.venv/bin/python" -m app.worker)
    ;;
  web)
    dir="$APP/frontend"
    cmd=(NODE_ENV=production node node_modules/next/dist/bin/next start
      --hostname 127.0.0.1 --port "$PORT_WEB")
    ;;
  caddy)
    cmd=("PORT_CADDY=$PORT_CADDY" "PORT_API=$PORT_API" "PORT_WEB=$PORT_WEB"
      caddy run --config "$APP/deploy/Caddyfile" --adapter caddyfile)
    ;;
  tunnel)
    cmd=(cloudflared tunnel --no-autoupdate --metrics "127.0.0.1:$PORT_TUNNEL_METRICS"
      run --token-file "$TUNNEL_TOKEN_FILE")
    ;;
  mailpit) cmd=(mailpit --smtp 127.0.0.1:1025 --listen 127.0.0.1:8025) ;;
  *) die "unknown service: $name" ;;
esac

child=""
finish() {
  trap - TERM HUP INT
  if [ -n "$child" ]; then
    # The whole process group: the worker has helper processes of its own.
    kill -TERM -- "-$child" 2>/dev/null
    for _ in $(seq 20); do
      kill -0 -- "-$child" 2>/dev/null || break
      sleep 0.5
    done
    kill -KILL -- "-$child" 2>/dev/null
  fi
  rm -f "${RUN:?}/${name:?}.pid"
  exit 0
}
trap finish TERM HUP INT

echo "$$" >"$RUN/$name.pid"
if [ -f "$log" ]; then mv -f "$log" "$log.1"; fi
cd "$dir" || exit 1
while true; do
  echo "--- $(date -u +%FT%TZ) starting $name" >>"$log"
  setsid "${AS_APP[@]}" "${cmd[@]}" >>"$log" 2>&1 </dev/null &
  child=$!
  wait "$child"
  echo "--- $(date -u +%FT%TZ) $name ended (code $?), starting it again in 5 seconds" >>"$log"
  kill -TERM -- "-$child" 2>/dev/null
  sleep 5 &
  wait $!
done
