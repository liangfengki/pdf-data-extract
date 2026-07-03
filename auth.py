import sqlite3
import functools
from werkzeug.security import generate_password_hash, check_password_hash
from flask import session, redirect, url_for, jsonify
from config import DB_PATH


def init_db(db_path=None):
    path = db_path or DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.execute(
        "CREATE TABLE IF NOT EXISTS users ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "username TEXT UNIQUE NOT NULL,"
        "password_hash TEXT NOT NULL"
        ")"
    )
    conn.commit()

    cursor = conn.execute("PRAGMA table_info(users)")
    columns = [row[1] for row in cursor.fetchall()]
    if "is_admin" not in columns:
        conn.execute("ALTER TABLE users ADD COLUMN is_admin INTEGER DEFAULT 0")
        conn.commit()

    # Create default admin user if not exists
    row = conn.execute("SELECT id FROM users WHERE username='liangfengki'").fetchone()
    if not row:
        conn.execute(
            "INSERT INTO users (username, password_hash, is_admin) VALUES (?, ?, 1)",
            ("liangfengki", generate_password_hash("QAZplm0528..")),
        )
    else:
        conn.execute("UPDATE users SET is_admin=1 WHERE username='liangfengki'")
    conn.commit()
    conn.close()


def create_user(username, password, is_admin=False, db_path=None):
    path = db_path or DB_PATH
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            "INSERT INTO users (username, password_hash, is_admin) VALUES (?, ?, ?)",
            (username, generate_password_hash(password), 1 if is_admin else 0),
        )
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False
    finally:
        conn.close()


def verify_user(username, password, db_path=None):
    path = db_path or DB_PATH
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT id, username, password_hash, is_admin FROM users WHERE username = ?",
        (username,),
    ).fetchone()
    conn.close()
    if row and check_password_hash(row["password_hash"], password):
        return {"id": row["id"], "username": row["username"], "is_admin": row["is_admin"]}
    return None


def get_user_by_id(user_id, db_path=None):
    path = db_path or DB_PATH
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT id, username, is_admin FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    conn.close()
    if row:
        return {"id": row["id"], "username": row["username"], "is_admin": row["is_admin"]}
    return None


def list_users(db_path=None):
    path = db_path or DB_PATH
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT id, username, is_admin FROM users").fetchall()
    conn.close()
    return [{"id": r["id"], "username": r["username"], "is_admin": r["is_admin"]} for r in rows]


def delete_user(user_id, db_path=None):
    path = db_path or DB_PATH
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT id, username, is_admin FROM users WHERE id = ?", (user_id,)).fetchone()
    if not row:
        conn.close()
        return False, "用户不存在"
    if row["username"] == "liangfengki":
        conn.close()
        return False, "不能删除默认管理员"
    admin_count = conn.execute("SELECT COUNT(*) as cnt FROM users WHERE is_admin=1").fetchone()["cnt"]
    if row["is_admin"] and admin_count <= 1:
        conn.close()
        return False, "不能删除最后一个管理员"
    conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    conn.commit()
    conn.close()
    return True, "删除成功"


def update_password(username, new_password, db_path=None):
    path = db_path or DB_PATH
    conn = sqlite3.connect(str(path))
    conn.execute(
        "UPDATE users SET password_hash = ? WHERE username = ?",
        (generate_password_hash(new_password), username),
    )
    conn.commit()
    changes = conn.total_changes
    conn.close()
    return changes > 0


def rename_user(old_username, new_username, db_path=None):
    """Rename a user in DB. Returns (ok, message). Does NOT move data dirs — caller must do that."""
    path = db_path or DB_PATH
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    # Check new name not taken
    exists = conn.execute("SELECT id FROM users WHERE username = ?", (new_username,)).fetchone()
    if exists:
        conn.close()
        return False, "用户名已存在"
    row = conn.execute("SELECT id, username FROM users WHERE username = ?", (old_username,)).fetchone()
    if not row:
        conn.close()
        return False, "用户不存在"
    conn.execute("UPDATE users SET username = ? WHERE username = ?", (new_username, old_username))
    conn.commit()
    conn.close()
    return True, "修改成功"


def set_admin(user_id, is_admin, db_path=None):
    path = db_path or DB_PATH
    conn = sqlite3.connect(str(path))
    conn.execute("UPDATE users SET is_admin = ? WHERE id = ?", (1 if is_admin else 0, user_id))
    conn.commit()
    conn.close()


def login_required(f):
    @functools.wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated


def admin_required(f):
    @functools.wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("is_admin"):
            return jsonify({"error": "权限不足"}), 403
        return f(*args, **kwargs)
    return decorated
