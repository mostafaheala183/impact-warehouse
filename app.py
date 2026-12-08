"""
IMPACT Warehouse System - Flask Application
Production-Ready Cloud Version with Roles, Storekeeper Audit, Manager Executive Panel, Accounts & Admin
"""

import os
import hmac
import json
import time
import secrets
from datetime import datetime
from functools import wraps
from flask import (
    Flask, render_template, request, redirect, url_for,
    flash, jsonify, send_file, session, abort
)
import database as db


def _load_dotenv():
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if os.path.exists(env_path):
        with open(env_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)

db.init_db()

# فحص أمني عند الإقلاع: رفض التشغيل بدون SECRET_KEY حقيقي أو إذا وُجد مستخدم بكلمة مرور افتراضية
FORBIDDEN_SECRET_KEYS = {
    "",
    "CHANGE_ME_TO_A_STRONG_64_CHAR_RANDOM_HEX_SECRET",
    "IMPACT_WH_PRODUCTION_SECRET_KEY_98721",
    "IMPACT_WMS_CLOUD_PRODUCTION_KEY_2026",
}


def run_startup_security_checks():
    sk = (os.environ.get("SECRET_KEY") or "").strip()
    if sk in FORBIDDEN_SECRET_KEYS or len(sk) < 16:
        raise RuntimeError(
            "[SECURITY BOOT BLOCK] المتغير البيئي SECRET_KEY مفقود أو ضعيف! "
            "قم بنسخ .env.example إلى .env وتعيين SECRET_KEY عشوائي قوي قبل تشغيل النظام."
        )
    db.assert_no_default_passwords()


if os.environ.get("IMPACT_SKIP_BOOT_CHECKS") != "1":
    run_startup_security_checks()


def get_client_ip():
    """
    استخراج IP العميل الحقيقي:
    إذا كان الطلب قادماً من بروكسي موثوق (TRUSTED_PROXIES):
      - يأخذ CF-Connecting-IP إن وُجد (Cloudflare)
      - وإلا يأخذ آخر IP في X-Forwarded-For (وليس الأول لمنع التزوير)
      - وإلا X-Real-IP
    وإلا يستخدم request.remote_addr مباشرة.
    """
    remote = (request.remote_addr or "unknown").strip()
    trusted_raw = os.environ.get("TRUSTED_PROXIES", "127.0.0.1,::1")
    trusted = {p.strip() for p in trusted_raw.split(",") if p.strip()}
    if remote in trusted:
        cf_ip = (request.headers.get("CF-Connecting-IP") or "").strip()
        if cf_ip:
            return cf_ip
        xff = (request.headers.get("X-Forwarded-For") or "").strip()
        if xff:
            parts = [p.strip() for p in xff.split(",") if p.strip()]
            if parts:
                return parts[-1]
        xri = (request.headers.get("X-Real-IP") or "").strip()
        if xri:
            return xri
    return remote

PRICE_VIEW_ROLES = ("admin", "manager", "accounts")
PRICE_EDIT_ROLES = ("admin", "accounts")
PRICE_KEYS = frozenset({
    "unit_cost", "cost", "total_value", "total_cost",
    "opening_cost", "received_cost", "transferred_cost", "returned_cost", "consumed_cost",
    "damaged_cost", "loss_cost", "unreturned_cost", "total_loss_value",
    "adjustment_cost", "reconciliation_diff_egp", "diff_egp",
    "total_amount", "line_total", "last_unit_cost",
})


def can_view_prices(role=None):
    r = role if role is not None else session.get("role")
    return r in PRICE_VIEW_ROLES


def can_edit_prices(role=None):
    r = role if role is not None else session.get("role")
    return r in PRICE_EDIT_ROLES


def _get_session_user():
    uid = session.get("user_id")
    if not uid:
        return None
    u = db.get_user_by_id(uid)
    if u:
        return u
    return {
        "id": uid,
        "username": session.get("username"),
        "full_name": session.get("full_name"),
        "role": session.get("role"),
        "assigned_warehouse_id": None,
    }


def can_access_warehouse(wid, user=None):
    """
    دالة صلاحية موحدة للوصول للمخازن:
    - أمين المخزن ممنوع من المستودع الرئيسي (wid=1 / is_main=1) نهائياً.
    - إذا كان لأمين المخزن مخزن معيّن (assigned_warehouse_id) يُسمح له به فقط.
    - إذا كان التعيين فارغاً (None) يُسمح له بالمواقع الفرعية كلها (وليس الرئيسي).
    - باقي الأدوار (admin/manager/accounts) مسموح لها بكل المخازن.
    """
    if wid is None:
        return False
    wh = db.get_warehouse(int(wid))
    if not wh:
        return False
    u = user if user is not None else _get_session_user()
    if not u:
        return False
    if u.get("role") == "storekeeper":
        if wh["is_main"] or int(wid) == 1:
            return False
        assigned = u.get("assigned_warehouse_id")
        if assigned is not None:
            return int(assigned) == int(wid)
        return True
    return True


def require_warehouse_access(wid):
    if not can_access_warehouse(wid):
        abort(403, description="غير مصرح لك بالوصول أو تنفيذ عمليات على هذا المخزن.")
    return db.get_warehouse(int(wid))


def strip_prices(data):
    """إزالة أي حقول أسعار أو قيم مالية قبل إرسالها للقالب عند عدم امتلاك صلاحية الأسعار"""
    if isinstance(data, list):
        return [strip_prices(x) for x in data]
    if hasattr(data, "keys"):
        return {k: strip_prices(data[k]) for k in data.keys() if k not in PRICE_KEYS}
    return data


def generate_csrf_token():
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_hex(32)
    return session["_csrf_token"]


# ═══════════════════════════════════════════════════════════════════════════════
# BEFORE REQUEST: CSRF PROTECTION & FORCED PASSWORD CHANGE
# ═══════════════════════════════════════════════════════════════════════════════

@app.before_request
def security_guards():
    # 1. التحقق من CSRF في كل عمليات التعديل/الإضافة/الحذف
    if request.method in ("POST", "PUT", "DELETE", "PATCH"):
        if not app.config.get("WTF_CSRF_ENABLED", True):
            pass
        else:
            token = session.get("_csrf_token")
            form_token = request.form.get("csrf_token") or request.headers.get("X-CSRFToken")
            if not token or not form_token or not hmac.compare_digest(str(token), str(form_token)):
                abort(400, description="رمز الحماية (CSRF Token) مفقود أو غير صالح. يرجى تحديث الصفحة والمحاولة مرة أخرى.")

    # 2. إجبار تغيير كلمة المرور الافتراضية عند أول دخول
    if "user_id" in session and session.get("must_change_password"):
        allowed = {"change_password", "logout", "login", "static"}
        if request.endpoint not in allowed:
            flash("يجب تغيير كلمة المرور الافتراضية أولاً قبل استخدام النظام.", "warning")
            return redirect(url_for("change_password"))


