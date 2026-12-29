#!/usr/bin/env bash
# Everything that must survive the server, in one file to download: the database (accounts, results), the
# encrypted scans and reports, and the two keys that open them (MASTER_KEY, AUDIT_HEAD_KEY).
# The file is locked with a passphrase you choose. Without it nobody can open the file, also not we.
#   bash backup.sh
# The app stops for a moment, so that database and files fit together, and starts again.
set -Eeuo pipefail
# shellcheck source=deploy/lib.sh
. "$(dirname "$(readlink -f "$0")")/lib.sh"
need_root
need_setup

say "Backup"
if [ -z "${NS_BACKUP_PASSPHRASE+set}" ]; then
  echo "   Choose a passphrase of at least 12 characters and keep it in your password manager."
  echo "   Lost passphrase = lost backup. The text does not appear while you type."
  read -rs -p "   Passphrase: " NS_BACKUP_PASSPHRASE
  echo
  read -rs -p "   Once more:  " again
  echo
  [ "$again" = "$NS_BACKUP_PASSPHRASE" ] || die "The two are not the same. Nothing was done."
fi
[ "${#NS_BACKUP_PASSPHRASE}" -ge 12 ] || die "At least 12 characters. Nothing was done."
pg_up || die "PostgreSQL does not run. Start the app first: bash $APP/deploy/start.sh"

work="$(mktemp -d "$NS_HOME/run/backup.XXXXXX")"
chmod 700 "$work"
stopped=""
cleanup() {
  find "${work:?}" -delete 2>/dev/null || true
  if [ -n "$stopped" ]; then bash "$APP/deploy/start.sh"; fi
}
trap cleanup EXIT

if running api || running worker; then
  stopped=yes
  bash "$APP/deploy/stop.sh" api worker
fi

runuser -u postgres -- pg_dump -p "$(pg_port)" -Fc --no-owner --no-privileges "$(env_value POSTGRES_DB)" >"$work/database.dump"
grep -E '^(MASTER_KEY|AUDIT_HEAD_KEY)=' "$ENV_FILE" >"$work/keys.env"
[ "$(wc -l <"$work/keys.env")" -eq 2 ] || die "The keys are missing in .env"
git -c safe.directory="$APP" -C "$APP" log -1 --format='%H' >"$work/version.txt"

# On RunPod /workspace is what the file browser of JupyterLab shows, so the file can be downloaded there.
target_dir="$NS_HOME/backups"
if [ -d /workspace ]; then target_dir=/workspace; fi
mkdir -p "$target_dir"
file="$target_dir/neuroscan-backup-$(date -u +%Y%m%d-%H%M%S).tar.gpg"
export GNUPGHOME="$work/gpg"
mkdir -m 700 "$GNUPGHOME"
(umask 077 && tar -C "$work" -cf - database.dump keys.env version.txt -C "$NS_HOME" storage |
  gpg --batch --yes --quiet --pinentry-mode loopback --passphrase-fd 3 --symmetric --cipher-algo AES256 \
    --s2k-mode 3 --s2k-count 65011712 --s2k-digest-algo SHA512 -o "$file.part" 3<<<"$NS_BACKUP_PASSPHRASE")
# Read it back before saying that it is good.
inside="$(gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 3 --decrypt "$file.part" 3<<<"$NS_BACKUP_PASSPHRASE" |
  tar -tf -)" || inside=""
grep -qx database.dump <<<"$inside" || die "The backup cannot be read back. Do NOT terminate the server; run backup.sh again."
mv "$file.part" "$file"
gpgconf --kill all 2>/dev/null || true

ok "$(du -h "$file" | cut -f1)  $file"
echo "   SHA-256: $(sha256sum "$file" | cut -d' ' -f1)"
echo
echo "   Now DOWNLOAD this file to your laptop and compare its size BEFORE you terminate the server."
