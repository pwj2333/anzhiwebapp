# -*- coding: utf-8 -*-
"""船舶最低安全配员证书解析器（扫描件优先 OCR，电子版直读）。

需要提取：
  1. 机舱自动化程度      engine_automation
  2. 配员总人数          manning_total        （排除 GMDSS 通用操作员）
  3. 高级船员人数        manning_officers     （配员表前四行）
  4. 证书有效期起止      valid_from / valid_to

配员表结构（中英文版第 2 页，英文表格）：
  左列  Grade/Capacity | acc.To STCW Reg | Number of Person(s)
  右列  Grade/Capacity | acc.To STCW Reg | Number of Person(s)
  前四行（左右各两行）= 高级船员：
    Master / Chief Engineer Officer / Chief Mate / Second Engineer Officer
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

# 高级船员职务（前四行）
SENIOR_ROLES = [
    "master",
    "chief engineer",
    "chief mate",
    "second engineer",
]

# 该行不计入配员总数
EXCLUDE_ROLES = [
    "gmdss",
    "non-exclusive",
]

# 常见职务 -> 标准中文名（用于展示）
ROLE_CN = {
    "master": "船长",
    "chief engineer": "轮机长",
    "chief mate": "大副",
    "second engineer": "大管轮",
    "second officer": "二副",
    "third engineer": "二管轮",
    "third officer": "三副",
    "fourth engineer": "三管轮",
    "steersman": "舵工",
    "rating": "值班水手",
    "motorman": "值班机工",
    "engineer": "机工",
}


@dataclass
class ManningRow:
    """配员表一行。"""
    raw_label: str            # OCR 原始文字
    role: str = ""            # 归一化职务
    stcw: str = ""
    count: int = 0
    is_senior: bool = False
    excluded: bool = False


@dataclass
class ManningResult:
    """配员证书解析结果。"""
    engine_automation: str = ""
    manning_total: int = 0
    manning_officers: int = 0
    valid_from: str = ""      # YYYY-MM-DD
    valid_to: str = ""        # YYYY-MM-DD
    holders: list = field(default_factory=list)   # ManningRow
    method: str = ""          # text / ocr
    warnings: list = field(default_factory=list)

    def as_fields(self) -> dict:
        """转成平台字段（用于写入档案/证书表）。"""
        out = {}
        if self.engine_automation:
            out["engine_automation"] = self.engine_automation
        if self.manning_total:
            out["manning_total"] = str(self.manning_total)
        if self.manning_officers:
            out["manning_officers"] = str(self.manning_officers)
        if self.valid_from:
            out["valid_from"] = self.valid_from
        if self.valid_to:
            out["valid_to"] = self.valid_to
        return out


# ---------------------------------------------------------------- 解析

RE_AUTO = re.compile(
    r"机舱自动化程度\s*[:：]?\s*([^\s\d]{2,12})"
)
RE_AUTO_EN = re.compile(
    r"automation\s*of\s*engine\s*[:：]?\s*([A-Za-z0-9\-]{1,20})",
    re.IGNORECASE,
)
# 有效期：中文「自 2024 年 11 月 29 日起至 2027 年 11 月 26 日止」
RE_VALID_CN = re.compile(
    r"自\s*(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*起"
    r"\s*至\s*(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日"
)
# 有效期：英文 valid from 29/11/2024 to 26/11/2027
RE_VALID_EN = re.compile(
    r"valid\s*from\s*(\d{1,2})/(\d{1,2})/(\d{4})\s*to\s*(\d{1,2})/(\d{1,2})/(\d{4})",
    re.IGNORECASE,
)


def _ymd(y, m, d) -> str:
    return "%04d-%02d-%02d" % (int(y), int(m), int(d))


def parse_automation(text: str) -> str:
    m = RE_AUTO.search(text)
    if m:
        v = m.group(1).strip()
        if v and v not in ("与船舶检验证书一致",):
            return v
    m = RE_AUTO_EN.search(text)
    if m:
        return m.group(1).strip()
    # 兜底：常见取值
    for kw in ("非自动化", "无人值班机舱", "AUT-0", "AUT-1", "AUT-2"):
        if kw in text:
            return kw
    return ""


def parse_validity(text: str) -> tuple[str, str]:
    m = RE_VALID_CN.search(text)
    if m:
        return _ymd(m.group(1), m.group(2), m.group(3)), \
               _ymd(m.group(4), m.group(5), m.group(6))
    m = RE_VALID_EN.search(text)
    if m:
        # 日/月/年
        return _ymd(m.group(3), m.group(2), m.group(1)), \
               _ymd(m.group(6), m.group(5), m.group(4))
    return "", ""


def _normalize_role(label: str) -> str:
    low = label.lower()
    for r in ["chief engineer", "second engineer", "third engineer",
              "fourth engineer", "chief mate", "second officer",
              "third officer", "master", "steersman", "motorman",
              "engineer", "rating"]:
        if r in low:
            return r
    return ""


def parse_manning_table(rows: list[tuple[str, str, str]]) -> tuple[int, int, list[ManningRow], list[str]]:
    """解析配员表。

    rows: [(职务文字, STCW文字, 人数文字), ...]
    返回 (总人数, 高级船员人数, 明细, 警告)
    """
    warnings = []
    parsed: list[ManningRow] = []
    senior_seen = 0

    for label, stcw, cnt in rows:
        if not label.strip():
            continue
        role = _normalize_role(label)
        if not role:
            continue

        # 人数
        m = re.search(r"\d+", cnt or "")
        count = int(m.group()) if m else 0
        if count == 0:
            continue

        excluded = any(k in label.lower() for k in EXCLUDE_ROLES)
        # 高级船员：前四行（按出现顺序）
        is_senior = False
        if not excluded and senior_seen < 4:
            is_senior = True
            senior_seen += 1

        parsed.append(ManningRow(
            raw_label=label.strip(),
            role=role,
            stcw=(stcw or "").strip(),
            count=count,
            is_senior=is_senior,
            excluded=excluded,
        ))

    total = sum(r.count for r in parsed if not r.excluded)
    officers = sum(r.count for r in parsed if r.is_senior and not r.excluded)

    if not parsed:
        warnings.append("未识别出配员表内容")
    return total, officers, parsed, warnings


def parse(text: str, rows: list[tuple[str, str, str]] | None = None,
          method: str = "text") -> ManningResult:
    """总入口。text 为全文，rows 为配员表逐行数据（可选）。"""
    res = ManningResult(method=method)
    res.engine_automation = parse_automation(text)
    res.valid_from, res.valid_to = parse_validity(text)

    if rows:
        total, officers, holders, warns = parse_manning_table(rows)
        res.manning_total = total
        res.manning_officers = officers
        res.holders = holders
        res.warnings.extend(warns)
    else:
        res.warnings.append("未提供配员表行数据，无法计算人数")

    if not res.engine_automation:
        res.warnings.append("未识别出机舱自动化程度")
    if not res.valid_from:
        res.warnings.append("未识别出证书有效期")
    return res
