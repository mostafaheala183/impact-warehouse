"""
CLI Password Recovery / Reset Utility for IMPACT WMS
الاستخدام:
  python set_password.py <username> [new_password]
إذا لم يُمرّر الباسورد الجديد في السطر، سيُطلب إدخاله بشكل مخفي (getpass).
"""

import sys
import getpass
import database as db


def set_user_password_cli(username: str, new_password: str, force_change: bool = False) -> dict:
    db.init_db()
    if len(new_password) < 6:
        return {"ok": False, "msg": "كلمة المرور يجب أن لا تقل عن 6 أحرف."}
    if new_password in db.FORBIDDEN_DEFAULT_PASSWORDS:
        return {"ok": False, "msg": "ممنوع استخدام كلمات المرور الافتراضية."}

    con = db.get_db()
    user = con.execute("SELECT id, username FROM users WHERE username=?", (username.strip(),)).fetchone()
    con.close()
    if not user:
        return {"ok": False, "msg": f"المستخدم '{username}' غير موجود."}

    db.update_user_password(user["id"], new_password, must_change_password=1 if force_change else 0)
    return {"ok": True, "msg": f"تم تحديث كلمة المرور للمستخدم '{user['username']}' بنجاح."}


def main():
    if len(sys.argv) < 2:
        print("Usage: python set_password.py <username> [new_password]")
        sys.exit(1)

    username = sys.argv[1]
    if len(sys.argv) >= 3:
        new_pw = sys.argv[2]
    else:
        new_pw = getpass.getpass(f"New password for '{username}': ")
        confirm = getpass.getpass("Confirm new password: ")
        if new_pw != confirm:
            print("Error: Passwords do not match.")
            sys.exit(1)

    res = set_user_password_cli(username, new_pw)
    print(res["msg"])
    sys.exit(0 if res["ok"] else 1)


if __name__ == "__main__":
    main()
