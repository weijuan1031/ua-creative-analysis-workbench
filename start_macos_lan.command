#!/bin/bash
set -e
cd "$(dirname "$0")"

PORT=8765
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8
export XIANJIAN_ALLOW_LAN=1
export XIANJIAN_WORKERS=4
export XIANJIAN_PORT=${PORT}
export XIANJIAN_ENABLE_BATCH=1

LAN_IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo "本机局域网IP")

if lsof -iTCP:${PORT} -sTCP:LISTEN -t >/dev/null 2>&1; then
  echo "正在重启为局域网 4 路并发模式..."
  kill $(lsof -iTCP:${PORT} -sTCP:LISTEN -t) 2>/dev/null || true
  sleep 1
fi

if [ ! -d ".venv" ]; then
  echo "[1/2] 首次运行：正在创建虚拟环境 .venv ..."
  python3 -m venv .venv
fi

NEED_DEPS=0
if [ ! -f ".venv/.deps_installed_v2" ] || [ ! -f ".venv/.reqs_snapshot.txt" ]; then
  NEED_DEPS=1
elif ! cmp -s "requirements.txt" ".venv/.reqs_snapshot.txt"; then
  NEED_DEPS=1
fi

if [ "$NEED_DEPS" = "1" ]; then
  echo "[2/2] 正在安装/同步 Python 依赖与 Playwright Chromium..."
  .venv/bin/pip install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple
  .venv/bin/pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
  .venv/bin/python -m playwright install chromium
  cp "requirements.txt" ".venv/.reqs_snapshot.txt"
  echo "ok" > ".venv/.deps_installed_v2"
fi

echo "===================================================================="
echo "  创意买量拉片工作台 · 局域网 4 路并发模式已启动（请勿关闭本窗口）"
echo "  [管理员本机配置地址] http://127.0.0.1:${PORT}"
echo "  [发给组员的内网地址] http://${LAN_IP}:${PORT}"
echo "===================================================================="

(sleep 1.5 && open "http://127.0.0.1:${PORT}") &
exec .venv/bin/python -X utf8 -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT}
