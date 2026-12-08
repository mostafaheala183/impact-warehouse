"""
IMPACT Warehouse System - Database Layer
Rule: Factory = Overhaul = Site Warehouse = Separate Account
Ledger-first architecture: movements is the single source of truth; stock is a rebuildable cache.
"""

import os
import sqlite3
import time
import uuid
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from werkzeug.security import generate_password_hash, check_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get("IMPACT_DB_PATH", os.path.join(BASE_DIR, "impact_warehouse.db"))

VALID_ROLES = ("admin", "manager", "accounts", "storekeeper")
FORBIDDEN_DEFAULT_PASSWORDS = ("admin123", "manager123", "accounts123", "keeper123")

IN_MOVEMENT_TYPES = ("RECEIVED", "TRANSFERRED", "RETURN_IN", "OPENING")
OUT_MOVEMENT_TYPES = ("TRANSFER_OUT", "RETURNED", "CONSUMED", "DAMAGED", "LOSS")
APPROVAL_ROLES = ("admin", "manager", "accounts")


def cairo_now():
    """الوقت الحالي بتوقيت القاهرة Africa/Cairo"""
    try:
        return datetime.now(ZoneInfo("Africa/Cairo"))
    except ZoneInfoNotFoundError:
        return datetime.now(timezone(timedelta(hours=2)))


def cairo_now_iso():
    return cairo_now().isoformat(timespec="seconds")


