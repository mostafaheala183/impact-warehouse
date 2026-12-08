"""
Automated tests for Impact Warehouse Management System (Phases 1, 2, 3):
  1. Double-entry transfers & RETURNED fix
  2. rebuild_stock cache reconstruction & soft-void ledger integrity
  3. Price visibility & unit_cost edit permissions, @login_required, CSRF, forced password change
  4. Overhaul lifecycle (OPEN -> CLOSING -> CLOSED), closing report, and loss aggregation
"""

import os
import re
import tempfile
import unittest


class ImpactWMSTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp_db.close()
        os.environ["IMPACT_DB_PATH"] = self.tmp_db.name
        os.environ["IMPACT_SKIP_BOOT_CHECKS"] = "1"

        import database as db
        import app as app_mod

        self.db = db
        self.app_mod = app_mod
        self.app = app_mod.app
        self.app.config["TESTING"] = True
        self.db.init_db()
        self.client = self.app.test_client()

    def tearDown(self):
        try:
            os.unlink(self.tmp_db.name)
        except OSError:
            pass
        for ext in ("-wal", "-shm"):
            p = self.tmp_db.name + ext
            if os.path.exists(p):
                try:
                    os.unlink(p)
                except OSError:
                    pass

    def _login_as(self, role, username=None, user_id=1):
        with self.client.session_transaction() as sess:
            sess.clear()
            sess["user_id"] = user_id
            sess["username"] = username or role
            sess["full_name"] = f"Test {role}"
            sess["role"] = role
            sess["must_change_password"] = False
            sess["_csrf_token"] = "test-csrf-token"
        return "test-csrf-token"

    # ── 1. التحويل المزدوج وإصلاح RETURNED ─────────────────────────────────
    def test_double_entry_transfer_and_return(self):
        self.db.add_item("TLS-GEN-AGR-001", "صاروخ 9 بوصة", "قطعة", 2500.0, "TLS", 2, "A-1", "عام")
        self.db.add_to_main_stock(1, 10, "REC-01", user_id=1, reason="توريد")
        wid = self.db.create_site_warehouse("مصنع السويس", "2026-12-01")

        # تحويل 6 قطع للموقع
        res = self.db.transfer(wid, 1, 6, 2500.0, "لأعمال الطاحونة", "REF-1", user_id=1, reason="تجهيز عمرة")
        self.assertTrue(res["ok"])
        self.assertTrue(res["doc_no"].startswith("TRF-"))

        con = self.db.get_db()
        rows = con.execute("SELECT * FROM movements WHERE doc_no=?", (res["doc_no"],)).fetchall()
        self.assertEqual(len(rows), 2, "Transfer must write exactly 2 linked ledger rows")

        legs = {(r["warehouse_id"], r["type"], r["direction"], r["qty"]) for r in rows}
        self.assertIn((1, "TRANSFER_OUT", "OUT", 6.0), legs)
        self.assertIn((wid, "TRANSFERRED", "IN", 6.0), legs)
        for r in rows:
            self.assertEqual(r["user_id"], 1)
            self.assertEqual(r["reason"], "تجهيز عمرة")
            self.assertRegex(r["date"], r"\+0[23]:00$")

        # ممنوع RETURNED على المستودع الرئيسي
        bad_ret = self.db.record_movement(1, 1, "RETURNED", 2, 2500.0, user_id=1, reason="تجربة")
        self.assertFalse(bad_ret["ok"])

        # إرجاع 2 قطعة من الموقع للرئيسي (مزدوج)
        ret = self.db.record_movement(wid, 1, "RETURNED", 2, 2500.0, "مرتجع سليم", "RET-1", user_id=1, reason="انتهاء عمل")
        self.assertTrue(ret["ok"])
        ret_rows = con.execute("SELECT * FROM movements WHERE doc_no=?", (ret["doc_no"],)).fetchall()
        self.assertEqual(len(ret_rows), 2)

        main_qty = con.execute("SELECT qty FROM stock WHERE warehouse_id=1 AND item_id=1").fetchone()[0]
        site_qty = con.execute("SELECT qty FROM stock WHERE warehouse_id=? AND item_id=1", (wid,)).fetchone()[0]
        con.close()
        self.assertEqual(main_qty, 6.0)  # 10 - 6 + 2
        self.assertEqual(site_qty, 4.0)  # 6 - 2

    # ── 2. إعادة بناء الرصيد (rebuild_stock) والإلغاء (VOID) ────────────────
    def test_rebuild_stock_and_void_ledger(self):
        self.db.add_item("MEC-MIL-BRG-001", "رولمان بلي", "قطعة", 400.0, "MEC", 5, "B-2", "طواحين")
        self.db.add_to_main_stock(1, 30, "PO-1", user_id=1, reason="توريد أولي")
        wid = self.db.create_site_warehouse("مصنع أسيوط", "2026-12-05")

        tr = self.db.transfer(wid, 1, 12, 400.0, user_id=1, reason="تجهيز عمرة")
        self.assertTrue(tr["ok"])
        cons = self.db.record_movement(wid, 1, "CONSUMED", 5, 400.0, "تركيب", user_id=1, reason="تركيب بالطاحونة")
        self.assertTrue(cons["ok"])
        ret = self.db.record_movement(wid, 1, "RETURNED", 3, 400.0, "فائض", user_id=1, reason="مرتجع فائض")
        self.assertTrue(ret["ok"])

        # إفساد جدول stock عمداً ثم إعادة بنائه من movements
        con = self.db.get_db()
        con.execute("UPDATE stock SET qty = -999")
        con.commit()

        rebuilt = self.db.rebuild_stock()
        self.assertGreaterEqual(rebuilt["rows_written"], 2)

        main_qty = con.execute("SELECT qty FROM stock WHERE warehouse_id=1 AND item_id=1").fetchone()[0]
        site_qty = con.execute("SELECT qty FROM stock WHERE warehouse_id=? AND item_id=1", (wid,)).fetchone()[0]
        self.assertEqual(main_qty, 21.0)  # 30 - 12 + 3
        self.assertEqual(site_qty, 4.0)   # 12 - 5 - 3

        # إلغاء حركة الاستهلاك (VOID) مع سبب -> الحركة تبقى والرصيد يتحدث
        v = self.db.void_movement(cons["movement_id"], "تسجيل مكرر بالخطأ", user_id=1)
        self.assertTrue(v["ok"])
        site_qty_after = con.execute("SELECT qty FROM stock WHERE warehouse_id=? AND item_id=1", (wid,)).fetchone()[0]
        void_row = con.execute("SELECT is_void, void_reason FROM movements WHERE id=?", (cons["movement_id"],)).fetchone()
        con.close()

        self.assertEqual(site_qty_after, 9.0)  # 12 - 3
        self.assertEqual(void_row["is_void"], 1)
        self.assertEqual(void_row["void_reason"], "تسجيل مكرر بالخطأ")

    # ── 3. صلاحية الأسعار، تسجيل الدخول، CSRF، وتغيير الباسورد ──────────────
    def test_price_permissions_and_security(self):
        # 1) كل الـ GET routes مقفولة ما عدا /login
        for rule in self.app.url_map.iter_rules():
            if rule.endpoint in ("static", "login"):
                continue
            if "GET" in rule.methods:
                path = re.sub(r"<int:\w+>", "1", rule.rule)
                r = self.client.get(path)
                self.assertEqual(r.status_code, 302, f"Route {path} must require login")
                self.assertIn("/login", r.headers["Location"])

        # 2) CSRF يرفض POST بدون توكن
        r_csrf = self.client.post("/login", data={"username": "admin", "password": "admin123"})
        self.assertEqual(r_csrf.status_code, 400)

        # 3) إجبار تغيير الباسورد الافتراضي أول دخول
        r_login_page = self.client.get("/login")
        m = re.search(r'name="csrf_token" value="([^"]+)"', r_login_page.data.decode("utf-8"))
        self.assertIsNotNone(m)
        r_login = self.client.post("/login", data={"username": "keeper", "password": "keeper123", "csrf_token": m.group(1)})
        self.assertEqual(r_login.status_code, 302)
        self.assertIn("/change-password", r_login.headers["Location"])

        # 4) إخفاء الأسعار تماماً عن storekeeper ومنع تعديل unit_cost
        self.db.add_item("TLS-GEN-DRL-001", "دريل هيلتي", "قطعة", 7654.32, "TLS", 2, "A-2", "عام")
        self.db.add_to_main_stock(1, 5, "REC-2", user_id=1, reason="توريد")
        wid = self.db.create_site_warehouse("مصنع حلوان", "2026-12-10")
        self.db.transfer(wid, 1, 2, 7654.32, user_id=1, reason="تحويل للموقع")

        tok = self._login_as("storekeeper", username="keeper", user_id=4)
        tr_vid = self.db.transfer(wid, 1, 1, 7654.32, user_id=1, reason="تجربة إذن")["movement_id"]
        for p in ("/", "/items", "/storekeeper", f"/factory/{wid}", f"/factory/{wid}/closing-report", "/reports/log", f"/voucher/{tr_vid}"):
            resp = self.client.get(p)
            self.assertEqual(resp.status_code, 200, f"Storekeeper broken on {p}")
            html = resp.data.decode("utf-8")
            self.assertNotIn("7,654.32", html, f"Price leaked on {p}")
            self.assertNotIn("7654.32", html, f"Raw price leaked on {p}")

        # منع تعديل unit_cost لـ storekeeper
        r_edit = self.client.post("/items/edit", data={
            "csrf_token": tok, "item_id": 1, "code": "TLS-GEN-DRL-001",
            "name": "دريل هيلتي", "unit": "قطعة", "unit_cost": "10.0",
            "category": "TLS", "min_alert_qty": "2"
        })
        self.assertEqual(r_edit.status_code, 403)
        self.assertEqual(self.db.get_item(1)["unit_cost"], 7654.32)

        # السماح لدور accounts برؤية وتعديل السعر
        tok_acc = self._login_as("accounts", username="accounts", user_id=3)
        r_acc_items = self.client.get("/items")
        self.assertIn("7,654.32", r_acc_items.data.decode("utf-8"))
        r_acc_edit = self.client.post("/items/edit", data={
            "csrf_token": tok_acc, "item_id": 1, "code": "TLS-GEN-DRL-001",
            "name": "دريل هيلتي", "unit": "قطعة", "unit_cost": "8000.0",
            "category": "TLS", "min_alert_qty": "2"
        })
        self.assertEqual(r_acc_edit.status_code, 302)
        self.assertEqual(self.db.get_item(1)["unit_cost"], 8000.0)

        # /backup/download للأدمن فقط
        self.assertEqual(self.client.get("/backup/download").status_code, 302)
        self._login_as("admin", username="admin", user_id=1)
        r_bk = self.client.get("/backup/download")
        self.assertEqual(r_bk.status_code, 200)
        r_bk.close()

    # ── 4. دورة حياة العمرة وتقارير الإقفال والفاقد المجمع ───────────────────
    def test_overhaul_lifecycle_and_loss_reports(self):
        self.db.add_item("TLS-KLN-AGR-001", "صاروخ جلخ 7 بوصة", "قطعة", 1000.0, "TLS", 2, "A-3", "الفرن")
        self.db.add_to_main_stock(1, 20, "REC-3", user_id=1, reason="توريد")
        wid = self.db.create_site_warehouse("مصنع بني سويف", "2026-12-01")

        # تحويل 10، إرجاع 4، تالف 2، مفقود 1 -> المتبقي (لم يرجع) = 3
        self.assertTrue(self.db.transfer(wid, 1, 10, 1000.0, user_id=1, reason="تجهيز")["ok"])
        self.assertTrue(self.db.record_movement(wid, 1, "RETURNED", 4, 1000.0, user_id=1, reason="مرتجع")["ok"])
        self.assertTrue(self.db.record_movement(wid, 1, "DAMAGED", 2, 1000.0, user_id=1, reason="تلف")["ok"])
        self.assertTrue(self.db.record_movement(wid, 1, "LOSS", 1, 1000.0, user_id=1, reason="فقد")["ok"])

        # التحول إلى CLOSING يمنع تحويلات جديدة لكن يسمح بالإقفال
        self.assertTrue(self.db.set_warehouse_status(wid, "CLOSING", user_id=1)["ok"])
        self.assertFalse(self.db.transfer(wid, 1, 1, 1000.0, user_id=1, reason="محاولة")["ok"])

        # الإقفال النهائي CLOSED يمنع كل الحركات الجديدة
        self.assertTrue(self.db.set_warehouse_status(wid, "CLOSED", user_id=1)["ok"])
        self.assertFalse(self.db.record_movement(wid, 1, "RETURNED", 1, 1000.0, user_id=1, reason="محاولة")["ok"])

        # تقرير الإقفال
        rep = self.db.get_overhaul_closing_report(wid)
        self.assertEqual(rep["warehouse"]["status"], "CLOSED")
        row = rep["items"][0]
        self.assertEqual(row["transferred_qty"], 10.0)
        self.assertEqual(row["returned_qty"], 4.0)
        self.assertEqual(row["damaged_qty"], 2.0)
        self.assertEqual(row["loss_qty"], 1.0)
        self.assertEqual(row["unreturned_qty"], 3.0)
        # الفاقد = تالف (2000) + مفقود (1000) + لم يرجع (3000) = 6000 ج.م
        self.assertEqual(row["total_loss_value"], 6000.0)
        self.assertEqual(rep["totals"]["total_loss_value"], 6000.0)

        # تقرير الفاقد المجمع على مستوى العمرة والمصنع والفترة
        loss_rep = self.db.get_loss_summary_report(factory="مصنع بني سويف")
        self.assertEqual(len(loss_rep["by_overhaul"]), 1)
        self.assertEqual(len(loss_rep["by_factory"]), 1)
        self.assertEqual(loss_rep["grand_totals"]["total_loss_value"], 6000.0)

        # التأكد من عمل شاشة /reports/loss و /factory/<wid>/closing-report
        self._login_as("manager", username="manager", user_id=2)
        self.assertEqual(self.client.get("/reports/loss").status_code, 200)
        self.assertEqual(self.client.get(f"/factory/{wid}/closing-report").status_code, 200)

    # ── 3.5.1 backfill للحركات القديمة + idempotency + rebuild_stock ────────
    def test_item1_legacy_backfill_and_rebuild(self):
        import migrate_legacy_ledger as mig

        self.db.add_item("LEG-001", "صاروخ قديم", "قطعة", 500.0, "TLS", 2, "A-1", "عام")
        wid = self.db.create_site_warehouse("مصنع قديم", "2026-01-01")

        # محاكاة بيانات قديمة قبل القيد المزدوج: استلام 100، تحويل 30 (طرف واحد)، إرجاع 10 (طرف واحد)
        con = self.db.get_db()
        con.execute(
            "INSERT INTO movements (warehouse_id, item_id, type, direction, doc_no, qty, cost, unit_cost, date, note) "
            "VALUES (1, 1, 'RECEIVED', 'IN', '', 100, 50000, 500, '2026-01-01T10:00:00+02:00', 'استلام قديم')"
        )
        con.execute(
            "INSERT INTO movements (warehouse_id, item_id, type, direction, doc_no, qty, cost, unit_cost, date, note) "
            "VALUES (?, 1, 'TRANSFERRED', 'IN', '', 30, 15000, 500, '2026-01-02T10:00:00+02:00', 'تحويل قديم')",
            (wid,)
        )
        con.execute(
            "INSERT INTO movements (warehouse_id, item_id, type, direction, doc_no, qty, cost, unit_cost, date, note) "
            "VALUES (?, 1, 'RETURNED', 'OUT', '', 10, 5000, 500, '2026-01-03T10:00:00+02:00', 'إرجاع قديم')",
            (wid,)
        )
        con.commit()
        con.close()

        # تشغيل أول: يولّد سطري TRANSFER_OUT و RETURN_IN مع is_backfill=1
        res1 = mig.migrate_legacy_ledger(create_backup=False)
        self.assertEqual(res1["created_transfer_out"], 1)
        self.assertEqual(res1["created_return_in"], 1)

        # تشغيل ثاني (idempotent): لا يولّد أي سطور مكررة
        res2 = mig.migrate_legacy_ledger(create_backup=False)
        self.assertEqual(res2["created_transfer_out"], 0)
        self.assertEqual(res2["created_return_in"], 0)

        # تشغيل rebuild_stock اليدوي: الرئيسي = 80 والفرعي = 20
        rebuilt = self.db.rebuild_stock()
        after_by_id = {w["id"]: w["total_qty"] for w in rebuilt["after"]}
        self.assertEqual(after_by_id[1], 80.0)
        self.assertEqual(after_by_id[wid], 20.0)

        con = self.db.get_db()
        bf_count = con.execute("SELECT COUNT(*) FROM movements WHERE is_backfill=1").fetchone()[0]
        con.close()
        self.assertEqual(bf_count, 2)

    # ── 3.5.2 قفل أمين المخزن على مخزنه + رفض الرئيسي/المقفول/بدون سبب + التسويات في تقرير الفاقد ──
    def test_item2_storekeeper_lock_and_adjustments(self):
        self.db.add_item("ADJ-001", "مفتاح ربط", "قطعة", 200.0, "TLS", 2, "A-1", "عام")
        self.db.add_to_main_stock(1, 50, "PO-1", user_id=1, reason="توريد")
        w1 = self.db.create_site_warehouse("مصنع 1", "2026-12-01")
        w2 = self.db.create_site_warehouse("مصنع 2", "2026-12-02")
        self.db.transfer(w1, 1, 10, 200.0, user_id=1, reason="تجهيز")

        # ربط أمين المخزن بالمخزن w1 فقط
        self.db.add_user("sk1", "StrongPass!1", "أمين موقع 1", "storekeeper", must_change_password=0, assigned_warehouse_id=w1)
        sk_user = self.db.authenticate_user("sk1", "StrongPass!1")
        tok = self._login_as("storekeeper", username="sk1", user_id=sk_user["id"])

        # ممنوع الوصول للرئيسي (wid=1) أو مخزن غير معيّن (w2)
        self.assertEqual(self.client.get("/storekeeper?wid=1").status_code, 403)
        self.assertEqual(self.client.get(f"/storekeeper?wid={w2}").status_code, 403)
        self.assertEqual(self.client.get(f"/storekeeper?wid={w1}").status_code, 200)

        # adjust_stock ترفض الرئيسي وترفض بدون سبب وترفض المقفول
        self.assertFalse(self.db.adjust_stock(1, 1, 45, reason="سبب")["ok"])
        self.assertFalse(self.db.adjust_stock(w1, 1, 8, reason="")["ok"])

        # تسوية صحيحة على w1 (-2 قطعة = -400 ج.م)
        adj = self.db.adjust_stock(w1, 1, 8, reason="عجز جرد فعلي", user_id=sk_user["id"])
        self.assertTrue(adj["ok"])

        # التسوية تظهر كبند منفصل في تقرير الفاقد
        loss_rep = self.db.get_loss_summary_report()
        self.assertEqual(loss_rep["grand_totals"]["adjustment_cost"], -400.0)

        # بعد إقفال w1 ترفض adjust_stock
        self.db.set_warehouse_status(w1, "CLOSING", user_id=1)
        self.db.set_warehouse_status(w1, "CLOSED", user_id=1)
        self.assertFalse(self.db.adjust_stock(w1, 1, 7, reason="محاولة بعد الإقفال")["ok"])

    # ── 3.5.3 / 3.5ب.1 إقلاع داتابيز جديدة + set_password.py + Rate Limit ───
    def test_item3_boot_guard_and_login_rate_limit(self):
        import set_password

        # 1) داتابيز جديدة: الحسابات الافتراضية عليها must_change_password=1 -> النظام يقلع عادي
        old_sk = os.environ.get("SECRET_KEY")
        os.environ["SECRET_KEY"] = "test-strong-secret-key-for-boot-check-2026"
        try:
            self.app_mod.run_startup_security_checks()

            # أول دخول لحساب افتراضي يجبر التغيير إلى /change-password
            r_page = self.client.get("/login")
            tok = re.search(r'name="csrf_token" value="([^"]+)"', r_page.data.decode("utf-8")).group(1)
            r_first = self.client.post("/login", data={"username": "admin", "password": "admin123", "csrf_token": tok})
            self.assertEqual(r_first.status_code, 302)
            self.assertIn("/change-password", r_first.headers["Location"])

            # لو حساب عليه باسورد افتراضي ومعه must_change_password=0 -> حارس الإقلاع يرفض!
            con = self.db.get_db()
            con.execute("UPDATE users SET must_change_password=0 WHERE username='admin'")
            con.commit()
            con.close()
            with self.assertRaises(RuntimeError) as ctx:
                self.app_mod.run_startup_security_checks()
            self.assertIn("admin", str(ctx.exception))

            # استعادة/تغيير الباسورد عبر set_password.py يحل المشكلة ويمكّن الإقلاع
            res_cli = set_password.set_user_password_cli("admin", "Strong_admin_2026!")
            self.assertTrue(res_cli["ok"])
            self.app_mod.run_startup_security_checks()
        finally:
            if old_sk is not None:
                os.environ["SECRET_KEY"] = old_sk
            else:
                os.environ.pop("SECRET_KEY", None)

        # 3) Rate Limit على /login: 5 محاولات فاشلة -> 429 قفل 15 دقيقة
        self.client.get("/logout")
        r_page = self.client.get("/login")
        tok = re.search(r'name="csrf_token" value="([^"]+)"', r_page.data.decode("utf-8")).group(1)
        for i in range(4):
            r = self.client.post("/login", data={"username": "admin", "password": "wrong", "csrf_token": tok})
            self.assertEqual(r.status_code, 200)
        r5 = self.client.post("/login", data={"username": "admin", "password": "wrong", "csrf_token": tok})
        self.assertEqual(r5.status_code, 429)
        r6 = self.client.post("/login", data={"username": "admin", "password": "Strong_admin_2026!", "csrf_token": tok})
        self.assertEqual(r6.status_code, 429)

    # ── 3.5.4 تقرير الإقفال بسعر الحركة وقتها + سطر المطابقة مع الرصيد ──────
    def test_item4_closing_report_reconciliation_and_movement_price(self):
        self.db.add_item("PRC-001", "هيلتي تكسير", "قطعة", 1000.0, "TLS", 2, "A-1", "عام")
        self.db.add_to_main_stock(1, 20, "PO-1", user_id=1, reason="توريد")
        wid = self.db.create_site_warehouse("مصنع قنا", "2026-12-01")

        # تحويل 5 قطع بسعر 1000 وقت الحركة، إرجاع 2 -> متبقي 3 (قيمتها 3000 بسعر الحركة)
        self.db.transfer(wid, 1, 5, 1000.0, user_id=1, reason="تجهيز")
        self.db.record_movement(wid, 1, "RETURNED", 2, 1000.0, user_id=1, reason="إرجاع")

        # تغيير سعر الصنف اليوم إلى 9999 ج.م -> لا يجوز أن يتغير تقرير الإقفال التاريخي!
        self.db.update_item(1, "PRC-001", "هيلتي تكسير", "قطعة", unit_cost=9999.0)

        rep = self.db.get_overhaul_closing_report(wid)
        self.assertEqual(rep["items"][0]["unit_cost"], 1000.0)
        self.assertEqual(rep["totals"]["unreturned_cost"], 3000.0)
        self.assertTrue(rep["reconciliation"]["is_matched"])
        self.assertEqual(rep["reconciliation"]["diff_qty"], 0.0)
        self.assertEqual(rep["reconciliation"]["diff_egp"], 0.0)

        # إفساد الرصيد في stock بـ +2 قطعة -> سطر المطابقة يكشف الفرق (+2 وحدة = +2000 ج.م)
        con = self.db.get_db()
        con.execute("UPDATE stock SET qty=5 WHERE warehouse_id=? AND item_id=1", (wid,))
        con.commit()
        con.close()

        rep2 = self.db.get_overhaul_closing_report(wid)
        self.assertFalse(rep2["reconciliation"]["is_matched"])
        self.assertEqual(rep2["reconciliation"]["diff_qty"], 2.0)
        self.assertEqual(rep2["reconciliation"]["diff_egp"], 2000.0)

    # ── 3.5.5 دورة حياة CLOSED صارمة + منع أي حركة على CLOSED + إزالة /items/set-qty ──
    def test_item5_strict_closed_lifecycle_and_no_set_qty(self):
        self.db.add_item("CLS-001", "بنس لحام", "قطعة", 300.0, "WLD", 2, "A-1", "عام")
        self.db.add_to_main_stock(1, 20, "PO-1", user_id=1, reason="توريد")
        wid = self.db.create_site_warehouse("مصنع العامرية", "2026-12-01")
        tr = self.db.transfer(wid, 1, 5, 300.0, user_id=1, reason="تجهيز")
        self.assertTrue(tr["ok"])

        # ممنوع القفز مباشرة من OPEN إلى CLOSED
        self.assertFalse(self.db.set_warehouse_status(wid, "CLOSED", user_id=1)["ok"])

        # مسموح OPEN -> CLOSING
        self.assertTrue(self.db.set_warehouse_status(wid, "CLOSING", user_id=1)["ok"])
        # ممنوع الرجوع من CLOSING إلى OPEN
        self.assertFalse(self.db.set_warehouse_status(wid, "OPEN", user_id=1)["ok"])

        # مسموح CLOSING -> CLOSED (نهائي)
        self.assertTrue(self.db.set_warehouse_status(wid, "CLOSED", user_id=1)["ok"])
        self.assertFalse(self.db.set_warehouse_status(wid, "OPEN", user_id=1)["ok"])
        self.assertFalse(self.db.set_warehouse_status(wid, "CLOSING", user_id=1)["ok"])

        # كل دوال الحركة (transfer, record_movement, adjust_stock, void_movement) ترفض CLOSED
        self.assertFalse(self.db.transfer(wid, 1, 1, 300.0, user_id=1, reason="محاولة")["ok"])
        self.assertFalse(self.db.record_movement(wid, 1, "CONSUMED", 1, 300.0, user_id=1, reason="محاولة")["ok"])
        self.assertFalse(self.db.adjust_stock(wid, 1, 4, reason="محاولة", user_id=1)["ok"])
        self.assertFalse(self.db.void_movement(tr["movement_id"], "محاولة إلغاء بعد الإقفال", user_id=1)["ok"])

        # /items/set-qty تمت إزالته تماماً (404)
        tok = self._login_as("admin", username="admin", user_id=1)
        r = self.client.post("/items/set-qty", data={"csrf_token": tok, "item_id": 1, "new_qty": 100})
        self.assertEqual(r.status_code, 404)

    # ── 3.5.6 SECRET_KEY عند الإقلاع، Indexes، FK، price_history، reason إجباري ──
    def test_item6_secret_key_indexes_fk_price_history_and_reason(self):
        import sqlite3

        # 1) فحص SECRET_KEY عند الإقلاع
        old_sk = os.environ.get("SECRET_KEY")
        try:
            os.environ["SECRET_KEY"] = ""
            with self.assertRaises(RuntimeError) as ctx:
                self.app_mod.run_startup_security_checks()
            self.assertIn("SECRET_KEY", str(ctx.exception))
        finally:
            if old_sk is not None:
                os.environ["SECRET_KEY"] = old_sk
            else:
                os.environ.pop("SECRET_KEY", None)

        # 2) PRAGMA foreign_keys=ON + الفهارس على movements
        con = self.db.get_db()
        fk = con.execute("PRAGMA foreign_keys;").fetchone()[0]
        self.assertEqual(fk, 1)
        idx_names = {r["name"] for r in con.execute("PRAGMA index_list('movements');").fetchall()}
        self.assertIn("idx_movements_wh_item_date", idx_names)
        self.assertIn("idx_movements_doc_no", idx_names)
        with self.assertRaises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO movements (warehouse_id, item_id, type, direction, doc_no, qty, cost, unit_cost, date) "
                "VALUES (99999, 99999, 'RECEIVED', 'IN', 'X', 1, 1, 1, '2026-12-01')"
            )
        con.close()

        # 3) جدول price_history يسجل تغييرات السعر
        self.db.add_item("PH-001", "أسطوانة جلخ", "قطعة", 50.0, "CON", 10, "B-1", "عام")
        self.db.update_item(1, "PH-001", "أسطوانة جلخ", "قطعة", unit_cost=65.0, user_id=1)
        hist = self.db.get_price_history(1)
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["old_price"], 50.0)
        self.assertEqual(hist[0]["new_price"], 65.0)
        self.assertEqual(hist[0]["user_id"], 1)

        # 4) reason إجباري في كل دوال الحركة (ممنوع default)
        with self.assertRaises(ValueError):
            self.db.add_to_main_stock(1, 10, "PO-X", user_id=1, reason="")
        self.db.add_to_main_stock(1, 10, "PO-X", user_id=1, reason="توريد معتمد")
        wid = self.db.create_site_warehouse("مصنع اختبار", "2026-12-01")
        self.assertFalse(self.db.transfer(wid, 1, 2, 65.0, user_id=1, reason="")["ok"])
        self.assertTrue(self.db.transfer(wid, 1, 2, 65.0, user_id=1, reason="تجهيز موقع")["ok"])
        self.assertFalse(self.db.record_movement(wid, 1, "CONSUMED", 1, 65.0, user_id=1, reason="")["ok"])

    # ── 3.5ب.2 حارس rebuild_stock ضد السطور القديمة غير المربوطة ────────────
    def test_item35b_2_rebuild_stock_guard_on_unlinked_legacy(self):
        import migrate_legacy_ledger as mig

        self.db.add_item("UNL-001", "صاروخ", "قطعة", 500.0, "TLS", 2, "A-1", "عام")
        wid = self.db.create_site_warehouse("مصنع قديم 2", "2026-01-01")

        con = self.db.get_db()
        con.execute(
            "INSERT INTO movements (warehouse_id, item_id, type, direction, doc_no, qty, cost, unit_cost, date, note) "
            "VALUES (?, 1, 'TRANSFERRED', 'IN', '', 15, 7500, 500, '2026-01-02T10:00:00+02:00', 'تحويل قديم')",
            (wid,)
        )
        con.commit()
        con.close()

        # يجب أن يرفض rebuild_stock ويعرض العدد = 1
        unlinked = self.db.count_unlinked_legacy_movements()
        self.assertEqual(unlinked["total"], 1)
        with self.assertRaises(RuntimeError) as ctx:
            self.db.rebuild_stock()
        self.assertIn("migrate_legacy_ledger.py", str(ctx.exception))

        # شاشة الأدمن تعرض عدد السطور غير المربوطة وتوقف الزرار
        tok = self._login_as("admin", username="admin", user_id=1)
        r_admin = self.client.get("/admin")
        self.assertEqual(r_admin.status_code, 200)
        self.assertIn("حركات غير مربوطة: 1", r_admin.data.decode("utf-8"))

        # بعد تشغيل migrate_legacy_ledger يصبح العدد 0 ويعمل rebuild_stock ويطبع قبل وبعد
        mig.migrate_legacy_ledger(create_backup=False)
        self.assertEqual(self.db.count_unlinked_legacy_movements()["total"], 0)
        rebuilt = self.db.rebuild_stock()
        self.assertIn("before", rebuilt)
        self.assertIn("after", rebuilt)

    # ── 3.5ب.3 أبواب أمين المخزن الموحدة (can_access_warehouse) ────────────
    def test_item35b_3_storekeeper_warehouse_gates_all_routes(self):
        self.db.add_item("GT-001", "صاروخ", "قطعة", 500.0, "TLS", 2, "A-1", "عام")
        self.db.add_to_main_stock(1, 50, "PO-1", user_id=1, reason="توريد")
        wa = self.db.create_site_warehouse("موقع أ", "2026-12-01")
        wb = self.db.create_site_warehouse("موقع ب", "2026-12-02")
        self.db.transfer(wa, 1, 10, 500.0, user_id=1, reason="تجهيز أ")
        self.db.transfer(wb, 1, 10, 500.0, user_id=1, reason="تجهيز ب")

        self.db.add_user("sk_a", "StrongPass!A", "أمين موقع أ", "storekeeper", must_change_password=0, assigned_warehouse_id=wa)
        sk_a = self.db.authenticate_user("sk_a", "StrongPass!A")
        tok = self._login_as("storekeeper", username="sk_a", user_id=sk_a["id"])

        # محاولة الكتابة على موقع ب وعلى الرئيسي (1) في الأربع routes -> كلها تترفض 403
        for target_wid in (wb, 1):
            self.assertEqual(self.client.post("/storekeeper/adjust", data={
                "csrf_token": tok, "warehouse_id": target_wid, "item_id": 1, "actual_qty": 5, "reason": "محاولة"
            }).status_code, 403)
            self.assertEqual(self.client.post("/movement", data={
                "csrf_token": tok, "warehouse_id": target_wid, "item_id": 1, "type": "CONSUMED", "qty": 1, "reason": "محاولة"
            }).status_code, 403)
            self.assertEqual(self.client.post("/transfer", data={
                "csrf_token": tok, "site_wid": target_wid, "item_id": 1, "qty": 1, "reason": "محاولة"
            }).status_code, 403)

        # /items/receive (المستودع الرئيسي) يترفض 403 وفورم الاستلام مخفي من /items
        self.assertEqual(self.client.post("/items/receive", data={
            "csrf_token": tok, "item_id": 1, "qty": 5, "reason": "محاولة استلام"
        }).status_code, 403)
        self.assertNotIn("receiveModal", self.client.get("/items").data.decode("utf-8"))

        # مسموح له يشتغل على موقع أ المعين له
        self.assertEqual(self.client.post("/movement", data={
            "csrf_token": tok, "warehouse_id": wa, "item_id": 1, "type": "CONSUMED", "qty": 1, "reason": "استهلاك بموقع أ"
        }).status_code, 302)

        # أمين مخزن بدون تعيين (None) مسموح له بكل المواقع الفرعية وممنوع من الرئيسي نهائياً
        self.db.add_user("sk_all", "StrongPass!All", "أمين عام مواقع", "storekeeper", must_change_password=0, assigned_warehouse_id=None)
        sk_all = self.db.authenticate_user("sk_all", "StrongPass!All")
        tok_all = self._login_as("storekeeper", username="sk_all", user_id=sk_all["id"])
        self.assertEqual(self.client.get(f"/factory/{wb}").status_code, 200)
        self.assertEqual(self.client.post("/items/receive", data={
            "csrf_token": tok_all, "item_id": 1, "qty": 5, "reason": "محاولة"
        }).status_code, 403)

    # ── 3.5ب.4 قفل الدخول في الداتابيز: قفل مستخدم لا يقفل مستخدم آخر + بروكسي موثوق ──
    def test_item35b_4_db_rate_limit_username_isolation_and_proxy(self):
        self.db.update_user_password(1, "StrongAdmin#2026", must_change_password=0)
        self.db.update_user_password(2, "StrongManager#2026", must_change_password=0)

        r_page = self.client.get("/login")
        tok = re.search(r'name="csrf_token" value="([^"]+)"', r_page.data.decode("utf-8")).group(1)

        # 5 محاولات خاطئة لـ admin من نفس الـ IP (عبر بروكسي موثوق 127.0.0.1 -> X-Forwarded-For=10.20.30.40)
        headers = {"X-Forwarded-For": "10.20.30.40"}
        for _ in range(4):
            r = self.client.post("/login", data={"username": "admin", "password": "bad", "csrf_token": tok}, headers=headers)
            self.assertEqual(r.status_code, 200)
        r5 = self.client.post("/login", data={"username": "admin", "password": "bad", "csrf_token": tok}, headers=headers)
        self.assertEqual(r5.status_code, 429)

        # التأكد أن العداد مخزن في SQLite تحت المفتاح الحقيقي للـ IP من البروكسي الموثوق
        con = self.db.get_db()
        row = con.execute("SELECT fail_count FROM login_attempts WHERE attempt_key='user:10.20.30.40:admin'").fetchone()
        con.close()
        self.assertIsNotNone(row)
        self.assertEqual(row["fail_count"], 5)

        # مستخدم ثاني (manager) من نفس المكتب/IP يشتغل عادي تماماً!
        r_mgr = self.client.post("/login", data={"username": "manager", "password": "StrongManager#2026", "csrf_token": tok}, headers=headers)
        self.assertEqual(r_mgr.status_code, 302)

        # طلب من remote_addr غير موثوق يتجاهل X-Forwarded-For المزور
        with self.app.test_request_context("/login", environ_base={"REMOTE_ADDR": "8.8.8.8"}, headers={"X-Forwarded-For": "1.1.1.1"}):
            self.assertEqual(self.app_mod.get_client_ip(), "8.8.8.8")

    # ── 3.5ب.5 الفاقد يشمل التسويات السالبة فقط والتسويات الموجبة مش فاقد ──
    def test_item35b_5_loss_includes_negative_adjustments_only(self):
        self.db.add_item("LS-001", "صاروخ اختبار", "قطعة", 1000.0, "TLS", 2, "A-1", "عام")
        self.db.add_to_main_stock(1, 50, "PO-1", user_id=1, reason="توريد")
        w_neg = self.db.create_site_warehouse("مصنع عجز", "2026-12-01")
        w_pos = self.db.create_site_warehouse("مصنع فائض", "2026-12-02")

        # 1) خرج 10 بـ 1000، تسوية ناقص 6 (الفعلي 4)، ورجع 4 سليم -> الفاقد الكلي = 6000 (صافي التسوية السالبة)
        self.db.transfer(w_neg, 1, 10, 1000.0, user_id=1, reason="تجهيز")
        self.db.adjust_stock(w_neg, 1, 4, reason="عجز جرد 6 قطع", user_id=1)
        self.db.record_movement(w_neg, 1, "RETURNED", 4, 1000.0, user_id=1, reason="إرجاع الباقي")

        rep_neg = self.db.get_overhaul_closing_report(w_neg)
        self.assertEqual(rep_neg["totals"]["adjustment_cost"], -6000.0)
        self.assertEqual(rep_neg["totals"]["total_loss_value"], 6000.0)
        self.assertTrue(rep_neg["reconciliation"]["is_matched"])

        loss_neg = self.db.get_loss_summary_report(factory="مصنع عجز")
        self.assertEqual(loss_neg["grand_totals"]["adjustment_cost"], -6000.0)
        self.assertEqual(loss_neg["grand_totals"]["total_loss_value"], 6000.0)

        # 2) خرج 10 بـ 1000، تسوية موجبة +3 (الفعلي 13) -> الفاقد لا يزيد عن 10000 (التسوية الموجبة مش فاقد)
        self.db.transfer(w_pos, 1, 10, 1000.0, user_id=1, reason="تجهيز")
        self.db.adjust_stock(w_pos, 1, 13, reason="فائض جرد 3 قطع", user_id=1)

        rep_pos = self.db.get_overhaul_closing_report(w_pos)
        self.assertEqual(rep_pos["totals"]["adjustment_cost"], 3000.0)
        self.assertEqual(rep_pos["totals"]["total_loss_value"], 10000.0)
        self.assertTrue(rep_pos["reconciliation"]["is_matched"])

        loss_pos = self.db.get_loss_summary_report(factory="مصنع فائض")
        self.assertEqual(loss_pos["grand_totals"]["total_loss_value"], 10000.0)

    # ── 3.5ب.6 إغلاق اتصال SQLite عند reason فاضي + 404 لـ /factory/1/closing-report ──
    def test_item35b_6_main_closing_report_404_and_clean_empty_reason(self):
        self._login_as("admin", username="admin", user_id=1)
        r = self.client.get("/factory/1/closing-report")
        self.assertEqual(r.status_code, 404)
        self.assertIsNone(self.db.get_overhaul_closing_report(1))

        # reason فاضي يرجع فشل نظيف بدون تسريب اتصال مفتوح
        self.db.add_item("CLN-001", "مفتاح", "قطعة", 100.0, "TLS", 2, "A-1", "عام")
        self.db.add_to_main_stock(1, 10, "PO-1", user_id=1, reason="توريد")
        wid = self.db.create_site_warehouse("مصنع نظيف", "2026-12-01")
        self.assertFalse(self.db.transfer(wid, 1, 2, 100.0, user_id=1, reason="")["ok"])
        self.assertFalse(self.db.record_movement(wid, 1, "CONSUMED", 1, 100.0, user_id=1, reason="")["ok"])

    # ── 3.5ج.1 عزل /reports/log بدون wid ورفض /voucher بـ 403 للمخزن غير المسموح ──
    def test_item35c_1_log_and_voucher_warehouse_isolation(self):
        self.db.add_item("ISO-001", "صاروخ عزل", "قطعة", 500.0, "TLS", 2, "A-1", "عام")
        rec_mid = self.db.add_to_main_stock(1, 50, "PO-1", user_id=1, reason="توريد رئيسي")
        wa = self.db.create_site_warehouse("موقع أ", "2026-12-01")
        wb = self.db.create_site_warehouse("موقع ب", "2026-12-02")
        tr_a = self.db.transfer(wa, 1, 10, 500.0, user_id=1, reason="تحويل خاص بموقع أ")
        tr_b = self.db.transfer(wb, 1, 10, 500.0, user_id=1, reason="تحويل خاص بموقع ب")

        self.db.add_user("sk_iso", "StrongPass!Iso", "أمين موقع أ", "storekeeper", must_change_password=0, assigned_warehouse_id=wa)
        sk = self.db.authenticate_user("sk_iso", "StrongPass!Iso")
        self._login_as("storekeeper", username="sk_iso", user_id=sk["id"])

        # /reports/log بدون wid يعرض حركات موقع أ فقط (ولا يعرض الرئيسي ولا موقع ب)
        r_log = self.client.get("/reports/log")
        self.assertEqual(r_log.status_code, 200)
        html = r_log.data.decode("utf-8")
        self.assertIn("تحويل خاص بموقع أ", html)
        self.assertNotIn("تحويل خاص بموقع ب", html)
        self.assertNotIn("توريد رئيسي", html)

        # /voucher يقبل حركة موقع أ، ويرفض بـ 403 حركة موقع ب وحركة الرئيسي
        self.assertEqual(self.client.get(f"/voucher/{tr_a['movement_id']}").status_code, 200)
        self.assertEqual(self.client.get(f"/voucher/{tr_b['movement_id']}").status_code, 403)
        self.assertEqual(self.client.get(f"/voucher/{rec_mid}").status_code, 403)

    # ── 3.5ج.2 آخر IP في X-Forwarded-For / CF-Connecting-IP + تصفير عداد IP + حد أعلى ──
    def test_item35c_2_last_xff_cf_ip_and_ip_counter_reset(self):
        # آخر IP في X-Forwarded-For (وليس الأول المزور)
        with self.app.test_request_context(
            "/login", environ_base={"REMOTE_ADDR": "127.0.0.1"},
            headers={"X-Forwarded-For": "1.1.1.1, 2.2.2.2, 198.51.100.7"}
        ):
            self.assertEqual(self.app_mod.get_client_ip(), "198.51.100.7")

        # CF-Connecting-IP له الأولوية عند البروكسي الموثوق
        with self.app.test_request_context(
            "/login", environ_base={"REMOTE_ADDR": "127.0.0.1"},
            headers={"CF-Connecting-IP": "203.0.113.9", "X-Forwarded-For": "1.1.1.1"}
        ):
            self.assertEqual(self.app_mod.get_client_ip(), "203.0.113.9")

        # حد المكتب أعلى (>= 50) وتصفير عداد الـ IP بعد أي دخول ناجح
        self.assertGreaterEqual(self.db.LOGIN_IP_MAX_ATTEMPTS, 50)
        self.db.update_user_password(2, "StrongManager#2026", must_change_password=0)
        self.db.record_login_failure("198.51.100.7", "admin")
        self.db.record_login_failure("198.51.100.7", "admin")

        con = self.db.get_db()
        ip_row_before = con.execute("SELECT fail_count FROM login_attempts WHERE attempt_key='ip:198.51.100.7'").fetchone()
        self.assertEqual(ip_row_before["fail_count"], 2)

        r_page = self.client.get("/login")
        tok = re.search(r'name="csrf_token" value="([^"]+)"', r_page.data.decode("utf-8")).group(1)
        r_ok = self.client.post(
            "/login",
            data={"username": "manager", "password": "StrongManager#2026", "csrf_token": tok},
            headers={"X-Forwarded-For": "9.9.9.9, 198.51.100.7"}
        )
        self.assertEqual(r_ok.status_code, 302)
        ip_row_after = con.execute("SELECT fail_count FROM login_attempts WHERE attempt_key='ip:198.51.100.7'").fetchone()
        con.close()
        self.assertIsNone(ip_row_after)

    # ── 3.5ج.3 مستند الجرد الافتتاحي (OPENING) مرة واحدة + اعتماد للثاني + خارج الفاقد والتسويات ──
    def test_item35c_3_opening_inventory_once_and_approval(self):
        self.db.add_item("OPN-001", "صاروخ افتتاحي", "قطعة", 1000.0, "TLS", 2, "A-1", "عام")
        wid = self.db.create_site_warehouse("مصنع افتتاحي", "2026-12-01")

        # 1) أول جرد افتتاحي يقبل مباشرة (OPENING / IN)
        res1 = self.db.record_opening_inventory(
            wid, [{"item_id": 1, "qty": 15}], user_id=4, reason="جرد افتتاحي أول المدة"
        )
        self.assertTrue(res1["ok"])
        self.assertTrue(res1["doc_no"].startswith("OPN-"))

        # التحقق أن OPENING يبني الرصيد ويطابق rebuild_stock ولا يدخل في الفاقد أو التسويات
        self.db.rebuild_stock()
        rep = self.db.get_overhaul_closing_report(wid)
        self.assertEqual(rep["totals"]["adjustment_cost"], 0.0)
        self.assertEqual(rep["totals"]["total_loss_value"], 0.0)
        self.assertEqual(rep["reconciliation"]["stock_total_qty"], 15.0)
        self.assertTrue(rep["reconciliation"]["is_matched"])

        loss_rep = self.db.get_loss_summary_report(factory="مصنع افتتاحي")
        self.assertEqual(loss_rep["grand_totals"]["adjustment_cost"], 0.0)
        self.assertEqual(loss_rep["grand_totals"]["total_loss_value"], 0.0)

        # 2) جرد افتتاحي ثانٍ بدون اعتماد يترفض (requires_approval=True)
        res2_no_app = self.db.record_opening_inventory(
            wid, [{"item_id": 1, "qty": 5}], user_id=4, reason="جرد إضافي بدون اعتماد"
        )
        self.assertFalse(res2_no_app["ok"])
        self.assertTrue(res2_no_app.get("requires_approval"))

        # اعتماد من storekeeper (user_id=4) غير مصرح له -> يترفض
        res2_bad_app = self.db.record_opening_inventory(
            wid, [{"item_id": 1, "qty": 5}], user_id=4, reason="محاولة اعتماد غير مصرح", approved_by=4
        )
        self.assertFalse(res2_bad_app["ok"])

        # 3) جرد افتتاحي ثانٍ باعتماد manager (user_id=2) يقبل ويحفظ approved_by
        res2_ok = self.db.record_opening_inventory(
            wid, [{"item_id": 1, "qty": 5}], user_id=4, reason="جرد افتتاحي تكميلي معتمد", approved_by=2
        )
        self.assertTrue(res2_ok["ok"])
        self.assertEqual(res2_ok["approved_by"], 2)

        con = self.db.get_db()
        qty_now = con.execute("SELECT qty FROM stock WHERE warehouse_id=? AND item_id=1", (wid,)).fetchone()[0]
        con.close()
        self.assertEqual(qty_now, 20.0)

    # ── المرحلة 4 (1): شاشة /opening وصلاحياتها وقفل الجرد المتكرر ──────────
    def test_phase4_item1_opening_page_and_permissions(self):
        self.db.add_item("OPU-001", "دريل افتتاحي", "قطعة", 800.0, "TLS", 2, "A-1", "عام")
        wa = self.db.create_site_warehouse("موقع افتتاحي أ", "2026-12-01")
        wb = self.db.create_site_warehouse("موقع افتتاحي ب", "2026-12-02")

        self.db.add_user("sk_op", "StrongPass!Op", "أمين أ", "storekeeper", must_change_password=0, assigned_warehouse_id=wa)
        sk = self.db.authenticate_user("sk_op", "StrongPass!Op")
        tok = self._login_as("storekeeper", username="sk_op", user_id=sk["id"])

        # صفحة /opening تعرض موقع أ فقط ولا تعرض موقع ب ولا الرئيسي
        r = self.client.get("/opening")
        self.assertEqual(r.status_code, 200)
        html = r.data.decode("utf-8")
        self.assertIn("موقع افتتاحي أ", html)
        self.assertNotIn("موقع افتتاحي ب", html)
        self.assertNotIn("IMPACT HQ", html)
        self.assertEqual(self.client.get(f"/opening?wid={wb}").status_code, 403)

        # أول جرد عبر الفورم ينجح
        r_post = self.client.post("/opening-inventory", data={
            "csrf_token": tok, "warehouse_id": wa, "item_id": 1, "qty": 12,
            "doc_date": "2026-12-01", "reason": "رصيد افتتاحي أول المدة"
        })
        self.assertEqual(r_post.status_code, 302)

        # بعد الجرد الأول، صفحة /opening لـ storekeeper تظهر مقفولة بدون checkbox الموافقة
        html_locked = self.client.get(f"/opening?wid={wa}").data.decode("utf-8")
        self.assertIn("مقفول (يحتاج موافقة إدارية)", html_locked)
        self.assertNotIn("approve_reopen", html_locked)

        # للـ manager (من APPROVAL_ROLES) يظهر خيار الموافقة
        self._login_as("manager", username="manager", user_id=2)
        html_mgr = self.client.get(f"/opening?wid={wa}").data.decode("utf-8")
        self.assertIn("approve_reopen", html_mgr)

    # ── المرحلة 4 (2): منع الجرد الافتتاحي على المستودع الرئيسي لأي دور ────
    def test_phase4_item2_block_opening_on_main_warehouse(self):
        self.db.add_item("OPM-001", "صاروخ", "قطعة", 500.0, "TLS", 2, "A-1", "عام")
        # رفض على مستوى الداتابيز
        res = self.db.record_opening_inventory(1, [{"item_id": 1, "qty": 10}], user_id=1, reason="محاولة على الرئيسي")
        self.assertFalse(res["ok"])
        self.assertIn("الرئيسي", res["msg"])

        # رفض على مستوى /opening-inventory لكل الأدوار (حتى admin و manager و accounts)
        for role, uid in (("admin", 1), ("manager", 2), ("accounts", 3), ("storekeeper", 4)):
            tok = self._login_as(role, username=role, user_id=uid)
            r = self.client.post("/opening-inventory", data={
                "csrf_token": tok, "warehouse_id": 1, "item_id": 1, "qty": 10, "reason": "محاولة"
            })
            self.assertEqual(r.status_code, 400, f"Role {role} should get 400 on main warehouse opening")

    # ── المرحلة 4 (3): رصيد افتتاحي في تقرير الإقفال والفقد + مطابقة دورة كاملة ──
    def test_phase4_item3_opening_in_closing_and_loss_reports_full_cycle(self):
        self.db.add_item("CYC-001", "صاروخ دورة كاملة", "قطعة", 500.0, "TLS", 2, "A-1", "عام")
        self.db.add_to_main_stock(1, 50, "PO-1", user_id=1, reason="توريد")
        wid = self.db.create_site_warehouse("مصنع دورة كاملة", "2026-12-01")

        # دورة كاملة: جرد افتتاحي 10 + تحويل 8 - استهلاك 3 - إرجاع 2 - تالف 1 + تسوية (-2) => 10+8-3-2-1-2 = 10
        self.assertTrue(self.db.record_opening_inventory(wid, [{"item_id": 1, "qty": 10}], user_id=1, reason="افتتاحي")["ok"])
        self.assertTrue(self.db.transfer(wid, 1, 8, 500.0, user_id=1, reason="تحويل")["ok"])
        self.assertTrue(self.db.record_movement(wid, 1, "CONSUMED", 3, 500.0, user_id=1, reason="استهلاك")["ok"])
        self.assertTrue(self.db.record_movement(wid, 1, "RETURNED", 2, 500.0, user_id=1, reason="إرجاع")["ok"])
        self.assertTrue(self.db.record_movement(wid, 1, "DAMAGED", 1, 500.0, user_id=1, reason="تالف")["ok"])
        # الرصيد الآن 12، نسوّيه إلى 10 (فارق -2)
        self.assertTrue(self.db.adjust_stock(wid, 1, 10, reason="عجز جرد 2", user_id=1)["ok"])

        rep = self.db.get_overhaul_closing_report(wid)
        row = rep["items"][0]
        visible_sum = (
            row["opening_qty"]
            + row["transferred_qty"]
            + row["adjustment_qty"]
            - row["returned_qty"]
            - row["consumed_qty"]
            - row["damaged_qty"]
            - row["loss_qty"]
        )
        self.assertEqual(visible_sum, row["ledger_balance_qty"])
        self.assertEqual(visible_sum, row["current_stock_qty"])
        self.assertEqual(visible_sum, 10.0)
        self.assertTrue(rep["reconciliation"]["is_matched"])

        # التحقق من ظهور عمود رصيد افتتاحي في القوالب
        self._login_as("manager", username="manager", user_id=2)
        self.assertIn("رصيد افتتاحي", self.client.get(f"/factory/{wid}/closing-report").data.decode("utf-8"))
        loss_html = self.client.get("/reports/loss").data.decode("utf-8")
        self.assertIn("رصيد افتتاحي", loss_html)
        self.assertIn("المستودع / العمرة", loss_html)

    # ── المرحلة 4 (4): جدول الموردين وشاشة /suppliers وصلاحياتها ────────────
    def test_phase4_item4_suppliers_crud_and_roles(self):
        # storekeeper ممنوع من /suppliers
        self._login_as("storekeeper", username="keeper", user_id=4)
        self.assertEqual(self.client.get("/suppliers").status_code, 302)

        # accounts مسموح له بالإضافة والتعديل والتعطيل (بدون حذف نهائي)
        tok = self._login_as("accounts", username="accounts", user_id=3)
        self.assertEqual(self.client.get("/suppliers").status_code, 200)
        r_add = self.client.post("/suppliers/add", data={
            "csrf_token": tok, "code": "SUP-01", "name": "شركة النيل للعِدد",
            "phone": "01000000001", "email": "sales@nile.eg", "address": "القاهرة", "notes": "مورد رئيسي"
        })
        self.assertEqual(r_add.status_code, 302)
        sups = self.db.get_suppliers()
        self.assertEqual(len(sups), 1)
        sid = sups[0]["id"]
        self.assertEqual(sups[0]["active"], 1)

        # تعديل
        self.client.post("/suppliers/edit", data={
            "csrf_token": tok, "supplier_id": sid, "code": "SUP-01",
            "name": "شركة النيل المعدلة", "phone": "01099999999", "email": "", "address": "", "notes": ""
        })
        self.assertEqual(self.db.get_supplier(sid)["name"], "شركة النيل المعدلة")

        # تعطيل بدون حذف نهائي
        self.client.post(f"/suppliers/toggle/{sid}", data={"csrf_token": tok})
        self.assertEqual(self.db.get_supplier(sid)["active"], 0)
        self.assertEqual(len(self.db.get_suppliers(only_active=False)), 1)

    # ── المرحلة 4 (5): فواتير الشراء، الاستلام مرة واحدة عبر IN، الأسعار، وcan_access_warehouse ──
    def test_phase4_item5_purchase_invoices_flow_and_rbac(self):
        self.db.add_item("PI-001", "صاروخ شراء", "قطعة", 100.0, "TLS", 2, "A-1", "عام")
        sup_id = self.db.add_supplier("SUP-P1", "مورد الشراء", "01012345678")
        wa = self.db.create_site_warehouse("موقع شراء أ", "2026-12-01")
        wb = self.db.create_site_warehouse("موقع شراء ب", "2026-12-02")

        # إنشاء فاتورة مسودة على موقع أ بسعر 1234.56 (بواسطة accounts)
        tok_acc = self._login_as("accounts", username="accounts", user_id=3)
        r_add = self.client.post("/purchase-invoices/add", data={
            "csrf_token": tok_acc, "supplier_invoice_no": "SINV-100", "supplier_id": sup_id,
            "warehouse_id": wa, "invoice_date": "2026-12-05", "notes": "شراء عمرة",
            "item_id[]": ["1"], "qty[]": ["5"], "unit_cost[]": ["1234.56"],
        })
        self.assertEqual(r_add.status_code, 302)
        invs = self.db.get_purchase_invoices()
        self.assertEqual(len(invs), 1)
        pid = invs[0]["id"]
        self.assertEqual(invs[0]["status"], "draft")

        # التعديل مسموح في draft
        r_ed = self.client.post(f"/purchase-invoices/{pid}/edit", data={
            "csrf_token": tok_acc, "supplier_invoice_no": "SINV-100-ED", "supplier_id": sup_id,
            "warehouse_id": wa, "invoice_date": "2026-12-05", "notes": "معدل",
            "item_id[]": ["1"], "qty[]": ["6"], "unit_cost[]": ["1234.56"],
        })
        self.assertEqual(r_ed.status_code, 302)

        # استلام الفاتورة مرة أولى -> received + حركة IN في movements (تطابق rebuild_stock!)
        r_rec1 = self.client.post(f"/purchase-invoices/{pid}/receive", data={"csrf_token": tok_acc})
        self.assertEqual(r_rec1.status_code, 302)
        inv_after = self.db.get_purchase_invoice(pid)
        self.assertEqual(inv_after["status"], "received")

        con = self.db.get_db()
        movs = con.execute("SELECT * FROM movements WHERE warehouse_id=? AND type='RECEIVED' AND direction='IN'", (wa,)).fetchall()
        con.close()
        self.assertEqual(len(movs), 1)
        self.assertEqual(movs[0]["qty"], 6.0)
        self.assertEqual(movs[0]["unit_cost"], 1234.56)

        # rebuild_stock يثبت أن الرصيد جاء من حركات IN وليس كتابة مباشرة في stock
        rebuilt = self.db.rebuild_stock()
        after_map = {w["id"]: w["total_qty"] for w in rebuilt["after"]}
        self.assertEqual(after_map[wa], 6.0)

        # محاولة استلام ثانية تترفض (400) ومحاولة تعديل بعد الاستلام تترفض (400)
        self.assertEqual(self.client.post(f"/purchase-invoices/{pid}/receive", data={"csrf_token": tok_acc}).status_code, 400)
        self.assertEqual(self.client.post(f"/purchase-invoices/{pid}/edit", data={
            "csrf_token": tok_acc, "supplier_invoice_no": "X", "supplier_id": sup_id,
            "warehouse_id": wa, "invoice_date": "2026-12-05", "item_id[]": ["1"], "qty[]": ["1"], "unit_cost[]": ["1"]
        }).status_code, 400)

        # تقرير آخر سعر شراء لكل صنف
        last_prices = self.db.get_last_purchase_prices()
        self.assertEqual(len(last_prices), 1)
        self.assertEqual(last_prices[0]["last_unit_cost"], 1234.56)

        # صلاحية المخزن والأسعار لـ storekeeper:
        # أمين موقع ب لا يرى فاتورة موقع أ (403)، وأمين موقع أ يراها بدون أي سعر في HTML
        self.db.add_user("sk_pa", "StrongPass!PA", "أمين أ", "storekeeper", must_change_password=0, assigned_warehouse_id=wa)
        self.db.add_user("sk_pb", "StrongPass!PB", "أمين ب", "storekeeper", must_change_password=0, assigned_warehouse_id=wb)
        sk_b = self.db.authenticate_user("sk_pb", "StrongPass!PB")
        self._login_as("storekeeper", username="sk_pb", user_id=sk_b["id"])
        self.assertEqual(self.client.get(f"/purchase-invoices/{pid}").status_code, 403)
        self.assertNotIn("SINV-100-ED", self.client.get("/purchase-invoices").data.decode("utf-8"))

        sk_a = self.db.authenticate_user("sk_pa", "StrongPass!PA")
        self._login_as("storekeeper", username="sk_pa", user_id=sk_a["id"])
        r_sk_det = self.client.get(f"/purchase-invoices/{pid}")
        self.assertEqual(r_sk_det.status_code, 200)
        html_sk = r_sk_det.data.decode("utf-8")
        self.assertIn("6.00", html_sk)
        self.assertNotIn("1,234.56", html_sk)
        self.assertNotIn("1234.56", html_sk)

    # ── المرحلة 4 (6): تقرير المشتريات /reports/purchases والفلترة ─────────
    def test_phase4_item6_purchases_report_filters(self):
        self.db.add_item("PR-001", "أسطوانة قطعية", "قطعة", 50.0, "CON", 10, "B-1", "عام")
        s1 = self.db.add_supplier("S1", "مورد أول")
        s2 = self.db.add_supplier("S2", "مورد ثاني")
        w1 = self.db.create_site_warehouse("موقع مشتريات 1", "2026-12-01")

        p1 = self.db.create_purchase_invoice("F-1", s1, 1, "2026-11-10", [{"item_id": 1, "qty": 10, "unit_cost": 40.0}], created_by=1)
        p2 = self.db.create_purchase_invoice("F-2", s2, w1, "2026-12-05", [{"item_id": 1, "qty": 20, "unit_cost": 55.0}], created_by=1)
        self.db.receive_purchase_invoice(p1, user_id=1)
        self.db.receive_purchase_invoice(p2, user_id=1)

        # بدون فلترة: الكمية = 30، القيمة = 400 + 1100 = 1500
        rep_all = self.db.get_purchases_report()
        self.assertEqual(rep_all["total_qty"], 30.0)
        self.assertEqual(rep_all["total_value"], 1500.0)

        # فلترة بالمورد + المستودع + الفترة
        rep_s2 = self.db.get_purchases_report(supplier_id=s2, warehouse_id=w1, date_from="2026-12-01", date_to="2026-12-31")
        self.assertEqual(rep_s2["total_qty"], 20.0)
        self.assertEqual(rep_s2["total_value"], 1100.0)

        # صلاحيات /reports/purchases: storekeeper مرفوض، manager/accounts مقبول
        self._login_as("storekeeper", username="keeper", user_id=4)
        self.assertEqual(self.client.get("/reports/purchases").status_code, 302)
        self._login_as("accounts", username="accounts", user_id=3)
        r = self.client.get(f"/reports/purchases?supplier_id={s2}&warehouse_id={w1}&from=2026-12-01&to=2026-12-31")
        self.assertEqual(r.status_code, 200)
        self.assertIn("1,100.00", r.data.decode("utf-8"))

    # ── المرحلة 4 (7): قفل username من أي IP بعد 20 فشل + تصفير العدادات الثلاثة ──
    def test_phase4_item7_global_username_lockout_across_rotating_ips(self):
        self.db.update_user_password(1, "StrongAdmin#2026", must_change_password=0)
        self.db.update_user_password(2, "StrongManager#2026", must_change_password=0)

        r_page = self.client.get("/login")
        tok = re.search(r'name="csrf_token" value="([^"]+)"', r_page.data.decode("utf-8")).group(1)

        # 20 محاولة فاشلة لـ admin من 20 IP مختلف -> تغيير الـ IP لا يتجاوز القفل!
        for i in range(1, 20):
            r = self.client.post(
                "/login",
                data={"username": "admin", "password": "wrong", "csrf_token": tok},
                headers={"X-Forwarded-For": f"10.10.0.{i}"}
            )
            self.assertEqual(r.status_code, 200)

        r20 = self.client.post(
            "/login",
            data={"username": "admin", "password": "wrong", "csrf_token": tok},
            headers={"X-Forwarded-For": "10.10.0.20"}
        )
        self.assertEqual(r20.status_code, 429)

        # محاولة 21 من IP جديد تماماً حتى بباسورد صحيح تظل مقفولة (429)
        r21 = self.client.post(
            "/login",
            data={"username": "admin", "password": "StrongAdmin#2026", "csrf_token": tok},
            headers={"X-Forwarded-For": "10.10.0.99"}
        )
        self.assertEqual(r21.status_code, 429)

        # التحقق أن أي دخول ناجح يصفر العدادات الثلاثة (user+IP, user_global, ip)
        self.db.record_login_failure("10.20.0.1", "manager")
        self.db.record_login_failure("10.20.0.1", "manager")
        r_ok = self.client.post(
            "/login",
            data={"username": "manager", "password": "StrongManager#2026", "csrf_token": tok},
            headers={"X-Forwarded-For": "10.20.0.1"}
        )
        self.assertEqual(r_ok.status_code, 302)
        con = self.db.get_db()
        for k in ("user:10.20.0.1:manager", "user_global:manager", "ip:10.20.0.1"):
            self.assertIsNone(con.execute("SELECT 1 FROM login_attempts WHERE attempt_key=?", (k,)).fetchone())
        con.close()

    # ── المرحلة 4 (8): سكربت backup.py بـ sqlite3 .backup والاحتفاظ بآخر 14 نسخة ──
    def test_phase4_item8_sqlite_backup_and_retention(self):
        import shutil
        import sqlite3
        import backup

        self.db.add_item("BK-001", "صاروخ نسخة احتياطية", "قطعة", 750.0, "TLS", 2, "A-1", "عام")
        tmp_dir = tempfile.mkdtemp(prefix="impact_bk_")
        try:
            last_res = None
            for _ in range(16):
                last_res = backup.create_backup(db_path=self.tmp_db.name, backup_dir=tmp_dir, keep=14)

            files = [f for f in os.listdir(tmp_dir) if f.endswith(".db")]
            self.assertEqual(len(files), 14)
            self.assertEqual(last_res["kept_count"], 14)

            # التأكد أن النسخة الاحتياطية تفتح بـ sqlite3 ويُقرأ منها جدول items
            bcon = sqlite3.connect(last_res["backup_path"])
            row = bcon.execute("SELECT code, name FROM items WHERE code='BK-001'").fetchone()
            bcon.close()
            self.assertIsNotNone(row)
            self.assertEqual(row[0], "BK-001")
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    # ── دفعة تصليح قبل المرحلة 5 (1): فواتير الشراء المستلمة في تقرير الإقفال والفقد ──
    def test_fix_item1_closing_report_includes_purchase_receipts(self):
        self.db.add_item("PRX-001", "صاروخ شراء مباشر", "قطعة", 600.0, "TLS", 2, "A-1", "عام")
        sup_id = self.db.add_supplier("SUP-X1", "مورد مباشر")
        wid = self.db.create_site_warehouse("مصنع مشتريات مباشرة", "2026-12-01")

        # جرد افتتاحي 10 + فاتورة شراء 5 اتستلمت على نفس المخزن => الرصيد = 15 والمطابقة = 0
        self.assertTrue(self.db.record_opening_inventory(wid, [{"item_id": 1, "qty": 10}], user_id=1, reason="افتتاحي")["ok"])
        pid = self.db.create_purchase_invoice("INV-X1", sup_id, wid, "2026-12-05", [{"item_id": 1, "qty": 5, "unit_cost": 600.0}], created_by=1)
        self.assertTrue(self.db.receive_purchase_invoice(pid, user_id=1)["ok"])

        rep = self.db.get_overhaul_closing_report(wid)
        row = rep["items"][0]
        self.assertEqual(row["opening_qty"], 10.0)
        self.assertEqual(row["received_qty"], 5.0)
        visible_sum = (
            row["opening_qty"]
            + row["received_qty"]
            + row["transferred_qty"]
            + row["adjustment_qty"]
            - row["returned_qty"]
            - row["consumed_qty"]
            - row["damaged_qty"]
            - row["loss_qty"]
        )
        self.assertEqual(visible_sum, 15.0)
        self.assertEqual(row["ledger_balance_qty"], 15.0)
        self.assertEqual(row["current_stock_qty"], 15.0)
        self.assertTrue(rep["reconciliation"]["is_matched"])
        self.assertEqual(rep["reconciliation"]["diff_qty"], 0.0)

        self._login_as("manager", username="manager", user_id=2)
        self.assertIn("مشتريات مستلمة", self.client.get(f"/factory/{wid}/closing-report").data.decode("utf-8"))
        loss_rep = self.db.get_loss_summary_report(factory="مصنع مشتريات مباشرة")
        self.assertEqual(loss_rep["grand_totals"]["received_cost"], 3000.0)

    # ── دفعة تصليح قبل المرحلة 5 (2): الرصيد الافتتاحي في تقرير الفقد كرصيد بداية الفترة ──
    def test_fix_item2_loss_report_period_opening_balance(self):
        self.db.add_item("PER-001", "صاروخ فترة", "قطعة", 500.0, "TLS", 2, "A-1", "عام")
        self.db.add_to_main_stock(1, 50, "PO-1", user_id=1, reason="توريد")
        wid = self.db.create_site_warehouse("مصنع فترة", "2026-12-01")

        # جرد افتتاحي 10 بتاريخ 2026-12-01 + تحويل 5 بتاريخ 2026-12-02 (قيمة 7500)
        self.db.record_opening_inventory(wid, [{"item_id": 1, "qty": 10}], user_id=1, reason="افتتاحي", doc_date="2026-12-01")
        tr = self.db.transfer(wid, 1, 5, 500.0, user_id=1, reason="تحويل")
        con = self.db.get_db()
        con.execute("UPDATE movements SET date='2026-12-02T10:00:00+02:00' WHERE doc_no=?", (tr["doc_no"],))
        con.commit()
        con.close()

        # الحالة 1: فترة تشمل الجرد الافتتاحي (2026-12-01 .. 2026-12-31) -> رصيد افتتاحي 10 (5000 ج.م)
        rep_inc = self.db.get_loss_summary_report(factory="مصنع فترة", date_from="2026-12-01", date_to="2026-12-31")
        self.assertEqual(rep_inc["by_overhaul"][0]["opening_qty"], 10.0)
        self.assertEqual(rep_inc["by_overhaul"][0]["opening_cost"], 5000.0)

        # الحالة 2: فترة تبدأ بعد الجرد الافتتاحي والتحويل (2026-12-05 .. 2026-12-31) -> رصيد بداية الفترة 15 (7500 ج.م) وليس صفراً!
        rep_after = self.db.get_loss_summary_report(factory="مصنع فترة", date_from="2026-12-05", date_to="2026-12-31")
        self.assertEqual(len(rep_after["by_overhaul"]), 1)
        self.assertEqual(rep_after["by_overhaul"][0]["opening_qty"], 15.0)
        self.assertEqual(rep_after["by_overhaul"][0]["opening_cost"], 7500.0)

    # ── دفعة تصليح قبل المرحلة 5 (3): 400 عند نقص warehouse_id ورسالة القفل الدقيقة ──
    def test_fix_item3_missing_warehouse_id_400_and_accurate_lock_messages(self):
        # 1) /opening-inventory بدون warehouse_id يرجع 400 مش 500
        tok = self._login_as("admin", username="admin", user_id=1)
        r_missing = self.client.post("/opening-inventory", data={"csrf_token": tok, "item_id": "1", "qty": "5", "reason": "تجربة"})
        self.assertEqual(r_missing.status_code, 400)

        # 2) رسالة القفل الحقيقية لعداد اليوزر العالمي (20 محاولة) مش "5 محاولات"
        self.client.get("/logout")
        r_page = self.client.get("/login")
        ltok = re.search(r'name="csrf_token" value="([^"]+)"', r_page.data.decode("utf-8")).group(1)
        for i in range(1, 20):
            self.client.post("/login", data={"username": "admin", "password": "bad", "csrf_token": ltok}, headers={"X-Forwarded-For": f"10.55.0.{i}"})
        r20 = self.client.post("/login", data={"username": "admin", "password": "bad", "csrf_token": ltok}, headers={"X-Forwarded-For": "10.55.0.20"})
        self.assertEqual(r20.status_code, 429)
        body20 = r20.data.decode("utf-8")
        self.assertIn("20 محاولة", body20)
        self.assertNotIn("5 محاولات", body20)

        # 3) رسالة القفل الحقيقية لعداد الـ IP (50 محاولة)
        for i in range(1, 50):
            self.db.record_login_failure("10.99.99.99", f"fakeuser{i}")
        r50 = self.client.post("/login", data={"username": "fakeuser50", "password": "bad", "csrf_token": ltok}, headers={"X-Forwarded-For": "10.99.99.99"})
        self.assertEqual(r50.status_code, 429)
        self.assertIn("50 محاولة", r50.data.decode("utf-8"))

    # ── دفعة تصليح قبل المرحلة 5 (4): صلاحيات فواتير الشراء ومنع الاستلام بسعر صفر ──
    def test_fix_item4_purchase_invoice_roles_and_zero_price_receive_block(self):
        self.db.add_item("PRB-001", "صاروخ صلاحيات", "قطعة", 100.0, "TLS", 2, "A-1", "عام")
        sup_id = self.db.add_supplier("SUP-RB1", "مورد صلاحيات")
        wa = self.db.create_site_warehouse("موقع صلاحيات أ", "2026-12-01")

        self.db.add_user("sk_inv", "StrongPass!Inv", "أمين استلام", "storekeeper", must_change_password=0, assigned_warehouse_id=wa)
        sk = self.db.authenticate_user("sk_inv", "StrongPass!Inv")

        # 1) أمين المخزن يحاول يعمل فاتورة أو يفتح /purchase-invoices/new -> 403، ولا يرى زرار الإنشاء
        tok_sk = self._login_as("storekeeper", username="sk_inv", user_id=sk["id"])
        self.assertEqual(self.client.get("/purchase-invoices/new").status_code, 403)
        self.assertEqual(self.client.post("/purchase-invoices/add", data={
            "csrf_token": tok_sk, "supplier_invoice_no": "BAD-1", "supplier_id": sup_id,
            "warehouse_id": wa, "invoice_date": "2026-12-05", "item_id[]": ["1"], "qty[]": ["5"], "unit_cost[]": ["0"]
        }).status_code, 403)
        self.assertNotIn("إنشاء فاتورة شراء جديدة", self.client.get("/purchase-invoices").data.decode("utf-8"))

        # 2) فاتورة أسعارها صفر: الاستلام يرجع 400 ولا تُكتب أي حركة في movements
        pid_zero = self.db.create_purchase_invoice("ZERO-1", sup_id, wa, "2026-12-05", [{"item_id": 1, "qty": 4, "unit_cost": 0.0}], created_by=2)
        r_zero = self.client.post(f"/purchase-invoices/{pid_zero}/receive", data={"csrf_token": tok_sk})
        self.assertEqual(r_zero.status_code, 400)
        self.assertEqual(self.db.get_purchase_invoice(pid_zero)["status"], "draft")
        con = self.db.get_db()
        self.assertEqual(con.execute("SELECT COUNT(*) FROM movements WHERE warehouse_id=?", (wa,)).fetchone()[0], 0)
        con.close()

        # 3) فاتورة فيها سعر > 0: أمين المخزن يشوف الكميات بدون أي سعر في الصفحة ويستلمها عادي
        pid_ok = self.db.create_purchase_invoice("OK-1", sup_id, wa, "2026-12-05", [{"item_id": 1, "qty": 7, "unit_cost": 888.88}], created_by=2)
        r_det = self.client.get(f"/purchase-invoices/{pid_ok}")
        self.assertEqual(r_det.status_code, 200)
        det_html = r_det.data.decode("utf-8")
        self.assertIn("7.00", det_html)
        self.assertNotIn("888.88", det_html)

        r_rec = self.client.post(f"/purchase-invoices/{pid_ok}/receive", data={"csrf_token": tok_sk})
        self.assertEqual(r_rec.status_code, 302)
        self.assertEqual(self.db.get_purchase_invoice(pid_ok)["status"], "received")

    # ── دفعة تصليح قبل المرحلة 5 (5): منع void مباشر لحركة فاتورة + إلغاء الاستلام لإرجاعها draft ──
    def test_fix_item5_void_purchase_movement_and_cancel_receipt(self):
        self.db.add_item("VP-001", "صاروخ إلغاء استلام", "قطعة", 500.0, "TLS", 2, "A-1", "عام")
        sup_id = self.db.add_supplier("SUP-VP1", "مورد إلغاء")
        wa = self.db.create_site_warehouse("موقع إلغاء", "2026-12-01")

        pid = self.db.create_purchase_invoice("VP-100", sup_id, wa, "2026-12-05", [{"item_id": 1, "qty": 8, "unit_cost": 500.0}], created_by=1)
        rec = self.db.receive_purchase_invoice(pid, user_id=1)
        self.assertTrue(rec["ok"])
        mov_id = rec["movement_ids"][0]

        # الحالة 1: محاولة void مباشر على حركة الفاتورة تترفض برسالة واضحة، وتبقى الفاتورة received والرصيد 8
        v_direct = self.db.void_movement(mov_id, "محاولة إلغاء مباشر", user_id=1)
        self.assertFalse(v_direct["ok"])
        self.assertIn("فاتورة الشراء", v_direct["msg"])
        self.assertEqual(self.db.get_purchase_invoice(pid)["status"], "received")
        con = self.db.get_db()
        self.assertEqual(con.execute("SELECT qty FROM stock WHERE warehouse_id=? AND item_id=1", (wa,)).fetchone()[0], 8.0)

        # الحالة 2: إلغاء الاستلام عبر /purchase-invoices/<pid>/cancel-receipt يلغي الحركات، يصفر الرصيد، ويرجع الفاتورة draft
        tok = self._login_as("accounts", username="accounts", user_id=3)
        r_cancel = self.client.post(f"/purchase-invoices/{pid}/cancel-receipt", data={
            "csrf_token": tok, "reason": "خطأ في كمية الفاتورة"
        })
        self.assertEqual(r_cancel.status_code, 302)
        self.assertEqual(self.db.get_purchase_invoice(pid)["status"], "draft")
        self.assertEqual(con.execute("SELECT qty FROM stock WHERE warehouse_id=? AND item_id=1", (wa,)).fetchone()[0], 0.0)
        self.assertEqual(con.execute("SELECT is_void FROM movements WHERE id=?", (mov_id,)).fetchone()[0], 1)
        con.close()

        # ويمكن استلام الفاتورة مجدداً بعد رجوعها draft
        rec2 = self.db.receive_purchase_invoice(pid, user_id=1)
        self.assertTrue(rec2["ok"])
        self.assertEqual(self.db.get_purchase_invoice(pid)["status"], "received")

    # ── دفعة صغيرة (1): إلغاء الاستلام ميعملش رصيد سالب (فرعي + رئيسي) ──────
    def test_smallfix_item1_cancel_receipt_blocks_negative_stock(self):
        self.db.add_item("NEG-001", "صاروخ رصيد سالب", "قطعة", 500.0, "TLS", 2, "A-1", "عام")
        sup_id = self.db.add_supplier("SUP-NEG", "مورد")
        wa = self.db.create_site_warehouse("موقع سالب", "2026-12-01")

        # 1) على مخزن فرعي: استلام 8، استهلاك 5 (الرصيد 3) -> إلغاء الاستلام يترفض 400
        pid_site = self.db.create_purchase_invoice("NEG-S1", sup_id, wa, "2026-12-05", [{"item_id": 1, "qty": 8, "unit_cost": 500.0}], created_by=1)
        self.assertTrue(self.db.receive_purchase_invoice(pid_site, user_id=1)["ok"])
        self.assertTrue(self.db.record_movement(wa, 1, "CONSUMED", 5, 500.0, user_id=1, reason="استهلاك")["ok"])

        tok = self._login_as("accounts", username="accounts", user_id=3)
        r_site = self.client.post(f"/purchase-invoices/{pid_site}/cancel-receipt", data={"csrf_token": tok, "reason": "محاولة إلغاء"})
        self.assertEqual(r_site.status_code, 400)
        self.assertEqual(self.db.get_purchase_invoice(pid_site)["status"], "received")
        con = self.db.get_db()
        self.assertEqual(con.execute("SELECT qty FROM stock WHERE warehouse_id=? AND item_id=1", (wa,)).fetchone()[0], 3.0)

        # 2) على المخزن الرئيسي: استلام 10، تحويل 10 لموقع -> إلغاء الاستلام يترفض 400
        pid_main = self.db.create_purchase_invoice("NEG-M1", sup_id, 1, "2026-12-05", [{"item_id": 1, "qty": 10, "unit_cost": 500.0}], created_by=1)
        self.assertTrue(self.db.receive_purchase_invoice(pid_main, user_id=1)["ok"])
        self.assertTrue(self.db.transfer(wa, 1, 10, 500.0, user_id=1, reason="تحويل كامل")["ok"])

        r_main = self.client.post(f"/purchase-invoices/{pid_main}/cancel-receipt", data={"csrf_token": tok, "reason": "محاولة إلغاء رئيسي"})
        self.assertEqual(r_main.status_code, 400)
        self.assertEqual(self.db.get_purchase_invoice(pid_main)["status"], "received")
        self.assertEqual(con.execute("SELECT qty FROM stock WHERE warehouse_id=1 AND item_id=1").fetchone()[0], 0.0)
        con.close()

    # ── دفعة صغيرة (2): backfill لمرة واحدة لـ receive_doc_no في init_db للفواتير القديمة ──
    def test_smallfix_item2_backfill_legacy_receive_doc_no_in_init_db(self):
        self.db.add_item("LGR-001", "صاروخ فاتورة قديمة", "قطعة", 400.0, "TLS", 2, "A-1", "عام")
        sup_id = self.db.add_supplier("SUP-LGR", "مورد قديم")
        wa = self.db.create_site_warehouse("موقع قديم", "2026-12-01")

        pid = self.db.create_purchase_invoice("OLD-INV-9", sup_id, wa, "2026-12-01", [{"item_id": 1, "qty": 6, "unit_cost": 400.0}], created_by=1)
        rec = self.db.receive_purchase_invoice(pid, user_id=1)
        orig_doc_no = rec["doc_no"]
        mov_id = rec["movement_ids"][0]

        # محاكاة قاعدة قديمة: الفاتورة received لكن receive_doc_no فاضي
        con = self.db.get_db()
        con.execute("UPDATE purchase_invoices SET receive_doc_no='' WHERE id=?", (pid,))
        con.commit()
        con.close()

        # تشغيل init_db يملأ receive_doc_no تلقائياً من حركة RECEIVED المطابقة
        self.db.init_db()
        inv_after = self.db.get_purchase_invoice(pid)
        self.assertEqual(inv_after["receive_doc_no"], orig_doc_no)

        # الآن الحركة محمية من void المباشر، وإلغاء الاستلام يشتغل عليها بشكل سليم
        self.assertFalse(self.db.void_movement(mov_id, "محاولة مباشر", user_id=1)["ok"])
        self.assertTrue(self.db.cancel_purchase_invoice_receipt(pid, "إلغاء فاتورة قديمة", user_id=1)["ok"])
        self.assertEqual(self.db.get_purchase_invoice(pid)["status"], "draft")

    # ── دفعة صغيرة (3): كمية أو سعر غير رقمي في /purchase-invoices/add يرجع 400 ──
    def test_smallfix_item3_invalid_qty_or_price_returns_400(self):
        self.db.add_item("INV400-1", "صاروخ", "قطعة", 100.0, "TLS", 2, "A-1", "عام")
        sup_id = self.db.add_supplier("SUP-400", "مورد")
        tok = self._login_as("accounts", username="accounts", user_id=3)

        r_bad_qty = self.client.post("/purchase-invoices/add", data={
            "csrf_token": tok, "supplier_invoice_no": "B-1", "supplier_id": sup_id,
            "warehouse_id": 1, "invoice_date": "2026-12-05",
            "item_id[]": ["1"], "qty[]": ["abc"], "unit_cost[]": ["100"]
        })
        self.assertEqual(r_bad_qty.status_code, 400)

        r_bad_cost = self.client.post("/purchase-invoices/add", data={
            "csrf_token": tok, "supplier_invoice_no": "B-2", "supplier_id": sup_id,
            "warehouse_id": 1, "invoice_date": "2026-12-05",
            "item_id[]": ["1"], "qty[]": ["5"], "unit_cost[]": ["not-a-number"]
        })
        self.assertEqual(r_bad_cost.status_code, 400)


if __name__ == "__main__":
    unittest.main()
