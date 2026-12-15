# -*- coding: utf-8 -*-
"""数据导入：从现有 Excel 台账导入船舶主数据与证书记录。

两个数据源：
  1. suna-船舶信息汇总.xlsx
       - 基本信息    -> ship 表
       - 船检证书    -> cert 表（入级证书）
       - 所有权证书  -> ship 表补充（登记号/识别号）
  2. 7.公司及船舶证书清单和船舶数据清单-证书日期更新*.xls
       - 公司证书清单   -> cert（船名为空）
       - 证书清单（台账）-> cert（主台账）
       - 1~10 分类表     -> cert（按分类细化）

设计：导入是幂等的。按 (ship, category, cert_name) 匹配，存在则更新日期字段，
保留人工填写的 remark / status。
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Iterable, Optional

import xlrd
import openpyxl

from .config import EXCLUDED_SHIPS, FLEET
from .db import get_conn
from .utils import clean_text, parse_date, to_iso, to_number

log = logging.getLogger(__name__)

# 台账 sheet 名 -> 标准分类名
CERT_SHEET_MAP = {
    "1.所有权证书": "所有权证书",
    "2.国籍证书": "国籍证书",
    "3.船舶最低安全配员证书": "最低配员证书",
    "4.入级和船检证书": "入级和船检证书",
    "5.安全管理证书": "安全管理证书",
    "6.营运证": "营运证",
    "7.电台执照": "电台执照",
    "8.光租登记证书": "光租登记证书",
    "9.国际船舶证书": "国际船舶证书",
    "10.委托管理": "委托管理协议",
}

# 船名别名：台账里的写法 -> 标准船名
SHIP_ALIASES = FLEET.get("aliases", {})

# 这些船已退出船队，导入后置为"已退出"。
# 注意：真正停用的船已放进 config.EXCLUDED_SHIPS，连导入都不导入。
KNOWN_RETIRED: set[str] = set()


# 这些"船名"不是船：公司级占位、表头残字等，遇到一律跳过
NOT_A_SHIP = {
    "公司", "公司证书", "岸基", "船舶", "序号", "证书名称", "备注",
    *FLEET.get("non_ships", []),
}


def normalize_ship_name(raw) -> str:
    """规范化船名：去空格、查别名表、排除非船名和已停用船舶。"""
    s = clean_text(raw)
    if not s:
        return ""
    key = s.upper().replace(" ", "")
    for alias, std in SHIP_ALIASES.items():
        if alias.upper().replace(" ", "") == key:
            s = std
            break
    if s in NOT_A_SHIP:
        return ""
    # 已停用（删除）的船：原始 Excel 里还有，但不再导入
    if s in EXCLUDED_SHIPS:
        return ""
    return s


# ---------------------------------------------------------------- 船舶主数据

def _upsert_ship(conn, data: dict) -> Optional[int]:
    """按船名插入或更新船舶，返回 ship_id。"""
    name = data.get("name")
    if not name:
        return None
    row = conn.execute("SELECT id FROM ship WHERE name = ?", (name,)).fetchone()
    if row:
        ship_id = row["id"]
        # 只更新非空字段，避免用空值覆盖已有数据
        sets, vals = [], []
        for k, v in data.items():
            if k == "name":
                continue
            if v not in (None, ""):
                sets.append("%s = ?" % k)
                vals.append(v)
        if sets:
            sets.append("updated_at = datetime('now','localtime')")
            vals.append(ship_id)
            conn.execute("UPDATE ship SET %s WHERE id = ?" % ", ".join(sets), vals)
        return ship_id

    cols = [k for k in data if k != "name"]
    sql = "INSERT INTO ship(name%s) VALUES(?%s)" % (
        "".join(", " + c for c in cols),
        "".join(", ?" for _ in cols),
    )
    cur = conn.execute(sql, [name] + [data[c] for c in cols])
    return cur.lastrowid


def _add_alias(conn, ship_id: int, alias: str) -> None:
    alias = clean_text(alias)
    if not ship_id or not alias or len(alias) < 2 or alias == "/":
        return
    conn.execute(
        "INSERT OR IGNORE INTO ship_alias(ship_id, alias) VALUES(?, ?)",
        (ship_id, alias),
    )


def import_ship_info(xlsx_path: str | Path) -> dict:
    """导入 suna-船舶信息汇总.xlsx 的基本信息与所有权证书。"""
    wb = openpyxl.load_workbook(xlsx_path, data_only=True)
    stats = {"ships": 0, "aliases": 0, "skipped": 0}

    with get_conn() as conn:
        # ---- 基本信息
        if "基本信息" in wb.sheetnames:
            ws = wb["基本信息"]
            rows = list(ws.iter_rows(values_only=True))
            if not rows:
                return stats
            # 第 1 行是表头
            header = [clean_text(h) for h in rows[0]]
            idx = {h: i for i, h in enumerate(header)}

            def col(row, name):
                i = idx.get(name)
                if i is None or i >= len(row):
                    return None
                return row[i]

            for row in rows[1:]:
                name = normalize_ship_name(col(row, "船名"))
                if not name or name == "船名":
                    stats["skipped"] += 1
                    continue

                data = {
                    "name": name,
                    "former_names": clean_text(col(row, "曾用名")),
                    "ship_type": clean_text(col(row, "船舶种类")),
                    "length_oa": to_number(col(row, "总长")),
                    "breadth": to_number(col(row, "型宽")),
                    "depth": to_number(col(row, "型长")),
                    "gross_tonnage": to_number(col(row, "总吨")),
                    "net_tonnage": to_number(col(row, "净吨")),
                    "deadweight": to_number(col(row, "载重吨")),
                    "total_power": to_number(col(row, "总功率")),
                    "built_date": to_iso(col(row, "建成日期")),
                    "imo_no": clean_text(col(row, "IMO编号")),
                    "mmsi": clean_text(col(row, "九位码")),
                    "call_sign": clean_text(col(row, "呼号")),
                    "owner_name": clean_text(col(row, "所有权人")),
                    "owner_address": clean_text(col(row, "所有权人地址")),
                    "capacity_type": clean_text(col(row, "获得运力的方式")),
                    "trade_area": clean_text(col(row, "船舶运输证情况")),
                    "remark": clean_text(col(row, "备注")),
                    "status": "已退出" if name in KNOWN_RETIRED else "在营",
                }
                ship_id = _upsert_ship(conn, data)
                if ship_id:
                    stats["ships"] += 1
                    # 曾用名登记为别名，便于台账里用旧名匹配
                    for old in re.split(r"[/、,，]", data["former_names"]):
                        _add_alias(conn, ship_id, old)
                    stats["aliases"] += 1

        # ---- 所有权证书：补充登记号码、船舶识别号
        if "所有权证书" in wb.sheetnames:
            ws = wb["所有权证书"]
            rows = list(ws.iter_rows(values_only=True))
            if rows:
                header = [clean_text(h) for h in rows[0]]
                idx = {h: i for i, h in enumerate(header)}
                for row in rows[1:]:
                    def c(n):
                        i = idx.get(n)
                        return row[i] if i is not None and i < len(row) else None

                    name = normalize_ship_name(c("船名"))
                    if not name:
                        continue
                    row_ship = conn.execute(
                        "SELECT id, remark FROM ship WHERE name = ?", (name,)
                    ).fetchone()
                    if not row_ship:
                        continue
                    sets, vals = [], []
                    if c("登记号码"):
                        sets.append("reg_no = ?")
                        vals.append(clean_text(c("登记号码")))
                    if c("初次登记号码"):
                        sets.append("reg_no_first = ?")
                        vals.append(clean_text(c("初次登记号码")))
                    if c("船舶识别号"):
                        sets.append("ship_id_no = ?")
                        vals.append(clean_text(c("船舶识别号")))
                    if sets:
                        sets.append("updated_at = datetime('now','localtime')")
                        vals.append(row_ship["id"])
                        conn.execute(
                            "UPDATE ship SET %s WHERE id = ?" % ", ".join(sets), vals
                        )

        # ---- 船检证书：入级证书编号
        if "船检证书" in wb.sheetnames:
            ws = wb["船检证书"]
            rows = list(ws.iter_rows(values_only=True))
            if rows:
                header = [clean_text(h) for h in rows[0]]
                idx = {h: i for i, h in enumerate(header)}
                for row in rows[1:]:
                    def c(n):
                        i = idx.get(n)
                        return row[i] if i is not None and i < len(row) else None

                    name = normalize_ship_name(c("船名"))
                    if not name:
                        continue

                    # 先把入级证书编号 / 船检登记号 / 呼号 写进 ship 主表
                    ship_row = conn.execute(
                        "SELECT id FROM ship WHERE name = ?", (name,)
                    ).fetchone()
                    if ship_row:
                        sets, vals = [], []
                        if c("入级证书编号"):
                            sets.append("class_cert_no = ?")
                            vals.append(clean_text(c("入级证书编号")))
                        if c("船检证书登记号"):
                            sets.append("survey_reg_no = ?")
                            vals.append(clean_text(c("船检证书登记号")))
                        call_sign = clean_text(c("船舶呼号"))
                        if call_sign and call_sign != "/":
                            sets.append("call_sign = ?")
                            vals.append(call_sign)
                        if sets:
                            sets.append("updated_at = datetime('now','localtime')")
                            vals.append(ship_row["id"])
                            conn.execute(
                                "UPDATE ship SET %s WHERE id = ?" % ", ".join(sets), vals
                            )

                    _upsert_cert(conn, {
                        "ship_name": name,
                        "category": "入级和船检证书",
                        "cert_name": "入级证书",
                        "cert_no": clean_text(c("入级证书编号")),
                        "authority": "中国船级社",
                        "issue_date": to_iso(c("签发日期")),
                        "expire_date": to_iso(c("有效期")),
                        "remark": "",
                    })

    log.info("导入船舶信息完成: %s", stats)
    return stats


# ---------------------------------------------------------------- 证书台账

def _upsert_cert(conn, data: dict) -> Optional[int]:
    """插入或更新证书记录。

    匹配键：(ship_id, category, cert_name)。
    ship_id 为 None 时按公司证书处理（ship_id IS NULL）。
    """
    ship_name = data.pop("ship_name", None)
    ship_id = None
    if ship_name:
        row = conn.execute("SELECT id FROM ship WHERE name = ?", (ship_name,)).fetchone()
        if row:
            ship_id = row["id"]
        else:
            # 台账里有、但主数据没有的船：自动建档，状态标记待确认
            ship_id = _upsert_ship(conn, {
                "name": ship_name,
                "status": "已退出" if ship_name in KNOWN_RETIRED else "在营",
                "remark": "由证书台账自动建档，请补充船舶信息",
            })

    category = clean_text(data.get("category"))
    cert_name = clean_text(data.get("cert_name"))
    if not cert_name:
        return None

    if ship_id is None:
        cond = "ship_id IS NULL AND category IS ? AND cert_name = ?"
        args = (category, cert_name)
    else:
        cond = "ship_id = ? AND category IS ? AND cert_name = ?"
        args = (ship_id, category, cert_name)

    row = conn.execute("SELECT id FROM cert WHERE " + cond, args).fetchone()

    need_check = 0
    # 原始值有内容但解析失败 -> 标记待核对
    if data.get("_raw_issue") not in (None, "") and not data.get("issue_date"):
        need_check = 1
    if data.get("_raw_expire") not in (None, "", "NA") and not data.get("expire_date"):
        need_check = 1
    data.pop("_raw_issue", None)
    data.pop("_raw_expire", None)

    fields = {
        "cert_no": clean_text(data.get("cert_no")),
        "authority": clean_text(data.get("authority")),
        "issue_date": data.get("issue_date"),
        "expire_date": data.get("expire_date"),
        "survey_type": clean_text(data.get("survey_type")),
        "survey_date": data.get("survey_date"),
        "dept": clean_text(data.get("dept")),
        "remark": clean_text(data.get("remark")),
        "need_check": need_check,
    }

    if row:
        cert_id = row["id"]
        sets, vals = [], []
        for k, v in fields.items():
            if k == "remark":
                continue  # 保留人工备注
            if v not in (None, ""):
                sets.append("%s = ?" % k)
                vals.append(v)
        sets.append("updated_at = datetime('now','localtime')")
        vals.append(cert_id)
        conn.execute("UPDATE cert SET %s WHERE id = ?" % ", ".join(sets), vals)
        return cert_id

    cur = conn.execute(
        "INSERT INTO cert(ship_id, category, cert_name, cert_no, authority, "
        "issue_date, expire_date, survey_type, survey_date, dept, remark, need_check) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (ship_id, category, cert_name, fields["cert_no"], fields["authority"],
         fields["issue_date"], fields["expire_date"], fields["survey_type"],
         fields["survey_date"], fields["dept"], fields["remark"], need_check),
    )
    return cur.lastrowid


def _find_header_row(sh) -> Optional[int]:
    """在 sheet 里找表头行（含 Authority / Issue date 的那一行）。"""
    for r in range(sh.nrows):
        row_text = " ".join(str(sh.cell_value(r, c)) for c in range(sh.ncols))
        # 10.委托管理 这张表没有 Authority 列，用 Issue date 兜底识别
        if ("Authority" in row_text or "签发机构" in row_text
                or "Issue date" in row_text):
            return r
    return None


def _col_index(sh, header_row: int) -> dict:
    """根据表头行建立 列名 -> 列号 映射。"""
    idx = {}
    for c in range(sh.ncols):
        v = clean_text(sh.cell_value(header_row, c))
        if not v:
            continue
        low = v.lower()
        if "authority" in low or "签发机构" in v:
            idx.setdefault("authority", c)
        elif "issue date" in low or "签发日期" in v or "签定日期" in v:
            idx.setdefault("issue_date", c)
        elif "exp" in low or "有效期" in v:
            idx.setdefault("expire_date", c)
        elif "valid" in low or "有效期天数" in v:
            idx.setdefault("valid_days", c)
        elif "next sur" in low or "下次检验" in v:
            idx.setdefault("next_survey", c)
        elif "remark" in low or "备注" in v:
            idx.setdefault("remark", c)
        elif v in ("船舶",) or "船舶" == v:
            idx.setdefault("ship", c)
        elif "证书名称" in v or "name of cert" in low:
            idx.setdefault("cert_name", c)
        elif "编号" in v:
            idx.setdefault("cert_no", c)
        elif "部门" in v or "dept" in low:
            idx.setdefault("dept", c)
        elif "种类" in v:
            idx.setdefault("survey_type", c)
    return idx


def import_cert_ledger(xls_path: str | Path) -> dict:
    """导入证书台账 xls。"""
    book = xlrd.open_workbook(str(xls_path))
    stats = {"inserted": 0, "categories": []}

    with get_conn() as conn:
        for sheet_name in book.sheet_names():
            name = sheet_name.strip()
            if name not in CERT_SHEET_MAP:
                continue
            category = CERT_SHEET_MAP[name]
            sh = book.sheet_by_name(sheet_name)
            header_row = _find_header_row(sh)
            if header_row is None:
                log.warning("sheet %s 找不到表头，跳过", sheet_name)
                continue

            idx = _col_index(sh, header_row)
            # 表头下面通常还有一行中文/英文补充说明，数据从 header_row+2 开始
            data_start = header_row + 2

            current_ship = ""   # 处理"序号空、船舶空"的合并单元格情况
            count = 0
            for r in range(data_start, sh.nrows):
                def cell(key):
                    c = idx.get(key)
                    if c is None or c >= sh.ncols:
                        return None
                    return sh.cell_value(r, c)

                ship_raw = cell("ship")
                ship_name = normalize_ship_name(ship_raw)
                if ship_name:
                    current_ship = ship_name
                else:
                    ship_name = current_ship

                cert_name = clean_text(cell("cert_name"))

                # 分类表里没有"证书名称"列时，用分类名作为证书名
                if not cert_name:
                    # 这些分类表没有独立的"证书名称"列，整张表就代表一种证书
                    if category in ("国籍证书", "入级和船检证书", "电台执照",
                                    "光租登记证书", "所有权证书",
                                    "安全管理证书", "最低配员证书",
                                    "委托管理协议"):
                        cert_name = category
                    else:
                        continue  # 没有证书名又没有默认值，跳过

                if not ship_name and category not in ("所有权证书",):
                    # 公司级证书表
                    if sh.nrows - data_start < 3:
                        continue
                    ship_name = ""

                raw_issue = cell("issue_date")
                raw_expire = cell("expire_date")

                rec = {
                    "ship_name": ship_name,
                    "category": category,
                    "cert_name": cert_name,
                    "cert_no": clean_text(cell("cert_no")),
                    "authority": clean_text(cell("authority")),
                    "issue_date": to_iso(raw_issue),
                    "expire_date": to_iso(raw_expire),
                    "survey_type": clean_text(cell("survey_type")),
                    "survey_date": to_iso(cell("next_survey")),
                    "dept": clean_text(cell("dept")),
                    "remark": clean_text(cell("remark")),
                    "_raw_issue": raw_issue,
                    "_raw_expire": raw_expire,
                }
                if _upsert_cert(conn, rec):
                    count += 1

            stats["inserted"] += count
            stats["categories"].append("%s(%d)" % (category, count))

    log.info("导入证书台账完成: %s", stats)
    return stats


def import_company_sheet(xls_path: str | Path) -> dict:
    """导入"公司证书清单"sheet（船名为空的证书）。"""
    book = xlrd.open_workbook(str(xls_path))
    target = None
    for sn in book.sheet_names():
        if sn.strip() == "公司证书清单":
            target = sn
            break
    if target is None:
        return {"inserted": 0}

    sh = book.sheet_by_name(target)
    count = 0
    with get_conn() as conn:
        # 表头在第 1 行（0-based）
        for r in range(2, sh.nrows):
            name = clean_text(sh.cell_value(r, 1))
            if not name or name == "（证书名称）":
                continue
            rec = {
                "ship_name": "",
                "category": "公司证书",
                "cert_name": name,
                "authority": clean_text(sh.cell_value(r, 2)),
                "issue_date": to_iso(sh.cell_value(r, 3)),
                "expire_date": to_iso(sh.cell_value(r, 4)),
                "survey_type": clean_text(sh.cell_value(r, 6)),
                "remark": clean_text(sh.cell_value(r, 7)),
                "_raw_issue": sh.cell_value(r, 3),
                "_raw_expire": sh.cell_value(r, 4),
            }
            if _upsert_cert(conn, rec):
                count += 1
    log.info("导入公司证书 %d 条", count)
    return {"inserted": count}
