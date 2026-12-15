"""证书附件只写入归档目录。识别结果仅供管理员核对。"""
import logging
from pathlib import Path
import secrets
from threading import Lock

from fastapi import HTTPException
import pypdfium2 as pdfium

from app import pdf_extract
from . import config, db

MAX_SIZE = 10 * 1024 * 1024
# PDFium 的 API 不能从多个线程同时调用。
_pdf_lock = Lock()
log = logging.getLogger("uvicorn.error")


def archive(cert_id, upload):
    name = Path((upload.filename or "").replace("\\", "/")).name
    if not name.lower().endswith(".pdf") or len(name) > 200 or not name.isprintable():
        raise HTTPException(422, "请上传文件名不超过 200 个字符的 PDF")
    data = upload.file.read(MAX_SIZE + 1)
    if len(data) > MAX_SIZE:
        raise HTTPException(413, "PDF 不能超过 10 MB")
    if not data.startswith(b"%PDF-"):
        raise HTTPException(422, "文件不是 PDF")
    try:
        with _pdf_lock, pdfium.PdfDocument(data) as doc:
            if not len(doc):
                raise HTTPException(422, "PDF 没有页面")
            doc[0].get_size()
    except pdfium.PdfiumError as exc:
        raise HTTPException(422, "无法打开 PDF，请检查文件是否损坏或加密") from exc

    config.UPLOAD_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = config.UPLOAD_DIR / (secrets.token_hex(16) + ".pdf")
    file = path.open("xb")
    try:
        with file:
            file.write(data)
        db.execute("INSERT INTO cert_file(cert_id, file_name, stored_path) VALUES(?, ?, ?)",
                   (cert_id, name, path.name))
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return path


def suggestions(path):
    # ponytail: 网页只识别首页，整本扫描件需改为后台分批识别。
    try:
        with _pdf_lock, pdfium.PdfDocument(path) as doc:
            page = doc[0]
            text = page.get_textpage().get_text_bounded()
            if len(text.strip()) < 20 and pdf_extract.ensure_ocr_ready():
                import pytesseract
                scale = min(3, 3000 / max(page.get_size()))
                image = page.render(scale=scale).to_pil().copy()
            else:
                image = None
        if image is not None:
            text = pytesseract.image_to_string(image, lang="chi_sim+eng", timeout=20) or text
        _, fields, _ = pdf_extract.parse_fields(text[:30000], [])
        return {key: value for key, value in {
            "cert_no": fields.get("cert_no") or fields.get("class_cert_no") or fields.get("reg_no"),
            "authority": fields.get("cert_authority"),
            "issue_date": fields.get("cert_issue_date") or fields.get("cert_valid_from"),
            "expire_date": fields.get("cert_valid_to"),
        }.items() if isinstance(value, str) and 0 < len(value) <= 100}
    except Exception:
        log.exception("附件已保存，首页识别失败")
        return {}
