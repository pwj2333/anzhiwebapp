"""船舶档案平台网页版。"""
from datetime import date, datetime, timezone
import json
import logging
import secrets

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from starlette.datastructures import UploadFile
from starlette.middleware.sessions import SessionMiddleware

from . import attachments, auth, config, db

log = logging.getLogger("uvicorn.error")
if len(config.SECRET_KEY) < 32:
    raise RuntimeError("请先在 .env 设置 APP_SECRET_KEY，生成方法见 README.md")
db.init_web_tables()
if not db.query("SELECT id FROM web_user WHERE active=1 LIMIT 1"):
    log.warning("尚无可登录的账号，请执行 python manage_user.py add admin --role admin")

app = FastAPI(title="船舶档案平台", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SessionMiddleware, secret_key=config.SECRET_KEY, https_only=config.HTTPS_ONLY,
                   same_site="lax", max_age=8 * 3600)
templates = Jinja2Templates(directory=config.ROOT / "web" / "templates")


def current_user(request: Request):
    uid = request.session.get("uid")
    if uid:
        return db.query("SELECT id, username, role FROM web_user WHERE id=? AND active=1", (uid,), one=True)


def require_login(request: Request):
    user = current_user(request)
    if not user:
        raise HTTPException(303, headers={"Location": "/login"})
    return user


def require_admin(request: Request):
    user = require_login(request)
    if user["role"] != "admin":
        raise HTTPException(403, "仅管理员可操作")
    return user


async def checked_form(request: Request):
    length = request.headers.get("content-length")
    if length and (len(length) > 10 or not length.isdecimal() or int(length) > attachments.MAX_SIZE + 65536):
        raise HTTPException(413, "请求过大")
    async with request.form(max_files=1, max_fields=10) as form:
        token = form.get("csrf")
        expected = request.session.get("csrf")
        if not expected or not isinstance(token, str) or not token.isascii() or not secrets.compare_digest(token, expected):
            raise HTTPException(403, "页面已过期，请刷新后重试")
        yield form


@app.get("/")
def index(request: Request):
    return RedirectResponse("/ships" if current_user(request) else "/login")


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    request.session.setdefault("csrf", secrets.token_hex(24))
    return templates.TemplateResponse(request, "login.html", {"err": ""})


@app.post("/login")
def login_submit(request: Request, form=Depends(checked_form)):
    name, password = form.get("username"), form.get("password")
    if not isinstance(name, str) or not isinstance(password, str) or len(password.encode()) > 72:
        raise HTTPException(422, "请检查账号和密码")
    user = auth.authenticate(name.strip(), password)
    if not user:
        return templates.TemplateResponse(request, "login.html", {"err": "账号或密码错误"})
    request.session.clear()
    request.session.update(uid=user["id"], csrf=secrets.token_hex(24))
    return RedirectResponse("/ships", status_code=303)


@app.post("/logout")
def logout(request: Request, form=Depends(checked_form)):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@app.get("/ships", response_class=HTMLResponse)
def ships(request: Request, user=Depends(require_login)):
    rows = db.query("SELECT id, name, ship_type, gross_tonnage, call_sign, imo_no, reg_no, status FROM ship ORDER BY name")
    return templates.TemplateResponse(request, "ships.html", {"user": user, "ships": rows})


@app.get("/admin/users", response_class=HTMLResponse)
def admin_users(request: Request, user=Depends(require_admin)):
    users = db.query("SELECT username, display_name, role, active, created_at FROM web_user ORDER BY id")
    return templates.TemplateResponse(request, "admin_users.html", {
        "user": user, "users": users, "err": request.session.pop("user_error", ""),
        "msg": request.session.pop("user_message", "")})


@app.post("/admin/users/add")
def admin_users_add(request: Request, user=Depends(require_admin), form=Depends(checked_form)):
    name, display, password, role = (form.get(key, "") for key in ("username", "display_name", "password", "role"))
    if not all(isinstance(v, str) for v in (name, display, password, role)):
        raise HTTPException(422, "账号信息格式不正确")
    name, display = name.strip(), display.strip()
    if not name or len(name) > 40 or len(display) > 40 or role not in ("admin", "viewer"):
        request.session["user_error"] = "请检查用户名、显示名和角色，名称最长 40 个字符"
    elif len(password.strip()) < 12 or len(password.encode()) > 72:
        request.session["user_error"] = "密码至少 12 个字符，UTF-8 编码最多 72 字节"
    elif not auth.create_user(name, password, role=role, display_name=display):
        request.session["user_error"] = "账号已存在"
    else:
        log.info("创建账号 user_id=%s role=%s", user["id"], role)
        request.session["user_message"] = f"已创建账号：{name}"
    return RedirectResponse("/admin/users", status_code=303)


