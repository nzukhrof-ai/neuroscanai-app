#!/usr/bin/env bash
# Installs NeuroScanAI on a fresh Ubuntu 22.04 or 24.04 server with an NVIDIA GPU, starts it and runs one 3D
# analysis. No Docker and no systemd needed, so it also works inside a RunPod pod. Safe to run again: it keeps
# the keys, the accounts and the settings, and asks only for what you want to change (Enter = keep).
#
#   bash setup_server.sh              (the numbered steps are in deploy/RUNBOOK.md)
#
# What you type at a hidden prompt is not shown, not logged and not kept in the shell's history. The GitHub token
# is never written to disk. The other secrets go into .env and the tunnel's token file, readable by the app only.
#
# Options, as NAME=value in front of the command:
#   NS_BRANCH   branch to install (m9-server)        NS_ORIGIN  public address (https://neuroscanai.space)
#   NS_NO_GPU=1 only for testing this script on a computer without a GPU: PyTorch for the CPU, no warm-up
set -Eeuo pipefail
umask 022

NS_HOME="${NS_HOME:-/opt/neuroscan}"
NS_USER="neuroscan"
NS_BRANCH="${NS_BRANCH:-m9-server}"
NS_ORIGIN="${NS_ORIGIN:-https://neuroscanai.space}"
NS_REPO="${NS_REPO:-https://github.com/nzukhrof-ai/neuroscanai-app.git}"
NS_NO_GPU="${NS_NO_GPU:-}"

MIN_GPU_MB=12000     # cards sold as 12 GB report 12282 or 12288 MB
MIN_DRIVER=580       # CUDA 13.x, which PyTorch cu132 needs
MIN_FREE_GB=40
CADDY_VERSION=2.11.9
MAILPIT_VERSION=1.35.1
GDOWN_VERSION=5.2.0
REDIS_VERSION=8.12.2
REDIS_SHA256=4e8d8d5d9922eff2357a1c091bf1dc88438c3cded5dd1a826b38d0a8dd667c00
LOG="$NS_HOME/logs/setup.log"

say() { printf '\n== %s\n' "$*"; }
ok() { printf '   OK       %s\n' "$*"; }
die() {
  printf '\nSTOPPED: %s\n' "$*" >&2
  exit 1
}
show_error() {
  printf '\nSTOPPED in line %s. The end of %s:\n' "$1" "$LOG" >&2
  tail -n 15 "$LOG" >&2 2>/dev/null || true
}
trap 'show_error "$LINENO"' ERR

# run <what it does> <command...>: the output goes to the log, the screen gets one line.
run() {
  local what="$1" started=$SECONDS
  shift
  printf '   ...      %s' "$what"
  printf '\n--- %s\n' "$what" >>"$LOG"
  # Not inside an "if": there bash would ignore an error in the middle of a function and go on.
  local code=0
  set +e
  trap - ERR
  (
    set -Eeuo pipefail
    "$@"
  ) >>"$LOG" 2>&1 </dev/null 9>&-  # 9: the app's programs, started below, must not hold the lock of this script
  code=$?
  set -e
  trap 'show_error "$LINENO"' ERR
  if [ "$code" -ne 0 ]; then
    printf '\n\nThe end of %s:\n' "$LOG" >&2
    tail -n 25 "$LOG" >&2
    die "\"$what\" failed. Run this script again; it continues where it was. Twice the same? RUNBOOK, \"When a step fails\"."
  fi
  printf '\r   OK       %s (%s s)\n' "$what" "$((SECONDS - started))"
}

