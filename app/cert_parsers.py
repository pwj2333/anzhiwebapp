# -*- coding: utf-8 -*-
"""按证书类型定制的字段解析器。

针对每类证书在 OCR 文本里的实际排版，提取：
    证书编号 / 签发机关 / 签发日期 / 有效期

设计原则：
  · 每条规则都要有真实 OCR 文本做依据（见 _notes 注释）
  · 优先返回「一定能对上」的模式，宁可漏也不可错
  · 所有函数都是纯函数，输入文本，输出 dict

新增（示例）：
  · 委托管理协议  -> 编号 A000001，期限 2025-02-20 ~ 2030-02-19
  · 光船租赁合同  -> 租期 2022-11-27 ~ 2027-11-26
  · MMSI 证书     -> 九位码 000000001（需旋转 180 度后 OCR）
  · ERS 证书      -> 编号 00/0001，有效期 2020-01-05
"""
from __future__ import annotations

import re

# ---- 通用日期
# 2024-11-29 / 2024年11月29日 / 2024.11.29 / 2024年8月5日
_DATE_CN = re.compile(
    r"(20\d{2})\s*[年\-./]\s*(\d{1,2})\s*[月\-./]\s*(\d{1,2})\s*日?")
# 英文 October 23, 2024
_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_DATE_EN = re.compile(
    r"([A-Za-z]{3,9})\.?\s+(\d{1,2})\s*,?\s*(20\d{2})")


def _norm(y, m, d) -> str:
    try:
        yi, mi, di = int(y), int(m), int(d)
        if 1900 <= yi <= 2100 and 1 <= mi <= 12 and 1 <= di <= 31:
            return "%04d-%02d-%02d" % (yi, mi, di)
    except (TypeError, ValueError):
        pass
    return ""


def _dates_cn(text: str) -> list[tuple[int, str]]:
    """返回 [(位置, YYYY-MM-DD)]（中文式日期）。"""
    out = []
    for m in _DATE_CN.finditer(text):
        d = _norm(m.group(1), m.group(2), m.group(3))
        if d:
            out.append((m.start(), d))
    return out


def _dates_en(text: str) -> list[tuple[int, str]]:
    """返回 [(位置, YYYY-MM-DD)]（英文式日期）。"""
    out = []
    for m in _DATE_EN.finditer(text):
        mon = _MONTHS.get(m.group(1)[:3].lower())
        if mon:
            d = _norm(m.group(3), mon, m.group(2))
            if d:
                out.append((m.start(), d))
    # 反向：23 October 2024
    for m in re.finditer(
            r"(\d{1,2})\s+([A-Za-z]{3,9})\.?\s+(20\d{2})", text):
        mon = _MONTHS.get(m.group(2)[:3].lower())
        if mon:
            d = _norm(m.group(3), mon, m.group(1))
            if d:
                out.append((m.start(), d))
    return out


def _all_dates(text: str) -> list[tuple[int, str]]:
    return sorted(_dates_cn(text) + _dates_en(text), key=lambda x: x[0])


