import asyncio
import sqlite3
import os
import logging
from datetime import datetime, timedelta, timezone
from telegram import Bot
from telegram.request import HTTPXRequest

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger(__name__)

DB = "/root/maidear-shop/muro.db"
BOT_TOKEN = os.getenv("BOT_TOKEN")
MAX_ATTEMPTS = 3
STALE_MINUTES = 10   # заказ in_progress дольше этого — застрял, сбрасываем

# =====================
# БД
# =====================
def db():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn

def init_worker_db():
    conn = db()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS donate_queue (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            order_code  TEXT UNIQUE,
            tg_id       INTEGER NOT NULL,
            game        TEXT NOT NULL,
            product_id  INTEGER NOT NULL,
            email       TEXT NOT NULL,
            status      TEXT DEFAULT 'waiting_payment',
            items       TEXT,
            total       INTEGER,
            code_2fa    TEXT,
            attempts    INTEGER DEFAULT 0,
            created_at  TEXT DEFAULT (datetime('now')),
            updated_at  TEXT DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS worker_log (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            order_code TEXT,
            event      TEXT,
            detail     TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        );
    """)
    conn.commit()
    conn.close()
    log.info("Worker DB initialized")

def migrate_worker_db():
    """Добавляет новые колонки если таблица была создана по старой схеме."""
    conn = db()
    cols = [r[1] for r in conn.execute("PRAGMA table_info(worker_log)").fetchall()]
    if 'event' not in cols:
        conn.execute("ALTER TABLE worker_log ADD COLUMN event TEXT")
        conn.commit()
        log.info("worker_log: added event column")
    if 'detail' not in cols:
        conn.execute("ALTER TABLE worker_log ADD COLUMN detail TEXT")
        conn.commit()
        log.info("worker_log: added detail column")
    conn.close()


def migrate_donate_queue():
    """Add items/total columns and fix order_code UNIQUE if missing."""
    conn = db()
    cols = [r[1] for r in conn.execute("PRAGMA table_info(donate_queue)").fetchall()]
    if 'items' not in cols:
        conn.execute("ALTER TABLE donate_queue ADD COLUMN items TEXT")
        log.info("donate_queue: added items column")
    if 'total' not in cols:
        conn.execute("ALTER TABLE donate_queue ADD COLUMN total INTEGER")
        log.info("donate_queue: added total column")
    conn.commit()
    conn.close()

def log_event(order_code, event, detail=""):
    conn = db()
    conn.execute(
        "INSERT INTO worker_log (order_code, event, detail) VALUES (?, ?, ?)",
        (order_code, event, detail)
    )
    conn.commit()
    conn.close()

def set_status(order_code, status):
    conn = db()
    # Audit fix S5: clear 2FA code from DB on terminal states — minimize plaintext exposure
    if status in ('done', 'failed', 'awaiting_admin', 'cancelled'):
        conn.execute(
            "UPDATE donate_queue SET status=?, updated_at=datetime('now'), code_2fa=NULL WHERE order_code=?",
            (status, order_code)
        )
    else:
        conn.execute(
            "UPDATE donate_queue SET status=?, updated_at=datetime('now') WHERE order_code=?",
            (status, order_code)
        )
    conn.commit()
    conn.close()

def increment_attempts(order_code):
    conn = db()
    conn.execute(
        "UPDATE donate_queue SET attempts=attempts+1, updated_at=datetime('now') WHERE order_code=?",
        (order_code,)
    )
    conn.commit()
    conn.close()

def claim_next_order():
    """Атомарно берёт заказ из очереди — защита от гонки при нескольких воркерах."""
    conn = db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM donate_queue WHERE status='waiting_2fa' AND code_2fa IS NOT NULL LIMIT 1"
        ).fetchone()
        if not row:
            conn.rollback()
            conn.close()
            return None
        conn.execute(
            "UPDATE donate_queue SET status='in_progress', updated_at=datetime('now') WHERE order_code=?",
            (row['order_code'],)
        )
        conn.commit()
        conn.close()
        return dict(row)
    except Exception as e:
        conn.rollback()
        conn.close()
        raise e

def get_queue_stats():
    conn = db()
    rows = conn.execute(
        "SELECT status, COUNT(*) as cnt FROM donate_queue GROUP BY status"
    ).fetchall()
    conn.close()
    return {r['status']: r['cnt'] for r in rows}

def get_stale_orders():
    """Заказы in_progress дольше STALE_MINUTES минут — застряли."""
    cutoff = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=STALE_MINUTES)).strftime("%Y-%m-%d %H:%M:%S")
    conn = db()
    rows = conn.execute(
        "SELECT * FROM donate_queue WHERE status='in_progress' AND updated_at < ?",
        (cutoff,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def mask_email(email):
    if '@' not in email:
        return email
    local, domain = email.split('@', 1)
    return local[:2] + '***@' + domain

# =====================
# СИМУЛЯЦИЯ ADB (заглушка — потом заменим на реальный ADB)
# =====================
async def simulate_adb_login(email, code_2fa, game):
    # AUDIT FIX (B1): ADB integration is not implemented. Refuse to mark orders done.
    # Returning False sends the order through retry/fail path; admin handles manually
    # via the existing "✅ Выполнен" button on the orders TG notification.
    log.warning(f"[ADB STUB] Would process {mask_email(email)} game={game} — but ADB not implemented; deferring to admin")
    await asyncio.sleep(1)
    return False

# =====================
# ВОРКЕР LOOP
# =====================
async def process_order(order, bot: Bot):
    order_code = order['order_code']
    started_at = datetime.now(timezone.utc).replace(tzinfo=None)
    log.info(f"[{order_code}] Processing | game={order['game']} email={mask_email(order['email'])} attempts={order['attempts']}")

    increment_attempts(order_code)
    log_event(order_code, 'started', f"attempt={order['attempts']+1}")

    try:
        success = await simulate_adb_login(
            email=order['email'],
            code_2fa=order['code_2fa'],
            game=order['game']
        )

        elapsed = (datetime.now(timezone.utc).replace(tzinfo=None) - started_at).seconds
        if success:
            set_status(order_code, 'done')
            log_event(order_code, 'done', f"elapsed={elapsed}s")
            log.info(f"[{order_code}] Done in {elapsed}s")

            # AUDIT FIX (B1): client notification disabled — admin sends confirmation via "✅ Выполнен" button
            log.info(f"[{order_code}] success (no auto-notify — admin confirms)")
        else:
            attempts = order['attempts'] + 1
            if attempts >= MAX_ATTEMPTS:
                # AUDIT FIX (B1): don't spam client — admin sees the order in notified_admin
                # state and processes manually. Status becomes awaiting_admin (terminal for worker).
                set_status(order_code, 'awaiting_admin')
                log_event(order_code, 'awaiting_admin', f"worker can't auto-process; admin will handle manually")
                log.warning(f"[{order_code}] Deferred to admin after {MAX_ATTEMPTS} attempts")
            else:
                set_status(order_code, 'waiting_2fa')
                log_event(order_code, 'retry', f"attempt={attempts}")
                log.warning(f"[{order_code}] Failed, will retry (attempt {attempts}/{MAX_ATTEMPTS})")

    except Exception as e:
        elapsed = (datetime.now(timezone.utc).replace(tzinfo=None) - started_at).seconds
        log.error(f"[{order_code}] Exception after {elapsed}s: {e}")
        set_status(order_code, 'failed')
        log_event(order_code, 'error', str(e))

        try:
            await bot.send_message(
                chat_id=order['tg_id'],
                text=f"❌ Ошибка при выполнении заказа *{order_code}*.\nОбратитесь в поддержку.",
                parse_mode="Markdown"
            )
        except Exception as notify_err:
            log.error(f"[{order_code}] Failed to notify client: {notify_err}")

async def worker_loop():
    log.info("Worker started")
    init_worker_db()
    migrate_worker_db()
    migrate_donate_queue()

    proxy = os.getenv("TELEGRAM_PROXY", "").strip() or None
    bot = Bot(token=BOT_TOKEN, request=HTTPXRequest(proxy=proxy))
    idle_cycles = 0

    while True:
        try:
            # Проверяем застрявшие заказы
            stale = get_stale_orders()
            for s in stale:
                log.warning(f"[{s['order_code']}] Stale in_progress (>{STALE_MINUTES}min), resetting to failed")
                set_status(s['order_code'], 'failed')
                log_event(s['order_code'], 'stale', f"stuck >{STALE_MINUTES}min")

            order = claim_next_order()
            if order:
                idle_cycles = 0
                await process_order(order, bot)
            else:
                idle_cycles += 1
                # Логируем статистику очереди каждые ~5 минут простоя (60 циклов по 5с)
                if idle_cycles % 60 == 0:
                    stats = get_queue_stats()
                    log.info(f"Queue stats: {stats}")
                await asyncio.sleep(5)

        except Exception as e:
            log.error(f"Worker loop error: {e}")
            await asyncio.sleep(10)

if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv("/root/maidear-shop/.env")
    BOT_TOKEN = os.getenv("BOT_TOKEN")
    asyncio.run(worker_loop())
