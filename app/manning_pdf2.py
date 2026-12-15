# -*- coding: utf-8 -*-
"""改进版：分区域 OCR + 版面定位。

关键改进：
  1. 整页按横向条带切分，各自放大 OCR，合并成更干净的文本
  2. 机舱自动化：定位表头「机舱自动化程度」，识别其右侧单元格
  3. 配员表：定位 Master / STCW 所在区域，去线后逐行识别
"""
from __future__ import annotations

import logging
import os
import re

log = logging.getLogger(__name__)


# ---------------------------------------------------------------- 基础

def _pdf_text(path: str) -> str:
    try:
        import pdfplumber
        with pdfplumber.open(path) as pdf:
            return "\n".join((p.extract_text() or "") for p in pdf.pages)
    except Exception as e:
        log.warning("文字层读取失败: %s", e)
        return ""


def _render_pages(path: str, dpi: int = 300):
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        for i, page in enumerate(pdf.pages):
            yield i + 1, page.to_image(resolution=dpi).original


def _ocr_text(img, psm=6, lang="chi_sim+eng") -> str:
    import pytesseract
    return pytesseract.image_to_string(img, lang=lang, config="--psm %d" % psm)


def _ocr_bands(img, n: int = 10, scale: float = 1.5) -> str:
    """把图像横切成 n 条，逐条放大 OCR，拼回全文。"""
    from PIL import ImageOps
    W, H = img.size
    gray = img.convert("L")
    parts = []
    for i in range(n):
        top = int(H * i / n)
        bot = int(H * (i + 1) / n)
        tile = gray.crop((0, top, W, bot))
        tile = tile.resize((int(tile.width * scale),
                            int(tile.height * scale)), resample=1)
        tile = ImageOps.autocontrast(tile)
        t = _ocr_text(tile, psm=6)
        parts.append(t)
    return "\n".join(parts)


# ---------------------------------------------------------------- 自动化程度

def _find_automation(img) -> str:
    """定位「机舱自动化程度」表头，读它右侧的单元格。"""
    import pytesseract
    from PIL import ImageOps

    W, H = img.size
    # 区域：页面 38%~48% 高度处（表头行）
    for y0r, y1r in [(0.36, 0.46), (0.34, 0.48), (0.30, 0.52)]:
        tile = img.convert("L").crop(
            (0, int(H * y0r), W, int(H * y1r)))
        tile = tile.resize((int(tile.width * 2.0),
                            int(tile.height * 2.0)), resample=1)
        tile = ImageOps.autocontrast(tile)

        # 用词框定位「自动化」
        data = pytesseract.image_to_data(
            tile, lang="chi_sim+eng", config="--psm 6",
            output_type=pytesseract.Output.DICT)

        words = data["text"]
        xs = data["left"]
        ws = data["width"]
        ys = data["top"]
        hs = data["height"]

        for i, wd in enumerate(words):
            if "自动化" not in wd and "自动化程度" not in wd:
                continue
            # 同行右侧的词
            row_y = ys[i] + hs[i] / 2
            right = []
            for j, wd2 in enumerate(words):
                if j == i or not wd2.strip():
                    continue
                if abs((ys[j] + hs[j] / 2) - row_y) > hs[i]:
                    continue
                if xs[j] <= xs[i]:
                    continue
                right.append((xs[j], wd2))
            right.sort()
            cand = " ".join(t for _, t in right).strip()
            # 只保留中文取值
            m = re.search(r"(非自动化|无人值班机舱|自动化|AUT-?\s*\d)", cand)
            if m:
                return m.group(1).replace(" ", "")
    return ""


# ---------------------------------------------------------------- 配员表

ROLE_PATTERNS = [
    (r"chief\s*engineer", "chief engineer"),
    (r"second\s*engineer", "second engineer"),
    (r"third\s*engineer", "third engineer"),
    (r"fourth\s*engineer", "fourth engineer"),
    (r"chief\s*mate", "chief mate"),
    (r"second\s*officer", "second officer"),
    (r"third\s*officer", "third officer"),
    (r"\bmaster\b", "master"),
    (r"\bsteersman\b", "steersman"),
    (r"\bmotorman\b", "motorman"),
    (r"\bengineer\b", "engineer"),
    (r"\brating\b", "rating"),
]


def _detect_role(text: str) -> str:
    low = text.lower()
    for pat, role in ROLE_PATTERNS:
        if re.search(pat, low):
            return role
    return ""


def _strip_lines(arr):
    """去掉表格线，返回去线后的二值图（文字为黑）。"""
    import cv2
    import numpy as np

    thr = cv2.adaptiveThreshold(arr, 255, cv2.ADAPTIVE_THRESH_MEAN_C,
                                cv2.THRESH_BINARY_INV, 25, 15)
    h_k = cv2.getStructuringElement(cv2.MORPH_RECT, (80, 1))
    v_k = cv2.getStructuringElement(cv2.MORPH_RECT, (1, 50))
    horiz = cv2.morphologyEx(thr, cv2.MORPH_OPEN, h_k, iterations=1)
    vert = cv2.morphologyEx(thr, cv2.MORPH_OPEN, v_k, iterations=1)
    clean = cv2.subtract(thr, cv2.add(horiz, vert))
    return clean, horiz, vert