def _loose_dates(seg: str) -> list[str]:
    """从含 OCR 噪声的文本里抠日期，依据「月/日」标记定位。

    示例：
        2025 4F 2 月_20 日      -> 2025-02-20
        2030 年-2 月_19_ Huk    -> 2030-02-19
        2027 2 年 11 月 26 日   -> 2027-11-26
        2022年11月27日          -> 2022-11-27

    策略：
      · 年份：20xx
      · 月份：紧挨在「月」前面的那串数字
      · 日期：紧跟在「月」后面、「日」前面（或无「日」时紧跟「月」）的数字
    """
    if not seg:
        return []
    out = []
    s = seg.replace("\n", " ")
    s = s.translate(str.maketrans("０１２３４５６７８９", "0123456789"))

    # 逐个年份锚点处理
    for ym in re.finditer(r"(20\d{2})", s):
        y = ym.group(1)
        # 从年份往后取一段窗口
        win = s[ym.end(): ym.end() + 24]

        # ---- 月份：窗口里「月」字之前最近的数字
        mo = None
        mk = win.find("月")
        if mk != -1:
            before = win[:mk]
            nums = re.findall(r"(\d{1,2})", before)
            if nums:
                mo = nums[-1]
        # ---- 日期：窗口里「月」字之后、「日」字之前的数字
        day = None
        if mk != -1:
            after = win[mk + 1:]
            dk = after.find("日")
            seg2 = after[:dk] if dk != -1 else after[:6]
            nums = re.findall(r"(\d{1,2})", seg2)
            if nums:
                day = nums[0]

        # ---- 没有「月」标记：退回标准三段式
        if mo is None:
            m2 = re.match(r"\s*[-./年]?\s*(\d{1,2})\s*[-./月]\s*(\d{1,2})", win)
            if m2:
                mo, day = m2.group(1), m2.group(2)

        if mo and day is None:
            day = "1"
        if mo and day:
            d = _norm(y, mo, day)
            if d and d not in out:
                out.append(d)

    return out



def _after_label(text: str, pattern: str, span: int = 60) -> str:
    """在某个标签之后截取一段，用于抓编号。"""
    m = re.search(pattern, text, re.IGNORECASE)
    if not m:
        return ""
    tail = text[m.end():m.end() + span]
    return tail.strip()


# ================================================================ 各类型解析器

def parse_nationality(text: str) -> dict:
    """国籍证书。

    示例：
        别号〈SHIP IDENTIFICATION NO.) ; CN00000000001
        CALL SIGN _TEST1
        THIS CERTIFICATE IS VALID FROM 2024-11-29 TO 2027-11-26
        ISSUED ON 2024-11-29
    """
    f = {}
    m = re.search(r"(CN\s?\d{11})", text)
    if m:
        f["ship_id_no"] = re.sub(r"\s", "", m.group(1))

    m = re.search(r"CALL\s*SIGN[^A-Z0-9]*([A-Z]{1,3}\d[\dA-Z]{2,5})", text)
    if m:
        f["call_sign"] = re.sub(r"\s", "", m.group(1))

    # 有效期
    m = re.search(
        r"VALID\s*FROM\s*(\d{4}[-./]\d{1,2}[-./]\d{1,2})\s*TO\s*"
        r"(\d{4}[-./]\d{1,2}[-./]\d{1,2})", text, re.IGNORECASE)
    if m:
        def n(s):
            y, mo, d = re.split(r"[-./]", s)
            return _norm(y, mo, d)
        f["cert_valid_from"] = n(m.group(1))
        f["cert_valid_to"] = n(m.group(2))
    else:
        # 退而求其次：VALID FROM 之后两个日期
        m = re.search(r"VALID\s*FROM", text, re.IGNORECASE)
        if m:
            ds = [d for pos, d in _all_dates(text[m.end():m.end() + 120])
                  if d.startswith("20")]
            if len(ds) >= 2:
                f["cert_valid_from"], f["cert_valid_to"] = ds[0], ds[1]

    m = re.search(r"ISSUED\s*ON\s*(\d{4}[-./]\d{1,2}[-./]\d{1,2})",
                  text, re.IGNORECASE)
    if m:
        y, mo, d = re.split(r"[-./]", m.group(1))
        f["cert_issue_date"] = _norm(y, mo, d)

    f["cert_authority"] = "海事局"
    return f


