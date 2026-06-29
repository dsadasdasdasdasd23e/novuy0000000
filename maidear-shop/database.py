import aiosqlite

DB_PATH = "/root/maidear-shop/muro.db"

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("PRAGMA journal_mode=WAL")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                price INTEGER NOT NULL,
                old_price INTEGER,
                discount INTEGER DEFAULT 0,
                emoji TEXT DEFAULT '💎',
                photo_path TEXT,
                active INTEGER DEFAULT 1,
                category TEXT DEFAULT 'gems',
                badge TEXT DEFAULT ''
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_code TEXT UNIQUE,
                tg_id INTEGER,
                tg_username TEXT,
                bs_id TEXT NOT NULL,
                items TEXT NOT NULL,
                total INTEGER NOT NULL,
                status TEXT DEFAULT 'new',
                transaction_id TEXT,
                created_at TEXT DEFAULT (datetime('now')),
                customer_email TEXT DEFAULT ""
            )
        """)
        await db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_code ON orders(order_code)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_orders_created ON orders(created_at)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_orders_tgid ON orders(tg_id)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_orders_txid ON orders(transaction_id)")
        # default seed disabled — products are added via admin panel
        await db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")

        await db.execute("""
            CREATE TABLE IF NOT EXISTS admins_roles (
                tg_id INTEGER PRIMARY KEY,
                role INTEGER DEFAULT 0
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS banned (
                tg_id INTEGER PRIMARY KEY,
                reason TEXT DEFAULT '',
                banned_at TEXT DEFAULT (datetime('now'))
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                tg_id INTEGER PRIMARY KEY,
                username TEXT,
                balance INTEGER DEFAULT 0,
                ref_code TEXT UNIQUE,
                referred_by TEXT,
                created_at TEXT DEFAULT (datetime('now'))
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tg_id INTEGER,
                amount INTEGER,
                type TEXT,
                comment TEXT DEFAULT '',
                created_at TEXT DEFAULT (datetime('now'))
            )
        """)
        await db.execute("CREATE INDEX IF NOT EXISTS idx_transactions_tgid ON transactions(tg_id)")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS promocodes (
                code TEXT PRIMARY KEY,
                discount_percent INTEGER DEFAULT 0,
                bonus_amount INTEGER DEFAULT 0,
                uses_left INTEGER DEFAULT 1,
                expires_at TEXT,
                created_at TEXT DEFAULT (datetime('now'))
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS promocode_usages (
                tg_id INTEGER,
                code TEXT,
                used_at TEXT DEFAULT (datetime('now')),
                PRIMARY KEY (tg_id, code)
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS warns (
                tg_id INTEGER,
                chat_id INTEGER,
                reason TEXT,
                created_at TEXT DEFAULT (datetime('now')),
                PRIMARY KEY(tg_id, chat_id, created_at)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS mystats_log (
                tg_id INTEGER,
                first_name TEXT,
                chat_id INTEGER,
                created_at TEXT DEFAULT (datetime('now'))
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS donate_queue (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_code TEXT UNIQUE,
                tg_id INTEGER,
                game TEXT,
                product_id INTEGER,
                email TEXT,
                status TEXT DEFAULT 'waiting_payment',
                items TEXT,
                total INTEGER,
                code_2fa TEXT,
                attempts INTEGER DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now'))
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS worker_log (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                order_code TEXT,
                event      TEXT,
                detail     TEXT,
                created_at TEXT DEFAULT (datetime('now'))
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS processed_payments (
                transaction_id TEXT NOT NULL,
                status         TEXT NOT NULL,
                payload        TEXT,
                processed_at   TEXT DEFAULT (datetime('now')),
                PRIMARY KEY (transaction_id, status)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS support_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tg_id INTEGER NOT NULL,
                text TEXT NOT NULL,
                sender TEXT DEFAULT 'user',
                read INTEGER DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now'))
            )
        """)
        await db.execute("CREATE INDEX IF NOT EXISTS idx_support_tgid ON support_messages(tg_id)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_support_tgid_time ON support_messages(tg_id, created_at)")
        await db.commit()

        # --- customer_email migration ---
        try:
            await db.execute("ALTER TABLE orders ADD COLUMN customer_email TEXT DEFAULT ''")
            await db.commit()
        except Exception:
            pass
        # --- topup_intents table ---
        try:
            await db.execute("""CREATE TABLE IF NOT EXISTS topup_intents (
                transaction_id TEXT PRIMARY KEY,
                tg_id INTEGER NOT NULL,
                amount INTEGER NOT NULL,
                status TEXT DEFAULT 'pending',
                created_at TEXT DEFAULT (datetime('now'))
            )""")
            await db.commit()
        except Exception:
            pass

