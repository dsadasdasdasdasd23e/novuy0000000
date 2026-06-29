from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters
from dotenv import load_dotenv
import os, httpx, json, logging

import re
from datetime import datetime, timedelta

async def reminder_job(context):
    job = context.job
    await context.bot.send_message(chat_id=job.chat_id, text=f"⏰ Напоминание: {job.data}")

def parse_remind_time(text):
    text = text.strip().lower()
    # Форматы: 30м, 1ч, 1ч30м, 19:00, 19.00
    m = re.match(r'^(\d+)м$', text)
    if m:
        return timedelta(minutes=int(m.group(1))), None
    m = re.match(r'^(\d+)ч$', text)
    if m:
        return timedelta(hours=int(m.group(1))), None
    m = re.match(r'^(\d+)ч(\d+)м$', text)
    if m:
        return timedelta(hours=int(m.group(1)), minutes=int(m.group(2))), None
    m = re.match(r'^(\d{1,2})[:\.](\d{2})$', text)
    if m:
        now = datetime.now()
        target = now.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        return target - now, target
    return None, None



load_dotenv()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

BOT_TOKEN = os.getenv("BOT_TOKEN")
WEB_APP_URL = "https://maidear.shop/"
API = "http://127.0.0.1:8000"
API_KEY = os.getenv("API_KEY")
PHOTOS_DIR = os.path.expanduser("~/maidear-shop/photos")

import sqlite3 as _sqlite3
def get_role(tg_id):
    conn = _sqlite3.connect("/root/maidear-shop/muro.db")
    cur = conn.cursor()
    cur.execute("SELECT role FROM admins_roles WHERE tg_id=?", (tg_id,))
    row = cur.fetchone()
    conn.close()
    return row[0] if row else 0

def set_role(tg_id, role):
    conn = _sqlite3.connect("/root/maidear-shop/muro.db")
    cur = conn.cursor()
    cur.execute("INSERT OR REPLACE INTO admins_roles (tg_id, role) VALUES (?,?)", (tg_id, role))
    conn.commit()
    conn.close()


ADMIN_ID = int(os.getenv("ADMIN_ID"))

admins = set([ADMIN_ID])
def _load_admins_from_db():
    conn = _sqlite3.connect("/root/maidear-shop/muro.db")
    cur = conn.cursor()
    try:
        cur.execute("SELECT tg_id FROM admins_roles WHERE role >= 1")
        for row in cur.fetchall():
            admins.add(row[0])
    except: pass
    conn.close()
_load_admins_from_db()

EDIT_PHOTO = "edit_photo"
ADD_NAME, ADD_PRICE, ADD_OLD_PRICE, ADD_DISCOUNT, ADD_PHOTO, ADD_CATEGORY, ADD_BADGE = "add_name","add_price","add_old_price","add_discount","add_photo","add_category","add_badge"
EDIT_PRICE, EDIT_DISCOUNT = "edit_price", "edit_discount"
EDIT_PRICE, EDIT_DISCOUNT = "edit_price", "edit_discount"
BANNER_INPUT = "banner_input"
BAN_INPUT = "ban_input"
BAN_REASON = "ban_reason"
PROMO_CODE, PROMO_DISCOUNT, PROMO_BONUS, PROMO_USES = "promo_code","promo_discount","promo_bonus","promo_uses"
BULK_PRICE = "bulk_price"
SUPPORT_REPLY = "support_reply"
BROADCAST_TEXT = "broadcast_text"
SUPPORT_SETUP = "support_setup"
pending_broadcasts = {}  # uid -> text (in-memory; bot restart drops it)

def api_headers():
    return {"x-api-key": API_KEY}

def main_menu_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("💎 Открыть магазин", web_app=WebAppInfo(url=WEB_APP_URL))],
        [InlineKeyboardButton("⭐ Отзывы", url="https://t.me/maidear_otzivi")],
        [InlineKeyboardButton("💬 Поддержка", url="https://t.me/buthowww")],
    ])

async def admin_menu_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📦 Товары",     callback_data="ap_list"),
         InlineKeyboardButton("📋 Заказы",     callback_data="ap_orders")],
        [InlineKeyboardButton("🎟 Промокоды",  callback_data="ap_promos"),
         InlineKeyboardButton("🚫 Баны",       callback_data="ap_bans")],
        [InlineKeyboardButton("🔧 Настройки сайта", callback_data="ap_settings")],
    ])

async def settings_kb():
    async with httpx.AsyncClient(headers=api_headers()) as c:
        snow   = (await c.get(f"{API}/api/snow")).json().get("snow","0")
        maint  = (await c.get(f"{API}/api/maintenance")).json().get("maintenance","0")
        soon_r = await c.get(f"{API}/api/settings")
        soon   = soon_r.json().get("coming_soon","0") if soon_r.status_code == 200 else "0"
    sn  = "❄️ Снег: ВКЛ ✅"   if snow  == "1" else "❄️ Снег: ВЫКЛ"
    mn  = "🔧 Перерыв: ВКЛ ✅" if maint == "1" else "🔧 Перерыв: ВЫКЛ"
    so  = "🔜 Скоро: ВКЛ ✅"   if soon  == "1" else "🔜 Скоро: ВЫКЛ"
    sn_cb  = "ap_snow_off"  if snow  == "1" else "ap_snow_on"
    mn_cb  = "ap_maint_off" if maint == "1" else "ap_maint_on"
    so_cb  = "ap_soon_off"  if soon  == "1" else "ap_soon_on"
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(sn, callback_data=sn_cb),
         InlineKeyboardButton(mn, callback_data=mn_cb)],
        [InlineKeyboardButton(so, callback_data=so_cb)],
        [InlineKeyboardButton("📢 Изменить баннер", callback_data="ap_banner")],
        [InlineKeyboardButton("◀️ Назад", callback_data="ap_menu")],
    ])

async def promos_kb():
    async with httpx.AsyncClient(headers=api_headers()) as c:
        r = await c.get(f"{API}/api/settings")
    conn = _sqlite3.connect("/root/maidear-shop/muro.db")
    rows = conn.execute("SELECT code, discount_percent, bonus_amount, uses_left, expires_at FROM promocodes ORDER BY created_at DESC LIMIT 20").fetchall()
    conn.close()
    btns = []
    for row in rows:
        code, disc, bonus, uses, exp = row
        label = f"🏷 {code}"
        if disc: label += f" -{disc}%"
        if bonus: label += f" +{bonus}₽"
        uses_str = "∞" if uses == -1 else str(uses)
        label += f" [{uses_str}]"
        btns.append([InlineKeyboardButton(label, callback_data=f"ap_promo_info_{code}"),
                     InlineKeyboardButton("🗑", callback_data=f"ap_promo_del_{code}")])
    btns.append([InlineKeyboardButton("➕ Создать промокод", callback_data="ap_promo_new")])
    btns.append([InlineKeyboardButton("◀️ Назад", callback_data="ap_menu")])
    return InlineKeyboardMarkup(btns)

async def bans_kb():
    async with httpx.AsyncClient(headers=api_headers()) as c:
        r = await c.get(f"{API}/api/admin/banned")
    banned = r.json() if r.status_code == 200 else []
    btns = []
    for u in banned[:15]:
        name = f"@{u['username']}" if u.get("username") else str(u["tg_id"])
        reason = f" ({u['reason'][:20]})" if u.get("reason") else ""
        btns.append([InlineKeyboardButton(f"🚫 {name}{reason}", callback_data=f"noop"),
                     InlineKeyboardButton("✅ Разбанить", callback_data=f"ap_unban_{u['tg_id']}")])
    btns.append([InlineKeyboardButton("🚫 Забанить пользователя", callback_data="ap_ban_new")])
    btns.append([InlineKeyboardButton("◀️ Назад", callback_data="ap_menu")])
    return InlineKeyboardMarkup(btns)

async def game_menu_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⭐ Brawl Stars",    callback_data="game_bs")],
        [InlineKeyboardButton("⚔️ Clash of Clans", callback_data="game_coc")],
        [InlineKeyboardButton("👑 Clash Royale",   callback_data="game_cr")],
        [InlineKeyboardButton("⭐ Telegram Stars", callback_data="game_stars")],
        [InlineKeyboardButton("◀️ Назад",          callback_data="ap_menu")],
    ])

async def products_kb():
    async with httpx.AsyncClient(headers=api_headers()) as c:
        r = await c.get(f"{API}/api/products")
        prods = r.json()
    rows = [[InlineKeyboardButton(f"💎 {p['name']} — {p['price']}₽", callback_data=f"ap_product_{p['id']}")] for p in prods]
    rows.append([InlineKeyboardButton("➕ Добавить", callback_data="ap_add")])
    rows.append([InlineKeyboardButton("◀️ Назад", callback_data="ap_menu")])
    return InlineKeyboardMarkup(rows)

def product_kb(pid):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✏️ Цена",    callback_data=f"ap_editprice_{pid}"),
         InlineKeyboardButton("🏷 Скидка",  callback_data=f"ap_editdiscount_{pid}")],
        [InlineKeyboardButton("🖼 Фото",    callback_data=f"ap_photo_{pid}"),
         InlineKeyboardButton("🗑 Удалить", callback_data=f"ap_delete_{pid}")],
        [InlineKeyboardButton("◀️ Назад",   callback_data="ap_list")],
    ])

