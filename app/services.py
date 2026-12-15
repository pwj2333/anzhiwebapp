# -*- coding: utf-8 -*-
"""业务查询：到期看板、统计。

所有"剩余天数"都在这里统一计算，保证界面和数据一致。
"""
from __future__ import annotations

import datetime as _dt
import json
from dataclasses import dataclass, field
from typing import Optional

from .config import FLEET, RED_DAYS, YELLOW_DAYS
from .db import get_conn
from .utils import parse_date

# 状态颜色
LEVEL_EXPIRED = "expired"   # 已过期
LEVEL_RED = "red"           # 30 天内到期
LEVEL_YELLOW = "yellow"     # 31-90 天
LEVEL_GREEN = "green"       # > 90 天
LEVEL_NONE = "none"         # 长期有效 / 无有效期


@dataclass
class CertRow:
    id: int
    ship_id: Optional[int]
    ship_name: str
    category: str
    cert_name: str
    cert_no: str
    authority: str
    issue_date: Optional[_dt.date]
    expire_date: Optional[_dt.date]
    survey_type: str
    survey_date: Optional[_dt.date]
    dept: str
    status: str
    remark: str
    need_check: int
    days_left: Optional[int]
    route: str = ""           # 营运证航线简称（省际/省内/港澳/台海…）
    lessor: str = ""          # 光船租赁：出租人
    lessee: str = ""          # 光船租赁：承租人
    extra: dict = field(default_factory=dict)  # 专属字段(extra_json)

    @property
    def level(self) -> str:
        if self.expire_date is None:
            return LEVEL_NONE
        d = self.days_left
        if d is None:
            return LEVEL_NONE
        if d < 0:
            return LEVEL_EXPIRED
        if d <= RED_DAYS:
            return LEVEL_RED
        if d <= YELLOW_DAYS:
            return LEVEL_YELLOW
        return LEVEL_GREEN


def _load_extra(row) -> dict:
    try:
        raw = row["extra_json"] if "extra_json" in row.keys() else ""
    except Exception:
        raw = ""
    if not raw:
        return {}
    try:
        d = json.loads(raw)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _row_to_cert(row, today: _dt.date) -> CertRow:
    expire = parse_date(row["expire_date"])
    days = (expire - today).days if expire else None
    return CertRow(
        id=row["id"],
        ship_id=row["ship_id"],
        ship_name=row["ship_name"] or "",
        category=row["category"] or "",
        cert_name=row["cert_name"] or "",
        cert_no=row["cert_no"] or "",
        authority=row["authority"] or "",
        issue_date=parse_date(row["issue_date"]),
        expire_date=expire,
        survey_type=row["survey_type"] or "",
        survey_date=parse_date(row["survey_date"]),
        dept=row["dept"] or "",
        status=row["status"] or "正常",
        remark=row["remark"] or "",
        need_check=row["need_check"] or 0,
        days_left=days,
        route=((row["route"] if "route" in row.keys() else "") or ""),
        lessor=((row["lessor"] if "lessor" in row.keys() else "") or ""),
        lessee=((row["lessee"] if "lessee" in row.keys() else "") or ""),
        extra=_load_extra(row),
    )


def _base_query() -> str:
    return """
        SELECT c.id, c.ship_id, s.name AS ship_name, c.category, c.cert_name,
               c.cert_no, c.authority, c.issue_date, c.expire_date,
               c.survey_type, c.survey_date, c.dept, c.status, c.remark,
               c.need_check, c.route, c.lessor, c.lessee, c.extra_json
        FROM cert c
        LEFT JOIN ship s ON s.id = c.ship_id
    """


