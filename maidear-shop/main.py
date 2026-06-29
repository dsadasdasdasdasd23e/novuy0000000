from fastapi import FastAPI, HTTPException, Header, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, validator
from contextlib import asynccontextmanager
from dotenv import load_dotenv
from enum import Enum
import random, string, json, os, httpx, logging, hmac, hashlib, time
from database import (init_db, get_products, get_product, add_product,
                      update_product, delete_product, create_order,
                      get_orders, get_order, update_order_status,
                      get_setting, set_setting, get_last_order_time,
                      set_order_transaction_id, get_order_by_transaction_id,
                      get_user, add_transaction, mark_payment_processed,
                      get_user_by_ref_code, count_confirmed_orders,
                      migrate_promocodes,
                      create_topup_intent, consume_topup_intent, update_order_status_if)
ORDER_COOLDOWN = 30  # секунд

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_TG_ID = int(os.getenv("ADMIN_ID", "1492375632"))
# Multi-admin: comma-separated tg_ids via env. Falls back to ADMIN_TG_ID + co-admin.
_admin_ids_env = os.getenv("ADMIN_IDS", "1492375632,6488925410")
ADMIN_TG_IDS = [int(x.strip()) for x in _admin_ids_env.split(",") if x.strip().isdigit()]
if ADMIN_TG_ID not in ADMIN_TG_IDS:
    ADMIN_TG_IDS.insert(0, ADMIN_TG_ID)

async def notify_admins(text, reply_markup=None):
    """Fan out the same message to every admin in ADMIN_TG_IDS."""
    for _aid in ADMIN_TG_IDS:
        try:
            await send_tg_message(_aid, text, reply_markup=reply_markup)
        except Exception as _e:
            import logging as _l
            _l.getLogger(__name__).error(f"notify_admins to {_aid} failed: {_e}")

API_KEY = os.getenv("API_KEY")
PLATEGA_MERCHANT_ID = os.getenv("PLATEGA_MERCHANT_ID", "")
PLATEGA_API_KEY     = os.getenv("PLATEGA_API_KEY", "")
PLATEGA_API_URL     = "https://app.platega.io/transaction/process"
PHOTOS_DIR = "photos"
os.makedirs(PHOTOS_DIR, exist_ok=True)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    await migrate_promocodes()
    yield
    import logging
    logging.shutdown()

app = FastAPI(lifespan=lifespan)
app.mount("/photos", StaticFiles(directory="/root/maidear-shop/photos"), name="photos")
from starlette.middleware.base import BaseHTTPMiddleware

class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return response

app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://maidear.shop"],
    allow_methods=["*"],
    allow_headers=["*"],
)

class OrderStatus(str, Enum):
    new = "new"
    notified_admin = "notified_admin"
    done = "done"
    cancelled = "cancelled"

def check_api_key(x_api_key: str = None):
    if not x_api_key or not hmac.compare_digest(x_api_key, API_KEY):
        raise HTTPException(status_code=403, detail="Forbidden")

def verify_telegram_init_data(init_data: str) -> dict:
    try:
        from urllib.parse import parse_qsl
        parsed = dict(parse_qsl(init_data, strict_parsing=True))
        hash_val = parsed.pop("hash", None)
        if not hash_val:
            return None
        data_check = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
        secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
        computed = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(computed, hash_val):
            return None
        auth_date = int(parsed.get("auth_date", 0))
        if time.time() - auth_date > 3600:
            logger.warning(f"init_data expired: auth_date={auth_date}")
            return None
        user_str = parsed.get("user")
        if not user_str:
            return None
        return json.loads(user_str)
    except Exception as e:
        logger.error("verify_telegram_init_data error: " + type(e).__name__)
        return None

TELEGRAM_PROXY = os.getenv("TELEGRAM_PROXY", "").strip() or None

