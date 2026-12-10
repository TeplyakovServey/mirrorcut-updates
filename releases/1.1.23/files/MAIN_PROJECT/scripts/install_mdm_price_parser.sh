#!/usr/bin/env bash
# Установка ежедневного парсера цен МДМ (systemd timer).
# Запуск на сервере из корня проекта (FINAL_SERVICE или FINAL_WINDOW):
#   chmod +x MAIN_PROJECT/scripts/install_mdm_price_parser.sh
#   ./MAIN_PROJECT/scripts/install_mdm_price_parser.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SERVICE_SRC="$ROOT/MAIN_PROJECT/scripts/systemd/mdm-price-parser.service"
TIMER_SRC="$ROOT/MAIN_PROJECT/scripts/systemd/mdm-price-parser.timer"
VENV_PY="$ROOT/.venv/bin/python"
SCRIPT="$ROOT/MAIN_PROJECT/scripts/update_mdm_prices_daily.py"

if [[ ! -f "$SCRIPT" ]]; then
  echo "Не найден $SCRIPT"
  exit 1
fi

if [[ ! -x "$VENV_PY" ]]; then
  echo "Нет venv: $VENV_PY — создайте .venv и установите requests beautifulsoup4 lxml"
  exit 1
fi

"$VENV_PY" -c "import requests, bs4, lxml" 2>/dev/null || {
  echo "Устанавливаю зависимости парсера в venv..."
  "$VENV_PY" -m pip install -q requests beautifulsoup4 lxml
}

TMP_SERVICE="$(mktemp)"
sed "s|/root/FINAL_SERVICE|$ROOT|g" "$SERVICE_SRC" > "$TMP_SERVICE"
sudo cp "$TMP_SERVICE" /etc/systemd/system/mdm-price-parser.service
rm -f "$TMP_SERVICE"
sudo cp "$TIMER_SRC" /etc/systemd/system/mdm-price-parser.timer

sudo systemctl daemon-reload
sudo systemctl enable --now mdm-price-parser.timer
echo "Timer enabled. Проверка:"
systemctl list-timers mdm-price-parser.timer --no-pager || true
echo ""
echo "Ручной прогон:"
echo "  sudo systemctl start mdm-price-parser.service"
echo "  journalctl -u mdm-price-parser.service -n 50 --no-pager"
