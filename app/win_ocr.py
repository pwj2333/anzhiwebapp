# -*- coding: utf-8 -*-
"""Windows 自带 OCR 引擎封装（winrt / Windows.Media.Ocr）。

背景：
  Tesseract 对国产扫描件（中文表格）识别质量极差，经实测 Windows 自带
  OCR 对同一份扫描件能正确读出中文，故作为主力识别引擎。

用法：
  from .win_ocr import available, ocr_pil_image
  if available():
      text = ocr_pil_image(pil_image)   # 同步返回字符串

依赖：
  · winrt（Python 3.13 系统自带，命名空间 winrt.windows.*）
  · pypdfium2（把 PDF 渲染成图片）
  · 缺 winrt.windows.storage.StorageFile，故用内存流 InMemoryRandomAccessStream
"""
from __future__ import annotations

import asyncio
import io
import logging

log = logging.getLogger(__name__)

_ENGINE = None          # 缓存的 OcrEngine
_LANG = None
_INIT_DONE = False


def available() -> bool:
    """是否可用：能导入 winrt 的 ocr / imaging / streams 且能拿到中文引擎。"""
    try:
        _ensure_engine()
        return _ENGINE is not None
    except Exception as e:
        log.warning("Windows OCR 不可用: %s", e)
        return False


def _ensure_engine():
    global _ENGINE, _LANG, _INIT_DONE
    if _INIT_DONE:
        return
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.globalization import Language

    for tag in ("zh-Hans-CN", "zh-CN", "zh-Hans"):
        try:
            L = Language(tag)
            if OcrEngine.is_language_supported(L):
                _LANG = L
                break
        except Exception:
            pass
    if _LANG is not None:
        _ENGINE = OcrEngine.try_create_from_language(_LANG)
    else:
        # 没有中文包时退到系统默认语言引擎
        try:
            _ENGINE = OcrEngine.try_create_from_user_profile_languages()
        except Exception:
            _ENGINE = None
    _INIT_DONE = True


def _png_bytes(pil_image) -> bytes:
    buf = io.BytesIO()
    pil_image.save(buf, format="PNG")
    return buf.getvalue()


async def _ocr_async(pil_image) -> str:
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.storage.streams import InMemoryRandomAccessStream, DataWriter

    _ensure_engine()
    if _ENGINE is None:
        return ""

    data = _png_bytes(pil_image)
    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream.get_output_stream_at(0))
    writer.write_bytes(data)
    await writer.store_async()
    await writer.flush_async()
    stream.seek(0)

    decoder = await BitmapDecoder.create_async(stream)
    bmp = await decoder.get_software_bitmap_async()
    res = await _ENGINE.recognize_async(bmp)
    return res.text or ""


def ocr_pil_image(pil_image) -> str:
    """对一张 PIL 图片做 Windows OCR，返回识别文本（同步接口）。"""
    try:
        return asyncio.run(_ocr_async(pil_image))
    except Exception as e:
        log.warning("Windows OCR 识别失败: %s", e)
        return ""


def ocr_pdf_pages(path: str, max_pages: int | None = None,
                  scale: float = 3.0) -> tuple[str, int]:
    """把 PDF 每页渲染后用 Windows OCR 识别。

    返回 (全文, 页数)。第 1 页正着识别；若几乎无中文，再试 180 度旋转。
    """
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(path)
    n = len(pdf)
    if max_pages is not None:
        n = min(n, max_pages)

    texts = []
    for i in range(n):
        page = pdf[i]
        bmp = page.render(scale=scale)
        img = bmp.to_pil()
        t = ocr_pil_image(img)
        # 第1页没读出中文就试 180 度（有些扫描件倒置）
        if i == 0 and len(t.strip()) < 10:
            try:
                t2 = ocr_pil_image(img.rotate(180, expand=True))
                if len(t2.strip()) > len(t.strip()):
                    t = t2
            except Exception:
                pass
        texts.append(t)
    return "\n".join(texts), n
