# -*- coding: utf-8 -*-
"""配员表解析器 v3：基于词框坐标聚类。

思路（不依赖表格线，扫描件线条常模糊）：
  1. 整页用 psm=11 稀疏模式拿到全部词 + 坐标
  2. 锁定表头「grades/capacities」「personnel」所在 y 作为表格上沿
  3. 按 y 坐标把词聚成行（容差 = 行高）
  4. 每行内按 x 坐标分成 左半/右半 两组
  5. 每组内识别「职务英文」和「数字人数」
"""
from __future__ import annotations

import logging
import re

log = logging.getLogger(__name__)

# 职务关键词 -> 归一化
ROLE_MAP = [
    ("chief engineer", "轮机长"),
    ("second engineer", "大管轮"),
    ("third engineer", "二管轮"),
    ("fourth engineer", "三管轮"),
    ("chief mate", "大副"),
    ("second officer", "二副"),
    ("third officer", "三副"),
    ("master", "船长"),
    ("steersman", "舵工"),
    ("motorman", "值班机工"),
    ("rating", "值班水手"),
    ("engineer", "机工"),
    ("officer", "驾驶员"),
]

# 高级船员（前四类）
SENIOR_CN = {"船长", "轮机长", "大副", "大管轮"}

# 不计入总数
EXCLUDE_KW = ("gmdss", "non-exclusive", "radio")

# 表头词（用于定位表格上沿）
HEADER_KW = ("grades/capacities", "grades", "capacities",
             "personnel", "person(s)", "stcw")


def _clean(t: str) -> str:
    t = (t or "").strip()
    t = re.sub(r"^[^\w\u4e00-\u9fa5]+|[^\w\u4e00-\u9fa5]+$", "", t)
    return t


def _group_rows(words: list[dict], tol: float) -> list[list[dict]]:
    """按 y 坐标把词聚成行。"""
    if not words:
        return []
    ws = sorted(words, key=lambda q: q["y"])
    rows = [[ws[0]]]
    for wd in ws[1:]:
        if abs(wd["y"] - rows[-1][-1]["y"]) <= tol:
            rows[-1].append(wd)
        else:
            rows.append([wd])
    for r in rows:
        r.sort(key=lambda q: q["x"])
    return rows


def ocr_words(img, lang="eng") -> list[dict]:
    """整页取词框。"""
    import pytesseract

    d = pytesseract.image_to_data(
        img, lang=lang, config="--psm 11",
        output_type=pytesseract.Output.DICT)
    out = []
    for i in range(len(d["text"])):
        t = _clean(d["text"][i])
        if not t:
            continue
        out.append({
            "t": t,
            "x": d["left"][i],
            "y": d["top"][i],
            "w": d["width"][i],
            "h": d["height"][i],
        })
    return out


def locate_table(words: list[dict], H: int) -> tuple[int, int] | None:
    """用表头词定位配员表的上下沿（y 像素）。"""
    heads = [w for w in words
             if any(k in w["t"].lower() for k in HEADER_KW)]
    if not heads:
        return None
    top = min(w["y"] for w in heads)
    # 表格下沿：表头往下约 30% 页高
    bottom = min(H, top + int(H * 0.30))
    return top, bottom


def parse_manning_rows(words: list[dict], H: int) -> list[dict]:
    """解析配员表，返回 [{role_cn, role_en, count, is_senior, excluded}]。"""
    loc = locate_table(words, H)
    if not loc:
        log.info("未找到配员表表头")
        return []
    y0, y1 = loc

    # 表格区域内的词
    band = [w for w in words if y0 - 20 <= w["y"] <= y1]
    if not band:
        return []

    h_med = sorted(w["h"] for w in band)[len(band) // 2]
    rows = _group_rows(band, tol=h_med * 0.7)

    # 页宽分左右两半
    xs = [w["x"] for w in band]
    if not xs:
        return []
    mid_x = (min(xs) + max(w["x"] + w["w"] for w in band)) / 2

    result = []
    for row in rows:
        joined = " ".join(w["t"] for w in row).lower()
        # 跳过表头行
        if any(k in joined for k in HEADER_KW):
            continue

        left = [w for w in row if w["x"] < mid_x]
        right = [w for w in row if w["x"] >= mid_x]

        for grp in (left, right):
            rec = _parse_cell_group(grp)
            if rec:
                result.append(rec)

    return result


def _parse_cell_group(grp: list[dict]) -> dict | None:
    """一组词（左半或右半）-> 一条配员记录。"""
    if not grp:
        return None
    text = " ".join(w["t"] for w in grp)
    low = text.lower()

    # 找职务
    role_cn = ""
    role_en = ""
    for en, cn in ROLE_MAP:
        if en in low:
            role_en, role_cn = en, cn
            break
    if not role_cn:
        return None

    # 找人数：优先末位纯数字
    nums = re.findall(r"\b(\d{1,2})\b", text)
    if not nums:
        return None
    # 排除 STCW 里的数字（如 IV/2）
    cand = [n for n in nums if n not in ("1", "2", "3", "4") or len(nums) == 1]
    count = int(nums[-1]) if nums else 0
    if count <= 0 or count > 50:
        return None

    excluded = any(k in low for k in EXCLUDE_KW)
    return {
        "role_cn": role_cn,
        "role_en": role_en,
        "count": count,
        "is_senior": role_cn in SENIOR_CN,
        "excluded": excluded,
        "raw": text[:60],
    }
