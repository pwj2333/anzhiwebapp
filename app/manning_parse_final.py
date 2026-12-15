# -*- coding: utf-8 -*-
"""配员证书识别 —— 定稿版。

实测经验（扫描件）：
  - 英文页 OCR 质量显著优于中文页
  - 机舱自动化程度英文值为 NON_AUTOMATIZATION（非自动化）
  - 有效期在英文页 "valid from 29/11/2024 to 26/11/2027"
  - 配员表每行形如 "Chief Mate  II/2,V/1-1  1"
"""
from __future__ import annotations

import logging
import re

log = logging.getLogger(__name__)

# ---------------------------------------------------------------- 自动化程度

AUTO_MAP = [
    (r"non[\s_\-]*automatiz", "非自动化"),
    (r"非自动化", "非自动化"),
    (r"unattended\s*machinery", "无人值班机舱"),
    (r"无人值班机舱", "无人值班机舱"),
    (r"semi[\s_\-]*automatiz", "半自动化"),
    (r"半自动化", "半自动化"),
    (r"\baut[\s\-]*([012])\b", None),        # AUT-0/1/2
]


def parse_automation(text: str) -> str:
    low = text.lower()
    for pat, val in AUTO_MAP:
        m = re.search(pat, low)
        if not m:
            continue
        if val:
            return val
        # AUT-n
        try:
            return "AUT-" + m.group(1)
        except Exception:
            pass
    return ""


# ---------------------------------------------------------------- 有效期

MON = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun",
     "jul", "aug", "sep", "oct", "nov", "dec"])}


def parse_validity(text: str) -> tuple[str, str]:
    """支持 dd/mm/yyyy、dd.mm.yyyy、中文年月日、英文 29 Nov 2024。"""
    # 1) dd/mm/yyyy ... dd/mm/yyyy
    m = re.search(
        r"(\d{1,2})\s*[/.]\s*(\d{1,2})\s*[/.]\s*(\d{4})"
        r"[^\d]{0,25}?"
        r"(\d{1,2})\s*[/.]\s*(\d{1,2})\s*[/.]\s*(\d{4})", text)
    if m:
        return (_fmt(m.group(3), m.group(2), m.group(1)),
                _fmt(m.group(6), m.group(5), m.group(4)))

    # 2) 中文 年月日 ... 年月日
    m = re.search(
        r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日"
        r"[^\d]{0,12}?"
        r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", text)
    if m:
        return (_fmt(m.group(1), m.group(2), m.group(3)),
                _fmt(m.group(4), m.group(5), m.group(6)))

    # 3) 英文 29 Nov 2024 to 26 Nov 2027
    m = re.search(
        r"(\d{1,2})\s*([A-Za-z]{3})[a-z]*\s*,?\s*(\d{4})"
        r".{0,25}?"
        r"(\d{1,2})\s*([A-Za-z]{3})[a-z]*\s*,?\s*(\d{4})", text, re.DOTALL)
    if m:
        m1 = MON.get(m.group(2).lower())
        m2 = MON.get(m.group(5).lower())
        if m1 and m2:
            return (_fmt(m.group(3), str(m1), m.group(1)),
                    _fmt(m.group(6), str(m2), m.group(4)))
    return "", ""


def _fmt(y, mo, d) -> str:
    return "%04d-%02d-%02d" % (int(y), int(mo), int(d))


# ---------------------------------------------------------------- 配员表

# 职务识别（首次出现顺序即表格顺序）
ROLE_ORDER = [
    ("master", r"\bmaster\b"),
    ("chief_engineer", r"chief\s*engineer"),
    ("chief_mate", r"chief\s*mate"),
    ("second_engineer", r"second\s*engineer"),
    ("second_officer", r"second\s*officer"),
    ("third_engineer", r"(?:third|3rd)\s*engineer"),
    ("third_officer", r"(?:third|3rd)\s*officer"),
    ("fourth_engineer", r"(?:fourth|forth|4th)\s*engineer"),
    ("steersman", r"\bsteersman\b"),
    ("motorman", r"\bmotorman\b"),
    ("rating_nav", r"navigational\s*watch"),
    ("rating_eng", r"engineering\s*watch"),
    ("engineer", r"\bengineer\b"),
    ("gmdss", r"gmdss"),
]

ROLE_CN = {
    "master": "船长",
    "chief_engineer": "轮机长",
    "chief_mate": "大副",
    "second_engineer": "大管轮",
    "second_officer": "二副",
    "third_engineer": "二管轮",
    "third_officer": "三副",
    "fourth_engineer": "三管轮",
    "steersman": "舵工",
    "motorman": "值班机工",
    "rating_nav": "值班水手",
    "rating_eng": "值班机工",
    "engineer": "机工",
    "gmdss": "GMDSS",
}

# GMDSS 相关行不计入总数
EXCLUDED_ROLES = {"gmdss"}


def parse_manning(text: str) -> tuple[int, int, list[dict]]:
    """从 OCR 文本里提取配员行。

    返回 (总人数, 高级船员人数, 明细)
    """
    rows: list[dict] = []
    seen = set()

    for line in text.splitlines():
        low = line.lower()
        if not low.strip():
            continue

        # 该行属于哪种职务
        role = None
        for key, pat in ROLE_ORDER:
            if re.search(pat, low):
                role = key
                break
        if not role:
            continue

        # 人数：取 STCW 代号之后、或行末的一个独立小数字
        # 排除 II/2, V/1-1 这类代号里的数字
        cleaned = re.sub(r"[IVX]{1,4}\s*/\s*\d[^\s|]*", " ", line)
        cleaned = re.sub(r"V\s*/\s*\d[\-\d]*", " ", cleaned)
        nums = re.findall(r"(?<![\d/])(\d{1,2})(?![\d/])", cleaned)
        if not nums:
            continue
        count = int(nums[-1])
        if count <= 0 or count > 50:
            continue

        # 去重（同一职务只取一次）
        if role in seen:
            continue
        seen.add(role)

        rows.append({
            "role": role,
            "role_cn": ROLE_CN.get(role, role),
            "count": count,
            "excluded": role in EXCLUDED_ROLES,
        })

    # 高级船员 = 前四行
    senior_count = 0
    valid = [r for r in rows if not r["excluded"]]
    for i, r in enumerate(valid):
        r["is_senior"] = i < 4
        if r["is_senior"]:
            senior_count += r["count"]

    total = sum(r["count"] for r in valid)
    return total, senior_count, rows