async def send_tg_message(chat_id, text, reply_markup=None, parse_mode="Markdown") -> bool:
    if not BOT_TOKEN:
        return False
    payload = {"chat_id": chat_id, "text": text, "parse_mode": parse_mode}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        async with httpx.AsyncClient(proxy=TELEGRAM_PROXY, timeout=15) as c:
            resp = await c.post(f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage", json=payload)
            if resp.status_code >= 400:
                logger.error(f"Telegram API error {resp.status_code}: {resp.text[:200]}")
                return False
            return True
    except Exception as e:
        logger.error(f"send_tg_message error: {e}")
        return False

class OrderItem(BaseModel):
    id: int
    name: str
    qty: int

    @validator("qty")
    def qty_valid(cls, v):
        if v < 1 or v > 100000:
            raise ValueError("qty must be 1..100000")
        return v

class OrderCreate(BaseModel):
    init_data: str = ""
    bs_id: str = ""
    items: list[OrderItem]
    code_2fa: str = ""
    cart_tip: int = 0
    use_balance: bool = False
    promo_code: str = ""

    @validator("cart_tip")
    def tip_valid(cls, v):
        v = int(v or 0)
        if v < 0 or v > 100000:
            raise ValueError("invalid tip")
        return v

    @validator("bs_id")
    def bs_id_valid(cls, v):
        v = (v or "").strip()
        # bs_id может быть пустым (почту не указали) или содержать несколько адресов через запятую
        if len(v) > 300:
            raise ValueError("invalid bs_id length")
        return v

    @validator("items")
    def items_not_empty(cls, v):
        if not v:
            raise ValueError("items cannot be empty")
        if len(v) > 20:
            raise ValueError("too many items")
        return v

class ProductCreate(BaseModel):
    name: str
    price: int
    old_price: int = None
    discount: int = 0
    category: str = "gems"
    badge: str = ""

    @validator("price")
    def price_valid(cls, v):
        if v <= 0:
            raise ValueError("price must be > 0")
        return v

    @validator("old_price")
    def old_price_valid(cls, v):
        if v is not None and v < 0:
            raise ValueError("old_price must be >= 0")
        return v

    @validator("discount")
    def discount_valid(cls, v):
        if v < 0 or v > 99:
            raise ValueError("discount must be 0..99")
        return v

class ProductUpdate(BaseModel):
    name: str = None
    price: int = None
    old_price: int = None
    discount: int = None
    badge: str = None

    @validator("name")
    def name_valid(cls, v):
        if v is not None:
            v = v.strip()
            if len(v) < 1 or len(v) > 100:
                raise ValueError("name length 1..100")
        return v

    @validator("price")
    def price_valid(cls, v):
        if v is not None and v <= 0:
            raise ValueError("price must be > 0")
        return v

    @validator("old_price")
    def old_price_valid(cls, v):
        if v is not None and v < 0:
            raise ValueError("old_price must be >= 0")
        return v

    @validator("discount")
    def discount_valid(cls, v):
        if v is not None and (v < 0 or v > 99):
            raise ValueError("discount must be 0..99")
        return v

class ProductPhotoUpdate(BaseModel):
    photo_path: str


class InitDataRequest(BaseModel):
    init_data: str = ""


@app.get("/")
async def root():
    val = await get_setting("coming_soon")
    headers = {"Cache-Control": "no-cache, no-store, must-revalidate", "Pragma": "no-cache"}
    if val in ("on", "1"):
        return FileResponse("/root/maidear-shop/coming_soon.html", headers=headers)
    return FileResponse("/root/maidear-shop/index.html", headers=headers)

@app.get("/api/products")
async def products():
    return await get_products()

@app.get("/api/products/{pid}")
async def product(pid: int):
    p = await get_product(pid)
    if not p:
        raise HTTPException(404, "Product not found")
    return p

@app.post("/api/products")
async def create_product(body: ProductCreate, x_api_key: str = Header(None)):
    check_api_key(x_api_key)
    pid = await add_product(body.name, body.price, body.old_price, body.discount, body.category, body.badge)
    return {"id": pid, "ok": True}

@app.patch("/api/products/{pid}")
async def patch_product(pid: int, body: ProductUpdate, x_api_key: str = Header(None)):
    check_api_key(x_api_key)
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    if updates:
        updated = await update_product(pid, **updates)
        if not updated:
            raise HTTPException(404, "Product not found")
    return {"ok": True}

@app.patch("/api/products/{pid}/photo")
async def patch_product_photo(pid: int, body: ProductPhotoUpdate, x_api_key: str = Header(None)):
    check_api_key(x_api_key)
    base = os.path.realpath("/root/maidear-shop/photos")
    real = os.path.realpath(body.photo_path)
    if os.path.commonpath([base, real]) != base:
        raise HTTPException(400, "Invalid photo path")
    updated = await update_product(pid, photo_path=body.photo_path)
    if not updated:
        raise HTTPException(404, "Product not found")
    return {"ok": True}

@app.delete("/api/products/{pid}")
async def remove_product(pid: int, x_api_key: str = Header(None)):
    check_api_key(x_api_key)
    deleted = await delete_product(pid)
    if not deleted:
        raise HTTPException(404, "Product not found")
    return {"ok": True}

@app.get("/api/products/{pid}/photo")
async def product_photo(pid: int):
    p = await get_product(pid)
    if p and p.get("photo_path") and os.path.exists(p["photo_path"]):
        return FileResponse(p["photo_path"])
    path = f"{PHOTOS_DIR}/product_{pid}.jpg"
    if os.path.exists(path):
        return FileResponse(path)
    raise HTTPException(404)

@app.post("/api/send-supercell-code")
async def send_supercell_code_endpoint(request: Request):
    body = await request.json()
    email = (body.get("email") or "").strip()
    init_data = body.get("init_data", "")
    if not email or "@" not in email:
        raise HTTPException(400, "Invalid email")
    tg_user = verify_telegram_init_data(init_data)
    if not tg_user:
        raise HTTPException(403, "Invalid Telegram auth")
    try:
        from supercell_auth import send_supercell_code
        result = await send_supercell_code(email)
        return result
    except Exception as e:
        logger.error(f"send_supercell_code error: {e}")
        raise HTTPException(500, str(e))


@app.post("/api/orders")
async def place_order(body: OrderCreate):
    if not body.init_data:
        raise HTTPException(403, "Telegram auth required")
    tg_user = verify_telegram_init_data(body.init_data)
    if not tg_user:
        raise HTTPException(403, "Invalid or expired Telegram auth")
    tg_id = tg_user.get("id")
    tg_username = tg_user.get("username")

    if await is_banned(tg_id):
        raise HTTPException(403, "User is banned")

    now = time.time()
    last_order_at = await get_last_order_time(tg_id)
    if last_order_at:
        from datetime import datetime
        try:
            last_ts = datetime.fromisoformat(last_order_at).timestamp()
            diff = now - last_ts
            if diff < ORDER_COOLDOWN:
                raise HTTPException(429, f"Подождите {int(ORDER_COOLDOWN - diff)} сек")
        except ValueError:
            pass

    all_products = await get_products()
    price_map = {p["id"]: p["price"]    for p in all_products}
    name_map  = {p["id"]: p["name"]     for p in all_products}
    cat_map   = {p["id"]: p["category"] for p in all_products}

    game_domain = {"gems":"bs","passes":"bs","promo":"bs","coc_gems":"coc","coc_passes":"coc","coc_promo":"coc","cr_gems":"cr","cr_passes":"cr","cr_promo":"cr","stars":"stars"}
    domains = {game_domain.get(cat_map.get(i.id,""),"?") for i in body.items}
    if len(domains) > 1:
        raise HTTPException(400, "Нельзя смешивать товары из разных игр в одном заказе")

    total = 0
    for item in body.items:
        if item.id not in price_map:
            raise HTTPException(400, f"Product {item.id} not found")
        total += price_map[item.id] * item.qty

    # === AUDIT: promo discount (frontend was UI-only) ===
    promo_discount = 0
    promo_code_clean = (body.promo_code or "").strip().upper()
    if promo_code_clean:
        _promo = await get_promocode(promo_code_clean)
        if _promo and _promo.get("discount_percent", 0) > 0:
            # uses_left == 0 means exhausted (used by another user); -1 means unlimited
            if _promo.get("uses_left", 0) != 0:
                # Don't re-check user usage here — apply_promo already prevents double-claim per user.
                # discount can be reused on the same user's multiple orders only if uses_left allows.
                promo_discount = round(total * _promo["discount_percent"] / 100)
                total = max(0, total - promo_discount)
                logger.info(f"promo {promo_code_clean} applied: -{_promo['discount_percent']}% (-{promo_discount}₽) for tg_id={tg_id}")
            else:
                logger.warning(f"promo {promo_code_clean} exhausted, ignored")
        else:
            logger.warning(f"promo {promo_code_clean} unknown or no discount, ignored")
    # === END promo ===

    # === чаевые из корзины: прибавляем к итогу (раньше уходили только в текст) ===
    _tip = int(getattr(body, "cart_tip", 0) or 0)
    if _tip > 0:
        total += _tip
        logger.info(f"cart_tip +{_tip}₽ added to total for tg_id={tg_id}")

    game_map = {
        "gems": "⭐ Brawl Stars", "passes": "⭐ Brawl Stars", "promo": "⭐ Brawl Stars",
        "coc_gems": "⚔️ Clash of Clans", "coc_passes": "⚔️ Clash of Clans", "coc_promo": "⚔️ Clash of Clans",
        "cr_gems":  "👑 Clash Royale",   "cr_passes":  "👑 Clash Royale", "cr_promo":  "👑 Clash Royale",
        "stars": "⭐ Telegram Stars",
    }
    game_label = game_map.get(cat_map.get(body.items[0].id, ""), "")
    items_text = ", ".join(f"{name_map[i.id]} x{i.qty}" for i in body.items)
    if promo_discount > 0:
        items_text = items_text + f" (промо {promo_code_clean} -{promo_discount}₽)"
    if int(getattr(body, "cart_tip", 0) or 0) > 0:
        items_text = items_text + f" + чаевые {int(body.cart_tip)}₽"
    items_json = json.dumps(
        [{"id": i.id, "name": name_map[i.id], "qty": i.qty} for i in body.items],
        ensure_ascii=False
    )

    # === AUDIT: balance payment ===
    bal_used = 0
    if body.use_balance:
        _user = await get_user(tg_id)
        _bal = int(_user.get("balance", 0)) if _user else 0
        bal_used = min(_bal, total)
        if bal_used > 0:
            # Atomic deduct
            await add_transaction(tg_id, -bal_used, "order_balance", f"Списание с баланса в счёт заказа")
    platega_total = total - bal_used
    items_text_paid = items_text + (f" (с баланса {bal_used}₽)" if bal_used > 0 else "")

    # === ZERO-PRICE / FULL-BALANCE PATH — skip Platega ===
    if platega_total <= 0:
        code = "#" + "".join(random.choices(string.digits, k=8))
        try:
            await create_order(code, tg_id, tg_username, body.bs_id, items_json, total, status="notified_admin")
        except Exception as e:
            # rollback balance
            if bal_used > 0:
                await add_transaction(tg_id, bal_used, "rollback", f"Откат: заказ не создан")
            logger.error(f"create_order failed (balance path) {code}: {e}")
            raise HTTPException(500, "Не удалось создать заказ")

        _bs = (body.bs_id or "")
        if _bs.startswith("tips:"):
            action_hint = "💝 Это *чаевые* — ничего исполнять не нужно."
        elif _bs.startswith("stars:"):
            action_hint = f"⭐ Подарить звёзды на TG-аккаунт (Telegram → Premium → Подарить звёзды).\n👤 Получатель (нажми, чтобы скопировать): `{_bs[6:]}`"
        elif "@" in _bs:
            action_hint = f"🎮 Зайти в Supercell ID на почту `{_bs}` и купить товар."
        else:
            action_hint = f"📦 Передать товар на `{_bs}`."

        _row = [{"text": "✅ Выполнен", "callback_data": f"order_done_{code}"},
                {"text": "❌ Отменить", "callback_data": f"order_cancel_{code}"}]
        _row2 = []
        if tg_username:
            _row2.append({"text": f"📩 Написать @{tg_username}", "url": f"https://t.me/{tg_username}"})
        else:
            _row2.append({"text": f"📩 Открыть чат #{tg_id}", "url": f"tg://user?id={tg_id}"})
        admin_markup = {"inline_keyboard": [_row, _row2]}
        user_label = f"@{tg_username}" if tg_username else str(tg_id)

        await notify_admins(
            f"💰 *Оплата получена!* (с баланса)\n\n"
            f"Заказ: *{code}*\n"
            f"📧 `{body.bs_id or '—'}`\n"
            f"💎 {items_text_paid}\n"
            f"💵 {total}₽ (полностью с баланса)\n"
            f"👤 {user_label}\n\n"
            f"{action_hint}",
            reply_markup=admin_markup
        )
        await send_tg_message(
            tg_id,
            f"✅ *Оплата прошла успешно!* (с баланса)\n\n"
            f"Заказ *{code}* на сумму {total}₽ оплачен.\n"
            f"📧 Аккаунт: `{body.bs_id or '—'}`\n\n"
            f"━━━━━━━━━━━━━━\n"
            f"📩 *Перешлите это сообщение* @buthowww *для продолжения* — и мы сразу выдадим товар. 🚀"
        )
        logger.info(f"order {code} paid fully from balance (tg_id={tg_id}, total={total})")
        return {"order_code": code, "total": total, "payment_url": None}
    # === END balance path ===

    # Генерируем уникальный код заказа и СНАЧАЛА создаём строку в БД (pending_payment),
    # затем дёргаем Platega — иначе при сбое БД деньги взяты, а заказа нет.
    code = "#" + "".join(random.choices(string.digits, k=8))
    try:
        await create_order(code, tg_id, tg_username, body.bs_id, items_json, total, status="pending_payment")
    except Exception as e:
        logger.error(f"create_order failed before Platega: code={code} err={e}")
        raise HTTPException(500, "Не удалось создать заказ, попробуйте ещё раз")

    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.post(
                PLATEGA_API_URL,
                headers={"X-MerchantId": PLATEGA_MERCHANT_ID, "X-Secret": PLATEGA_API_KEY},
                json={
                    "paymentMethod": 2,
                    "paymentDetails": {"amount": platega_total, "currency": "RUB"},
                    "description": f"MaidearShop — {code}: {items_text_paid}",
                    "return":     "https://maidear.shop/payment-success",
                    "failedUrl":  "https://maidear.shop/",
                    "payload":    code,
                }
            )
        resp = r.json()
        transaction_id = resp.get("transactionId")
        payment_url    = resp.get("redirect")
        logger.info(f"Platega payment created: order={code} tx={transaction_id}")
    except Exception as e:
        logger.error(f"Platega payment creation failed for {code}: {e}")
        await update_order_status(code, "platega_error")
        if bal_used > 0:
            await add_transaction(tg_id, bal_used, "rollback", f"Откат: Platega не доступен ({code})")
        raise HTTPException(502, "Платёжный сервис недоступен, попробуйте позже")

    if not payment_url:
        logger.error(f"Platega returned no redirect for {code}: {resp}")
        await update_order_status(code, "platega_error")
        if bal_used > 0:
            await add_transaction(tg_id, bal_used, "rollback", f"Откат: Platega не вернул ссылку ({code})")
        raise HTTPException(502, "Платёжный сервис не вернул ссылку")

    # If 2FA code provided at checkout — save to donate_queue for ADB worker
    if body.code_2fa:
        import sqlite3 as _sq
        game_short = {"gems": "bs", "passes": "bs", "promo": "bs", "coc_gems": "coc", "coc_passes": "coc", "coc_promo": "coc",
                      "cr_gems": "cr", "cr_passes": "cr", "cr_promo": "cr", "stars": "stars"}.get(cat_map.get(body.items[0].id, ""), "bs")
        try:
            _conn = _sq.connect("/root/maidear-shop/muro.db")
            _conn.execute(
                "INSERT OR IGNORE INTO donate_queue (order_code, tg_id, game, product_id, email, status, items, total, code_2fa) "
                "VALUES (?, ?, ?, ?, ?, 'waiting_payment', ?, ?, ?)",
                (code, tg_id, game_short, body.items[0].id, body.bs_id, items_json, total, body.code_2fa)
            )
            _conn.commit()
            _conn.close()
            logger.info(f"donate_queue: inserted {code} with 2fa code")
        except Exception as _e:
            logger.error(f"donate_queue insert error: {_e}")

    if transaction_id:
        await set_order_transaction_id(code, transaction_id)

    # Уведомляем пользователя
    await send_tg_message(
        tg_id,
        f"💳 *Заказ {code} создан!*\n\n"
        f"{game_label} {items_text}\n"
        f"💰 К оплате: *{total}₽*\n"
        f"📧 Аккаунт: `{body.bs_id or '—'}`\n\n"
        f"Оплатите через кнопку в магазине — гемы зачислим после подтверждения оплаты."
    )

    return {"order_code": code, "total": total, "payment_url": payment_url}



@app.get("/api/my-order/{code}")
async def get_my_order(code: str, init_data: str = ""):
    if not init_data:
        raise HTTPException(403, "auth required")
    tg_user = verify_telegram_init_data(init_data)
    if not tg_user:
        raise HTTPException(403, "invalid auth")
    order = await get_order(code)
    if not order or order["tg_id"] != tg_user.get("id"):
        raise HTTPException(404, "not found")
    return {"order_code": order["order_code"], "status": order["status"], "total": order["total"]}


class TopupRequest(BaseModel):
    init_data: str
    amount: int

@app.post("/api/balance/topup")
async def balance_topup(body: TopupRequest):
    if body.amount < 50 or body.amount > 100000:
        raise HTTPException(400, "Сумма должна быть от 50 до 100000 ₽")
    if not body.init_data:
        raise HTTPException(403, "Telegram auth required")
    tg_user = verify_telegram_init_data(body.init_data)
    if not tg_user:
        raise HTTPException(403, "Invalid Telegram auth")
    tg_id = tg_user.get("id")
    payload = f"BAL:{tg_id}:{body.amount}"
    payment_url = None
    transaction_id = None
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.post(
                PLATEGA_API_URL,
                headers={"X-MerchantId": PLATEGA_MERCHANT_ID, "X-Secret": PLATEGA_API_KEY},
                json={
                    "paymentMethod": 2,
                    "paymentDetails": {"amount": body.amount, "currency": "RUB"},
                    "description": f"MaidearShop — пополнение баланса {body.amount}₽",
                    "return":    "https://t.me/maidear_bot",
                    "failedUrl": "https://maidear.shop/",
                    "payload":   payload,
                }
            )
        resp = r.json()
        payment_url = (
                resp.get("redirect")
                or resp.get("redirect_url")
                or resp.get("payment_url")
                or (resp.get("data") or {}).get("redirect")
                or (resp.get("data") or {}).get("url")
        )
        transaction_id = resp.get("transactionId")
        logger.info(f"Balance topup payment created: tg_id={tg_id} amount={body.amount} tx={transaction_id}")
    except Exception as e:
        logger.error(f"Balance topup payment error: {e}")
        raise HTTPException(502, "Платёжный сервис недоступен")
    if not payment_url or not transaction_id:
        raise HTTPException(502, "Платёжный сервис не вернул ссылку")
    # Persist server-side intent so callback can verify by tx_id, not payload
    await create_topup_intent(transaction_id, tg_id, body.amount)
    return {"payment_url": payment_url}

@app.post("/api/payment/callback")
async def payment_callback(request: Request):
    merchant_id = request.headers.get("X-MerchantId", "")
    secret      = request.headers.get("X-Secret", "")
    import hmac as _hmac
    if not PLATEGA_MERCHANT_ID or not PLATEGA_API_KEY:
        logger.error("PLATEGA creds not configured — refusing callback")
        raise HTTPException(503, "Service not configured")
    ok = _hmac.compare_digest(merchant_id, PLATEGA_MERCHANT_ID) and _hmac.compare_digest(secret, PLATEGA_API_KEY)
    if not ok:
        logger.warning("Platega callback auth failed")
        raise HTTPException(403, "Forbidden")

    body = await request.json()
    logger.info(f"Platega callback: {body}")

    transaction_id = body.get("id") or body.get("transactionId")
    status         = (body.get("Status") or body.get("status") or "").upper()
    order_code     = body.get("Payload") or body.get("payload")

    # Idempotency LOCK — atomic INSERT acts as the lock. If we lose the race, skip.
    terminal_statuses = {"CONFIRMED", "CANCELED", "CHARGEBACKED"}
    if transaction_id and status in terminal_statuses:
        locked = await mark_payment_processed(transaction_id, status, order_code or "")
        if not locked:
            logger.info(f"Duplicate callback ignored: tx={transaction_id} status={status}")
            return {"ok": True}

    try:

        # Balance top-up? Look up server-side intent by transaction_id; ignore payload.
        if order_code and order_code.startswith("BAL:"):
            if status != "CONFIRMED":
                return {"ok": True}
            intent = await consume_topup_intent(transaction_id)
            if not intent:
                logger.warning(f"Topup callback with no matching intent: tx={transaction_id} payload={order_code}")
                return {"ok": True}
            # Validate amount from callback >= intent.amount (commission tolerance)
            try:
                paid = float(body.get("amount") or 0)
            except Exception:
                paid = 0.0
            currency = (body.get("currency") or "RUB").upper()
            if currency != "RUB" or paid + 0.5 < float(intent["amount"]):
                logger.error(f"Topup amount mismatch tx={transaction_id} paid={paid}{currency} expected>={intent['amount']}")
                return {"ok": True}
            await add_transaction(intent["tg_id"], intent["amount"], "topup", "Пополнение через Platega")
            await send_tg_message(intent["tg_id"],
                f"✅ *Баланс пополнен!*\n\n"
                f"💰 +{intent['amount']}₽ зачислено на ваш счёт в MaidearShop."
            )
            logger.info(f"Balance topup confirmed: tg_id={intent['tg_id']} amount={intent['amount']}")
            return {"ok": True}

        # Match by transaction_id first (authoritative), payload only as fallback
        order = None
        if transaction_id:
            order = await get_order_by_transaction_id(transaction_id)
        if not order and order_code:
            order = await get_order(order_code)
        if not order:
            logger.warning(f"Platega callback: order not found tx={transaction_id} payload={order_code}")
            return {"ok": True}

        code       = order["order_code"]
        tg_id      = order["tg_id"]
        username   = order.get("tg_username")
        user_label = f"@{username}" if username else str(tg_id)
        items_list = json.loads(order["items"]) if isinstance(order.get("items"), str) else (order.get("items") or [])
        items_text = ", ".join(f"{it.get('name','')} x{it.get('qty',1)}" for it in items_list)

        if status == "CONFIRMED":
            # Validate amount + currency before crediting anything
            try:
                paid = float(body.get("amount") or 0)
            except Exception:
                paid = 0.0
            currency = (body.get("currency") or "RUB").upper()
            expected = float(order["total"])
            # Platega adds commission, so paid >= expected; reject suspicious underpay
            if currency != "RUB" or paid + 0.5 < expected:
                logger.error(f"Amount mismatch for {code}: paid={paid} {currency} expected>={expected} RUB — REJECTED")
                await update_order_status_if(code, "payment_invalid", allowed_from=("new","pending_payment","platega_error"))
                await notify_admins(f"⚠️ *Подозрительный платёж!*\n\nЗаказ {code}\nОжидалось ≥{expected}₽, пришло {paid}{currency}\nЗаказ помечен payment_invalid"
                )
                return {"ok": True}
            await update_order_status_if(code, "notified_admin", allowed_from=("new","pending_payment","platega_error"))

            # Action hint for the seller based on what was bought
            _bs = (order['bs_id'] or "")
            if _bs.startswith("tips:"):
                action_hint = "💝 Это *чаевые* — ничего исполнять не нужно. Можно поблагодарить клиента."
            elif _bs.startswith("stars:"):
                action_hint = f"⭐ Подарить звёзды на TG-аккаунт (Telegram → Premium → Подарить звёзды).\n👤 Получатель (нажми, чтобы скопировать): `{_bs[6:]}`"
            elif "@" in _bs:
                action_hint = f"🎮 Зайти в Supercell ID на почту `{_bs}` и купить товар в игре."
            else:
                action_hint = f"📦 Передать товар на аккаунт `{_bs}`."

            # Direct link to the customer's TG chat
            _row = []
            _row.append({"text": "✅ Выполнен", "callback_data": f"order_done_{code}"})
            _row.append({"text": "❌ Отменить", "callback_data": f"order_cancel_{code}"})
            _row2 = []
            if username:
                _row2.append({"text": f"📩 Написать @{username}", "url": f"https://t.me/{username}"})
            else:
                _row2.append({"text": f"📩 Открыть чат #{tg_id}", "url": f"tg://user?id={tg_id}"})
            admin_markup = {"inline_keyboard": [_row, _row2]}

            await notify_admins(
                f"💰 *Оплата получена!*\n\n"
                f"Заказ: *{code}*\n"
                f"📧 `{order['bs_id'] or '—'}`\n"
                f"💎 {items_text}\n"
                f"💵 {order['total']}₽\n"
                f"👤 {user_label}\n\n"
                f"{action_hint}\n\n"
                f"_После выполнения нажми «✅ Выполнен» — клиенту автоматически уйдёт уведомление._",
                reply_markup=admin_markup
            )
            await send_tg_message(
                tg_id,
                f"✅ *Оплата прошла успешно!*\n\n"
                f"Заказ *{code}* на сумму {order['total']}₽ оплачен.\n"
                f"📧 Аккаунт: `{order['bs_id'] or '—'}`\n\n"
                f"━━━━━━━━━━━━━━\n"
                f"📩 *Перешлите это сообщение* @buthowww *для продолжения* — и мы сразу выдадим товар. 🚀"
            )

            # Реферальный бонус рефереру за первый оплаченный заказ
            try:
                confirmed_count = await count_confirmed_orders(tg_id)
                if confirmed_count <= 1:  # это первый подтверждённый заказ
                    user_data = await get_user(tg_id)
                    if user_data and user_data.get("referred_by"):
                        referrer = await get_user_by_ref_code(user_data["referred_by"])
                        if referrer:
                            ref_bonus = max(50, int(order["total"] * 0.05))  # 5% но не меньше 50
                            await add_transaction(referrer["tg_id"], ref_bonus, "referral_reward",
                                                  f"Реферал {user_label} сделал первый заказ")
                            await send_tg_message(referrer["tg_id"],
                                f"🎉 *+{ref_bonus}₽ на баланс!*\n\n"
                                f"Ваш реферал {user_label} сделал "
                                f"первый заказ — вам зачислен бонус!"
                            )
                            logger.info(f"Referral reward {ref_bonus} paid to {referrer['tg_id']} for referral {tg_id}")
            except Exception as ref_err:
                logger.error(f"Referral reward error: {ref_err}")

        elif status in ("CANCELED", "CHARGEBACKED"):
            # Guard: never overwrite a delivered/cancelled order
            changed = await update_order_status_if(code, "cancelled", allowed_from=("new","pending_payment","platega_error","notified_admin"))
            if changed:
                await send_tg_message(
                    tg_id,
                    f"❌ Платёж по заказу *{code}* не прошёл.\n\n"
                    f"Попробуйте снова или обратитесь в поддержку."
                )
            else:
                logger.warning(f"Late {status} for already-finalized order {code} — ignored")

    except Exception as e:
        logger.exception(f"payment_callback error: {e}")
        try:
            await notify_admins(f"🚨 *Callback error!*\n\n"
                f"tx=`{transaction_id}`\n"
                f"status=`{status}`\n"
                f"payload=`{order_code}`\n"
                f"err=`{type(e).__name__}: {str(e)[:200]}`\n\n"
                f"Проверь логи: `journalctl -u maidear-shop -n 50`"
            )
        except Exception:
            pass
        raise HTTPException(500, "Internal error — please retry")

    return {"ok": True}
@app.get("/api/orders")
async def orders(x_api_key: str = Header(None)):
    check_api_key(x_api_key)
    return await get_orders()

@app.get("/api/orders/{code}")
async def order(code: str, x_api_key: str = Header(None)):
    check_api_key(x_api_key)
    o = await get_order(code)
    if not o:
        raise HTTPException(404, "Order not found")
    return o

@app.get("/api/banner")
async def get_banner():
    val = await get_setting("banner")
    return {"banner": val}

@app.post("/api/banner")
async def update_banner(value: str = "", x_api_key: str = Header(None)):
    check_api_key(x_api_key)
    await set_setting("banner", value)
    return {"ok": True}

@app.get("/api/game-icon/{game}")
async def get_game_icon(game: str):
    import os
    path = f"/root/maidear-shop/photos/game_{game}.png"
    if os.path.exists(path):
        return FileResponse(path)
    from fastapi import HTTPException
    raise HTTPException(404)

@app.post("/api/maintenance")
async def set_maintenance(value: str = "0", x_api_key: str = Header(None)):
    check_api_key(x_api_key)
    await set_setting("maintenance", value)
    return {"ok": True}

@app.get("/api/maintenance")
async def get_maintenance():
    val = await get_setting("maintenance")
    return {"maintenance": val or "0"}

@app.post("/api/snow")
async def set_snow(value: str = "0", x_api_key: str = Header(None)):
    check_api_key(x_api_key)
    await set_setting("snow", value)
    return {"ok": True}

@app.get("/api/snow")
async def get_snow():
    val = await get_setting("snow")
    return {"snow": val or "0"}

@app.patch("/api/orders/{code}/status")
async def set_status(code: str, status: OrderStatus, x_api_key: str = Header(None)):
    check_api_key(x_api_key)
    updated = await update_order_status(code, status.value)
    if not updated:
        raise HTTPException(404, "Order not found")
    return {"ok": True}

from database import (get_or_create_user, get_user, add_transaction,
                      get_transactions, get_referrals, apply_referral,
                      get_promocode, use_promocode, create_promocode,
                      check_promo_usage, record_promo_usage, get_user_orders)

@app.get("/api/profile")
async def get_profile(init_data: str = ""):
    if not init_data:
        raise HTTPException(403, "Telegram auth required")
    tg_user = verify_telegram_init_data(init_data)
    if not tg_user:
        raise HTTPException(403, "Invalid auth")
    tg_id = tg_user.get("id")
    username = tg_user.get("username")
    user = await get_or_create_user(tg_id, username)
    user_orders = await get_user_orders(tg_id)
    txs = await get_transactions(tg_id)
    refs = await get_referrals(user["ref_code"])
    return {
        "tg_id": tg_id,
        "username": username,
        "balance": user["balance"],
        "ref_code": user["ref_code"],
        "referred_by": user["referred_by"],
        "orders": user_orders,
        "transactions": txs,
        "referrals_count": len(refs),
        "referrals": refs,
    }

@app.post("/api/profile/promo")
async def apply_promo(init_data: str = "", code: str = ""):
    if not init_data:
        raise HTTPException(403, "Telegram auth required")
    tg_user = verify_telegram_init_data(init_data)
    if not tg_user:
        raise HTTPException(403, "Invalid auth")
    tg_id = tg_user.get("id")
    username = tg_user.get("username")
    await get_or_create_user(tg_id, username)
    promo = await get_promocode(code)
    if not promo:
        raise HTTPException(404, "Промокод не найден")
    # -1 = unlimited; 0 = exhausted
    if promo["uses_left"] == 0:
        raise HTTPException(400, "Промокод уже исчерпан")
    if promo.get("expires_at"):
        from datetime import datetime
        try:
            exp = datetime.fromisoformat(promo["expires_at"])
            if datetime.now() > exp:
                raise HTTPException(400, "Промокод истёк")
        except ValueError:
            pass
    already_used = await check_promo_usage(tg_id, code)
    if already_used:
        raise HTTPException(400, "Вы уже использовали этот промокод")
    # Atomic sequence: record usage first (idempotent guard), then decrement, then bonus
    recorded = await record_promo_usage(tg_id, code)
    if not recorded:
        raise HTTPException(400, "Вы уже использовали этот промокод")
    success = await use_promocode(code)
    if not success:
        raise HTTPException(400, "Промокод уже исчерпан")
    if promo["bonus_amount"] > 0:
        await add_transaction(tg_id, promo["bonus_amount"], "promo", f"Промокод {code}")
    return {
        "ok": True,
        "discount_percent": promo["discount_percent"],
        "bonus_amount": promo["bonus_amount"],
    }

@app.post("/api/profile/referral")
async def apply_ref(init_data: str = "", ref_code: str = ""):
    if not init_data:
        raise HTTPException(403, "Telegram auth required")
    tg_user = verify_telegram_init_data(init_data)
    if not tg_user:
        raise HTTPException(403, "Invalid auth")
    tg_id = tg_user.get("id")
    username = tg_user.get("username")
    await get_or_create_user(tg_id, username)
    ok = await apply_referral(tg_id, ref_code)
    if not ok:
        raise HTTPException(400, "Недействительный реферальный код")
    await add_transaction(tg_id, 50, "referral", f"Реферальный бонус от {ref_code}")
    return {"ok": True, "bonus": 50}

@app.post("/api/admin/promocode")
async def admin_create_promo(code: str, discount_percent: int = 0,
                              bonus_amount: int = 0, uses: int = 1,
                              expires_at: str = None,
                              x_api_key: str = Header(None)):
    check_api_key(x_api_key)
    await create_promocode(code, discount_percent, bonus_amount, uses, expires_at)
    return {"ok": True}

from database import is_banned

@app.post("/api/check-ban")
async def check_ban(body: InitDataRequest):
    if not body.init_data:
        return {"banned": False}
    tg_user = verify_telegram_init_data(body.init_data)
    if not tg_user:
        return {"banned": False}
    banned = await is_banned(tg_user.get("id"))
    return {"banned": banned}

from database import get_banned_list, delete_order

@app.get("/api/admin/banned")
async def get_banned(x_api_key: str = Header(None)):
    check_api_key(x_api_key)
    return await get_banned_list()

class BanRequest(BaseModel):
    tg_id: int
    reason: str = ""

@app.post("/api/admin/ban")
async def admin_ban(body: BanRequest, x_api_key: str = Header(None)):
    check_api_key(x_api_key)
    from database import ban_user
    await ban_user(body.tg_id, body.reason)
    return {"ok": True}

@app.post("/api/admin/unban")
async def admin_unban(body: BanRequest, x_api_key: str = Header(None)):
    check_api_key(x_api_key)
    from database import unban_user
    await unban_user(body.tg_id)
    return {"ok": True}

@app.delete("/api/admin/orders/{code}")
async def admin_delete_order(code: str, x_api_key: str = Header(None)):
    check_api_key(x_api_key)
    ok = await delete_order(code)
    if not ok:
        raise HTTPException(404, "Order not found")
    return {"ok": True}

@app.get("/api/admin/notifications")
async def get_notifications(x_api_key: str = Header(None)):
    check_api_key(x_api_key)
    return {
        "new_order": await get_setting("notify_new_order") or "1",
        "done": await get_setting("notify_done") or "1",
        "cancelled": await get_setting("notify_cancelled") or "1",
    }

class NotificationSettings(BaseModel):
    new_order: str = "1"
    done: str = "1"
    cancelled: str = "1"

@app.post("/api/admin/notifications")
async def save_notifications(body: NotificationSettings, x_api_key: str = Header(None)):
    check_api_key(x_api_key)
    await set_setting("notify_new_order", body.new_order)
    await set_setting("notify_done", body.done)
    await set_setting("notify_cancelled", body.cancelled)
    return {"ok": True}

@app.get("/admin")
async def admin_panel():
    return FileResponse("/root/maidear-shop/admin.html", headers={"Cache-Control": "no-cache, no-store, must-revalidate", "Pragma": "no-cache"})

@app.get("/shop-verification-WZ75gZNnmJ.txt")
async def platega_verify():
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse("shop-verification-WZ75gZNnmJ")

@app.get("/oferta")
async def oferta():
    return FileResponse("/root/maidear-shop/oferta.html", headers={"Cache-Control": "no-cache, no-store, must-revalidate", "Pragma": "no-cache"})

@app.get("/returns")
async def returns():
    return FileResponse("/root/maidear-shop/returns.html", headers={"Cache-Control": "no-cache, no-store, must-revalidate", "Pragma": "no-cache"})

_LEGAL_HDRS = {"Cache-Control": "no-cache, no-store, must-revalidate", "Pragma": "no-cache"}

@app.get("/privacy")
async def privacy():
    return FileResponse("/root/maidear-shop/privacy.html", headers=_LEGAL_HDRS)

@app.get("/terms")
async def terms():
    return FileResponse("/root/maidear-shop/terms.html", headers=_LEGAL_HDRS)

@app.get("/api/support-contact")
async def support_contact_get():
    val = await get_setting("support_contact")
    return {"contact": val or "@buthowww"}

from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request, exc):
    from fastapi.responses import JSONResponse
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": str(exc.detail)}, status_code=exc.status_code)
    if exc.status_code == 404:
        return FileResponse("/root/maidear-shop/404.html", status_code=404)
    return FileResponse("/root/maidear-shop/404.html", status_code=exc.status_code)

