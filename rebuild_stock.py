"""
Rebuild Stock Cache from Movements Ledger
يعيد بناء جدول الأرصدة (stock) بالكامل من سجل الحركات غير الملغاة (movements).
"""

import database as db


def main():
    db.init_db()
    result = db.rebuild_stock()
    print(f"Stock cache rebuilt successfully from ledger: {result['rows_written']} stock rows across {result['movements_processed']} active movements.")


if __name__ == "__main__":
    main()
