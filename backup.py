"""
Safe Online SQLite Backup Utility for IMPACT WMS
- Uses sqlite3.Connection.backup() (safe even while WAL mode / live writes are active; never raw cp).
- Saves timestamped backups under ./backups/
- Keeps only the last 14 backups automatically.
"""

import os
import sqlite3
import database as db

DEFAULT_BACKUP_DIR = os.path.join(db.BASE_DIR, "backups")
DEFAULT_KEEP_COUNT = 14


def create_backup(db_path=None, backup_dir=None, keep=DEFAULT_KEEP_COUNT) -> dict:
    source_path = db_path or os.environ.get("IMPACT_DB_PATH", db.DB)
    if not os.path.exists(source_path):
        raise FileNotFoundError(f"Database file not found: {source_path}")

    target_dir = backup_dir or DEFAULT_BACKUP_DIR
    os.makedirs(target_dir, exist_ok=True)

    ts = db.cairo_now().strftime("%Y%m%d_%H%M%S_%f")
    backup_filename = f"impact_warehouse_{ts}.db"
    backup_path = os.path.join(target_dir, backup_filename)

    src_con = sqlite3.connect(source_path, timeout=30.0)
    dst_con = sqlite3.connect(backup_path)
    try:
        with dst_con:
            src_con.backup(dst_con)
    finally:
        dst_con.close()
        src_con.close()

    # الاحتفاظ بآخر 14 نسخة فقط وحذف الأقدم
    existing = sorted(
        [
            os.path.join(target_dir, f)
            for f in os.listdir(target_dir)
            if f.startswith("impact_warehouse_") and f.endswith(".db")
        ]
    )
    removed = []
    if keep > 0 and len(existing) > keep:
        to_delete = existing[:-keep]
        for old_file in to_delete:
            try:
                os.remove(old_file)
                removed.append(old_file)
            except OSError:
                pass

    return {
        "backup_path": backup_path,
        "kept_count": len(existing) - len(removed),
        "removed_count": len(removed),
    }


def main():
    res = create_backup()
    print(
        f"SQLite backup created safely: {res['backup_path']} "
        f"(kept={res['kept_count']}, pruned={res['removed_count']})"
    )


if __name__ == "__main__":
    main()