@app.get("/coming-soon")
async def coming_soon_page():
    return FileResponse("/root/maidear-shop/coming_soon.html")

@app.get("/api/settings")
async def get_all_settings(x_api_key: str = Header(None)):
    check_api_key(x_api_key)
    keys = ["coming_soon", "banner", "maintenance", "snow", "notify_new_order", "notify_done", "notify_cancelled"]
    result = {}
    for k in keys:
        result[k] = await get_setting(k)
    return result

@app.post("/api/settings/coming_soon")
async def set_coming_soon(value: str, x_api_key: str = Header(None)):
    check_api_key(x_api_key)
    normalized = "on" if value in ("1", "on", "true") else "off"
    await set_setting("coming_soon", normalized)
    return {"ok": True}

# ── SUPPORT CHAT ──────────────────────────────────────────────────────────────
from database import send_support_message, get_support_messages, get_support_chats, mark_support_read, get_support_unread_count

class SupportMessageBody(BaseModel):
    init_data: str
    text: str

    @validator("text")
    def text_valid(cls, v):
        v = v.strip()
        if not v or len(v) > 1000:
            raise ValueError("text 1..1000 chars")
        return v

class SupportReplyBody(BaseModel):
    tg_id: int
    text: str

@app.post("/api/support/message")
async def support_send(body: SupportMessageBody):
    tg_user = verify_telegram_init_data(body.init_data)
    if not tg_user:
        raise HTTPException(403, "Invalid auth")
    tg_id = tg_user.get("id")
    username = tg_user.get("username") or str(tg_id)
    await send_support_message(tg_id, body.text, sender="user")
    unread = await get_support_unread_count()
    safe_text = body.text.replace("*","").replace("_","").replace("`","").replace("[","(").replace("]",")")
    reply_markup = {"inline_keyboard": [[
        {"text": "💬 Ответить", "callback_data": f"sup_reply_{tg_id}"},
    ]]}
    await notify_admins(f"💬 *Поддержка* — @{username} (#{tg_id})\n\n{safe_text}\n\n_Всего непрочитанных: {unread}_",
        reply_markup=reply_markup
    )
    return {"ok": True}

