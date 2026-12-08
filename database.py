"""
IMPACT Warehouse System - Database Layer
Rule: Factory = Overhaul = Site Warehouse = Separate Account
Enhanced with Users, Role Management, Inventory Audit & Adjustments
"""

import os
import sqlite3
from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get("IMPACT_DB_PATH", os.path.join(BASE_DIR, "impact_warehouse.db"))


def get_db():
    con = sqlite3.connect(DB, timeout=30.0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL;")
    con.execute("PRAGMA busy_timeout=5000;")
    return con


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
            created_at    TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS items (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            code          TEXT UNIQUE NOT NULL,
            name          TEXT NOT NULL,
            unit          TEXT NOT NULL,
            unit_cost     REAL NOT NULL DEFAULT 0,
            category      TEXT NOT NULL DEFAULT 'General',
            min_alert_qty REAL NOT NULL DEFAULT 10,
            shelf_location TEXT NOT NULL DEFAULT '',
            cement_area    TEXT NOT NULL DEFAULT 'عام لكل الخطوط',
            created_at    TEXT NOT NULL DEFAULT (datetime('now'))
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
            type         TEXT    NOT NULL,   -- TRANSFERRED|RETURNED|CONSUMED|DAMAGED|LOSS|RECEIVED|ADJUSTMENT
            qty          REAL    NOT NULL,
            cost         REAL    NOT NULL DEFAULT 0,
            unit_cost    REAL    NOT NULL DEFAULT 0,
            date         TEXT    NOT NULL,
            note         TEXT    NOT NULL DEFAULT '',
            ref_no       TEXT    NOT NULL DEFAULT '',
            FOREIGN KEY (warehouse_id) REFERENCES warehouses(id),
            FOREIGN KEY (item_id)      REFERENCES items(id)
        );

        CREATE TABLE IF NOT EXISTS users (
            id                   INTEGER PRIMARY KEY AUTOINCREMENT,
            username             TEXT UNIQUE NOT NULL,
            password_hash        TEXT NOT NULL,
            full_name            TEXT NOT NULL,
            role                 TEXT NOT NULL,  -- 'admin' | 'manager' | 'accounts' | 'storekeeper'
            must_change_password INTEGER NOT NULL DEFAULT 0,
            created_at           TEXT NOT NULL DEFAULT (datetime('now'))
        );
    """)

    # إضافة الأعمدة الجديدة إذا كانت قاعدة البيانات سابقة
    for col_def in [
        ("min_alert_qty", "REAL NOT NULL DEFAULT 10"),
        ("shelf_location", "TEXT NOT NULL DEFAULT ''"),
        ("cement_area", "TEXT NOT NULL DEFAULT 'عام لكل الخطوط'")
    ]:
        try:
            cur.execute(f"ALTER TABLE items ADD COLUMN {col_def[0]} {col_def[1]};")
        except sqlite3.OperationalError:
            pass

    try:
        cur.execute("ALTER TABLE users ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0;")
    except sqlite3.OperationalError:
        pass

    # المستودع الرئيسي الدائم
    cur.execute("""
        INSERT OR IGNORE INTO warehouses (id, name, type, factory, overhaul_date, is_main)
        VALUES (1, 'IMPACT HQ - Main Warehouse', 'MAIN', 'HQ', '', 1)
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
        # إذا كان المستخدم موجوداً مسبقاً وما زال يستخدم كلمة المرور الافتراضية، أجبره على تغييرها
        existing = cur.execute("SELECT id, password_hash FROM users WHERE username=?", (u,)).fetchone()
        if existing and check_password_hash(existing["password_hash"], raw_pw):
            cur.execute("UPDATE users SET must_change_password=1 WHERE id=?", (existing["id"],))

    con.commit()
    con.close()


# ─── المستخدمين وإدارة الصلاحيات ──────────────────────────────────────────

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


VALID_ROLES = ("admin", "manager", "accounts", "storekeeper")


def get_all_users():
    con = get_db()
    users = con.execute("SELECT id, username, full_name, role, must_change_password, created_at FROM users ORDER BY id").fetchall()
    con.close()
    return [dict(u) for u in users]


def add_user(username, password, full_name, role, must_change_password=1):
    if role not in VALID_ROLES:
        raise ValueError(f"دور غير صالح: {role}")
    con = get_db()
    p_hash = generate_password_hash(password)
    con.execute(
        "INSERT INTO users (username, password_hash, full_name, role, must_change_password) VALUES (?,?,?,?,?)",
        (username, p_hash, full_name, role, int(bool(must_change_password)))
    )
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
        "INSERT INTO warehouses (name, type, factory, overhaul_date, is_main) "
        "VALUES (?,?,?,?,0)",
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


# ─── الأصناف ومولد الأكواد ───────────────────────────────────────────────────

def generate_smart_code(category_code="TLS", area_code="GEN", tool_code="AGR"):
    """
    توليد كود ذكي لمصانع الأسمنت:
    [التصنيف/القسم]-[منطقة المصنع]-[نوع الأداة]-[رقم تسلسلي]
    مثال: TLS-GEN-AGR-001 (صاروخ جلخ - عام)
    """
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
        "INSERT INTO items (code, name, unit, unit_cost, category, min_alert_qty, shelf_location, cement_area) VALUES (?,?,?,?,?,?,?,?)",
        (code, name, unit, unit_cost, category, min_alert_qty, shelf_location, cement_area)
    )
    con.commit()
    con.close()


