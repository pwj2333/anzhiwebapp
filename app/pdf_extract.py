# -*- coding: utf-8 -*-
"""从证书 PDF 中提取船舶信息。

两条路径：
  1. 电子版 PDF —— 直接抽取文字层（pdfplumber），准确率接近 100%
  2. 扫描件 PDF —— 渲染成图片后走 OCR（Tesseract + 中文包）

提取策略：
  · 从全文里用正则找 IMO（IMO + 7位数字）、呼号、船舶识别号（CN+11位）
  · 用已知船名列表做匹配（最可靠）
  · 结果返回「提取到的字段」，界面上让用户核对后再入库
"""
from __future__ import annotations

import logging
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

# Tesseract 默认安装位置（Windows）
_TESS_CANDIDATES = [
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
]


def find_tesseract() -> str | None:
    """优先使用 PATH 中的 Tesseract。"""
    if exe := shutil.which("tesseract"):
        return exe
    for p in _TESS_CANDIDATES:
        if os.path.exists(p):
            return p
    return None


def has_chinese_lang() -> bool:
    """检查是否装了简体中文语言包。

    依次检查：
      1. 环境变量 TESSDATA_PREFIX 指向的目录（ocr_config 准备后的位置）
      2. 项目 app/tessdata
      3. tesseract 安装目录下的 tessdata
    """
    dirs = []
    env = os.environ.get("TESSDATA_PREFIX")
    if env:
        dirs.append(Path(env))
    here = Path(__file__).resolve().parent
    dirs.append(here / "tessdata")
    dirs.append(here.parent / "tessdata")
    exe = find_tesseract()
    if exe:
        dirs.append(Path(exe).parent / "tessdata")

    for d in dirs:
        if (d / "chi_sim.traineddata").exists():
            return True
    return False


def ensure_ocr_ready() -> bool:
    """准备 OCR 环境：把中文包汇集到项目 tessdata 并设置 TESSDATA_PREFIX。

    这一步很关键——不做的话 tesseract 只找得到系统自带的 eng，
    中文会全部识别成乱码。
    """
    try:
        from . import ocr_config
    except ImportError:
        try:
            import ocr_config
        except ImportError:
            return False
    app_dir = str(Path(__file__).resolve().parent)
    try:
        return bool(ocr_config.prepare(app_dir))
    except Exception as e:
        log.warning("OCR 环境准备失败: %s", e)
        return False


@dataclass
class ExtractResult:
    """一份 PDF 的提取结果。"""
    path: str
    text: str = ""
    method: str = ""            # "text" 电子版 / "ocr" 扫描件 / "none"
    pages: int = 0
    ship_name: str = ""         # 匹配到的船名
    fields: dict = field(default_factory=dict)   # 提取到的字段
    warnings: list[str] = field(default_factory=list)
    error: str = ""


# ---------------------------------------------------------------- 文本抽取

def _extract_text_pdf(path: str) -> tuple[str, int]:
    """用 pdfplumber 抽取文字层。返回 (文本, 页数)。"""
    import pdfplumber

    parts = []
    with pdfplumber.open(path) as pdf:
        n = len(pdf.pages)
        for page in pdf.pages:
            t = page.extract_text() or ""
            parts.append(t)
    return "\n".join(parts), n