def parse_smc(text: str) -> dict:
    """安全管理证书。

    示例：
        编号，00A000001
        本安全管理证书有效期自 2025年8月6日 至 2030年8月5日
        发证日期; 2025年8月6日
    """
    f = {}
    m = re.search(r"编\s*号[，,：:。]?\s*([0-9A-Z]{6,16})", text)
    if not m:
        m = re.search(r"\b(\d{2}[A-Z]\d{6,10})\b", text)
    if m:
        f["cert_no"] = m.group(1).strip()

    m = re.search(
        r"有效期自\s*(20\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)"
        r"\s*至\s*(20\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)", text)
    if m:
        for key, g in (("cert_valid_from", m.group(1)),
                       ("cert_valid_to", m.group(2))):
            mm = _DATE_CN.search(g)
            if mm:
                f[key] = _norm(mm.group(1), mm.group(2), mm.group(3))
    else:
        # 退路：在「有效期自」附近找，只取该段落里的日期
        m = re.search(r"有效期自", text)
        if m:
            seg = text[m.end():m.end() + 80]
            ds = [d for _, d in _all_dates(seg)]
            if len(ds) >= 2:
                f["cert_valid_from"], f["cert_valid_to"] = ds[0], ds[1]

    m = re.search(r"发证日期[;；:：]?\s*(20\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)",
                  text)
    if m:
        mm = _DATE_CN.search(m.group(1))
        if mm:
            f["cert_issue_date"] = _norm(mm.group(1), mm.group(2), mm.group(3))

    f["cert_authority"] = "海事局"
    return f


def parse_class(text: str) -> dict:
    """入级证书（中国船级社）。

    示例：
        A 级证书 No.，XX00AAA00001
        船舶登记号 Class No. 00A0001
        This Certificate is valid until October 22, 2029
                Issued on October 23, 2024
    """
    f = {}
    # 编号：兼容「A级证书 No.，XX00AAA00001」「入级证书 No.: XX00AAA00002」
    m = re.search(r"No\s*[.，,：:\s]*([A-Z]{2}\d{2}[A-Z]{3}\d{4,6})", text)
    if m:
        f["class_cert_no"] = m.group(1).upper()
        f["cert_no"] = f["class_cert_no"]
    else:
        m = re.search(r"\b([A-Z]{2}\d{2}[A-Z]{3}\d{4,6})\b", text)
        if m:
            f["class_cert_no"] = m.group(1).upper()
            f["cert_no"] = f["class_cert_no"]

    m = re.search(r"valid\s*until\s*([A-Za-z]+\.?\s+\d{1,2},?\s*20\d{2})",
                  text, re.IGNORECASE)
    if m:
        ds = _dates_en(m.group(1))
        if ds:
            f["cert_valid_to"] = ds[0][1]

    m = re.search(r"Issued\s*on\s*([A-Za-z]+\.?\s+\d{1,2},?\s*20\d{2})",
                  text, re.IGNORECASE)
    if m:
        ds = _dates_en(m.group(1))
        if ds:
            f["cert_issue_date"] = ds[0][1]

    f["cert_authority"] = "中国船级社"
    return f


# 航线 -> 简称（按优先级从具体到宽泛匹配「经营范围」）
# 依据：营运证上「本船核定的经营范围」一栏的实际措辞
ROUTE_RULES = [
    ("远洋", ("远洋",)),
    ("港澳", ("港澳", "香港", "澳门")),
    ("台海", ("台湾", "台海", "金门", "马祖", "澎湖")),
    ("国际", ("国际航线", "国际船舶", "国际运输")),
    ("省际", ("沿海省际", "省际", "国内沿海各港间", "国内沿海各港",
             "国内沿海", "沿海各港")),
    ("省内", ("省内", "省内沿海", "广东省内", "省内河", "沿海省内")),
    ("内河", ("内河", "内河各港间")),
]


def detect_route(text: str) -> str:
    """从营运证全文里判定航线，返回简称（省际/省内/港澳/台海/…）。

    优先找「经营范围」标签后的文字，找不到则在全文中匹配。
    匹配不到返回空字符串。
    """
    if not text:
        return ""
    flat = re.sub(r"\s+", "", text)

    # 优先：取「经营范围」附近的一段（该栏才是权威依据）
    scope = ""
    m = re.search(r"(?:核定的)?经营范围", flat)
    if m:
        scope = flat[m.end():m.end() + 120]

    for label, kws in ROUTE_RULES:
        if scope and any(k in scope for k in kws):
            return label
    # 经营范围里没读到，退回全文
    for label, kws in ROUTE_RULES:
        if any(k in flat for k in kws):
            return label
    return ""


