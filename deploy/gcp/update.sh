#!/usr/bin/env bash
# Aggiornamento automatico (lo lancia il timer ogni 5 minuti): se su GitHub c'è codice nuovo,
# lo scarica, aggiorna le librerie e riavvia il bot. Come faceva Railway a ogni pubblicazione.
# Tutto dentro main(): bash legge lo script intero prima di eseguirlo, anche se l'aggiornamento lo cambia.
set -euo pipefail

main() {
  local app_dir=/opt/checkio-bot bot_user=checkio bot_home=/var/lib/checkio
  as_bot() { runuser -u "$bot_user" -- env HOME="$bot_home" "$@"; }

  as_bot git -C "$app_dir" fetch -q origin main
  local current latest
  current=$(as_bot git -C "$app_dir" rev-parse HEAD)
  latest=$(as_bot git -C "$app_dir" rev-parse origin/main)
  if [ "$current" = "$latest" ]; then
    return 0
  fi
  echo "Aggiornamento ${current:0:7} → ${latest:0:7}"
  as_bot git -C "$app_dir" merge -q --ff-only origin/main
  as_bot uv pip install -q --python "$app_dir/.venv/bin/python" -r "$app_dir/requirements.txt"
  # file dei servizi aggiornati insieme al codice
  install -m 644 "$app_dir/deploy/gcp/checkio-bot.service" /etc/systemd/system/checkio-bot.service
  install -m 644 "$app_dir/deploy/gcp/checkio-bot-update.service" /etc/systemd/system/checkio-bot-update.service
  install -m 644 "$app_dir/deploy/gcp/checkio-bot-update.timer" /etc/systemd/system/checkio-bot-update.timer
  systemctl daemon-reload
  systemctl restart checkio-bot.service
}

main "$@"
