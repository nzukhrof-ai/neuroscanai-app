#!/usr/bin/env bash
# Installs the server on a fresh Ubuntu container and uses it, without a GPU and without the models.
# Run by .github/workflows/server-install.yml. Never on a real server: it makes test accounts.
#   install_test.sh <address of the repository> <branch>
set -Eeuo pipefail
export NS_REPO="$1" NS_BRANCH="$2"
here="$(dirname "$(readlink -f "$0")")"
NS=/opt/neuroscan
step() { printf '\n######## %s\n' "$*"; }
fail() {
  printf 'TEST FAILED: %s\n' "$*"
  local f text
  text="$(for f in "$NS"/logs/{setup,api,worker,web,caddy}.log; do
    echo "--- $f"
    tail -n 30 "$f" 2>/dev/null | cut -c1-300 || true
  done)"
  echo "$text"
  # Also as a note on the run's page.
  echo "::error title=$(tr -d ':,' <<<"$*")::${text//$'\n'/%0A}"
  exit 1
}
trap 'fail "line $LINENO"' ERR
[ ! -e "$NS" ] || { echo "Not a fresh computer."; exit 1; }

step "an unsuitable GPU stops the installer with a clear message"
gpu() { # gpu <name, MB, driver> <CUDA>
  printf '#!/bin/sh\ncase "$*" in *query*) echo "%s" ;; *) echo "| CUDA Version: %s |" ;; esac\n' "$1" "$2" >/usr/local/bin/nvidia-smi
  chmod 755 /usr/local/bin/nvidia-smi
}
stops() { # stops <text it must say>
  local said
  if said="$(NS_HOME=/tmp/never bash "$here/../setup_server.sh" 2>&1 </dev/null)"; then fail "it did not stop: $1"; fi
  grep -q "$1" <<<"$said" || { echo "$said"; fail "it did not say: $1"; }
  [ ! -e /tmp/never/app ] || fail "it went on"
  echo "OK: $1"
}
stops "There is no NVIDIA GPU here"
gpu "" ""
stops "finds no working GPU"
gpu "NVIDIA GeForce RTX 3070, 8192, 580.95.05" 13.0
stops "has 8192 MB and the app needs at least 12 GB"
gpu "NVIDIA GeForce RTX 4090, 24564, 550.127.05" 12.4
stops "driver 550.127.05 is too old"
rm -f /usr/local/bin/nvidia-smi

export NS_NO_GPU=1 GH_TOKEN="" TUNNEL_TOKEN="" SMTP_USERNAME="" MODELS_URL=""
setting() { (cd "$NS/app/backend" && .venv/bin/python -c 'import sys; from dotenv import dotenv_values; print(dotenv_values("../.env")[sys.argv[1]])' "$1"); }

step "first install"
odd="d'um\\my \$x"
GOOGLE_CLIENT_ID="dummy id" GOOGLE_CLIENT_SECRET="$odd" bash "$here/../setup_server.sh"
[ "$(setting GOOGLE_CLIENT_SECRET)" = "$odd" ] || fail "the secret in .env changed"
[ "$(stat -c '%a %U' "$NS/app/.env")" = "600 neuroscan" ] || fail ".env is readable by others"
if grep -rqF "d'um" "$NS/logs"; then fail "a secret is in a log"; fi
key="$(setting MASTER_KEY)"

programs() {
  local said
  said="$(bash "$NS/app/deploy/status.sh")" || true # without models it says so and ends with 1
  echo "$said"
  local bad
  bad="$(grep '^ *PROBLEM' <<<"$said" | grep -v "D models " || true)"
  [ -z "$bad" ] || fail "a program does not run $bad"
}
programs

step "a visitor"
visitor() { "$NS/app/backend/.venv/bin/python" "$here/account.py" "$@"; }
visitor register first@example.com "Quiet-harbour-71-lantern"
sql() { runuser -u postgres -- psql -d "$(setting POSTGRES_DB)" -p "$(setting POSTGRES_PORT)" -qAt <<<"$1"; }
audit="$(sql "SELECT to_jsonb(a)::text FROM audit_log a")"
grep -qF "203.0.113.77" <<<"$audit" || fail "the visitor's address is not the one of Cloudflare"
if grep -qF "198.51.100.1" <<<"$audit"; then fail "X-Forwarded-For was believed"; fi

step "the warm-up signs in, uploads, and leaves nothing behind (without models the analysis must fail)"
if said="$(cd "$NS/app/backend" && runuser -u neuroscan -- .venv/bin/python ../deploy/tools/warmup.py --port 18080 2>&1)"; then
  fail "the warm-up cannot succeed without models"
fi
echo "$said"
grep -q "The analysis ended with: failed" <<<"$said" || fail "the warm-up stopped too early $said"
[ "$(sql "SELECT count(*) FROM users")" = 1 ] || fail "the warm-up left its account behind"

step "backup, a change, restore"
export NS_BACKUP_PASSPHRASE="only for this test 123"
bash "$NS/app/deploy/backup.sh"
backup="$(ls "$NS"/backups/neuroscan-backup-*.tar.gpg)"
visitor register second@example.com "Silver-meadow-38-compass"
if NS_BACKUP_PASSPHRASE="a wrong passphrase" NS_RESTORE_YES=1 bash "$NS/app/deploy/restore.sh" "$backup"; then fail "a wrong passphrase was accepted"; fi
visitor login second@example.com "Silver-meadow-38-compass"
NS_RESTORE_YES=1 bash "$NS/app/deploy/restore.sh" "$backup"
visitor login first@example.com "Quiet-harbour-71-lantern"
if visitor login second@example.com "Silver-meadow-38-compass"; then fail "the account made after the backup is still there"; fi
if compgen -G "$NS/run/backup.*" || compgen -G "$NS/run/restore.*"; then fail "an opened backup was left behind"; fi

step "second run keeps everything"
GOOGLE_CLIENT_ID="" bash "$here/../setup_server.sh"
[ "$(setting MASTER_KEY)" = "$key" ] || fail "the key changed"
[ "$(setting GOOGLE_CLIENT_SECRET)" = "$odd" ] || fail "the Google settings were lost"
visitor login first@example.com "Quiet-harbour-71-lantern"
programs

step "stop and start"
bash "$NS/app/deploy/stop.sh"
sleep 2
if curl -fsS -m 5 http://127.0.0.1:18080/health; then fail "it still answers after stop.sh"; fi
if pgrep -u neuroscan -a; then fail "a program was left running"; fi
bash "$NS/app/deploy/start.sh"
for _ in $(seq 60); do
  if curl -fsS -m 5 http://127.0.0.1:18080/health; then break; fi
  sleep 1
done
visitor login first@example.com "Quiet-harbour-71-lantern"
programs
printf '\nALL TESTS OF THE INSTALLATION PASSED\n'