def parse_operation(text: str) -> dict:
    """营运证。

    示例：
        交粤SJ (2025) 000001
        船舶登记号 000000000001
        经营范围：国内沿海各港间成品油运输
        本证使用期限至 ...
    编号形如「交粤SJ (2025) 000001」

    同一艘船可持有多张营运证（每条航线一张），用 route 字段区分：
        省际 / 省内 / 港澳 / 台海 / 远洋 / 内河
    """
    f = {}
    m = re.search(r"([交运][\u4e00-\u9fa5A-Z]{1,4}\s*\(?20\d{2}\)?\s*\d{4,8})",
                  text)
    if m:
        f["cert_no"] = re.sub(r"\s", "", m.group(1))

    m = re.search(r"船舶登记号\s*[:：]?\s*(\d{9,14})", text)
    if m:
        f["reg_no"] = m.group(1)

    # 「本证使用期限至」之后的日期
    m = re.search(r"使用期[限间]至", text)
    if m:
        ds = _all_dates(text[m.end():m.end() + 100])
        if ds:
            f["cert_valid_to"] = ds[0][1]

    # 航线（按经营范围判定）
    route = detect_route(text)
    if route:
        f["route"] = route

    f["cert_authority"] = "海事局"
    return f


_COMPANY_RE = r"([\u4e00-\u9fa5A-Za-z（）()]{4,40}?(?:公司|中心|集团))"


def _grab_party(flat: str, label: str) -> str:
    """从「标签 + 公司名」里取公司名，容忍标签与名称间有噪声。"""
    m = re.search(label + r"[^\u4e00-\u9fa5A-Za-z]{0,12}" + _COMPANY_RE, flat)
    return m.group(1) if m else ""


def parse_bareboat(text: str) -> dict:
    """光船租赁登记证明（书）。

    示例：
        船舶识别号 CN00000000001   光船租赁登记号码 000000000002
        船舶登记号码 000000000001
        船舶出租人 示例出租有限公司
        船舶承租人 示例承租有限公司
        起租日期 2017-11-27 ; 终止日期 2022-11-26
        【变更】 终止日期由 2022-11-26 变更为 2027-11-26；出租人变更…

    重点：
      · 终止日期取「变更」后最新值（变更栏的日期晚于起租行的原始日期）
      · 提取 出租人 / 承租人（lessor / lessee）
    """
    f = {}
    flat = re.sub(r"\s+", " ", text)

    m = re.search(r"光船租赁登记号码\s*[:：]?\s*(\d{9,14})", text)
    if m:
        f["cert_no"] = m.group(1)

    m = re.search(r"船舶登记号码\s*[:：]?\s*(\d{9,14})", text)
    if m:
        f["reg_no"] = m.group(1)

    m = re.search(r"船舶识别号\s*[:：]?\s*(CN\s?\d{11})", text)
    if m:
        f["ship_id_no"] = re.sub(r"\s", "", m.group(1))

    # 出租人 / 承租人
    lessor = _grab_party(flat, r"船舶出租人")
    lessee = _grab_party(flat, r"船舶承租人")
    if lessor:
        f["lessor"] = lessor
    if lessee:
        f["lessee"] = lessee

    # 起租日期
    m = re.search(r"起\s*租\s*日\s*期\s*[:：]?\s*"
                  r"(20\d{2}[-./]\d{1,2}[-./]\d{1,2})", text)
    if m:
        y, mo, d = re.split(r"[-./]", m.group(1))
        f["cert_valid_from"] = _norm(y, mo, d)

    # ---- 终止日期：在「原始终止日」和「变更后终止日」中取最大者 ----
    # 原始：紧邻「终止日期」标签的日期
    cands = []
    m = re.search(r"终止日期\s*[:：]?\s*(20\d{2}[-./]\d{1,2}[-./]\d{1,2})",
                  text)
    if m:
        y, mo, d = re.split(r"[-./]", m.group(1))
        v = _norm(y, mo, d)
        if v:
            cands.append(v)

    # 变更栏：形如「终止日期由 2022-11-26 变更为 2027-11-26」或「变更为 2027-11-26」
    for m in re.finditer(r"变[更]?为\s*[:：]?\s*(20\d{2}[-./]\d{1,2}[-./]\d{1,2})",
                         text):
        y, mo, d = re.split(r"[-./]", m.group(1))
        v = _norm(y, mo, d)
        if v:
            cands.append(v)

    # 兜底：全文「终止」附近取所有日期
    if not cands:
        for m in re.finditer(r"终\s*止", text):
            for _, dd in _all_dates(text[m.end():m.end() + 80]):
                cands.append(dd)

    if cands:
        f["cert_valid_to"] = max(cands)   # 取最晚的终止日（=变更后）

    f["cert_authority"] = "海事局"
    return f


