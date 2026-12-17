"""账号管理工具。首次部署运行 python manage_user.py add admin --role admin。"""
import argparse
import secrets
from getpass import getpass

from web import auth, config, db


def main():
    parser = argparse.ArgumentParser(description="船舶档案平台账号管理")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="列出账号")
    sub.add_parser("bootstrap", help="仅在 SQLite 没有账号时创建首个管理员")
    for cmd in ("add", "passwd", "disable", "enable"):
        p = sub.add_parser(cmd)
        p.add_argument("username")
        if cmd in ("add", "passwd"):
            p.add_argument("password", nargs="?", help="建议省略，在提示时输入")
        if cmd == "add":
            p.add_argument("--role", default="viewer", choices=["admin", "viewer"])
            p.add_argument("--name", default="")
    args = parser.parse_args()
    db.init_web_tables()
    if args.cmd == "bootstrap":
        if config.DB_BACKEND != "sqlite":
            parser.error("请用 add 命令创建 PostgreSQL 管理员")
        if not db.query("SELECT id FROM web_user LIMIT 1"):
            password = secrets.token_urlsafe(24)
            path = config.SQLITE_PATH.parent / "initial-admin.txt"
            with path.open("x", encoding="utf-8") as out:
                path.chmod(0o600)
                out.write(f"admin\n{password}\n")
            if not auth.create_user("admin", password, role="admin", display_name="系统管理员"):
                path.unlink()
                parser.error("账号已存在")
            print("首次创建管理员，请妥善保存 data/initial-admin.txt 后移除该文件")
        else:
            print("保留已有账号和密码")
        return
    if args.cmd == "list":
        for row in db.query("SELECT username, role, display_name, active FROM web_user ORDER BY id"):
            print(row["username"], row["role"], row["display_name"], "启用" if row["active"] else "停用")
        return

    name = args.username.strip()
    if not name or len(name) > 100:
        parser.error("用户名长度应为 1 至 100 个字符")
    exists = auth.get_user(name)
    if args.cmd == "add" and exists:
        parser.error("账号已存在")
    if args.cmd != "add" and not exists:
        parser.error("账号不存在")

    if args.cmd in ("add", "passwd"):
        password = args.password
        if password is None:
            password = getpass("新密码：")
            if password != getpass("请再次输入："):
                parser.error("两次输入的密码不一致")
        if len(password.strip()) < 12 or len(password.encode()) > 72:
            parser.error("密码至少 12 个字符，UTF-8 编码最多 72 字节")
        if args.cmd == "add":
            auth.create_user(name, password, role=args.role, display_name=args.name)
        else:
            auth.set_password(name, password)
    else:
        db.execute("UPDATE web_user SET active = ? WHERE username = ?", (int(args.cmd == "enable"), name))
    print("账号操作完成", name, args.cmd)


if __name__ == "__main__":
    main()