def get_items():
    con = get_db()
    rows = con.execute("SELECT * FROM items ORDER BY name").fetchall()
    con.close()
    return rows


def get_item(iid):
    con = get_db()
    row = con.execute("SELECT * FROM items WHERE id=?", (iid,)).fetchone()
    con.close()
    return row


def update_item(iid, code, name, unit, unit_cost=None, category="General", min_alert_qty=10, shelf_location="", cement_area="عام لكل الخطوط"):
    con = get_db()
    if unit_cost is None:
        con.execute(
            "UPDATE items SET code=?, name=?, unit=?, category=?, min_alert_qty=?, shelf_location=?, cement_area=? WHERE id=?",
            (code, name, unit, category, min_alert_qty, shelf_location, cement_area, iid)
        )
    else:
        con.execute(
            "UPDATE items SET code=?, name=?, unit=?, unit_cost=?, category=?, min_alert_qty=?, shelf_location=?, cement_area=? WHERE id=?",
            (code, name, unit, unit_cost, category, min_alert_qty, shelf_location, cement_area, iid)
        )
    con.commit()
    con.close()


def delete_item(iid):
    """حذف صنف نهائياً مع أرصدته وحركاته"""
    con = get_db()
    con.execute("DELETE FROM stock WHERE item_id=?", (iid,))
    con.execute("DELETE FROM movements WHERE item_id=?", (iid,))
    con.execute("DELETE FROM items WHERE id=?", (iid,))
    con.commit()
    con.close()


def delete_warehouse(wid):
    """حذف مستودع فرعي بالكامل (لا يمكن حذف المستودع الرئيسي 1)"""
    if wid == 1:
        return False
    con = get_db()
    con.execute("DELETE FROM stock WHERE warehouse_id=?", (wid,))
    con.execute("DELETE FROM movements WHERE warehouse_id=?", (wid,))
    con.execute("DELETE FROM warehouses WHERE id=? AND is_main=0", (wid,))
    con.commit()
    con.close()
    return True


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