# ------------------------------------------------ 新增：合同类 / MMSI / ERS

def parse_management_agreement(text: str) -> dict:
    """船舶安全管理协议（委托管理协议）。

    示例（OCR，含噪声）：
        编号，A000001
        委托管理期限自 2025 4F 2 月_20 日起至 2030 年-2 月_19_ Huk, &
    -> 编号 A000001，期限 2025-02-20 ~ 2030-02-19
    """
    f = {}
    flat = re.sub(r"\s+", " ", text)

    m = re.search(r"编\s*号\s*[，,：:。]?\s*([A-Z]?\d{5,12})", flat)
    if m:
        f["cert_no"] = m.group(1).strip()

    m = re.search(r"自\s*(.{0,50}?)\s*起\s*至\s*(.{0,50}?)(?:[，,。]|共|同期限|$)",
                  flat)
    if m:
        a = _loose_dates(m.group(1))
        b = _loose_dates(m.group(2))
        if a:
            f["cert_valid_from"] = a[0]
        if b:
            f["cert_valid_to"] = b[-1]

    if "cert_valid_to" not in f:
        m = re.search(r"管理期限|委托管理期限|协议期限", flat)
        if m:
            ds = _loose_dates(flat[m.start():m.start() + 160])
            if len(ds) >= 2:
                f["cert_valid_from"], f["cert_valid_to"] = ds[0], ds[-1]

    m = re.search(r"乙方\s*[（(]受托方[)）]\s*[:：]\s*"
                  r"([\u4e00-\u9fa5]{4,30}公司)", flat)
    if m:
        f["authority"] = m.group(1)

    return f


def parse_bareboat_contract(text: str) -> dict:
    """光船租赁合同（合同正文）。

    示例：
        船名：示例船01   呼号： DEMO
        租期从 2022年11月27日至2027
        2
        年 11 月 26 日，按月支付租金...
    -> 2022-11-27 ~ 2027-11-26
    """
    f = {}
    flat = re.sub(r"\s+", " ", text)

    m = re.search(r"租\s*期\s*从\s*(.{0,40}?)\s*(?:至|到)\s*(.{0,40}?)(?:[，,。]|按月|租\s*金|$)",
                  flat)
    if m:
        a = _loose_dates(m.group(1))
        b = _loose_dates(m.group(2))
        if a:
            f["cert_valid_from"] = a[0]
        if b:
            f["cert_valid_to"] = b[-1]
    else:
        m = re.search(r"租\s*期", flat)
        if m:
            ds = _loose_dates(flat[m.start():m.start() + 120])
            if len(ds) >= 2:
                f["cert_valid_from"], f["cert_valid_to"] = ds[0], ds[-1]

    m = re.search(r"签\s*[订约]?\s*日\s*期\s*[:：]?\s*(20\d{2}.{0,20}?)(?:[于在]|$)",
                  flat)
    if m:
        ds = _loose_dates(m.group(1))
        if ds:
            f["cert_issue_date"] = ds[0]
    if "cert_issue_date" not in f:
        m = re.search(r"签约日期", flat)
        if m:
            ds = _loose_dates(flat[m.start():m.start() + 60])
            if ds:
                f["cert_issue_date"] = ds[0]

    m = re.search(r"呼\s*号\s*[:：]\s*([A-Z]{2,3}\d?[A-Z0-9]{2,4})", flat)
    if m:
        f["call_sign"] = re.sub(r"\s", "", m.group(1))

    return f


