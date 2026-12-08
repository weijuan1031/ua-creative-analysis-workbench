@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"
set "XJ_PORT=8765"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "XIANJIAN_ALLOW_LAN=1"
set "XIANJIAN_WORKERS=4"
set "XIANJIAN_PORT=%XJ_PORT%"
set "XIANJIAN_ENABLE_BATCH=1"
title 创意买量拉片工作台 · 公司局域网 4 路并发主机服务

echo ====================================================================
echo   创意买量拉片工作台 · 公司电脑一键部署与局域网并发启动
echo ====================================================================
echo.

REM 1. Check Python 3.10+
set "PY_CMD="
where python >nul 2>&1 && (
  python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set "PY_CMD=python"
)
if "%PY_CMD%"=="" (
  where py >nul 2>&1 && (
    py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set "PY_CMD=py -3"
  )
)

if "%PY_CMD%"=="" (
  echo [提示] 未检测到 Python 3.10+，正在尝试通过 Windows 官方 winget 自动安装 Python 3.11...
  winget install -e --id Python.Python.3.11 --accept-package-agreements --accept-source-agreements
  echo.
  echo 若刚刚完成 Python 安装，请关闭本窗口后重新双击运行一次即可继续！
  pause
  exit /b 1
)

REM 2. Create Windows-dedicated virtualenv (.venv_win) so Mac .venv never conflicts
if not exist ".venv_win\Scripts\python.exe" (
  echo [1/4] 首次运行：正在创建 Windows 独立运行环境 .venv_win ...
  %PY_CMD% -m venv .venv_win
  if errorlevel 1 (
    echo [错误] 创建虚拟环境失败，请确认 Python 安装完整。
    pause
    exit /b 1
  )
)

set "NEED_DEPS=0"
if not exist ".venv_win\.deps_installed_v2" set "NEED_DEPS=1"
if not exist ".venv_win\.reqs_snapshot.txt" set "NEED_DEPS=1"
if "%NEED_DEPS%"=="0" (
  fc /b "requirements.txt" ".venv_win\.reqs_snapshot.txt" >nul 2>&1
  if errorlevel 1 set "NEED_DEPS=1"
)

if "%NEED_DEPS%"=="1" (
  echo [2/4] 正在安装/同步运行依赖与离线中文 OCR 引擎（国内镜像加速）...
  ".venv_win\Scripts\python.exe" -m pip install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple
  ".venv_win\Scripts\python.exe" -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
  if errorlevel 1 (
    echo [错误] Python 依赖安装未完成，请检查公司网络连接后重新双击本脚本。
    pause
    exit /b 1
  )
  echo [2.5/4] 正在初始化 Chromium 无头浏览器组件（供 MKT / 抖音抓片使用）...
  ".venv_win\Scripts\python.exe" -m playwright install chromium
  if errorlevel 1 (
    echo [错误] Chromium 浏览器组件安装失败（未写入完成标记），请检查网络后重新运行本脚本。
    pause
    exit /b 1
  )
  copy /y "requirements.txt" ".venv_win\.reqs_snapshot.txt" >nul 2>&1
  echo ok > ".venv_win\.deps_installed_v2"
)

REM 3. Harden sensitive local credential/session files on Windows NTFS
if exist "data\config.json" (
  icacls "data\config.json" /inheritance:r /grant:r "%USERNAME%:F" "*S-1-5-18:F" >nul 2>&1
)
if exist "data\storage_state.json" (
  icacls "data\storage_state.json" /inheritance:r /grant:r "%USERNAME%:F" "*S-1-5-18:F" >nul 2>&1
)

REM 4. Open Windows Firewall for TCP 8765 restricted strictly to local LAN subnet
echo [3/4] 检查并配置仅限公司局域网子网的 TCP %XJ_PORT% 防火墙规则...
net session >nul 2>&1
if "%errorlevel%"=="0" (
  netsh advfirewall firewall delete rule name="CreativeWorkbench8765" >nul 2>&1
  netsh advfirewall firewall add rule name="CreativeWorkbench8765" dir=in action=allow protocol=TCP localport=%XJ_PORT% remoteip=localsubnet >nul 2>&1
  echo   [OK] 已放行本地局域网子网（localsubnet）访问 TCP %XJ_PORT%。
) else (
  echo   [提示] 当前未以管理员身份运行，跳过防火墙修改（若同事无法访问请右键以管理员运行一次）。
)

echo.
echo ====================================================================
echo   服务启动就绪！（请保持本黑色窗口最小化常驻，切勿关闭）
echo --------------------------------------------------------------------
echo   [管理员本机配置入口]  http://127.0.0.1:%XJ_PORT%
echo     ^> 默认优先使用 Gemini API 引擎（不消耗 GPT 额度），可在 127.0.0.1:%XJ_PORT% 配置
echo     ^> 请先在这台电脑浏览器里点一次「配置 MKT 拉片 -^> 主机一键登录 MKT」
echo.
echo   [发给组里同事的内网共享网址（4 路真并发 · 批量合集 · 好素材库）]：
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /R /C:"IPv4"') do (
  set "IP_RAW=%%a"
  set "IP_CLEAN=!IP_RAW: =!"
  echo     http://!IP_CLEAN!:%XJ_PORT%
)
echo ====================================================================
echo.

start "" "http://127.0.0.1:%XJ_PORT%"
".venv_win\Scripts\python.exe" -X utf8 -m uvicorn app.main:app --host 0.0.0.0 --port %XJ_PORT%
pause
