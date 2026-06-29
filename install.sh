#!/usr/bin/env bash
# MaiDear Shop — автоустановщик. Запуск: sudo bash install.sh ВАШ_ДОМЕН
set -e

DOMAIN="${1:-}"
PKG_DIR="$(cd "$(dirname "$0")" && pwd)"
SRC="$PKG_DIR/maidear-shop"
DIR="/root/maidear-shop"     # целевая директория установки

if [ -z "$DOMAIN" ]; then
  echo "Использование: sudo bash install.sh ВАШ_ДОМЕН   (например maidear.shop)"; exit 1
fi
if [ "$(id -u)" != "0" ]; then echo "Запускать от root/sudo."; exit 1; fi
if [ ! -d "$SRC" ]; then echo "Не найдена папка maidear-shop рядом с install.sh"; exit 1; fi

echo ">>> 1/7 системные пакеты"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3-venv python3-pip nginx certbot python3-certbot-nginx >/dev/null

echo ">>> 2/7 копирую код в $DIR"
mkdir -p "$DIR"
cp -r "$SRC/." "$DIR/"
cd "$DIR"

# .env: берём подготовленный, иначе шаблон
if [ ! -f "$DIR/.env" ]; then
  if [ -f "$PKG_DIR/.env" ]; then cp "$PKG_DIR/.env" "$DIR/.env";
  else cp "$PKG_DIR/.env.example" "$DIR/.env"; echo "!!! Заполни $DIR/.env перед стартом (BOT_TOKEN, API_KEY и пр.)"; fi
fi

echo ">>> 3/7 правлю абсолютные пути под $DIR"
sed -i "s#/root/maidear-shop#$DIR#g" "$DIR"/*.py

echo ">>> 4/7 venv + зависимости"
python3 -m venv "$DIR/venv"
"$DIR/venv/bin/pip" install --quiet --upgrade pip
"$DIR/venv/bin/pip" install --quiet -r "$DIR/requirements.txt"

echo ">>> 5/7 systemd-сервисы"
PY="$DIR/venv/bin/python3"; UVICORN="$DIR/venv/bin/uvicorn"
cat >/etc/systemd/system/maidear-shop.service <<UNIT
[Unit]
Description=MaiDear shop (FastAPI)
After=network.target
[Service]
WorkingDirectory=$DIR
EnvironmentFile=$DIR/.env
ExecStart=$UVICORN main:app --host 127.0.0.1 --port 8000 --no-access-log
Restart=always
RestartSec=3
[Install]
WantedBy=multi-user.target
UNIT
cat >/etc/systemd/system/maidear-bot.service <<UNIT
[Unit]
Description=MaiDear telegram bot
After=network.target
[Service]
WorkingDirectory=$DIR
EnvironmentFile=$DIR/.env
ExecStart=$PY bot.py
Restart=always
RestartSec=3
[Install]
WantedBy=multi-user.target
UNIT
cat >/etc/systemd/system/maidear-worker.service <<UNIT
[Unit]
Description=MaiDear worker
After=network.target
[Service]
WorkingDirectory=$DIR
EnvironmentFile=$DIR/.env
ExecStart=$PY worker.py
Restart=always
RestartSec=3
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now maidear-shop maidear-bot maidear-worker

echo ">>> 6/7 nginx ($DOMAIN -> 127.0.0.1:8000)"
cat >/etc/nginx/sites-available/maidear <<NGINX
server {
    listen 80;
    server_name $DOMAIN www.$DOMAIN;
    client_max_body_size 25m;
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
    }
}
NGINX
ln -sf /etc/nginx/sites-available/maidear /etc/nginx/sites-enabled/maidear
nginx -t && systemctl reload nginx

echo ">>> 7/7 готово."
echo "------------------------------------------------------------"
echo "Сервисы:"; systemctl is-active maidear-shop maidear-bot maidear-worker
echo
echo "Дальше:"
echo "  1) SSL:    certbot --nginx -d $DOMAIN -d www.$DOMAIN"
echo "  2) Кнопка бота (Mini App):"
echo "     curl -s \"https://api.telegram.org/bot\$BOT_TOKEN/setChatMenuButton\" -H 'Content-Type: application/json' \\"
echo "       -d '{\"menu_button\":{\"type\":\"web_app\",\"text\":\"Магазин\",\"web_app\":{\"url\":\"https://$DOMAIN/\"}}}'"
echo "  3) Админка: https://$DOMAIN/admin  (логин = значение API_KEY из .env)"
echo "  Если хостинг блокирует Telegram — пропиши TELEGRAM_PROXY в $DIR/.env и перезапусти сервисы."
echo "------------------------------------------------------------"
