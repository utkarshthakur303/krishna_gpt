#!/usr/bin/env bash
# Runs ON the instance: install units, build the index, start the bot.
set -euo pipefail
APP=/opt/krishna-gpt
STATE=/var/lib/krishna-gpt
say() { printf '\n>> %s\n' "$*"; }

# chromadb's pydantic settings stat `.env` relative to the CWD. If that CWD is
# /home/ubuntu, the krishna user cannot traverse it and the import dies with
# EACCES. Anchor every step in $APP, which krishna owns.
cd "$APP"

SHAPE="${1:?usage: install-service.sh <a1|micro>}"
echo "$SHAPE" | sudo tee /etc/krishna-gpt/shape >/dev/null
say "shape recorded: $SHAPE"

# ── Build the index, forced ───────────────────────────────────────────────────
# force=True is deliberate: a non-empty store must never be trusted, because the
# repo's committed index holds vectors built before English was embedded.
say "building vector index (forced)"
sudo -u krishna env -C "$APP" HOME="$APP" KRISHNA_CHROMA_DIR="$STATE/chroma" \
  "$APP/.venv/bin/python" - <<'PY'
import sys
sys.path.insert(0, "/opt/krishna-gpt")
from services.vector_store import build_index, get_relevant_passages
n = build_index(force=True)
print(f"indexed {n} verses")
if n != 700:
    sys.exit(f"FATAL: expected 700 verses, indexed {n}")
probe = get_relevant_passages("I am afraid of death", k=1)
print("probe:", probe.replace("\n", " | ")[:160])
if not probe.strip():
    sys.exit("FATAL: retrieval returned empty")
if not any(c.isascii() and c.isalpha() for c in probe):
    sys.exit("FATAL: retrieval returned no English text")
print("index validated")
PY

# ── Single-poller guarantee ───────────────────────────────────────────────────
# Two pollers on one token make Telegram return 409 and both break. Refuse to
# start rather than create that state.
say "checking no other poller holds this token"
set +e
TOKEN=$(sudo grep -oP '(?<=^TELEGRAM_BOT_TOKEN=).*' /etc/krishna-gpt/krishna.env | tr -d '"'"'"'')
RESP=$(curl -s --max-time 20 "https://api.telegram.org/bot${TOKEN}/getUpdates?timeout=0&limit=1")
set -e
if printf '%s' "$RESP" | grep -q '"error_code":409'; then
  echo "FATAL: another process is already polling this bot token."
  echo "       Stop it before starting here, or the bot breaks for everyone."
  exit 1
fi
if ! printf '%s' "$RESP" | grep -q '"ok":true'; then
  echo "WARNING: unexpected getUpdates response: $(printf '%s' "$RESP" | head -c 200)"
fi
say "token is free"

# ── Install units ─────────────────────────────────────────────────────────────
sudo cp "$APP/deploy/krishna-bot.service" /etc/systemd/system/
sudo cp "$APP/deploy/krishna-keeper.service" /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now krishna-bot.service
sudo systemctl enable --now krishna-keeper.service
sleep 8
say "status"
systemctl is-active krishna-bot && systemctl is-enabled krishna-bot
systemctl is-active krishna-keeper && systemctl is-enabled krishna-keeper