def list_certs(
    ship_name: str | None = None,
    category: str | None = None,
    keyword: str | None = None,
    only_active_ships: bool = True,
) -> list[CertRow]:
    """查询证书列表。"""
    today = _dt.date.today()
    sql = _base_query() + " WHERE 1=1"
    args: list = []

    if only_active_ships:
        # 排除已退出的船，但公司证书（ship_id 为空）保留
        sql += " AND (c.ship_id IS NULL OR s.status = '在营')"
    if ship_name:
        sql += " AND s.name = ?"
        args.append(ship_name)
    if category:
        sql += " AND c.category = ?"
        args.append(category)
    if keyword:
        sql += " AND (c.cert_name LIKE ? OR c.cert_no LIKE ? OR s.name LIKE ?)"
        kw = "%" + keyword + "%"
        args += [kw, kw, kw]

    sql += " ORDER BY c.expire_date IS NULL, c.expire_date ASC, s.name ASC"

    with get_conn() as conn:
        rows = conn.execute(sql, args).fetchall()
    return [_row_to_cert(r, today) for r in rows]


def expiring_certs(level: str | None = None, include_no_date: bool = False) -> list[CertRow]:
    """到期看板数据：只返回已过期和临期的。"""
    today = _dt.date.today()
    sql = _base_query() + """
        WHERE (c.ship_id IS NULL OR s.status = '在营')
        AND c.expire_date IS NOT NULL AND c.expire_date <> ''
        ORDER BY c.expire_date ASC
    """
    with get_conn() as conn:
        rows = conn.execute(sql).fetchall()

    result = []
    for r in rows:
        cr = _row_to_cert(r, today)
        if cr.level in (LEVEL_EXPIRED, LEVEL_RED, LEVEL_YELLOW):
            if level and cr.level != level:
                continue
            result.append(cr)
    return result


def dashboard_stats() -> dict:
    """首页统计数字。"""
    today = _dt.date.today()
    sql = _base_query() + """
        WHERE (c.ship_id IS NULL OR s.status = '在营')
    """
    with get_conn() as conn:
        rows = conn.execute(sql).fetchall()
        ship_total = conn.execute(
            "SELECT COUNT(*) AS n FROM ship WHERE status = '在营'"
        ).fetchone()["n"]
        retired = conn.execute(
            "SELECT COUNT(*) AS n FROM ship WHERE status <> '在营'"
        ).fetchone()["n"]

    counters = {
        LEVEL_EXPIRED: 0, LEVEL_RED: 0, LEVEL_YELLOW: 0,
        LEVEL_GREEN: 0, LEVEL_NONE: 0,
    }
    need_check = 0
    for r in rows:
        cr = _row_to_cert(r, today)
        counters[cr.level] += 1
        if cr.need_check:
            need_check += 1

    return {
        "total_certs": len(rows),
        "ships": ship_total,
        "retired_ships": retired,
        "expired": counters[LEVEL_EXPIRED],
        "red": counters[LEVEL_RED],
        "yellow": counters[LEVEL_YELLOW],
        "green": counters[LEVEL_GREEN],
        "no_expire": counters[LEVEL_NONE],
        "need_check": need_check,
    }


def list_ships() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM ship ORDER BY status = '在营' DESC, name"
        ).fetchall()
    return [dict(r) for r in rows]


def list_categories() -> list[str]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT DISTINCT category FROM cert WHERE category IS NOT NULL "
            "AND category <> '' ORDER BY category"
        ).fetchall()
    return [r["category"] for r in rows]


def add_cert(ship_id: int, **fields) -> int:
    """新增一条证书记录，返回新 id。

    必填：cert_name（证书名称）。
    允许的字段与 update_cert 一致，另加 ship_id。
    """
    allowed = {
        "ship_id", "cert_name", "cert_no", "authority", "issue_date",
        "expire_date", "survey_type", "survey_date", "dept", "status", "extra_json",
        "remark", "category", "route", "lessor", "lessee",
    }
    data = {"ship_id": ship_id}
    for k, v in fields.items():
        if k in allowed:
            data[k] = v

    if not data.get("cert_name"):
        raise ValueError("证书名称不能为空")

    cols = list(data.keys())
    placeholders = ", ".join("?" for _ in cols)
    sql = "INSERT INTO cert(%s) VALUES(%s)" % (
        ", ".join(cols), placeholders)
    with get_conn() as conn:
        cur = conn.execute(sql, [data[c] for c in cols])
        return int(cur.lastrowid)


