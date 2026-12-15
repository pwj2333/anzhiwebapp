# -*- coding: utf-8 -*-
"""船舶证书文件管理：把 PDF 存到每艘船自己的目录下，并支持提取信息。

目录结构：
  imports/证书文件/
      示例船01/
          所有权证书_000000000001.pdf
          国籍证书_2024.pdf
          ...

每艘船目录里会生成一个 _提取记录.json，记录提取到的信息与时间，
用于「更新档案」时追溯来源。
"""
from __future__ import annotations

import json
import logging
import re
import shutil
from datetime import datetime
from pathlib import Path

from .config import ROOT

log = logging.getLogger(__name__)

CERT_FILES_DIR = ROOT / "imports" / "证书文件"

# 文件名里不能出现的字符
_INVALID = re.compile(r'[\\/:*?"<>|]')


def safe_name(s: str) -> str:
    """去掉文件名里的非法字符。"""
    s = _INVALID.sub("_", (s or "").strip())
    return s or "未命名"


def ship_dir(ship_name: str) -> Path:
    """某艘船的证书目录（不存在则创建）。"""
    d = CERT_FILES_DIR / safe_name(ship_name)
    d.mkdir(parents=True, exist_ok=True)
    return d


def list_files(ship_name: str) -> list[dict]:
    """列出某船目录下的 PDF 文件。"""
    d = CERT_FILES_DIR / safe_name(ship_name)
    if not d.exists():
        return []
    out = []
    for f in sorted(d.iterdir()):
        if f.is_file() and f.suffix.lower() == ".pdf":
            st = f.stat()
            out.append({
                "name": f.name,
                "path": str(f),
                "size": st.st_size,
                "mtime": datetime.fromtimestamp(st.st_mtime).strftime(
                    "%Y-%m-%d %H:%M"),
            })
    return out


def copy_in(ship_name: str, src_path: str, rename: str | None = None) -> Path:
    """把 PDF 复制进某船的证书目录。"""
    d = ship_dir(ship_name)
    src = Path(src_path)
    target_name = safe_name(rename) if rename else src.name
    if not target_name.lower().endswith(".pdf"):
        target_name += ".pdf"
    dest = d / target_name

    # 重名加序号
    i = 1
    while dest.exists():
        stem = Path(target_name).stem
        dest = d / ("%s_%d.pdf" % (stem, i))
        i += 1

    shutil.copy2(src, dest)
    log.info("证书文件已归档: %s -> %s", src, dest)
    return dest


def delete_file(path: str) -> None:
    p = Path(path)
    if p.exists() and p.suffix.lower() == ".pdf":
        p.unlink()


# ---------------------------------------------------------------- 提取记录

def _record_path(ship_name: str) -> Path:
    return CERT_FILES_DIR / safe_name(ship_name) / "_提取记录.json"


def load_records(ship_name: str) -> list[dict]:
    p = _record_path(ship_name)
    if not p.exists():
        return []
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []


def save_record(ship_name: str, record: dict) -> None:
    """追加一条提取记录。"""
    p = _record_path(ship_name)
    records = load_records(ship_name)
    record["time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    records.append(record)
    p.write_text(json.dumps(records, ensure_ascii=False, indent=2),
                 encoding="utf-8")