# ask <NAME> <text>, ask_hidden <NAME> <text>. A value given in the environment is not asked for.
ask() {
  if [ -n "${!1+set}" ]; then return; fi
  local value=""
  read -r -p "   $2: " value || true
  printf -v "$1" '%s' "$value"
}
ask_hidden() {
  if [ -n "${!1+set}" ]; then return; fi
  local value=""
  read -rs -p "   $2: " value || true
  echo
  # Copied text often brings spaces along.
  value="${value#"${value%%[![:space:]]*}"}"
  value="${value%"${value##*[![:space:]]}"}"
  printf -v "$1" '%s' "$value"
}

# ---------------------------------------------------------------- 1. the computer
[ "$(id -u)" -eq 0 ] || die "Run this as root (on RunPod you already are; on TensorDock type: sudo -i)."
# shellcheck source=/dev/null
. /etc/os-release
case "${ID:-}-${VERSION_ID:-}" in
  ubuntu-22.04 | ubuntu-24.04) ;;
  *) die "This needs Ubuntu 22.04 or 24.04, and here is ${PRETTY_NAME:-something else}. Choose another template or image." ;;
esac
[ "$(uname -m)" = "x86_64" ] || die "This needs an x86_64 server, and here is $(uname -m)."

say "The GPU"
if [ -n "$NS_NO_GPU" ]; then
  echo "   NS_NO_GPU is set: a test without a GPU"
else
  command -v nvidia-smi >/dev/null || die "There is no NVIDIA GPU here (nvidia-smi is missing). Terminate this server and rent one with a GPU from the table in the runbook."
  gpu="$(nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader,nounits 2>/dev/null | head -n 1)" || true
  [ -n "$gpu" ] || die "nvidia-smi finds no working GPU. Terminate this server and rent another one."
  IFS=, read -r gpu_name gpu_mb gpu_driver <<<"$gpu"
  gpu_mb="${gpu_mb//[!0-9]/}" gpu_driver="${gpu_driver// /}"
  cuda="$(nvidia-smi 2>/dev/null | sed -n 's/.*CUDA[^:]*Version: *\([0-9.]*\).*/\1/p' | head -n 1)" || true
  echo "   Name:    $gpu_name"
  echo "   Memory:  $gpu_mb MB"
  echo "   Driver:  $gpu_driver (CUDA ${cuda:-unknown})"
  [ "${gpu_mb:-0}" -ge "$MIN_GPU_MB" ] || die "This GPU has $gpu_mb MB and the app needs at least 12 GB. Terminate this server and rent a bigger one."
  [ "${gpu_driver%%.*}" -ge "$MIN_DRIVER" ] || die "The NVIDIA driver $gpu_driver is too old: this needs $MIN_DRIVER or newer (CUDA 13). You cannot change it on a rented server. Terminate it and rent one with the filter \"CUDA 13.0\" or higher."
  ok "good enough"
  if [ "$gpu_mb" -lt 15000 ]; then
    echo "   Under 16 GB: the 3D models and the report model take turns in part. It works, a little slower."
  fi
fi

mkdir -p "$NS_HOME"/{bin,logs,run,secrets,storage,models,ollama,home,cache/uv,python,downloads}
chmod 700 "$NS_HOME/secrets" "$NS_HOME/storage"
touch "$LOG"
chmod 600 "$LOG"
exec 9>"$NS_HOME/run/setup.lock"
command -v flock >/dev/null && { flock -n 9 || die "Another setup_server.sh is still running."; }

free_gb="$(df --output=avail -BG "$NS_HOME" | tail -n 1 | tr -dc 0-9)"
if [ ! -d "$NS_HOME/app/backend/.venv" ] && [ "$free_gb" -lt "$MIN_FREE_GB" ]; then
  die "Only $free_gb GB of disk are free and $MIN_FREE_GB GB are needed. Rent a server with a container disk of at least 60 GB."
fi
ram_gb="$(awk '/MemTotal/ { printf "%d", $2 / 1048576 }' /proc/meminfo)"
echo "   Disk:    $free_gb GB free"
echo "   RAM:     $ram_gb GB"
if [ "$ram_gb" -lt 15 ]; then echo "   Under 16 GB of RAM: 3D scans may fail. Better rent a bigger server."; fi

