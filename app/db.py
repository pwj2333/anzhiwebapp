# -*- coding: utf-8 -*-
"""数据库连接与建表。

使用 SQLite，整个数据库就是一个文件，复制即备份。
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from typing import Iterator

from .config import DB_PATH, ensure_dirs

# ---------------------------------------------------------------- 建表语句

SCHEMA = """
CREATE TABLE IF NOT EXISTS ship (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT    NOT NULL UNIQUE,   -- 当前船名（对外展示名）
    former_names  TEXT,                      -- 曾用名，多个用 / 分隔
    ship_type     TEXT,                      -- 船舶种类
    length_oa     REAL,                      -- 总长 m
    breadth       REAL,                      -- 型宽 m
    depth         REAL,                      -- 型深/型长 m（原始表列名"型长"）
    gross_tonnage REAL,                      -- 总吨
    net_tonnage   REAL,                      -- 净吨
    deadweight    REAL,                      -- 载重吨
    total_power   REAL,                      -- 总功率 kW
    built_date    TEXT,                      -- 建成日期 YYYY-MM-DD
    imo_no        TEXT,                      -- IMO 编号
    mmsi          TEXT,                      -- 九位码
    call_sign     TEXT,                      -- 呼号
    reg_no        TEXT,                      -- 所有权登记号码
    reg_no_first  TEXT,                      -- 初次登记号码
    ship_id_no    TEXT,                      -- 船舶识别号（CN 开头）
        class_cert_no TEXT,                      -- 入级证书编号（CCS）
    survey_reg_no TEXT,                      -- 船检证书登记号
    owner_name    TEXT,                      -- 所有权人
    owner_address TEXT,                      -- 所有权人地址
    capacity_type TEXT,                      -- 获得运力的方式（自有/光租/融资租赁）
    trade_area    TEXT,                      -- 船舶运输证情况（省际/内贸/外贸）
    -- 以下为「所有权证书全字段」补充的共性字段
    nav_area      TEXT,                      -- 航区（沿海/近海/远海/远洋/无限）
    port_of_registry  TEXT,                  -- 船籍港
    home_port     TEXT,                      -- 原船籍港
    hull_material TEXT,                      -- 船体材料
    built_place   TEXT,                      -- 造船地点及造船厂
    main_engine   TEXT,                      -- 主机种类
    engine_count  INTEGER,                   -- 主机数目
    co_ownership  TEXT,                      -- 船舶共有情况
    acquire_owner_date TEXT,                 -- 取得所有权日期
    status        TEXT    DEFAULT '在营',    -- 在营 / 已退出
    remark        TEXT,
    created_at    TEXT    DEFAULT (datetime('now','localtime')),
    updated_at    TEXT    DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS ship_alias (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ship_id  INTEGER NOT NULL REFERENCES ship(id) ON DELETE CASCADE,
    alias    TEXT    NOT NULL UNIQUE          -- 别名 / 英文名 / 曾用名
);

CREATE TABLE IF NOT EXISTS cert (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    -- 主体：船舶证书填 ship_id；公司证书 ship_id 为空
    ship_id       INTEGER REFERENCES ship(id) ON DELETE CASCADE,
    -- 证书分类（对应台账里的 sheet，如 国籍证书 / 安全管理证书）
    category      TEXT,
    cert_name     TEXT    NOT NULL,          -- 证书名称
    cert_no       TEXT,                      -- 证书编号
    authority     TEXT,                      -- 签发机构
    issue_date    TEXT,                      -- 签发日期 YYYY-MM-DD
    expire_date   TEXT,                      -- 有效期 YYYY-MM-DD，空 = 长期有效
    survey_type   TEXT,                      -- 检验种类：换证 / 年度 / 中间
    survey_date   TEXT,                      -- 中间/年度签注日期
    dept          TEXT,                      -- 负责部门
    status        TEXT    DEFAULT '正常',    -- 正常 / 办理中 / 已换证
    remark        TEXT,
        -- 营运证航线简称（省际/省内/港澳/台海…），非营运证为空
    route         TEXT,
    -- 光船租赁登记证明书：出租人 / 承租人
    lessor        TEXT,
    lessee        TEXT,
    -- 各证书专属字段（JSON）：如配员船员数、CSR签发主管机关、备案载重吨等
    extra_json    TEXT,
    -- 数据质量标记：日期解析失败等
    need_check    INTEGER DEFAULT 0,
    created_at    TEXT    DEFAULT (datetime('now','localtime')),
    updated_at    TEXT    DEFAULT (datetime('now','localtime'))
);

CREATE INDEX IF NOT EXISTS idx_cert_ship     ON cert(ship_id);
CREATE INDEX IF NOT EXISTS idx_cert_expire   ON cert(expire_date);
CREATE INDEX IF NOT EXISTS idx_cert_category ON cert(category);

-- 证书附件：一条证书记录可挂多个 PDF 文件
CREATE TABLE IF NOT EXISTS cert_file (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    cert_id     INTEGER NOT NULL REFERENCES cert(id) ON DELETE CASCADE,
    file_name   TEXT    NOT NULL,            -- 原始文件名（展示用）
    stored_path TEXT    NOT NULL,            -- 归档后的实际路径
    expire_date TEXT,                        -- 该附件自身的有效期（如船检证书的两个 PDF 各自日期）
    created_at  TEXT    DEFAULT (datetime('now','localtime'))
);

CREATE INDEX IF NOT EXISTS idx_cert_file_cert ON cert_file(cert_id);

-- 元数据：记录导入时间等
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


def connect() -> sqlite3.Connection:
    """建立数据库连接。"""
    ensure_dirs()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    """with 语句管理连接，自动提交/回滚。"""
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """建表（幂等）。"""
    with get_conn() as conn:
        conn.executescript(SCHEMA)
        # 兼容老库：补 cert.route 列（营运证航线）
        cols = {r[1] for r in conn.execute("PRAGMA table_info(cert)")}
        if "route" not in cols:
            conn.execute("ALTER TABLE cert ADD COLUMN route TEXT")
        if "lessor" not in cols:
            conn.execute("ALTER TABLE cert ADD COLUMN lessor TEXT")
        if "lessee" not in cols:
            conn.execute("ALTER TABLE cert ADD COLUMN lessee TEXT")
        if "extra_json" not in cols:
            conn.execute("ALTER TABLE cert ADD COLUMN extra_json TEXT")

        # 兼容老库：ship 表补「所有权证书共性字段」9 列
        ship_cols = {r[1] for r in conn.execute("PRAGMA table_info(ship)")}
        ship_new_cols = {
            "nav_area": "TEXT",            # 航区
            "port_of_registry": "TEXT",    # 船籍港
            "home_port": "TEXT",           # 原船籍港
            "hull_material": "TEXT",       # 船体材料
            "built_place": "TEXT",         # 造船地点及造船厂
            "main_engine": "TEXT",         # 主机种类
            "engine_count": "INTEGER",     # 主机数目
            "co_ownership": "TEXT",        # 船舶共有情况
            "acquire_owner_date": "TEXT",  # 取得所有权日期
                }
        for col, typ in ship_new_cols.items():
            if col not in ship_cols:
                conn.execute(f"ALTER TABLE ship ADD COLUMN {col} {typ}")

        # 兼容老库：cert_file 表补 expire_date 列（附件自身有效期）
        file_cols = {r[1] for r in conn.execute("PRAGMA table_info(cert_file)")}
        if "expire_date" not in file_cols:
            conn.execute("ALTER TABLE cert_file ADD COLUMN expire_date TEXT")


def get_meta(key: str, default: str | None = None) -> str | None:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default


def set_meta(key: str, value: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