def set_main_stock_qty(item_id, new_qty, note="تعديل مباشر للرصيد"):
    """تعديل كمية الصنف في المستودع الرئيسي مباشرة (زيادة، إنقاص، أو تصفير)"""
    con = get_db()
    cur = con.cursor()
    cur.execute("SELECT qty FROM stock WHERE warehouse_id=1 AND item_id=?", (item_id,))
    row = cur.fetchone()
    old_qty = row[0] if row else 0.0
    diff = new_qty - old_qty

    cur.execute(
        "INSERT INTO stock (warehouse_id, item_id, qty) VALUES (1,?,?) "
        "ON CONFLICT(warehouse_id, item_id) DO UPDATE SET qty=?",
        (item_id, new_qty, new_qty)
    )
    cur.execute("SELECT unit_cost FROM items WHERE id=?", (item_id,))
    item_row = cur.fetchone()
    cost = item_row[0] if item_row else 0.0

    cur.execute(
        "INSERT INTO movements (warehouse_id, item_id, type, qty, cost, unit_cost, date, note) "
        "VALUES (1,?,?,?,?,?,?,?)",
        (item_id, 'ADJUSTMENT', diff, diff * cost, cost, datetime.now().isoformat(),
         f"{note} (الرصيد السابق: {old_qty:.2f} ⬅️ الجديد: {new_qty:.2f})")
    )
    con.commit()
    con.close()
    return True


# ─── المخزون والجرد والتسويات ───────────────────────────────────────────────

