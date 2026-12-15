# -*- coding: utf-8 -*-
"""通用工具：日期解析、Excel 序列号转换等。

日期解析是本项目最容易出错的地方，原始台账里混着：
  - Excel 序列号浮点数：45875.0
  - 标准日期串：2022/6/1
  - 只有两位的残值：23（示例船02 委托管理，明显是脏数据）
  - 文本标记：NA、无、/
原则：能解析就解析，不能解析返回 None 并标记待核对，绝不猜测。
"""
from __future__ import annotations

import datetime as _dt
import re
from typing import Optional

# Excel 序列号基准：1900 日期系统（含 1900-02-29 的历史 bug，用 1899-12-30 修正）
_EXCEL_EPOCH = _dt.date(1899, 12, 30)

# 明显不是日期的占位值
_NULL_TOKENS = {
    "", "na", "n/a", "无", "/", "-", "—", "长期", "长期有效", "null", "none",
}


def excel_serial_to_date(value: float) -> Optional[_dt.date]:
    """Excel 序列号转日期。"""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    # 合理区间：1970-01-01 ~ 2100-01-01
    if not (25569 <= n <= 73051):
        return None
    try:
        return _EXCEL_EPOCH + _dt.timedelta(days=n)
    except (OverflowError, ValueError):
        return None


def parse_date(value) -> Optional[_dt.date]:
    """把各种形态的日期值解析成 date；无法解析返回 None。

    支持：
      - None / 空串                -> None
      - datetime / date            -> 直接取
      - int / float（Excel 序列号） -> 转换
      - "2026/6/1", "2026-06-01", "2026.6.1", "2026年6月1日"
      - "20260601"
    """
    if value is None:
        return None

    # datetime / date
    if isinstance(value, _dt.datetime):
        return value.date()
    if isinstance(value, _dt.date):
        return value

    # 数值型：Excel 序列号
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return excel_serial_to_date(float(value))

    # 字符串
    s = str(value).strip()
    if s.lower() in _NULL_TOKENS:
        return None

    # 去掉时间部分
    s = s.split(" ")[0].strip()

    # 纯数字：可能是 Excel 序列号，也可能是 8 位年月日
    if re.fullmatch(r"\d+\.0+", s):
        return excel_serial_to_date(float(s))
    if re.fullmatch(r"\d{8}", s):
        try:
            return _dt.date(int(s[:4]), int(s[4:6]), int(s[6:8]))
        except ValueError:
            return None
    if re.fullmatch(r"\d+(\.\d+)?", s):
        f = float(s)
        # 5 位数（如 45875）按 Excel 序列号处理；2 位数（如 23）视为脏数据
        if 25569 <= f <= 73051:
            return excel_serial_to_date(f)
        return None

    # 分隔符形式：/ - . 年/月/日
    m = re.fullmatch(
        r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?",
        s,
    )
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return _dt.date(y, mo, d)
        except ValueError:
            return None

    # 两位年份：26/6/1
    m = re.fullmatch(r"(\d{1,2})\s*[-/.]\s*(\d{1,2})\s*[-/.]\s*(\d{2}|\d{4})", s)
    if m:
        a, b, c = int(m.group(1)), int(m.group(2)), int(m.group(3))
        year = c + 2000 if c < 100 else c
        # 判断哪部分是年：若 a > 12 则 a 是年
        if a > 12:
            y, mo, d = year, b, a
        else:
            y, mo, d = year, a, b
        try:
            return _dt.date(y, mo, d)
        except ValueError:
            return None

    return None


def to_iso(value) -> Optional[str]:
    """转成 YYYY-MM-DD 字符串，失败返回 None。"""
    d = parse_date(value)
    return d.isoformat() if d else None


def days_left(expire: Optional[_dt.date], today: Optional[_dt.date] = None) -> Optional[int]:
    """距离到期还有多少天。有效期为空（长期有效）返回 None。"""
    if expire is None:
        return None
    today = today or _dt.date.today()
    return (expire - today).days


def clean_text(value) -> str:
    """清洗文本字段：去空白、去换行、处理 nan。"""
    if value is None:
        return ""
    s = str(value)
    if s.lower() in ("nan", "none", "nat"):
        return ""
    return s.replace("\r", " ").replace("\n", " ").strip()


def to_number(value) -> Optional[float]:
    """转数字，失败返回 None。"""
    if value is None or value == "":
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f
