# -*- coding: utf-8 -*-
"""导出：把到期看板 / 全部证书导出成 Excel，方便发工作群或贴进会议纪要。"""
from __future__ import annotations

import datetime as _dt
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .services import (CertRow, LEVEL_EXPIRED, LEVEL_RED, LEVEL_YELLOW,
                       LEVEL_GREEN, LEVEL_NONE)

# 颜色（ARGB）
FILL_EXPIRED = PatternFill("solid", fgColor="FFCDD2")
FILL_RED = PatternFill("solid", fgColor="FFEBEE")
FILL_YELLOW = PatternFill("solid", fgColor="FFF8E1")
FILL_HEADER = PatternFill("solid", fgColor="37474F")

THIN = Side(style="thin", color="BDBDBD")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

HEADERS = ["状态", "剩余天数", "船名", "证书分类", "证书名称", "证书编号",
           "签发机构", "签发日期", "有效期", "负责部门", "备注"]


def _level_text(cert: CertRow) -> str:
    if cert.expire_date is None:
        return "长期"
    d = cert.days_left
    if d is None:
        return ""
    if d < 0:
        return "已过期"
    if d <= 30:
        return "紧急"
    if d <= 90:
        return "关注"
    return "正常"


# 等级 -> 排序优先级（越小越靠前）
_LEVEL_ORDER = {
    LEVEL_EXPIRED: 0,   # 已过期
    LEVEL_RED: 1,       # 紧急（30 天内）
    LEVEL_YELLOW: 2,    # 关注（90 天内）
    LEVEL_GREEN: 3,     # 正常
    LEVEL_NONE: 4,      # 长期
}


def _sorted_rows(rows: list[CertRow]) -> list[CertRow]:
    """排序规则：

      1. 先按证书状态严重度（过期 > 紧急 > 关注）把需要处理的排前面；
      2. 同一状态内、以及正常/长期证书，一律按「船名」聚集，
         让同一艘船的所有证书挨在一起；
      3. 同船内再按「证书名称」稳定排序。

    返回新列表，不修改入参。
    """
    def key(c: CertRow):
        lvl = _LEVEL_ORDER.get(c.level, 5)
        ship = (c.ship_name or "").strip()
        name = (c.cert_name or "").strip()
        return (lvl, ship, name)
    return sorted(rows, key=key)


def export_certs(rows: list[CertRow], out_path: str | Path,
                 title: str = "证书清单") -> Path:
    """把证书列表导出成 Excel。

    表头冻结、自动列宽、临期行着色。
    """
    out_path = Path(out_path)
    wb = Workbook()
    ws = wb.active
    ws.title = title[:30] or "证书清单"

    # ---- 标题行
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(HEADERS))
    tcell = ws.cell(row=1, column=1, value=title)
    tcell.font = Font(size=14, bold=True)
    tcell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 26

    # ---- 生成时间
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(HEADERS))
    sub = ws.cell(row=2, column=1,
                  value="导出时间：%s　共 %d 条" % (
                      _dt.datetime.now().strftime("%Y-%m-%d %H:%M"), len(rows)))
    sub.alignment = Alignment(horizontal="right")
    sub.font = Font(size=9, color="757575")

    # ---- 表头
    header_row = 4
    for c, h in enumerate(HEADERS, start=1):
        cell = ws.cell(row=header_row, column=c, value=h)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = FILL_HEADER
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = BORDER
    ws.row_dimensions[header_row].height = 22

    # ---- 排序：先关注/紧急/过期的证书（按严重度），其余按船名聚集
    #     这样「需要关注的」永远顶在最前，后面的证书按船舶名称分组，
    #     同一艘船的证书排在一起，便于查找。
    rows = _sorted_rows(rows)

    # ---- 数据
    for i, cert in enumerate(rows):
        r = header_row + 1 + i
        days = cert.days_left if cert.expire_date else None
        values = [
            _level_text(cert),
            days if days is not None else "长期",
            cert.ship_name or "公司",
            cert.category,
            cert.cert_name,
            cert.cert_no,
            cert.authority,
            cert.issue_date.strftime("%Y-%m-%d") if cert.issue_date else "",
            cert.expire_date.strftime("%Y-%m-%d") if cert.expire_date else "",
            cert.dept,
            cert.remark,
        ]
        for c, v in enumerate(values, start=1):
            cell = ws.cell(row=r, column=c, value=v)
            cell.border = BORDER
            cell.alignment = Alignment(
                horizontal="center" if c in (1, 2, 8, 9) else "left",
                vertical="center",
            )

        # 按等级着色
        fill = None
        if cert.level == LEVEL_EXPIRED:
            fill = FILL_EXPIRED
        elif cert.level == LEVEL_RED:
            fill = FILL_RED
        elif cert.level == LEVEL_YELLOW:
            fill = FILL_YELLOW
        if fill:
            for c in range(1, len(HEADERS) + 1):
                ws.cell(row=r, column=c).fill = fill

    # ---- 列宽
    widths = [10, 10, 14, 16, 26, 18, 16, 12, 12, 12, 30]
    for c, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(c)].width = w

    ws.freeze_panes = ws.cell(row=header_row + 1, column=1)
    ws.auto_filter.ref = "A%d:%s%d" % (
        header_row, get_column_letter(len(HEADERS)), header_row + len(rows))

    wb.save(out_path)
    return out_path


def default_export_name(prefix: str = "证书清单") -> str:
    return "%s_%s.xlsx" % (prefix, _dt.date.today().strftime("%Y%m%d"))