# ═══════════════════════════════════════════════════════════════════════════════
# CONTEXT PROCESSOR & AUTH DECORATORS
# ═══════════════════════════════════════════════════════════════════════════════

@app.context_processor
def inject_global_data():
    current_user = None
    view_prices = False
    edit_prices = False
    sidebar_wh = []
    alerts = []

    if "user_id" in session:
        current_user = {
            "id": session.get("user_id"),
            "username": session.get("username"),
            "full_name": session.get("full_name"),
            "role": session.get("role"),
            "must_change_password": bool(session.get("must_change_password")),
        }
        view_prices = can_view_prices()
        edit_prices = can_edit_prices()
        all_sites = db.get_warehouses("SITE")
        u_obj = _get_session_user()
        sidebar_wh = [w for w in all_sites if can_access_warehouse(w["id"], user=u_obj)]
        raw_alerts = db.get_low_stock_alerts()
        alerts = raw_alerts if view_prices else strip_prices(raw_alerts)

    return {
        "sidebar_warehouses": sidebar_wh,
        "now": db.cairo_now().strftime("%Y-%m-%d %H:%M"),
        "current_user": current_user,
        "low_stock_alerts": alerts,
        "can_view_prices": view_prices,
        "can_edit_prices": edit_prices,
        "can_access_warehouse": can_access_warehouse,
        "csrf_token": generate_csrf_token,
    }


def login_required(roles=None):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if "user_id" not in session:
                flash("يرجى تسجيل الدخول للوصول إلى هذه الشاشة.", "warning")
                return redirect(url_for("login", next=request.url))
            if roles and session.get("role") not in roles:
                flash("عفواً، لا تملك الصلاحية للوصول إلى هذه الصفحة.", "danger")
                return redirect(url_for("index"))
            return f(*args, **kwargs)
        return decorated_function
    return decorator


# ═══════════════════════════════════════════════════════════════════════════════
# AUTHENTICATION (الوحيد المفتوح بدون تسجيل دخول هو /login)
# ═══════════════════════════════════════════════════════════════════════════════

