"""网页服务与账号工具共用配置。环境变量优先于项目根目录的 .env。"""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

DB_BACKEND = os.getenv("APP_DB_BACKEND", "sqlite").lower()
DATABASE_URL = os.getenv("APP_DATABASE_URL", "")
if DB_BACKEND not in ("sqlite", "postgres") or (DB_BACKEND == "postgres" and not DATABASE_URL):
    raise ValueError("请检查 APP_DB_BACKEND 和 APP_DATABASE_URL")
SQLITE_PATH = ROOT / os.getenv("APP_SQLITE_PATH", "data/xiaoan.db")
UPLOAD_DIR = ROOT / os.getenv("APP_UPLOAD_DIR", str(SQLITE_PATH.parent / "attachments"))

SECRET_KEY = os.getenv("APP_SECRET_KEY", "")
HTTPS_ONLY = os.getenv("APP_HTTPS_ONLY", "0") == "1"
HOST = os.getenv("APP_HOST", "127.0.0.1")
PORT = int(os.getenv("APP_PORT", "8000"))