def parse_mmsi(text: str) -> dict:
    """MMSI 证书。

    示例（旋转 180 度 OCR 后）：
        THE CERTIFICATE OF MARITIME MOBILE SERVICE IDENTITIES(MMSI)
        MMSI   000000001
        （证书编号 200000000）

    重点：MMSI 九位码是核心信息。
    """
    f = {}
    flat = re.sub(r"\s+", " ", text).upper()

    # ---- 九位码：优先 MMSI 标签后紧跟的 9 位
    m = re.search(r"MMS[I1:]\s*[:：]?\s*(\d{9})", flat)
    if not m:
        m = re.search(r"(?:MARITIME\s*MOBILE\s*SERVICE\s*IDENTITIES?)"
                      r"[^0-9]{0,20}(\d{9})", flat)
    if not m:
        # 全文中单独出现的 9 位数字（排除 200000000 这类 9 位证书号：
        # MMSI 中国船以 413 开头，世界范围以 2-7 开头）
        cands = re.findall(r"(?<!\d)([2-7]\d{8})(?!\d)", flat)
        if cands:
            m = None
            f["mmsi"] = cands[0]
    if m:
        f["mmsi"] = m.group(1)
        f["cert_no"] = f["mmsi"]          # MMSI 证书以九位码为准

    f["cert_authority"] = "海事局"
    return f


def parse_ers(text: str) -> dict:
    """船舶应急响应服务（ERS）证书。

    示例：
        证书编号Certificate No: 00/0001
        ERS 协议号： 2000-0001A
        发证日期： 2019 年 1月 6日
        有效日期： 2020 年 1月 5日
    """
    f = {}
    m = re.search(r"证书编号\s*Certificate\s*No\s*[:：]\s*([0-9/A-Z\-]+)",
                  text, re.IGNORECASE)
    if not m:
        m = re.search(r"Certificate\s*No\s*[:：]\s*([0-9/A-Z\-]+)",
                      text, re.IGNORECASE)
    if m:
        f["cert_no"] = m.group(1).strip().rstrip("/")

    m = re.search(r"ERS\s*协议号\s*[:：]?\s*([0-9A-Z\-]+)", text,
                  re.IGNORECASE)
    if m:
        f["ers_agreement_no"] = m.group(1).strip()

    m = re.search(r"发证日期\s*[:：]?\s*(20\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)",
                  text)
    if m:
        ds = _dates_cn(m.group(1))
        if ds:
            f["cert_issue_date"] = ds[0][1]
    else:
        m = re.search(r"Issue\s*Date", text, re.IGNORECASE)
        if m:
            ds = _all_dates(text[m.end():m.end() + 40])
            if ds:
                f["cert_issue_date"] = ds[0][1]

    m = re.search(r"有效日期\s*[:：]?\s*(20\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)",
                  text)
    if m:
        ds = _dates_cn(m.group(1))
        if ds:
            f["cert_valid_to"] = ds[0][1]
    else:
        m = re.search(r"Expiry\s*Date", text, re.IGNORECASE)
        if m:
            ds = _all_dates(text[m.end():m.end() + 40])
            if ds:
                f["cert_valid_to"] = ds[0][1]

    f["cert_authority"] = "上海杰星船舶科技有限公司"
    return f


