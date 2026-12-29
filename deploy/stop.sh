#!/usr/bin/env bash
# Stops the app: every service, and PostgreSQL. Nothing is deleted. Start again with start.sh.
#   stop.sh             everything
#   stop.sh api worker  only these
set -euo pipefail
# shellcheck source=deploy/lib.sh
. "$(dirname "$(readlink -f "$0")")/lib.sh"
need_root
need_setup

if [ $# -gt 0 ]; then names=("$@"); else names=(tunnel caddy web api worker mailpit ollama redis); fi
say "Stopping"
for name in "${names[@]}"; do
  if running "$name"; then
    pid="$(cat "$RUN/$name.pid")"
    kill -TERM "$pid" 2>/dev/null || true
    gone() { ! kill -0 "$pid" 2>/dev/null; }
    wait_until 30 gone || kill -KILL "$pid" 2>/dev/null || true
    ok "$name stopped"
  fi
  rm -f "${RUN:?}/${name:?}.pid"
done
if [ $# -eq 0 ]; then
  if pg_up; then pg_ctlcluster 16 main stop; fi
  ok "postgres stopped"
fi
