# -*- coding: utf-8 -*-
"""OCR 配置：统一管理 tesseract 路径与语言包。"""
import os
import shutil

TESSERACT_EXE = shutil.which("tesseract") or r"C:\Program Files\Tesseract-OCR\tesseract.exe"
SYS_TESSDATA = os.path.join(os.path.dirname(TESSERACT_EXE), "tessdata")

_conf = {"ready": False, "error": ""}


def project_tessdata_dir(app_dir: str) -> str:
    """项目内的 tessdata 目录（不需要管理员权限）。"""
    return os.path.join(app_dir, "tessdata")


def prepare(app_dir: str) -> bool:
    """准备 OCR 环境：把语言包汇集到项目 tessdata，并指定 exe。

    返回 True 表示可用。
    """
    try:
        tdir = os.environ.get("TESSDATA_PREFIX") or project_tessdata_dir(app_dir)
        os.makedirs(tdir, exist_ok=True)

        # 中文语言包可能在 app/ 根目录下（用户手动放的）
        chi_candidates = [
            os.path.join(app_dir, "chi_sim.traineddata"),
            os.path.join(app_dir, "tessdata", "chi_sim.traineddata"),
            os.path.join(SYS_TESSDATA, "chi_sim.traineddata"),
        ]
        chi_dst = os.path.join(tdir, "chi_sim.traineddata")
        if not os.path.exists(chi_dst):
            for c in chi_candidates:
                if os.path.exists(c):
                    shutil.copy(c, chi_dst)
                    break

        # 英文/方向语言包从系统目录借
        for name in ("eng.traineddata", "osd.traineddata"):
            dst = os.path.join(tdir, name)
            src = os.path.join(SYS_TESSDATA, name)
            if not os.path.exists(dst) and os.path.exists(src):
                shutil.copy(src, dst)

        if not os.path.exists(os.path.join(tdir, "chi_sim.traineddata")):
            _conf["error"] = "缺少 chi_sim.traineddata 中文语言包"
            return False

        os.environ["TESSDATA_PREFIX"] = tdir

        import pytesseract
        if os.path.exists(TESSERACT_EXE):
            pytesseract.pytesseract.tesseract_cmd = TESSERACT_EXE
        else:
            _conf["error"] = "找不到 Tesseract"
            return False

        _conf["ready"] = True
        _conf["error"] = ""
        return True
    except Exception as e:
        _conf["error"] = str(e)
        return False


def is_ready() -> bool:
    return _conf["ready"]


def error() -> str:
    return _conf["error"]