def parse_insurance(text: str) -> dict:
    """保险证书（油污/燃油/残骸/非持久性油污）。

    抓 保单号 / 有效期 / 保险人。
    """
    f = {}
    flat = re.sub(r"\s+", " ", text)

    m = re.search(r"(?:保单号|保险单号|证书号|编号)\s*[:：]?\s*([0-9A-Za-z\-/]{6,25})",
                  flat)
    if m:
        f["cert_no"] = m.group(1).strip()

    # 有效期：自 X 至 Y / XX 起至 XX 止
    m = re.search(r"(?:有效期|保险期间|保险期限|期限)[^2]{0,10}"
                  r"(20\d{2}.{0,10}?)\s*(?:至|到|起至)[^2]{0,5}"
                  r"(20\d{2}.{0,10}?)(?:[，,。]|$)", flat)
    if m:
        a = _all_dates(m.group(1))
        b = _all_dates(m.group(2))
        if a:
            f["cert_valid_from"] = a[0][1]
        if b:
            f["cert_valid_to"] = b[0][1]

    if "cert_valid_to" not in f:
        m = re.search(r"有效期|保险期间|保险期限", flat)
        if m:
            seg = flat[m.start():m.start() + 120]
            ds = [d for _, d in _all_dates(seg)]
            if len(ds) >= 2:
                f["cert_valid_from"], f["cert_valid_to"] = ds[0], ds[-1]
            elif ds:
                f["cert_valid_to"] = ds[0]

    return f