@app.get("/company", response_class=HTMLResponse)
@app.get("/ships/{ship_id}", response_class=HTMLResponse)
def ship_detail(request: Request, ship_id: int | None = None, user=Depends(require_login)):
    if ship_id is None:
        ship, condition, args = None, "c.ship_id IS NULL", ()
    else:
        ship = db.query("SELECT * FROM ship WHERE id=?", (ship_id,), one=True)
        if not ship:
            raise HTTPException(404, "船舶不存在")
        condition, args = "c.ship_id=?", (ship_id,)

    certs = db.query(f"SELECT c.* FROM cert c WHERE {condition} ORDER BY c.category, c.cert_name", args)
    files = db.query(f"""SELECT f.id, f.cert_id, f.file_name, f.expire_date FROM cert_file f
                        JOIN cert c ON c.id=f.cert_id WHERE {condition} ORDER BY f.id""", args)
    by_id = {}
    for c in certs:
        try:
            extra = json.loads(c.get("extra_json") or "{}")
        except (ValueError, TypeError):
            extra = {}
        c["extra"] = extra if isinstance(extra, dict) else {}
        by_id[c["id"]] = c["files"] = []
    for file in files:
        if file["cert_id"] in by_id:
            by_id[file["cert_id"]].append(file)
    review = request.session.pop("review", {})
    return templates.TemplateResponse(request, "ship_detail.html", {
        "user": user, "ship": ship, "certs": certs, "review": review,
        "is_admin": user["role"] == "admin"})


def certificate(cert_id: int):
    cert = db.query("SELECT * FROM cert WHERE id=?", (cert_id,), one=True)
    if not cert:
        raise HTTPException(404, "证书不存在")
    return cert


def back_to_cert(cert):
    page = "/company" if cert["ship_id"] is None else f"/ships/{cert['ship_id']}"
    return RedirectResponse(f"{page}#cert-{cert['id']}", status_code=303)


@app.post("/api/cert/{cert_id}/update")
def update_cert(cert_id: int, user=Depends(require_admin), form=Depends(checked_form)):
    cert = certificate(cert_id)
    values = {}
    for key in ("cert_no", "authority", "issue_date", "expire_date", "remark"):
        if key not in form:
            continue
        value = form[key]
        if not isinstance(value, str) or len(value) > (4000 if key == "remark" else 255):
            raise HTTPException(422, "字段过长或格式不正确")
        value = value.strip()
        if key.endswith("_date") and value:
            try:
                if date.fromisoformat(value).isoformat() != value:
                    raise ValueError
            except ValueError:
                raise HTTPException(422, "日期应为有效的 YYYY-MM-DD") from None
        values[key] = value
    if not values:
        raise HTTPException(422, "没有提交可编辑字段")
    if any(values.get(k, cert[k]) != cert[k] for k in ("issue_date", "expire_date")):
        issue = values.get("issue_date", cert["issue_date"])
        expiry = values.get("expire_date", cert["expire_date"])
        if issue and expiry and issue > expiry:
            raise HTTPException(422, "有效期不能早于发证日期")
    version = str(cert["updated_at"] or "")
    if form.get("version", version) != version:
        raise HTTPException(409, "证书已被更新，请刷新页面核对后重试")
    sets = ", ".join(f"{key}=?" for key in values)
    previous = cert["updated_at"]
    condition = "updated_at IS NULL" if previous is None else "updated_at=?"
    args = [*values.values(), datetime.now(timezone.utc).isoformat(), cert_id]
    if previous is not None:
        args.append(previous)
    changed = db.execute(f"UPDATE cert SET {sets}, updated_at=? WHERE id=? AND {condition}", args)
    if not changed:
        raise HTTPException(409, "证书已被更新，请刷新页面核对后重试")
    log.info("证书保存 user_id=%s cert_id=%s fields=%s", user["id"], cert_id, ",".join(values))
    return back_to_cert(cert)


@app.post("/api/cert/{cert_id}/upload")
def upload_cert(request: Request, cert_id: int, user=Depends(require_admin), form=Depends(checked_form)):
    cert = certificate(cert_id)
    upload = form.get("pdf")
    if not isinstance(upload, UploadFile):
        raise HTTPException(422, "请选择 PDF 文件")
    path = attachments.archive(cert_id, upload)
    log.info("证书附件归档 user_id=%s cert_id=%s", user["id"], cert_id)
    fields = attachments.suggestions(path)
    request.session["review"] = {"id": cert_id, "fields": fields}
    return back_to_cert(cert)


@app.get("/files/{file_id}")
def download_file(file_id: int, user=Depends(require_login)):
    row = db.query("SELECT stored_path, file_name FROM cert_file WHERE id=?", (file_id,), one=True)
    if row:
        path = (config.UPLOAD_DIR / row["stored_path"]).resolve()
        if path.is_relative_to(config.UPLOAD_DIR.resolve()) and path.suffix.lower() == ".pdf" and path.is_file():
            return FileResponse(path, filename=row["file_name"], media_type="application/pdf",
                                headers={"Cache-Control": "private, no-store"})
    raise HTTPException(404, "附件不存在")


@app.get("/health")
def health():
    try:
        db.check_schema()
    except Exception:
        log.exception("数据库检查失败")
        raise HTTPException(503, "数据库不可用") from None
    return {"ok": True}