def update_cert(cert_id: int, **fields) -> None:
    """更新证书字段（界面上编辑后保存）。"""
    allowed = {
        "cert_name", "cert_no", "authority", "issue_date", "expire_date",
        "survey_type", "survey_date", "dept", "status", "extra_json", "remark", "category",
        "route", "lessor", "lessee",
    }
    sets, vals = [], []
    for k, v in fields.items():
        if k in allowed:
            sets.append("%s = ?" % k)
            vals.append(v)
    if not sets:
        return
        sets.append("updated_at = datetime('now','localtime')")
    vals.append(cert_id)
    with get_conn() as conn:
        conn.execute("UPDATE cert SET %s WHERE id = ?" % ", ".join(sets), vals)
        conn.execute("UPDATE cert SET need_check = 0 WHERE id = ?", (cert_id,))


def delete_cert(cert_id: int) -> int:
    """删除一条证书记录，返回受影响行数。"""
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM cert WHERE id = ?", (cert_id,))
        return cur.rowcount


# ---------------------------------------------------------------- 证书附件

def add_cert_file(cert_id: int, file_name: str, stored_path: str,
                  expire_date: str = "") -> int:
    """给某条证书挂一个附件。同一 cert 下同一 stored_path 不重复。

    expire_date：该附件自身的有效期（船检证书的两个 PDF 各自不同）。
    """
    with get_conn() as conn:
        exist = conn.execute(
            "SELECT id FROM cert_file WHERE cert_id = ? AND stored_path = ?",
            (cert_id, stored_path),
        ).fetchone()
        if exist:
            # 已存在则补/更新日期（不覆盖成空）
            if expire_date:
                conn.execute(
                    "UPDATE cert_file SET expire_date = ? WHERE id = ?",
                    (expire_date, int(exist["id"])),
                )
            return int(exist["id"])
        cur = conn.execute(
            "INSERT INTO cert_file(cert_id, file_name, stored_path, expire_date) "
            "VALUES(?, ?, ?, ?)",
            (cert_id, file_name, stored_path, expire_date or ""),
        )
        return int(cur.lastrowid)


def cert_files(cert_id: int) -> list[dict]:
    """某条证书的全部附件（含各自有效期）。"""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, cert_id, file_name, stored_path, expire_date, created_at "
            "FROM cert_file WHERE cert_id = ? ORDER BY id",
            (cert_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def cert_file_counts(cert_ids: list[int]) -> dict[int, int]:
    """批量取多条证书的附件数量 {cert_id: n}。"""
    if not cert_ids:
        return {}
    marks = ",".join("?" for _ in cert_ids)
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT cert_id, COUNT(*) AS n FROM cert_file "
            "WHERE cert_id IN (%s) GROUP BY cert_id" % marks,
            list(cert_ids),
        ).fetchall()
    return {r["cert_id"]: r["n"] for r in rows}


def delete_cert_file(file_id: int) -> int:
    """删除一个附件记录（不删磁盘文件），返回受影响行数。"""
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM cert_file WHERE id = ?", (file_id,))
        return cur.rowcount



# ---------------------------------------------------------------- 编辑操作

def update_ship_status(ship_id: int, status: str) -> None:
    """修改船舶状态：在营 / 已退出。"""
    with get_conn() as conn:
        conn.execute(
            "UPDATE ship SET status = ?, updated_at = datetime('now','localtime') "
            "WHERE id = ?",
            (status, ship_id),
        )


def update_ship(ship_id: int, **fields) -> None:
    """更新船舶字段。"""
    allowed = {
        "name", "former_names", "ship_type", "length_oa", "breadth", "depth",
        "gross_tonnage", "net_tonnage", "deadweight", "total_power",
        "built_date", "imo_no", "mmsi", "call_sign", "owner_name",
        "owner_address", "capacity_type", "trade_area", "status", "remark",
        "reg_no", "reg_no_first", "ship_id_no", "class_cert_no", "survey_reg_no",
    }
    sets, vals = [], []
    for k, v in fields.items():
        if k in allowed:
            sets.append("%s = ?" % k)
            vals.append(v)
    if not sets:
        return
    sets.append("updated_at = datetime('now','localtime')")
    vals.append(ship_id)
    with get_conn() as conn:
        conn.execute("UPDATE ship SET %s WHERE id = ?" % ", ".join(sets), vals)


