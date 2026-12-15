# -*- coding: utf-8 -*-
"""证书批量导入：扫描文件夹 -> 解析 -> 预览 -> 入库。

三层策略：
  1. 文件名解析（cert_naming）—— 类型 + 到期日，几乎总是成功
  2. OCR 补充（pdf_extract）—— 编号 / 签发机关，能抽到就填
  3. 界面手动补 —— 卡片上缺什么填什么

本模块负责：把一个文件夹里的 PDF 整理成「待入库条目」，供界面预览。
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field

from . import cert_files, cert_naming, cert_parsers, pdf_extract, services

log = logging.getLogger(__name__)


@dataclass
class PendingCert:
    """一个待入库的证书条目。"""
    src_path: str                       # 源 PDF 路径
    filename: str                       # 文件名
    ship_name: str = ""                 # 归属船（可为空，界面上选）
    cert_type: str = ""                 # 证书类型
    category: str = ""                  # 分类
    cert_no: str = ""                   # 证书编号
    authority: str = ""                 # 签发机关
    issue_date: str = ""                # 签发日期
    expire_date: str = ""               # 到期日
    mark: str = ""                      # ✓ / ⚠ / ✗ 供界面显示
    notes: list[str] = field(default_factory=list)
    parsed_from_filename: bool = False  # 类型/日期是否来自文件名
    ocr_done: bool = False

    @property
    def has_file(self) -> bool:
        return os.path.exists(self.src_path)


def scan_folder(folder: str, ship_name_hint: str = "") -> list[PendingCert]:
    """扫描文件夹里的 PDF（不递归），生成待入库列表。

    只做文件名解析（快），不做 OCR。
    """
    known = [s["name"] for s in services.list_ships()]
    items: list[PendingCert] = []
    if not os.path.isdir(folder):
        return items

    for fn in sorted(os.listdir(folder)):
        if not fn.lower().endswith(".pdf"):
            continue
        p = os.path.join(folder, fn)
        if not os.path.isfile(p):
            continue
        items.append(_make_pending(p, known, ship_name_hint, folder))
    return items


def _make_pending(path: str, known: list[str], ship_hint: str,
                  folder: str) -> PendingCert:
    fn = os.path.basename(path)
    info = cert_naming.parse_filename(fn, known, folder_name=folder)
    item = PendingCert(src_path=path, filename=fn)

    item.cert_type = info.cert_type
    item.category = info.category or info.cert_type
    item.expire_date = info.expire_date
    item.ship_name = info.ship_name or ship_hint
    item.parsed_from_filename = info.confident

    if not item.cert_type:
        item.notes.append("无法从文件名判断证书类型，请手动指定")
    if not item.expire_date:
        item.notes.append("文件名中无到期日，识别后可手动填写")
    if not item.ship_name:
        item.notes.append("未能确定归属船舶，请手动选择")

    item.mark = "✓" if info.confident else "⚠"
    return item


def enrich_with_ocr(item: PendingCert, known_ships: list[str] | None = None,
                    progress=None) -> PendingCert:
    """对单个条目跑 OCR，补充编号 / 签发机关 / 日期。

    流程：
      1. 先跑通用 pdf_extract（抽船级信息 / 通用日期）
      2. 再按证书类型跑专用解析器（cert_parsers），精度更高
      3. 文件名里的到期日优先级最高，不被 OCR 覆盖
    """
    if known_ships is None:
        known_ships = [s["name"] for s in services.list_ships()]
    try:
        r = pdf_extract.extract(item.src_path, known_ships)
    except Exception as e:
        item.notes.append("OCR 失败：%s" % e)
        item.ocr_done = True
        return item

    f = dict(r.fields or {})

    # 证书类型：文件名没有时用 OCR 结果
    if not item.cert_type and f.get("cert_type"):
        item.cert_type = f["cert_type"]
        item.category = f["cert_type"]

    # 按类型跑专用解析器，结果覆盖通用结果
    try:
        typed = cert_parsers.parse(item.cert_type, r.text or "")
        # 专用解析器的值更可信，直接覆盖
        for k, v in typed.items():
            if v:
                f[k] = v
    except Exception as e:
        log.warning("专用解析失败 %s: %s", item.filename, e)

    # 到期日：文件名优先（更可靠），没有才用 OCR
    if not item.expire_date and f.get("cert_valid_to"):
        item.expire_date = f["cert_valid_to"]

    if not item.issue_date:
        item.issue_date = (f.get("cert_issue_date")
                           or f.get("cert_valid_from") or "")

    if not item.authority and f.get("cert_authority"):
        item.authority = f["cert_authority"]

    # 证书编号：按类型取最合适的编号
    if not item.cert_no:
        item.cert_no = _pick_cert_no(item.cert_type, f)

    item.ocr_done = True

    remain = []
    if not item.cert_no:
        remain.append("编号")
    if item.authority in ("", "海事局") and item.cert_type in (
            "最低配员证书", "国籍证书"):
        pass  # 模糊机关不算缺失
    if remain:
        item.notes.append("未能识别%s，可手动填写" % "、".join(remain))
    if r.method == "ocr" and not r.fields:
        item.notes.append("扫描件文字不清，识别效果有限")

    _recompute_mark(item)
    if progress:
        progress(item)
    return item


def _pick_cert_no(cert_type: str, f: dict) -> str:
    """根据证书类型挑选合适的编号字段。"""
    t = cert_type or ""
    if "配员" in t or "国籍" in t or "安全管理" in t or "营运" in t:
        # 这些证书的编号往往就是船舶识别号 / 登记号
        return f.get("ship_id_no") or f.get("reg_no") or f.get("imo_no") or ""
    if "所有权" in t or "光租" in t:
        return f.get("reg_no") or f.get("ship_id_no") or ""
    if "入级" in t or "船检" in t or "环保" in t:
        return f.get("class_cert_no") or f.get("survey_reg_no") or ""
    if "电台" in t or "MMSI" in t:
        return f.get("mmsi") or f.get("call_sign") or ""
    # 兜底：任意可用的编号
    return (f.get("class_cert_no") or f.get("reg_no")
            or f.get("ship_id_no") or f.get("imo_no") or "")


def _recompute_mark(item: PendingCert) -> None:
    if item.cert_type and item.expire_date:
        item.mark = "✓"
    elif item.cert_type:
        item.mark = "⚠"
    else:
        item.mark = "✗"


def existing_cert_of(ship_name: str, cert_type: str) -> dict | None:
    """查询某船是否已有同类证书（用于判断「新增」还是「更新」）。"""
    ship = services.get_ship_by_name(ship_name)
    if not ship:
        return None
    certs = services.certs_by_ship(ship["id"])
    for c in certs:
        if c.cert_name and (c.cert_name == cert_type
                            or cert_type in c.cert_name
                            or c.cert_name in cert_type):
            return {
                "id": c.id,
                "cert_no": c.cert_no,
                "expire_date": str(c.expire_date) if c.expire_date else "",
                "issue_date": str(c.issue_date) if c.issue_date else "",
            }
    return None


def commit(items: list[PendingCert], progress=None) -> dict:
    """把待入库条目写进数据库，并把 PDF 归档到船舶目录。

    返回统计：{inserted, updated, skipped, files, errors}

    关于「船检证书」：它由两份文件（入级证书 + 安全与环保证书）组成，
    两个 PDF 归到同一条证书记录、各挂一个附件。主记录的 expire_date
    取两个附件里较早的那个，确保预警不遗漏。
    """
    stats = {"inserted": 0, "updated": 0, "skipped": 0,
             "files": 0, "errors": []}

    # cert_id -> 该证书下所有附件里最早的到期日，循环结束后统一回写到主记录
    earliest_expire: dict[int, str] = {}

    def _note_earliest(cid: int, d: str) -> None:
        if not d:
            return
        cur = earliest_expire.get(cid)
        if cur is None or d < cur:
            earliest_expire[cid] = d

    for item in items:
        try:
            if not item.ship_name:
                stats["skipped"] += 1
                stats["errors"].append("%s：未指定船舶" % item.filename)
                continue
            ship = services.get_ship_by_name(item.ship_name)
            if not ship:
                stats["skipped"] += 1
                stats["errors"].append("%s：找不到船「%s」"
                                       % (item.filename, item.ship_name))
                continue
            if not item.cert_type:
                stats["skipped"] += 1
                stats["errors"].append("%s：未指定证书类型" % item.filename)
                continue

            # 归档 PDF（拿到归档后的实际路径）
            dest_path = ""
            if item.has_file:
                try:
                    dest = cert_files.copy_in(item.ship_name, item.src_path,
                                              rename=item.filename)
                    dest_path = str(dest)
                except Exception as e:
                    log.warning("归档失败 %s: %s", item.filename, e)

            exist = existing_cert_of(item.ship_name, item.cert_type)
            if exist:
                # 更新已有证书：只填有效值（不覆盖成空）
                fields = {}
                if item.cert_no:
                    fields["cert_no"] = item.cert_no
                if item.expire_date:
                    fields["expire_date"] = item.expire_date
                if item.issue_date:
                    fields["issue_date"] = item.issue_date
                if item.authority:
                    fields["authority"] = item.authority
                if fields:
                    services.update_cert(exist["id"], **fields)
                cert_id = exist["id"]
                stats["updated"] += 1
            else:
                cert_id = services.add_cert(
                    ship["id"],
                    cert_name=item.cert_type,
                    category=item.category or item.cert_type,
                    cert_no=item.cert_no,
                    authority=item.authority,
                    issue_date=item.issue_date or item.expire_date,
                    expire_date=item.expire_date,
                    status="正常",
                )
                stats["inserted"] += 1

            # 把这个 PDF 挂到证书附件（一条证书可挂多个附件，附件带自己的有效期）
            if dest_path:
                services.add_cert_file(cert_id, item.filename, dest_path,
                                       expire_date=item.expire_date)
                stats["files"] += 1

            _note_earliest(cert_id, item.expire_date)

            if progress:
                progress(item)
        except Exception as e:
            stats["skipped"] += 1
            stats["errors"].append("%s：%s" % (item.filename, e))

    # 主记录有效期取该证书所有附件里最早的日期（船检证书两份文件适用）
    for cid, d in earliest_expire.items():
        try:
            services.update_cert(cid, expire_date=d)
        except Exception as e:
            log.warning("回写主记录有效期失败 cert_id=%s: %s", cid, e)

    return stats
