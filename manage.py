import sys
from auth import init_db, create_user
from config import DB_PATH


def cmd_create_user(args):
    if len(args) < 2:
        print("Usage: python manage.py create-user <username> <password>")
        sys.exit(1)
    username, password = args[0], args[1]
    init_db()
    if create_user(username, password):
        print(f"User '{username}' created successfully.")
    else:
        print(f"Error: User '{username}' already exists.")
        sys.exit(1)


def cmd_list_users(_args):
    import sqlite3
    init_db()
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT id, username FROM users ORDER BY id").fetchall()
    conn.close()
    if not rows:
        print("No users found.")
        return
    print(f"{'ID':<6} {'Username'}")
    print("-" * 30)
    for r in rows:
        print(f"{r['id']:<6} {r['username']}")


COMMANDS = {
    "create-user": cmd_create_user,
    "list-users": cmd_list_users,
}


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print("Usage: python manage.py <command> [args]")
        print("Commands:")
        for cmd in COMMANDS:
            print(f"  {cmd}")
        sys.exit(1)
    COMMANDS[sys.argv[1]](sys.argv[2:])


if __name__ == "__main__":
    main()
