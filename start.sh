#!/usr/bin/env bash
# bash start.sh install 安装环境，bash start.sh run 运行服务。
set -euo pipefail
cd "$(dirname "$0")"
umask 077

if [[ "${1:-}" == install || ! -x .venv/bin/python ]]; then
  "${PYTHON:-python3}" -m venv .venv
  .venv/bin/python -m pip install -r requirements.txt
fi

if [[ ! -e .env ]]; then
  .venv/bin/python - <<'PY'
from pathlib import Path
import secrets
with Path(".env").open("x", encoding="utf-8") as file:
    template = Path("env.example").read_text(encoding="utf-8")
    file.write(template.replace("APP_SECRET_KEY=\n", f"APP_SECRET_KEY={secrets.token_hex(32)}\n"))
PY
  echo "已生成 .env，请妥善保存。"
fi
if ! command -v tesseract >/dev/null; then
  echo "未发现 Tesseract，扫描件无法识别，仍可上传和下载 PDF。" >&2
fi
if [[ "${1:-}" == install ]]; then
  echo "首次部署请创建管理员：.venv/bin/python manage_user.py add admin --role admin"
  exit 0
fi
exec .venv/bin/python -m web.run_local