def add_to_main_stock(item_id, qty, ref_no=""):
    con = get_db()
    con.execute(
        "INSERT INTO stock (warehouse_id, item_id, qty) VALUES (1,?,?) "
        "ON CONFLICT(warehouse_id, item_id) DO UPDATE SET qty=qty+excluded.qty",
        (item_id, qty)
    )
    con.execute(
        "INSERT INTO movements (warehouse_id, item_id, type, qty, cost, unit_cost, date, note, ref_no) "
        "SELECT 1, ?, 'RECEIVED', ?, ?*unit_cost, unit_cost, ?, 'استلام في المستودع الرئيسي', ? "
        "FROM items WHERE id=?",
        (item_id, qty, qty, datetime.now().isoformat(), ref_no, item_id)
    )
    con.commit()
    con.close()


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
        WHERE s.warehouse_id = ?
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
        WHERE s.qty <= i.min_alert_qty
        ORDER BY s.qty ASC
    """).fetchall()
    con.close()
    return [dict(r) for r in rows]


def adjust_stock(warehouse_id, item_id, actual_qty, note="تسوية جردية", ref_no=""):
    """
    تسوية جردية: أمين المخزن يعدل الكمية لتطابق الجرد الفعلي،
    ويتم تسجيل الفارق كحركة تسوية ADJUSTMENT
    """
    con = get_db()
    cur = con.cursor()

    cur.execute("SELECT qty FROM stock WHERE warehouse_id=? AND item_id=?", (warehouse_id, item_id))
    row = cur.fetchone()
    current_qty = row[0] if row else 0.0

    diff = actual_qty - current_qty
    if abs(diff) < 0.0001:
        con.close()
        return {"ok": True, "msg": "الكمية مطابقة تماماً للمخزون، لا يوجد فارق."}

    cur.execute("SELECT unit_cost FROM items WHERE id=?", (item_id,))
    item_cost = cur.fetchone()[0]

    # تحديث الرصيد ليتطابق مع الفعلي
    cur.execute(
        "INSERT INTO stock (warehouse_id, item_id, qty) VALUES (?,?,?) "
        "ON CONFLICT(warehouse_id, item_id) DO UPDATE SET qty=?",
        (warehouse_id, item_id, actual_qty, actual_qty)
    )

    diff_cost = diff * item_cost
    note_full = f"{note} (فارق الجرد: {diff:+.2f})"

    cur.execute(
        "INSERT INTO movements (warehouse_id, item_id, type, qty, cost, unit_cost, date, note, ref_no) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (warehouse_id, item_id, 'ADJUSTMENT', diff, diff_cost, item_cost, datetime.now().isoformat(), note_full, ref_no)
    )
    last_id = cur.lastrowid
    con.commit()
    con.close()
    return {"ok": True, "msg": f"تمت التسوية بنجاح: الفارق ({diff:+.2f})", "movement_id": last_id}


# ─── الحركات والنقل ──────────────────────────────────────────────────────────

def transfer(site_wid: int, item_id: int, qty: float, unit_cost: float, note="", ref_no="") -> dict:
    con = get_db()
    cur = con.cursor()

    cur.execute("SELECT qty FROM stock WHERE warehouse_id=1 AND item_id=?", (item_id,))
    row = cur.fetchone()
    if not row or row[0] < qty:
        con.close()
        return {"ok": False, "msg": "الرصيد في المستودع الرئيسي غير كافٍ لإتمام التحويل!"}

    cur.execute("UPDATE stock SET qty=qty-? WHERE warehouse_id=1 AND item_id=?", (qty, item_id))
    cur.execute(
        "INSERT INTO stock (warehouse_id, item_id, qty) VALUES (?,?,?) "
        "ON CONFLICT(warehouse_id, item_id) DO UPDATE SET qty=qty+excluded.qty",
        (site_wid, item_id, qty)
    )
    cur.execute(
        "INSERT INTO movements (warehouse_id, item_id, type, qty, cost, unit_cost, date, note, ref_no) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (site_wid, item_id, 'TRANSFERRED', qty, qty * unit_cost, unit_cost,
         datetime.now().isoformat(), note or 'تحويل من المستودع الرئيسي', ref_no)
    )
    last_id = cur.lastrowid
    con.commit()
    con.close()
    return {"ok": True, "msg": f"تم تحويل {qty} وحدة بنجاح للمستودع الفرعي", "movement_id": last_id}


def record_movement(warehouse_id: int, item_id: int, mtype: str,
                    qty: float, unit_cost: float, note="", ref_no="") -> dict:
    valid = {'RETURNED', 'CONSUMED', 'DAMAGED', 'LOSS'}
    if mtype not in valid:
        return {"ok": False, "msg": f"نوع الحركة غير صحيح: {mtype}"}

    con = get_db()
    cur = con.cursor()

    cur.execute("SELECT qty FROM stock WHERE warehouse_id=? AND item_id=?", (warehouse_id, item_id))
    row = cur.fetchone()
    if not row or row[0] < qty:
        con.close()
        return {"ok": False, "msg": "الرصيد في هذا المستودع غير كافٍ لإتمام العملية!"}

    if mtype == 'RETURNED':
        cur.execute(
            "INSERT INTO stock (warehouse_id, item_id, qty) VALUES (1,?,?) "
            "ON CONFLICT(warehouse_id, item_id) DO UPDATE SET qty=qty+excluded.qty",
            (item_id, qty)
        )

    cur.execute("UPDATE stock SET qty=qty-? WHERE warehouse_id=? AND item_id=?", (qty, warehouse_id, item_id))
    cur.execute(
        "INSERT INTO movements (warehouse_id, item_id, type, qty, cost, unit_cost, date, note, ref_no) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (warehouse_id, item_id, mtype, qty, qty * unit_cost, unit_cost,
         datetime.now().isoformat(), note, ref_no)
    )
    last_id = cur.lastrowid
    con.commit()
    con.close()
    return {"ok": True, "msg": f"تم تسجيل حركة {mtype} بنجاح", "movement_id": last_id}


# ─── تفاصيل الحركة لطباعة الإذن ──────────────────────────────────────────────

def get_movement_details(mid):
    con = get_db()
    row = con.execute("""
        SELECT m.*, i.code, i.name AS item_name, i.unit,
               COALESCE(i.shelf_location, '') AS shelf_location,
               COALESCE(i.cement_area, 'عام لكل الخطوط') AS cement_area,
               w.name AS warehouse_name, w.factory, w.overhaul_date
        FROM movements m
        JOIN items i ON i.id = m.item_id
        JOIN warehouses w ON w.id = m.warehouse_id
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
        WHERE m.warehouse_id = ?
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
        WHERE m.warehouse_id = ?
        GROUP BY m.type, i.id, m.unit_cost
        ORDER BY m.type, i.name
    """, (warehouse_id,)).fetchall()

    stock = get_stock(warehouse_id)

    movements_raw = con.execute("""
        SELECT m.*, i.code, i.name AS item_name, i.unit
        FROM movements m
        JOIN items i ON i.id = m.item_id
        WHERE m.warehouse_id = ?
        ORDER BY m.date DESC
        LIMIT 200
    """, (warehouse_id,)).fetchall()

    con.close()

    result = {
        "summary": {r["type"]: {"qty": r["total_qty"], "cost": r["total_cost"]} for r in summary},
        "detail": [dict(r) for r in detail],
        "stock": [dict(r) for r in stock],
        "movements": [dict(r) for r in movements_raw],
    }

    for t in ('TRANSFERRED', 'RETURNED', 'CONSUMED', 'DAMAGED', 'LOSS', 'RECEIVED', 'ADJUSTMENT'):
        result["summary"].setdefault(t, {"qty": 0, "cost": 0})

    return result


def get_all_factories_report():
    con = get_db()
    rows = con.execute("""
        SELECT
            w.factory, w.overhaul_date, w.name AS warehouse_name,
            m.type,
            SUM(m.qty)  AS total_qty,
            SUM(m.cost) AS total_cost
        FROM movements m
        JOIN warehouses w ON w.id = m.warehouse_id
        WHERE w.is_main = 0
        GROUP BY w.id, m.type
        ORDER BY w.factory, w.overhaul_date, m.type
    """).fetchall()
    con.close()
    return [dict(r) for r in rows]


def get_movements_log(warehouse_id=None, mtype=None, date_from=None, date_to=None):
    con = get_db()
    q = """
        SELECT m.id, m.date, m.type, m.qty, m.cost, m.unit_cost, m.note, m.ref_no,
               i.code, i.name AS item_name, i.unit,
               w.name AS warehouse_name, w.factory
        FROM movements m
        JOIN items i ON i.id = m.item_id
        JOIN warehouses w ON w.id = m.warehouse_id
        WHERE 1=1
    """
    params = []
    if warehouse_id:
        q += " AND m.warehouse_id=?"; params.append(warehouse_id)
    if mtype:
        q += " AND m.type=?"; params.append(mtype)
    if date_from:
        q += " AND m.date >= ?"; params.append(date_from)
    if date_to:
        q += " AND m.date <= ?"; params.append(date_to + "T23:59:59")
    q += " ORDER BY m.date DESC LIMIT 500"
    rows = con.execute(q, params).fetchall()
    con.close()
    return [dict(r) for r in rows]


# ─── تحليلات المدير التنفيذي ────────────────────────────────────────────────

def get_manager_analytics():
    """إحصائيات وتحليلات شاملة للمدير العام"""
    con = get_db()

    # قيمة المخزون الحالي في الرئيسي وفي المواقع
    main_val = con.execute("""
        SELECT SUM(s.qty * i.unit_cost) FROM stock s JOIN items i ON i.id=s.item_id WHERE s.warehouse_id=1
    """).fetchone()[0] or 0.0

    sites_val = con.execute("""
        SELECT SUM(s.qty * i.unit_cost) FROM stock s JOIN items i ON i.id=s.item_id WHERE s.warehouse_id != 1
    """).fetchone()[0] or 0.0

    # إجمالي التكاليف حسب نوع الحركة لجميع المواقع
    totals_by_type = con.execute("""
        SELECT m.type, SUM(m.cost) AS total_cost, SUM(m.qty) AS total_qty
        FROM movements m JOIN warehouses w ON w.id=m.warehouse_id WHERE w.is_main=0
        GROUP BY m.type
    """).fetchall()
    type_map = {r["type"]: {"cost": r["total_cost"], "qty": r["total_qty"]} for r in totals_by_type}

    # مقارنة المصانع
    factories = con.execute("""
        SELECT w.factory, w.overhaul_date,
               SUM(CASE WHEN m.type='TRANSFERRED' THEN m.cost ELSE 0 END) AS transferred,
               SUM(CASE WHEN m.type='RETURNED' THEN m.cost ELSE 0 END) AS returned,
               SUM(CASE WHEN m.type='CONSUMED' THEN m.cost ELSE 0 END) AS consumed,
               SUM(CASE WHEN m.type='DAMAGED' THEN m.cost ELSE 0 END) AS damaged,
               SUM(CASE WHEN m.type='LOSS' THEN m.cost ELSE 0 END) AS loss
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
