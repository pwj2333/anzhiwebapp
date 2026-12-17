#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
docker compose version
docker info >/dev/null
case "$(uname -m)" in
  x86_64|amd64) arch=amd64 ;;
  aarch64|arm64) arch=arm64 ;;
  *) echo "需要 Linux amd64 或 arm64 服务器" >&2; exit 1 ;;
esac
image="anzhiwebapp-linux-$arch.tar.gz"
if [[ -f "$image" ]]; then
  sha256sum -c "$image.sha256"
  docker load -i "$image"
else
  tmp=$(mktemp -d)
  trap 'rm -rf -- "$tmp"' EXIT
  base=https://github.com/pwj2333/anzhiwebapp/releases/latest/download
  (
    cd "$tmp"
    for file in "$image.sha256" "$image"; do
      curl -fSL --retry 3 "$base/$file" -o "$file"
    done
    sha256sum -c "$image.sha256"
    docker load -i "$image"
  )
fi
if [[ ! -e .deploy.env ]]; then
  uid=$(id -u)
  gid=$(id -g)
  if [[ "$uid" == 0 ]]; then uid=10001; gid=10001; fi
  key=$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')
  cat >.deploy.env <<EOF
APP_SECRET_KEY=$key
RUN_UID=$uid
RUN_GID=$gid
BIND_IP=${BIND_IP:-127.0.0.1}
HTTP_PORT=${HTTP_PORT:-8000}
APP_HTTPS_ONLY=${APP_HTTPS_ONLY:-0}
EOF
fi
chmod 600 .deploy.env
compose=(docker compose --env-file .deploy.env)
mkdir -p data
if [[ $(id -u) == 0 ]]; then
  owner="$(sed -n 's/^RUN_UID=//p' .deploy.env):$(sed -n 's/^RUN_GID=//p' .deploy.env)"
  [[ "$owner" =~ ^[0-9]+:[0-9]+$ ]]
  chown "$owner" data
  if [[ -f data/xiaoan.db ]]; then chown "$owner" data/xiaoan.db; fi
fi
"${compose[@]}" run --rm -T web python manage_user.py bootstrap
"${compose[@]}" up -d --wait --wait-timeout 90
echo "服务健康，监听地址为 $("${compose[@]}" port web 8000)"
if [[ -f data/initial-admin.txt ]]; then
  echo '查看初始账号和密码请执行 cat data/initial-admin.txt，保存后请删除此文件。'
fi
