# -*- coding: utf-8 -*-
"""证书文件名解析：从文件名中提取 证书类型 / 到期日 / 船名。

这是批量导入的「第一层」兜底 —— 不依赖 OCR，只要文件名有规律就一定成功。

支持的常见命名（虚构船名）：
    示例船01-营运证2027-11-23.pdf
    “示例船01”港澳航线营运证2027-11-25.pdf
    示例船01-燃油险保险证书（2027-2-20）.pdf
    示例船01-安全管理证书2030-8-5.pdf
    示例船01-中英文版配员证书2027-11-26.pdf
    国内航行海船安全与环保证书（最新）(1).pdf     <- 无日期
    示例船01-入级证书-2024-10-23.pdf
    示例船01-MMSI证书.pdf                          <- 无日期
    2.船舶管理协议.pdf                            <- 无日期、无船名
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass


# 中文/阿拉伯数字日期：2027-11-23 / 2027-2-20 / 2027.11.23 / 2027年11月23日
_DATE_CN = re.compile(
    r"(20\d{2})\s*[-.年/]\s*(\d{1,2})\s*[-.月/]\s*(\d{1,2})\s*日?")
_DATE_COMPACT = re.compile(r"(20\d{2})(\d{2})(\d{2})")


# 证书类型规则 —— 顺序重要：越具体的放越前面
# (正则, 标准名称, 分类)
CERT_RULES: list[tuple[str, str, str]] = [
    # --- 配员
    (r"最低安全配员|最低配员|配员证书|配员证", "最低配员证书", "最低配员证书"),
    # --- 安全管理
    (r"安全管理证书|SMC|Safety\s*Management\s*Certificate|\bMSMC\b|E-?MSMC",
     "安全管理证书", "安全管理证书"),
    # --- 所有权
    (r"所有权证书|船舶所有权|所有权", "船舶所有权证书", "所有权证书"),
    # --- 国籍（英文：注册证明书 / 临时注册证明书 / 香港注册相关函件）
    (r"国籍证书|船舶国籍|Certificate\s*of\s*(?:Provisional\s*)?Registry",
     "国籍证书", "国籍证书"),
    (r"\bCoR\b|confirmed\s+accepted\s+for\s+HK\s+Registration|PRQC\s+passed|AIP\s+Letter|HK\s+Registration",
     "国籍证书", "国籍证书"),
    # --- 入级 / 船检



    # 船检证书由两份文件组成：入级证书 + 国内航行海船安全与环保证书。
    # 两者归到同一条「船检证书」证书记录，各自作为附件（挂多个 PDF）。
    (r"入级证书|船级证书|入级和船检", "船检证书", "船检证书"),
    (r"安全与环保证书|安全环保证书|环保证书", "船检证书", "船检证书"),
    (r"Classification\s*Certificate", "船检证书", "船检证书"),
    # --- 营运
    (r"营运证|港澳航线营运证|运输证", "营运证", "营运证"),
    # --- 光租
    (r"光租登记|光船租赁登记", "光租登记证书", "光租登记证书"),
    (r"光租证明", "光租证明", "光租登记证书"),
    (r"光租证书", "光租登记证书", "光租登记证书"),
    (r"光租合同|光船租赁合同|光租续租|光船租赁续租|融资租赁合同",
     "光船租赁合同", "光租合同"),
    # --- 电台（英文：船舶电台牌照 / SHIP STATION LICENCE）
    (r"电台执照|无线电台执照|SHIP\s*STATION\s*LICEN[CS]E|AMAR\s*SHIP\s*STATION",
     "电台执照", "电台执照"),
    # --- MMSI / 呼号 / 九位码
    (r"MMSI|九位码|海上移动通信业务标识码|海上移动通信业务识别码|通信业务标识码|通信业务识别码",
     "MMSI证书", "电台执照"),
    (r"呼号证书?|呼号核配", "呼号证书", "电台执照"),
    # --- 国际船舶证书（DMLC 在「海事劳工」之前）
    (r"DMLC|海事劳工公约\s*Part\s*I", "DMLC PART I", "国际船舶证书"),
    (r"海事劳工|MLC|劳工证书|MARITIME\s*LABOUR", "海事劳工证书", "国际船舶证书"),
    (r"国际保安|ISSC|保安证书|SHIP\s*SECURITY\s*CERTIFICATE|APPROVAL\s+FOR\s+SHIP\s+SECURITY\s+PLAN|SHIP\s+SECURITY\s+PLAN|\bSSP\b",
     "国际船舶保安证书", "国际船舶证书"),
    (r"CSR|连续概要", "连续概要记录", "国际船舶证书"),
    (r"备案证明|国际海上运输船舶备案", "国际船舶备案证明书", "国际船舶证书"),
    # --- 抵押权
    (r"抵押权", "抵押权证书", "所有权证书"),
    # --- ERS
    (r"ERS\s*证书|应急响应", "ERS证书", "国际船舶证书"),
    # --- 保险（英文缩写：BCC=燃油污染 / CLC=油污 / WRC=残骸）
    (r"BCC|BUNKER\s*OIL|燃油(污染|险|证书)|燃油.{0,10}保险",
     "燃油污染险保险证书", "保险证书"),
    (r"非持久|NON-?PERSISTENT", "非持久性油污险保险证书", "保险证书"),
    (r"CLC|OIL\s*POLLUTION|油污|油污三证", "油污险保险证书", "保险证书"),
    (r"WRC|REMOVAL\s*OF\s*WRECK|残骸", "残骸险保险证书", "保险证书"),
    (r"保险证书|保险单|P\s*&?\s*I|CERTIFICATE\s*OF\s*INSURANCE",
     "保险证书", "保险证书"),
    # --- 管理协议
    (r"管理协议|船舶管理协议|委托管理", "船舶管理协议", "委托管理协议"),
]


def detect_cert_type(filename: str) -> tuple[str, str]:
    """从文件名判断证书类型。

    返回 (标准名称, 分类)。判断不出来返回 ("", "")。
    """
    name = os.path.basename(filename or "")
    for pat, std, cat in CERT_RULES:
        if re.search(pat, name, re.IGNORECASE):
            return std, cat
    return "", ""


def find_date_in_name(filename: str) -> str:
    """从文件名里找日期，返回 YYYY-MM-DD；找不到返回空串。

    多个日期时取最后一个（通常到期日在末尾）。
    """
    name = os.path.basename(filename or "")
    found = []
    for m in _DATE_CN.finditer(name):
        found.append((m.start(), m.group(1), m.group(2), m.group(3)))
    if not found:
        for m in _DATE_COMPACT.finditer(name):
            found.append((m.start(), m.group(1), m.group(2), m.group(3)))
    if not found:
        return ""
    found.sort(key=lambda x: x[0])
    _, y, mo, d = found[-1]
    try:
        yi, mi, di = int(y), int(mo), int(d)
        if 1900 <= yi <= 2100 and 1 <= mi <= 12 and 1 <= di <= 31:
            return "%04d-%02d-%02d" % (yi, mi, di)
    except (TypeError, ValueError):
        pass
    return ""


def find_ship_in_name(filename: str, known_ships: list[str],
                      folder_name: str = "") -> str:
    """从文件名（以及所在文件夹名）里匹配已知船名。"""
    name = os.path.basename(filename or "")
    compact = re.sub(r"\s", "", name)
    for ship in sorted(known_ships, key=len, reverse=True):
        if ship and re.sub(r"\s", "", ship) in compact:
            return ship
    # 文件名没写船名时，用文件夹名兜底（如「示例船01证书」）
    if folder_name:
        compact_dir = re.sub(r"\s", "", os.path.basename(folder_name))
        for ship in sorted(known_ships, key=len, reverse=True):
            if ship and re.sub(r"\s", "", ship) in compact_dir:
                return ship
    return ""


@dataclass
class NameInfo:
    """文件名解析结果。"""
    filename: str
    cert_type: str = ""
    category: str = ""
    expire_date: str = ""
    ship_name: str = ""
    confident: bool = False     # 类型和日期都拿到了才算高置信


def parse_filename(filename: str, known_ships: list[str],
                   folder_name: str = "") -> NameInfo:
    """综合解析一个文件名。"""
    info = NameInfo(filename=os.path.basename(filename or ""))
    info.cert_type, info.category = detect_cert_type(filename)
    info.expire_date = find_date_in_name(filename)
    info.ship_name = find_ship_in_name(filename, known_ships, folder_name)
    info.confident = bool(info.cert_type and info.expire_date)
    return info