def get_ship_by_name(name):
    """按船名取船舶信息。"""
    if not name:
        return None
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM ship WHERE name = ?", (name,)).fetchone()
    return dict(row) if row else None


def get_ship(ship_id: int) -> dict | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM ship WHERE id = ?", (ship_id,)).fetchone()
    return dict(row) if row else None


def get_cert(cert_id: int) -> CertRow | None:
    today = _dt.date.today()
    with get_conn() as conn:
        row = conn.execute(_base_query() + " WHERE c.id = ?", (cert_id,)).fetchone()
    return _row_to_cert(row, today) if row else None


def certs_by_ship(ship_id: int) -> list[CertRow]:
    """某艘船的全部证书（船舶档案页用）。"""
    today = _dt.date.today()
    with get_conn() as conn:
        rows = conn.execute(
            _base_query() + " WHERE c.ship_id = ? "
            "ORDER BY c.expire_date IS NULL, c.expire_date ASC",
            (ship_id,),
        ).fetchall()
    return [_row_to_cert(r, today) for r in rows]


def ships_without_info() -> list[dict]:
    """信息不全的船：没有 IMO 号，说明主数据里没有它。"""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM ship WHERE (imo_no IS NULL OR imo_no = '') "
            "ORDER BY name"
        ).fetchall()
    return [dict(r) for r in rows if r["name"] not in FLEET.get("skip_missing_imo", [])]


# ---------------------------------------------------------------- 船舶搜索

def search_ships(keyword: str) -> list[dict]:
    """按船名/曾用名/别名/IMO/呼号/登记号搜索船舶。

    空关键字返回全部船舶。
    """
    kw = (keyword or "").strip()
    with get_conn() as conn:
        if not kw:
            rows = conn.execute(
                "SELECT * FROM ship ORDER BY status = '在营' DESC, name"
            ).fetchall()
            return [dict(r) for r in rows]

        like = "%" + kw + "%"
        rows = conn.execute(
            """
            SELECT DISTINCT s.*
            FROM ship s
            LEFT JOIN ship_alias a ON a.ship_id = s.id
            WHERE s.name LIKE ?
               OR s.former_names LIKE ?
               OR s.imo_no LIKE ?
               OR s.call_sign LIKE ?
               OR s.reg_no LIKE ?
               OR s.ship_id_no LIKE ?
               OR a.alias LIKE ?
            ORDER BY s.status = '在营' DESC, s.name
            """,
            (like, like, like, like, like, like, like),
        ).fetchall()
    return [dict(r) for r in rows]


def ship_cert_summary(ship_id: int) -> dict:
    """某船证书概况：总数、各状态数量、最近到期的一张。"""
    today = _dt.date.today()
    with get_conn() as conn:
        rows = conn.execute(
            _base_query() + " WHERE c.ship_id = ?", (ship_id,)
        ).fetchall()

    certs = [_row_to_cert(r, today) for r in rows]
    counts = {
        LEVEL_EXPIRED: 0, LEVEL_RED: 0, LEVEL_YELLOW: 0,
        LEVEL_GREEN: 0, LEVEL_NONE: 0,
    }
    for c in certs:
        counts[c.level] += 1

    # 最近要到期的一张（排除长期有效）
    dated = [c for c in certs if c.expire_date is not None]
    nearest = min(dated, key=lambda c: c.days_left) if dated else None

    result = {
        "total": len(certs),
        "expired": counts[LEVEL_EXPIRED],
        "red": counts[LEVEL_RED],
        "yellow": counts[LEVEL_YELLOW],
        "green": counts[LEVEL_GREEN],
        "no_expire": counts[LEVEL_NONE],
        "cert_names": [c.cert_name for c in certs],
        "nearest": nearest,
        "certs": certs,
    }
    # 同时提供以 level 常量为键的别名，界面直接 summary[LEVEL_*] 即可
    result.update(counts)
    return result