def order_kb(order_code):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Выполнен", callback_data=f"order_done_{order_code}"),
        InlineKeyboardButton("❌ Отменить", callback_data=f"order_cancel_{order_code}"),
    ]])

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    name = update.message.from_user.first_name or "друг"
    tg_id = update.message.from_user.id
    args = context.args or []

    # Обработка реферальной ссылки (/start ref_XXXX)
    if args and args[0].startswith("ref_"):
        ref_code = args[0][4:]
        try:
            import aiosqlite as _aio2
            from database import get_or_create_user as _goc
            await _goc(tg_id, update.message.from_user.username)
            async with _aio2.connect("/root/maidear-shop/muro.db") as _db2:
                cur = await _db2.execute("SELECT tg_id FROM users WHERE ref_code=?", (ref_code,))
                referrer_row = await cur.fetchone()
                cur2 = await _db2.execute("SELECT referred_by FROM users WHERE tg_id=?", (tg_id,))
                me_row = await cur2.fetchone()
                if referrer_row and referrer_row[0] != tg_id and (not me_row or not me_row[0]):
                    res = await _db2.execute(
                        "UPDATE users SET referred_by=? WHERE tg_id=? AND (referred_by IS NULL OR referred_by='')",
                        (ref_code, tg_id)
                    )
                    if res.rowcount == 0:
                        return  # already referred, skip
                    await _db2.execute(
                        "INSERT INTO transactions (tg_id, amount, type, comment) VALUES (?,?,?,?)",
                        (tg_id, 50, "referral", f"Реферальный бонус от {ref_code}")
                    )
                    await _db2.execute("UPDATE users SET balance=balance+50 WHERE tg_id=?", (tg_id,))
                    await _db2.commit()
        except Exception as ref_err:
            import logging; logging.getLogger(__name__).error(f"ref link error: {ref_err}")

    # Новый пользователь — онбординг
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.get(f"{API}/api/profile", params={"init_data": ""})
        is_new = False
    except:
        is_new = False

    import aiosqlite as _aio
    try:
        async with _aio.connect("/root/maidear-shop/muro.db") as _db:
            cur = await _db.execute("SELECT created_at FROM users WHERE tg_id=?", (tg_id,))
            row = await cur.fetchone()
            from datetime import datetime, timedelta
            if not row:
                is_new = True
            else:
                try:
                    created = datetime.fromisoformat(row[0])
                    is_new = (datetime.utcnow() - created) < timedelta(seconds=90)
                except:
                    is_new = False
    except:
        is_new = False

    if is_new:
        await update.message.reply_text(
            f"Привет, {name}! 👋 Добро пожаловать в *MaidearShop* 💎\n\n"
            f"Здесь можно купить гемы и пропуска для:\n"
            f"⭐ Brawl Stars\n"
            f"⚔️ Clash of Clans\n"
            f"👑 Clash Royale\n\n"
            f"*Как это работает:*\n"
            f"1️⃣ Открой магазин и выбери товар\n"
            f"2️⃣ Введи ID своего аккаунта\n"
            f"3️⃣ Оплати через СБП — быстро и безопасно\n"
            f"4️⃣ Гемы придут в течение 10–15 минут\n\n"
            f"Поддержка 24/7 прямо в магазине 💬",
            parse_mode="Markdown",
            reply_markup=main_menu_kb()
        )
    else:
        await update.message.reply_text(
            f"С возвращением, {name}! 👋\n\n"
            f"Рады видеть тебя снова в *MaidearShop* 💎\n"
            f"Открывай магазин и выбирай гемы 👇",
            parse_mode="Markdown",
            reply_markup=main_menu_kb()
        )

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.from_user:
        return
    uid = update.message.from_user.id
    text = update.message.text or ""
    print(f"[TRACE] handle_text uid={uid} text={text!r}", flush=True)
    state = context.user_data.get("state")

    # Support reply (audit fix) — handle BEFORE 2FA matcher so digit-only replies aren't stolen
    if state == SUPPORT_REPLY:
        if text.strip() == "/cancel":
            context.user_data.pop("state", None)
            context.user_data.pop("support_reply_target", None)
            await update.message.reply_text("Отменено")
            return
        target_tg_id = context.user_data.get("support_reply_target")
        if not target_tg_id:
            context.user_data.pop("state", None)
            await update.message.reply_text("Ошибка: не выбран получатель")
            return
        try:
            async with httpx.AsyncClient(headers=api_headers()) as c:
                r = await c.post(f"{API}/api/support/reply", json={"tg_id": target_tg_id, "text": text})
                if r.status_code != 200:
                    await update.message.reply_text(f"❌ Не удалось отправить: {r.status_code} {r.text[:120]}")
                else:
                    await update.message.reply_text(f"✅ Ответ отправлен пользователю #{target_tg_id}")
        except Exception as e:
            await update.message.reply_text(f"❌ Ошибка: {e}")
        context.user_data.pop("state", None)
        context.user_data.pop("support_reply_target", None)
        return

    # 2FA code — handle here so wizard numeric inputs are not stolen
    if re.match(r"^\d{4,8}$", text) and not state:
        await handle_2fa_code(update, context)
        return

    # Напоминания (для всех)
    if text.lower().startswith("напомни "):
        parts = text.strip().split(None, 2)
        if len(parts) < 3:
            await update.message.reply_text("Формат: напомни 30м текст | напомни 1ч30м текст | напомни 19:00 текст")
            return
        delta, target = parse_remind_time(parts[1])
        remind_text = parts[2]
        if delta is None:
            await update.message.reply_text("Не понял время. Примеры: 30м, 1ч, 2ч30м, 19:00")
            return
        seconds = int(delta.total_seconds())
        if seconds <= 0:
            await update.message.reply_text("Время уже прошло")
            return
        context.application.job_queue.run_once(reminder_job, when=seconds, chat_id=uid, data=remind_text)
        if target:
            await update.message.reply_text(f"✅ Напомню в {target.strftime('%H:%M')}: {remind_text}")
        else:
            mins = seconds // 60
            hrs = mins // 60
            time_str = f"{hrs}ч {mins%60}м" if hrs and mins%60 else (f"{hrs}ч" if hrs else f"{mins}м")
            await update.message.reply_text(f"✅ Напомню через {time_str}: {remind_text}")
        return

    # Прямой вход по команде /admin для авторизованных пользователей
    if text in ("/admin", "/panel"):
        if get_role(uid) < 1:
            await update.message.reply_text("❌ Нет доступа")
            return
        await update.message.reply_text(
            "🛠 *Панель администратора*",
            parse_mode="Markdown",
            reply_markup=await admin_menu_kb()
        )
        return

    # /send — рассылка всем пользователям (только для админов)
    if text == "/send":
        if get_role(uid) < 1:
            await update.message.reply_text("❌ Нет доступа")
            return
        context.user_data["state"] = BROADCAST_TEXT
        await update.message.reply_text(
            "📣 Рассылка\n\nПришли текст сообщения для отправки ВСЕМ пользователям бота.\n"
            "Поддерживается Markdown: жирный, курсив, моноширинный код.\n\n"
            "Для отмены — /cancel"
        )
        return

    # Стейт сбора текста рассылки
    if state == BROADCAST_TEXT:
        if text.strip() == "/cancel":
            context.user_data.pop("state", None)
            await update.message.reply_text("❌ Рассылка отменена")
            return
        pending_broadcasts[uid] = text
        context.user_data.pop("state", None)
        conn = _sqlite3.connect("/root/maidear-shop/muro.db")
        n_users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        conn.close()
        preview = text if len(text) < 600 else text[:600] + "…"
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton(f"✅ Отправить ({n_users})", callback_data="bcast_send")],
            [InlineKeyboardButton("❌ Отмена",                callback_data="bcast_cancel")],
        ])
        await update.message.reply_text(
            f"📋 Предпросмотр (получателей: {n_users}):\n\n{preview}",
            reply_markup=kb
        )
        return

    # /setupsupport — задать контакт поддержки (только админ)
    if text == "/setupsupport":
        if get_role(uid) < 1:
            await update.message.reply_text("❌ Нет доступа")
            return
        conn = _sqlite3.connect("/root/maidear-shop/muro.db")
        row = conn.execute("SELECT value FROM settings WHERE key='support_contact'").fetchone()
        conn.close()
        cur = row[0] if row else "не задан"
        context.user_data["state"] = SUPPORT_SETUP
        await update.message.reply_text(
            "🛟 Контакт поддержки\n\n"
            f"Текущий: {cur}\n\n"
            "Пришли новый контакт для обратной связи — это может быть:\n"
            "• @username (например @buthowww)\n"
            "• ссылка на тикет-систему (https://...)\n"
            "• e-mail (support@example.com)\n\n"
            "Он будет показан в приложении, в политике и соглашении.\n"
            "Для отмены — /cancel"
        )
        return

    if state == SUPPORT_SETUP:
        if text.strip() == "/cancel":
            context.user_data.pop("state", None)
            await update.message.reply_text("❌ Отменено")
            return
        val = text.strip()
        if len(val) < 3 or len(val) > 200:
            await update.message.reply_text("❌ Слишком коротко или длинно. Пришли корректный контакт или /cancel")
            return
        conn = _sqlite3.connect("/root/maidear-shop/muro.db")
        conn.execute("INSERT INTO settings (key,value) VALUES ('support_contact',?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (val,))
        conn.commit()
        conn.close()
        context.user_data.pop("state", None)
        await update.message.reply_text(f"✅ Контакт поддержки обновлён:\n{val}")
        return

    # /help removed

    if get_role(uid) < 1:
        return

    # mod — выдача ролей
    if text.lower().startswith("mod "):
        if get_role(uid) < 5:
            await update.message.reply_text("Недостаточно прав")
            return
        parts = text.strip().split()
        if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
            await update.message.reply_text("Формат: mod ROLE TG_ID")
            return
        role = int(parts[1])
        target_id = int(parts[2])
        if role not in range(-1, 6):
            await update.message.reply_text("Роль 0–5")
            return
        set_role(target_id, role)
        if role > 0: admins.add(target_id)
        else: admins.discard(target_id)
        await update.message.reply_text(f"✅ Роль выдана: {target_id} → {role}")
        return

    if text == "/admin":
        await update.message.reply_text("⚙️ Админ-панель:", reply_markup=await admin_menu_kb())
        return

    # ──────────────────────────────────────────
    # Состояния мастеров (wizards)
    # ──────────────────────────────────────────

    if state == BANNER_INPUT:
        banner_text = "" if text.strip() in ("0", "-", "убрать") else text.strip()
        async with httpx.AsyncClient(headers=api_headers()) as c:
            await c.post(f"{API}/api/banner", params={"value": banner_text})
        context.user_data.clear()
        msg = f"✅ Баннер установлен:\n_{banner_text}_" if banner_text else "✅ Баннер убран"
        await update.message.reply_text(msg, parse_mode="Markdown", reply_markup=await settings_kb())
        return

    if state == BAN_INPUT:
        if not text.strip().lstrip("-").isdigit():
            await update.message.reply_text("❌ Введи числовой TG_ID:")
            return
        context.user_data["ban_target"] = int(text.strip())
        context.user_data["state"] = BAN_REASON
        await update.message.reply_text("📝 Причина бана (или `-` чтобы пропустить):")
        return

    if state == BAN_REASON:
        target_id = context.user_data.get("ban_target")
        reason = "" if text.strip() == "-" else text.strip()
        async with httpx.AsyncClient(headers=api_headers()) as c:
            await c.post(f"{API}/api/admin/ban", json={"tg_id": target_id, "reason": reason})
        context.user_data.clear()
        await update.message.reply_text(f"🚫 Пользователь `{target_id}` заблокирован", parse_mode="Markdown",
                                        reply_markup=await bans_kb())
        return

    if state == PROMO_CODE:
        code = text.strip().upper()
        if not code or len(code) > 30:
            await update.message.reply_text("❌ Слишком длинный или пустой код:")
            return
        context.user_data["promo"] = {"code": code}
        context.user_data["state"] = PROMO_DISCOUNT
        await update.message.reply_text("🏷 Скидка в % (0 если не нужна):")
        return

    if state == PROMO_DISCOUNT:
        try:
            disc = int(text.strip())
            if disc < 0 or disc > 99: raise ValueError
        except ValueError:
            await update.message.reply_text("❌ Введи число от 0 до 99:")
            return
        context.user_data["promo"]["discount_percent"] = disc
        context.user_data["state"] = PROMO_BONUS
        await update.message.reply_text("💰 Бонус рублями (0 если не нужен):")
        return

    if state == PROMO_BONUS:
        try:
            bonus = int(text.strip())
            if bonus < 0: raise ValueError
        except ValueError:
            await update.message.reply_text("❌ Введи число >= 0:")
            return
        context.user_data["promo"]["bonus_amount"] = bonus
        context.user_data["state"] = PROMO_USES
        await update.message.reply_text("🔢 Кол-во активаций (-1 = безлимит, 1 = одноразовый):")
        return

    if state == PROMO_USES:
        try:
            uses = int(text.strip())
        except ValueError:
            await update.message.reply_text("❌ Введи целое число:")
            return
        p = context.user_data["promo"]
        async with httpx.AsyncClient(headers=api_headers()) as c:
            await c.post(f"{API}/api/admin/promocode",
                         params={"code": p["code"],
                                 "discount_percent": p["discount_percent"],
                                 "bonus_amount": p["bonus_amount"],
                                 "uses": uses},
                         headers=api_headers())
        context.user_data.clear()
        await update.message.reply_text(
            f"✅ Промокод *{p['code']}* создан\n"
            f"Скидка: {p['discount_percent']}%  Бонус: {p['bonus_amount']}₽  Активаций: {'∞' if uses==-1 else uses}",
            parse_mode="Markdown",
            reply_markup=await promos_kb()
        )
        return

    if state == BULK_PRICE:
        category = context.user_data.get("bulk_cat")
        try:
            prices = [int(x) for x in text.strip().split()]
            if not prices: raise ValueError
        except ValueError:
            await update.message.reply_text("❌ Введи цены через пробел, например: 69 139 279 419 699 1099")
            return
        async with httpx.AsyncClient(headers=api_headers()) as c:
            all_p = (await c.get(f"{API}/api/products")).json()
        cat_p = sorted([p for p in all_p if p["category"] == category], key=lambda p: p["price"])
        if len(prices) != len(cat_p):
            await update.message.reply_text(f"❌ Товаров в категории: {len(cat_p)}, цен дал: {len(prices)}")
            return
        lines = []
        async with httpx.AsyncClient(headers=api_headers()) as c:
            for prod, np in zip(cat_p, prices):
                upd = {"price": np}
                if prod.get("discount") and prod["discount"] > 0:
                    upd["old_price"] = round(np / (1 - prod["discount"] / 100))
                await c.patch(f"{API}/api/products/{prod['id']}", json=upd)
                lines.append(f"  {prod['name']}: {prod['price']}₽ → {np}₽")
        context.user_data.clear()
        await update.message.reply_text("✅ Цены обновлены:\n" + "\n".join(lines))
        return

    # ──────────────────────────────────────────
    # Состояния добавления/редактирования товара
    # ──────────────────────────────────────────

    if state == ADD_CATEGORY:
        cats = {"1":"gems","2":"passes","3":"promo","4":"coc_gems","5":"coc_passes","6":"coc_promo","7":"cr_gems","8":"cr_passes","9":"cr_promo","10":"stars"}
        if text not in cats:
            await update.message.reply_text("❌ Введи цифру 1–9:")
            return
        context.user_data["new"] = {"category": cats[text]}
        context.user_data["state"] = ADD_NAME
        await update.message.reply_text("📝 Название товара:")
    elif state == ADD_NAME:
        context.user_data["new"]["name"] = text
        context.user_data["state"] = ADD_PRICE
        await update.message.reply_text("💰 Цена в рублях:")
    elif state == ADD_PRICE:
        try:
            price = int(text)
            if price <= 0: raise ValueError
        except ValueError:
            await update.message.reply_text("❌ Введи целое число больше 0:")
            return
        context.user_data["new"]["price"] = price
        context.user_data["state"] = ADD_OLD_PRICE
        await update.message.reply_text("💸 Старая цена (0 если нет):")
    elif state == ADD_OLD_PRICE:
        try:
            old_price = int(text)
            if old_price < 0: raise ValueError
        except ValueError:
            await update.message.reply_text("❌ Введи целое число >= 0:")
            return
        context.user_data["new"]["old_price"] = old_price or None
        context.user_data["state"] = ADD_DISCOUNT
        await update.message.reply_text("🏷 Скидка % (0 если нет):")
    elif state == ADD_DISCOUNT:
        try:
            discount = int(text)
            if discount < 0 or discount > 99: raise ValueError
        except ValueError:
            await update.message.reply_text("❌ Введи число от 0 до 99:")
            return
        context.user_data["new"]["discount"] = discount
        context.user_data["state"] = ADD_BADGE
        await update.message.reply_text("🏷 Бейдж (например: ПОПУЛЯРНО, или 0 если нет):")
    elif state == ADD_BADGE:
        context.user_data["new"]["badge"] = "" if text.strip() in ("0","нет","-") else text.strip().upper()
        context.user_data["state"] = ADD_PHOTO
        await update.message.reply_text("🖼 Пришли фото карточки (или напиши `пропустить`):", parse_mode="Markdown")
    elif state == ADD_PHOTO and text.lower() in ("пропустить","skip","0"):
        await _save_new_product(update, context, photo=False)
    elif state == ADD_PHOTO:
        await update.message.reply_text("🖼 Пришли *фото* или напиши *пропустить* чтобы сохранить без фото.", parse_mode="Markdown")
        return
    elif state == EDIT_PRICE:
        try:
            price = int(text)
            if price <= 0: raise ValueError
        except ValueError:
            await update.message.reply_text("❌ Введи целое число больше 0:")
            return
        pid = context.user_data.get("edit_pid")
        async with httpx.AsyncClient(headers=api_headers()) as c:
            r = await c.get(f"{API}/api/products/{pid}")
            prod = r.json() if r.status_code == 200 else {}
            upd = {"price": price}
            if prod.get("discount"):
                upd["old_price"] = round(price / (1 - prod["discount"] / 100))
            await c.patch(f"{API}/api/products/{pid}", json=upd)
        context.user_data.clear()
        await update.message.reply_text("✅ Цена обновлена")
        await show_product(update, context, pid, edit=True)
    elif state == EDIT_DISCOUNT:
        try:
            discount = int(text)
            if discount < 0 or discount > 99: raise ValueError
        except ValueError:
            await update.message.reply_text("❌ Введи число от 0 до 99:")
            return
        pid = context.user_data.get("edit_pid")
        async with httpx.AsyncClient(headers=api_headers()) as c:
            await c.patch(f"{API}/api/products/{pid}", json={"discount": discount})
        context.user_data.clear()
        await update.message.reply_text("✅ Скидка обновлена")
        await show_product(update, context, pid, edit=True)

    # Fallback: любое не-команда сообщение → подсказка с ссылкой в поддержку
    if not text.startswith('/') and not state:
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton('💬 Написать в поддержку', url='https://t.me/buthowww')],
            [InlineKeyboardButton('💎 Открыть магазин',     web_app=WebAppInfo(url=WEB_APP_URL))],
        ])
        await update.message.reply_text(
            'По всем вопросам пишите в поддержку: @buthowww',
            reply_markup=kb
        )
        return