# ---------------------------------------------------------------- 2. questions, all at the start
APP="$NS_HOME/app"
ENV_FILE="$APP/.env"
TOKEN_FILE="$NS_HOME/secrets/tunnel_token"
again=""
if [ -f "$ENV_FILE" ]; then again=" [Enter = keep what is there]"; fi
skip="${again:- [Enter = skip]}"

say "Questions (text marked hidden does not appear while you paste it; that is normal)"
if [ -d "$APP/.git" ]; then
  ask_hidden GH_TOKEN "GitHub token, hidden [Enter = keep the code that is here]"
else
  ask_hidden GH_TOKEN "GitHub token, hidden"
  [ -n "$GH_TOKEN" ] || [ -n "$NS_NO_GPU" ] || die "The first time the token is needed (runbook, \"GitHub token\")."
fi
if [ -f "$NS_HOME/models/checked" ]; then
  ask MODELS_URL "Link to the models zip [Enter = keep the models that are here]"
else
  ask MODELS_URL "Link to the models zip"
fi
ask_hidden TUNNEL_TOKEN "Cloudflare tunnel token, hidden$skip"
ask_hidden SMTP_USERNAME "Brevo SMTP login, hidden$skip"
if [ -n "$SMTP_USERNAME" ]; then
  ask_hidden SMTP_PASSWORD "Brevo SMTP key, hidden"
  ask SMTP_HOST "Mail server [Enter = smtp-relay.brevo.com]"
  ask SMTP_PORT "Port [Enter = 587]"
  ask MAIL_FROM "Sender address [Enter = no-reply@${NS_ORIGIN#https://}]"
  SMTP_HOST="${SMTP_HOST:-smtp-relay.brevo.com}" SMTP_PORT="${SMTP_PORT:-587}"
  MAIL_FROM="${MAIL_FROM:-no-reply@${NS_ORIGIN#https://}}"
  if [ "$SMTP_PORT" = 465 ]; then SMTP_SECURITY=tls; else SMTP_SECURITY=starttls; fi
fi
ask_hidden GOOGLE_CLIENT_ID "Google client ID, hidden$skip"
if [ -n "$GOOGLE_CLIENT_ID" ]; then ask_hidden GOOGLE_CLIENT_SECRET "Google client secret, hidden"; fi
echo "   That was all. The rest runs by itself."

# ---------------------------------------------------------------- 3. programs
export DEBIAN_FRONTEND=noninteractive
apt_get() { apt-get -o DPkg::Lock::Timeout=300 -y "$@"; }
fetch() { curl -fsSL --retry 5 --retry-delay 3 --connect-timeout 20 "$@"; }

say "Programs"
run "package list" apt_get update
run "basic tools" apt_get install --no-install-recommends ca-certificates curl git gnupg tmux unzip \
  zstd xz-utils openssl lsb-release pciutils procps util-linux iproute2 build-essential

add_repositories() {
  install -d -m 755 /etc/apt/keyrings
  fetch https://www.postgresql.org/media/keys/ACCC4CF8.asc -o /etc/apt/keyrings/ns-pgdg.asc
  fetch https://pkg.cloudflare.com/cloudflare-main.gpg -o /etc/apt/keyrings/ns-cloudflare.gpg
  cat >/etc/apt/sources.list.d/neuroscan.list <<REPOS
deb [signed-by=/etc/apt/keyrings/ns-pgdg.asc] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main
deb [signed-by=/etc/apt/keyrings/ns-cloudflare.gpg] https://pkg.cloudflare.com/cloudflared any main
REPOS
  apt_get update
}
run "package sources of PostgreSQL and Cloudflare" add_repositories
run "PostgreSQL 16" apt_get install --no-install-recommends postgresql-16 postgresql-client-16
run "cloudflared" apt_get install --no-install-recommends cloudflared

