#!/usr/bin/env bash
# Without a real mail server the app's emails stay on this server. This prints the newest one, for example to
# copy the link that confirms a new account.
set -euo pipefail
# shellcheck source=deploy/lib.sh
. "$(dirname "$(readlink -f "$0")")/lib.sh"
need_root
need_setup
[ "$(env_value SMTP_SECURITY)" = "none" ] || die "Emails are sent for real. Look in the inbox (and in spam)."
curl -fsS -m 5 http://127.0.0.1:8025/view/latest.txt || die "There is no email yet."
echo
