#!/bin/bash
cd "$(dirname "$0")"

PORT=8765
URL="http://127.0.0.1:${PORT}"
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8
export XIANJIAN_ENABLE_BATCH=1

if lsof -iTCP:${PORT} -sTCP:LISTEN -t >/dev/null 2>&1; then
  echo "创意买量拉片工作台已在运行：${URL}"
  open "${URL}"
  exit 0
fi

echo "正在启动《仙侠 RPG 示例项目》创意买量拉片工作台 (${URL}) ..."
(sleep 1.5 && open "${URL}") &
exec .venv/bin/python -X utf8 -m uvicorn app.main:app --host 127.0.0.1 --port ${PORT}