has_systemd() { [ -d /run/systemd/system ]; }
# On a virtual machine Ollama installs a service of its own. We run it ourselves, as on RunPod.
no_own_service() { if has_systemd; then systemctl disable --now "$1" || true; fi; }

if ! id "$NS_USER" >/dev/null 2>&1; then
  useradd --system --home-dir "$NS_HOME/home" --shell /usr/sbin/nologin "$NS_USER"
fi
# A GPU may be open to these groups only (virtual machines).
for group in video render; do
  if getent group "$group" >/dev/null; then usermod -aG "$group" "$NS_USER"; fi
done

# Ubuntu 22.04 itself has Redis 6 and the app needs 7. The same version as in docker-compose.yml, from Redis' own
# release, with the checksum they publish (github.com/redis/redis-hashes).
install_redis() {
  local dir="$NS_HOME/downloads" file="redis-${REDIS_VERSION}.tar.gz"
  fetch "https://download.redis.io/releases/$file" -o "$dir/$file"
  (cd "$dir" && echo "$REDIS_SHA256  $file" | sha256sum -c - && tar -xzf "$file")
  # Only the server: the modules in the same release need more tools, and the app does not use them.
  make -C "$dir/redis-${REDIS_VERSION}/src" -j "$(nproc)" MALLOC=libc redis-server redis-cli
  install -m 755 "$dir/redis-${REDIS_VERSION}"/src/{redis-server,redis-cli} "$NS_HOME/bin/"
}
[ -x "$NS_HOME/bin/redis-server" ] || run "Redis" install_redis

install_node() {
  local base=https://nodejs.org/dist/latest-v22.x sums file dir="$NS_HOME/downloads"
  sums="$(fetch "$base/SHASUMS256.txt")"
  file="$(awk '/linux-x64.tar.xz$/ { print $2 }' <<<"$sums")"
  fetch "$base/$file" -o "$dir/$file"
  (cd "$dir" && grep " $file\$" <<<"$sums" | sha256sum -c -)
  mkdir -p "$NS_HOME/node"
  tar -xJf "$dir/$file" -C "$NS_HOME/node" --strip-components=1
}
[ -x "$NS_HOME/node/bin/node" ] || run "Node.js 22" install_node

