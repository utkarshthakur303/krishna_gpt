#!/usr/bin/env bash
# Move the bot from the AMD micro to the Arm A1 instance.
#
# Only ONE process may poll a Telegram token: a second poller makes Telegram
# return HTTP 409 and BOTH break. So the micro is stopped first, and only then
# is A1 started. The brief gap is deliberate and is the safe ordering.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/oci-env.sh"
KEY="${KRISHNA_SSH_KEY}"
MICRO="${KRISHNA_HOST}"
A1="${KRISHNA_A1_HOST:?A1 host unknown - re-run provision/hunt first}"
say() { printf '\n>> %s\n' "$*"; }
m() { ssh -i "$KEY" -o ConnectTimeout=15 ubuntu@"$MICRO" "$@"; }
a() { ssh -i "$KEY" -o ConnectTimeout=15 ubuntu@"$A1" "$@"; }

say "pre-flight: A1 index must be ready before we stop serving"
READY=$(a 'sudo bash /opt/krishna-gpt/deploy/krun.sh -c "from services.vector_store import index_ready; print(index_ready())"' 2>/dev/null | tail -1)
if [ "$READY" != "True" ]; then
  echo "ABORT: A1 index_ready=$READY - refusing to cut over to an ungrounded bot"
  exit 1
fi
say "A1 index is ready"

say "stopping the bot on the micro (releases the Telegram token)"
m 'sudo systemctl disable --now krishna-bot krishna-keeper 2>&1 | tail -1; systemctl is-active krishna-bot krishna-keeper | tr "\n" " "'
sleep 5

say "starting the bot on A1 (shape=a1 -> keeper uses memory, burns no CPU)"
a 'sudo bash /opt/krishna-gpt/deploy/install-service.sh a1' 2>&1 | tail -12

say "verifying A1"
a 'systemctl is-active krishna-bot krishna-keeper | tr "\n" " "; echo
   sudo journalctl -u krishna-keeper --no-pager -n 3 | grep -a keeper | tail -2'