def get_db():
    db_path = os.environ.get("IMPACT_DB_PATH", DB)
    con = sqlite3.connect(db_path, timeout=30.0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL;")
    con.execute("PRAGMA busy_timeout=5000;")
    con.execute("PRAGMA foreign_keys=ON;")
    return con


def _generate_doc_no(prefix):
    ts = cairo_now().strftime("%Y%m%d%H%M%S")
    rand = uuid.uuid4().hex[:4].upper()
    return f"{prefix}-{ts}-{rand}"


def init_db():
    con = get_db()
    cur = con.cursor()

    cur.executescript("""
        CREATE TABLE IF NOT EXISTS warehouses (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            name          TEXT UNIQUE NOT NULL,
            type          TEXT NOT NULL,        -- MAIN | SITE
            factory       TEXT NOT NULL,
            overhaul_date TEXT NOT NULL DEFAULT '',
            is_main       INTEGER NOT NULL DEFAULT 0,
            status        TEXT NOT NULL DEFAULT 'OPEN', -- OPEN | CLOSING | CLOSED
            closed_at     TEXT,
            closed_by     INTEGER,
            created_at    TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS items (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            code           TEXT UNIQUE NOT NULL,
            name           TEXT NOT NULL,
            unit           TEXT NOT NULL,
            unit_cost      REAL NOT NULL DEFAULT 0,
            category       TEXT NOT NULL DEFAULT 'General',
            min_alert_qty  REAL NOT NULL DEFAULT 10,
            shelf_location TEXT NOT NULL DEFAULT '',
            cement_area    TEXT NOT NULL DEFAULT 'عام لكل الخطوط',
            is_active      INTEGER NOT NULL DEFAULT 1,
            void_reason    TEXT NOT NULL DEFAULT '',
            voided_by      INTEGER,
            voided_at      TEXT,
            created_at     TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS stock (
            warehouse_id INTEGER NOT NULL,
            item_id      INTEGER NOT NULL,
            qty          REAL    NOT NULL DEFAULT 0,
            PRIMARY KEY (warehouse_id, item_id),
            FOREIGN KEY (warehouse_id) REFERENCES warehouses(id),
            FOREIGN KEY (item_id)      REFERENCES items(id)
        );

        CREATE TABLE IF NOT EXISTS movements (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            warehouse_id INTEGER NOT NULL,
            item_id      INTEGER NOT NULL,
            type         TEXT    NOT NULL,   -- TRANSFERRED|TRANSFER_OUT|RETURNED|RETURN_IN|CONSUMED|DAMAGED|LOSS|RECEIVED|ADJUSTMENT
            direction    TEXT    NOT NULL DEFAULT 'IN', -- IN | OUT
            doc_no       TEXT    NOT NULL DEFAULT '',
            qty          REAL    NOT NULL,
            cost         REAL    NOT NULL DEFAULT 0,
            unit_cost    REAL    NOT NULL DEFAULT 0,
            date         TEXT    NOT NULL,
            note         TEXT    NOT NULL DEFAULT '',
            reason       TEXT    NOT NULL DEFAULT '',
            ref_no       TEXT    NOT NULL DEFAULT '',
            user_id      INTEGER,
            is_void      INTEGER NOT NULL DEFAULT 0,
            void_reason  TEXT    NOT NULL DEFAULT '',
            voided_by    INTEGER,
            voided_at    TEXT,
            is_backfill  INTEGER NOT NULL DEFAULT 0,
            approved_by  INTEGER,
            FOREIGN KEY (warehouse_id) REFERENCES warehouses(id),
            FOREIGN KEY (item_id)      REFERENCES items(id),
            FOREIGN KEY (user_id)      REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS users (
            id                    INTEGER PRIMARY KEY AUTOINCREMENT,
            username              TEXT UNIQUE NOT NULL,
            password_hash         TEXT NOT NULL,
            full_name             TEXT NOT NULL,
            role                  TEXT NOT NULL,  -- 'admin' | 'manager' | 'accounts' | 'storekeeper'
            assigned_warehouse_id INTEGER,
            must_change_password  INTEGER NOT NULL DEFAULT 0,
            created_at            TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (assigned_warehouse_id) REFERENCES warehouses(id)
        );

        CREATE TABLE IF NOT EXISTS price_history (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id    INTEGER NOT NULL,
            old_price  REAL    NOT NULL,
            new_price  REAL    NOT NULL,
            user_id    INTEGER,
            changed_at TEXT    NOT NULL,
            FOREIGN KEY (item_id) REFERENCES items(id),
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS login_attempts (
            attempt_key  TEXT PRIMARY KEY,
            fail_count   INTEGER NOT NULL DEFAULT 0,
            window_start REAL    NOT NULL DEFAULT 0,
            locked_until REAL    NOT NULL DEFAULT 0,
            updated_at   TEXT    NOT NULL
        );

        CREATE TABLE IF NOT EXISTS suppliers (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            code       TEXT UNIQUE NOT NULL,
            name       TEXT NOT NULL,
            phone      TEXT NOT NULL DEFAULT '',
            email      TEXT NOT NULL DEFAULT '',
            address    TEXT NOT NULL DEFAULT '',
            notes      TEXT NOT NULL DEFAULT '',
            active     INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS purchase_invoices (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            supplier_invoice_no TEXT    NOT NULL,
            supplier_id         INTEGER NOT NULL,
            warehouse_id        INTEGER NOT NULL,
            invoice_date        TEXT    NOT NULL,
            total_amount        REAL    NOT NULL DEFAULT 0,
            status              TEXT    NOT NULL DEFAULT 'draft', -- draft | received | cancelled
            created_by          INTEGER,
            received_by         INTEGER,
            received_at         TEXT,
            receive_doc_no      TEXT    NOT NULL DEFAULT '',
            notes               TEXT    NOT NULL DEFAULT '',
            created_at          TEXT    NOT NULL,
            FOREIGN KEY (supplier_id)  REFERENCES suppliers(id),
            FOREIGN KEY (warehouse_id) REFERENCES warehouses(id),
            FOREIGN KEY (created_by)   REFERENCES users(id),
            FOREIGN KEY (received_by)  REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS purchase_invoice_lines (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id INTEGER NOT NULL,
            item_id    INTEGER NOT NULL,
            qty        REAL    NOT NULL,
            unit_cost  REAL    NOT NULL DEFAULT 0,
            line_total REAL    NOT NULL DEFAULT 0,
            FOREIGN KEY (invoice_id) REFERENCES purchase_invoices(id),
            FOREIGN KEY (item_id)    REFERENCES items(id)
        );
    """)

    # ترقية الجداول القديمة بأمان
    migrations = [
        ("items", "min_alert_qty", "REAL NOT NULL DEFAULT 10"),
        ("items", "shelf_location", "TEXT NOT NULL DEFAULT ''"),
        ("items", "cement_area", "TEXT NOT NULL DEFAULT 'عام لكل الخطوط'"),
        ("items", "is_active", "INTEGER NOT NULL DEFAULT 1"),
        ("items", "void_reason", "TEXT NOT NULL DEFAULT ''"),
        ("items", "voided_by", "INTEGER"),
        ("items", "voided_at", "TEXT"),
        ("users", "must_change_password", "INTEGER NOT NULL DEFAULT 0"),
        ("users", "assigned_warehouse_id", "INTEGER"),
        ("warehouses", "status", "TEXT NOT NULL DEFAULT 'OPEN'"),
        ("warehouses", "closed_at", "TEXT"),
        ("warehouses", "closed_by", "INTEGER"),
        ("movements", "direction", "TEXT NOT NULL DEFAULT 'IN'"),
        ("movements", "doc_no", "TEXT NOT NULL DEFAULT ''"),
        ("movements", "reason", "TEXT NOT NULL DEFAULT ''"),
        ("movements", "user_id", "INTEGER"),
        ("movements", "is_void", "INTEGER NOT NULL DEFAULT 0"),
        ("movements", "void_reason", "TEXT NOT NULL DEFAULT ''"),
        ("movements", "voided_by", "INTEGER"),
        ("movements", "voided_at", "TEXT"),
        ("movements", "is_backfill", "INTEGER NOT NULL DEFAULT 0"),
        ("movements", "approved_by", "INTEGER"),
        ("login_attempts", "window_start", "REAL NOT NULL DEFAULT 0"),
        ("purchase_invoices", "receive_doc_no", "TEXT NOT NULL DEFAULT ''"),
    ]
    for tbl, col, definition in migrations:
        try:
            cur.execute(f"ALTER TABLE {tbl} ADD COLUMN {col} {definition};")
        except sqlite3.OperationalError:
            pass

    # إنشاء الفهارس بعد ترقية الأعمدة لضمان التوافق مع قواعد البيانات القديمة
    cur.execute("CREATE INDEX IF NOT EXISTS idx_movements_wh_item_date ON movements (warehouse_id, item_id, date);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_movements_doc_no ON movements (doc_no);")

    # المستودع الرئيسي الدائم
    cur.execute("""
        INSERT OR IGNORE INTO warehouses (id, name, type, factory, overhaul_date, is_main, status)
        VALUES (1, 'IMPACT HQ - Main Warehouse', 'MAIN', 'HQ', '', 1, 'OPEN')
    """)

    # الحسابات الافتراضية (تُجبر على تغيير كلمة المرور عند أول دخول)
    default_users = [
        ('admin', 'admin123', 'مدير النظام (الأدمن)', 'admin'),
        ('manager', 'manager123', 'المدير العام (التقارير التنفيذية)', 'manager'),
        ('accounts', 'accounts123', 'قسم الحسابات والتكاليف', 'accounts'),
        ('keeper', 'keeper123', 'أمين المستودع (الجرد والعمليات)', 'storekeeper'),
    ]
    for u, raw_pw, fn, r in default_users:
        cur.execute(
            "INSERT OR IGNORE INTO users (username, password_hash, full_name, role, must_change_password) VALUES (?,?,?,?,1)",
            (u, generate_password_hash(raw_pw), fn, r)
        )
        existing = cur.execute("SELECT id, password_hash FROM users WHERE username=?", (u,)).fetchone()
        if existing and check_password_hash(existing["password_hash"], raw_pw):
            cur.execute("UPDATE users SET must_change_password=1 WHERE id=?", (existing["id"],))

    # تعبئة لمرة واحدة لعمود receive_doc_no للفواتير المستلمة قبل إضافة العمود
    legacy_received = cur.execute("""
        SELECT id, supplier_invoice_no, warehouse_id
        FROM purchase_invoices
        WHERE status = 'received' AND (receive_doc_no IS NULL OR TRIM(receive_doc_no) = '')
    """).fetchall()
    for inv in legacy_received:
        matched = cur.execute("""
            SELECT doc_no FROM movements
            WHERE warehouse_id = ? AND type = 'RECEIVED' AND is_void = 0
              AND ref_no = ? AND doc_no != ''
            ORDER BY CASE WHEN doc_no LIKE 'PINV-%' THEN 0 ELSE 1 END, id DESC
            LIMIT 1
        """, (inv["warehouse_id"], inv["supplier_invoice_no"])).fetchone()
        if matched:
            cur.execute(
                "UPDATE purchase_invoices SET receive_doc_no=? WHERE id=?",
                (matched["doc_no"], inv["id"])
            )

    con.commit()
    con.close()


# ─── المستخدمين وإدارة الصلاحيات ──────────────────────────────────────────

def find_users_with_default_passwords():
    """
    فحص المستخدمين الذين ما زالوا على كلمة مرور افتراضية بدون تفعيل إجبار التغيير (must_change_password=0).
    الحسابات التي عليها must_change_password=1 تُجبر على التغيير عند أول دخول فلا تمنع إقلاع النظام.
    """
    con = get_db()
    rows = con.execute("SELECT id, username, password_hash, must_change_password FROM users").fetchall()
    con.close()
    offending = []
    for r in rows:
        if r["must_change_password"]:
            continue
        for default_pw in FORBIDDEN_DEFAULT_PASSWORDS:
            if check_password_hash(r["password_hash"], default_pw):
                offending.append(r["username"])
                break
    return offending


def assert_no_default_passwords():
    """منع إقلاع النظام إذا كان أي مستخدم على كلمة مرور افتراضية بدون must_change_password=1"""
    offending = find_users_with_default_passwords()
    if offending:
        users_list = ", ".join(offending)
        raise RuntimeError(
            f"[SECURITY BOOT BLOCK] لا يمكن تشغيل النظام! المستخدمون التاليون على كلمات مرور افتراضية "
            f"مع must_change_password=0: {users_list}. "
            f"استخدم `python set_password.py <username>` لتغيير كلمة المرور أولاً."
        )


# ─── قفل الدخول المخزن في الداتابيز (مشترك بين كل workers) ───────────────────

LOGIN_USER_MAX_ATTEMPTS = 5
LOGIN_USERNAME_GLOBAL_MAX_ATTEMPTS = 20
LOGIN_IP_MAX_ATTEMPTS = 50
LOGIN_LOCKOUT_SECONDS = 15 * 60


def _login_keys(ip: str, username: str):
    clean_ip = (ip or "unknown").strip()
    clean_user = (username or "").strip().lower()
    keys = []
    if clean_user:
        keys.append((f"user:{clean_ip}:{clean_user}", LOGIN_USER_MAX_ATTEMPTS, "user_ip"))
        keys.append((f"user_global:{clean_user}", LOGIN_USERNAME_GLOBAL_MAX_ATTEMPTS, "user_global"))
    keys.append((f"ip:{clean_ip}", LOGIN_IP_MAX_ATTEMPTS, "ip"))
    return keys


def check_login_lockout_info(ip: str, username: str) -> dict:
    """إرجاع تفاصيل القفل النشط: الثواني المتبقية والسبب الحقيقي (user_ip / user_global / ip)"""
    now = time.time()
    con = get_db()
    best_remaining = 0
    best_reason = None
    for key, _, reason_code in _login_keys(ip, username):
        row = con.execute("SELECT locked_until FROM login_attempts WHERE attempt_key=?", (key,)).fetchone()
        if row and row["locked_until"] > now:
            rem = int(row["locked_until"] - now)
            if rem > best_remaining:
                best_remaining = rem
                best_reason = reason_code
    con.close()
    return {"remaining": best_remaining, "reason": best_reason}


def check_login_lockout(ip: str, username: str) -> int:
    """إرجاع عدد الثواني المتبقية للقفل (0 إذا لم يكن مقفولاً)"""
    return check_login_lockout_info(ip, username)["remaining"]


def record_login_failure_info(ip: str, username: str) -> dict:
    """تسجيل محاولة دخول فاشلة في SQLite على 3 عدادات وإرجاع تفاصيل القفل والسبب الحقيقي"""
    now = time.time()
    now_iso = cairo_now_iso()
    con = get_db()
    cur = con.cursor()
    best_remaining = 0
    best_reason = None
    for key, max_attempts, reason_code in _login_keys(ip, username):
        row = cur.execute(
            "SELECT fail_count, window_start, locked_until FROM login_attempts WHERE attempt_key=?",
            (key,)
        ).fetchone()
        if row:
            count = row["fail_count"]
            win_start = row["window_start"] or now
            locked_until = row["locked_until"]
            if locked_until <= now and (count >= max_attempts or (now - win_start) > LOGIN_LOCKOUT_SECONDS):
                count = 0
                win_start = now
                locked_until = 0.0
        else:
            count = 0
            win_start = now
            locked_until = 0.0

        count += 1
        if count >= max_attempts:
            locked_until = now + LOGIN_LOCKOUT_SECONDS
            rem = int(locked_until - now)
            if rem > best_remaining:
                best_remaining = rem
                best_reason = reason_code

        cur.execute(
            """
            INSERT INTO login_attempts (attempt_key, fail_count, window_start, locked_until, updated_at)
            VALUES (?,?,?,?,?)
            ON CONFLICT(attempt_key) DO UPDATE SET
                fail_count=excluded.fail_count,
                window_start=excluded.window_start,
                locked_until=excluded.locked_until,
                updated_at=excluded.updated_at
            """,
            (key, count, win_start, locked_until, now_iso)
        )
    con.commit()
    con.close()
    return {"remaining": best_remaining, "reason": best_reason}


def record_login_failure(ip: str, username: str) -> int:
    return record_login_failure_info(ip, username)["remaining"]


def clear_login_failures(ip: str, username: str):
    """تصفير العدادات الثلاثة (username+IP، username العالمي، IP) بعد أي دخول ناجح"""
    clean_ip = (ip or "unknown").strip()
    clean_user = (username or "").strip().lower()
    con = get_db()
    if clean_user:
        con.execute("DELETE FROM login_attempts WHERE attempt_key=?", (f"user:{clean_ip}:{clean_user}",))
        con.execute("DELETE FROM login_attempts WHERE attempt_key=?", (f"user_global:{clean_user}",))
    con.execute("DELETE FROM login_attempts WHERE attempt_key=?", (f"ip:{clean_ip}",))
    con.commit()
    con.close()


def authenticate_user(username, password):
    con = get_db()
    user = con.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    con.close()
    if user and check_password_hash(user["password_hash"], password):
        return dict(user)
    return None


def get_user_by_id(uid):
    con = get_db()
    user = con.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    con.close()
    return dict(user) if user else None


def get_all_users():
    con = get_db()
    users = con.execute("""
        SELECT u.id, u.username, u.full_name, u.role, u.assigned_warehouse_id,
               u.must_change_password, u.created_at,
               COALESCE(w.name, '') AS assigned_warehouse_name
        FROM users u
        LEFT JOIN warehouses w ON w.id = u.assigned_warehouse_id
        ORDER BY u.id
    """).fetchall()
    con.close()
    return [dict(u) for u in users]


def add_user(username, password, full_name, role, must_change_password=1, assigned_warehouse_id=None):
    if role not in VALID_ROLES:
        raise ValueError(f"دور غير صالح: {role}")
    if assigned_warehouse_id is not None and int(assigned_warehouse_id) == 1:
        raise ValueError("لا يمكن ربط أمين المخزن بالمستودع الرئيسي.")
    con = get_db()
    p_hash = generate_password_hash(password)
    con.execute(
        "INSERT INTO users (username, password_hash, full_name, role, must_change_password, assigned_warehouse_id) VALUES (?,?,?,?,?,?)",
        (username, p_hash, full_name, role, int(bool(must_change_password)), assigned_warehouse_id)
    )
    con.commit()
    con.close()


def assign_user_warehouse(uid, warehouse_id):
    if warehouse_id is not None and int(warehouse_id) == 1:
        raise ValueError("لا يمكن ربط أمين المخزن بالمستودع الرئيسي.")
    con = get_db()
    con.execute("UPDATE users SET assigned_warehouse_id=? WHERE id=?", (warehouse_id, uid))
    con.commit()
    con.close()


def update_user_password(uid, new_password, must_change_password=0):
    con = get_db()
    p_hash = generate_password_hash(new_password)
    con.execute(
        "UPDATE users SET password_hash=?, must_change_password=? WHERE id=?",
        (p_hash, int(bool(must_change_password)), uid)
    )
    con.commit()
    con.close()


def delete_user(uid):
    con = get_db()
    con.execute("DELETE FROM users WHERE id=? AND username != 'admin'", (uid,))
    con.commit()
    con.close()


# ─── المستودعات ─────────────────────────────────────────────────────────────

def create_site_warehouse(factory_name: str, overhaul_date: str) -> int:
    con = get_db()
    cur = con.cursor()
    name = f"{factory_name} - {overhaul_date}"
    cur.execute(
        "INSERT INTO warehouses (name, type, factory, overhaul_date, is_main, status) "
        "VALUES (?,?,?,?,0,'OPEN')",
        (name, 'SITE', factory_name, overhaul_date)
    )
    wid = cur.lastrowid
    con.commit()
    con.close()
    return wid


def get_warehouses(wtype=None):
    con = get_db()
    if wtype:
        rows = con.execute("SELECT * FROM warehouses WHERE type=? ORDER BY id", (wtype,)).fetchall()
    else:
        rows = con.execute("SELECT * FROM warehouses ORDER BY id").fetchall()
    con.close()
    return rows


def get_warehouse(wid):
    con = get_db()
    row = con.execute("SELECT * FROM warehouses WHERE id=?", (wid,)).fetchone()
    con.close()
    return row


def get_site_warehouse(factory_name, overhaul_date):
    con = get_db()
    row = con.execute("SELECT * FROM warehouses WHERE factory=? AND overhaul_date=?", (factory_name, overhaul_date)).fetchone()
    con.close()
    return row


def update_warehouse(wid, factory_name, overhaul_date):
    """تعديل بيانات مستودع فرعي (الاسم وتاريخ الأوفرهول)"""
    if wid == 1:
        return False
    con = get_db()
    name = f"{factory_name} - {overhaul_date}"
    con.execute(
        "UPDATE warehouses SET name=?, factory=?, overhaul_date=? WHERE id=? AND is_main=0",
        (name, factory_name, overhaul_date, wid)
    )
    con.commit()
    con.close()
    return True


def delete_warehouse(wid):
    """ممنوع حذف المستودعات حفاظاً على سجل الحركات والتدقيق"""
    return {"ok": False, "msg": "ممنوع حذف المستودعات. يمكن إقفال العمرة فقط حفاظاً على السجل."}


VALID_WAREHOUSE_STATUSES = ("OPEN", "CLOSING", "CLOSED")
ALLOWED_STATUS_TRANSITIONS = {
    "OPEN": ("CLOSING",),
    "CLOSING": ("CLOSED",),
    "CLOSED": (),
}


def _check_warehouse_writable(cur, wid: int, allow_closing: bool = True):
    """التحقق الإلزامي من حالة المستودع قبل كتابة أي حركة بدون استثناء"""
    wh = cur.execute("SELECT id, is_main, status FROM warehouses WHERE id=?", (wid,)).fetchone()
    if not wh:
        return {"ok": False, "msg": f"المستودع #{wid} غير موجود."}
    status = wh["status"] or "OPEN"
    if status == "CLOSED":
        return {"ok": False, "msg": "المستودع مقفول نهائياً (CLOSED) وممنوع كتابة أو إلغاء أي حركة عليه."}
    if not allow_closing and status == "CLOSING":
        return {"ok": False, "msg": "المستودع في حالة جاري الإقفال (CLOSING) ولا يسمح بهذه العملية."}
    return {"ok": True, "warehouse": wh}


def set_warehouse_status(wid: int, new_status: str, user_id=None) -> dict:
    """إدارة دورة حياة مخزن العمرة بصرامة: OPEN -> CLOSING -> CLOSED فقط (CLOSED نهائي)"""
    if wid == 1:
        return {"ok": False, "msg": "لا يمكن تغيير حالة المستودع الرئيسي (IMPACT HQ)."}
    new_status = (new_status or "").upper()
    if new_status not in VALID_WAREHOUSE_STATUSES:
        return {"ok": False, "msg": f"حالة غير صالحة: {new_status}"}

    con = get_db()
    cur = con.cursor()
    wh = cur.execute("SELECT * FROM warehouses WHERE id=? AND is_main=0", (wid,)).fetchone()
    if not wh:
        con.close()
        return {"ok": False, "msg": "المستودع الفرعي غير موجود."}

    current = wh["status"] or "OPEN"
    allowed_next = ALLOWED_STATUS_TRANSITIONS.get(current, ())
    if new_status not in allowed_next:
        con.close()
        return {
            "ok": False,
            "msg": f"انتقال الحالة غير مسموح: من {current} إلى {new_status}. الانتقالات المسموحة فقط: OPEN -> CLOSING -> CLOSED."
        }

    if new_status == "CLOSED":
        cur.execute(
            "UPDATE warehouses SET status='CLOSED', closed_at=?, closed_by=? WHERE id=?",
            (cairo_now_iso(), user_id, wid)
        )
    else:
        cur.execute("UPDATE warehouses SET status=? WHERE id=?", (new_status, wid))

    con.commit()
    con.close()
    labels = {"OPEN": "مفتوح", "CLOSING": "جاري الإقفال", "CLOSED": "مقفول"}
    return {"ok": True, "msg": f"تم تغيير حالة العمرة إلى: {labels[new_status]} ({new_status})", "status": new_status}


# ─── الأصناف ومولد الأكواد ───────────────────────────────────────────────────

def generate_smart_code(category_code="TLS", area_code="GEN", tool_code="AGR"):
    con = get_db()
    c = (category_code or "TLS").strip().upper()
    a = (area_code or "GEN").strip().upper()
    t = (tool_code or "AGR").strip().upper()
    prefix = f"{c}-{a}-{t}"

    rows = con.execute("SELECT code FROM items WHERE code LIKE ?", (f"{prefix}-%",)).fetchall()
    con.close()

    max_num = 0
    for r in rows:
        parts = r["code"].split("-")
        if len(parts) >= 4 and parts[-1].isdigit():
            num = int(parts[-1])
            if num > max_num:
                max_num = num
    next_num = max_num + 1
    return f"{prefix}-{next_num:03d}"


def add_item(code, name, unit, unit_cost, category="General", min_alert_qty=10, shelf_location="", cement_area="عام لكل الخطوط"):
    con = get_db()
    con.execute(
        "INSERT INTO items (code, name, unit, unit_cost, category, min_alert_qty, shelf_location, cement_area, is_active) VALUES (?,?,?,?,?,?,?,?,1)",
        (code, name, unit, unit_cost, category, min_alert_qty, shelf_location, cement_area)
    )
    con.commit()
    con.close()


def get_items(include_inactive=False):
    con = get_db()
    if include_inactive:
        rows = con.execute("SELECT * FROM items ORDER BY name").fetchall()
    else:
        rows = con.execute("SELECT * FROM items WHERE is_active=1 ORDER BY name").fetchall()
    con.close()
    return rows


def get_item(iid):
    con = get_db()
    row = con.execute("SELECT * FROM items WHERE id=?", (iid,)).fetchone()
    con.close()
    return row


def update_item(iid, code, name, unit, unit_cost=None, category="General", min_alert_qty=10, shelf_location="", cement_area="عام لكل الخطوط", user_id=None):
    con = get_db()
    cur = con.cursor()
    if unit_cost is None:
        cur.execute(
            "UPDATE items SET code=?, name=?, unit=?, category=?, min_alert_qty=?, shelf_location=?, cement_area=? WHERE id=?",
            (code, name, unit, category, min_alert_qty, shelf_location, cement_area, iid)
        )
    else:
        existing = cur.execute("SELECT unit_cost FROM items WHERE id=?", (iid,)).fetchone()
        old_price = float(existing["unit_cost"]) if existing else 0.0
        new_price = float(unit_cost)
        cur.execute(
            "UPDATE items SET code=?, name=?, unit=?, unit_cost=?, category=?, min_alert_qty=?, shelf_location=?, cement_area=? WHERE id=?",
            (code, name, unit, new_price, category, min_alert_qty, shelf_location, cement_area, iid)
        )
        if existing and abs(new_price - old_price) > 1e-6:
            cur.execute(
                "INSERT INTO price_history (item_id, old_price, new_price, user_id, changed_at) VALUES (?,?,?,?,?)",
                (iid, old_price, new_price, user_id, cairo_now_iso())
            )
    con.commit()
    con.close()


def get_price_history(item_id=None):
    con = get_db()
    if item_id:
        rows = con.execute("""
            SELECT ph.*, i.code, i.name AS item_name, COALESCE(u.full_name, '—') AS user_full_name
            FROM price_history ph
            JOIN items i ON i.id = ph.item_id
            LEFT JOIN users u ON u.id = ph.user_id
            WHERE ph.item_id = ?
            ORDER BY ph.id DESC
        """, (item_id,)).fetchall()
    else:
        rows = con.execute("""
            SELECT ph.*, i.code, i.name AS item_name, COALESCE(u.full_name, '—') AS user_full_name
            FROM price_history ph
            JOIN items i ON i.id = ph.item_id
            LEFT JOIN users u ON u.id = ph.user_id
            ORDER BY ph.id DESC
            LIMIT 200
        """).fetchall()
    con.close()
    return [dict(r) for r in rows]


def void_item(iid, reason="إلغاء / إيقاف الصنف", user_id=None):
    """إلغاء/أرشفة الصنف بدون حذفه من السجل (الحفاظ على كافة الحركات التاريخية)"""
    reason_clean = (reason or "").strip() or "إيقاف الصنف"
    con = get_db()
    con.execute(
        "UPDATE items SET is_active=0, void_reason=?, voided_by=?, voided_at=? WHERE id=?",
        (reason_clean, user_id, cairo_now_iso(), iid)
    )
    con.commit()
    con.close()
    return {"ok": True, "msg": "تم إيقاف/إلغاء الصنف مع الاحتفاظ بكامل سجله التاريخي."}


def delete_item(iid, reason="إلغاء الصنف", user_id=None):
    """الحذف النهائي ممنوع؛ يتم تحويله إلى void/أرشفة مع سبب"""
    return void_item(iid, reason=reason, user_id=user_id)


# ─── إعادة بناء الأرصدة من السجل (Stock Cache from Movements Ledger) ─────────

def _movement_signed_delta(mtype, qty, direction="IN"):
    """حساب أثر الحركة على رصيد المخزن"""
    if mtype == "ADJUSTMENT":
        return float(qty)
    if mtype in IN_MOVEMENT_TYPES:
        return abs(float(qty))
    if mtype in OUT_MOVEMENT_TYPES:
        return -abs(float(qty))
    return abs(float(qty)) if direction == "IN" else -abs(float(qty))


def _sync_stock_pair(cur, warehouse_id, item_id):
    """إعادة حساب cache الرصيد لمخزن وصنف محدد من جدول movements غير الملغاة"""
    rows = cur.execute(
        "SELECT type, direction, qty FROM movements WHERE warehouse_id=? AND item_id=? AND is_void=0",
        (warehouse_id, item_id)
    ).fetchall()
    total = 0.0
    for r in rows:
        total += _movement_signed_delta(r["type"], r["qty"], r["direction"])
    cur.execute(
        "INSERT INTO stock (warehouse_id, item_id, qty) VALUES (?,?,?) "
        "ON CONFLICT(warehouse_id, item_id) DO UPDATE SET qty=?",
        (warehouse_id, item_id, total, total)
    )
    return total


def get_warehouse_stock_totals(con=None):
    """إرجاع مجموع الكميات الحالية لكل مخزن في جدول stock (للمقارنة قبل وبعد rebuild_stock)"""
    own_con = con is None
    if own_con:
        con = get_db()
    rows = con.execute("""
        SELECT w.id, w.name, COALESCE(SUM(s.qty), 0) AS total_qty
        FROM warehouses w
        LEFT JOIN stock s ON s.warehouse_id = w.id
        GROUP BY w.id
        ORDER BY w.id
    """).fetchall()
    if own_con:
        con.close()
    return [dict(r) for r in rows]


def count_unlinked_legacy_movements(con=None):
    """عدّ سطور TRANSFERRED و RETURNED القديمة غير المربوطة بسطر مقابل على المستودع الرئيسي"""
    own_con = con is None
    if own_con:
        con = get_db()
    unlinked_transfers = con.execute("""
        SELECT COUNT(*) FROM movements m
        WHERE m.type = 'TRANSFERRED'
          AND m.warehouse_id != 1
          AND m.is_void = 0
          AND m.is_backfill = 0
          AND (
              m.doc_no IS NULL OR TRIM(m.doc_no) = ''
              OR NOT EXISTS (
                  SELECT 1 FROM movements p
                  WHERE p.warehouse_id = 1
                    AND p.type = 'TRANSFER_OUT'
                    AND p.doc_no = m.doc_no
                    AND p.is_void = 0
              )
          )
    """).fetchone()[0]

    unlinked_returns = con.execute("""
        SELECT COUNT(*) FROM movements m
        WHERE m.type = 'RETURNED'
          AND m.warehouse_id != 1
          AND m.is_void = 0
          AND m.is_backfill = 0
          AND (
              m.doc_no IS NULL OR TRIM(m.doc_no) = ''
              OR NOT EXISTS (
                  SELECT 1 FROM movements p
                  WHERE p.warehouse_id = 1
                    AND p.type = 'RETURN_IN'
                    AND p.doc_no = m.doc_no
                    AND p.is_void = 0
              )
          )
    """).fetchone()[0]

    if own_con:
        con.close()
    return {
        "unlinked_transfers": int(unlinked_transfers),
        "unlinked_returns": int(unlinked_returns),
        "total": int(unlinked_transfers + unlinked_returns),
    }


def rebuild_stock(con=None):
    """إعادة بناء جدول stock بالكامل من جدول movements غير الملغاة مع منع التشغيل قبل migrate_legacy_ledger"""
    own_con = con is None
    if own_con:
        con = get_db()

    unlinked = count_unlinked_legacy_movements(con)
    if unlinked["total"] > 0:
        if own_con:
            con.close()
        raise RuntimeError(
            f"لا يمكن تشغيل rebuild_stock! يوجد {unlinked['total']} حركة قديمة غير مربوطة "
            f"(تحويلات: {unlinked['unlinked_transfers']}، مرتجعات: {unlinked['unlinked_returns']}). "
            f"يرجى تشغيل `python migrate_legacy_ledger.py` أولاً."
        )

    cur = con.cursor()
    before = get_warehouse_stock_totals(con)

    rows = cur.execute(
        "SELECT warehouse_id, item_id, type, direction, qty FROM movements WHERE is_void=0 ORDER BY id"
    ).fetchall()

    balances = {}
    for r in rows:
        key = (r["warehouse_id"], r["item_id"])
        balances[key] = balances.get(key, 0.0) + _movement_signed_delta(r["type"], r["qty"], r["direction"])

    cur.execute("DELETE FROM stock")
    for (wid, iid), qty in balances.items():
        cur.execute(
            "INSERT INTO stock (warehouse_id, item_id, qty) VALUES (?,?,?)",
            (wid, iid, round(qty, 6))
        )

    after = get_warehouse_stock_totals(con)
    if own_con:
        con.commit()
        con.close()
    return {
        "rows_written": len(balances),
        "movements_processed": len(rows),
        "before": before,
        "after": after,
    }


# ─── المخزون والجرد والتسويات ───────────────────────────────────────────────

def _insert_received_movement(cur, warehouse_id, item_id, qty, unit_cost, reason_text, ref_no="", user_id=None, doc_no=None):
    """دالة موحدة لتسجيل حركة RECEIVED (IN) على أي مخزن قابل للكتابة وتحديث الكاش من الليدجر"""
    chk = _check_warehouse_writable(cur, warehouse_id, allow_closing=False)
    if not chk["ok"]:
        raise ValueError(chk["msg"])
    dno = doc_no or _generate_doc_no("REC")
    uc = float(unit_cost)
    q = float(qty)
    cur.execute(
        "INSERT INTO movements (warehouse_id, item_id, type, direction, doc_no, qty, cost, unit_cost, date, note, reason, ref_no, user_id) "
        "VALUES (?, ?, 'RECEIVED', 'IN', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (warehouse_id, item_id, dno, q, round(q * uc, 2), uc, cairo_now_iso(), reason_text, reason_text, ref_no, user_id)
    )
    mid = cur.lastrowid
    _sync_stock_pair(cur, warehouse_id, item_id)
    return mid


def add_to_main_stock(item_id, qty, ref_no="", user_id=None, reason=""):
    reason_text = (reason or "").strip()
    if not reason_text:
        raise ValueError("سبب الاستلام إجباري ولا يمكن تركه فارغاً.")
    con = get_db()
    cur = con.cursor()
    item_row = cur.execute("SELECT unit_cost FROM items WHERE id=?", (item_id,)).fetchone()
    if not item_row:
        con.close()
        raise ValueError("الصنف غير موجود.")
    try:
        mid = _insert_received_movement(
            cur, 1, item_id, qty, float(item_row["unit_cost"]),
            reason_text=reason_text, ref_no=ref_no, user_id=user_id
        )
        con.commit()
    finally:
        con.close()
    return mid


def warehouse_has_opening_inventory(warehouse_id: int) -> bool:
    con = get_db()
    cnt = con.execute(
        "SELECT COUNT(*) FROM movements WHERE warehouse_id=? AND type='OPENING' AND is_void=0",
        (warehouse_id,)
    ).fetchone()[0]
    con.close()
    return cnt > 0


def record_opening_inventory(warehouse_id: int, lines: list, user_id=None, reason="", ref_no="", approved_by=None, doc_date=None) -> dict:
    """
    مستند جرد افتتاحي (OPENING):
    - نوع حركة منفصل (OPENING / IN) غير داخل في الفاقد ولا في التسويات.
    - مسموح مرة واحدة مباشرة لكل مخزن.
    - أي جرد افتتاحي ثانٍ على نفس المخزن يحتاج اعتماد (admin/manager/accounts).
    """
    reason_text = (reason or "").strip()
    if not reason_text:
        return {"ok": False, "msg": "سبب الجرد الافتتاحي إجباري ولا يمكن تركه فارغاً."}
    if not lines:
        return {"ok": False, "msg": "يجب إدخال صنف واحد على الأقل في مستند الجرد الافتتاحي."}
    if int(warehouse_id) == 1:
        return {"ok": False, "msg": "ممنوع تسجيل جرد افتتاحي على المستودع الرئيسي (IMPACT HQ) لأي دور."}

    con = get_db()
    cur = con.cursor()

    chk = _check_warehouse_writable(cur, warehouse_id, allow_closing=False)
    if not chk["ok"]:
        con.close()
        return chk
    if chk["warehouse"]["is_main"]:
        con.close()
        return {"ok": False, "msg": "ممنوع تسجيل جرد افتتاحي على المستودع الرئيسي (IMPACT HQ) لأي دور."}

    existing_opening = cur.execute(
        "SELECT COUNT(*) FROM movements WHERE warehouse_id=? AND type='OPENING' AND is_void=0",
        (warehouse_id,)
    ).fetchone()[0]

    approver_id = None
    if existing_opening > 0:
        if approved_by is None:
            con.close()
            return {
                "ok": False,
                "requires_approval": True,
                "msg": "تم تسجيل جرد افتتاحي لهذا المخزن من قبل. أي جرد افتتاحي إضافي يحتاج اعتماد من المدير أو الحسابات أو الأدمن."
            }
        approver = cur.execute("SELECT id, role FROM users WHERE id=?", (approved_by,)).fetchone()
        if not approver or approver["role"] not in APPROVAL_ROLES:
            con.close()
            return {
                "ok": False,
                "requires_approval": True,
                "msg": "المستخدم المعتمد لا يملك صلاحية اعتماد جرد افتتاحي إضافي."
            }
        approver_id = approver["id"]

    doc_no = _generate_doc_no("OPN")
    if doc_date and len(str(doc_date).strip()) == 10:
        tz_suffix = cairo_now().strftime("%z")
        tz_fmt = f"{tz_suffix[:3]}:{tz_suffix[3:]}" if len(tz_suffix) == 5 else "+02:00"
        now_iso = f"{str(doc_date).strip()}T{cairo_now().strftime('%H:%M:%S')}{tz_fmt}"
    else:
        now_iso = cairo_now_iso()
    movement_ids = []

    for line in lines:
        item_id = int(line["item_id"])
        qty = float(line["qty"])
        if qty <= 0:
            con.rollback()
            con.close()
            return {"ok": False, "msg": "كمية كل صنف في الجرد الافتتاحي يجب أن تكون أكبر من صفر."}
        item_row = cur.execute("SELECT unit_cost FROM items WHERE id=?", (item_id,)).fetchone()
        if not item_row:
            con.rollback()
            con.close()
            return {"ok": False, "msg": f"الصنف #{item_id} غير موجود."}
        uc = float(line["unit_cost"]) if line.get("unit_cost") is not None else float(item_row["unit_cost"])
        cur.execute(
            """
            INSERT INTO movements
                (warehouse_id, item_id, type, direction, doc_no, qty, cost, unit_cost,
                 date, note, reason, ref_no, user_id, approved_by)
            VALUES (?, ?, 'OPENING', 'IN', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (warehouse_id, item_id, doc_no, qty, round(qty * uc, 2), uc,
             now_iso, reason_text, reason_text, ref_no, user_id, approver_id)
        )
        movement_ids.append(cur.lastrowid)
        _sync_stock_pair(cur, warehouse_id, item_id)

    con.commit()
    con.close()
    return {
        "ok": True,
        "msg": f"تم تسجيل مستند الجرد الافتتاحي ({doc_no}) لعدد {len(movement_ids)} صنف بنجاح.",
        "doc_no": doc_no,
        "movement_ids": movement_ids,
        "approved_by": approver_id,
    }


def get_stock(warehouse_id):
    con = get_db()
    rows = con.execute("""
        SELECT s.qty, i.id, i.code, i.name, i.unit, i.unit_cost, i.category, i.min_alert_qty,
               COALESCE(i.shelf_location, '') AS shelf_location,
               COALESCE(i.cement_area, 'عام لكل الخطوط') AS cement_area,
               s.qty * i.unit_cost AS total_value,
               (s.qty <= i.min_alert_qty) AS is_low_stock
        FROM stock s
        JOIN items i ON i.id = s.item_id
        WHERE s.warehouse_id = ? AND i.is_active = 1
        ORDER BY i.name
    """, (warehouse_id,)).fetchall()
    con.close()
    return rows


def get_main_stock_summary():
    con = get_db()
    rows = con.execute("""
        SELECT i.id, i.code, i.name, i.unit, i.unit_cost, i.category, i.min_alert_qty,
               COALESCE(i.shelf_location, '') AS shelf_location,
               COALESCE(i.cement_area, 'عام لكل الخطوط') AS cement_area,
               COALESCE(s.qty, 0) AS qty,
               COALESCE(s.qty, 0) * i.unit_cost AS total_value,
               (COALESCE(s.qty, 0) <= i.min_alert_qty) AS is_low_stock
        FROM items i
        LEFT JOIN stock s ON s.item_id = i.id AND s.warehouse_id = 1
        WHERE i.is_active = 1
        ORDER BY i.name
    """).fetchall()
    con.close()
    return rows


def get_low_stock_alerts():
    """الحصول على تنبيهات الأصناف التي أوشكت على النفاد في كل المستودعات"""
    con = get_db()
    rows = con.execute("""
        SELECT i.code, i.name, i.unit, i.unit_cost, i.min_alert_qty,
               COALESCE(i.shelf_location, '') AS shelf_location,
               s.qty, w.name AS warehouse_name, w.id AS warehouse_id
        FROM stock s
        JOIN items i ON i.id = s.item_id
        JOIN warehouses w ON w.id = s.warehouse_id
        WHERE s.qty <= i.min_alert_qty AND i.is_active = 1
        ORDER BY s.qty ASC
    """).fetchall()
    con.close()
    return [dict(r) for r in rows]


def adjust_stock(warehouse_id, item_id, actual_qty, note="", ref_no="", user_id=None, reason=""):
    """
    تسوية جردية على مخزن فرعي مفتوح فقط:
      - ممنوع على المستودع الرئيسي (wid=1 / is_main=1)
      - ممنوع على المستودع المقفول (CLOSED)
      - السبب إجباري بدون أي قيمة افتراضية
    """
    reason_text = (reason or note or "").strip()
    if not reason_text:
        return {"ok": False, "msg": "سبب التسوية إجباري ولا يمكن تركه فارغاً."}

    con = get_db()
    cur = con.cursor()

    wh = cur.execute("SELECT * FROM warehouses WHERE id=?", (warehouse_id,)).fetchone()
    if not wh:
        con.close()
        return {"ok": False, "msg": "المستودع غير موجود."}
    if wh["is_main"] or warehouse_id == 1:
        con.close()
        return {"ok": False, "msg": "ممنوع إجراء تسوية جردية على المستودع الرئيسي (IMPACT HQ)."}
    if wh["status"] == "CLOSED":
        con.close()
        return {"ok": False, "msg": "المستودع مقفول (CLOSED) ولا يمكن إجراء تسوية جردية عليه."}

    cur.execute("SELECT qty FROM stock WHERE warehouse_id=? AND item_id=?", (warehouse_id, item_id))
    row = cur.fetchone()
    current_qty = row[0] if row else 0.0

    diff = float(actual_qty) - float(current_qty)
    if abs(diff) < 0.0001:
        con.close()
        return {"ok": True, "msg": "الكمية مطابقة تماماً للمخزون، لا يوجد فارق."}

    cur.execute("SELECT unit_cost FROM items WHERE id=?", (item_id,))
    item_cost = cur.fetchone()[0]

    diff_cost = diff * item_cost
    note_full = f"{reason_text} (فارق الجرد: {diff:+.2f})"
    doc_no = _generate_doc_no("ADJ")
    direction = "IN" if diff >= 0 else "OUT"

    cur.execute(
        "INSERT INTO movements (warehouse_id, item_id, type, direction, doc_no, qty, cost, unit_cost, date, note, reason, ref_no, user_id) "
        "VALUES (?,?,'ADJUSTMENT',?,?,?,?,?,?,?,?,?,?)",
        (warehouse_id, item_id, direction, doc_no, diff, diff_cost, item_cost,
         cairo_now_iso(), note_full, reason_text, ref_no, user_id)
    )
    last_id = cur.lastrowid
    _sync_stock_pair(cur, warehouse_id, item_id)
    con.commit()
    con.close()
    return {"ok": True, "msg": f"تمت التسوية بنجاح: الفارق ({diff:+.2f})", "movement_id": last_id, "doc_no": doc_no}


# ─── الحركات والنقل (Double-Entry Ledger) ────────────────────────────────────

def transfer(site_wid: int, item_id: int, qty: float, unit_cost: float, note="", ref_no="", user_id=None, reason="") -> dict:
    """
    تحويل مزدوج (Double-Entry):
    يكتب سطرين مربوطين برقم مستند واحد (doc_no):
      1. TRANSFER_OUT (direction='OUT') على المستودع الرئيسي (1)
      2. TRANSFERRED  (direction='IN')  على المستودع الفرعي (site_wid)
    """
    if site_wid == 1:
        return {"ok": False, "msg": "لا يمكن التحويل من المستودع الرئيسي إلى نفسه!"}

    reason_text = (reason or note or "").strip()
    if not reason_text:
        return {"ok": False, "msg": "سبب التحويل إجباري ولا يمكن تركه فارغاً."}

    con = get_db()
    cur = con.cursor()

    chk_src = _check_warehouse_writable(cur, 1, allow_closing=False)
    if not chk_src["ok"]:
        con.close()
        return chk_src
    chk_dst = _check_warehouse_writable(cur, site_wid, allow_closing=False)
    if not chk_dst["ok"]:
        con.close()
        return chk_dst

    cur.execute("SELECT qty FROM stock WHERE warehouse_id=1 AND item_id=?", (item_id,))
    row = cur.fetchone()
    if not row or row[0] < qty:
        con.close()
        return {"ok": False, "msg": "الرصيد في المستودع الرئيسي غير كافٍ لإتمام التحويل!"}

    doc_no = _generate_doc_no("TRF")
    now_iso = cairo_now_iso()
    total_cost = qty * unit_cost

    # سطر 1: خروج OUT من المصدر (المستودع الرئيسي)
    cur.execute(
        "INSERT INTO movements (warehouse_id, item_id, type, direction, doc_no, qty, cost, unit_cost, date, note, reason, ref_no, user_id) "
        "VALUES (1, ?, 'TRANSFER_OUT', 'OUT', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (item_id, doc_no, qty, total_cost, unit_cost, now_iso,
         note or f"تحويل صادر إلى مستودع #{site_wid}", reason_text, ref_no, user_id)
    )
    out_id = cur.lastrowid

    # سطر 2: دخول IN على الهدف (مستودع الموقع)
    cur.execute(
        "INSERT INTO movements (warehouse_id, item_id, type, direction, doc_no, qty, cost, unit_cost, date, note, reason, ref_no, user_id) "
        "VALUES (?, ?, 'TRANSFERRED', 'IN', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (site_wid, item_id, doc_no, qty, total_cost, unit_cost, now_iso,
         note or "تحويل وارد من المستودع الرئيسي", reason_text, ref_no, user_id)
    )
    in_id = cur.lastrowid

    _sync_stock_pair(cur, 1, item_id)
    _sync_stock_pair(cur, site_wid, item_id)
    con.commit()
    con.close()
    return {
        "ok": True,
        "msg": f"تم تحويل {qty} وحدة بنجاح للمستودع الفرعي (مستند: {doc_no})",
        "movement_id": in_id,
        "out_movement_id": out_id,
        "doc_no": doc_no,
    }


def record_movement(warehouse_id: int, item_id: int, mtype: str,
                    qty: float, unit_cost: float, note="", ref_no="", user_id=None, reason="") -> dict:
    valid = {'RETURNED', 'CONSUMED', 'DAMAGED', 'LOSS'}
    if mtype not in valid:
        return {"ok": False, "msg": f"نوع الحركة غير صحيح: {mtype}"}

    # إصلاح bug الـ RETURNED: ممنوع إرجاع من المستودع الرئيسي إلى نفسه
    if mtype == 'RETURNED' and warehouse_id == 1:
        return {"ok": False, "msg": "لا يمكن تسجيل مرتجع من المستودع الرئيسي إلى نفسه!"}

    reason_text = (reason or note or "").strip()
    if not reason_text:
        return {"ok": False, "msg": "سبب الحركة إجباري ولا يمكن تركه فارغاً."}

    con = get_db()
    cur = con.cursor()

    chk = _check_warehouse_writable(cur, warehouse_id, allow_closing=True)
    if not chk["ok"]:
        con.close()
        return chk
    if mtype == 'RETURNED':
        chk_main = _check_warehouse_writable(cur, 1, allow_closing=True)
        if not chk_main["ok"]:
            con.close()
            return chk_main

    cur.execute("SELECT qty FROM stock WHERE warehouse_id=? AND item_id=?", (warehouse_id, item_id))
    row = cur.fetchone()
    if not row or row[0] < qty:
        con.close()
        return {"ok": False, "msg": "الرصيد في هذا المستودع غير كافٍ لإتمام العملية!"}

    now_iso = cairo_now_iso()
    total_cost = qty * unit_cost

    if mtype == 'RETURNED':
        # إرجاع مزدوج (Double-Entry): خروج من الموقع ودخول للرئيسي برقم مستند واحد
        doc_no = _generate_doc_no("RET")
        cur.execute(
            "INSERT INTO movements (warehouse_id, item_id, type, direction, doc_no, qty, cost, unit_cost, date, note, reason, ref_no, user_id) "
            "VALUES (?, ?, 'RETURNED', 'OUT', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (warehouse_id, item_id, doc_no, qty, total_cost, unit_cost, now_iso,
             note or "مرتجع إلى المستودع الرئيسي", reason_text, ref_no, user_id)
        )
        last_id = cur.lastrowid

        cur.execute(
            "INSERT INTO movements (warehouse_id, item_id, type, direction, doc_no, qty, cost, unit_cost, date, note, reason, ref_no, user_id) "
            "VALUES (1, ?, 'RETURN_IN', 'IN', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (item_id, doc_no, qty, total_cost, unit_cost, now_iso,
             note or f"مرتجع وارد من مستودع #{warehouse_id}", reason_text, ref_no, user_id)
        )
        _sync_stock_pair(cur, warehouse_id, item_id)
        _sync_stock_pair(cur, 1, item_id)
    else:
        doc_no = _generate_doc_no(mtype[:3])
        cur.execute(
            "INSERT INTO movements (warehouse_id, item_id, type, direction, doc_no, qty, cost, unit_cost, date, note, reason, ref_no, user_id) "
            "VALUES (?, ?, ?, 'OUT', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (warehouse_id, item_id, mtype, doc_no, qty, total_cost, unit_cost, now_iso,
             note, reason_text, ref_no, user_id)
        )
        last_id = cur.lastrowid
        _sync_stock_pair(cur, warehouse_id, item_id)

    con.commit()
    con.close()
    return {"ok": True, "msg": f"تم تسجيل حركة {mtype} بنجاح (مستند: {doc_no})", "movement_id": last_id, "doc_no": doc_no}


def void_movement(mid: int, reason: str, user_id=None) -> dict:
    """إلغاء حركة (void) مع سبب، وتبقى الحركة في السجل، ويُعاد حساب الرصيد تلقائياً"""
    reason_clean = (reason or "").strip()
    if not reason_clean:
        return {"ok": False, "msg": "يجب إدخال سبب الإلغاء (void)."}

    con = get_db()
    cur = con.cursor()
    mov = cur.execute("SELECT * FROM movements WHERE id=?", (mid,)).fetchone()
    if not mov:
        con.close()
        return {"ok": False, "msg": "الحركة غير موجودة."}
    if mov["is_void"]:
        con.close()
        return {"ok": False, "msg": "الحركة ملغاة بالفعل."}

    # منع إلغاء حركة تابعة لفاتورة شراء مستلمة مباشرة حتى لا تصبح الفاتورة received بدون بضاعة
    if mov["doc_no"]:
        linked_inv = cur.execute(
            "SELECT id, supplier_invoice_no FROM purchase_invoices WHERE receive_doc_no=? AND status='received'",
            (mov["doc_no"],)
        ).fetchone()
        if linked_inv:
            con.close()
            return {
                "ok": False,
                "msg": f"لا يمكن إلغاء حركة استلام فاتورة الشراء (#{linked_inv['supplier_invoice_no']}) مباشرة؛ "
                       f"يجب إلغاء استلام الفاتورة أولاً من شاشة الفاتورة لتعود إلى مسودة (draft)."
            }

    now_iso = cairo_now_iso()
    affected_pairs = set()

    if mov["doc_no"]:
        paired = cur.execute(
            "SELECT id, warehouse_id, item_id FROM movements WHERE doc_no=? AND is_void=0",
            (mov["doc_no"],)
        ).fetchall()
        for p in paired:
            chk = _check_warehouse_writable(cur, p["warehouse_id"], allow_closing=True)
            if not chk["ok"]:
                con.close()
                return chk
            affected_pairs.add((p["warehouse_id"], p["item_id"]))
        cur.execute(
            "UPDATE movements SET is_void=1, void_reason=?, voided_by=?, voided_at=? WHERE doc_no=? AND is_void=0",
            (reason_clean, user_id, now_iso, mov["doc_no"])
        )
    else:
        chk = _check_warehouse_writable(cur, mov["warehouse_id"], allow_closing=True)
        if not chk["ok"]:
            con.close()
            return chk
        affected_pairs.add((mov["warehouse_id"], mov["item_id"]))
        cur.execute(
            "UPDATE movements SET is_void=1, void_reason=?, voided_by=?, voided_at=? WHERE id=?",
            (reason_clean, user_id, now_iso, mid)
        )

    for wid, iid in affected_pairs:
        _sync_stock_pair(cur, wid, iid)

    con.commit()
    con.close()
    return {"ok": True, "msg": f"تم إلغاء الحركة #{mid} (VOID) وإعادة حساب الأرصدة بنجاح."}


# ─── تفاصيل الحركة لطباعة الإذن ──────────────────────────────────────────────

def get_movement_details(mid):
    con = get_db()
    row = con.execute("""
        SELECT m.*, i.code, i.name AS item_name, i.unit,
               COALESCE(i.shelf_location, '') AS shelf_location,
               COALESCE(i.cement_area, 'عام لكل الخطوط') AS cement_area,
               w.name AS warehouse_name, w.factory, w.overhaul_date,
               COALESCE(u.full_name, 'غير مسجل') AS user_full_name,
               COALESCE(u.username, '') AS username
        FROM movements m
        JOIN items i ON i.id = m.item_id
        JOIN warehouses w ON w.id = m.warehouse_id
        LEFT JOIN users u ON u.id = m.user_id
        WHERE m.id = ?
    """, (mid,)).fetchone()
    con.close()
    return dict(row) if row else None


# ─── التقارير ولوحة تحكم المصنع ─────────────────────────────────────────────

def get_factory_dashboard(warehouse_id: int) -> dict:
    con = get_db()

    summary = con.execute("""
        SELECT
            m.type,
            SUM(m.qty)  AS total_qty,
            SUM(m.cost) AS total_cost
        FROM movements m
        WHERE m.warehouse_id = ? AND m.is_void = 0
        GROUP BY m.type
    """, (warehouse_id,)).fetchall()

    detail = con.execute("""
        SELECT
            m.type,
            i.code, i.name, i.unit,
            SUM(m.qty)        AS total_qty,
            m.unit_cost,
            SUM(m.cost)       AS total_cost
        FROM movements m
        JOIN items i ON i.id = m.item_id
        WHERE m.warehouse_id = ? AND m.is_void = 0
        GROUP BY m.type, i.id, m.unit_cost
        ORDER BY m.type, i.name
    """, (warehouse_id,)).fetchall()

    stock = get_stock(warehouse_id)

    movements_raw = con.execute("""
        SELECT m.*, i.code, i.name AS item_name, i.unit,
               COALESCE(u.full_name, '—') AS user_full_name
        FROM movements m
        JOIN items i ON i.id = m.item_id
        LEFT JOIN users u ON u.id = m.user_id
        WHERE m.warehouse_id = ?
        ORDER BY m.date DESC, m.id DESC
        LIMIT 200
    """, (warehouse_id,)).fetchall()

    con.close()

    result = {
        "summary": {r["type"]: {"qty": r["total_qty"], "cost": r["total_cost"]} for r in summary},
        "detail": [dict(r) for r in detail],
        "stock": [dict(r) for r in stock],
        "movements": [dict(r) for r in movements_raw],
    }

    for t in ('TRANSFERRED', 'TRANSFER_OUT', 'RETURNED', 'RETURN_IN', 'CONSUMED', 'DAMAGED', 'LOSS', 'RECEIVED', 'ADJUSTMENT'):
        result["summary"].setdefault(t, {"qty": 0, "cost": 0})

    return result


def get_all_factories_report():
    con = get_db()
    rows = con.execute("""
        SELECT
            w.id AS warehouse_id,
            w.factory, w.overhaul_date, w.name AS warehouse_name, w.status,
            m.type,
            SUM(m.qty)  AS total_qty,
            SUM(m.cost) AS total_cost
        FROM movements m
        JOIN warehouses w ON w.id = m.warehouse_id
        WHERE w.is_main = 0 AND m.is_void = 0
        GROUP BY w.id, m.type
        ORDER BY w.factory, w.overhaul_date, m.type
    """).fetchall()
    con.close()
    return [dict(r) for r in rows]


def get_movements_log(warehouse_id=None, warehouse_ids=None, mtype=None, date_from=None, date_to=None):
    con = get_db()
    q = """
        SELECT m.id, m.date, m.type, m.direction, m.doc_no, m.qty, m.cost, m.unit_cost,
               m.note, m.reason, m.ref_no, m.user_id, m.is_void, m.void_reason, m.voided_at,
               i.code, i.name AS item_name, i.unit,
               w.name AS warehouse_name, w.factory,
               COALESCE(u.full_name, '—') AS user_full_name,
               COALESCE(vu.full_name, '') AS voided_by_name
        FROM movements m
        JOIN items i ON i.id = m.item_id
        JOIN warehouses w ON w.id = m.warehouse_id
        LEFT JOIN users u ON u.id = m.user_id
        LEFT JOIN users vu ON vu.id = m.voided_by
        WHERE 1=1
    """
    params = []
    if warehouse_id:
        q += " AND m.warehouse_id=?"; params.append(warehouse_id)
    elif warehouse_ids is not None:
        if not warehouse_ids:
            con.close()
            return []
        placeholders = ",".join("?" for _ in warehouse_ids)
        q += f" AND m.warehouse_id IN ({placeholders})"
        params.extend(warehouse_ids)
    if mtype:
        q += " AND m.type=?"; params.append(mtype)
    if date_from:
        q += " AND m.date >= ?"; params.append(date_from)
    if date_to:
        q += " AND m.date <= ?"; params.append(date_to + "T23:59:59+99:99")
    q += " ORDER BY m.date DESC, m.id DESC LIMIT 500"
    rows = con.execute(q, params).fetchall()
    con.close()
    return [dict(r) for r in rows]


# ─── تحليلات المدير التنفيذي ────────────────────────────────────────────────

def get_manager_analytics():
    """إحصائيات وتحليلات شاملة للمدير العام"""
    con = get_db()

    main_val = con.execute("""
        SELECT SUM(s.qty * i.unit_cost) FROM stock s JOIN items i ON i.id=s.item_id WHERE s.warehouse_id=1 AND i.is_active=1
    """).fetchone()[0] or 0.0

    sites_val = con.execute("""
        SELECT SUM(s.qty * i.unit_cost) FROM stock s JOIN items i ON i.id=s.item_id WHERE s.warehouse_id != 1 AND i.is_active=1
    """).fetchone()[0] or 0.0

    totals_by_type = con.execute("""
        SELECT m.type, SUM(m.cost) AS total_cost, SUM(m.qty) AS total_qty
        FROM movements m JOIN warehouses w ON w.id=m.warehouse_id
        WHERE w.is_main=0 AND m.is_void=0
        GROUP BY m.type
    """).fetchall()
    type_map = {r["type"]: {"cost": r["total_cost"], "qty": r["total_qty"]} for r in totals_by_type}

    factories = con.execute("""
        SELECT w.id AS warehouse_id, w.factory, w.overhaul_date, w.status,
               SUM(CASE WHEN m.type='TRANSFERRED' AND m.is_void=0 THEN m.cost ELSE 0 END) AS transferred,
               SUM(CASE WHEN m.type='RETURNED' AND m.is_void=0 THEN m.cost ELSE 0 END) AS returned,
               SUM(CASE WHEN m.type='CONSUMED' AND m.is_void=0 THEN m.cost ELSE 0 END) AS consumed,
               SUM(CASE WHEN m.type='DAMAGED' AND m.is_void=0 THEN m.cost ELSE 0 END) AS damaged,
               SUM(CASE WHEN m.type='LOSS' AND m.is_void=0 THEN m.cost ELSE 0 END) AS loss
        FROM warehouses w
        LEFT JOIN movements m ON m.warehouse_id=w.id
        WHERE w.is_main = 0
        GROUP BY w.id
        ORDER BY transferred DESC
    """).fetchall()

    con.close()

    total_consumed = type_map.get("CONSUMED", {}).get("cost", 0.0)
    total_damaged = type_map.get("DAMAGED", {}).get("cost", 0.0)
    total_loss = type_map.get("LOSS", {}).get("cost", 0.0)
    total_bad = total_damaged + total_loss
    loss_ratio = (total_bad / (total_consumed + total_bad) * 100) if (total_consumed + total_bad) > 0 else 0.0

    return {
        "main_warehouse_value": main_val,
        "sites_warehouse_value": sites_val,
        "total_consumed_cost": total_consumed,
        "total_damaged_cost": total_damaged,
        "total_loss_cost": total_loss,
        "loss_ratio": round(loss_ratio, 2),
        "type_summary": type_map,
        "factories": [dict(f) for f in factories]
    }


# ─── تقارير إقفال العمرة والفاقد (المرحلة 3) ─────────────────────────────────

def get_overhaul_closing_report(warehouse_id: int) -> dict:
    """
    تقرير إقفال العمرة التفصيلي:
    - يحسب من السجل: خرج، رجع سليم، مستهلك، تالف، مفقود، التسويات، ومرجعش.
    - يستخدم سعر الحركة وقتها (m.unit_cost) وليس سعر الصنف اليوم.
    - يضيف سطر مطابقة: مجموع الحركات = الرصيد الحالي (stock)، وإذا وجد فرق يظهر بالجنيه.
    """
    con = get_db()
    wh = con.execute("""
        SELECT w.*, COALESCE(u.full_name, '') AS closed_by_name
        FROM warehouses w
        LEFT JOIN users u ON u.id = w.closed_by
        WHERE w.id = ?
    """, (warehouse_id,)).fetchone()
    if not wh or wh["is_main"] or warehouse_id == 1:
        con.close()
        return None

    rows = con.execute("""
        SELECT
            i.id AS item_id, i.code, i.name, i.unit, i.category,
            COALESCE(s.qty, 0) AS current_stock_qty,
            COALESCE(SUM(CASE WHEN m.type='TRANSFERRED' THEN m.qty ELSE 0 END), 0) AS transferred_qty,
            COALESCE(SUM(CASE WHEN m.type='TRANSFERRED' THEN m.cost ELSE 0 END), 0) AS transferred_cost,
            COALESCE(SUM(CASE WHEN m.type='RETURNED' THEN m.qty ELSE 0 END), 0) AS returned_qty,
            COALESCE(SUM(CASE WHEN m.type='RETURNED' THEN m.cost ELSE 0 END), 0) AS returned_cost,
            COALESCE(SUM(CASE WHEN m.type='CONSUMED' THEN m.qty ELSE 0 END), 0) AS consumed_qty,
            COALESCE(SUM(CASE WHEN m.type='CONSUMED' THEN m.cost ELSE 0 END), 0) AS consumed_cost,
            COALESCE(SUM(CASE WHEN m.type='DAMAGED' THEN m.qty ELSE 0 END), 0) AS damaged_qty,
            COALESCE(SUM(CASE WHEN m.type='DAMAGED' THEN m.cost ELSE 0 END), 0) AS damaged_cost,
            COALESCE(SUM(CASE WHEN m.type='LOSS' THEN m.qty ELSE 0 END), 0) AS loss_qty,
            COALESCE(SUM(CASE WHEN m.type='LOSS' THEN m.cost ELSE 0 END), 0) AS loss_cost,
            COALESCE(SUM(CASE WHEN m.type='ADJUSTMENT' THEN m.qty ELSE 0 END), 0) AS adjustment_qty,
            COALESCE(SUM(CASE WHEN m.type='ADJUSTMENT' THEN m.cost ELSE 0 END), 0) AS adjustment_cost,
            COALESCE(SUM(CASE WHEN m.type='OPENING' THEN m.qty ELSE 0 END), 0) AS opening_qty,
            COALESCE(SUM(CASE WHEN m.type='OPENING' THEN m.cost ELSE 0 END), 0) AS opening_cost,
            COALESCE(SUM(CASE WHEN m.type='RECEIVED' THEN m.qty ELSE 0 END), 0) AS received_qty,
            COALESCE(SUM(CASE WHEN m.type='RECEIVED' THEN m.cost ELSE 0 END), 0) AS received_cost,
            COALESCE(AVG(NULLIF(m.unit_cost, 0)), 0) AS avg_mov_unit_cost
        FROM movements m
        JOIN items i ON i.id = m.item_id
        LEFT JOIN stock s ON s.warehouse_id = m.warehouse_id AND s.item_id = m.item_id
        WHERE m.warehouse_id = ? AND m.is_void = 0
        GROUP BY i.id
        ORDER BY i.name
    """, (warehouse_id,)).fetchall()
    con.close()

    items_report = []
    totals = {
        "opening_qty": 0.0, "opening_cost": 0.0,
        "received_qty": 0.0, "received_cost": 0.0,
        "transferred_qty": 0.0, "transferred_cost": 0.0,
        "returned_qty": 0.0, "returned_cost": 0.0,
        "consumed_qty": 0.0, "consumed_cost": 0.0,
        "damaged_qty": 0.0, "damaged_cost": 0.0,
        "loss_qty": 0.0, "loss_cost": 0.0,
        "adjustment_qty": 0.0, "adjustment_cost": 0.0,
        "unreturned_qty": 0.0, "unreturned_cost": 0.0,
        "total_loss_value": 0.0,
        "ledger_balance_qty": 0.0,
        "current_stock_qty": 0.0,
        "reconciliation_diff_qty": 0.0,
        "reconciliation_diff_egp": 0.0,
    }

    for r in rows:
        t_qty = float(r["transferred_qty"])
        t_cost = float(r["transferred_cost"])
        ret_qty = float(r["returned_qty"])
        con_qty = float(r["consumed_qty"])
        dam_qty = float(r["damaged_qty"])
        los_qty = float(r["loss_qty"])
        adj_qty = float(r["adjustment_qty"])
        adj_cost = float(r["adjustment_cost"])
        opening_qty = float(r["opening_qty"])
        opening_cost = float(r["opening_cost"])
        received_qty = float(r["received_qty"])
        received_cost = float(r["received_cost"])

        # سعر الحركة وقتها (وليس سعر الصنف اليوم)
        in_qty = t_qty + received_qty
        in_cost = t_cost + received_cost
        mov_unit_cost = round(in_cost / in_qty, 4) if in_qty > 0 else float(r["avg_mov_unit_cost"])

        # الرصيد المحسوب من مجموع الحركات = افتتاحي + مشتريات مستلمة + خرج من الرئيسي + تسويات - رجع - مستهلك - تالف - مفقود
        ledger_bal = round(opening_qty + received_qty + t_qty + adj_qty - ret_qty - con_qty - dam_qty - los_qty, 6)
        # غير المرتجع لا يشمل الجرد الافتتاحي ولا يزيد بالتسويات الموجبة
        unret_qty = max(0.0, round(t_qty + received_qty + min(0.0, adj_qty) - ret_qty - con_qty - dam_qty - los_qty, 6))
        cur_stock = round(float(r["current_stock_qty"]), 6)

        diff_qty = round(cur_stock - ledger_bal, 6)
        diff_egp = round(diff_qty * mov_unit_cost, 2)

        unret_cost = round(unret_qty * mov_unit_cost, 2)
        dam_cost = float(r["damaged_cost"])
        los_cost = float(r["loss_cost"])
        # صافي التسويات السالبة فقط يُحسب كفاقد؛ التسويات الموجبة ليست فاقداً
        neg_adj_loss = round(abs(min(0.0, adj_cost)), 2)
        total_loss_val = round(dam_cost + los_cost + unret_cost + neg_adj_loss, 2)

        entry = {
            "item_id": r["item_id"],
            "code": r["code"],
            "name": r["name"],
            "unit": r["unit"],
            "category": r["category"],
            "unit_cost": mov_unit_cost,
            "opening_qty": opening_qty,
            "opening_cost": opening_cost,
            "received_qty": received_qty,
            "received_cost": received_cost,
            "transferred_qty": t_qty,
            "transferred_cost": t_cost,
            "returned_qty": ret_qty,
            "returned_cost": float(r["returned_cost"]),
            "consumed_qty": con_qty,
            "consumed_cost": float(r["consumed_cost"]),
            "damaged_qty": dam_qty,
            "damaged_cost": dam_cost,
            "loss_qty": los_qty,
            "loss_cost": los_cost,
            "adjustment_qty": adj_qty,
            "adjustment_cost": adj_cost,
            "unreturned_qty": unret_qty,
            "unreturned_cost": unret_cost,
            "total_loss_value": total_loss_val,
            "ledger_balance_qty": ledger_bal,
            "current_stock_qty": cur_stock,
            "reconciliation_diff_qty": diff_qty,
            "reconciliation_diff_egp": diff_egp,
        }
        items_report.append(entry)

        for k in totals:
            totals[k] = round(totals[k] + entry[k], 2)

    reconciliation = {
        "ledger_total_qty": totals["ledger_balance_qty"],
        "stock_total_qty": totals["current_stock_qty"],
        "diff_qty": totals["reconciliation_diff_qty"],
        "diff_egp": totals["reconciliation_diff_egp"],
        "is_matched": abs(totals["reconciliation_diff_qty"]) < 1e-4,
    }

    return {
        "warehouse": dict(wh),
        "items": items_report,
        "totals": totals,
        "reconciliation": reconciliation,
    }


def get_loss_summary_report(factory=None, date_from=None, date_to=None) -> dict:
    """
    تجميع الفاقد على 3 مستويات:
      1) مستوى العمرة (Overhaul / Site Warehouse)
      2) مستوى المصنع (Factory)
      3) مستوى الفترة (date_from .. date_to)
    """
    con = get_db()
    wh_query = "SELECT * FROM warehouses WHERE is_main = 0"
    wh_params = []
    if factory:
        wh_query += " AND factory = ?"
        wh_params.append(factory)
    wh_query += " ORDER BY overhaul_date DESC, id DESC"
    warehouses = con.execute(wh_query, wh_params).fetchall()

    all_factories = [
        r["factory"] for r in con.execute(
            "SELECT DISTINCT factory FROM warehouses WHERE is_main = 0 ORDER BY factory"
        ).fetchall()
    ]

    by_overhaul = []
    factory_map = {}
    grand_totals = {
        "opening_qty": 0.0,
        "opening_cost": 0.0,
        "received_cost": 0.0,
        "transferred_cost": 0.0,
        "returned_cost": 0.0,
        "damaged_cost": 0.0,
        "loss_cost": 0.0,
        "unreturned_cost": 0.0,
        "adjustment_cost": 0.0,
        "total_loss_value": 0.0,
    }

    for w in warehouses:
        q = """
            SELECT
                i.id AS item_id, i.unit_cost,
                COALESCE(SUM(CASE WHEN m.type='OPENING' THEN m.qty ELSE 0 END), 0) AS opening_qty,
                COALESCE(SUM(CASE WHEN m.type='OPENING' THEN m.cost ELSE 0 END), 0) AS opening_cost,
                COALESCE(SUM(CASE WHEN m.type='RECEIVED' THEN m.qty ELSE 0 END), 0) AS received_qty,
                COALESCE(SUM(CASE WHEN m.type='RECEIVED' THEN m.cost ELSE 0 END), 0) AS received_cost,
                COALESCE(SUM(CASE WHEN m.type='TRANSFERRED' THEN m.qty ELSE 0 END), 0) AS transferred_qty,
                COALESCE(SUM(CASE WHEN m.type='TRANSFERRED' THEN m.cost ELSE 0 END), 0) AS transferred_cost,
                COALESCE(SUM(CASE WHEN m.type='RETURNED' THEN m.qty ELSE 0 END), 0) AS returned_qty,
                COALESCE(SUM(CASE WHEN m.type='RETURNED' THEN m.cost ELSE 0 END), 0) AS returned_cost,
                COALESCE(SUM(CASE WHEN m.type='CONSUMED' THEN m.qty ELSE 0 END), 0) AS consumed_qty,
                COALESCE(SUM(CASE WHEN m.type='DAMAGED' THEN m.qty ELSE 0 END), 0) AS damaged_qty,
                COALESCE(SUM(CASE WHEN m.type='DAMAGED' THEN m.cost ELSE 0 END), 0) AS damaged_cost,
                COALESCE(SUM(CASE WHEN m.type='LOSS' THEN m.qty ELSE 0 END), 0) AS loss_qty,
                COALESCE(SUM(CASE WHEN m.type='LOSS' THEN m.cost ELSE 0 END), 0) AS loss_cost,
                COALESCE(SUM(CASE WHEN m.type='ADJUSTMENT' THEN m.qty ELSE 0 END), 0) AS adjustment_qty,
                COALESCE(SUM(CASE WHEN m.type='ADJUSTMENT' THEN m.cost ELSE 0 END), 0) AS adjustment_cost,
                COALESCE(AVG(NULLIF(m.unit_cost, 0)), 0) AS avg_mov_unit_cost
            FROM movements m
            JOIN items i ON i.id = m.item_id
            WHERE m.warehouse_id = ? AND m.is_void = 0
        """
        params = [w["id"]]
        if date_from:
            q += " AND m.date >= ?"
            params.append(date_from)
        if date_to:
            q += " AND m.date <= ?"
            params.append(date_to + "T23:59:59+99:99")
        q += " GROUP BY i.id"
        item_rows = con.execute(q, params).fetchall()

        # حساب رصيد بداية الفترة: مجموع كل الحركات غير الملغاة قبل date_from لكل مستودع
        prior_opening_qty = 0.0
        prior_opening_cost = 0.0
        if date_from:
            prior_rows = con.execute(
                """
                SELECT m.type, m.direction, m.qty, m.cost
                FROM movements m
                WHERE m.warehouse_id = ? AND m.is_void = 0 AND m.date < ?
                """,
                (w["id"], date_from)
            ).fetchall()
            for pr in prior_rows:
                delta_q = _movement_signed_delta(pr["type"], pr["qty"], pr["direction"])
                if pr["type"] == "ADJUSTMENT":
                    delta_c = float(pr["cost"])
                elif pr["type"] in IN_MOVEMENT_TYPES:
                    delta_c = abs(float(pr["cost"]))
                elif pr["type"] in OUT_MOVEMENT_TYPES:
                    delta_c = -abs(float(pr["cost"]))
                else:
                    delta_c = abs(float(pr["cost"])) if pr["direction"] == "IN" else -abs(float(pr["cost"]))
                prior_opening_qty += delta_q
                prior_opening_cost += delta_c

        if (date_from or date_to) and not item_rows and abs(prior_opening_qty) < 1e-6:
            continue

        ov = {
            "warehouse_id": w["id"],
            "warehouse_name": w["name"],
            "factory": w["factory"],
            "overhaul_date": w["overhaul_date"],
            "status": w["status"] or "OPEN",
            "opening_qty": round(prior_opening_qty, 2),
            "opening_cost": round(prior_opening_cost, 2),
            "received_cost": 0.0,
            "transferred_cost": 0.0,
            "returned_cost": 0.0,
            "damaged_cost": 0.0,
            "loss_cost": 0.0,
            "unreturned_cost": 0.0,
            "adjustment_cost": 0.0,
            "total_loss_value": 0.0,
        }
        for ir in item_rows:
            t_qty = float(ir["transferred_qty"])
            ret_qty = float(ir["returned_qty"])
            con_qty = float(ir["consumed_qty"])
            dam_qty = float(ir["damaged_qty"])
            los_qty = float(ir["loss_qty"])
            adj_qty = float(ir["adjustment_qty"])
            adj_cost = float(ir["adjustment_cost"])
            rec_qty = float(ir["received_qty"])
            rec_cost = float(ir["received_cost"])
            t_cost = float(ir["transferred_cost"])
            in_q = t_qty + rec_qty
            in_c = t_cost + rec_cost
            mov_uc = round(in_c / in_q, 4) if in_q > 0 else float(ir["avg_mov_unit_cost"])
            # غير المرتجع لا يزيد بالتسويات الموجبة
            unret_qty = max(0.0, round(t_qty + rec_qty + min(0.0, adj_qty) - ret_qty - con_qty - dam_qty - los_qty, 6))
            unret_cost = round(unret_qty * mov_uc, 2)

            ov["opening_qty"] = round(ov["opening_qty"] + float(ir["opening_qty"]), 2)
            ov["opening_cost"] = round(ov["opening_cost"] + float(ir["opening_cost"]), 2)
            ov["received_cost"] = round(ov["received_cost"] + rec_cost, 2)
            ov["transferred_cost"] = round(ov["transferred_cost"] + float(ir["transferred_cost"]), 2)
            ov["returned_cost"] = round(ov["returned_cost"] + float(ir["returned_cost"]), 2)
            ov["damaged_cost"] = round(ov["damaged_cost"] + float(ir["damaged_cost"]), 2)
            ov["loss_cost"] = round(ov["loss_cost"] + float(ir["loss_cost"]), 2)
            ov["unreturned_cost"] = round(ov["unreturned_cost"] + unret_cost, 2)
            ov["adjustment_cost"] = round(ov["adjustment_cost"] + adj_cost, 2)

        neg_adj_loss = round(abs(min(0.0, ov["adjustment_cost"])), 2)
        ov["total_loss_value"] = round(ov["damaged_cost"] + ov["loss_cost"] + ov["unreturned_cost"] + neg_adj_loss, 2)
        by_overhaul.append(ov)

        f_name = w["factory"]
        if f_name not in factory_map:
            factory_map[f_name] = {
                "factory": f_name,
                "overhauls_count": 0,
                "opening_qty": 0.0,
                "opening_cost": 0.0,
                "received_cost": 0.0,
                "transferred_cost": 0.0,
                "returned_cost": 0.0,
                "damaged_cost": 0.0,
                "loss_cost": 0.0,
                "unreturned_cost": 0.0,
                "adjustment_cost": 0.0,
                "total_loss_value": 0.0,
            }
        fm = factory_map[f_name]
        fm["overhauls_count"] += 1
        for k in grand_totals:
            fm[k] = round(fm[k] + ov[k], 2)
            grand_totals[k] = round(grand_totals[k] + ov[k], 2)

    con.close()
    by_factory = sorted(factory_map.values(), key=lambda x: x["total_loss_value"], reverse=True)
    return {
        "by_overhaul": by_overhaul,
        "by_factory": by_factory,
        "grand_totals": grand_totals,
        "all_factories": all_factories,
    }


# ─── الموردين (المرحلة 4) ───────────────────────────────────────────────────

def add_supplier(code, name, phone="", email="", address="", notes=""):
    code_c = (code or "").strip().upper()
    name_c = (name or "").strip()
    if not code_c or not name_c:
        raise ValueError("كود المورد واسمه حقول إجبارية.")
    con = get_db()
    cur = con.cursor()
    cur.execute(
        "INSERT INTO suppliers (code, name, phone, email, address, notes, active, created_at) VALUES (?,?,?,?,?,?,1,?)",
        (code_c, name_c, (phone or "").strip(), (email or "").strip(),
         (address or "").strip(), (notes or "").strip(), cairo_now_iso())
    )
    sid = cur.lastrowid
    con.commit()
    con.close()
    return sid


def get_suppliers(only_active=False):
    con = get_db()
    if only_active:
        rows = con.execute("SELECT * FROM suppliers WHERE active=1 ORDER BY name").fetchall()
    else:
        rows = con.execute("SELECT * FROM suppliers ORDER BY active DESC, name").fetchall()
    con.close()
    return [dict(r) for r in rows]


def get_supplier(sid):
    con = get_db()
    row = con.execute("SELECT * FROM suppliers WHERE id=?", (sid,)).fetchone()
    con.close()
    return dict(row) if row else None


def update_supplier(sid, code, name, phone="", email="", address="", notes=""):
    code_c = (code or "").strip().upper()
    name_c = (name or "").strip()
    if not code_c or not name_c:
        raise ValueError("كود المورد واسمه حقول إجبارية.")
    con = get_db()
    con.execute(
        "UPDATE suppliers SET code=?, name=?, phone=?, email=?, address=?, notes=? WHERE id=?",
        (code_c, name_c, (phone or "").strip(), (email or "").strip(),
         (address or "").strip(), (notes or "").strip(), sid)
    )
    con.commit()
    con.close()


def set_supplier_active(sid, active: bool):
    """تعطيل أو تفعيل المورد بدون حذف نهائي"""
    con = get_db()
    con.execute("UPDATE suppliers SET active=? WHERE id=?", (1 if active else 0, sid))
    con.commit()
    con.close()


# ─── فواتير الشراء (المرحلة 4) ──────────────────────────────────────────────

def create_purchase_invoice(supplier_invoice_no, supplier_id, warehouse_id, invoice_date, lines, created_by=None, notes=""):
    inv_no = (supplier_invoice_no or "").strip()
    if not inv_no:
        raise ValueError("رقم فاتورة المورد إجباري.")
    if not lines:
        raise ValueError("يجب إضافة سطر واحد على الأقل للفاتورة.")

    con = get_db()
    cur = con.cursor()
    total = 0.0
    clean_lines = []
    for ln in lines:
        iid = int(ln["item_id"])
        qty = float(ln["qty"])
        uc = float(ln.get("unit_cost", 0) or 0)
        if qty <= 0 or uc < 0:
            con.close()
            raise ValueError("الكمية يجب أن تكون أكبر من صفر والسعر غير سالب.")
        lt = round(qty * uc, 2)
        total = round(total + lt, 2)
        clean_lines.append((iid, qty, uc, lt))

    cur.execute(
        """
        INSERT INTO purchase_invoices
            (supplier_invoice_no, supplier_id, warehouse_id, invoice_date, total_amount, status, created_by, notes, created_at)
        VALUES (?,?,?,?,?,'draft',?,?,?)
        """,
        (inv_no, int(supplier_id), int(warehouse_id), (invoice_date or cairo_now().strftime("%Y-%m-%d")).strip(),
         total, created_by, (notes or "").strip(), cairo_now_iso())
    )
    pid = cur.lastrowid
    for iid, qty, uc, lt in clean_lines:
        cur.execute(
            "INSERT INTO purchase_invoice_lines (invoice_id, item_id, qty, unit_cost, line_total) VALUES (?,?,?,?,?)",
            (pid, iid, qty, uc, lt)
        )
    con.commit()
    con.close()
    return pid


def get_purchase_invoices(warehouse_ids=None):
    con = get_db()
    q = """
        SELECT p.*, s.name AS supplier_name, s.code AS supplier_code,
               w.name AS warehouse_name,
               COALESCE(uc.full_name, '—') AS created_by_name,
               COALESCE(ur.full_name, '—') AS received_by_name
        FROM purchase_invoices p
        JOIN suppliers s ON s.id = p.supplier_id
        JOIN warehouses w ON w.id = p.warehouse_id
        LEFT JOIN users uc ON uc.id = p.created_by
        LEFT JOIN users ur ON ur.id = p.received_by
        WHERE 1=1
    """
    params = []
    if warehouse_ids is not None:
        if not warehouse_ids:
            con.close()
            return []
        placeholders = ",".join("?" for _ in warehouse_ids)
        q += f" AND p.warehouse_id IN ({placeholders})"
        params.extend(warehouse_ids)
    q += " ORDER BY p.id DESC"
    rows = con.execute(q, params).fetchall()
    con.close()
    return [dict(r) for r in rows]


def get_purchase_invoice(pid):
    con = get_db()
    inv = con.execute("""
        SELECT p.*, s.name AS supplier_name, s.code AS supplier_code,
               w.name AS warehouse_name,
               COALESCE(uc.full_name, '—') AS created_by_name,
               COALESCE(ur.full_name, '—') AS received_by_name
        FROM purchase_invoices p
        JOIN suppliers s ON s.id = p.supplier_id
        JOIN warehouses w ON w.id = p.warehouse_id
        LEFT JOIN users uc ON uc.id = p.created_by
        LEFT JOIN users ur ON ur.id = p.received_by
        WHERE p.id = ?
    """, (pid,)).fetchone()
    if not inv:
        con.close()
        return None
    lines = con.execute("""
        SELECT l.*, i.code, i.name AS item_name, i.unit
        FROM purchase_invoice_lines l
        JOIN items i ON i.id = l.item_id
        WHERE l.invoice_id = ?
        ORDER BY l.id
    """, (pid,)).fetchall()
    con.close()
    result = dict(inv)
    result["lines"] = [dict(x) for x in lines]
    return result


def update_purchase_invoice(pid, supplier_invoice_no, supplier_id, warehouse_id, invoice_date, lines, notes=""):
    con = get_db()
    cur = con.cursor()
    inv = cur.execute("SELECT status FROM purchase_invoices WHERE id=?", (pid,)).fetchone()
    if not inv:
        con.close()
        return {"ok": False, "msg": "الفاتورة غير موجودة."}
    if inv["status"] != "draft":
        con.close()
        return {"ok": False, "msg": "لا يمكن تعديل الفاتورة إلا في حالة المسودة (draft) فقط."}

    inv_no = (supplier_invoice_no or "").strip()
    if not inv_no or not lines:
        con.close()
        return {"ok": False, "msg": "رقم الفاتورة وسطر واحد على الأقل حقول إجبارية."}

    total = 0.0
    clean_lines = []
    for ln in lines:
        iid = int(ln["item_id"])
        qty = float(ln["qty"])
        uc = float(ln.get("unit_cost", 0) or 0)
        if qty <= 0 or uc < 0:
            con.close()
            return {"ok": False, "msg": "الكمية يجب أن تكون أكبر من صفر والسعر غير سالب."}
        lt = round(qty * uc, 2)
        total = round(total + lt, 2)
        clean_lines.append((iid, qty, uc, lt))

    cur.execute(
        """
        UPDATE purchase_invoices
        SET supplier_invoice_no=?, supplier_id=?, warehouse_id=?, invoice_date=?, total_amount=?, notes=?
        WHERE id=? AND status='draft'
        """,
        (inv_no, int(supplier_id), int(warehouse_id), invoice_date, total, (notes or "").strip(), pid)
    )
    cur.execute("DELETE FROM purchase_invoice_lines WHERE invoice_id=?", (pid,))
    for iid, qty, uc, lt in clean_lines:
        cur.execute(
            "INSERT INTO purchase_invoice_lines (invoice_id, item_id, qty, unit_cost, line_total) VALUES (?,?,?,?,?)",
            (pid, iid, qty, uc, lt)
        )
    con.commit()
    con.close()
    return {"ok": True, "msg": "تم تحديث الفاتورة المسودة بنجاح."}


def cancel_purchase_invoice(pid):
    con = get_db()
    cur = con.cursor()
    inv = cur.execute("SELECT status FROM purchase_invoices WHERE id=?", (pid,)).fetchone()
    if not inv:
        con.close()
        return {"ok": False, "msg": "الفاتورة غير موجودة."}
    if inv["status"] != "draft":
        con.close()
        return {"ok": False, "msg": "لا يمكن إلغاء الفاتورة إلا وهي في حالة مسودة (draft)."}
    cur.execute("UPDATE purchase_invoices SET status='cancelled' WHERE id=? AND status='draft'", (pid,))
    con.commit()
    con.close()
    return {"ok": True, "msg": "تم إلغاء الفاتورة المسودة."}


def receive_purchase_invoice(pid, user_id=None) -> dict:
    """
    استلام فاتورة شراء (مرة واحدة فقط):
    - يحول الحالة من draft إلى received
    - ينشئ حركة RECEIVED (IN) لكل سطر عبر _insert_received_movement (وليس كتابة مباشرة في stock)
    - أي محاولة استلام ثانية تترفض
    """
    con = get_db()
    cur = con.cursor()
    inv = cur.execute("SELECT * FROM purchase_invoices WHERE id=?", (pid,)).fetchone()
    if not inv:
        con.close()
        return {"ok": False, "msg": "الفاتورة غير موجودة."}
    if inv["status"] != "draft":
        con.close()
        return {"ok": False, "msg": f"لا يمكن استلام هذه الفاتورة لأن حالتها الحالية ({inv['status']}). الاستلام يتم مرة واحدة فقط."}

    chk = _check_warehouse_writable(cur, inv["warehouse_id"], allow_closing=False)
    if not chk["ok"]:
        con.close()
        return chk

    lines = cur.execute("SELECT * FROM purchase_invoice_lines WHERE invoice_id=? ORDER BY id", (pid,)).fetchall()
    if not lines:
        con.close()
        return {"ok": False, "msg": "الفاتورة لا تحتوي على أي سطور للاستلام."}

    # فحص إلزامي في السيرفر: ممنوع الاستلام لو أي سطر سعره صفر أو ناقص
    for ln in lines:
        if ln["unit_cost"] is None or float(ln["unit_cost"]) <= 0:
            con.close()
            return {
                "ok": False,
                "msg": "لا يمكن استلام الفاتورة لأن السعر لازم يتحدد الأول (يجب أن يكون سعر الوحدة أكبر من صفر لكل السطور)."
            }

    doc_no = _generate_doc_no("PINV")
    movement_ids = []
    try:
        for ln in lines:
            mid = _insert_received_movement(
                cur,
                warehouse_id=inv["warehouse_id"],
                item_id=ln["item_id"],
                qty=ln["qty"],
                unit_cost=ln["unit_cost"],
                reason_text=f"استلام فاتورة شراء #{inv['supplier_invoice_no']}",
                ref_no=inv["supplier_invoice_no"],
                user_id=user_id,
                doc_no=doc_no,
            )
            movement_ids.append(mid)

        cur.execute(
            "UPDATE purchase_invoices SET status='received', received_by=?, received_at=?, receive_doc_no=? WHERE id=? AND status='draft'",
            (user_id, cairo_now_iso(), doc_no, pid)
        )
        con.commit()
    except Exception as e:
        con.rollback()
        con.close()
        return {"ok": False, "msg": f"فشل استلام الفاتورة: {e}"}

    con.close()
    return {
        "ok": True,
        "msg": f"تم استلام الفاتورة #{inv['supplier_invoice_no']} وتسجيل {len(movement_ids)} حركة IN ({doc_no}).",
        "doc_no": doc_no,
        "movement_ids": movement_ids,
    }


def cancel_purchase_invoice_receipt(pid, reason: str, user_id=None) -> dict:
    """
    إلغاء استلام فاتورة شراء مستلمة بأمان:
    - يلغي (void) جميع حركات الاستلام المرتبطة برقم مستند الفاتورة مع سبب
    - يعيد حساب رصيد المخزن من الليدجر
    - يعيد الفاتورة إلى حالة draft ويمسح بيانات الاستلام حتى يمكن تعديلها أو استلامها مجدداً
    """
    reason_clean = (reason or "").strip()
    if not reason_clean:
        return {"ok": False, "msg": "سبب إلغاء استلام الفاتورة إجباري."}

    con = get_db()
    cur = con.cursor()
    inv = cur.execute("SELECT * FROM purchase_invoices WHERE id=?", (pid,)).fetchone()
    if not inv:
        con.close()
        return {"ok": False, "msg": "الفاتورة غير موجودة."}
    if inv["status"] != "received":
        con.close()
        return {"ok": False, "msg": "يمكن إلغاء الاستلام فقط للفواتير المستلمة (received)."}

    chk = _check_warehouse_writable(cur, inv["warehouse_id"], allow_closing=True)
    if not chk["ok"]:
        con.close()
        return chk

    doc_no = (inv["receive_doc_no"] or "").strip()
    affected_pairs = set()
    now_iso = cairo_now_iso()
    if doc_no:
        movs = cur.execute(
            "SELECT warehouse_id, item_id, qty FROM movements WHERE doc_no=? AND is_void=0",
            (doc_no,)
        ).fetchall()

        # التحقق قبل الإلغاء: هل سيصبح رصيد أي صنف سالباً بعد إلغاء الاستلام؟
        remove_by_pair = {}
        for m in movs:
            key = (m["warehouse_id"], m["item_id"])
            remove_by_pair[key] = remove_by_pair.get(key, 0.0) + abs(float(m["qty"]))
            affected_pairs.add(key)

        for (wid, iid), cancel_qty in remove_by_pair.items():
            row_stk = cur.execute("SELECT qty FROM stock WHERE warehouse_id=? AND item_id=?", (wid, iid)).fetchone()
            cur_qty = float(row_stk["qty"]) if row_stk else 0.0
            if (cur_qty - cancel_qty) < -1e-6:
                con.close()
                return {
                    "ok": False,
                    "msg": "لا يمكن إلغاء استلام الفاتورة لأن البضاعة اتصرفت أو اتحولت بعد الاستلام وسيؤدي الإلغاء إلى رصيد سالب."
                }

        cur.execute(
            "UPDATE movements SET is_void=1, void_reason=?, voided_by=?, voided_at=? WHERE doc_no=? AND is_void=0",
            (f"إلغاء استلام فاتورة #{inv['supplier_invoice_no']}: {reason_clean}", user_id, now_iso, doc_no)
        )

    cur.execute(
        "UPDATE purchase_invoices SET status='draft', received_by=NULL, received_at=NULL, receive_doc_no='' WHERE id=?",
        (pid,)
    )
    for wid, iid in affected_pairs:
        _sync_stock_pair(cur, wid, iid)

    con.commit()
    con.close()
    return {
        "ok": True,
        "msg": f"تم إلغاء استلام الفاتورة #{inv['supplier_invoice_no']} وإرجاعها إلى مسودة (draft) مع تحديث الرصيد."
    }


def get_last_purchase_prices():
    """تقرير بآخر سعر شراء لكل صنف من الفواتير المستلمة (received)"""
    con = get_db()
    rows = con.execute("""
        SELECT i.id AS item_id, i.code, i.name AS item_name, i.unit,
               l.unit_cost AS last_unit_cost, l.qty AS last_qty,
               p.invoice_date, p.supplier_invoice_no, s.name AS supplier_name
        FROM purchase_invoice_lines l
        JOIN purchase_invoices p ON p.id = l.invoice_id
        JOIN items i ON i.id = l.item_id
        JOIN suppliers s ON s.id = p.supplier_id
        WHERE p.status = 'received'
          AND l.id = (
              SELECT l2.id
              FROM purchase_invoice_lines l2
              JOIN purchase_invoices p2 ON p2.id = l2.invoice_id
              WHERE l2.item_id = l.item_id AND p2.status = 'received'
              ORDER BY p2.invoice_date DESC, p2.id DESC, l2.id DESC
              LIMIT 1
          )
        ORDER BY i.name
    """).fetchall()
    con.close()
    return [dict(r) for r in rows]


def get_purchases_report(supplier_id=None, warehouse_id=None, date_from=None, date_to=None):
    """تقرير المشتريات المستلمة (received) بفلترة على المورد والمستودع والفترة مع مجموع الكمية والقيمة"""
    con = get_db()
    q = """
        SELECT p.id AS invoice_id, p.supplier_invoice_no, p.invoice_date,
               s.id AS supplier_id, s.code AS supplier_code, s.name AS supplier_name,
               w.id AS warehouse_id, w.name AS warehouse_name,
               i.code AS item_code, i.name AS item_name, i.unit,
               l.qty, l.unit_cost, l.line_total
        FROM purchase_invoice_lines l
        JOIN purchase_invoices p ON p.id = l.invoice_id
        JOIN suppliers s ON s.id = p.supplier_id
        JOIN warehouses w ON w.id = p.warehouse_id
        JOIN items i ON i.id = l.item_id
        WHERE p.status = 'received'
    """
    params = []
    if supplier_id:
        q += " AND p.supplier_id = ?"
        params.append(int(supplier_id))
    if warehouse_id:
        q += " AND p.warehouse_id = ?"
        params.append(int(warehouse_id))
    if date_from:
        q += " AND p.invoice_date >= ?"
        params.append(date_from)
    if date_to:
        q += " AND p.invoice_date <= ?"
        params.append(date_to)
    q += " ORDER BY p.invoice_date DESC, p.id DESC, l.id ASC"

    rows = [dict(r) for r in con.execute(q, params).fetchall()]
    con.close()

    total_qty = round(sum(float(r["qty"]) for r in rows), 2)
    total_value = round(sum(float(r["line_total"]) for r in rows), 2)
    return {
        "rows": rows,
        "total_qty": total_qty,
        "total_value": total_value,
    }