install_uv() { fetch https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$NS_HOME/bin" UV_NO_MODIFY_PATH=1 sh; }
[ -x "$NS_HOME/bin/uv" ] || run "uv" install_uv

install_caddy() {
  local dir="$NS_HOME/downloads" file="caddy_${CADDY_VERSION}_linux_amd64.tar.gz"
  local base="https://github.com/caddyserver/caddy/releases/download/v${CADDY_VERSION}"
  fetch "$base/$file" -o "$dir/$file"
  (cd "$dir" && fetch "$base/caddy_${CADDY_VERSION}_checksums.txt" | grep " $file\$" | sha512sum -c -)
  tar -xzf "$dir/$file" -C "$NS_HOME/bin" caddy
}
[ -x "$NS_HOME/bin/caddy" ] || run "Caddy" install_caddy

install_mailpit() {
  local dir="$NS_HOME/downloads"
  fetch "https://github.com/axllent/mailpit/releases/download/v${MAILPIT_VERSION}/mailpit-linux-amd64.tar.gz" -o "$dir/mailpit.tar.gz"
  tar -xzf "$dir/mailpit.tar.gz" -C "$NS_HOME/bin" mailpit
}
[ -x "$NS_HOME/bin/mailpit" ] || run "Mailpit (catches emails when there is no mail server)" install_mailpit

install_ollama() {
  fetch https://ollama.com/install.sh -o "$NS_HOME/downloads/ollama.sh"
  sh "$NS_HOME/downloads/ollama.sh"
  no_own_service ollama
}
command -v ollama >/dev/null || run "Ollama (a big download)" install_ollama

# ---------------------------------------------------------------- 4. the code
get_code() {
  # git asks this small program for the token; the token itself is only in this process' environment.
  local helper="$NS_HOME/run/askpass.sh"
  # shellcheck disable=SC2016  # the variables are for the small program
  printf '#!/bin/sh\ncase "$1" in Username*) echo x-access-token ;; *) printf "%%s\\n" "$NS_GIT_TOKEN" ;; esac\n' >"$helper"
  chmod 700 "$helper"
  local git=(env GIT_ASKPASS="$helper" GIT_TERMINAL_PROMPT=0 git -c credential.helper= -c safe.directory="$APP")
  if [ -d "$APP/.git" ]; then
    NS_GIT_TOKEN="$GH_TOKEN" "${git[@]}" -C "$APP" fetch --depth 1 "$NS_REPO" "$NS_BRANCH"
    # Refuses to overwrite a file somebody changed here by hand; .env is not part of the code.
    "${git[@]}" -C "$APP" checkout --detach FETCH_HEAD
  else
    NS_GIT_TOKEN="$GH_TOKEN" "${git[@]}" clone --depth 1 --branch "$NS_BRANCH" "$NS_REPO" "$APP"
  fi
  "${git[@]}" -C "$APP" log -1 --format='installed: %h %s'
}
say "The code"
if [ -n "$GH_TOKEN" ] || [ ! -d "$APP/.git" ]; then
  run "code from GitHub, branch $NS_BRANCH" get_code
fi
unset GH_TOKEN

# From here on the helpers of the repository are used (they define the same say, ok and die).
export NS_HOME
# shellcheck source=deploy/lib.sh
. "$APP/deploy/lib.sh"

own() { chown -R "$NS_USER:$NS_USER" "$@"; }
own "$NS_HOME"/{home,cache,python,storage,ollama,models,logs,run,secrets} "$APP"
git config --system --replace-all safe.directory "$APP" "^$APP\$"

sync_python() {
  cd "$APP/backend"
  "${AS_APP[@]}" "$BIN/uv" python install 3.11
  if [ -n "$NS_NO_GPU" ]; then
    "${AS_APP[@]}" "$BIN/uv" sync --locked --python 3.11
  else
    "${AS_APP[@]}" "$BIN/uv" sync --locked --python 3.11 --extra cuda --no-group cpu
  fi
}
run "Python 3.11 and its packages (PyTorch for the GPU, a big download)" sync_python
printf 'export UV_NO_SYNC=1\n' >/etc/profile.d/neuroscan.sh

test_gpu() {
  app_python -c '
import torch
assert torch.cuda.is_available(), "PyTorch cannot use the GPU"
x = torch.randn(1024, 1024, device="cuda")
assert torch.isfinite((x @ x).sum()).item()
print(torch.__version__, torch.cuda.get_device_name(0))'
}
[ -n "$NS_NO_GPU" ] || run "PyTorch works on this GPU" test_gpu

# ---------------------------------------------------------------- 5. models
say "Models"
get_models() {
  local zip="$NS_HOME/downloads/models.zip" url="$MODELS_URL"
  case "$url" in
    *drive.google.com* | *drive.usercontent.google.com*)
      "${AS_APP[@]}" "$BIN/uvx" --python 3.11 --from "gdown==$GDOWN_VERSION" gdown --fuzzy "$url" -O "$NS_HOME/cache/models.zip"
      mv -f "$NS_HOME/cache/models.zip" "$zip"
      ;;
    *dropbox.com*) fetch "${url//dl=0/dl=1}" -o "$zip" ;;
    *) fetch "$url" -o "$zip" ;;
  esac
  unzip -tq "$zip" || { echo "The download is not a complete zip file. Is the link open for everyone who has it?"; return 1; }
  unzip -oq "$zip" -d "$NS_HOME/models"
  rm -f "${NS_HOME:?}/downloads/models.zip"
}
if [ -n "$MODELS_URL" ]; then
  rm -f "${NS_HOME:?}/models/checked"
  run "download and unpack" get_models
  own "$NS_HOME/models"
