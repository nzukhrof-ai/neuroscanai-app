#!/usr/bin/env bash
# Shows what runs and what does not. Exit code 1 if something is wrong.
set -uo pipefail
# shellcheck source=deploy/lib.sh
. "$(dirname "$(readlink -f "$0")")/lib.sh"
need_root
need_setup
wrong=0
check() { # check <text> <command...>
  local text="$1"
  shift
  if "$@"; then ok "$text"; else
    bad "$text"
    wrong=1
  fi
}

say "Programs"
check "postgres" pg_up
for name in $(services); do
  check "$name" running "$name"
done

say "Do they answer?"
check "API" answers "$LOCAL_URL/health"
check "pages" answers "$LOCAL_URL/sign-in"
check "language model server" answers "http://127.0.0.1:$PORT_OLLAMA/api/version"

say "Models"
log="$LOGS/worker.log"
check "2D models loaded" grep -q "2D models loaded" "$log"
if grep -q "3D models loaded (GPU" "$log"; then
  ok "3D models loaded on the GPU"
elif grep -q "3D models loaded" "$log"; then
  bad "3D models loaded, but on the CPU: 3D scans will be slow"
  wrong=1
else
  bad "3D models not loaded yet (after a start this takes 1 to 3 minutes)"
  wrong=1
fi
echo "   Language models in memory:"
"${AS_APP[@]}" "OLLAMA_HOST=127.0.0.1:$PORT_OLLAMA" ollama ps 2>/dev/null | sed 's/^/     /'
if command -v nvidia-smi >/dev/null; then
  echo "   GPU: $(nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu --format=csv,noheader | head -n 1)"
fi

say "From the internet"
origin="$(env_value FRONTEND_ORIGIN)"
if [ -s "$TUNNEL_TOKEN_FILE" ]; then
  check "Cloudflare Tunnel connected" answers "http://127.0.0.1:$PORT_TUNNEL_METRICS/ready"
  check "$origin answers" answers "$origin/health"
else
  echo "   No tunnel token was given: $origin does not lead here. Run setup_server.sh again to add it."
fi
if [ "$(env_value SMTP_SECURITY)" = "none" ]; then
  echo "   Emails are NOT sent. Read them here with: bash $APP/deploy/last_email.sh"
fi
echo "   Disk: $(df -h --output=avail "$NS_HOME" | tail -n 1 | tr -d ' ') free"

if [ "$wrong" -eq 0 ]; then
  printf '\nEverything is fine.\n'
else
  printf '\nSomething is wrong. To see why: tail -n 50 %s/NAME.log (NAME is the word after PROBLEM)\n' "$LOGS"
fi
exit "$wrong"
