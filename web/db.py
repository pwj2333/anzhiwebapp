# -*- coding: utf-8 -*-
"""数据访问层（网页版）。

设计：屏蔽 SQLite / PostgreSQL 差异，提供统一的 query / execute 接口。
桌面版表结构（ship / cert / cert_file）是复用对象；另新增 web_user 表存账号。
"""
from __future__ import annotations
from . import config

_BACKEND = config.DB_BACKEND


def _is_pg() -> bool:
    return _BACKEND == "postgres"


def get_conn():
    """返回一个 DB-API 连接（行以 dict 方式访问）。"""
    if _is_pg():
        import psycopg2
        import psycopg2.extras
        conn = psycopg2.connect(config.DATABASE_URL)
        return conn
    else:
        import sqlite3
        conn = sqlite3.connect(config.SQLITE_PATH)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn


def query(sql: str, params=(), one: bool = False):
    """执行查询，返回 list[dict] 或单个 dict。"""
    # 占位符适配：调用方统一用 ?
    if _is_pg():
        sql = sql.replace("?", "%s")
    conn = get_conn()
    try:
        if not _is_pg():
            cur = conn.cursor()
            cur.execute(sql, params)
            rows = cur.fetchall()
            out = [dict(r) for r in rows]
        else:
            import psycopg2.extras
            cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            cur.execute(sql, params)
            out = [dict(r) for r in cur.fetchall()]
        if one:
            return out[0] if out else None
        return out
    finally:
        conn.close()


def execute(sql: str, params=()) -> int:
    """执行写操作，返回受影响行数。"""
    if _is_pg():
        sql = sql.replace("?", "%s")
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


WEB_USER_DDL_SQLITE = """
CREATE TABLE IF NOT EXISTS web_user (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'viewer',  -- admin / viewer
    display_name  TEXT,
    active        INTEGER DEFAULT 1,
    created_at    TEXT DEFAULT (datetime('now','localtime'))
);
"""

WEB_USER_DDL_PG = """
CREATE TABLE IF NOT EXISTS web_user (
    id            SERIAL PRIMARY KEY,
    username      TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'viewer',
    display_name  TEXT,
    active        INTEGER DEFAULT 1,
    created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""


def init_web_tables():
    """SQLite 复用桌面版表结构，PostgreSQL 需要事先导入业务表。"""
    if not _is_pg():
        config.SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = get_conn()
    try:
        if _is_pg():
            conn.cursor().execute(WEB_USER_DDL_PG)
        else:
            from app.db import SCHEMA
            conn.executescript("BEGIN;\n" + SCHEMA + WEB_USER_DDL_SQLITE)
        conn.commit()
    finally:
        conn.close()
    check_schema()


def check_schema():
    query("""SELECT u.id, u.username, u.password_hash, u.active, u.role,
                    s.id, s.name, s.ship_type, s.gross_tonnage, s.call_sign, s.imo_no, s.reg_no, s.status,
                    c.id, c.ship_id, c.category, c.cert_name, c.cert_no, c.authority,
                    c.issue_date, c.expire_date, c.remark, c.updated_at,
                    f.id, f.cert_id, f.file_name, f.stored_path, f.expire_date
             FROM web_user u, ship s, cert c, cert_file f WHERE 1=0""")