fi
paths="$NS_HOME/run/model_paths"
if (cd "$APP/backend" && "${AS_APP[@]}" .venv/bin/python ../deploy/tools/find_models.py "$NS_HOME/models" --env "$paths"); then
  touch "$NS_HOME/models/checked"
elif [ -n "$NS_NO_GPU" ]; then
  echo "   test without models"
  : >"$paths"
else
  die "Models are missing or damaged (list above). Make the zip again (runbook, \"The models zip\") and run this script again."
fi

# ---------------------------------------------------------------- 6. settings
say "Settings and database"
if ! pg_up; then pg_ctlcluster 16 main start >>"$LOG" 2>&1 9>&- || true; fi
wait_until 30 pg_up || die "PostgreSQL did not start. See the files in /var/log/postgresql/"

if [ ! -f "$ENV_FILE" ]; then
  install -m 600 "$APP/.env.example" "$ENV_FILE"
fi
chmod 600 "$ENV_FILE"
set_env() { "$APP/backend/.venv/bin/python" "$APP/deploy/tools/set_env.py" "$ENV_FILE" "$@"; }
(
  export APP_ENV=production FRONTEND_ORIGIN="$NS_ORIGIN" GOOGLE_REDIRECT_URI=""
  export TRUSTED_PROXIES=127.0.0.1 CLIENT_IP_HEADER=cf-connecting-ip
  export STORAGE_DIR="$STORAGE" REPORT_LLM_KEEP_ALIVE=-1m INFERENCE_DEVICE=cuda
  [ -z "$NS_NO_GPU" ] || INFERENCE_DEVICE=cpu
  POSTGRES_PORT="$(pg_port)"
  export POSTGRES_PORT REDIS_PORT="$PORT_REDIS"
  set_env APP_ENV FRONTEND_ORIGIN GOOGLE_REDIRECT_URI TRUSTED_PROXIES CLIENT_IP_HEADER STORAGE_DIR \
    REPORT_LLM_KEEP_ALIVE INFERENCE_DEVICE POSTGRES_PORT REDIS_PORT
)
if [ "$(env_value SHARED_NETWORK_FACTOR)" = 1 ]; then SHARED_NETWORK_FACTOR=5 set_env SHARED_NETWORK_FACTOR; fi
set_env --new-keys --from "$paths"
if [ -n "$SMTP_USERNAME" ]; then
  SMTP_USERNAME="$SMTP_USERNAME" SMTP_PASSWORD="$SMTP_PASSWORD" SMTP_HOST="$SMTP_HOST" SMTP_PORT="$SMTP_PORT" \
    MAIL_FROM="$MAIL_FROM" SMTP_SECURITY="$SMTP_SECURITY" \
    set_env SMTP_USERNAME SMTP_PASSWORD SMTP_HOST SMTP_PORT MAIL_FROM SMTP_SECURITY
fi
if [ -n "$GOOGLE_CLIENT_ID" ]; then
  GOOGLE_CLIENT_ID="$GOOGLE_CLIENT_ID" GOOGLE_CLIENT_SECRET="$GOOGLE_CLIENT_SECRET" \
    set_env GOOGLE_CLIENT_ID GOOGLE_CLIENT_SECRET
fi
if [ -n "$TUNNEL_TOKEN" ]; then
  # Copied from Cloudflare it is often the whole command; the token is its last word.
  (umask 077 && printf '%s' "${TUNNEL_TOKEN##* }" >"$TOKEN_FILE")
fi
unset SMTP_PASSWORD GOOGLE_CLIENT_SECRET TUNNEL_TOKEN
own "$ENV_FILE" "$NS_HOME/secrets"
ok "settings in .env (only the app can read them)"