@app.get("/api/support/messages")
async def support_get_messages(init_data: str = ""):
    tg_user = verify_telegram_init_data(init_data)
    if not tg_user:
        raise HTTPException(403, "Invalid auth")
    tg_id = tg_user.get("id")
    msgs = await get_support_messages(tg_id)
    return msgs

@app.get("/api/support/chats")
async def support_get_chats(x_api_key: str = Header(None)):
    check_api_key(x_api_key)
    return await get_support_chats()

@app.get("/api/support/chats/{tg_id}")
async def support_get_chat(tg_id: int, x_api_key: str = Header(None)):
    check_api_key(x_api_key)
    await mark_support_read(tg_id)
    msgs = await get_support_messages(tg_id)
    return msgs

@app.post("/api/support/reply")
async def support_reply(body: SupportReplyBody, x_api_key: str = Header(None)):
    check_api_key(x_api_key)
    await send_support_message(body.tg_id, body.text, sender="admin")
    await send_tg_message(
        body.tg_id,
        "💬 Ответ поддержки MaidearShop:\n\n" + body.text.replace("*","").replace("_","").replace("`","")
    )
    return {"ok": True}


@app.get("/payment-success")
async def payment_success():
    return FileResponse("/root/maidear-shop/payment_success.html", media_type="text/html")

