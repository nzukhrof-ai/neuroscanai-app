#!/usr/bin/env bash
# Starts everything that is not running yet. Safe to run again. After a restart of the server: run this.
set -euo pipefail
# shellcheck source=deploy/lib.sh
. "$(dirname "$(readlink -f "$0")")/lib.sh"
need_root
need_setup

say "Starting NeuroScanAI"
mkdir -p "$RUN" "$LOGS"
if ! pg_up; then
  pg_ctlcluster 16 main start || true
  wait_until 30 pg_up || die "PostgreSQL did not start. See the files in /var/log/postgresql/"
fi
ok "postgres"
for name in $(services); do
  if running "$name"; then
    ok "$name (already running)"
    continue
  fi
  rm -f "${RUN:?}/${name:?}.pid"
  if tmux has-session -t "$TMUX_SESSION" 2>/dev/null; then
    tmux new-window -d -t "$TMUX_SESSION:" -n "$name" "$APP/deploy/run_service.sh $name"
  else
    tmux new-session -d -s "$TMUX_SESSION" -n "$name" "$APP/deploy/run_service.sh $name"
  fi
  wait_until 10 running "$name" || die "$name did not start. See: tail -n 50 $LOGS/$name.log"
  ok "$name"
done
