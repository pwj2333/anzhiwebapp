"""账号管理工具。首次部署运行 python manage_user.py add admin --role admin。"""
import argparse
from getpass import getpass

from web import auth, db


def main():
    parser = argparse.ArgumentParser(description="船舶档案平台账号管理")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="列出账号")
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