def _ocr_score(text: str) -> int:
    """给一段 OCR 结果打分，用来在多个旋转角度里挑最好的。

    评分依据：
      · 出现 MMSI / CERTIFICATE / 船 等关键词加分
      · 有意义的英文单词、中文越多越好（乱码里几乎没有）
      · 出现 9 位数字（MMSI 特征）大幅加分
      · 乱码替换符越多扣分
    """
    if not text:
        return 0
    score = 0
    up = text.upper()
    for kw in ("MMSI", "CERTIFICATE", "MARITIME", "SHIP", "CHINA",
               "证书", "船舶", "海事", "编号", "有效"):
        if kw in up:
            score += 15
    score += min(40, len(re.findall(r"[A-Za-z]{3,}", text)))
    score += min(40, len(re.findall(r"[\u4e00-\u9fa5]", text)) // 2)
    if re.search(r"(?<!\d)\d{9}(?!\d)", text):
        score += 40
    score -= min(30, text.count("\ufffd") * 3)
    return score


def _extract_ocr_pdf(path: str) -> tuple[str, int]:
    """扫描件：PDF 转图片后 OCR。

    优先使用 Windows 自带 OCR（对国产扫描件中文质量远胜 Tesseract）；
    不可用时退回 Tesseract。
    """
    # ---- 首选：Windows OCR
    try:
        from . import win_ocr
        if win_ocr.available():
            text, pages = win_ocr.ocr_pdf_pages(path, scale=3.0)
            if text.strip():
                return text, pages
    except Exception as e:
        log.warning("Windows OCR 失败，退回 Tesseract：%s", e)

    exe = find_tesseract()
    if not exe:
        raise RuntimeError(
            "未找到 Tesseract OCR 引擎。\n"
            "扫描件需要它来识别文字，请先安装。")

    # 关键：先把中文语言包准备到位，否则中文全是乱码
    ensure_ocr_ready()

    try:
        import pypdfium2
    except ImportError:
        raise RuntimeError(
            "扫描件需要 pypdfium2 来把 PDF 转成图片。\n"
            "请在命令行执行：pip install pypdfium2")

    import pypdfium2 as pdfium
    import pytesseract
    from PIL import Image

    pytesseract.pytesseract.tesseract_cmd = exe

    # 有中文包就用中英混合识别，否则退回英文
    if has_chinese_lang():
        lang = "chi_sim+eng"
    else:
        lang = "eng"

    pdf = pdfium.PdfDocument(path)
    n = len(pdf)
    texts = []
    for i in range(n):
        page = pdf[i]
        # 200 DPI 左右，够 OCR 用又不至于太慢
        bitmap = page.render(scale=2.2)
        img = bitmap.to_pil()

        # --- 多角度择优：正着读不出来就转 90/180/270 试试
        best_text = ""
        best_score = -1
        for ang in (0, 180, 90, 270):
            try:
                im = img if ang == 0 else img.rotate(ang, expand=True)
                cand = pytesseract.image_to_string(im, lang=lang)
            except Exception:
                continue
            score = _ocr_score(cand)
            if score > best_score:
                best_score = score
                best_text = cand
            # 正着读出来就够好，不必再试其它角度（省时间）
            if ang == 0 and score >= 40:
                break
        texts.append(best_text)
    return "\n".join(texts), n


def extract_text_first_page(path: str) -> tuple[str, str, int]:
    """只处理第一页的快速提取（用于所有权证等关键字段都在首页的证书）。

    电子版：直接取第 1 页文字。
    扫描件：仅渲染第 1 页，先试 0 度，不够好再试 180 度（最多 2 个角度）。
    """
    # 先试文字层
    try:
        import pdfplumber
        with pdfplumber.open(path) as pdf:
            n = len(pdf.pages)
            if n == 0:
                return "", "none", 0
            t = pdf.pages[0].extract_text() or ""
        if len(re.sub(r"\s", "", t)) >= 20:
            return t, "text", n
    except Exception:
        n = 0

    # 扫描件：只 OCR 第一页
    exe = find_tesseract()
    if not exe:
        return "", "none", n
    ensure_ocr_ready()
    try:
        import pypdfium2 as pdfium
        import pytesseract
    except ImportError:
        return "", "none", n
    pytesseract.pytesseract.tesseract_cmd = exe
    lang = "chi_sim+eng" if has_chinese_lang() else "eng"
    pdf = pdfium.PdfDocument(path)
    n = len(pdf)
    if n == 0:
        return "", "none", 0
    page = pdf[0]
    bitmap = page.render(scale=2.2)
    img = bitmap.to_pil()

    best_text, best_score = "", -1
    for ang in (0, 180):
        try:
            im = img if ang == 0 else img.rotate(ang, expand=True)
            cand = pytesseract.image_to_string(im, lang=lang)
        except Exception:
            continue
        sc = _ocr_score(cand)
        if sc > best_score:
            best_score, best_text = sc, cand
        if ang == 0 and sc >= 40:
            break
    return best_text, "ocr", n


def extract_text(path: str) -> tuple[str, str, int]:
    """自动判断电子版还是扫描件，返回 (文本, 方法, 页数)。"""
    text, pages = _extract_text_pdf(path)

    # 文字层太少（< 20 字/页），判定为扫描件
    stripped = re.sub(r"\s", "", text)
    if len(stripped) >= max(20, pages * 20):
        return text, "text", pages

    # 尝试 OCR
    try:
        ocr_text, pages = _extract_ocr_pdf(path)
        return ocr_text, "ocr", pages
    except Exception as e:
        log.warning("OCR 失败 %s: %s", path, e)
        # 退回文字层（哪怕很少）
        return text, "none", pages


# ---------------------------------------------------------------- 字段解析

# IMO 7 位数字（兼容 IMO 0000001 / IMO No. 0000001 / IMO编号：0000001）
RE_IMO = re.compile(
    r"IMO\s*(?:NO\.?|NUMBER|编号|码)?\s*[:：]?\s*(\d{7})",
    re.IGNORECASE,
)
# 船舶识别号：CN + 11 位数字
RE_SHIP_ID = re.compile(r"(CN\s?\d{11})", re.IGNORECASE)
# 呼号：兼容 呼号：TEST1 / Call Sign: BPABCD / 船舶呼号 TEST1
RE_CALLSIGN = re.compile(
    r"(?:船舶)?(?:呼\s*号|CALL\s*SIGN)\s*[:：]?\s*([A-Z]{1,3}\s?[\dA-Z]{3,5})\b",
    re.IGNORECASE,
)
# MMSI 九位码
RE_MMSI = re.compile(
    r"(?:MMSI|九位码)\s*(?:号)?\s*[:：]?\s*(\d{9})",
    re.IGNORECASE,
)
# 登记号码（排除「初次登记号码」）
RE_REG = re.compile(
    r"(?<!初次)(?:船舶)?(?:登记号码|所有权登记号)\s*[:：]?\s*(\d{9,14})"
)
# 初次登记号码
RE_REG_FIRST = re.compile(r"初次登记(?:号码)?\s*[:：]?\s*(\d{9,14})")
# 入级证书编号：XX00AAA00002 / XX00AAA00003（CCS 格式：2字母+2位年+3字母+5-6位数字）
# 兼容「入级证书 No.: XX00AAA00002」「入级证书编号 XX00AAA00002」「A级证书 No.」等
RE_CLASS_CERT = re.compile(
    r"(?:入级证书|船级证书|A\s*级证书)?\s*(?:编号|No\.?|NO\.?)\s*[:：]?\s*"
    r"([A-Z]{2}\d{2}[A-Z]{3}\d{4,6})",
    re.IGNORECASE,
)
# 船检证书登记号：2000S0000001
RE_SURVEY_REG = re.compile(
    r"(?:船检证书登记号|船检登记号)\s*[:：]?\s*(\d{4}[A-Z]\d{7})"
)

# ---- 日期：支持 2024年11月29日 / 29/11/2024 / 2024-11-29 / 2024.11.29
_DATE_PAT = (
    r"(\d{4})\s*[年\-/.]\s*(\d{1,2})\s*[月\-/.]\s*(\d{1,2})\s*日?"
)
_DATE_PAT_DMY = r"(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})"

# 有效期：this document is valid from X to Y / 自X起至Y止 / X 至 Y
RE_VALID_RANGE = re.compile(
    r"(?:valid\s*(?:from)?|有效期|自)\s*[:：]?\s*"
    + _DATE_PAT + r"\s*(?:to|至|起至|—|-)\s*" + _DATE_PAT,
    re.IGNORECASE,
)
# 英文 DMY：from 29/11/2024 to 26/11/2027
RE_VALID_RANGE_EN = re.compile(
    r"(?:valid\s*(?:from)?|from)\s*[:：]?\s*"
    + _DATE_PAT_DMY + r"\s*to\s*" + _DATE_PAT_DMY,
    re.IGNORECASE,
)
# 签发日期
RE_ISSUE_DATE = re.compile(
    r"(?:Date\s*of\s*Issu\w*|签发日期|发证日期|签发于)\s*[:：]?\s*"
    + _DATE_PAT,
    re.IGNORECASE,
)
RE_ISSUE_DATE_EN = re.compile(
    r"(?:Date\s*of\s*Issu\w*|Issued\s*on)\s*[:：]?\s*" + _DATE_PAT_DMY,
    re.IGNORECASE,
)

# ---- 英文月份名：May 22, 2030 / June 3, 2025 / 22 May 2030
_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11,
    "december": 12, "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7,
    "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}
_MON = r"(January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)"
RE_EN_MDY = re.compile(_MON + r"\.?\s+(\d{1,2})\s*,?\s*(\d{4})", re.IGNORECASE)
RE_EN_DMY = re.compile(r"(\d{1,2})\s+" + _MON + r"\.?\s+(\d{4})", re.IGNORECASE)

# valid until <date>（单个到期日）
RE_VALID_UNTIL = re.compile(
    r"(?:valid\s*until|valid\s*to|expiry\s*date|expires?\s*on|有效期至|至)\s*[:：]?\s*"
    r"(?:" + _DATE_PAT + r"|" + _MON + r"\.?\s+(\d{1,2})\s*,?\s*(\d{4}))",
    re.IGNORECASE,
)


def _month(name: str) -> int:
    return _MONTHS.get((name or "").lower().rstrip("."), 0)


def _en_date_to_iso(month_name, day, year) -> str:
    mo = _month(month_name)
    if not mo:
        return ""
    return _norm_date(year, mo, day)


def _find_en_date(text: str) -> str:
    """在文本里找第一个英文月份名日期（May 22, 2030 / 22 May 2030）。"""
    m = RE_EN_MDY.search(text)
    if m:
        return _en_date_to_iso(m.group(1), m.group(2), m.group(3))
    m = RE_EN_DMY.search(text)
    if m:
        return _en_date_to_iso(m.group(2), m.group(1), m.group(3))
    return ""
# 签发机构
RE_AUTHORITY = re.compile(
    r"(?:Issued\s*by|签发机关|签发机构|发证机关)\s*[:：]?\s*"
    r"([A-Za-z\u4e00-\u9fa5][A-Za-z\u4e00-\u9fa5\s\.]{2,40}"
    r"(?:Administration|Authority|海事局|船舶检验|船级社))",
    re.IGNORECASE,
)

# ---- 证书类型判定（按内容关键词）
# 顺序极重要：越具体/越少见的放越前面，否则会被宽泛词误吃。
# 同时覆盖中文与英文（PDF 正文常见英文抬头）。
CERT_TYPE_RULES = [
    # --- 最具体：DMLC 必须在「海事劳工」前
    (r"DMLC|海事劳工公约\s*Part\s*I|Declaration\s*of\s*Maritime\s*Labour\s*Compliance\s*Part\s*I",
     "DMLC PART I"),
    # --- 海事劳工 MLC（在光租/保安前，避免被 Bareboat 之类误判）
    (r"海事劳工|Maritime\s*Labour|MLC\s*证书|Maritime\s*Labour\s*Certificate",
     "海事劳工证书"),
    # --- 国际保安 ISSC
    (r"国际船舶保安|International\s*Ship\s*Security|ISSC|船舶保安证书",
     "国际船舶保安证书"),
    # --- 连续概要 CSR（在安全管理之前，CSR 正文也可能含 Safety 词）
    (r"连续概要|Continuous\s*Synopsis|CSR",
     "连续概要记录"),
    # --- 国际海上运输船舶备案
    (r"备案证明|国际海上运输船舶备案|船舶备案",
     "国际船舶备案证明书"),
    # --- 抵押权（在所有权之前，抵押权证书正文常含"所有权"）
    (r"抵押权|Mortgage",
     "抵押权证书"),
    # --- 所有权
    (r"所有权登记证书|Certificate\s*of\s*Ownership|船舶所有权|所有权证书",
     "所有权证书"),
    # --- 国籍
    (r"国籍证书|Certificate\s*of\s*Nationality|船舶国籍",
     "国籍证书"),
    # --- 最低配员（在其它之前）
    (r"最低\s*安全\s*配员|Minimum\s*Safe\s*Manning|Safe\s*Manning|配员证书|配员证",
     "最低配员证书"),
    # --- 安全管理 SMC
    (r"安全管理证书|Safety\s*Management\s*Certificate|\bSMC\b",
     "安全管理证书"),
    # --- 入级 / 船检 / 安全与环保
        (r"入级证书|Classification\s*Certificate|船级证书|入级和船检",
     "入级证书"),
    (r"安全与环保|环保证书|Safety\s*(?:and|&)\s*Environmental",
     "安全与环保证书"),
    # --- 营运证（含各航线）
    (r"营运证|运输经营许可证|运输证|Operation\s*Certificate",
     "营运证"),
    # --- 光船租赁（登记证明 / 合同）
    (r"光船租赁合同|光租合同|Bareboat\s*Charter",
     "光船租赁合同"),
    (r"光船租赁登记|光租登记|光租证明|光租证书|Bareboat\s*Registration",
     "光租登记证书"),
    # --- 委托管理协议
    (r"委托管理|船舶管理协议|安全管理协议|Management\s*Agreement",
     "船舶管理协议"),
    # --- MMSI / 呼号
    (r"MMSI|九位码|海上移动通信业务标识码|海上移动通信业务识别码|Maritime\s*Mobile\s*Service\s*Identit",
     "MMSI证书"),
    (r"呼号证书|呼号核配|Call\s*Sign\s*Certificate",
     "呼号证书"),
    # --- 电台执照
    (r"电台执照|无线电台执照|Radio\s*Station\s*Licen",
     "电台执照"),
    # --- ERS
    (r"ERS\s*证书|应急响应|Emergency\s*Response\s*Service",
     "ERS证书"),
    # --- 保险（细分：非持久性/燃油 必须在 油污 前）
    (r"非持久|Non-?persistent",
     "非持久性油污险保险证书"),
    (r"燃油(污染|险|证书)|燃油污|Bunker\s*Oil",
     "燃油污染险保险证书"),
    (r"残骸|Wreck",
     "残骸险保险证书"),
    (r"油污|Oil\s*Pollution",
     "油污险保险证书"),
    (r"保险证书|保险单|Certificate\s*of\s*Insurance|P\s*&\s*I",
     "保险证书"),
]


def _norm_date(y, m, d) -> str:
    """把年月日规范成 YYYY-MM-DD，非法则返回空串。"""
    try:
        yi, mi, di = int(y), int(m), int(d)
        if not (1900 <= yi <= 2100 and 1 <= mi <= 12 and 1 <= di <= 31):
            return ""
        return "%04d-%02d-%02d" % (yi, mi, di)
    except (TypeError, ValueError):
        return ""


def _date_from_match(m, gstart) -> str:
    """从正则匹配里取 3 组日期数字（y,m,d 顺序）。"""
    try:
        return _norm_date(m.group(gstart), m.group(gstart + 1),
                          m.group(gstart + 2))
    except (IndexError, TypeError):
        return ""


def _parse_dates(flat: str) -> dict:
    """解析有效期区间与签发日期。"""
    out = {}

    # ---- 有效期（先试中文/统一格式，再试英文 DMY）
    m = RE_VALID_RANGE.search(flat)
    if m:
        a = _date_from_match(m, 1)
        b = _date_from_match(m, 4)
        if a and b:
            out["cert_valid_from"] = a
            out["cert_valid_to"] = b

    if "cert_valid_to" not in out:
        m = RE_VALID_RANGE_EN.search(flat)
        if m:
            a = _norm_date(m.group(3), m.group(2), m.group(1))
            b = _norm_date(m.group(6), m.group(5), m.group(4))
            if a and b:
                out["cert_valid_from"] = a
                out["cert_valid_to"] = b

        # ---- valid until <单个到期日>（支持数字 或 英文月份名）
    if "cert_valid_to" not in out:
        m = RE_VALID_UNTIL.search(flat)
        if m:
            # 数字型（用 _DATE_PAT 组 1-3）或英文型（组 4 月份名 /5 日 /6 年）
            d = _date_from_match(m, 1)
            if not d and m.group(4):
                d = _en_date_to_iso(m.group(4), m.group(5), m.group(6))
            if d:
                out["cert_valid_to"] = d

    # ---- 签发日期
    m = RE_ISSUE_DATE.search(flat)
    if m:
        d = _date_from_match(m, 1)
        if d:
            out["cert_issue_date"] = d

    if "cert_issue_date" not in out:
        m = RE_ISSUE_DATE_EN.search(flat)
        if m:
            d = _norm_date(m.group(3), m.group(2), m.group(1))
            if d:
                out["cert_issue_date"] = d

    # ---- 签发日期英文月份名兜底（Issued on June 3, 2025 / Date of Issue May 22, 2030）
    if "cert_issue_date" not in out:
        m = re.search(
            r"(?:Date\s*of\s*Issu\w*|Issued\s*on|Issue\s*date)\s*[:：]?\s*"
            r"(?:" + _MON + r"\.?\s+(\d{1,2})\s*,?\s*(\d{4})"
            r"|(\d{1,2})\s+" + _MON + r"\.?\s+(\d{4}))",
            flat, re.IGNORECASE)
        if m:
            if m.group(1):
                d = _en_date_to_iso(m.group(1), m.group(2), m.group(3))
            else:
                d = _en_date_to_iso(m.group(4), m.group(5), m.group(6))
            if d:
                out["cert_issue_date"] = d

    return out


def _detect_cert_type(flat: str) -> str:
    """按关键词判断证书类型（基于内容）。

    做归一化：全角转半角、去除中文间空格、合并多空格，
    以提高中文型/英文型抬头的命中率。
    """
    if not flat:
        return ""
    # 全角->半角（仅数字字母空格）
    norm = flat.translate(str.maketrans(
        "０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ"
        "ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ",
        "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        "abcdefghijklmnopqrstuvwxyz"))
    for pat, name in CERT_TYPE_RULES:
        if re.search(pat, norm, re.IGNORECASE):
            return name
    return ""


def parse_fields(text: str, known_ships: list[str]) -> tuple[str, dict, list[str]]:
    """从证书文本中解析船舶信息。

    返回 (匹配到的船名, 字段字典, 警告列表)。
    """
    warnings: list[str] = []
    fields: dict = {}

    # 统一全角/空格，方便匹配
    flat = text.replace("\u3000", " ")
    # 关键修复：去掉中文字符之间的空格（OCR 常把中文词拆开带空格）
    flat = re.sub(r"(?<=[\u4e00-\u9fa5])\s+(?=[\u4e00-\u9fa5])", "", flat)
    flat = re.sub(r"[ \t]+", " ", flat)
    nospace = re.sub(r"\s+", "", flat)

    # ---- 船名：优先用已知船名列表精确匹配（最可靠）
    ship_name = ""
    for name in known_ships:
        if not name:
            continue
        if name in nospace or name in flat:
            ship_name = name
            break

    # 再用别名表兜底
    if not ship_name:
        try:
            from .importer import SHIP_ALIASES
        except ImportError:
            SHIP_ALIASES = {}
        for alias, std in SHIP_ALIASES.items():
            alias_flat = alias.replace(" ", "").upper()
            if alias_flat and alias_flat in nospace.upper():
                ship_name = std
                break

    # ---- 各类编号
    m = RE_IMO.search(flat)
    if m:
        fields["imo_no"] = m.group(1)

    m = RE_SHIP_ID.search(nospace)
    if m:
        fields["ship_id_no"] = m.group(1)

    m = RE_CALLSIGN.search(flat)
    if m:
        fields["call_sign"] = re.sub(r"\s", "", m.group(1))

    m = RE_MMSI.search(flat)
    if m:
        fields["mmsi"] = m.group(1)

    m = RE_REG.search(flat)
    if m:
        fields["reg_no"] = m.group(1)

    m = RE_REG_FIRST.search(flat)
    if m:
        fields["reg_no_first"] = m.group(1)

    m = RE_CLASS_CERT.search(flat)
    if m:
        fields["class_cert_no"] = m.group(1).upper()

    m = RE_SURVEY_REG.search(flat)
    if m:
        fields["survey_reg_no"] = m.group(1).upper()


    # ---- 日期类（有效期 / 签发日期）
    try:
        fields.update(_parse_dates(flat))
    except Exception as e:
        warnings.append("日期解析出错：%s" % e)

    # ---- 签发机构
    m = RE_AUTHORITY.search(flat)
    if m:
        auth = re.sub(r"\s+", " ", m.group(1)).strip()
        fields["cert_authority"] = auth

    # ---- 证书类型
    ctype = _detect_cert_type(flat)
    if ctype:
        fields["cert_type"] = ctype

    # ---- 类型专属解析：用 cert_parsers 里针对该类型的规则补字段
    #      （通用正则抽不到的编号/日期，由这里按证书类型精确抽取）
    if ctype:
        try:
            from . import cert_parsers as _cp
            extra = _cp.parse(ctype, text)
        except Exception:
            extra = {}
        if extra:
            # 只补充通用解析没拿到的字段（不覆盖已有值）
            if extra.get("cert_no") and not fields.get("cert_no") \
                    and not fields.get("class_cert_no"):
                fields["cert_no"] = extra["cert_no"]
            if extra.get("class_cert_no") and not fields.get("class_cert_no"):
                fields["class_cert_no"] = extra["class_cert_no"]
            if extra.get("cert_issue_date") and not fields.get("cert_issue_date"):
                fields["cert_issue_date"] = extra["cert_issue_date"]
            if extra.get("cert_valid_from") and not fields.get("cert_valid_from"):
                fields["cert_valid_from"] = extra["cert_valid_from"]
            if extra.get("cert_valid_to") and not fields.get("cert_valid_to"):
                fields["cert_valid_to"] = extra["cert_valid_to"]
            if extra.get("cert_authority") and not fields.get("cert_authority"):
                fields["cert_authority"] = extra["cert_authority"]
            for k in ("route", "lessor", "lessee", "reg_no", "ship_id_no",
                      "mmsi", "call_sign"):
                if extra.get(k) and not fields.get(k):
                    fields[k] = extra[k]
            # 其余专属字段（所有权/配员/电台等）全部并入，供入库/卡片展示
            for k, v in extra.items():
                if v and not fields.get(k):
                    fields[k] = v

    # ---- 中文船名的兜底：找「船名」字样后面的内容
    if not ship_name:
        m = re.search(r"船\s*名\s*[:：]?\s*([\u4e00-\u9fa5A-Za-z0-9]{2,20})", flat)
        if m:
            candidate = m.group(1).strip()
            # 排除明显不是船名的
            if candidate not in ("证书", "名称", "船舶"):
                ship_name = candidate
                warnings.append("船名是从文字中推断的，请核对：%s" % candidate)

    return ship_name, fields, warnings


def extract(path: str, known_ships: list[str]) -> ExtractResult:
    """完整流程：抽取文本 + 解析字段。"""
    result = ExtractResult(path=path)
    try:
        text, method, pages = extract_text(path)
    except Exception as e:
        result.error = str(e)
        return result

    result.text = text
    result.method = method
    result.pages = pages

    if method == "none":
        result.warnings.append(
            "无法读取文字（可能是纯图片且 OCR 未就绪）")

    try:
        name, fields, warns = parse_fields(text, known_ships)
        result.ship_name = name
        result.fields = fields
        result.warnings.extend(warns)
    except Exception as e:
        result.error = "解析失败：%s" % e

    return result


# ================================================================
# 方案 Y：文件名定类型/日期（主） + 内容补编号/签发日（辅） + 双向校验
# ================================================================

def build_cert_from_pdf(path: str, known_ships: list[str],
                        folder_name: str = "",
                        do_ocr: bool = True) -> dict:
    """综合「文件名 + 内容」生成一条证书数据（方案 Y）。

    优先级：
      · 证书类型：文件名（cert_naming，人工标注，最准）→ 内容兜底
      · 到期日：文件名有日期直接用 → 否则用内容抽
      · 编号 / 签发日 / 签发机关：内容抽取（文件无此信息）
      · 校验：内容识别出的类型若与文件名冲突，记录到 warnings，仍以文件名为准

    返回 dict（字段与 cert 表对应）：
        ship_name, cert_name(类型), category, issue_date, expire_date,
        cert_no, authority, source(字段来源说明), warnings(list)
    """
    from . import cert_naming

    out = {
        "path": path,
        "ship_name": "",
        "cert_name": "",
        "category": "",
        "issue_date": "",
        "expire_date": "",
        "cert_no": "",
        "authority": "",
        "source": "",
        "content_ok": False,
        "warnings": [],
    }
    fname = os.path.basename(path)

    # ---- 1) 文件名解析（主）
    info = cert_naming.parse_filename(fname, known_ships, folder_name)
    name_type = info.cert_type
    name_expire = info.expire_date
    name_ship = info.ship_name

    out["cert_name"] = name_type
    out["category"] = info.category or name_type
    out["expire_date"] = name_expire
    out["ship_name"] = name_ship

    # ---- 2) 内容抽取（辅）
    content_type = ""
    content_fields: dict = {}
    content_ship = ""
    if do_ocr:
        try:
            # 先用文字层（电子版）：抽得到足够文字就用全文，准确且快
            text, method, pages = "", "none", 0
            try:
                t_text, t_pages = _extract_text_pdf(path)
                if len(re.sub(r"\s", "", t_text)) >= max(20, t_pages * 20):
                    text, method, pages = t_text, "text", t_pages
            except Exception:
                pass
            if method != "text":
                # 扫描件：已知类型只需首页OCR（省时）；未知类型读全文
                if name_type:
                    text, method, pages = extract_text_first_page(path)
                else:
                    text, method, pages = extract_text(path)
            content_ship, content_fields, _ = parse_fields(text, known_ships)
            content_type = content_fields.get("cert_type", "")
            out["content_ok"] = bool(text) and method != "none"
        except Exception as e:
            out["warnings"].append("内容抽取失败：%s" % e)

    # ---- 3) 合并字段（文件名优先，内容补充）
    # 船名：文件名没有再用内容
    if not out["ship_name"] and content_ship:
        out["ship_name"] = content_ship

    # 类型：文件名没有才用内容
    if not out["cert_name"] and content_type:
        out["cert_name"] = content_type
        out["category"] = content_type

    # 类型冲突校验（文件名与内容不一致时提示）
    if name_type and content_type and name_type != content_type:
        out["warnings"].append(
            "类型校验：文件名=『%s』，内容识别=『%s』，以文件名为准"
            % (name_type, content_type))

    # 到期日：文件名没有才用内容
    if not out["expire_date"]:
        ce = content_fields.get("cert_valid_to", "")
        if ce:
            out["expire_date"] = ce
            out["source"] = "内容"

    # 签发日 / 编号 / 机关：只用内容补
    out["issue_date"] = content_fields.get("cert_issue_date", "")
    out["cert_no"] = (content_fields.get("cert_no")
                      or content_fields.get("class_cert_no")
                      or content_fields.get("survey_reg_no") or "")
    out["authority"] = content_fields.get("cert_authority", "")

    # 起始日（内容有就用）
    if content_fields.get("cert_valid_from"):
        out["issue_date"] = out["issue_date"] or content_fields["cert_valid_from"]

    # 来源说明
    if name_type and out["expire_date"] == name_expire:
        out["source"] = "文件名" if not content_type else "文件名+内容"
    out["source"] = out["source"] or ("内容" if out["content_ok"] else "")

    return out