prepare_database() {
  local user db password
  user="$(env_value POSTGRES_USER)" db="$(env_value POSTGRES_DB)" password="$(env_value POSTGRES_PASSWORD)"
  local psql=(runuser -u postgres -- psql -p "$(pg_port)" -v ON_ERROR_STOP=1 -qAt)
  if [ "$("${psql[@]}" <<<"SELECT 1 FROM pg_roles WHERE rolname = '$user';")" != 1 ]; then
    "${psql[@]}" <<<"CREATE ROLE \"$user\" LOGIN;"
  fi
  "${psql[@]}" <<<"ALTER ROLE \"$user\" PASSWORD '$password';"
  if [ "$("${psql[@]}" <<<"SELECT 1 FROM pg_database WHERE datname = '$db';")" != 1 ]; then
    # In a container the server's default is not UTF-8.
    "${psql[@]}" <<<"CREATE DATABASE \"$db\" OWNER \"$user\" TEMPLATE template0 ENCODING 'UTF8' LOCALE 'C.UTF-8';"
  fi
}
run "database" prepare_database

cat >"$NS_HOME/secrets/redis.conf" <<CONF
bind 127.0.0.1
port $PORT_REDIS
requirepass $(env_value REDIS_PASSWORD)
dir $NS_HOME/run
appendonly yes
daemonize no
CONF
chmod 600 "$NS_HOME/secrets/redis.conf"
own "$NS_HOME/secrets" "$NS_HOME/run" "$NS_HOME/logs"

# ---------------------------------------------------------------- 7. pages, tables, language models
say "Building"
# A second run: the old version must not work on while the tables and pages change.
run "stop the old version, if one runs" bash "$APP/deploy/stop.sh" tunnel caddy web api worker
migrate() { app_python -m alembic upgrade head; }
run "database tables" migrate
build_pages() {
  cd "$APP/frontend"
  "${AS_APP[@]}" npm ci --no-audit --no-fund
  # Cloudflare's free plan refuses uploads over 100 MB, so the page says so before anything is sent.
  "${AS_APP[@]}" NEXT_PUBLIC_MAX_3D_UPLOAD_MB=95 npm run build
}
run "pages" build_pages

run "start" bash "$APP/deploy/start.sh"
pull() { "${AS_APP[@]}" "OLLAMA_HOST=127.0.0.1:$PORT_OLLAMA" ollama pull "$1"; }
wait_until 60 answers "http://127.0.0.1:$PORT_OLLAMA/api/version" || die "Ollama does not answer. See $LOGS/ollama.log"
if [ -z "$NS_NO_GPU" ]; then
  run "language model llama3.1:8b (4.9 GB)" pull llama3.1:8b
  run "search model nomic-embed-text" pull nomic-embed-text
  # The worker loads the report model when it starts; on the first run it started before the download.
  run "worker again, now with the language model" bash -c "bash '$APP/deploy/stop.sh' worker && bash '$APP/deploy/start.sh'"
fi

# ---------------------------------------------------------------- 8. does it work?
say "Health check"
run "the pages and the API answer" wait_until 120 answers "$LOCAL_URL/health"
run "sign-in page" wait_until 60 answers "$LOCAL_URL/sign-in"
if [ -n "$NS_NO_GPU" ]; then
  echo "   Test without a GPU: no warm-up. Done."
  exit 0
fi
loaded() { grep -q "3D models loaded (GPU" "$LOGS/worker.log"; }
run "3D models on the GPU" wait_until 600 loaded

say "One 3D analysis with a report, on a made-up scan"
if ! (cd "$APP/backend" && "${AS_APP[@]}" .venv/bin/python ../deploy/tools/warmup.py --url "$LOCAL_URL"); then
  bash "$APP/deploy/status.sh" || true
  die "The first analysis failed. Look at: tail -n 50 $LOGS/worker.log   Then the runbook, \"When a step fails\"."
fi
bash "$APP/deploy/status.sh" || true

printf '\nFINISHED. Open %s\n' "$NS_ORIGIN"