def _format_lockout_message(lock_info: dict) -> str:
    mins = max(1, (int(lock_info["remaining"]) + 59) // 60)
    reason = lock_info.get("reason")
    if reason == "user_global":
        return f"⛔ تم قفل هذا الحساب لمدة {mins} دقيقة بعد تجاوز 20 محاولة فاشلة من عناوين IP متعددة."
    if reason == "ip":
        return f"⛔ تم قفل الدخول من هذه الشبكة (IP) لمدة {mins} دقيقة بعد تجاوز 50 محاولة فاشلة."
    return f"⛔ تم قفل تسجيل الدخول لهذا الحساب لمدة {mins} دقيقة بعد تجاوز 5 محاولات فاشلة."


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        client_ip = get_client_ip()

        lock_info = db.check_login_lockout_info(client_ip, username)
        if lock_info["remaining"] > 0:
            flash(_format_lockout_message(lock_info), "danger")
            return render_template("login.html"), 429

        user = db.authenticate_user(username, password)
        if user:
            db.clear_login_failures(client_ip, username)
            # تجديد الجلسة ومنع session fixation مع الحفاظ على CSRF token جديد
            session.clear()
            session["_csrf_token"] = secrets.token_hex(32)
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            session["full_name"] = user["full_name"]
            session["role"] = user["role"]
            session["must_change_password"] = bool(user.get("must_change_password", 0))

            if session["must_change_password"]:
                flash("مرحباً بك! يرجى تغيير كلمة المرور الافتراضية للمتابعة.", "warning")
                return redirect(url_for("change_password"))

            flash(f"مرحباً بك يا {user['full_name']}! تم تسجيل الدخول بنجاح.", "success")
            if user["role"] == "admin":
                return redirect(url_for("admin_dashboard"))
            elif user["role"] in ("manager", "accounts"):
                return redirect(url_for("manager_dashboard"))
            elif user["role"] == "storekeeper":
                return redirect(url_for("storekeeper_dashboard"))
            return redirect(url_for("index"))
        else:
            fail_info = db.record_login_failure_info(client_ip, username)
            if fail_info["remaining"] > 0:
                flash(_format_lockout_message(fail_info), "danger")
                return render_template("login.html"), 429
            flash("اسم المستخدم أو كلمة المرور غير صحيحة.", "danger")
    return render_template("login.html")


@app.route("/change-password", methods=["GET", "POST"])
@login_required()
def change_password():
    if request.method == "POST":
        current_pw = request.form.get("current_password", "")
        new_pw = request.form.get("new_password", "")
        confirm_pw = request.form.get("confirm_password", "")

        user = db.authenticate_user(session["username"], current_pw)
        if not user:
            flash("كلمة المرور الحالية غير صحيحة.", "danger")
            return render_template("change_password.html")
        if len(new_pw) < 6:
            flash("كلمة المرور الجديدة يجب أن لا تقل عن 6 أحرف.", "danger")
            return render_template("change_password.html")
        if new_pw != confirm_pw:
            flash("تأكيد كلمة المرور غير مطابق.", "danger")
            return render_template("change_password.html")
        if new_pw == current_pw:
            flash("كلمة المرور الجديدة يجب أن تختلف عن كلمة المرور الحالية.", "danger")
            return render_template("change_password.html")

        db.update_user_password(session["user_id"], new_pw, must_change_password=0)
        session["must_change_password"] = False
        flash("✅ تم تغيير كلمة المرور بنجاح. يمكنك الآن استخدام النظام.", "success")

        role = session.get("role")
        if role == "admin":
            return redirect(url_for("admin_dashboard"))
        elif role in ("manager", "accounts"):
            return redirect(url_for("manager_dashboard"))
        elif role == "storekeeper":
            return redirect(url_for("storekeeper_dashboard"))
        return redirect(url_for("index"))

    return render_template("change_password.html")


@app.route("/logout")
@login_required()
def logout():
    session.clear()
    flash("تم تسجيل الخروج بنجاح.", "info")
    return redirect(url_for("login"))


# ═══════════════════════════════════════════════════════════════════════════════
# 1. شاشة الأدمن (المسؤول عن كل شيء)
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/admin")
@login_required(roles=["admin"])
def admin_dashboard():
    users = db.get_all_users()
    warehouses = db.get_warehouses()
    items = db.get_items()
    alerts = db.get_low_stock_alerts()
    analytics = db.get_manager_analytics()
    unlinked_legacy = db.count_unlinked_legacy_movements()
    return render_template(
        "admin.html",
        users=users,
        warehouses=warehouses,
        items=items,
        alerts=alerts,
        analytics=analytics,
        unlinked_legacy=unlinked_legacy,
    )


@app.route("/admin/user/add", methods=["POST"])
@login_required(roles=["admin"])
def admin_add_user():
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    full_name = request.form.get("full_name", "").strip()
    role = request.form.get("role", "storekeeper")
    assigned_wid_raw = request.form.get("assigned_warehouse_id", "").strip()
    assigned_wid = int(assigned_wid_raw) if assigned_wid_raw.isdigit() else None
    if not username or not password or not full_name:
        flash("جميع حقول المستخدم مطلوبة.", "danger")
        return redirect(url_for("admin_dashboard"))
    try:
        db.add_user(username, password, full_name, role, must_change_password=1, assigned_warehouse_id=assigned_wid)
        flash(f"✅ تم إنشاء المستخدم '{full_name}' بنجاح (سيُطلب منه تغيير كلمة السر أول دخول).", "success")
    except Exception as e:
        flash(f"خطأ أثناء إنشاء المستخدم: {e}", "danger")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/user/password", methods=["POST"])
@login_required(roles=["admin"])
def admin_update_password():
    uid = int(request.form.get("user_id"))
    new_pass = request.form.get("new_password", "")
    if len(new_pass) < 6:
        flash("كلمة المرور يجب أن لا تقل عن 6 أحرف.", "danger")
    else:
        db.update_user_password(uid, new_pass, must_change_password=1)
        flash("✅ تم تحديث كلمة المرور بنجاح.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/user/delete/<int:uid>", methods=["POST"])
@login_required(roles=["admin"])
def admin_delete_user(uid):
    db.delete_user(uid)
    flash("تم حذف المستخدم.", "info")
    return redirect(url_for("admin_dashboard"))


# ═══════════════════════════════════════════════════════════════════════════════
# 2. شاشة المدير والحسابات (لوحة القيادة التنفيذية والتقارير)
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/manager")
@login_required(roles=["admin", "manager", "accounts"])
def manager_dashboard():
    analytics = db.get_manager_analytics()
    all_report = db.get_all_factories_report()
    warehouses = db.get_warehouses()
    alerts = db.get_low_stock_alerts()
    return render_template(
        "manager.html",
        analytics=analytics,
        all_report=all_report,
        warehouses=warehouses,
        alerts=alerts,
        analytics_json=json.dumps(analytics)
    )


@app.route("/manager/print-report")
@login_required(roles=["admin", "manager", "accounts"])
def print_executive_report():
    analytics = db.get_manager_analytics()
    all_report = db.get_all_factories_report()
    warehouses = db.get_warehouses()
    return render_template(
        "print_executive_report.html",
        analytics=analytics,
        all_report=all_report,
        warehouses=warehouses
    )


# ═══════════════════════════════════════════════════════════════════════════════
# 3. شاشة مسؤول المخزن (الجرد الشامل، التعديلات، الاستلام والتسويات)
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/storekeeper")
@login_required(roles=["admin", "storekeeper"])
def storekeeper_dashboard():
    u_obj = _get_session_user()
    site_warehouses = [w for w in db.get_warehouses("SITE") if can_access_warehouse(w["id"], user=u_obj)]

    wid_arg = request.args.get("wid", "").strip()
    if wid_arg:
        if not wid_arg.isdigit():
            abort(400, description="معرف المستودع غير صالح.")
        wid = int(wid_arg)
        selected_wh = require_warehouse_access(wid)
        if selected_wh["is_main"] or wid == 1:
            abort(403, description="شاشة الجرد مخصصة للمخازن الفرعية فقط.")
    else:
        selected_wh = site_warehouses[0] if site_warehouses else None

    stock = [dict(r) for r in db.get_stock(selected_wh["id"])] if selected_wh else []
    items = [dict(r) for r in db.get_items()]
    alerts = db.get_low_stock_alerts()

    if not can_view_prices():
        stock = strip_prices(stock)
        items = strip_prices(items)
        alerts = strip_prices(alerts)

    return render_template(
        "storekeeper.html",
        selected_wh=selected_wh,
        stock=stock,
        warehouses=site_warehouses,
        items=items,
        alerts=alerts
    )


@app.route("/storekeeper/adjust", methods=["POST"])
@login_required(roles=["admin", "storekeeper"])
def storekeeper_adjust():
    warehouse_id = int(request.form.get("warehouse_id"))
    wh = require_warehouse_access(warehouse_id)
    if wh["is_main"] or warehouse_id == 1:
        abort(403, description="ممنوع إجراء تسوية جردية على المستودع الرئيسي.")

    item_id = int(request.form.get("item_id"))
    actual_qty = float(request.form.get("actual_qty", 0))
    reason = (request.form.get("reason") or request.form.get("note") or "").strip()
    ref_no = request.form.get("ref_no", "AUDIT-" + db.cairo_now().strftime("%Y%m%d"))

    if not reason:
        flash("❌ سبب التسوية إجباري ولا يمكن تركه فارغاً.", "danger")
        return redirect(url_for("storekeeper_dashboard", wid=warehouse_id))

    res = db.adjust_stock(
        warehouse_id, item_id, actual_qty, note=reason, ref_no=ref_no,
        user_id=session.get("user_id"), reason=reason
    )
    if res["ok"]:
        flash(f"✅ {res['msg']}", "success")
    else:
        flash(f"❌ {res['msg']}", "danger")
    return redirect(url_for("storekeeper_dashboard", wid=warehouse_id))


@app.route("/api/generate-code")
@login_required()
def api_generate_code():
    cat = request.args.get("cat", "TLS")
    area = request.args.get("area", "GEN")
    tool = request.args.get("tool", "AGR")
    code = db.generate_smart_code(cat, area, tool)
    return jsonify({"code": code})


@app.route("/storekeeper/item/edit", methods=["POST"])
@login_required(roles=["admin", "storekeeper"])
def storekeeper_edit_item():
    iid = int(request.form.get("item_id"))
    code = request.form.get("code", "").strip()
    name = request.form.get("name", "").strip()
    unit = request.form.get("unit", "").strip()
    category = request.form.get("category", "General").strip()
    min_alert = float(request.form.get("min_alert_qty", 10))
    shelf_loc = request.form.get("shelf_location", "").strip()
    cement_area = request.form.get("cement_area", "عام لكل الخطوط").strip()

    existing = db.get_item(iid)
    if not existing:
        flash("الصنف غير موجود.", "danger")
        return redirect(url_for("storekeeper_dashboard"))

    unit_cost = None
    if can_edit_prices():
        if "unit_cost" in request.form and request.form.get("unit_cost", "").strip() != "":
            unit_cost = float(request.form.get("unit_cost"))
    else:
        if "unit_cost" in request.form and request.form.get("unit_cost", "").strip() != "":
            submitted_cost = float(request.form.get("unit_cost"))
            if abs(submitted_cost - float(existing["unit_cost"])) > 1e-6:
                abort(403, description="غير مسموح بتعديل سعر الوحدة إلا للأدمن أو الحسابات.")

    try:
        db.update_item(
            iid, code, name, unit, unit_cost, category, min_alert, shelf_loc, cement_area,
            user_id=session.get("user_id")
        )
        flash(f"✅ تم تحديث بيانات وموقع الصنف '{name}' بنجاح.", "success")
    except Exception as e:
        flash(f"خطأ: {e}", "danger")
    return redirect(url_for("storekeeper_dashboard"))


# ═══════════════════════════════════════════════════════════════════════════════
# طباعة إذن الصرف / التحويل / الاستلام (VOUCHER)
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/voucher/<int:mid>")
@login_required()
def print_voucher(mid):
    mov = db.get_movement_details(mid)
    if not mov:
        flash("رقم الحركة غير موجود.", "danger")
        return redirect(url_for("index"))
    require_warehouse_access(mov["warehouse_id"])
    if not can_view_prices():
        mov = strip_prices(mov)
    return render_template("voucher.html", mov=mov)


# ═══════════════════════════════════════════════════════════════════════════════
# HOME & FACTORY DASHBOARD
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/")
@login_required()
def index():
    warehouses = db.get_warehouses()
    main_stock = [dict(r) for r in db.get_main_stock_summary()]
    items = [dict(r) for r in db.get_items()]
    site_wh = [w for w in warehouses if not w["is_main"]]

    totals = {}
    if can_view_prices():
        all_report = db.get_all_factories_report()
        for r in all_report:
            t = r["type"]
            totals[t] = totals.get(t, 0) + r["total_cost"]
    else:
        main_stock = strip_prices(main_stock)
        items = strip_prices(items)

    return render_template(
        "index.html",
        warehouses=warehouses,
        site_wh=site_wh,
        main_stock=main_stock,
        totals=totals,
        items=items,
        now=datetime.now().strftime("%Y-%m-%d %H:%M")
    )


@app.route("/new-site", methods=["POST"])
@login_required(roles=["admin", "manager", "storekeeper"])
def new_site():
    factory = request.form.get("factory", "").strip()
    odate   = request.form.get("overhaul_date", "").strip()
    if not factory or not odate:
        flash("اسم المصنع وتاريخ الأوفرهول مطلوبان.", "danger")
        return redirect(url_for("index"))

    existing = db.get_site_warehouse(factory, odate)
    if existing:
        flash(f"المستودع موجود بالفعل: {existing['name']}", "warning")
        return redirect(url_for("factory_dashboard", wid=existing["id"]))

    wid = db.create_site_warehouse(factory, odate)
    flash(f"✅ تم إنشاء مستودع موقع جديد لـ {factory} / {odate}", "success")
    return redirect(url_for("factory_dashboard", wid=wid))


@app.route("/items")
@login_required()
def items_page():
    items = [dict(r) for r in db.get_items()]
    main_stock = [dict(r) for r in db.get_main_stock_summary()]
    if not can_view_prices():
        items = strip_prices(items)
        main_stock = strip_prices(main_stock)
    return render_template("items.html", items=items, main_stock=main_stock)


@app.route("/items/add", methods=["POST"])
@login_required(roles=["admin", "accounts", "storekeeper"])
def add_item():
    code        = request.form.get("code", "").strip()
    name        = request.form.get("name", "").strip()
    unit        = request.form.get("unit", "").strip()
    category    = request.form.get("category", "General").strip()
    min_alert   = float(request.form.get("min_alert_qty", 10))
    shelf_loc   = request.form.get("shelf_location", "").strip()
    cement_area = request.form.get("cement_area", "عام لكل الخطوط").strip()

    if can_edit_prices():
        unit_cost = float(request.form.get("unit_cost", 0) or 0)
    else:
        raw_cost = request.form.get("unit_cost", "").strip()
        if raw_cost and float(raw_cost) != 0:
            abort(403, description="غير مسموح بتحديد سعر الوحدة إلا للأدمن أو الحسابات.")
        unit_cost = 0.0

    if not code or not name or not unit:
        flash("الكود، الاسم، والوحدة حقول إجبارية.", "danger")
        return redirect(url_for("items_page"))

    try:
        db.add_item(code, name, unit, unit_cost, category, min_alert, shelf_loc, cement_area)
        flash(f"✅ تم إضافة الصنف '{name}' بنجاح في الموقع: {shelf_loc or 'لم يحدد'}.", "success")
    except Exception as e:
        flash(f"خطأ: {str(e)}", "danger")

    return redirect(url_for("items_page"))


@app.route("/items/receive", methods=["POST"])
@login_required(roles=["admin", "storekeeper"])
def receive_stock():
    # الاستلام في المستودع الرئيسي (wid=1) — أمين المخزن ممنوع من الرئيسي نهائياً
    require_warehouse_access(1)
    item_id = int(request.form.get("item_id"))
    qty     = float(request.form.get("qty", 0))
    ref_no  = request.form.get("ref_no", "")
    reason  = (request.form.get("reason") or request.form.get("note") or "").strip()
    if qty <= 0:
        flash("الكمية يجب أن تكون أكبر من صفر.", "danger")
        return redirect(url_for("items_page"))
    if not reason:
        flash("❌ سبب الاستلام إجباري ولا يمكن تركه فارغاً.", "danger")
        return redirect(url_for("items_page"))
    db.add_to_main_stock(
        item_id, qty, ref_no,
        user_id=session.get("user_id"),
        reason=reason
    )
    flash(f"✅ تم استلام {qty} وحدة في المستودع الرئيسي بنجاح.", "success")
    return redirect(url_for("items_page"))


@app.route("/items/edit", methods=["POST"])
@login_required(roles=["admin", "accounts", "storekeeper"])
def items_edit():
    iid = int(request.form.get("item_id"))
    code = request.form.get("code", "").strip()
    name = request.form.get("name", "").strip()
    unit = request.form.get("unit", "").strip()
    category = request.form.get("category", "General").strip()
    min_alert = float(request.form.get("min_alert_qty", 10))
    shelf_loc = request.form.get("shelf_location", "").strip()
    cement_area = request.form.get("cement_area", "عام لكل الخطوط").strip()

    existing = db.get_item(iid)
    if not existing:
        flash("الصنف غير موجود.", "danger")
        return redirect(url_for("items_page"))

    unit_cost = None
    if can_edit_prices():
        if "unit_cost" in request.form and request.form.get("unit_cost", "").strip() != "":
            unit_cost = float(request.form.get("unit_cost"))
    else:
        if "unit_cost" in request.form and request.form.get("unit_cost", "").strip() != "":
            submitted_cost = float(request.form.get("unit_cost"))
            if abs(submitted_cost - float(existing["unit_cost"])) > 1e-6:
                abort(403, description="غير مسموح بتعديل سعر الوحدة إلا للأدمن أو الحسابات.")

    try:
        db.update_item(
            iid, code, name, unit, unit_cost, category, min_alert, shelf_loc, cement_area,
            user_id=session.get("user_id")
        )
        flash(f"✅ تم تحديث بيانات الصنف '{name}' بنجاح.", "success")
    except Exception as e:
        flash(f"خطأ أثناء التعديل: {e}", "danger")
    return redirect(url_for("items_page"))


@app.route("/items/delete/<int:iid>", methods=["POST"])
@login_required(roles=["admin"])
def items_delete(iid):
    reason = request.form.get("reason", "إيقاف / أرشفة الصنف من المستودع").strip() or "إيقاف الصنف"
    try:
        res = db.void_item(iid, reason=reason, user_id=session.get("user_id"))
        flash(f"🗂️ {res['msg']}", "info")
    except Exception as e:
        flash(f"خطأ أثناء إيقاف الصنف: {e}", "danger")
    return redirect(url_for("items_page"))


@app.route("/warehouse/delete/<int:wid>", methods=["POST"])
@login_required(roles=["admin"])
def warehouse_delete(wid):
    flash("⛔ ممنوع حذف المستودعات حفاظاً على سجل الحركات والتدقيق. يمكنك إقفال العمرة بدلاً من الحذف.", "warning")
    return redirect(url_for("factory_dashboard", wid=wid) if wid != 1 else url_for("index"))


@app.route("/movements/void/<int:mid>", methods=["POST"])
@login_required(roles=["admin", "manager", "accounts"])
def void_movement_route(mid):
    reason = request.form.get("void_reason", "").strip()
    res = db.void_movement(mid, reason, user_id=session.get("user_id"))
    if res["ok"]:
        flash(f"✅ {res['msg']}", "warning")
    else:
        flash(f"❌ {res['msg']}", "danger")
    return redirect(request.referrer or url_for("movement_log"))


@app.route("/admin/rebuild-stock", methods=["POST"])
@login_required(roles=["admin"])
def admin_rebuild_stock():
    unlinked = db.count_unlinked_legacy_movements()
    if unlinked["total"] > 0:
        flash(
            f"⛔ تم إيقاف إعادة البناء! يوجد {unlinked['total']} حركة قديمة غير مربوطة "
            f"(تحويلات: {unlinked['unlinked_transfers']}، مرتجعات: {unlinked['unlinked_returns']}). "
            f"شغّل `python migrate_legacy_ledger.py` أولاً.",
            "danger"
        )
        return redirect(url_for("admin_dashboard"))
    try:
        res = db.rebuild_stock()
        before_map = {w["id"]: w["total_qty"] for w in res["before"]}
        summary_parts = [
            f"{w['name']}: {before_map.get(w['id'], 0):.1f} ⬅️ {w['total_qty']:.1f}"
            for w in res["after"]
        ]
        flash(
            f"✅ تم إعادة بناء جدول الأرصدة ({res['rows_written']} رصيد من {res['movements_processed']} حركة). "
            + " | ".join(summary_parts),
            "success"
        )
    except RuntimeError as e:
        flash(f"⛔ {e}", "danger")
    return redirect(url_for("admin_dashboard"))


@app.route("/warehouse/edit", methods=["POST"])
@login_required(roles=["admin", "manager"])
def warehouse_edit():
    wid = int(request.form.get("warehouse_id"))
    factory = request.form.get("factory", "").strip()
    overhaul_date = request.form.get("overhaul_date", "").strip()
    try:
        db.update_warehouse(wid, factory, overhaul_date)
        flash(f"✅ تم تحديث بيانات المستودع/الموقع '{factory}' بنجاح.", "success")
    except Exception as e:
        flash(f"خطأ أثناء تحديث بيانات المستودع: {e}", "danger")
    return redirect(url_for("factory_dashboard", wid=wid))


@app.route("/factory/<int:wid>/status", methods=["POST"])
@login_required(roles=["admin", "manager", "accounts"])
def factory_set_status(wid):
    new_status = request.form.get("status", "").upper()
    res = db.set_warehouse_status(wid, new_status, user_id=session.get("user_id"))
    if res["ok"]:
        flash(f"✅ {res['msg']}", "success")
        if new_status == "CLOSED":
            return redirect(url_for("overhaul_closing_report", wid=wid))
    else:
        flash(f"❌ {res['msg']}", "danger")
    return redirect(url_for("factory_dashboard", wid=wid))


@app.route("/factory/<int:wid>/closing-report")
@login_required()
def overhaul_closing_report(wid):
    if wid == 1:
        abort(404, description="المستودع الرئيسي (IMPACT HQ) ليس عمرة ولا يوجد له تقرير إقفال.")
    wh = require_warehouse_access(wid)
    if wh["is_main"]:
        abort(404, description="المستودع الرئيسي ليس عمرة ولا يوجد له تقرير إقفال.")
    report = db.get_overhaul_closing_report(wid)
    if not report:
        abort(404, description="المستودع غير موجود.")
    if not can_view_prices():
        report = strip_prices(report)
    return render_template("closing_report.html", report=report)


@app.route("/reports/purchases")
@login_required(roles=["admin", "manager", "accounts"])
def purchases_report():
    supplier_id = request.args.get("supplier_id", "").strip()
    warehouse_id = request.args.get("warehouse_id", "").strip()
    date_from = request.args.get("from", "").strip() or None
    date_to = request.args.get("to", "").strip() or None

    data = db.get_purchases_report(
        supplier_id=int(supplier_id) if supplier_id.isdigit() else None,
        warehouse_id=int(warehouse_id) if warehouse_id.isdigit() else None,
        date_from=date_from,
        date_to=date_to,
    )
    return render_template(
        "purchases_report.html",
        data=data,
        suppliers=db.get_suppliers(only_active=False),
        warehouses=db.get_warehouses(),
        filters={
            "supplier_id": supplier_id,
            "warehouse_id": warehouse_id,
            "from": date_from or "",
            "to": date_to or "",
        },
    )


@app.route("/reports/loss")
@login_required(roles=["admin", "manager", "accounts"])
def loss_report():
    factory = request.args.get("factory", "").strip() or None
    date_from = request.args.get("from", "").strip() or None
    date_to = request.args.get("to", "").strip() or None
    data = db.get_loss_summary_report(factory=factory, date_from=date_from, date_to=date_to)
    return render_template(
        "loss_report.html",
        data=data,
        filters={"factory": factory or "", "from": date_from or "", "to": date_to or ""}
    )


@app.route("/factory/<int:wid>")
@login_required()
def factory_dashboard(wid):
    warehouse = require_warehouse_access(wid)

    dash   = db.get_factory_dashboard(wid)
    items  = [dict(r) for r in db.get_items()]
    all_wh = db.get_warehouses()

    if not can_view_prices():
        dash = strip_prices(dash)
        items = strip_prices(items)

    return render_template(
        "factory_dashboard.html",
        warehouse=warehouse,
        dash=dash,
        items=items,
        all_wh=all_wh,
        summary_json=json.dumps(dash["summary"]),
        now=datetime.now().strftime("%Y-%m-%d %H:%M")
    )


@app.route("/transfer", methods=["POST"])
@login_required(roles=["admin", "storekeeper"])
def transfer():
    site_wid = int(request.form.get("site_wid"))
    require_warehouse_access(site_wid)
    item_id  = int(request.form.get("item_id"))
    qty      = float(request.form.get("qty", 0))
    note     = request.form.get("note", "")
    ref_no   = request.form.get("ref_no", "")

    item = db.get_item(item_id)
    if not item:
        flash("الصنف غير موجود.", "danger")
        return redirect(url_for("factory_dashboard", wid=site_wid))

    if can_edit_prices() and request.form.get("unit_cost", "").strip() != "":
        unit_cost = float(request.form.get("unit_cost"))
    else:
        unit_cost = float(item["unit_cost"])

    if qty <= 0:
        flash("الكمية يجب أن تكون أكبر من صفر.", "danger")
        return redirect(url_for("factory_dashboard", wid=site_wid))

    reason   = (request.form.get("reason") or note or "").strip()
    if not reason:
        flash("❌ سبب التحويل إجباري ولا يمكن تركه فارغاً.", "danger")
        return redirect(url_for("factory_dashboard", wid=site_wid))

    res = db.transfer(
        site_wid, item_id, qty, unit_cost, note, ref_no,
        user_id=session.get("user_id"), reason=reason
    )
    if res["ok"]:
        flash(f"✅ {res['msg']} (رقم الحركة: #{res.get('movement_id')})", "success")
    else:
        flash(f"❌ {res['msg']}", "danger")

    return redirect(url_for("factory_dashboard", wid=site_wid))


@app.route("/opening")
@login_required(roles=["admin", "manager", "accounts", "storekeeper"])
def opening_page():
    u_obj = _get_session_user()
    allowed_wh = [w for w in db.get_warehouses("SITE") if can_access_warehouse(w["id"], user=u_obj)]

    wid_arg = request.args.get("wid", "").strip()
    selected_wh = None
    if wid_arg and wid_arg.isdigit():
        if int(wid_arg) == 1:
            abort(400, description="ممنوع تسجيل جرد افتتاحي على المستودع الرئيسي (IMPACT HQ).")
        selected_wh = require_warehouse_access(int(wid_arg))
    elif allowed_wh:
        selected_wh = allowed_wh[0]

    has_opening = db.warehouse_has_opening_inventory(selected_wh["id"]) if selected_wh else False
    can_approve = session.get("role") in db.APPROVAL_ROLES
    items = [dict(r) for r in db.get_items()]
    if not can_view_prices():
        items = strip_prices(items)

    return render_template(
        "opening.html",
        warehouses=allowed_wh,
        selected_wh=selected_wh,
        has_opening=has_opening,
        can_approve=can_approve,
        items=items,
        today=db.cairo_now().strftime("%Y-%m-%d"),
    )


@app.route("/opening-inventory", methods=["POST"])
@login_required(roles=["admin", "manager", "accounts", "storekeeper"])
def opening_inventory():
    raw_wid = (request.form.get("warehouse_id") or "").strip()
    if not raw_wid or not raw_wid.isdigit():
        flash("❌ يجب تحديد المستودع الفرعي (warehouse_id مطلوب).", "danger")
        return redirect(url_for("opening_page")), 400
    warehouse_id = int(raw_wid)
    if warehouse_id == 1:
        flash("❌ ممنوع تسجيل جرد افتتاحي على المستودع الرئيسي (IMPACT HQ) لأي دور.", "danger")
        return redirect(url_for("opening_page")), 400
    require_warehouse_access(warehouse_id)

    raw_iid = (request.form.get("item_id") or "").strip()
    if not raw_iid or not raw_iid.isdigit():
        flash("❌ يجب اختيار الصنف (item_id مطلوب).", "danger")
        return redirect(url_for("opening_page", wid=warehouse_id)), 400
    item_id = int(raw_iid)
    try:
        qty = float(request.form.get("qty", 0))
    except ValueError:
        flash("❌ الكمية المدخلة غير صالحة.", "danger")
        return redirect(url_for("opening_page", wid=warehouse_id)), 400
    reason = (request.form.get("reason") or request.form.get("note") or "").strip()
    ref_no = request.form.get("ref_no", "").strip()
    doc_date = request.form.get("doc_date", "").strip() or None

    approved_by = None
    if request.form.get("approve_reopen") == "1" and session.get("role") in db.APPROVAL_ROLES:
        approved_by = session.get("user_id")

    res = db.record_opening_inventory(
        warehouse_id=warehouse_id,
        lines=[{"item_id": item_id, "qty": qty}],
        user_id=session.get("user_id"),
        reason=reason,
        ref_no=ref_no,
        approved_by=approved_by,
        doc_date=doc_date,
    )
    if res["ok"]:
        flash(f"✅ {res['msg']}", "success")
        return redirect(url_for("opening_page", wid=warehouse_id))
    status_code = 403 if res.get("requires_approval") else 400
    flash(f"❌ {res['msg']}", "danger")
    return redirect(url_for("opening_page", wid=warehouse_id)), status_code


@app.route("/movement", methods=["POST"])
@login_required(roles=["admin", "storekeeper"])
def movement():
    warehouse_id = int(request.form.get("warehouse_id"))
    require_warehouse_access(warehouse_id)
    item_id      = int(request.form.get("item_id"))
    mtype        = request.form.get("type", "").upper()
    qty          = float(request.form.get("qty", 0))
    note         = request.form.get("note", "")
    ref_no       = request.form.get("ref_no", "")

    item = db.get_item(item_id)
    if not item:
        flash("الصنف غير موجود.", "danger")
        return redirect(url_for("factory_dashboard", wid=warehouse_id))

    if can_edit_prices() and request.form.get("unit_cost", "").strip() != "":
        unit_cost = float(request.form.get("unit_cost"))
    else:
        unit_cost = float(item["unit_cost"])

    if qty <= 0:
        flash("الكمية يجب أن تكون أكبر من صفر.", "danger")
        return redirect(url_for("factory_dashboard", wid=warehouse_id))

    reason = (request.form.get("reason") or note or "").strip()
    if not reason:
        flash("❌ سبب الحركة إجباري ولا يمكن تركه فارغاً.", "danger")
        return redirect(url_for("factory_dashboard", wid=warehouse_id))

    res = db.record_movement(
        warehouse_id, item_id, mtype, qty, unit_cost, note, ref_no,
        user_id=session.get("user_id"), reason=reason
    )
    if res["ok"]:
        flash(f"✅ {res['msg']} (رقم الحركة: #{res.get('movement_id')})", "success")
    else:
        flash(f"❌ {res['msg']}", "danger")

    return redirect(url_for("factory_dashboard", wid=warehouse_id))


@app.route("/reports")
@login_required(roles=["admin", "manager", "accounts"])
def reports():
    all_report = db.get_all_factories_report()
    warehouses = db.get_warehouses()

    factories = {}
    for r in all_report:
        key = (r["factory"], r["overhaul_date"])
        if key not in factories:
            factories[key] = {
                "factory": r["factory"],
                "overhaul_date": r["overhaul_date"],
                "warehouse_name": r["warehouse_name"],
                "TRANSFERRED": 0, "RETURNED": 0, "CONSUMED": 0,
                "DAMAGED": 0, "LOSS": 0, "RECEIVED": 0, "ADJUSTMENT": 0
            }
        factories[key][r["type"]] = r["total_cost"]

    return render_template(
        "reports.html",
        factories=list(factories.values()),
        warehouses=warehouses,
        all_report=all_report
    )


@app.route("/reports/log")
@login_required()
def movement_log():
    wid       = request.args.get("wid")
    mtype     = request.args.get("type")
    date_from = request.args.get("from")
    date_to   = request.args.get("to")
    u_obj = _get_session_user()
    if wid and wid.isdigit():
        require_warehouse_access(int(wid))
    warehouses = [w for w in db.get_warehouses() if can_access_warehouse(w["id"], user=u_obj)]
    allowed_wids = [w["id"] for w in warehouses]

    logs = db.get_movements_log(
        warehouse_id=int(wid) if (wid and wid.isdigit()) else None,
        warehouse_ids=None if (wid and wid.isdigit()) else allowed_wids,
        mtype=mtype if mtype else None,
        date_from=date_from if date_from else None,
        date_to=date_to if date_to else None,
    )
    if not can_view_prices():
        logs = strip_prices(logs)

    return render_template(
        "movement_log.html",
        logs=logs,
        warehouses=warehouses,
        filters={"wid": wid, "type": mtype, "from": date_from, "to": date_to}
    )


# ═══════════════════════════════════════════════════════════════════════════════
# الموردين (المرحلة 4) — admin / manager / accounts فقط، بدون حذف نهائي
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/suppliers")
@login_required(roles=["admin", "manager", "accounts"])
def suppliers_page():
    suppliers = db.get_suppliers(only_active=False)
    return render_template("suppliers.html", suppliers=suppliers)


@app.route("/suppliers/add", methods=["POST"])
@login_required(roles=["admin", "manager", "accounts"])
def suppliers_add():
    try:
        db.add_supplier(
            request.form.get("code", ""),
            request.form.get("name", ""),
            request.form.get("phone", ""),
            request.form.get("email", ""),
            request.form.get("address", ""),
            request.form.get("notes", ""),
        )
        flash("✅ تم إضافة المورد بنجاح.", "success")
    except Exception as e:
        flash(f"❌ خطأ أثناء إضافة المورد: {e}", "danger")
    return redirect(url_for("suppliers_page"))


@app.route("/suppliers/edit", methods=["POST"])
@login_required(roles=["admin", "manager", "accounts"])
def suppliers_edit():
    try:
        db.update_supplier(
            int(request.form.get("supplier_id")),
            request.form.get("code", ""),
            request.form.get("name", ""),
            request.form.get("phone", ""),
            request.form.get("email", ""),
            request.form.get("address", ""),
            request.form.get("notes", ""),
        )
        flash("✅ تم تحديث بيانات المورد بنجاح.", "success")
    except Exception as e:
        flash(f"❌ خطأ أثناء تعديل المورد: {e}", "danger")
    return redirect(url_for("suppliers_page"))


@app.route("/suppliers/toggle/<int:sid>", methods=["POST"])
@login_required(roles=["admin", "manager", "accounts"])
def suppliers_toggle(sid):
    sup = db.get_supplier(sid)
    if not sup:
        abort(404, description="المورد غير موجود.")
    new_active = not bool(sup["active"])
    db.set_supplier_active(sid, new_active)
    flash("✅ تم تفعيل المورد." if new_active else "🗂️ تم تعطيل المورد مع الاحتفاظ بسجله.", "info")
    return redirect(url_for("suppliers_page"))


# ═══════════════════════════════════════════════════════════════════════════════
# فواتير الشراء (المرحلة 4)
# ═══════════════════════════════════════════════════════════════════════════════

PURCHASE_MANAGE_ROLES = ("admin", "manager", "accounts")


def _require_purchase_manager():
    if session.get("role") not in PURCHASE_MANAGE_ROLES:
        abort(403, description="إنشاء وتعديل فواتير الشراء وتحديد الأسعار مسموح فقط للأدمن أو المدير أو الحسابات.")


def _parse_invoice_lines_from_form():
    _require_purchase_manager()
    item_ids = request.form.getlist("item_id[]") or request.form.getlist("item_id")
    qtys = request.form.getlist("qty[]") or request.form.getlist("qty")
    costs = request.form.getlist("unit_cost[]") or request.form.getlist("unit_cost")

    lines = []
    for idx, raw_iid in enumerate(item_ids):
        if not str(raw_iid).strip():
            continue
        try:
            iid = int(str(raw_iid).strip())
        except ValueError:
            abort(400, description="معرف الصنف غير صالح (يجب أن يكون رقماً).")
        raw_q = qtys[idx] if idx < len(qtys) else ""
        try:
            qty = float(str(raw_q).strip()) if str(raw_q).strip() else 0.0
        except ValueError:
            abort(400, description="الكمية المدخلة في الفاتورة غير صالحة (يجب أن تكون رقماً).")
        raw_c = costs[idx] if idx < len(costs) else ""
        try:
            uc = float(str(raw_c).strip()) if str(raw_c).strip() else 0.0
        except ValueError:
            abort(400, description="سعر الوحدة المدخل في الفاتورة غير صالح (يجب أن يكون رقماً).")
        lines.append({"item_id": iid, "qty": qty, "unit_cost": uc})
    return lines


@app.route("/purchase-invoices/new")
@login_required()
def purchase_invoices_new():
    _require_purchase_manager()
    return redirect(url_for("purchase_invoices_page"))


@app.route("/purchase-invoices")
@login_required(roles=["admin", "manager", "accounts", "storekeeper"])
def purchase_invoices_page():
    u_obj = _get_session_user()
    allowed_wh = [w for w in db.get_warehouses() if can_access_warehouse(w["id"], user=u_obj)]
    allowed_wids = [w["id"] for w in allowed_wh]

    invoices = db.get_purchase_invoices(warehouse_ids=allowed_wids)
    suppliers = db.get_suppliers(only_active=True)
    items = [dict(r) for r in db.get_items()]
    last_prices = db.get_last_purchase_prices() if can_view_prices() else []

    if not can_view_prices():
        invoices = strip_prices(invoices)
        items = strip_prices(items)

    return render_template(
        "purchase_invoices.html",
        invoices=invoices,
        suppliers=suppliers,
        warehouses=allowed_wh,
        items=items,
        last_prices=last_prices,
        today=db.cairo_now().strftime("%Y-%m-%d"),
    )


@app.route("/purchase-invoices/add", methods=["POST"])
@login_required()
def purchase_invoices_add():
    _require_purchase_manager()
    raw_wid = (request.form.get("warehouse_id") or "").strip()
    raw_sid = (request.form.get("supplier_id") or "").strip()
    if not raw_wid.isdigit() or not raw_sid.isdigit():
        abort(400, description="المستودع والمورد حقول إجبارية ويجب أن تكون أرقاماً صالحة.")
    warehouse_id = int(raw_wid)
    supplier_id = int(raw_sid)
    require_warehouse_access(warehouse_id)
    lines = _parse_invoice_lines_from_form()
    try:
        pid = db.create_purchase_invoice(
            supplier_invoice_no=request.form.get("supplier_invoice_no", ""),
            supplier_id=supplier_id,
            warehouse_id=warehouse_id,
            invoice_date=request.form.get("invoice_date", ""),
            lines=lines,
            created_by=session.get("user_id"),
            notes=request.form.get("notes", ""),
        )
        flash(f"✅ تم إنشاء فاتورة الشراء المسودة (#{pid}) بنجاح.", "success")
        return redirect(url_for("purchase_invoice_detail", pid=pid))
    except Exception as e:
        flash(f"❌ خطأ أثناء إنشاء الفاتورة: {e}", "danger")
        return redirect(url_for("purchase_invoices_page"))


@app.route("/purchase-invoices/<int:pid>")
@login_required(roles=["admin", "manager", "accounts", "storekeeper"])
def purchase_invoice_detail(pid):
    inv = db.get_purchase_invoice(pid)
    if not inv:
        abort(404, description="فاتورة الشراء غير موجودة.")
    require_warehouse_access(inv["warehouse_id"])

    u_obj = _get_session_user()
    allowed_wh = [w for w in db.get_warehouses() if can_access_warehouse(w["id"], user=u_obj)]
    suppliers = db.get_suppliers(only_active=True)
    items = [dict(r) for r in db.get_items()]

    if not can_view_prices():
        inv = strip_prices(inv)
        items = strip_prices(items)

    return render_template(
        "purchase_invoice_detail.html",
        inv=inv,
        suppliers=suppliers,
        warehouses=allowed_wh,
        items=items,
    )


@app.route("/purchase-invoices/<int:pid>/edit", methods=["POST"])
@login_required()
def purchase_invoice_edit(pid):
    _require_purchase_manager()
    inv = db.get_purchase_invoice(pid)
    if not inv:
        abort(404, description="فاتورة الشراء غير موجودة.")
    require_warehouse_access(inv["warehouse_id"])

    new_wid = int(request.form.get("warehouse_id"))
    require_warehouse_access(new_wid)
    lines = _parse_invoice_lines_from_form()

    res = db.update_purchase_invoice(
        pid=pid,
        supplier_invoice_no=request.form.get("supplier_invoice_no", ""),
        supplier_id=int(request.form.get("supplier_id")),
        warehouse_id=new_wid,
        invoice_date=request.form.get("invoice_date", ""),
        lines=lines,
        notes=request.form.get("notes", ""),
    )
    if res["ok"]:
        flash(f"✅ {res['msg']}", "success")
        return redirect(url_for("purchase_invoice_detail", pid=pid))
    flash(f"❌ {res['msg']}", "danger")
    return redirect(url_for("purchase_invoice_detail", pid=pid)), 400


@app.route("/purchase-invoices/<int:pid>/receive", methods=["POST"])
@login_required(roles=["admin", "manager", "accounts", "storekeeper"])
def purchase_invoice_receive(pid):
    inv = db.get_purchase_invoice(pid)
    if not inv:
        abort(404, description="فاتورة الشراء غير موجودة.")
    require_warehouse_access(inv["warehouse_id"])

    res = db.receive_purchase_invoice(pid, user_id=session.get("user_id"))
    if res["ok"]:
        flash(f"✅ {res['msg']}", "success")
        return redirect(url_for("purchase_invoice_detail", pid=pid))
    flash(f"❌ {res['msg']}", "danger")
    return redirect(url_for("purchase_invoice_detail", pid=pid)), 400


@app.route("/purchase-invoices/<int:pid>/cancel", methods=["POST"])
@login_required()
def purchase_invoice_cancel(pid):
    _require_purchase_manager()
    inv = db.get_purchase_invoice(pid)
    if not inv:
        abort(404, description="فاتورة الشراء غير موجودة.")
    require_warehouse_access(inv["warehouse_id"])

    res = db.cancel_purchase_invoice(pid)
    if res["ok"]:
        flash(f"🗂️ {res['msg']}", "info")
        return redirect(url_for("purchase_invoice_detail", pid=pid))
    flash(f"❌ {res['msg']}", "danger")
    return redirect(url_for("purchase_invoice_detail", pid=pid)), 400


@app.route("/purchase-invoices/<int:pid>/cancel-receipt", methods=["POST"])
@login_required()
def purchase_invoice_cancel_receipt(pid):
    _require_purchase_manager()
    inv = db.get_purchase_invoice(pid)
    if not inv:
        abort(404, description="فاتورة الشراء غير موجودة.")
    require_warehouse_access(inv["warehouse_id"])

    reason = (request.form.get("reason") or "").strip()
    res = db.cancel_purchase_invoice_receipt(pid, reason=reason, user_id=session.get("user_id"))
    if res["ok"]:
        flash(f"↩️ {res['msg']}", "warning")
        return redirect(url_for("purchase_invoice_detail", pid=pid))
    flash(f"❌ {res['msg']}", "danger")
    return redirect(url_for("purchase_invoice_detail", pid=pid)), 400


# ═══════════════════════════════════════════════════════════════════════════════
# BACKUP & HEALTH CHECK
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/health")
@login_required()
def health():
    return jsonify({
        "status": "healthy",
        "service": "IMPACT WMS",
        "timestamp": db.cairo_now_iso()
    }), 200


@app.route("/backup/download")
@login_required(roles=["admin"])
def download_backup():
    db_path = os.environ.get("IMPACT_DB_PATH", db.DB)
    if os.path.exists(db_path):
        timestamp = db.cairo_now().strftime("%Y-%m-%d_%H-%M")
        return send_file(
            db_path,
            as_attachment=True,
            download_name=f"impact_warehouse_backup_{timestamp}.db",
            mimetype="application/x-sqlite3"
        )
    flash("ملف قاعدة البيانات غير موجود.", "danger")
    return redirect(url_for("index"))


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5050))
    app.run(host="0.0.0.0", port=port, debug=False)
