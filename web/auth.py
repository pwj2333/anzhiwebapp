# -*- coding: utf-8 -*-
"""账号密码认证 + 角色。密码用 bcrypt 哈希（passlib）。"""
from __future__ import annotations
from passlib.context import CryptContext
from . import db

_pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(pw: str) -> str:
    return _pwd.hash(pw)


def verify_password(pw: str, hashed: str) -> bool:
    try:
        return _pwd.verify(pw, hashed)
    except Exception:
        return False


def get_user(username: str):
    return db.query("SELECT * FROM web_user WHERE username = ?",
                    (username,), one=True)


def authenticate(username: str, password: str):
    u = get_user(username)
    if not u:
        return None
    if not u.get("active", 1):
        return None
    if not verify_password(password, u["password_hash"]):
        return None
    return u


def create_user(username: str, password: str, role: str = "viewer",
                display_name: str = "") -> bool:
    """创建账号。已存在返回 False。"""
    if get_user(username):
        return False
    db.execute(
        "INSERT INTO web_user(username, password_hash, role, display_name) "
        "VALUES(?, ?, ?, ?)",
        (username, hash_password(password), role, display_name or username),
    )
    return True


def set_password(username: str, new_pw: str) -> bool:
    if not get_user(username):
        return False
    db.execute("UPDATE web_user SET password_hash = ? WHERE username = ?",
               (hash_password(new_pw), username))
    return True
