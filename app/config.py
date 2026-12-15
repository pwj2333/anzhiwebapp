# -*- coding: utf-8 -*-
"""路径与全局配置。

所有路径都相对项目根目录计算，因此整个文件夹可以任意拷贝。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

# app/config.py -> app -> 项目根
ROOT = Path(__file__).resolve().parent.parent

APP_NAME = "小安平台"
APP_VERSION = "0.1.0"

DATA_DIR = ROOT / "data"
IMPORT_DIR = ROOT / "imports"
TEMPLATE_DIR = ROOT / "templates"
LOG_DIR = ROOT / "logs"
BACKUP_DIR = ROOT / "backups"

DB_PATH = DATA_DIR / "xiaoan.db"

# 到期预警阈值（天）
EXPIRED_DAYS = 0      # < 0 视为已过期
RED_DAYS = 30         # 0 ~ 30 天：红色
YELLOW_DAYS = 90      # 31 ~ 90 天：黄色
# > 90 天：绿色

# 船队名单与别名仅存放在本地数据目录。
_fleet_file = DATA_DIR / "fleet.json"
FLEET = json.loads(_fleet_file.read_text(encoding="utf-8")) if _fleet_file.is_file() else {}
EXCLUDED_SHIPS = set(FLEET.get("excluded", []))
ACTIVE_SHIPS = set(FLEET.get("active", []))

# 窗口默认尺寸（适配常见笔记本屏幕，小于 1920 宽度）
WINDOW_WIDTH = 1180
WINDOW_HEIGHT = 760
WINDOW_MIN_WIDTH = 960
WINDOW_MIN_HEIGHT = 640


def ensure_dirs() -> None:
    """确保运行所需目录存在。"""
    for d in (DATA_DIR, IMPORT_DIR, TEMPLATE_DIR, LOG_DIR, BACKUP_DIR):
        d.mkdir(parents=True, exist_ok=True)


def setup_logging() -> None:
    """初始化日志：写到 logs/app.log，同时输出到控制台。"""
    import logging
    from logging.handlers import RotatingFileHandler

    ensure_dirs()
    logger = logging.getLogger()
    logger.setLevel(logging.INFO)

    if logger.handlers:
        return

    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    fh = RotatingFileHandler(
        LOG_DIR / "app.log", maxBytes=2 * 1024 * 1024, backupCount=3,
        encoding="utf-8",
    )
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    logger.addHandler(sh)
