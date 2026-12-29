# shellcheck shell=bash
# shellcheck disable=SC2034  # the names are used by the scripts that source this file
# Shared by the scripts in this folder. Source it; do not run it.
# Where everything lives on the server, and small helpers. Nothing here prints a secret.

NS_HOME="${NS_HOME:-/opt/neuroscan}"
NS_USER="neuroscan"
APP="$NS_HOME/app"
ENV_FILE="$APP/.env"
STORAGE="$NS_HOME/storage"
LOGS="$NS_HOME/logs"
RUN="$NS_HOME/run"
BIN="$NS_HOME/bin"
TMUX_SESSION="neuroscan"
TUNNEL_TOKEN_FILE="$NS_HOME/secrets/tunnel_token"

# Unusual numbers, so that programs a GPU template already runs are not in the way.
PORT_CADDY=18080
PORT_API=18000
PORT_WEB=13000
PORT_REDIS=16390
PORT_OLLAMA=11434
PORT_TUNNEL_METRICS=20241

LOCAL_URL="http://127.0.0.1:$PORT_CADDY"

# uv never changes the installed packages by itself: without this the next "uv run" would replace PyTorch for
# the GPU by the one for the CPU.
export UV_NO_SYNC=1
export UV_PYTHON_INSTALL_DIR="$NS_HOME/python"
export UV_CACHE_DIR="$NS_HOME/cache/uv"
export NEXT_TELEMETRY_DISABLED=1
export PATH="$BIN:$NS_HOME/node/bin:/usr/lib/postgresql/16/bin:$PATH"

# Runs a command as the app's own user, with a clean environment. NAME=value pairs may come first.
AS_APP=(runuser -u "$NS_USER" -- env -i
  "HOME=$NS_HOME/home" "PATH=$PATH" LANG=C.UTF-8 TZ=UTC UV_NO_SYNC=1
  "UV_PYTHON_INSTALL_DIR=$UV_PYTHON_INSTALL_DIR" "UV_CACHE_DIR=$UV_CACHE_DIR" NEXT_TELEMETRY_DISABLED=1)

say() { printf '\n== %s\n' "$*"; }
ok() { printf '   OK       %s\n' "$*"; }
bad() { printf '   PROBLEM  %s\n' "$*"; }
die() {
  printf '\nSTOPPED: %s\n' "$*" >&2
  exit 1
}

need_root() { [ "$(id -u)" -eq 0 ] || die "Run this as root (on RunPod you already are; on TensorDock type: sudo -i)."; }
need_setup() { [ -f "$ENV_FILE" ] || die "The app is not installed here yet. Run setup_server.sh first."; }

# One plain value of .env (the callers never print a secret one).
env_value() { sed -n "s/^$1=//p" "$ENV_FILE" | head -n 1; }

# The app's own Python, in backend/.
app_python() { (cd "$APP/backend" && "${AS_APP[@]}" "$APP/backend/.venv/bin/python" "$@"); }

# Which services belong to this server: the tunnel only with a token, Mailpit only without a real mail server.
services() {
  printf '%s\n' redis ollama api worker web caddy
  if [ -s "$TUNNEL_TOKEN_FILE" ]; then echo tunnel; fi
  if [ "$(env_value SMTP_SECURITY)" = "none" ]; then echo mailpit; fi
}

running() {
  local file="$RUN/$1.pid"
  [ -s "$file" ] && kill -0 "$(cat "$file")" 2>/dev/null
}

answers() { curl -fsS -m 5 -o /dev/null "$1" 2>/dev/null; }

# wait_until <seconds> <command...>
wait_until() {
  local ends=$((SECONDS + $1))
  shift
  until "$@"; do
    [ "$SECONDS" -lt "$ends" ] || return 1
    sleep 1
  done
}

pg_port() { pg_lsclusters -h 2>/dev/null | awk '$1 == 16 && $2 == "main" { print $3 }'; }
pg_up() { runuser -u postgres -- pg_isready -q -p "$(pg_port)" 2>/dev/null; }