async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.message.from_user.id
    if get_role(uid) < 1:
        return
    state = context.user_data.get("state")
    if state == ADD_PHOTO:
        await _save_new_product(update, context, photo=True)
    elif state == EDIT_PHOTO:
        pid = context.user_data.get("edit_pid")
        file = await update.message.photo[-1].get_file()
        path = f"{PHOTOS_DIR}/product_{pid}.jpg"
        await file.download_to_drive(path)
        async with httpx.AsyncClient(headers=api_headers()) as c:
            await c.patch(f"{API}/api/products/{pid}/photo", json={"photo_path": path})
        context.user_data.clear()
        await update.message.reply_text("✅ Фото обновлено")
        await show_product(update, context, pid, edit=True)

async def _save_new_product(update, context, photo):
    import logging
    log = logging.getLogger("bot.save")
    data = context.user_data.get("new", {})
    log.info(f"SAVE_PRODUCT start data={data} photo={photo}")
    try:
        async with httpx.AsyncClient(headers=api_headers()) as c:
            r = await c.post(f"{API}/api/products", json={"name": data["name"], "price": data["price"], "old_price": data.get("old_price"), "discount": data.get("discount", 0), "category": data.get("category", "gems"), "badge": data.get("badge", "")})
        log.info(f"SAVE_PRODUCT POST status={r.status_code} body={r.text[:300]}")
        if r.status_code >= 400:
            await update.message.reply_text(f"❌ Ошибка API ({r.status_code}): {r.text[:200]}")
            context.user_data.clear()
            return
        pid = r.json().get("id")
        log.info(f"SAVE_PRODUCT created pid={pid}")
    except Exception as e:
        log.error(f"SAVE_PRODUCT POST exception: {e}")
        await update.message.reply_text(f"❌ Не удалось сохранить: {e}")
        context.user_data.clear()
        return
    if photo and update.message.photo:
        file = await update.message.photo[-1].get_file()
        path = f"{PHOTOS_DIR}/product_{pid}.jpg"
        await file.download_to_drive(path)
        async with httpx.AsyncClient(headers=api_headers()) as c:
            await c.patch(f"{API}/api/products/{pid}/photo", json={"photo_path": path})
    context.user_data.clear()
    await update.message.reply_text(
        f"✅ Товар *{data['name']}* добавлен!",
        parse_mode="Markdown",
        reply_markup=await products_kb()
    )

