"""
IMPACT Warehouse System - Flask Application
Production-Ready Cloud Version with Roles, Storekeeper Audit, Manager Executive Panel & Admin
"""

import os
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, send_file, session
import database as db
import json
from datetime import datetime
from functools import wraps

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "IMPACT_WH_PRODUCTION_SECRET_KEY_98721")

db.init_db()


# ═══════════════════════════════════════════════════════════════════════════════
# CONTEXT PROCESSOR & AUTH DECORATORS
# ═══════════════════════════════════════════════════════════════════════════════

@app.context_processor
def inject_global_data():
    current_user = None
    if "user_id" in session:
        current_user = {
            "id": session.get("user_id"),
            "username": session.get("username"),
            "full_name": session.get("full_name"),
            "role": session.get("role")
        }
    return {
        "sidebar_warehouses": db.get_warehouses("SITE"),
        "now": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "current_user": current_user,
        "low_stock_alerts": db.get_low_stock_alerts()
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
# AUTHENTICATION
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = db.authenticate_user(username, password)
        if user:
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            session["full_name"] = user["full_name"]
            session["role"] = user["role"]
            flash(f"مرحباً بك يا {user['full_name']}! تم تسجيل الدخول بنجاح.", "success")
            
            # توجيه ذكي حسب الصلاحية
            if user["role"] == "admin":
                return redirect(url_for("admin_dashboard"))
            elif user["role"] == "manager":
                return redirect(url_for("manager_dashboard"))
            elif user["role"] == "storekeeper":
                return redirect(url_for("storekeeper_dashboard"))
            return redirect(url_for("index"))
        else:
            flash("اسم المستخدم أو كلمة المرور غير صحيحة.", "danger")
    return render_template("login.html")


@app.route("/logout")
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
    return render_template(
        "admin.html",
        users=users,
        warehouses=warehouses,
        items=items,
        alerts=alerts,
        analytics=analytics
    )


@app.route("/admin/user/add", methods=["POST"])
@login_required(roles=["admin"])
def admin_add_user():
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    full_name = request.form.get("full_name", "").strip()
    role = request.form.get("role", "storekeeper")
    if not username or not password or not full_name:
        flash("جميع حقول المستخدم مطلوبة.", "danger")
        return redirect(url_for("admin_dashboard"))
    try:
        db.add_user(username, password, full_name, role)
        flash(f"✅ تم إنشاء المستخدم '{full_name}' بنجاح.", "success")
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
        db.update_user_password(uid, new_pass)
        flash("✅ تم تحديث كلمة المرور بنجاح.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/user/delete/<int:uid>")
@login_required(roles=["admin"])
def admin_delete_user(uid):
    db.delete_user(uid)
    flash("تم حذف المستخدم.", "info")
    return redirect(url_for("admin_dashboard"))


# ═══════════════════════════════════════════════════════════════════════════════
# 2. شاشة المدير (لوحة القيادة التنفيذية والتقارير)
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/manager")
@login_required(roles=["admin", "manager"])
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
@login_required(roles=["admin", "manager"])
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
    wid = request.args.get("wid", "1")
    wid = int(wid) if wid.isdigit() else 1
    selected_wh = db.get_warehouse(wid) or db.get_warehouse(1)
    
    stock = db.get_stock(selected_wh["id"])
    warehouses = db.get_warehouses()
    items = db.get_items()
    alerts = db.get_low_stock_alerts()
    
    return render_template(
        "storekeeper.html",
        selected_wh=selected_wh,
        stock=stock,
        warehouses=warehouses,
        items=items,
        alerts=alerts
    )


@app.route("/storekeeper/adjust", methods=["POST"])
@login_required(roles=["admin", "storekeeper"])
def storekeeper_adjust():
    warehouse_id = int(request.form.get("warehouse_id"))
    item_id = int(request.form.get("item_id"))
    actual_qty = float(request.form.get("actual_qty", 0))
    note = request.form.get("note", "تسوية جردية")
    ref_no = request.form.get("ref_no", "AUDIT-" + datetime.now().strftime("%Y%m%d"))

    res = db.adjust_stock(warehouse_id, item_id, actual_qty, note, ref_no)
    if res["ok"]:
        flash(f"✅ {res['msg']}", "success")
    else:
        flash(f"❌ {res['msg']}", "danger")
    return redirect(url_for("storekeeper_dashboard", wid=warehouse_id))


@app.route("/api/generate-code")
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
    unit_cost = float(request.form.get("unit_cost", 0))
    category = request.form.get("category", "General").strip()
    min_alert = float(request.form.get("min_alert_qty", 10))
    shelf_loc = request.form.get("shelf_location", "").strip()
    cement_area = request.form.get("cement_area", "عام لكل الخطوط").strip()

    try:
        db.update_item(iid, code, name, unit, unit_cost, category, min_alert, shelf_loc, cement_area)
        flash(f"✅ تم تحديث بيانات وموقع الصنف '{name}' بنجاح.", "success")
    except Exception as e:
        flash(f"خطأ: {e}", "danger")
    return redirect(url_for("storekeeper_dashboard"))


# ═══════════════════════════════════════════════════════════════════════════════
# طباعة إذن الصرف / التحويل / الاستلام (VOUCHER)
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/voucher/<int:mid>")
def print_voucher(mid):
    mov = db.get_movement_details(mid)
    if not mov:
        flash("رقم الحركة غير موجود.", "danger")
        return redirect(url_for("index"))
    return render_template("voucher.html", mov=mov)


# ═══════════════════════════════════════════════════════════════════════════════
# HOME & FACTORY DASHBOARD
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/")
def index():
    warehouses = db.get_warehouses()
    main_stock = db.get_main_stock_summary()
    all_report = db.get_all_factories_report()
    items = db.get_items()

    totals = {}
    for r in all_report:
        t = r["type"]
        totals[t] = totals.get(t, 0) + r["total_cost"]

    site_wh = [w for w in warehouses if not w["is_main"]]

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
def items_page():
    items = db.get_items()
    main_stock = db.get_main_stock_summary()
    return render_template("items.html", items=items, main_stock=main_stock)


@app.route("/items/add", methods=["POST"])
def add_item():
    code      = request.form.get("code", "").strip()
    name      = request.form.get("name", "").strip()
    unit      = request.form.get("unit", "").strip()
    unit_cost = float(request.form.get("unit_cost", 0))
    category  = request.form.get("category", "General").strip()
    min_alert = float(request.form.get("min_alert_qty", 10))
    shelf_loc = request.form.get("shelf_location", "").strip()
    cement_area = request.form.get("cement_area", "عام لكل الخطوط").strip()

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
def receive_stock():
    item_id = int(request.form.get("item_id"))
    qty     = float(request.form.get("qty", 0))
    ref_no  = request.form.get("ref_no", "")
    if qty <= 0:
        flash("الكمية يجب أن تكون أكبر من صفر.", "danger")
        return redirect(url_for("items_page"))
    db.add_to_main_stock(item_id, qty, ref_no)
    flash(f"✅ تم استلام {qty} وحدة في المستودع الرئيسي بنجاح.", "success")
    return redirect(url_for("items_page"))


@app.route("/items/edit", methods=["POST"])
def items_edit():
    iid = int(request.form.get("item_id"))
    code = request.form.get("code", "").strip()
    name = request.form.get("name", "").strip()
    unit = request.form.get("unit", "").strip()
    unit_cost = float(request.form.get("unit_cost", 0))
    category = request.form.get("category", "General").strip()
    min_alert = float(request.form.get("min_alert_qty", 10))
    shelf_loc = request.form.get("shelf_location", "").strip()
    cement_area = request.form.get("cement_area", "عام لكل الخطوط").strip()

    try:
        db.update_item(iid, code, name, unit, unit_cost, category, min_alert, shelf_loc, cement_area)
        flash(f"✅ تم تحديث بيانات الصنف '{name}' بنجاح.", "success")
    except Exception as e:
        flash(f"خطأ أثناء التعديل: {e}", "danger")
    return redirect(url_for("items_page"))


@app.route("/items/delete/<int:iid>")
def items_delete(iid):
    try:
        db.delete_item(iid)
        flash("🗑️ تم حذف الصنف وكافة سجلاته نهائياً من المستودع.", "info")
    except Exception as e:
        flash(f"خطأ أثناء الحذف: {e}", "danger")
    return redirect(url_for("items_page"))


@app.route("/items/set-qty", methods=["POST"])
def items_set_qty():
    item_id = int(request.form.get("item_id"))
    new_qty = float(request.form.get("new_qty", 0))
    note = request.form.get("note", "تعديل رصيد مباشر")
    try:
        db.set_main_stock_qty(item_id, new_qty, note)
        flash(f"✅ تم تعديل رصيد الصنف بنجاح إلى: {new_qty}", "success")
    except Exception as e:
        flash(f"خطأ أثناء تعديل الرصيد: {e}", "danger")
    return redirect(url_for("items_page"))


@app.route("/warehouse/delete/<int:wid>")
def warehouse_delete(wid):
    if wid == 1:
        flash("❌ لا يمكن حذف المستودع الرئيسي (IMPACT HQ).", "danger")
        return redirect(url_for("index"))
    try:
        db.delete_warehouse(wid)
        flash("🗑️ تم حذف المستودع الفرعي وكافة سجلاته بنجاح.", "info")
    except Exception as e:
        flash(f"خطأ أثناء حذف المستودع: {e}", "danger")
    return redirect(url_for("index"))


@app.route("/warehouse/edit", methods=["POST"])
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


@app.route("/factory/<int:wid>")
def factory_dashboard(wid):
    warehouse = db.get_warehouse(wid)
    if not warehouse:
        flash("المستودع غير موجود.", "danger")
        return redirect(url_for("index"))

    dash   = db.get_factory_dashboard(wid)
    items  = db.get_items()
    all_wh = db.get_warehouses()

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
def transfer():
    site_wid  = int(request.form.get("site_wid"))
    item_id   = int(request.form.get("item_id"))
    qty       = float(request.form.get("qty", 0))
    unit_cost = float(request.form.get("unit_cost", 0))
    note      = request.form.get("note", "")
    ref_no    = request.form.get("ref_no", "")

    if qty <= 0:
        flash("الكمية يجب أن تكون أكبر من صفر.", "danger")
        return redirect(url_for("factory_dashboard", wid=site_wid))

    res = db.transfer(site_wid, item_id, qty, unit_cost, note, ref_no)
    if res["ok"]:
        flash(f"✅ {res['msg']} (رقم الحركة: #{res.get('movement_id')})", "success")
    else:
        flash(f"❌ {res['msg']}", "danger")

    return redirect(url_for("factory_dashboard", wid=site_wid))


@app.route("/movement", methods=["POST"])
def movement():
    warehouse_id = int(request.form.get("warehouse_id"))
    item_id      = int(request.form.get("item_id"))
    mtype        = request.form.get("type", "").upper()
    qty          = float(request.form.get("qty", 0))
    unit_cost    = float(request.form.get("unit_cost", 0))
    note         = request.form.get("note", "")
    ref_no       = request.form.get("ref_no", "")

    if qty <= 0:
        flash("الكمية يجب أن تكون أكبر من صفر.", "danger")
        return redirect(url_for("factory_dashboard", wid=warehouse_id))

    res = db.record_movement(warehouse_id, item_id, mtype, qty, unit_cost, note, ref_no)
    if res["ok"]:
        flash(f"✅ {res['msg']} (رقم الحركة: #{res.get('movement_id')})", "success")
    else:
        flash(f"❌ {res['msg']}", "danger")

    return redirect(url_for("factory_dashboard", wid=warehouse_id))


@app.route("/reports")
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
def movement_log():
    wid       = request.args.get("wid")
    mtype     = request.args.get("type")
    date_from = request.args.get("from")
    date_to   = request.args.get("to")
    warehouses = db.get_warehouses()

    logs = db.get_movements_log(
        warehouse_id=int(wid) if wid else None,
        mtype=mtype if mtype else None,
        date_from=date_from if date_from else None,
        date_to=date_to if date_to else None,
    )

    return render_template(
        "movement_log.html",
        logs=logs,
        warehouses=warehouses,
        filters={"wid": wid, "type": mtype, "from": date_from, "to": date_to}
    )


# ═══════════════════════════════════════════════════════════════════════════════
# BACKUP & HEALTH CHECK
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/health")
def health():
    return jsonify({
        "status": "healthy",
        "service": "IMPACT WMS",
        "timestamp": datetime.now().isoformat()
    }), 200


@app.route("/backup/download")
def download_backup():
    if os.path.exists(db.DB):
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M")
        return send_file(
            db.DB,
            as_attachment=True,
            download_name=f"impact_warehouse_backup_{timestamp}.db",
            mimetype="application/x-sqlite3"
        )
    flash("ملف قاعدة البيانات غير موجود.", "danger")
    return redirect(url_for("index"))


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5050))
    app.run(host="0.0.0.0", port=port, debug=False)
