#!/usr/bin/env bash
# Off-box watchdog for Krishna GPT.
#
# This must NOT run on the bot's own instance. An on-box check cannot report
# that instance being stopped, OOM-killed or reclaimed by Oracle, because the
# reporter dies with the thing it watches.
#
# Exit 0 = healthy, 1 = down (reason on stdout).
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
[ -f "$HERE/oci-env.sh" ] && . "$HERE/oci-env.sh"

HOST="${KRISHNA_HOST:?KRISHNA_HOST not set}"
KEY="${KRISHNA_SSH_KEY:-$HOME/.ssh/krishna_oracle}"
MAX_AGE="${KRISHNA_MAX_HEARTBEAT_AGE:-300}"       # seconds
STAMP_DIR="${TMPDIR:-/tmp}/krishna-watchdog"
mkdir -p "$STAMP_DIR"

alert() {                                          # $1 = symptom key, $2 = text
  local key="$1" text="$2" stamp="$STAMP_DIR/$1.last"
  echo "$text"
  # throttle: at most one alert per symptom per hour
  if [ -f "$stamp" ]; then
    local age=$(( $(date +%s) - $(cat "$stamp" 2>/dev/null || echo 0) ))
    [ "$age" -lt 3600 ] && { echo "(alert throttled, ${age}s since last)"; return; }
  fi
  if [ -z "${KRISHNA_ALERT_CHAT_ID:-}" ]; then
    echo "(KRISHNA_ALERT_CHAT_ID unset - logging only)"
    return 0
  fi
  local token="${TELEGRAM_BOT_TOKEN:-}"
  if [ -z "$token" ] && [ -f "$HOME/.krishna-alert-token" ]; then
    token=$(cat "$HOME/.krishna-alert-token")
  fi
  [ -z "$token" ] && { echo "(no bot token available for alerting)"; return 0; }
  curl -s --max-time 20 -X POST \
       "https://api.telegram.org/bot${token}/sendMessage" \
       -d chat_id="$KRISHNA_ALERT_CHAT_ID" \
       --data-urlencode "text=🚨 Krishna GPT: $text" >/dev/null
  date +%s > "$stamp"
}

# ── 1. Is the host reachable at all? ──────────────────────────────────────────
# The key on this host is restricted by a forced command on the bot host, so
# whatever we send, the remote only ever prints the heartbeat's mtime. That
# means a compromise of this watchdog cannot be used to log into the bot.
STAMP=$(ssh -i "$KEY" -o StrictHostKeyChecking=accept-new -o ConnectTimeout=15 \
        -o BatchMode=yes "ubuntu@$HOST" true 2>/dev/null | tr -dc '0-9')

if [ -z "$STAMP" ]; then
  alert unreachable "host $HOST is unreachable or has no heartbeat (instance stopped, reclaimed, or network down)"
  exit 1
fi
AGE=$(( $(date +%s) - STAMP ))

# ── 2. Is the event loop still beating? ───────────────────────────────────────
if [ "$AGE" -gt "$MAX_AGE" ]; then
  alert stale "heartbeat is ${AGE}s old (limit ${MAX_AGE}s) on $HOST - the bot process is up but its event loop is not running"
  exit 1
fi

echo "healthy: heartbeat ${AGE}s old on $HOST"
exit 0