# 类型名 -> 解析函数
def parse_ownership(text: str) -> dict:
    """船舶所有权证书（基于 Windows OCR 真实文本调校）。

    OCR 特点：字间带空格、字段"值在标签前"、个别字被拆/错。
    策略：去空格后以"标签前窗口"取值；数字容忍噪声；抽不准留空。
    变更栏（登记项目的变更）单独解析并存入 change_info。
    """
    f = {}
    ns = re.sub(r"\s+", "", text or "")

    def before(lbl, span=30, flags=0):
        m = re.search(r"(.{1,%d}?)" % span + lbl, ns, flags)
        return m.group(1) if m else ""

    # 识别号
    m = re.search(r"(CN\d{11})", ns)
    if m:
        f["ship_id_no"] = m.group(1)

    # 呼号（标签前紧邻大写串）
    seg = before("船舶呼号", 10)
    m = re.search(r"([A-Z]{2,5}\d?[A-Z0-9]{0,3})$", seg)
    if m:
        f["call_sign"] = m.group(1)

    # 船籍港（容错"船籍、港"）
    seg = before(r"船籍、?港", 8)
    m = re.search(r"([\u4e00-\u9fa5]{2,3})$", seg)
    if m:
        f["reg_port"] = m.group(1)

    # 船舶种类（以标签后为主、标签前为辅）
    _labels = ("船舶种类", "船舶呼号", "船籍港", "船籍、港",
               "总吨", "总长", "总功率", "船舶所有人")
    ship_type = ""
    m = re.search(r"船舶种类[^\u4e00-\u9fa5]{0,6}([\u4e00-\u9fa5]{2,4})", ns)
    if m and m.group(1) not in _labels:
        ship_type = m.group(1)
    if not ship_type:
        seg = before("船舶种类", 12)
        for lb in _labels:
            seg = seg.replace(lb, "|")
        seg = seg.split("|")[-1]
        m = re.search(r"([\u4e00-\u9fa5]{2,4})$", seg)
        if m and m.group(1) not in _labels:
            ship_type = m.group(1)
    if ship_type:
        f["ship_type"] = ship_type

    # 总吨（标签前"数字砘"）
    seg = before("总吨", 14)
    m = re.search(r"(\d{2,6})砘", seg)
    if m:
        f["gross_tonnage"] = m.group(1)

    # 总功率（标签前最后一段数字取末4位）
    seg = before("总功率", 16)
    nums = re.findall(r"\d{4,6}", seg)
    if nums:
        f["total_power"] = nums[-1][-4:]

    # 总长（a·b 形式）
    seg = before("总吨", 30)
    m = re.search(r"(\d+)[^\d]?[·\.](\d+)", seg)
    if m:
        f["length_oa"] = m.group(1) + "." + m.group(2)

    # 建成日期 / 取得所有权日期（标签前日期）
    def date_before(lbl, span=20):
        seg = before(lbl, span)
        ds = re.findall(r"(20\d{2})[^\d]{0,3}(\d{1,2})[^\d]{0,3}(\d{1,2})", seg)
        if ds:
            y, mo, d = ds[0]
            try:
                return "%s-%02d-%02d" % (y, int(mo), int(d))
            except ValueError:
                return ""
        return ""
    d = date_before("建成日期")
    if d:
        f["built_date"] = d
    d = date_before("取得所有权日期")
    if d:
        f["acquire_owner_date"] = d

    # 船舶所有人（切除相邻字段噪声词后取公司名）
    seg = before("船舶所有人", 40)
    for noise in ("总功率千瓦", "总功率", "功率千瓦", "千瓦"):
        seg = seg.replace(noise, "|")
    seg = seg.split("|")[-1]
    m = re.search(r"([\u4e00-\u9fa5]{4,30}?(?:有限公司|公司))", seg)
    if m:
        f["owner_name"] = m.group(1)

    # 共有情况
    if "非共有" in ns:
        f["co_ownership"] = "非共有"
    elif "共有" in ns:
        f["co_ownership"] = "共有"

    # ---- 登记项目的变更（B9）：单独解析
    info = {}
    i = ns.find("登记项目的变更")
    if i >= 0:
        tail = ns[i:i + 300]
        ds = re.findall(r"(20\d{2})[^\d]{0,3}(\d{1,2})[^\d]{0,3}(\d{1,2})", tail)
        if ds:
            y, mo, d = ds[0]
            try:
                info["change_date"] = "%s-%02d-%02d" % (y, int(mo), int(d))
            except ValueError:
                pass
        seg2 = tail[:tail.find("变更为")] if "变更为" in tail else ""
        ms = re.findall(r"([\u4e00-\u9fa5]{2,30}?(?:有限公司|公司))", seg2)
        if ms:
            info["change_to"] = ms[-1]
    # 注销
    m = re.search(r"(20\d{2})[^\d]{0,3}(\d{1,2})[^\d]{0,3}(\d{1,2})[^\d]{0,3}注销", ns)
    if m:
        try:
            info["cancelled_date"] = "%s-%02d-%02d" % (m.group(1), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    if info:
        f["change_info"] = info

    f["cert_authority"] = "中华人民共和国海事局"
    return f



PARSERS = {
    "国籍证书": parse_nationality,
    "安全管理证书": parse_smc,
    "入级和船检证书": parse_class,
    "入级证书": parse_class,
    "营运证": parse_operation,
    "光租登记证书": parse_bareboat,
    "光租证明": parse_bareboat,
    "光船租赁登记证明书": parse_bareboat,
    # --- 新增
    "船舶管理协议": parse_management_agreement,
    "委托管理协议": parse_management_agreement,
    "光船租赁合同": parse_bareboat_contract,
    "光租合同": parse_bareboat_contract,
    "MMSI证书": parse_mmsi,
    "ERS证书": parse_ers,
    "保险证书": parse_insurance,
    "燃油污染险保险证书": parse_insurance,
    "油污险保险证书": parse_insurance,
    "非持久性油污险保险证书": parse_insurance,
    "残骸险保险证书": parse_insurance,
    "所有权证书": parse_ownership,
    "抵押权证书": parse_ownership,
}



def parse(cert_type: str, text: str) -> dict:
    """按证书类型解析文本。未知类型返回通用结果。"""
    fn = PARSERS.get(cert_type)
    if fn:
        try:
            return fn(text)
        except Exception:
            return {}
    return {}