async def get_products():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT id, name, price, old_price, discount, emoji, photo_path, active, category, badge FROM products WHERE active=1 ORDER BY price")
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]

async def get_product(pid):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM products WHERE id=?", (pid,))
        row = await cursor.fetchone()
        return dict(row) if row else None

async def add_product(name, price, old_price, discount, category="gems", badge=""):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "INSERT INTO products (name, price, old_price, discount, category, badge) VALUES (?,?,?,?,?,?)",
            (name, price, old_price, discount, category, badge)
        )
        await db.commit()
        return cursor.lastrowid

ALLOWED_PRODUCT_FIELDS = {"price", "old_price", "discount", "photo_path", "name", "active", "category", "badge"}

async def update_product(pid, **kwargs):
    kwargs = {k: v for k, v in kwargs.items() if k in ALLOWED_PRODUCT_FIELDS}
    if not kwargs:
        return False
    pairs = list(kwargs.items())
    fields = ", ".join(f"{k}=?" for k, v in pairs)
    values = [v for k, v in pairs] + [pid]
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(f"UPDATE products SET {fields} WHERE id=?", values)
        await db.commit()
        if cursor.rowcount == 0:
            return False
        return True

async def delete_product(pid):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("UPDATE products SET active=0 WHERE id=?", (pid,))
        await db.commit()
        return cursor.rowcount > 0

async def create_order(order_code, tg_id, tg_username, bs_id, items, total, customer_email="", status="new"):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO orders (order_code, tg_id, tg_username, bs_id, items, total, status, customer_email) VALUES (?,?,?,?,?,?,?,?)",
            (order_code, tg_id, tg_username, bs_id, items, total, status, customer_email)
        )
        await db.commit()

async def get_orders():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM orders ORDER BY created_at DESC LIMIT 50")
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]

async def get_order(order_code):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM orders WHERE order_code=?", (order_code,))
        row = await cursor.fetchone()
        return dict(row) if row else None

async def update_order_status(order_code, status):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("UPDATE orders SET status=? WHERE order_code=?", (status, order_code))
        await db.commit()
        return cursor.rowcount > 0

async def set_order_transaction_id(order_code, transaction_id):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE orders SET transaction_id=? WHERE order_code=?", (transaction_id, order_code))
        await db.commit()

async def get_order_by_transaction_id(transaction_id):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM orders WHERE transaction_id=?", (transaction_id,))
        row = await cursor.fetchone()
        return dict(row) if row else None

async def get_setting(key):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("SELECT value FROM settings WHERE key=?", (key,))
        row = await cursor.fetchone()
        return row[0] if row else None

async def set_setting(key, value):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, value))
        await db.commit()



import random, string

def _gen_ref_code():
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=8))

async def get_or_create_user(tg_id, username=None):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM users WHERE tg_id=?", (tg_id,))
        row = await cursor.fetchone()
        if row:
            if username and row['username'] != username:
                await db.execute("UPDATE users SET username=? WHERE tg_id=?", (username, tg_id))
                await db.commit()
            return dict(row)
        for _ in range(5):
            ref_code = _gen_ref_code()
            try:
                await db.execute("INSERT INTO users (tg_id, username, ref_code) VALUES (?,?,?)", (tg_id, username, ref_code))
                await db.commit()
                break
            except Exception:
                continue
        cursor = await db.execute("SELECT * FROM users WHERE tg_id=?", (tg_id,))
        return dict(await cursor.fetchone())

async def get_user(tg_id):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM users WHERE tg_id=?", (tg_id,))
        row = await cursor.fetchone()
        return dict(row) if row else None

async def add_transaction(tg_id, amount, type_, comment=''):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT INTO transactions (tg_id, amount, type, comment) VALUES (?,?,?,?)", (tg_id, amount, type_, comment))
        await db.execute("UPDATE users SET balance=balance+? WHERE tg_id=?", (amount, tg_id))
        await db.commit()

