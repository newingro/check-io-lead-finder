#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────
# CHECK-iO Lead Finder — installazione su una macchina Google Cloud
# (e2-micro del livello gratuito, Debian 12 o Ubuntu 24.04).
#
# Uso, dalla finestra SSH della macchina:
#   curl -fsSL https://raw.githubusercontent.com/newingro/check-io-lead-finder/main/deploy/gcp/setup.sh | sudo bash
#
# Si può rilanciare quando si vuole: non rompe nulla e non tocca le variabili già scritte.
# Le chiavi NON stanno qui: si scrivono a mano in /etc/checkio-bot.env sulla macchina.
# ─────────────────────────────────────────────────────────────
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/newingro/check-io-lead-finder.git}"
APP_DIR=/opt/checkio-bot
ENV_FILE=/etc/checkio-bot.env
BOT_USER=checkio
BOT_HOME=/var/lib/checkio

if [ "$(id -u)" -ne 0 ]; then
  echo "Lancia lo script con sudo." >&2
  exit 1
fi

echo "1/7 Pacchetti di sistema"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y -qq
apt-get install -y -qq git curl ca-certificates >/dev/null

echo "2/7 Memoria di scorta (la macchina gratuita ha 1 GB di RAM)"
if ! swapon --show | grep -q /swapfile; then
  fallocate -l 1G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile >/dev/null
  swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

echo "3/7 Utente dedicato al bot"
id -u "$BOT_USER" >/dev/null 2>&1 || useradd --system --create-home --home-dir "$BOT_HOME" --shell /usr/sbin/nologin "$BOT_USER"

echo "4/7 uv (installa Python 3.13 senza toccare quello di sistema)"
if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh >/dev/null
fi

echo "5/7 Codice del bot"
if [ ! -d "$APP_DIR/.git" ]; then
  git clone -q "$REPO_URL" "$APP_DIR"
fi
chown -R "$BOT_USER:$BOT_USER" "$APP_DIR"
runuser -u "$BOT_USER" -- git -C "$APP_DIR" pull -q --ff-only
runuser -u "$BOT_USER" -- env HOME="$BOT_HOME" uv venv -q --allow-existing --python 3.13 "$APP_DIR/.venv"
runuser -u "$BOT_USER" -- env HOME="$BOT_HOME" uv pip install -q --python "$APP_DIR/.venv/bin/python" -r "$APP_DIR/requirements.txt"

echo "6/7 File delle variabili (solo nomi: i valori li scrivi tu)"
if [ ! -f "$ENV_FILE" ]; then
  install -m 600 -o root -g root "$APP_DIR/deploy/gcp/checkio-bot.env.example" "$ENV_FILE"
fi

echo "7/7 Servizi: bot sempre acceso + aggiornamento automatico ogni 5 minuti"
install -m 644 "$APP_DIR/deploy/gcp/checkio-bot.service" /etc/systemd/system/checkio-bot.service
install -m 644 "$APP_DIR/deploy/gcp/checkio-bot-update.service" /etc/systemd/system/checkio-bot-update.service
install -m 644 "$APP_DIR/deploy/gcp/checkio-bot-update.timer" /etc/systemd/system/checkio-bot-update.timer
systemctl daemon-reload
systemctl enable -q checkio-bot.service
systemctl enable -q --now checkio-bot-update.timer

if grep -Eq "^TELEGRAM_BOT_TOKEN=.+" "$ENV_FILE" && grep -Eq "^DATABASE_URL=.+" "$ENV_FILE"; then
  systemctl restart checkio-bot.service
  echo
  echo "✅ Bot avviato. Controllo: sudo systemctl status checkio-bot   ·   log: sudo journalctl -u checkio-bot -f"
else
  echo
  echo "➡️  Ultimo passo: scrivi le variabili con"
  echo "      sudo nano $ENV_FILE"
  echo "    (incolla i valori copiati da Railway, salva con Ctrl+O, Invio, esci con Ctrl+X), poi avvia con"
  echo "      sudo systemctl restart checkio-bot"
fi