async def show_product(update_or_query, context, pid, edit=False):
    async with httpx.AsyncClient(headers=api_headers()) as c:
        r = await c.get(f"{API}/api/products/{pid}")
        p = r.json()
    text = f"💎 *{p['name']}*\n"
    text += f"Цена: {p['price']}₽"
    if p.get("old_price"):
        text += f" (было {p['old_price']}₽)"
    if p.get("discount"):
        text += f" -{p['discount']}%"
    text += f"\nID: `{p['id']}`"
    kb = product_kb(pid)
    target = update_or_query.message if hasattr(update_or_query, 'message') and update_or_query.message else update_or_query
    await target.reply_text(text, parse_mode="Markdown", reply_markup=kb)

async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    uid = q.from_user.id
    data = q.data
    print(f"[TRACE] handle_callback uid={uid} data={data!r}", flush=True)

    if data == "noop":
        await q.answer()
        return

    # Support reply flow (audit fix)
    if data.startswith("sup_reply_"):
        if get_role(uid) < 1:
            await q.answer("Недостаточно прав", show_alert=True)
            return
        try:
            target_tg_id = int(data.split("_", 2)[2])
        except (ValueError, IndexError):
            await q.answer("Bad payload", show_alert=True)
            return
        context.user_data["state"] = SUPPORT_REPLY
        context.user_data["support_reply_target"] = target_tg_id
        await q.answer()
        await q.message.reply_text(
            f"💬 Напишите ответ для пользователя `{target_tg_id}` следующим сообщением.\nОтменить: /cancel",
            parse_mode="Markdown"
        )
        return

    # Управление заказами (кнопки при нотификации)
    if data.startswith("order_done_") or data.startswith("order_cancel_"):
        if get_role(uid) < 1:
            await q.answer("Недостаточно прав", show_alert=True)
            return
        await q.answer()
        parts = data.split("_", 2)
        action = parts[1]
        order_code = parts[2]
        async with httpx.AsyncClient(headers=api_headers()) as c:
            r = await c.get(f"{API}/api/orders/{order_code}")
            order = r.json() if r.status_code == 200 else None
            if action == "done":
                await c.patch(f"{API}/api/orders/{order_code}/status", params={"status": "done"})
                await q.message.edit_reply_markup(reply_markup=None)
                await q.message.reply_text(f"✅ Заказ {order_code} выполнен")
                if order and order.get("tg_id"):
                    try:
                        await context.bot.send_message(order["tg_id"],
                            f"✅ *Ваш заказ выполнен!*\n\nЗаказ {order_code}\nГемы зачислены. Спасибо! 💎",
                            parse_mode="Markdown")
                        rating_kb = InlineKeyboardMarkup([[
                            InlineKeyboardButton("⭐1", callback_data=f"rate_1_{order_code}"),
                            InlineKeyboardButton("⭐2", callback_data=f"rate_2_{order_code}"),
                            InlineKeyboardButton("⭐3", callback_data=f"rate_3_{order_code}"),
                            InlineKeyboardButton("⭐4", callback_data=f"rate_4_{order_code}"),
                            InlineKeyboardButton("⭐5", callback_data=f"rate_5_{order_code}"),
                        ]])
                        await context.bot.send_message(order["tg_id"],
                            "🌟 Оцените наше обслуживание:",
                            reply_markup=rating_kb)
                    except Exception as e:
                        logger.error(f"Bot notification error: {e}")
            elif action == "cancel":
                await c.patch(f"{API}/api/orders/{order_code}/status", params={"status": "cancelled"})
                await q.message.edit_reply_markup(reply_markup=None)
                await q.message.reply_text(f"❌ Заказ {order_code} отменён")
                if order and order.get("tg_id"):
                    try:
                        await context.bot.send_message(order["tg_id"],
                            f"❌ Заказ {order_code} отменён. Если есть вопросы — напишите нам.")
                    except Exception as e:
                        logger.error(f"Bot notification error: {e}")
        return

    if data.startswith("rate_"):
        parts = data.split("_", 2)
        stars = int(parts[1])
        star_str = "⭐" * stars
        thanks_messages = {
            1: f"😔 Спасибо за оценку! Мы постараемся стать лучше 🙏",
            2: f"😔 Спасибо за оценку! Мы постараемся стать лучше 🙏",
            3: f"😊 Спасибо за оценку! Будем работать ещё лучше 💪",
            4: f"😃 Спасибо за оценку! Рады, что вам понравилось 💎",
            5: f"🤩 Спасибо за оценку! Вы очень добрые, приходите ещё! 🔥",
        }
        await q.answer(f"{star_str} Оценка поставлена!", show_alert=False)
        try:
            await q.message.edit_text(
                f"{star_str} Спасибо за вашу оценку!\n{thanks_messages[stars]}",
                reply_markup=None
            )
        except Exception:
            pass
        return

    await q.answer()
    if get_role(uid) < 1:
        await q.answer("Недостаточно прав", show_alert=True)
        return

    # ── Главное меню ──
    if data == "ap_menu":
        await q.message.reply_text("⚙️ Админ-панель:", reply_markup=await admin_menu_kb())

    elif data == "bcast_cancel":
        pending_broadcasts.pop(uid, None)
        await q.message.reply_text("❌ Рассылка отменена")
        return

    elif data == "bcast_send":
        text_to_send = pending_broadcasts.pop(uid, None)
        if not text_to_send:
            await q.message.reply_text("⚠️ Текст рассылки потерян. Начни заново /send")
            return
        conn = _sqlite3.connect("/root/maidear-shop/muro.db")
        rows = conn.execute("SELECT tg_id FROM users").fetchall()
        conn.close()
        sent_ok = 0
        failed = 0
        status_msg = await q.message.reply_text(f"📤 Отправляю 0/{len(rows)}…")
        for i, (recipient_id,) in enumerate(rows, 1):
            try:
                try:
                    await context.bot.send_message(chat_id=recipient_id, text=text_to_send, parse_mode="Markdown")
                except Exception:
                    await context.bot.send_message(chat_id=recipient_id, text=text_to_send)
                sent_ok += 1
            except Exception:
                failed += 1
            if i % 20 == 0 or i == len(rows):
                try:
                    await status_msg.edit_text(f"📤 Отправка: {i}/{len(rows)} (✅ {sent_ok} / ❌ {failed})")
                except Exception:
                    pass
        await q.message.reply_text(f"✅ Готово. Доставлено: *{sent_ok}*, ошибок: *{failed}*", parse_mode="Markdown")
        return

    # ── Товары ──
    elif data == "ap_list":
        await q.message.reply_text("Выберите игру:", reply_markup=await game_menu_kb())
    elif data == "ap_add":
        context.user_data["state"] = ADD_CATEGORY
        await q.message.reply_text(
            "Выберите категорию:\n"
            "1 — Brawl Stars Гемы\n"
            "2 — Brawl Stars Пропуска\n"
            "3 — Brawl Stars Акции\n"
            "4 — CoC Гемы\n"
            "5 — CoC Пропуска\n"
            "6 — CoC Акции\n"
            "7 — CR Гемы\n"
            "8 — CR Пропуска\n"
            "9 — CR Акции\n"
            "10 — Telegram Stars"
        )
    elif data.startswith("game_"):
        game_map = {
            "game_bs":  (["gems","passes","promo"],            "⭐ Brawl Stars"),
            "game_coc": (["coc_gems","coc_passes","coc_promo"], "⚔️ Clash of Clans"),
            "game_cr":  (["cr_gems","cr_passes","cr_promo"],    "👑 Clash Royale"),
            "game_stars": (["stars"], "⭐ Telegram Stars"),
        }
        cats, title = game_map[data]
        async with httpx.AsyncClient(headers=api_headers()) as c:
            all_p = (await c.get(f"{API}/api/products")).json()
        prods = [p for p in all_p if p["category"] in cats]
        # Кнопка массового изменения цен
        cat_code = {"game_bs":"gems","game_coc":"coc_gems","game_cr":"cr_gems","game_stars":"stars"}.get(data,"gems")
        kb = InlineKeyboardMarkup(
            [[InlineKeyboardButton(f"💎 {p['name']} — {p['price']}₽", callback_data=f"ap_product_{p['id']}")] for p in prods]
            + [[InlineKeyboardButton("➕ Добавить товар", callback_data="ap_add"),
                InlineKeyboardButton("💱 Изменить все цены", callback_data=f"ap_bulk_{cat_code}")]]
            + [[InlineKeyboardButton("◀️ Назад", callback_data="ap_list")]]
        )
        await q.message.reply_text(f"{title}:", reply_markup=kb)
    elif data.startswith("ap_bulk_"):
        cat = data[len("ap_bulk_"):]
        async with httpx.AsyncClient(headers=api_headers()) as c:
            all_p = (await c.get(f"{API}/api/products")).json()
        cat_p = sorted([p for p in all_p if p["category"] == cat], key=lambda p: p["price"])
        current = "  ".join(f"{p['name']}: {p['price']}₽" for p in cat_p)
        context.user_data["state"] = BULK_PRICE
        context.user_data["bulk_cat"] = cat
        await q.message.reply_text(
            f"Текущие цены ({len(cat_p)} товаров):\n{current}\n\n"
            f"Введи {len(cat_p)} новых цен через пробел (в том же порядке):"
        )
    elif data.startswith("ap_product_"):
        pid = int(data.split("_")[-1])
        await show_product(q, context, pid)
    elif data.startswith("ap_editprice_"):
        pid = int(data.split("_")[-1])
        context.user_data["state"] = EDIT_PRICE
        context.user_data["edit_pid"] = pid
        await q.message.reply_text("✏️ Введи новую цену:")
    elif data.startswith("ap_editdiscount_"):
        pid = int(data.split("_")[-1])
        context.user_data["state"] = EDIT_DISCOUNT
        context.user_data["edit_pid"] = pid
        await q.message.reply_text("🏷 Введи скидку %:")
    elif data.startswith("ap_photo_"):
        pid = int(data.split("_")[-1])
        context.user_data["state"] = EDIT_PHOTO
        context.user_data["edit_pid"] = pid
        await q.message.reply_text("🖼 Пришли новое фото:")
    elif data.startswith("ap_delete_"):
        pid = int(data.split("_")[-1])
        async with httpx.AsyncClient(headers=api_headers()) as c:
            await c.delete(f"{API}/api/products/{pid}")
        await q.message.reply_text("🗑 Товар удалён", reply_markup=await products_kb())

    # ── Заказы ──
    elif data == "ap_orders":
        async with httpx.AsyncClient(headers=api_headers()) as c:
            orders = (await c.get(f"{API}/api/orders")).json()
        if not orders:
            await q.message.reply_text("📋 Заказов пока нет", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Назад", callback_data="ap_menu")]]))
            return
        text = "📋 *Последние заказы:*\n\n"
        for o in orders[:10]:
            st = {"done":"✅","cancelled":"❌","new":"🆕","notified_admin":"⏳"}.get(o["status"],"⏳")
            user_label = f"@{o['tg_username']}" if o.get("tg_username") else f"`{o.get('tg_id','—')}`"
            text += f"{st} *{o['order_code']}* — {o['total']}₽\n"
            text += f"📧 `{o['bs_id']}` · {user_label}\n"
            items = json.loads(o['items']) if isinstance(o.get('items'), str) else o.get('items', [])
            if items:
                text += "  " + ", ".join(f"{it.get('name','')}×{it.get('qty',1)}" for it in items) + "\n"
            text += f"_{o['created_at'][:16]}_\n\n"
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Назад", callback_data="ap_menu")]])
        await q.message.reply_text(text, parse_mode="Markdown", reply_markup=kb)

    # ── Промокоды ──
    elif data == "ap_promos":
        await q.message.reply_text("🎟 *Промокоды:*", parse_mode="Markdown", reply_markup=await promos_kb())
    elif data == "ap_promo_new":
        context.user_data["state"] = PROMO_CODE
        await q.message.reply_text("🎟 Введи код промокода (латиница/цифры, до 30 симв.):")
    elif data.startswith("ap_promo_del_"):
        code = data[len("ap_promo_del_"):]
        conn = _sqlite3.connect("/root/maidear-shop/muro.db")
        conn.execute("DELETE FROM promocodes WHERE code=?", (code,))
        conn.commit()
        conn.close()
        await q.message.reply_text(f"🗑 Промокод *{code}* удалён", parse_mode="Markdown", reply_markup=await promos_kb())
    elif data.startswith("ap_promo_info_"):
        code = data[len("ap_promo_info_"):]
        conn = _sqlite3.connect("/root/maidear-shop/muro.db")
        row = conn.execute("SELECT code,discount_percent,bonus_amount,uses_left,expires_at,created_at FROM promocodes WHERE code=?", (code,)).fetchone()
        conn.close()
        if row:
            uses_str = "∞" if row[3]==-1 else str(row[3])
            await q.answer(f"Код: {row[0]}\nСкидка: {row[1]}%  Бонус: {row[2]}₽\nОсталось активаций: {uses_str}\nИстекает: {row[4] or 'нет'}", show_alert=True)

    # ── Баны ──
    elif data == "ap_bans":
        await q.message.reply_text("🚫 *Заблокированные:*", parse_mode="Markdown", reply_markup=await bans_kb())
    elif data == "ap_ban_new":
        context.user_data["state"] = BAN_INPUT
        await q.message.reply_text("🚫 Введи TG_ID пользователя для блокировки:")
    elif data.startswith("ap_unban_"):
        target_id = int(data[len("ap_unban_"):])
        async with httpx.AsyncClient(headers=api_headers()) as c:
            await c.post(f"{API}/api/admin/unban", json={"tg_id": target_id, "reason": ""})
        await q.message.reply_text(f"✅ Пользователь `{target_id}` разблокирован", parse_mode="Markdown", reply_markup=await bans_kb())

    # ── Настройки сайта ──
    elif data == "ap_settings":
        await q.message.reply_text("🔧 *Настройки сайта:*", parse_mode="Markdown", reply_markup=await settings_kb())
    elif data == "ap_snow_on":
        async with httpx.AsyncClient(headers=api_headers()) as c:
            await c.post(f"{API}/api/snow", params={"value": "1"})
        await q.message.reply_text("❄️ Снег включён!", reply_markup=await settings_kb())
    elif data == "ap_snow_off":
        async with httpx.AsyncClient(headers=api_headers()) as c:
            await c.post(f"{API}/api/snow", params={"value": "0"})
        await q.message.reply_text("❄️ Снег выключен", reply_markup=await settings_kb())
    elif data == "ap_maint_on":
        async with httpx.AsyncClient(headers=api_headers()) as c:
            await c.post(f"{API}/api/maintenance", params={"value": "1"})
        await q.message.reply_text("🔧 Тех. перерыв включён", reply_markup=await settings_kb())
    elif data == "ap_maint_off":
        async with httpx.AsyncClient(headers=api_headers()) as c:
            await c.post(f"{API}/api/maintenance", params={"value": "0"})
        await q.message.reply_text("🔧 Тех. перерыв выключен", reply_markup=await settings_kb())
    elif data == "ap_soon_on":
        async with httpx.AsyncClient(headers=api_headers()) as c:
            await c.post(f"{API}/api/settings/coming_soon", params={"value": "1"})
        await q.message.reply_text("🔜 Режим «Скоро» включён", reply_markup=await settings_kb())
    elif data == "ap_soon_off":
        async with httpx.AsyncClient(headers=api_headers()) as c:
            await c.post(f"{API}/api/settings/coming_soon", params={"value": "0"})
        await q.message.reply_text("🔜 Режим «Скоро» выключен", reply_markup=await settings_kb())
    elif data == "ap_banner":
        context.user_data["state"] = BANNER_INPUT
        async with httpx.AsyncClient(headers=api_headers()) as c:
            r = await c.get(f"{API}/api/banner")
        current = r.json().get("banner","") if r.status_code == 200 else ""
        msg = f"📢 Текущий баннер:\n_{current}_\n\nВведи новый текст (или `-` чтобы убрать):" if current else "📢 Баннер сейчас не установлен.\n\nВведи текст баннера (или `-` чтобы убрать):"
        await q.message.reply_text(msg, parse_mode="Markdown")

async def cmd_ban(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message.chat.type in ("group", "supergroup"):
        await update.message.reply_text("Команда только для групп")
        return
    member = await update.message.chat.get_member(update.message.from_user.id)
    if member.status not in ("administrator", "creator"):
        await update.message.reply_text("Недостаточно прав")
        return
    target = None
    if update.message.reply_to_message:
        target = update.message.reply_to_message.from_user
    elif context.args:
        try:
            username = context.args[0].lstrip("@")
            # ищем по username через getChatMember невозможно без id, просто сообщим
            await update.message.reply_text("Ответьте на сообщение пользователя командой /ban")
            return
        except: pass
    if not target:
        await update.message.reply_text("Ответьте на сообщение пользователя командой /ban")
        return
    reason = " ".join(context.args) if context.args else "Нарушение правил"
    await update.message.chat.ban_member(target.id)
    await update.message.reply_text(f"🚫 {target.first_name} заблокирован\nПричина: {reason}")

async def cmd_unban(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message.chat.type in ("group", "supergroup"):
        await update.message.reply_text("Команда только для групп")
        return
    member = await update.message.chat.get_member(update.message.from_user.id)
    if member.status not in ("administrator", "creator"):
        await update.message.reply_text("Недостаточно прав")
        return
    if not update.message.reply_to_message:
        await update.message.reply_text("Ответьте на сообщение пользователя командой /unban")
        return
    target = update.message.reply_to_message.from_user
    await update.message.chat.unban_member(target.id)
    await update.message.reply_text(f"✅ {target.first_name} разблокирован")

async def cmd_mute(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message.chat.type in ("group", "supergroup"):
        await update.message.reply_text("Команда только для групп")
        return
    member = await update.message.chat.get_member(update.message.from_user.id)
    if member.status not in ("administrator", "creator"):
        await update.message.reply_text("Недостаточно прав")
        return
    if not update.message.reply_to_message:
        await update.message.reply_text("Ответьте на сообщение пользователя командой /mute [время]")
        return
    target = update.message.reply_to_message.from_user
    duration = None
    if context.args:
        delta, _ = parse_remind_time(context.args[0])
        if delta:
            from datetime import datetime, timezone
            until = datetime.now(timezone.utc) + delta
            duration = until
    from telegram import ChatPermissions
    try:
        await update.message.chat.restrict_member(
            target.id,
            ChatPermissions(can_send_messages=False),
            until_date=duration
        )
    except Exception as e:
        if "administrator" in str(e).lower():
            await update.message.reply_text("❌ Нельзя замутить администратора")
        else:
            await update.message.reply_text(f"❌ Ошибка: {e}")
        return
    if duration:
        mins = int((duration - __import__("datetime").datetime.now(__import__("datetime").timezone.utc)).total_seconds() // 60)
        hrs = mins // 60
        time_str = f"{hrs}ч {mins%60}м" if hrs else f"{mins}м"
        await update.message.reply_text(f"🔇 {target.first_name} замучен на {time_str}")
    else:
        await update.message.reply_text(f"🔇 {target.first_name} замучен навсегда")

async def cmd_unmute(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message.chat.type in ("group", "supergroup"):
        await update.message.reply_text("Команда только для групп")
        return
    member = await update.message.chat.get_member(update.message.from_user.id)
    if member.status not in ("administrator", "creator"):
        await update.message.reply_text("Недостаточно прав")
        return
    if not update.message.reply_to_message:
        await update.message.reply_text("Ответьте на сообщение пользователя командой /unmute")
        return
    target = update.message.reply_to_message.from_user
    from telegram import ChatPermissions
    await update.message.chat.restrict_member(
        target.id,
        ChatPermissions(
            can_send_messages=True,
            can_send_audios=True,
            can_send_documents=True,
            can_send_photos=True,
            can_send_videos=True,
            can_send_video_notes=True,
            can_send_voice_notes=True,
            can_send_polls=True,
            can_send_other_messages=True,
            can_add_web_page_previews=True,
            can_change_info=True,
            can_invite_users=True,
            can_pin_messages=True,
        )
    )
    await update.message.reply_text(f"🔊 {target.first_name} размучен")

async def cmd_kick(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message.chat.type in ("group", "supergroup"):
        await update.message.reply_text("Команда только для групп")
        return
    member = await update.message.chat.get_member(update.message.from_user.id)
    if member.status not in ("administrator", "creator"):
        await update.message.reply_text("Недостаточно прав")
        return
    if not update.message.reply_to_message:
        await update.message.reply_text("Ответьте на сообщение пользователя командой /kick")
        return
    target = update.message.reply_to_message.from_user
    await update.message.chat.ban_member(target.id)
    await update.message.chat.unban_member(target.id)
    await update.message.reply_text(f"👢 {target.first_name} выгнан из чата")




async def cmd_weather(update: Update, context: ContextTypes.DEFAULT_TYPE):
    CITIES = {
        "москва": (55.7558, 37.6173),
        "питер": (59.9311, 30.3609),
        "санкт-петербург": (59.9311, 30.3609),
        "новосибирск": (54.9884, 82.9),
        "екатеринбург": (56.8389, 60.6057),
        "казань": (55.8304, 49.0661),
        "владивосток": (43.1332, 131.9113),
        "краснодар": (45.0448, 38.9760),
        "dubai": (25.2048, 55.2708),
        "дубай": (25.2048, 55.2708),
        "beijing": (39.9042, 116.4074),
        "пекин": (39.9042, 116.4074),
        "london": (51.5074, -0.1278),
        "лондон": (51.5074, -0.1278),
    }
    WMO = {
        0: "☀️ Ясно", 1: "🌤 Преимущественно ясно", 2: "⛅️ Переменная облачность",
        3: "☁️ Пасмурно", 45: "🌫 Туман", 48: "🌫 Изморозь",
        51: "🌦 Слабая морось", 53: "🌦 Морось", 55: "🌧 Сильная морось",
        61: "🌧 Слабый дождь", 63: "🌧 Дождь", 65: "🌧 Сильный дождь",
        71: "🌨 Слабый снег", 73: "🌨 Снег", 75: "❄️ Сильный снег",
        80: "🌦 Ливень", 81: "🌧 Сильный ливень", 82: "⛈ Очень сильный ливень",
        95: "⛈ Гроза", 96: "⛈ Гроза с градом", 99: "⛈ Сильная гроза с градом",
    }
    city_input = " ".join(context.args).lower().strip() if context.args else ""
    if not city_input:
        await update.message.reply_text("Использование: погода [город]\nПример: погода Москва")
        return
    coords = CITIES.get(city_input)
    if not coords:
        await update.message.reply_text(f"Город не найден. Доступные: {', '.join(c.title() for c in CITIES)}")
        return
    lat, lon = coords
    url = f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current=temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code,precipitation&timezone=auto"
    try:
        async with httpx.AsyncClient() as c:
            r = await c.get(url, timeout=10)
            data = r.json()["current"]
        wmo = data.get("weather_code", 0)
        desc = WMO.get(wmo, "🌡 Нет данных")
        temp = data["temperature_2m"]
        feels = data["apparent_temperature"]
        humidity = data["relative_humidity_2m"]
        wind = data["wind_speed_10m"]
        precip = data.get("precipitation", 0)
        msg = (
            f"{desc}\n"
            f"📍 {city_input.title()}\n\n"
            f"🌡 Температура: {temp}°C (ощущается {feels}°C)\n"
            f"💧 Влажность: {humidity}%\n"
            f"💨 Ветер: {wind} км/ч\n"
        )
        if precip > 0:
            msg += f"🌧 Осадки: {precip} мм\n"
        await update.message.reply_text(msg)
    except Exception as e:
        await update.message.reply_text(f"Ошибка получения погоды: {e}")



import random as _random

async def cmd_coin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    result = _random.choice(["🦅 Орёл", "🪙 Решка"])
    await update.message.reply_text(result)

async def cmd_dice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    result = _random.randint(1, 6)
    faces = ["", "1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣"]
    await update.message.reply_text(f"{faces[result]} Выпало: {result}")

async def cmd_choose(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args or len(context.args) < 2:
        await update.message.reply_text("Использование: /choose вариант1 вариант2 ...")
        return
    choice = _random.choice(context.args)
    await update.message.reply_text(f"🎯 Выбираю: *{choice}*", parse_mode="Markdown")

async def cmd_rules(update: Update, context: ContextTypes.DEFAULT_TYPE):
    import sqlite3 as _s
    conn = _s.connect("/root/maidear-shop/muro.db")
    cur = conn.cursor()
    cur.execute("SELECT value FROM settings WHERE key='rules'")
    row = cur.fetchone()
    conn.close()
    if row and row[0]:
        await update.message.reply_text(f"📋 *Правила чата:*\n\n{row[0]}", parse_mode="Markdown")
    else:
        await update.message.reply_text("Правила не установлены. Админ может установить: setrules текст правил")

async def cmd_warn(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message.chat.type in ("group", "supergroup"):
        await update.message.reply_text("Команда только для групп")
        return
    member = await update.message.chat.get_member(update.message.from_user.id)
    if member.status not in ("administrator", "creator"):
        await update.message.reply_text("Недостаточно прав")
        return
    if not update.message.reply_to_message:
        await update.message.reply_text("Ответьте на сообщение пользователя командой /warn")
        return
    target = update.message.reply_to_message.from_user
    reason = " ".join(context.args) if context.args else "Нарушение правил"
    import sqlite3 as _s
    conn = _s.connect("/root/maidear-shop/muro.db")
    conn.execute("CREATE TABLE IF NOT EXISTS warns (tg_id INTEGER, chat_id INTEGER, reason TEXT, created_at TEXT DEFAULT (datetime(\'now\')), PRIMARY KEY(tg_id, chat_id, created_at))")
    conn.execute("INSERT INTO warns (tg_id, chat_id, reason) VALUES (?,?,?)", (target.id, update.message.chat_id, reason))
    conn.commit()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM warns WHERE tg_id=? AND chat_id=?", (target.id, update.message.chat_id))
    count = cur.fetchone()[0]
    conn.close()
    if count >= 3:
        try:
            await update.message.chat.ban_member(target.id)
            await update.message.reply_text(f"🚫 {target.first_name} получил 3 предупреждения и забанен!")
        except Exception as e:
            await update.message.reply_text(f"⚠️ {target.first_name} — {count}/3 варнов. Бан не удался: {e}")
    else:
        await update.message.reply_text(f"⚠️ {target.first_name} получил предупреждение ({count}/3)\nПричина: {reason}")

async def cmd_unwarn(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message.chat.type in ("group", "supergroup"):
        return
    member = await update.message.chat.get_member(update.message.from_user.id)
    if member.status not in ("administrator", "creator"):
        await update.message.reply_text("Недостаточно прав")
        return
    if not update.message.reply_to_message:
        await update.message.reply_text("Ответьте на сообщение пользователя командой /unwarn")
        return
    target = update.message.reply_to_message.from_user
    import sqlite3 as _s
    conn = _s.connect("/root/maidear-shop/muro.db")
    conn.execute("CREATE TABLE IF NOT EXISTS warns (tg_id INTEGER, chat_id INTEGER, reason TEXT, created_at TEXT DEFAULT (datetime(\'now\')), PRIMARY KEY(tg_id, chat_id, created_at))")
    cur = conn.cursor()
    cur.execute("SELECT rowid FROM warns WHERE tg_id=? AND chat_id=? ORDER BY created_at DESC LIMIT 1", (target.id, update.message.chat_id))
    row = cur.fetchone()
    if row:
        conn.execute("DELETE FROM warns WHERE rowid=?", (row[0],))
        conn.commit()
        cur.execute("SELECT COUNT(*) FROM warns WHERE tg_id=? AND chat_id=?", (target.id, update.message.chat_id))
        count = cur.fetchone()[0]
        await update.message.reply_text(f"✅ Предупреждение снято. У {target.first_name} осталось {count}/3")
    else:
        await update.message.reply_text(f"У {target.first_name} нет предупреждений")
    conn.close()

async def cmd_warns(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message.reply_to_message:
        await update.message.reply_text("Ответьте на сообщение пользователя командой /warns")
        return
    target = update.message.reply_to_message.from_user
    import sqlite3 as _s
    conn = _s.connect("/root/maidear-shop/muro.db")
    conn.execute("CREATE TABLE IF NOT EXISTS warns (tg_id INTEGER, chat_id INTEGER, reason TEXT, created_at TEXT DEFAULT (datetime(\'now\')), PRIMARY KEY(tg_id, chat_id, created_at))")
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM warns WHERE tg_id=? AND chat_id=?", (target.id, update.message.chat_id))
    count = cur.fetchone()[0]
    conn.close()
    await update.message.reply_text(f"📊 {target.first_name}: {count}/3 предупреждений")



async def cmd_currency(update: Update, context: ContextTypes.DEFAULT_TYPE):
    NAMES = {
        "usd": "USD", "доллар": "USD", "доллары": "USD",
        "eur": "EUR", "евро": "EUR",
        "cny": "CNY", "юань": "CNY", "юани": "CNY",
        "aed": "AED", "дирхам": "AED",
        "gbp": "GBP", "фунт": "GBP",
        "rub": "RUB", "рубль": "RUB", "рублей": "RUB",
    }
    args = [a.lower() for a in (context.args or [])]
    try:
        async with httpx.AsyncClient() as c:
            r = await c.get("https://www.cbr-xml-daily.ru/daily_json.js", timeout=10)
            data = r.json()
        valutes = data["Valute"]
        def get_rate(code):
            if code == "RUB": return 1.0
            v = valutes.get(code)
            if not v: return None
            return round(v["Value"] / v["Nominal"], 4)
        if len(args) == 0:
            usd = get_rate("USD")
            eur = get_rate("EUR")
            cny = get_rate("CNY")
            aed = get_rate("AED")
            gbp = get_rate("GBP")
            msg = (
                f"💱 *Курс ЦБ РФ*\n\n"
                f"🇺🇸 USD: {usd}₽\n"
                f"🇪🇺 EUR: {eur}₽\n"
                f"🇨🇳 CNY: {cny}₽\n"
                f"🇦🇪 AED: {aed}₽\n"
                f"🇬🇧 GBP: {gbp}₽"
            )
            await update.message.reply_text(msg, parse_mode="Markdown")
            return
        if len(args) >= 2 and args[0].replace(".", "").isdigit():
            amount = float(args[0])
            from_cur = NAMES.get(args[1], args[1].upper())
            to_cur = NAMES.get(args[2], args[2].upper()) if len(args) > 2 else "RUB"
            from_rate = get_rate(from_cur)
            to_rate = get_rate(to_cur)
            if not from_rate or not to_rate:
                await update.message.reply_text(f"Валюта не найдена")
                return
            result = round(amount * from_rate / to_rate, 2)
            await update.message.reply_text(f"💱 {amount} {from_cur} = *{result} {to_cur}*", parse_mode="Markdown")
            return
        await update.message.reply_text("Использование:\n/currency — курсы ЦБ\n/currency 100 USD — в рубли\n/currency 100 USD CNY — конвертер")
    except Exception as e:
        await update.message.reply_text(f"Ошибка: {e}")



async def cmd_mystats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    import random as _r
    articles = [
        ("105", "Убийство", "до 15 лет"),
        ("158", "Кража", "до 10 лет"),
        ("159", "Мошенничество", "до 10 лет"),
        ("161", "Грабёж", "до 12 лет"),
        ("162", "Разбой", "до 15 лет"),
        ("163", "Вымогательство", "до 15 лет"),
        ("166", "Угон", "до 12 лет"),
        ("175", "Скупка краденого", "до 7 лет"),
        ("186", "Фальшивомонетчество", "до 15 лет"),
        ("188", "Контрабанда", "до 12 лет"),
        ("204", "Коммерческий подкуп", "до 9 лет"),
        ("206", "Захват заложника", "до 20 лет"),
        ("207", "Заведомо ложное сообщение о взрыве", "до 10 лет"),
        ("212", "Массовые беспорядки", "до 15 лет"),
        ("213", "Хулиганство", "до 8 лет"),
        ("222", "Незаконное оружие", "до 8 лет"),
        ("228", "Наркотики", "до 15 лет"),
        ("264", "Нарушение ПДД", "до 9 лет"),
        ("290", "Получение взятки", "до 15 лет"),
        ("291", "Дача взятки", "до 15 лет"),
        ("306", "Ложный донос", "до 6 лет"),
        ("318", "Применение насилия к представителю власти", "до 10 лет"),
        ("327", "Подделка документов", "до 4 лет"),
        ("330", "Самоуправство", "до 5 лет"),
        ("337", "Самовольное оставление части", "до 7 лет"),
        ("354", "Призывы к агрессивной войне", "до 20 лет"),
    ]
    num, name, punishment = _r.choice(articles)
    user = update.message.from_user
    first_name = user.first_name or "Аноним"
    msg = (
        f"🔍 *Криминальный профиль*\n\n"
        f"👤 {first_name}\n\n"
        f"📋 Статья *{num} УК РФ*\n"
        f"«{name}»\n\n"
        f"⚖️ Наказание: {punishment}\n\n"
        f""
    )
    _log_mystats(user.id, first_name, update.message.chat_id)
    await update.message.reply_text(msg, parse_mode="Markdown")


async def cmd_roast(update: Update, context: ContextTypes.DEFAULT_TYPE):
    import random as _r
    roasts = [
        "выглядишь как человек, которому отказали даже в Макдоналдс",
        "ты как понедельник — тебя никто не ждёт",
        "если бы тупость была валютой, ты был бы миллиардером",
        "ты настолько скучный, что даже твои мечты засыпают",
        "тебя в детстве роняли или сразу об стену?",
        "ты ошибка природы, но природа исправляется медленно",
        "общение с тобой — как чтение инструкции к холодильнику",
        "твой IQ и размер обуви — одно число",
        "ты как wi-fi в деревне — есть, но толку ноль",
        "смотрю на тебя и думаю: эволюция иногда ошибается",
        "ты как реклама — раздражаешь и тебя никто не звал",
        "тебя мать в роддоме потеряла, но потом, к сожалению, нашла",
        "ты живёшь доказательством того, что антибиотики не всегда помогают",
        "с тобой так скучно, что даже часы останавливаются",
        "ты как просроченный йогурт — и выбросить жалко, и есть невозможно",
    ]
    if update.message.reply_to_message:
        target = update.message.reply_to_message.from_user
        name = target.first_name
    else:
        name = update.message.from_user.first_name
    roast = _r.choice(roasts)
    await update.message.reply_text(f"🔥 *{name}*, {roast}", parse_mode="Markdown")

async def cmd_ship(update: Update, context: ContextTypes.DEFAULT_TYPE):
    import random as _r, hashlib
    if not context.args or len(context.args) < 2:
        if update.message.reply_to_message:
            u1 = update.message.from_user.first_name
            u2 = update.message.reply_to_message.from_user.first_name
        else:
            await update.message.reply_text("Использование: /ship имя1 имя2 или реплай на сообщение")
            return
    else:
        u1 = context.args[0]
        u2 = " ".join(context.args[1:])
    seed = hashlib.md5((u1.lower() + u2.lower()).encode()).hexdigest()
    pct = int(seed[:2], 16) % 101
    if pct < 20:
        verdict = "💔 Катастрофа"
    elif pct < 40:
        verdict = "😬 Сомнительно"
    elif pct < 60:
        verdict = "🤔 Возможно"
    elif pct < 80:
        verdict = "💕 Хорошие шансы"
    elif pct < 95:
        verdict = "❤️ Огонь!"
    else:
        verdict = "💘 Созданы друг для друга!"
    bar = "█" * (pct // 10) + "░" * (10 - pct // 10)
    await update.message.reply_text(
        f"💘 *{u1}* + *{u2}*\n\n"
        f"`{bar}` {pct}%\n\n"
        f"{verdict}",
        parse_mode="Markdown"
    )

async def cmd_prison(update: Update, context: ContextTypes.DEFAULT_TYPE):
    import random as _r, hashlib
    user = update.message.from_user
    seed = hashlib.md5(str(user.id).encode()).hexdigest()
    _r.seed(seed)
    articles = [
        ("158", "Кража", _r.randint(1,10)),
        ("228", "Наркотики", _r.randint(1,15)),
        ("159", "Мошенничество", _r.randint(1,10)),
        ("213", "Хулиганство", _r.randint(1,8)),
        ("290", "Взятка", _r.randint(1,15)),
    ]
    _r.seed(seed + "pick")
    chosen = _r.sample(articles, _r.randint(2, 4))
    total = sum(y for _, _, y in chosen)
    _r.seed(None)
    lines = "\n".join(f"• Ст. {n} ({name}) — {y} лет" for n, name, y in chosen)
    await update.message.reply_text(
        f"⚖️ *Приговор для {user.first_name}*\n\n"
        f"{lines}\n\n"
        f"📅 Итого: *{total} лет*\n"
        f"🏛 Суд удалился на совещание...",
        parse_mode="Markdown"
    )


async def morning_weather(context):
    MOSCOW_LAT, MOSCOW_LON = 55.7558, 37.6173
    WMO = {
        0: "☀️ Ясно", 1: "🌤 Преимущественно ясно", 2: "⛅️ Переменная облачность",
        3: "☁️ Пасмурно", 45: "🌫 Туман", 51: "🌦 Морось", 61: "🌧 Дождь",
        63: "🌧 Дождь", 65: "🌧 Сильный дождь", 71: "🌨 Снег", 73: "🌨 Снег",
        75: "❄️ Сильный снег", 80: "🌦 Ливень", 95: "⛈ Гроза",
    }
    try:
        url = f"https://api.open-meteo.com/v1/forecast?latitude={MOSCOW_LAT}&longitude={MOSCOW_LON}&current=temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code,precipitation&daily=temperature_2m_max,temperature_2m_min,precipitation_sum,weather_code&timezone=Europe/Moscow&forecast_days=1"
        async with httpx.AsyncClient() as c:
            r = await c.get(url, timeout=10)
            data = r.json()
        cur = data["current"]
        day = data["daily"]
        wmo = cur.get("weather_code", 0)
        desc = WMO.get(wmo, "🌡")
        temp = cur["temperature_2m"]
        feels = cur["apparent_temperature"]
        humidity = cur["relative_humidity_2m"]
        wind = cur["wind_speed_10m"]
        tmax = day["temperature_2m_max"][0]
        tmin = day["temperature_2m_min"][0]
        precip = day["precipitation_sum"][0]
        msg = (
            f"🌅 *Доброе утро! Погода в Москве*\n\n"
            f"{desc}\n"
            f"🌡 Сейчас: {temp}°C (ощущается {feels}°C)\n"
            f"📊 День: {tmin}°C ... {tmax}°C\n"
            f"💧 Влажность: {humidity}%\n"
            f"💨 Ветер: {wind} км/ч\n"
        )
        if precip > 0:
            msg += f"🌧 Осадки: {precip} мм\n"
        await context.bot.send_message(chat_id=ADMIN_ID, text=msg, parse_mode="Markdown")
    except Exception as e:
        await context.bot.send_message(chat_id=ADMIN_ID, text=f"Не смог получить погоду: {e}")



import sqlite3 as _sq3

def _log_mystats(tg_id, first_name, chat_id):
    conn = _sq3.connect("/root/maidear-shop/muro.db")
    conn.execute("CREATE TABLE IF NOT EXISTS mystats_log (tg_id INTEGER, first_name TEXT, chat_id INTEGER, created_at TEXT DEFAULT (datetime(\'now\')))")
    conn.execute("INSERT INTO mystats_log (tg_id, first_name, chat_id) VALUES (?,?,?)", (tg_id, first_name, chat_id))
    conn.commit()
    conn.close()

async def cmd_top(update: Update, context: ContextTypes.DEFAULT_TYPE):
    conn = _sq3.connect("/root/maidear-shop/muro.db")
    conn.execute("CREATE TABLE IF NOT EXISTS mystats_log (tg_id INTEGER, first_name TEXT, chat_id INTEGER, created_at TEXT DEFAULT (datetime(\'now\')))")
    cur = conn.cursor()
    cur.execute("SELECT first_name, COUNT(*) as cnt FROM mystats_log WHERE chat_id=? GROUP BY tg_id ORDER BY cnt DESC LIMIT 10", (update.message.chat_id,))
    rows = cur.fetchall()
    conn.close()
    if not rows:
        await update.message.reply_text("Никто ещё не проверял свою статью в этом чате")
        return
    medals = ["🥇","🥈","🥉","4️⃣","5️⃣","6️⃣","7️⃣","8️⃣","9️⃣","🔟"]
    lines = "\n".join(f"{medals[i]} {name} — {cnt} раз" for i, (name, cnt) in enumerate(rows))
    await update.message.reply_text(f"👮 *Топ криминальных элементов*\n\n{lines}", parse_mode="Markdown")

async def cmd_anecdot(update: Update, context: ContextTypes.DEFAULT_TYPE):
    import random as _r
    jokes = [
        "— Доктор, у меня проблемы с памятью.\n— И давно?\n— Что давно?",
        "Штирлиц вошёл в здание гестапо. Его никто не узнал. Он вышел. Его снова никто не узнал. Конспирация была железной.",
        "— Алло, это скорая?\n— Да.\n— А вы быстро едете?\n— Смотря как вас резать.",
        "Программист идёт в магазин. Жена говорит: купи батон хлеба, и если будут яйца — возьми десяток. Программист вернулся с десятью батонами хлеба — яйца были.",
        "— Ты почему опоздал на работу?\n— Поскользнулся и упал.\n— Час назад?\n— Нет, я долго скользил.",
        "Встречаются два программиста:\n— Как дела?\n— Нормально.\n— А в жизни?",
        "— Вы верите в жизнь после смерти?\n— Раньше не верил, но после того как шеф вчера ушёл домой, а сегодня снова пришёл...",
        "Оптимист говорит: стакан наполовину полон. Пессимист: наполовину пуст. Программист: стакан в два раза больше, чем нужно.",
        "— Папа, а почему солнце встаёт на востоке?\n— Сынок, ты хоть раз попробовал?\n— Нет...\n— И не пробуй. Работает.",
        "Муж приходит домой пьяным в 3 ночи. Жена:\n— Где ты был?!\n— На рыбалке!\n— С удочкой?!\n— Нет, с Серёгой.",
        "— Доктор, я буду жить?\n— А смысл?",
        "Чем отличается программист от пиццы? Пицца может накормить семью из четырёх человек.",
        "— Как называется страх перед длинными словами?\n— Гиппопотомомонстросескиппедалиофобия.\n— Это жестоко.",
        "В России два несчастья: дураки и дороги. Дороги не чинят дураки, дураков не чинят дороги.",
        "— Папа, а что будет если я съем батарейку?\n— Умрёшь.\n— А если две?\n— Два раза умрёшь.",
    ]
    await update.message.reply_text(_r.choice(jokes))

async def cmd_pin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message.chat.type in ("group", "supergroup"):
        await update.message.reply_text("Команда только для групп")
        return
    member = await update.message.chat.get_member(update.message.from_user.id)
    if member.status not in ("administrator", "creator"):
        await update.message.reply_text("Недостаточно прав")
        return
    if not update.message.reply_to_message:
        await update.message.reply_text("Ответьте на сообщение которое нужно закрепить")
        return
    try:
        await update.message.reply_to_message.pin()
        await update.message.reply_text("📌 Сообщение закреплено")
    except Exception as e:
        await update.message.reply_text(f"Ошибка: {e}")

async def cmd_roulette(update: Update, context: ContextTypes.DEFAULT_TYPE):
    import random as _r
    from telegram import ChatPermissions
    from datetime import datetime, timezone, timedelta
    if not update.message.chat.type in ("group", "supergroup"):
        await update.message.reply_text("Русская рулетка только в группах")
        return
    user = update.message.from_user
    chambers = 6
    bullet = _r.randint(1, chambers)
    shot = _r.randint(1, chambers)
    if shot == bullet:
        try:
            until = datetime.now(timezone.utc) + timedelta(minutes=5)
            await update.message.chat.restrict_member(
                user.id,
                ChatPermissions(can_send_messages=False),
                until_date=until
            )
            await update.message.reply_text(
                f"💥 *БАХ!*\n\n{user.first_name} нажал на курок и получил пулю!\n🔇 Мут на 5 минут.",
                parse_mode="Markdown"
            )
        except Exception as e:
            await update.message.reply_text(f"💥 {user.first_name} получил пулю, но я не могу замутить: {e}")
    else:
        await update.message.reply_text(
            f"🔫 *Клик.*\n\n{user.first_name} нажал на курок — осечка!\n😅 Повезло. На этот раз.",
            parse_mode="Markdown"
        )

async def handle_2fa_code(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик 2FA кода от клиента"""
    if not update.message or not update.message.from_user:
        return
    text = update.message.text.strip()
    uid = update.message.from_user.id

    import sqlite3 as _sq
    import re as _re

    # Проверяем что это похоже на 2FA код (4-8 цифр)
    if not _re.match(r"^\d{4,8}$", text):
        return

    # Ищем активный заказ этого пользователя ожидающий 2FA
    conn = _sq.connect("/root/maidear-shop/muro.db")
    row = conn.execute(
        "SELECT * FROM donate_queue WHERE tg_id=? AND status='waiting_2fa' AND code_2fa IS NULL ORDER BY created_at DESC LIMIT 1",
        (uid,)
    ).fetchone()

    if not row:
        return  # нет активного заказа - игнорируем

    order_code = row[1]
    conn.execute(
        "UPDATE donate_queue SET code_2fa=?, updated_at=datetime('now') WHERE order_code=?",
        (text, order_code)
    )
    conn.commit()
    conn.close()

    await update.message.reply_text(
        f"✅ Код принят! Выполняем заказ *{order_code}*...\n\n"
        f"⏳ Обычно занимает 5–15 минут. Уведомим когда гемы будут зачислены.",
        parse_mode="Markdown"
    )

async def cmd_mystatus(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Статус активного заказа"""
    if not update.message or not update.message.from_user:
        return
    uid = update.message.from_user.id

    import sqlite3 as _sq
    conn = _sq.connect("/root/maidear-shop/muro.db")
    row = conn.execute(
        "SELECT * FROM donate_queue WHERE tg_id=? ORDER BY created_at DESC LIMIT 1",
        (uid,)
    ).fetchone()
    conn.close()

    if not row:
        await update.message.reply_text("У вас нет активных заказов автодоната.")
        return

    status_map = {
        "waiting_payment": "⏳ Ожидает оплаты",
        "waiting_2fa": "🔑 Ожидает код подтверждения",
        "in_progress": "⚙️ Выполняется...",
        "done": "✅ Выполнен",
        "failed": "❌ Ошибка — обратитесь в поддержку",
    }
    status = status_map.get(row[7], row[7])
    await update.message.reply_text(
        f"📦 Заказ *{row[1]}*\n"
        f"Статус: {status}\n"
        f"Игра: {row[3]}",
        parse_mode="Markdown"
    )


if __name__ == "__main__":
    from telegram.request import HTTPXRequest
    from telegram.request import HTTPXRequest
    from telegram.ext import ApplicationBuilder
    from core.proxy import get_proxy

    proxy = get_proxy()

    request = HTTPXRequest(
        proxy_url=proxy if proxy else None
    )

    app = (
        ApplicationBuilder()
        .token(BOT_TOKEN)
        .request(request)
        .build()
    )

    app.add_handler(CommandHandler("start", start))
    # /help removed by user request
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.PHOTO, handle_photo))
    app.add_handler(CommandHandler("admin", handle_text))
    app.add_handler(CommandHandler("panel", handle_text))
    app.add_handler(CommandHandler("send",  handle_text))
    app.add_handler(CommandHandler("setupsupport", handle_text))
    app.add_handler(CommandHandler("cancel", handle_text))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(CommandHandler("ban",     cmd_ban))
    app.add_handler(CommandHandler("unban",   cmd_unban))
    app.add_handler(CommandHandler("mute",    cmd_mute))
    app.add_handler(CommandHandler("unmute",  cmd_unmute))
    app.add_handler(CommandHandler("kick",    cmd_kick))
    app.add_handler(CommandHandler("weather", cmd_weather))
    app.add_handler(CommandHandler("coin",    cmd_coin))
    app.add_handler(CommandHandler("dice",    cmd_dice))
    app.add_handler(CommandHandler("choose",  cmd_choose))
    app.add_handler(CommandHandler("rules",   cmd_rules))
    app.add_handler(CommandHandler("warn",    cmd_warn))
    app.add_handler(CommandHandler("unwarn",  cmd_unwarn))
    app.add_handler(CommandHandler("warns",   cmd_warns))
    app.add_handler(CommandHandler("currency",cmd_currency))
    app.add_handler(CommandHandler("mystats", cmd_mystats))
    app.add_handler(CommandHandler("roast",   cmd_roast))
    app.add_handler(CommandHandler("ship",    cmd_ship))
    app.add_handler(CommandHandler("prison",  cmd_prison))
    app.add_handler(CommandHandler("top",     cmd_top))
    app.add_handler(CommandHandler("anekdot", cmd_anecdot))
    app.add_handler(CommandHandler("pin",     cmd_pin))
    app.add_handler(CommandHandler("roulette",cmd_roulette))
    app.add_handler(CommandHandler("mystatus",cmd_mystatus))
    print("Бот запущен...")
    app.run_polling()