async def get_transactions(tg_id, limit=20):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM transactions WHERE tg_id=? ORDER BY created_at DESC LIMIT ?", (tg_id, limit))
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]

async def get_referrals(ref_code):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT tg_id, username, created_at FROM users WHERE referred_by=?", (ref_code,))
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]

async def apply_referral(tg_id, ref_code):
    """Atomic: only applies if referred_by is currently NULL. Returns True if applied."""
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("SELECT tg_id FROM users WHERE ref_code=?", (ref_code,))
        row = await cursor.fetchone()
        if not row or row[0] == tg_id:
            return False
        cursor2 = await db.execute(
            "UPDATE users SET referred_by=? WHERE tg_id=? AND (referred_by IS NULL OR referred_by='')",
            (ref_code, tg_id)
        )
        await db.commit()
        return cursor2.rowcount > 0

async def get_promocode(code):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM promocodes WHERE code=?", (code.upper(),))
        row = await cursor.fetchone()
        return dict(row) if row else None

async def is_promocode_available(code, tg_id):
    """Returns (promo_dict, error_str). error_str is None if ok."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM promocodes WHERE code=?", (code.upper(),))
        row = await cur.fetchone()
        if not row:
            return None, "Промокод не найден"
        promo = dict(row)
        # Check expiry
        if promo.get("expires_at"):
            from datetime import datetime
            try:
                if datetime.utcnow() > datetime.fromisoformat(promo["expires_at"]):
                    return None, "Промокод истёк"
            except:
                pass
        # Check uses — -1 means unlimited
        if promo["uses_left"] == 0:
            return None, "Промокод закончился"
        # Check if user already used it
        cur2 = await db.execute(
            "SELECT 1 FROM promocode_usages WHERE tg_id=? AND code=?", (tg_id, code.upper())
        )
        if await cur2.fetchone():
            return None, "Вы уже использовали этот промокод"
        return promo, None

async def use_promocode(code):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "UPDATE promocodes SET uses_left=uses_left-1 WHERE code=? AND uses_left > 0 AND uses_left != -1",
            (code.upper(),)
        )
        await db.commit()
        return cursor.rowcount > 0

async def create_promocode(code, discount_percent=0, bonus_amount=0, uses=1, expires_at=None):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT OR REPLACE INTO promocodes (code, discount_percent, bonus_amount, uses_left, expires_at) VALUES (?,?,?,?,?)",
            (code.upper(), discount_percent, bonus_amount, uses, expires_at))
        await db.commit()

async def ban_user(tg_id, reason=''):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT OR REPLACE INTO banned (tg_id, reason) VALUES (?,?)", (tg_id, reason))
        await db.commit()

async def unban_user(tg_id):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM banned WHERE tg_id=?", (tg_id,))
        await db.commit()

async def is_banned(tg_id):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("SELECT tg_id FROM banned WHERE tg_id=?", (tg_id,))
        return await cursor.fetchone() is not None

async def check_promo_usage(tg_id, code):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT 1 FROM promocode_usages WHERE tg_id=? AND code=?",
            (tg_id, code.upper())
        )
        return await cursor.fetchone() is not None

async def record_promo_usage(tg_id, code) -> bool:
    """Returns True if this is the first time (INSERT happened), False if already recorded."""
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "INSERT OR IGNORE INTO promocode_usages (tg_id, code) VALUES (?,?)",
            (tg_id, code.upper())
        )
        await db.commit()
        return cursor.rowcount > 0

async def get_user_orders(tg_id):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM orders WHERE tg_id=? ORDER BY created_at DESC",
            (tg_id,)
        )
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]

async def get_last_order_time(tg_id):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT created_at FROM orders WHERE tg_id=? ORDER BY created_at DESC LIMIT 1",
            (tg_id,)
        )
        row = await cursor.fetchone()
        return row[0] if row else None

async def get_banned_list():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT tg_id, reason, banned_at FROM banned ORDER BY banned_at DESC")
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]

async def delete_order(order_code):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("DELETE FROM orders WHERE order_code=?", (order_code,))
        await db.commit()
        return cursor.rowcount > 0

async def send_support_message(tg_id, text, sender='user'):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT INTO support_messages (tg_id, text, sender) VALUES (?,?,?)", (tg_id, text, sender))
        await db.commit()

async def get_support_messages(tg_id, limit=50):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM (SELECT * FROM support_messages WHERE tg_id=? ORDER BY created_at DESC LIMIT ?) ORDER BY created_at ASC", (tg_id, limit))
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]

async def get_support_chats():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("""
            SELECT s1.tg_id,
                   MAX(s1.created_at) as last_at,
                   SUM(CASE WHEN s1.sender='user' AND s1.read=0 THEN 1 ELSE 0 END) as unread,
                   (SELECT text FROM support_messages s2 WHERE s2.tg_id=s1.tg_id ORDER BY created_at DESC LIMIT 1) as last_text
            FROM support_messages s1
            GROUP BY s1.tg_id
            ORDER BY last_at DESC
        """)
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]

async def mark_support_read(tg_id):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE support_messages SET read=1 WHERE tg_id=? AND sender='user'", (tg_id,))
        await db.commit()

async def get_support_unread_count():
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("SELECT COUNT(*) FROM support_messages WHERE sender='user' AND read=0")
        row = await cursor.fetchone()
        return row[0] if row else 0

async def mark_payment_processed(transaction_id: str, status: str, payload: str = "") -> bool:
    """Returns True if newly inserted (not duplicate for this status), False if already processed."""
    async with aiosqlite.connect(DB_PATH) as db:
        try:
            await db.execute(
                "INSERT INTO processed_payments (transaction_id, status, payload) VALUES (?, ?, ?)",
                (transaction_id, status, payload)
            )
            await db.commit()
            return True
        except Exception:
            return False

async def get_user_by_ref_code(ref_code):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM users WHERE ref_code=?", (ref_code,))
        row = await cursor.fetchone()
        return dict(row) if row else None

async def count_confirmed_orders(tg_id):
    """How many paid orders does this user have (status notified_admin or done)."""
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT COUNT(*) FROM orders WHERE tg_id=? AND status IN ('notified_admin','done')",
            (tg_id,)
        )
        row = await cursor.fetchone()
        return row[0] if row else 0

async def is_new_user(tg_id):
    """True if user was created in the last 60 seconds (first /start)."""
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT created_at FROM users WHERE tg_id=?", (tg_id,)
        )
        row = await cursor.fetchone()
        if not row:
            return True
        from datetime import datetime, timedelta
        try:
            created = datetime.fromisoformat(row[0])
            return (datetime.utcnow() - created) < timedelta(seconds=60)
        except:
            return False

async def migrate_promocodes():
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("PRAGMA table_info(promocodes)")
        cols = [r[1] for r in await cursor.fetchall()]
        if "created_at" not in cols:
            await db.execute("ALTER TABLE promocodes ADD COLUMN created_at TEXT DEFAULT (datetime('now'))")
            await db.commit()



# === Audit-fix helpers ===

async def update_order_status_if(order_code: str, new_status: str, allowed_from) -> bool:
    """Guarded status transition. Returns True if updated, False if current status not in allowed_from."""
    placeholders = ",".join("?" * len(allowed_from))
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            f"UPDATE orders SET status=? WHERE order_code=? AND status IN ({placeholders})",
            (new_status, order_code, *allowed_from)
        )
        await db.commit()
        return cur.rowcount > 0


async def _ensure_topup_intents():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS topup_intents (
                transaction_id TEXT PRIMARY KEY,
                tg_id INTEGER NOT NULL,
                amount INTEGER NOT NULL,
                status TEXT DEFAULT 'pending',
                created_at TEXT DEFAULT (datetime('now'))
            )
        """)
        await db.commit()


async def create_topup_intent(transaction_id: str, tg_id: int, amount: int):
    await _ensure_topup_intents()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR REPLACE INTO topup_intents (transaction_id, tg_id, amount, status) VALUES (?,?,?, 'pending')",
            (transaction_id, tg_id, amount)
        )
        await db.commit()


async def consume_topup_intent(transaction_id: str):
    """Atomically claim a pending topup intent. Returns dict or None if not found / already consumed."""
    await _ensure_topup_intents()
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "UPDATE topup_intents SET status='consumed' WHERE transaction_id=? AND status='pending'",
            (transaction_id,)
        )
        if cur.rowcount == 0:
            return None
        cur = await db.execute("SELECT * FROM topup_intents WHERE transaction_id=?", (transaction_id,))
        row = await cur.fetchone()
        await db.commit()
        return dict(row) if row else None
