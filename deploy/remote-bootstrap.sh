#!/usr/bin/env bash
# Runs ON the Oracle instance. Idempotent.
set -euo pipefail
APP=/opt/krishna-gpt
STATE=/var/lib/krishna-gpt
say() { printf '\n>> %s\n' "$*"; }

# ── 1. Swap FIRST: the index build must not be OOM-killed on a 1GB box ────────
if ! swapon --show | grep -q /swapfile; then
  say "creating 2GB swap"
  sudo fallocate -l 2G /swapfile || sudo dd if=/dev/zero of=/swapfile bs=1M count=2048
  sudo chmod 600 /swapfile && sudo mkswap /swapfile >/dev/null && sudo swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
  echo 'vm.swappiness=10' | sudo tee /etc/sysctl.d/99-krishna.conf >/dev/null
  sudo sysctl -q -w vm.swappiness=10
else say "swap already present"; fi
free -m | sed -n '1p;3p'

# ── 2. System packages ────────────────────────────────────────────────────────
say "installing system packages"
sudo DEBIAN_FRONTEND=noninteractive apt-get update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
     python3-venv python3-dev build-essential git logrotate unattended-upgrades >/dev/null
python3 --version

# journald must not fill a 48GB disk
sudo sed -i 's/^#\?SystemMaxUse=.*/SystemMaxUse=200M/' /etc/systemd/journald.conf
grep -q '^SystemMaxUse' /etc/systemd/journald.conf || echo 'SystemMaxUse=200M' | sudo tee -a /etc/systemd/journald.conf >/dev/null
sudo systemctl restart systemd-journald

# security updates only; never auto-reboot mid-conversation
sudo tee /etc/apt/apt.conf.d/52krishna-unattended >/dev/null <<'CONF'
Unattended-Upgrade::Allowed-Origins { "${distro_id}:${distro_codename}-security"; };
Unattended-Upgrade::Automatic-Reboot "false";
CONF
sudo unattended-upgrade --dry-run >/dev/null 2>&1 && say "unattended-upgrades OK" || say "unattended-upgrades dry-run warned (non-fatal)"

# ── 3. Service account and directories ────────────────────────────────────────
id krishna >/dev/null 2>&1 || sudo useradd --system --home "$APP" --shell /usr/sbin/nologin krishna
sudo mkdir -p "$APP" "$STATE" /etc/krishna-gpt
sudo chown -R krishna:krishna "$APP" "$STATE"
sudo chmod 755 "$APP"; sudo chmod 750 "$STATE"
say "app=$APP state=$STATE owner=krishna"

# ── 4. Virtualenv + dependencies (versions proven by the working venv) ────────
if [ ! -x "$APP/.venv/bin/python" ]; then
  say "creating virtualenv"
  sudo -u krishna python3 -m venv "$APP/.venv"
fi
say "installing python dependencies (no cache: 1GB box)"
sudo -u krishna "$APP/.venv/bin/pip" install -q --no-cache-dir --upgrade pip wheel
sudo -u krishna "$APP/.venv/bin/pip" install -q --no-cache-dir \
     "chromadb==1.0.20" "onnxruntime==1.22.1" "python-telegram-bot==22.7" \
     "google-genai==1.69.0" "python-dotenv==1.2.2"
sudo -u krishna "$APP/.venv/bin/python" -c "import chromadb, onnxruntime, telegram, google.genai; print('imports OK')"
