"""
One-time idempotent migration script for legacy single-sided ledger movements:
  1. Creates an automatic timestamped backup of the SQLite database before any changes.
  2. For every legacy TRANSFERRED row on a site warehouse without a paired TRANSFER_OUT on Main HQ (wid=1),
     creates the matching TRANSFER_OUT/OUT row on Main HQ with the same doc_no, date, user_id, and is_backfill=1.
  3. For every legacy RETURNED row on a site warehouse without a paired RETURN_IN on Main HQ (wid=1),
     creates the matching RETURN_IN/IN row on Main HQ with the same doc_no, date, user_id, and is_backfill=1.
  4. Backfills missing/zero unit_cost on legacy movements from the current item unit_cost (once).
  5. Does NOT run rebuild_stock automatically — run `python rebuild_stock.py` manually afterwards.
"""

import os
import shutil
import database as db


def backup_database(db_path=None):
    target = db_path or os.environ.get("IMPACT_DB_PATH", db.DB)
    if not os.path.exists(target):
        return None
    ts = db.cairo_now().strftime("%Y%m%d_%H%M%S")
    backup_path = f"{target}.pre_backfill_{ts}.bak"
    shutil.copy2(target, backup_path)
    return backup_path


def migrate_legacy_ledger(create_backup=True):
    db.init_db()
    backup_path = backup_database() if create_backup else None

    con = db.get_db()
    cur = con.cursor()

    created_transfer_out = 0
    created_return_in = 0
    unit_cost_filled = 0

    # 1. تعبئة unit_cost الناقص/الصفري في الحركات القديمة مرة واحدة من سعر الصنف
    missing_cost_rows = cur.execute("""
        SELECT m.id, m.qty, i.unit_cost
        FROM movements m
        JOIN items i ON i.id = m.item_id
        WHERE (m.unit_cost IS NULL OR m.unit_cost = 0) AND i.unit_cost > 0
    """).fetchall()
    for r in missing_cost_rows:
        uc = float(r["unit_cost"])
        cur.execute(
            "UPDATE movements SET unit_cost=?, cost=? WHERE id=?",
            (uc, round(float(r["qty"]) * uc, 2), r["id"])
        )
        unit_cost_filled += 1

    # 2. Backfill TRANSFER_OUT للتحويلات القديمة ذات الطرف الواحد
    legacy_transfers = cur.execute("""
        SELECT * FROM movements
        WHERE type = 'TRANSFERRED' AND warehouse_id != 1 AND is_void = 0 AND is_backfill = 0
        ORDER BY id
    """).fetchall()

    for m in legacy_transfers:
        doc_no = (m["doc_no"] or "").strip()
        if not doc_no:
            doc_no = f"LEGACY-TRF-{m['id']:06d}"
            cur.execute("UPDATE movements SET doc_no=?, direction='IN' WHERE id=?", (doc_no, m["id"]))

        pair = cur.execute(
            "SELECT id FROM movements WHERE warehouse_id=1 AND type='TRANSFER_OUT' AND doc_no=?",
            (doc_no,)
        ).fetchone()
        if not pair:
            cur.execute(
                """
                INSERT INTO movements
                    (warehouse_id, item_id, type, direction, doc_no, qty, cost, unit_cost,
                     date, note, reason, ref_no, user_id, is_void, is_backfill)
                VALUES (1, ?, 'TRANSFER_OUT', 'OUT', ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 1)
                """,
                (
                    m["item_id"], doc_no, m["qty"], m["cost"], m["unit_cost"],
                    m["date"], f"[Backfill] {m['note'] or 'تحويل صادر قديم'}",
                    m["reason"] or m["note"] or "Backfill legacy transfer",
                    m["ref_no"], m["user_id"],
                )
            )
            created_transfer_out += 1

    # 3. Backfill RETURN_IN للمرتجعات القديمة ذات الطرف الواحد
    legacy_returns = cur.execute("""
        SELECT * FROM movements
        WHERE type = 'RETURNED' AND warehouse_id != 1 AND is_void = 0 AND is_backfill = 0
        ORDER BY id
    """).fetchall()

    for m in legacy_returns:
        doc_no = (m["doc_no"] or "").strip()
        if not doc_no:
            doc_no = f"LEGACY-RET-{m['id']:06d}"
            cur.execute("UPDATE movements SET doc_no=?, direction='OUT' WHERE id=?", (doc_no, m["id"]))

        pair = cur.execute(
            "SELECT id FROM movements WHERE warehouse_id=1 AND type='RETURN_IN' AND doc_no=?",
            (doc_no,)
        ).fetchone()
        if not pair:
            cur.execute(
                """
                INSERT INTO movements
                    (warehouse_id, item_id, type, direction, doc_no, qty, cost, unit_cost,
                     date, note, reason, ref_no, user_id, is_void, is_backfill)
                VALUES (1, ?, 'RETURN_IN', 'IN', ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 1)
                """,
                (
                    m["item_id"], doc_no, m["qty"], m["cost"], m["unit_cost"],
                    m["date"], f"[Backfill] {m['note'] or 'مرتجع وارد قديم'}",
                    m["reason"] or m["note"] or "Backfill legacy return",
                    m["ref_no"], m["user_id"],
                )
            )
            created_return_in += 1

    con.commit()
    con.close()
    return {
        "backup_path": backup_path,
        "created_transfer_out": created_transfer_out,
        "created_return_in": created_return_in,
        "unit_cost_filled": unit_cost_filled,
    }


def main():
    res = migrate_legacy_ledger(create_backup=True)
    if res["backup_path"]:
        print(f"Backup created: {res['backup_path']}")
    print(
        f"Backfill complete: TRANSFER_OUT added={res['created_transfer_out']}, "
        f"RETURN_IN added={res['created_return_in']}, "
        f"unit_cost backfilled={res['unit_cost_filled']}."
    )
    print("Next manual step: run `python rebuild_stock.py` to rebuild and compare warehouse balances.")


if __name__ == "__main__":
    main()
