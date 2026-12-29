#!/usr/bin/env bash
# When the mail server refuses: emails stay on this server from now on, and last_email.sh shows the newest one.
# To send real emails again: run setup_server.sh and give the Brevo login.
set -euo pipefail
# shellcheck source=deploy/lib.sh
. "$(dirname "$(readlink -f "$0")")/lib.sh"
need_root
need_setup
SMTP_SECURITY=none SMTP_HOST=127.0.0.1 SMTP_PORT=1025 SMTP_USERNAME="" SMTP_PASSWORD="" \
  "$APP/backend/.venv/bin/python" "$APP/deploy/tools/set_env.py" "$ENV_FILE" \
  SMTP_SECURITY SMTP_HOST SMTP_PORT SMTP_USERNAME SMTP_PASSWORD
bash "$APP/deploy/stop.sh" api
bash "$APP/deploy/start.sh"
