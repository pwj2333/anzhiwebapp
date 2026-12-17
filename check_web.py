"""运行 python check_web.py。只使用临时空库和本机随机端口。"""
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlencode
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, ProxyHandler, build_opener

import uvicorn

with tempfile.TemporaryDirectory() as tmp:
    os.environ.update(APP_DB_BACKEND="sqlite", APP_SQLITE_PATH=str(Path(tmp) / "test.db"),
                      APP_UPLOAD_DIR=str(Path(tmp) / "pdf"), APP_HTTPS_ONLY="0",
                      APP_SECRET_KEY=secrets.token_hex(32))
    password = secrets.token_hex(16)
    subprocess.run([sys.executable, str(Path(__file__).with_name("manage_user.py")),
                    "add", "check", password, "--role", "admin"], check=True)
    from web.app import app, db

    assert db.query("SELECT username FROM web_user") == [{"username": "check"}]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        try:
            for _ in range(100):
                if server.started or not worker.is_alive():
                    break
                time.sleep(0.05)
            assert server.started
            browser = build_opener(ProxyHandler({}), HTTPCookieProcessor())

            def fetch(path, **form):
                data = urlencode(form).encode() if form else None
                with browser.open(url + path, data=data, timeout=10) as response:
                    return response.read().decode()

            def token(html):
                return re.search(r'name="csrf" value="([^"]+)"', html)[1]

            assert json.loads(fetch("/health")) == {"ok": True}
            page = fetch("/login", csrf=token(fetch("/")), username="check", password=password)
            assert "暂无船舶数据" in page
            csrf = token(page)
            assert "/admin/users" in page
            viewer = dict(username="reader", role="viewer", password=secrets.token_hex(16))
            assert "至少 12" in fetch("/admin/users/add", csrf=csrf, **{**viewer, "password": "short"})
            assert "已创建账号" in fetch("/admin/users/add", csrf=csrf, **viewer)
            assert "账号已存在" in fetch("/admin/users/add", csrf=csrf, **viewer)
            db.execute("INSERT INTO ship(name) VALUES(?)", ("示例船",))
            db.execute("INSERT INTO cert(ship_id,cert_name) VALUES(1,?)", ("船舶证书",))
            db.execute("INSERT INTO cert(cert_name) VALUES(?)", ("公司证书",))
            assert "公司证书" in fetch("/company")
            assert "船舶证书" in fetch("/ships/1")
            url_save = "/api/cert/1/update"
            fetch(url_save, csrf=csrf, cert_no="A1", authority="Office", issue_date="2025-01-01",
                  expire_date="2030-01-01")
            assert "新备注" in fetch(url_save, csrf=csrf, remark="新备注")
            row = db.query("SELECT cert_no,authority,issue_date,expire_date,remark FROM cert WHERE id=1", one=True)
            assert tuple(row.values()) == ("A1", "Office", "2025-01-01", "2030-01-01", "新备注")
            fetch(url_save, csrf=csrf, expire_date="")
            assert not db.query("SELECT expire_date FROM cert WHERE id=1", one=True)["expire_date"]
            assert 'name="username"' in fetch("/logout", csrf=csrf)
            page = fetch("/login", csrf=token(fetch("/login")), username="reader", password=viewer["password"])
            assert "示例船" in page and "/admin/users" not in page
            for path, form in [("/admin/users", {}), ("/admin/users/add", viewer), (url_save, {"remark": "test"})]:
                try:
                    fetch(path, **({"csrf": token(page), **form} if form else {}))
                except HTTPError as exc:
                    assert exc.code == 403
                else:
                    raise AssertionError(path)
        finally:
            server.should_exit = True
            worker.join(timeout=10)
            assert not worker.is_alive()
    print("通过：空库、管理员和只读账号、健康检查、登录、船舶和公司证书、部分更新、清空日期、退出")
