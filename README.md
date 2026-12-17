# 船舶档案平台 · Linux 部署

适用于单机 SQLite、Python 3.10–3.12，推荐 Ubuntu 24.04 和 Python 3.12。网页提供船舶、公司及其他证书查询。管理员可编辑证书、上传 PDF。所有已登录用户都可以下载附件。

## Docker 一键部署（推荐）

GitHub Actions 在 main 更新时分别构建并测试 Linux amd64 和 arm64 镜像，通过后发布到 [Releases](https://github.com/pwj2333/anzhiwebapp/releases/latest)。服务器需要 Docker Engine、Docker Compose v2.20+、Bash、curl 和 sha256sum。请用同一账号在专用目录部署。

首次安装可以直接运行以下命令。已有业务库时，**先把数据库通过私有渠道放到当前目录的 data/xiaoan.db**，一起迁移已有的 data/attachments/ 和 data/fleet.json。没有数据库时会创建空库。网页没有导入历史台账的入口。

```bash
base=https://github.com/pwj2333/anzhiwebapp/releases/latest/download
curl -fsSL "$base/deploy.sh" -o deploy.sh && curl -fsSL "$base/compose.yaml" -o compose.yaml && bash deploy.sh
```

有部署包或已克隆代码时，在包含 compose.yaml 的目录执行 `bash deploy.sh` 即可。离线运行需将对应架构的 `anzhiwebapp-linux-amd64.tar.gz` 或 `anzhiwebapp-linux-arm64.tar.gz` 和同名的 `.sha256` 文件放到脚本旁。脚本优先使用本地镜像包，否则自动下载最新发布版，校验后导入并等待健康检查。

- 默认只监听服务器的 `127.0.0.1:8000`，可配合下方 Nginx 代理或 SSH 隧道使用。公司 VPN 内直接访问时，首次运行可指定 `BIND_IP=服务器内网IP bash deploy.sh`，浏览器打开 `http://服务器内网IP:8000`，仅允许可信网段访问。不要将 HTTP 端口直接暴露在公网。
- 首次无账号时执行 `cat data/initial-admin.txt` 查看用户名和随机密码，妥善保存后删除该文件。已有账号会保留原密码。管理员登录后可在「账号管理」创建只读用户和管理员。
- `.deploy.env` 保存密钥、运行用户和监听配置。修改 BIND_IP、HTTP_PORT 或 APP_HTTPS_ONLY 后执行 `docker compose --env-file .deploy.env up -d --wait`。通过 HTTPS 访问时启用 APP_HTTPS_ONLY=1。
- 账号工具示例为 `docker compose --env-file .deploy.env exec web python manage_user.py passwd admin`。查看日志使用 `docker compose --env-file .deploy.env logs --tail=100 web`。
- 更新前备份 data/ 和 .deploy.env。在线更新重新下载脚本和 compose.yaml，并移走旧镜像压缩包。离线更新替换为同一 Release 的四个文件。再次执行 `bash deploy.sh`，保留原目录、账号和密钥。请勿用初始库覆盖线上库。
- 容器以非 root 身份运行。普通用户部署时需有 data/ 及其内容的读写权限。root 首次部署默认使用 UID/GID 10001，迁入的附件目录也应允许该用户读写。

## Python 首次安装（不使用 Docker 时）

使用专用普通账号运行服务。以下命令假设项目在 `/srv/xiaoan`，运行账号为 `xiaoan`，该账号可在项目内创建虚拟环境和数据目录。仅安装系统依赖、管理系统服务和代理时需要 sudo。

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip tesseract-ocr nginx sqlite3
cd /srv/xiaoan
bash start.sh install
.venv/bin/python check_web.py
```

安装命令仅在缺少 `.env` 时生成带随机密钥的新文件。自检在本机随机端口运行，使用临时空库，结束后关闭。扫描件使用系统 Tesseract 和项目 `app/tessdata/` 内的中英文语言包。

### 配置和数据

- Git 仓库只包含程序和 OCR 语言包。需要历史档案时，请通过私有渠道将 `data/xiaoan.db`、可选的 `data/fleet.json` 和 `data/attachments/` 传到服务器。船队配置保存导入时使用的在营名单、排除名单和船名别名，网页查询直接读取数据库。
- 现有库先备份。首次启动前核对 `data/xiaoan.db` 是否为目标库。库文件不存在时自动创建空库，网页不会自动导入历史数据。**升级时保留服务器原有的 data 目录和 .env。**
- 服务和 `manage_user.py` 均读取项目根目录的 `.env`，进程环境变量优先。路径相对项目根目录解析。
- 默认使用 `APP_DB_BACKEND=sqlite`、`APP_SQLITE_PATH=./data/xiaoan.db`。附件目录默认是数据库同级的 `attachments/`，可用 `APP_UPLOAD_DIR` 指定。数据库和附件目录需要运行账号读写权限。
- 检查旧配置。使用 `APP_HOST=127.0.0.1`、`APP_PORT=8000`。已有 `.env` 中的 `APP_SECRET_KEY` 如为空或仍是模板值，运行 `python3 -c "import secrets; print(secrets.token_hex(32))"`，把结果保存至该变量。密钥应持久保存，变更后用户需重新登录。执行 `chmod 600 .env`。
- 如使用 PostgreSQL，另装 `psycopg2-binary`、设置 `APP_DB_BACKEND=postgres` 和 `APP_DATABASE_URL`，并预先导入兼容的业务表。服务只自动创建 PostgreSQL 账号表。下文备份方法适用于 SQLite。

### 账号和启动

首次部署没有预设账号。输入密码时不会回显，至少 12 个字符，UTF-8 编码最多 72 字节。旧库已存在管理员时使用 `passwd` 更新密码。

```bash
.venv/bin/python manage_user.py list
.venv/bin/python manage_user.py add admin --role admin
bash start.sh run
```

在服务器的另一个终端运行 `curl -fsS http://127.0.0.1:8000/health`。表结构可用时返回 `{"ok":true}`，数据库检查失败时返回 HTTP 503。还要登录核对船舶数量及证书内容，空库也可以通过健康检查。切换 systemd 前按 Ctrl+C 停止前台进程。

```bash
.venv/bin/python manage_user.py add viewer1 --role viewer
.venv/bin/python manage_user.py passwd admin
.venv/bin/python manage_user.py disable viewer1
.venv/bin/python manage_user.py enable viewer1
```

## 使用 systemd 和 HTTPS

推荐通过公司内网或 VPN 访问。浏览器经 HTTPS 访问时启用 `APP_HTTPS_ONLY=1`。下方服务配置已设置该值。本地 HTTP 测试时设为 0。应用仅监听回环地址，无需对外开放 8000。

保存为 `/etc/systemd/system/xiaoan.service`，按实际账号和路径调整。

```ini
[Unit]
Description=Ship archive
After=network.target

[Service]
User=xiaoan
WorkingDirectory=/srv/xiaoan
Environment=APP_HTTPS_ONLY=1
ExecStart=/srv/xiaoan/.venv/bin/python -m web.run_local
Restart=on-failure
UMask=0077
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```

在 Nginx 的 `http` 块中添加以下配置，替换域名与证书路径。上传单个文件上限为 10 MiB，代理额外留出表单空间。

```nginx
limit_req_zone $binary_remote_addr zone=ship_login:10m rate=10r/m;

server {
    listen 443 ssl;
    server_name ships.example.com;
    ssl_certificate /etc/ssl/ships/fullchain.pem;
    ssl_certificate_key /etc/ssl/ships/privkey.pem;
    client_max_body_size 11m;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-For $remote_addr;

    location = /login {
        limit_req zone=ship_login burst=10 nodelay;
        limit_req_status 429;
        proxy_pass http://127.0.0.1:8000;
    }
    location / {
        proxy_pass http://127.0.0.1:8000;
    }
}
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now xiaoan
sudo nginx -t && sudo systemctl reload nginx
sudo systemctl status xiaoan
sudo journalctl -u xiaoan -n 50
```

编辑与上传操作在服务日志中记录用户 ID、证书 ID。登录后检查列表、详情和“公司及其他证书”。新上传的 PDF 先归档，仅识别首页。管理员逐项核对后点击建议值，再点“保存修改”。识别失败时仍可下载原件和手动编辑。

## 备份与恢复

使用默认路径时，可将以下命令保存至运行账号的备份脚本并通过 cron 每日执行。目标目录应位于单独的受保护存储中。自定义数据路径时同步调整。附件采用追加写入，先备份数据库再复制附件。

```bash
set -eu
umask 077
cd /srv/xiaoan
test -f data/xiaoan.db
dest="/srv/backups/xiaoan/$(date +%Y%m%d-%H%M%S)"
mkdir -p "$dest"
sqlite3 data/xiaoan.db ".backup '$dest/xiaoan.db'"
test "$(sqlite3 "$dest/xiaoan.db" 'PRAGMA integrity_check')" = ok
if [ -d data/attachments ]; then cp -a data/attachments "$dest/"; fi
```

单独保管 `.env`。定期在隔离目录用备份库和对应附件演练登录、查询与下载。正式恢复前停止服务，保留当前库及附件副本，恢复整套数据后重新启动并验收。
