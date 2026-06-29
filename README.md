# MaiDear Shop — пакет для развёртывания

Telegram Mini App магазин игровой валюты: **FastAPI бэкенд + Telegram-бот (long polling) + воркер**, БД SQLite. Фронт — SPA (Mini App) на чистом HTML/JS.

## Что внутри пакета
```
maidear-shop/            # весь код магазина
  main.py                # FastAPI бэкенд (API + отдача Mini App), uvicorn :8000
  bot.py                 # Telegram-бот (long polling)
  worker.py              # фоновый воркер (обработка заказов/очередей)
  database.py            # схема + работа с SQLite
  adb_module.py          # вспом. модуль
  supercell_auth.py      # вспом. модуль
  *.html                 # index (Mini App), admin, юр-страницы, 404 и т.д.
  header.jpg, photos/    # картинки (в т.ч. game_*.png — иконки игр, отдаются локально)
  muro.db                # БД с КАТАЛОГОМ (55 товаров), клиентские данные вычищены
  requirements.txt       # точные версии зависимостей
deploy/                  # референс-конфиги с боевого сервера (systemd-юниты, nginx)
install.sh               # автоустановщик (venv, зависимости, systemd, nginx)
.env.example             # шаблон конфигурации (заполнить секретами)
README.md                # этот файл
```

## Требования
- Ubuntu 22.04 / 24.04 (или совместимый Linux), root/sudo.
- Python **3.12**, nginx, certbot (для SSL). Всё ставит `install.sh`.
- Домен с A-записью на IP сервера (для Mini App обязателен HTTPS).
- Бот в Telegram (токен от @BotFather).

## Быстрая установка
```bash
tar -xzf maidear-shop-handoff.tar.gz
cd maidear-shop-handoff
cp .env.example maidear-shop/.env
nano maidear-shop/.env          # вписать BOT_TOKEN, API_KEY и пр. (см. ниже)
sudo bash install.sh ВАШ_ДОМЕН  # напр.: sudo bash install.sh maidear.shop
```
`install.sh`: ставит системные пакеты, создаёт venv + зависимости, чинит пути под вашу директорию, создаёт и запускает systemd-сервисы (shop/bot/worker), настраивает nginx. После — выдаст команды для SSL и BotFather.

Затем выпустить SSL и проверить:
```bash
sudo certbot --nginx -d ВАШ_ДОМЕН -d www.ВАШ_ДОМЕН
sudo systemctl status maidear-shop maidear-bot maidear-worker
```

## Конфигурация (.env)
| Переменная | Назначение |
|------------|-----------|
| `BOT_TOKEN` | Токен бота от @BotFather. **Обязательно.** |
| `ADMIN_ID` | Telegram ID администратора (числовой). |
| `API_KEY` | Длинный токен — это **пароль входа в /admin** и ключ к API. Сгенерировать свой (`openssl rand -base64 24`). |
| `ADMIN_PASSWORD` | Доп. пароль (исторический; вход в админку идёт по API_KEY). |
| `TELEGRAM_PROXY` | SOCKS5/HTTP-прокси для доступа к api.telegram.org. **Пусто = прямое подключение** (норм для большинства серверов). Если хостинг блокирует Telegram (частый случай в РФ) — указать свой прокси, напр. `socks5h://127.0.0.1:1080`. |
| `ANTHROPIC_API_KEY` | (опц.) ключ Claude, если используете ИИ-функции. Свой. |
| `PLATEGA_MERCHANT_ID`, `PLATEGA_API_KEY` | (опц.) приём платежей через Platega.io. Заполнять когда нужно. |
| `PROXY_SERVER/USER/PASS` | устаревшие поля, не используются кодом — можно игнорировать. |

## После установки
1. **SSL**: `sudo certbot --nginx -d ВАШ_ДОМЕН -d www.ВАШ_ДОМЕН`.
2. **Menu Button бота** (кнопка, открывающая Mini App) — выполнить один раз:
   ```bash
   curl -s "https://api.telegram.org/bot$BOT_TOKEN/setChatMenuButton" \
     -H "Content-Type: application/json" \
     -d '{"menu_button":{"type":"web_app","text":"Магазин","web_app":{"url":"https://ВАШ_ДОМЕН/"}}}'
   ```
   (если сервер блокирует Telegram — выполнить через свой прокси `--proxy`).
3. **Админка**: `https://ВАШ_ДОМЕН/admin`, логин — значение `API_KEY` (вставить, не набирать). Товары/категории/баннер/промокоды — там.

## Важные нюансы (читать!)
- **Прокси к Telegram.** Бот, бэкенд и воркер ходят в `api.telegram.org`. По умолчанию (пустой `TELEGRAM_PROXY`) — напрямую. Если ваш хостинг режет Telegram — поднимите свой прокси и пропишите `TELEGRAM_PROXY`. (У прежнего владельца это был SOCKS5-туннель на другой сервер — `deploy/maidear-tunnel.service` приложен как пример, но он завязан на чужую инфраструктуру, его НЕ используйте.)
- **Пути.** В коде есть абсолютные пути к директории установки — `install.sh` автоматически подменяет их на вашу папку. Если ставите вручную не в `/root/maidear-shop`, прогоните `sed -i 's#/root/maidear-shop#ВАШ_ПУТЬ#g' maidear-shop/*.py`.
- **БД.** Включён каталог (55 товаров) + настройки; **клиентов/заказов нет** (приватность). Чтобы перенести живую базу клиентов — возьмите боевой `muro.db` у прежнего владельца и положите вместо этого. Имя файла `muro.db` — историческое, не переименовывать.
- **Секреты.** В пакете их нет (только шаблон). Боевые значения (`BOT_TOKEN` и др.) запросите у прежнего владельца. Рекомендуется **перевыпустить токен бота** через @BotFather и сгенерировать новый `API_KEY` при смене владельца.

## Сервисы
- `maidear-shop` — uvicorn `main:app` на `127.0.0.1:8000` (nginx проксирует домен сюда).
- `maidear-bot` — long-polling бот (`bot.py`).
- `maidear-worker` — фоновая обработка (`worker.py`).
Управление: `systemctl {status|restart|stop} maidear-shop maidear-bot maidear-worker`.
Логи: `journalctl -u maidear-bot -f`.
