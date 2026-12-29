#!/usr/bin/env bash
# Puts a backup of backup.sh back on a new server (run setup_server.sh there first).
#   bash restore.sh /workspace/neuroscan-backup-....tar.gpg
# It REPLACES the database, the scans and the two keys of this server. The old database and files are kept
# beside the new ones, in case the wrong backup was chosen.
set -Eeuo pipefail
# shellcheck source=deploy/lib.sh
. "$(dirname "$(readlink -f "$0")")/lib.sh"
need_root
need_setup
file="${1:-}"
[ -f "$file" ] || die "Give the backup file: bash restore.sh /workspace/neuroscan-backup-DATE.tar.gpg"
pg_up || die "PostgreSQL does not run. Start the app first: bash $APP/deploy/start.sh"

db="$(env_value POSTGRES_DB)" db_user="$(env_value POSTGRES_USER)"
psql=(runuser -u postgres -- psql -p "$(pg_port)" -v ON_ERROR_STOP=1 -qAt)

say "Restore"
accounts="$("${psql[@]}" -d "$db" <<<"SELECT count(*) FROM users;")"
echo "   This server has $accounts accounts now. They are replaced by those of the backup."
if [ -z "${NS_RESTORE_YES:-}" ]; then
  read -r -p "   Type REPLACE to go on: " answer
  [ "$answer" = REPLACE ] || die "Nothing was changed."
fi
if [ -z "${NS_BACKUP_PASSPHRASE+set}" ]; then
  read -rs -p "   Passphrase of the backup: " NS_BACKUP_PASSPHRASE
  echo
fi

work="$(mktemp -d "$NS_HOME/run/restore.XXXXXX")"
chmod 700 "$work"
trap 'find "${work:?}" -delete 2>/dev/null || true' EXIT
export GNUPGHOME="$work/gpg"
mkdir -m 700 "$GNUPGHOME"
gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 3 --decrypt -o "$work/backup.tar" "$file" 3<<<"$NS_BACKUP_PASSPHRASE" ||
  die "Wrong passphrase, or the file is damaged. Nothing was changed."
gpgconf --kill all 2>/dev/null || true
mkdir "$work/new"
tar -C "$work/new" --no-same-owner -xf "$work/backup.tar"
rm -f "${work:?}/backup.tar"
if [ ! -s "$work/new/database.dump" ] || [ ! -s "$work/new/keys.env" ] || [ ! -d "$work/new/storage" ]; then
  die "This is not a complete backup. Nothing was changed."
fi
ok "opened"

# First into a second database: when this fails, nothing of the running app was touched.
stamp="$(date -u +%Y%m%d%H%M%S)"
"${psql[@]}" <<<"CREATE DATABASE \"restore_$stamp\" OWNER \"$db_user\" TEMPLATE template0 ENCODING 'UTF8' LOCALE 'C.UTF-8';"
runuser -u postgres -- pg_restore -p "$(pg_port)" --exit-on-error --no-owner --no-privileges \
  --role="$db_user" -d "restore_$stamp" <"$work/new/database.dump" || die "The database could not be read. Nothing was changed."
ok "database read"

bash "$APP/deploy/stop.sh" api worker
"${psql[@]}" <<SQL
SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$db';
ALTER DATABASE "$db" RENAME TO "before_$stamp";
ALTER DATABASE "restore_$stamp" RENAME TO "$db";
SQL
mv "$STORAGE" "$NS_HOME/storage.before-$stamp"
mv "$work/new/storage" "$STORAGE"
cp -p "$ENV_FILE" "$NS_HOME/secrets/env.before-$stamp"
"$APP/backend/.venv/bin/python" "$APP/deploy/tools/set_env.py" "$ENV_FILE" --from "$work/new/keys.env"
chown -R "$NS_USER:$NS_USER" "$STORAGE" "$NS_HOME/secrets"
chmod 700 "$STORAGE"
ok "files and keys in place"

app_python -m alembic upgrade head >>"$LOGS/setup.log" 2>&1 || die "The database could not be brought up to date. See $LOGS/setup.log"
app_python -m app.cli audit-verify || echo "   The check of the audit log found something (text above). The app still works."
bash "$APP/deploy/start.sh"
wait_until 60 answers "$LOCAL_URL/health" || die "The app does not answer. Run: bash $APP/deploy/status.sh"
ok "restored: $("${psql[@]}" -d "$db" <<<"SELECT count(*) FROM users;") accounts"
echo "   The models load again now; wait 2 minutes, then: bash $APP/deploy/status.sh"
