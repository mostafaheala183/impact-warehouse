"""
Rebuild Stock Cache from Movements Ledger (Manual Step after Legacy Backfill)
يعيد بناء جدول الأرصدة (stock) من سجل الحركات غير الملغاة ويطبع رصيد كل مخزن قبل وبعد.
يرفض التشغيل إذا وُجدت سطور TRANSFERRED أو RETURNED قديمة بدون سطر مقابل.
"""

import sys
import database as db


def main():
    db.init_db()
    try:
        result = db.rebuild_stock()
    except RuntimeError as e:
        print(f"ERROR: {e}")
        sys.exit(1)

    before_map = {w["id"]: w for w in result["before"]}
    after_map = {w["id"]: w for w in result["after"]}

    print("=== Warehouse Stock Balances (Before vs After Rebuild) ===")
    for wid in sorted(after_map.keys()):
        b_qty = before_map.get(wid, {}).get("total_qty", 0.0)
        a_qty = after_map[wid]["total_qty"]
        name = after_map[wid]["name"]
        diff = round(a_qty - b_qty, 4)
        print(f"  [#{wid}] {name}: BEFORE={b_qty:.2f} -> AFTER={a_qty:.2f} (diff={diff:+.2f})")

    print(
        f"\nRebuilt {result['rows_written']} stock rows "
        f"from {result['movements_processed']} active ledger movements."
    )


if __name__ == "__main__":
    main()