def _extract_table(img) -> tuple[list, int]:
    """识别配员表，返回 (行列表, 表头行数)。

    每行: (职务文字, STCW文字, 人数)
    """
    import cv2
    import numpy as np
    import pytesseract
    from PIL import Image

    W, H = img.size
    best = ([], 0)

    # 在若干候选区域里找配员表（含 Master 和 STCW）
    for y0r, y1r in [(0.38, 0.68), (0.35, 0.72), (0.40, 0.65)]:
        region = img.convert("L").crop((0, int(H * y0r), W, int(H * y1r)))
        arr = np.array(region)

        try:
            clean, horiz, vert = _strip_lines(arr)
        except Exception as e:
            log.warning("去线失败: %s", e)
            continue

        # 行线位置
        h_proj = np.sum(horiz, axis=1) / 255
        ys = _group_lines(h_proj, arr.shape[1] * 0.45)
        v_proj = np.sum(vert, axis=0) / 255
        xs = _group_lines(v_proj, arr.shape[0] * 0.20)

        log.info("区域 %.2f-%.2f: 横线%d 竖线%d",
                 y0r, y1r, len(ys), len(xs))

        if len(ys) < 3 or len(xs) < 3:
            continue

        rows = []
        header_rows = 0
        for ri in range(len(ys) - 1):
            y0, y1 = ys[ri] + 5, ys[ri + 1] - 5
            if y1 - y0 < 12:
                continue
            cells = []
            for ci in range(len(xs) - 1):
                x0, x1 = xs[ci] + 5, xs[ci + 1] - 5
                if x1 - x0 < 10:
                    cells.append("")
                    continue
                sub = arr[y0:y1, x0:x1]
                pim = Image.fromarray(sub)
                pim = pim.resize((pim.width * 3, pim.height * 3), resample=1)
                t = pytesseract.image_to_string(
                    pim, lang="eng", config="--psm 7").strip()
                cells.append(t)

            joined = " ".join(cells)
            if re.search(r"grade|capacity|stcw|person", joined, re.IGNORECASE):
                header_rows += 1
                continue

            # 左半 + 右半
            recs = _rows_from_cells(cells)
            rows.extend(recs)

        if len(rows) > len(best[0]):
            best = (rows, header_rows)

    return best


def _rows_from_cells(cells):
    """把一行的单元格拆成 左(label,stcw,count) 右(label,stcw,count)。"""
    out = []
    n = len(cells)
    if n >= 6:
        out.append((cells[0], cells[1], cells[2]))
        out.append((cells[3], cells[4], cells[5]))
    elif n >= 3:
        out.append((cells[0], cells[1], cells[2]))
    elif n == 2:
        out.append((cells[0], "", cells[1]))
    return out


def _group_lines(proj, threshold):
    idx = [i for i in range(len(proj)) if proj[i] > threshold]
    groups = []
    for i in idx:
        if groups and i - groups[-1][-1] <= 6:
            groups[-1].append(i)
        else:
            groups.append([i])
    return [int(sum(g) / len(g)) for g in groups]


# ---------------------------------------------------------------- 入口

def extract(path: str, ocr_prepare=None):
    """解析配员证书，返回 ManningResult。"""
    try:
        from . import manning_parser
    except ImportError:
        import manning_parser

    text = _pdf_text(path)
    method = "text"
    rows = []
    auto_en = ""
    auto_cn = ""

    if len(text.strip()) < 50:
        method = "ocr"
        if ocr_prepare:
            ocr_prepare()

        chunks = []
        try:
            for pno, img in _render_pages(path):
                # 分区域 OCR（文本更干净）
                chunks.append(_ocr_bands(img, n=10, scale=1.5))

                # 机舱自动化程度
                a = _find_automation(img)
                if a and not auto_cn:
                    auto_cn = a

                # 配员表
                trs, hdr = _extract_table(img)
                if trs and len(trs) > len(rows):
                    rows = trs
                    log.info("第%d页 配员表 %d 行 (表头%d行)",
                             pno, len(trs), hdr)
        except Exception:
            log.exception("OCR 处理失败")
        text = "\n".join(chunks)

    if not rows:
        rows = _rows_from_text(text)

    res = manning_parser.parse(text, rows, method=method)

    # 用定点识别结果优先覆盖
    if auto_cn:
        res.engine_automation = auto_cn

    return res


def _rows_from_text(text: str):
    """兜底：从纯文本里抓职务 + 行尾数字。"""
    out = []
    for line in text.splitlines():
        role = _detect_role(line)
        if not role:
            continue
        nums = re.findall(r"(?<![\d/])(\d{1,2})(?![\d/])", line)
        if nums:
            out.append((line.strip(), "", nums[-1]))
    return out
