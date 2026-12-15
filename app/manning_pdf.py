# -*- coding: utf-8 -*-
"""配员证书 PDF -> OCR -> 结构化数据。

流程：
  1. 先试文字层（电子版 PDF）
  2. 没有文字层则转图 OCR（扫描件）
  3. 对配员表区域去表格线，逐行列切分识别
"""
from __future__ import annotations

import logging
import os
import re

log = logging.getLogger(__name__)


def _pdf_text(path: str) -> str:
    try:
        import pdfplumber
        with pdfplumber.open(path) as pdf:
            return "\n".join((p.extract_text() or "") for p in pdf.pages)
    except Exception as e:
        log.warning("读取文字层失败: %s", e)
        return ""


def _render_pages(path: str, dpi: int = 300):
    """把 PDF 每页渲染成 PIL 图像。"""
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        for i, page in enumerate(pdf.pages):
            yield i + 1, page.to_image(resolution=dpi).original


def _ocr(img, lang="chi_sim+eng", psm=6) -> str:
    import pytesseract
    return pytesseract.image_to_string(img, lang=lang, config="--psm %d" % psm)


def _extract_table_rows(image):
    """从配员表图像中按行列切分，返回 [(label, stcw, count), ...]。

    若无 cv2 则退化为整块 OCR + 文本解析。
    """
    rows: list[tuple[str, str, str]] = []
    try:
        import numpy as np
        import pytesseract
        from PIL import Image
    except ImportError:
        return rows

    try:
        import cv2
    except ImportError:
        return rows

    arr = np.array(image.convert("L"))
    thr = cv2.adaptiveThreshold(arr, 255, cv2.ADAPTIVE_THRESH_MEAN_C,
                                cv2.THRESH_BINARY_INV, 25, 15)

    # 横线 / 竖线
    h_k = cv2.getStructuringElement(cv2.MORPH_RECT, (100, 1))
    v_k = cv2.getStructuringElement(cv2.MORPH_RECT, (1, 60))
    horiz = cv2.morphologyEx(thr, cv2.MORPH_OPEN, h_k, iterations=1)
    vert = cv2.morphologyEx(thr, cv2.MORPH_OPEN, v_k, iterations=1)

    h_proj = (np.sum(horiz, axis=1) / 255)
    v_proj = (np.sum(vert, axis=0) / 255)

    def _group(proj, threshold):
        idx = [i for i in range(len(proj)) if proj[i] > threshold]
        groups = []
        for i in idx:
            if groups and i - groups[-1][-1] <= 6:
                groups[-1].append(i)
            else:
                groups.append([i])
        return [int(sum(g) / len(g)) for g in groups]

    ys = _group(h_proj, arr.shape[1] * 0.5)
    xs = _group(v_proj, arr.shape[0] * 0.25)

    if len(ys) < 2 or len(xs) < 2:
        return rows

    for ri in range(len(ys) - 1):
        y0, y1 = ys[ri] + 6, ys[ri + 1] - 6
        if y1 - y0 < 15:
            continue
        cells = []
        for ci in range(len(xs) - 1):
            x0, x1 = xs[ci] + 6, xs[ci + 1] - 6
            if x1 - x0 < 12:
                cells.append("")
                continue
            sub = arr[y0:y1, x0:x1]
            if sub.size == 0:
                cells.append("")
                continue
            pim = Image.fromarray(sub)
            pim = pim.resize((pim.width * 3, pim.height * 3), Image.LANCZOS)
            t = pytesseract.image_to_string(pim, lang="eng",
                                            config="--psm 7").strip()
            cells.append(t)
        if not any(cells):
            continue
        # 期望列：label | stcw | count （左半或右半）
        if len(cells) >= 3:
            rows.append((cells[0], cells[1], cells[2]))
            if len(cells) >= 6:
                rows.append((cells[3], cells[4], cells[5]))
        elif len(cells) == 2:
            rows.append((cells[0], "", cells[1]))

    return rows


def extract(path: str, ocr_prepare=None) -> "object":
    """解析配员证书。ocr_prepare 是可调用对象，用于初始化 OCR 环境。"""
    try:
        from . import manning_parser
    except ImportError:
        import manning_parser

    text = _pdf_text(path)
    method = "text"

    rows: list[tuple[str, str, str]] = []

    if len(text.strip()) < 30:
        # 扫描件 -> OCR
        method = "ocr"
        if ocr_prepare:
            ocr_prepare()

        full: list[str] = []
        try:
            for pno, img in _render_pages(path):
                t = _ocr(img, lang="chi_sim+eng", psm=6)
                full.append(t)

                # 配员表通常在表格区域，找含 Master/STCW 的页面
                if re.search(r"master|STCW|Grade/Capacity", t, re.IGNORECASE):
                    table_rows = _extract_table_rows(img)
                    if table_rows:
                        rows.extend(table_rows)
                        log.info("第%d页配员表识别出 %d 行", pno, len(table_rows))
        except Exception as e:
            log.exception("OCR 失败: %s", e)

        text = "\n".join(full)

    if not rows:
        # 退化：从文本里逐行找
        rows = _rows_from_text(text)

    res = manning_parser.parse(text, rows, method=method)
    return res


def _rows_from_text(text: str) -> list[tuple[str, str, str]]:
    """从纯文本里尝试提取配员行（行尾数字当人数）。"""
    known = ["master", "chief engineer", "chief mate", "second engineer",
             "second officer", "third engineer", "third officer",
             "fourth engineer", "steersman", "motorman", "rating", "engineer"]
    out = []
    for line in text.splitlines():
        low = line.lower()
        hit = next((k for k in known if k in low), None)
        if not hit:
            continue
        nums = re.findall(r"\b(\d{1,2})\b", line)
        if nums:
            out.append((line.strip(), "", nums[-1]))
    return out
