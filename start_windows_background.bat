@echo off
chcp 65001 >nul
setlocal DisableDelayedExpansion
cd /d "%~dp0"
set "XJ_DIR=%CD%"
set "XJ_PORT=8765"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "XIANJIAN_ENABLE_BATCH=1"
title 创意买量拉片工作台 · 一键无黑框后台常驻配置

echo ====================================================================
echo   创意买量拉片工作台 · 公司电脑一键无黑框后台常驻配置
echo ====================================================================
echo.

REM 0. Confirm script is placed in the project root directory
if not exist "app\main.py" (
  echo [错误] 未找到 app\main.py！
  echo 请把本脚本放到「ua-creative-analysis-workbench」文件夹里面（与 app 文件夹同级）后再运行。
  echo.
  pause
  exit /b 1
)

REM 1. Check Python & Windows virtualenv (.venv_win)
echo [1/6] 检查 Python 运行环境与虚拟环境...
set "NEED_DEPS=0"
if not exist ".venv_win\Scripts\python.exe" set "NEED_DEPS=1"
if not exist ".venv_win\Scripts\pythonw.exe" set "NEED_DEPS=1"
if not exist ".venv_win\.deps_installed_v2" set "NEED_DEPS=1"
if not exist ".venv_win\.reqs_snapshot.txt" set "NEED_DEPS=1"
if "%NEED_DEPS%"=="0" (
  fc /b "requirements.txt" ".venv_win\.reqs_snapshot.txt" >nul 2>&1
  if errorlevel 1 set "NEED_DEPS=1"
)
if "%NEED_DEPS%"=="0" (
  echo   [OK] 检测到已就绪且依赖同步的 .venv_win 环境，跳过重复安装。
  goto :step2_gen_runner
)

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
  echo [提示] 未检测到 Python 3.10+，正在尝试通过 Windows 官方 winget 安装 Python 3.11...
  winget install -e --id Python.Python.3.11 --accept-package-agreements --accept-source-agreements
  echo.
  echo 若刚刚完成 Python 安装，请关闭本窗口后重新运行一次本脚本！
  pause
  exit /b 1
)

if not exist ".venv_win\Scripts\python.exe" (
  echo   正在创建 Windows 独立虚拟环境 .venv_win ...
  %PY_CMD% -m venv .venv_win
  if errorlevel 1 (
    echo [错误] 创建虚拟环境失败，请确认 Python 安装完整。
    pause
    exit /b 1
  )
)

echo   正在安装/同步运行依赖与离线中文 OCR 引擎（国内镜像加速）...
".venv_win\Scripts\python.exe" -m pip install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple
".venv_win\Scripts\python.exe" -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
if errorlevel 1 (
  echo [错误] 依赖安装未完成，请检查网络连接后重试。
  pause
  exit /b 1
)
echo   正在初始化 Chromium 无头浏览器组件...
".venv_win\Scripts\python.exe" -m playwright install chromium
if errorlevel 1 (
  echo [错误] Chromium 浏览器组件安装失败（未写入完成标记），请检查网络后重新运行本脚本。
  pause
  exit /b 1
)
copy /y "requirements.txt" ".venv_win\.reqs_snapshot.txt" >nul 2>&1
echo ok > ".venv_win\.deps_installed_v2"

if not exist ".venv_win\Scripts\pythonw.exe" (
  echo [错误] 未找到 .venv_win\Scripts\pythonw.exe，无法无黑框后台启动。
  pause
  exit /b 1
)

:step2_gen_runner
echo [2/6] 生成无黑框后台启动程序 data\_bg_server.pyw ...
if not exist "data" mkdir "data"

>  "data\_bg_server.pyw" echo import os
>> "data\_bg_server.pyw" echo import sys
>> "data\_bg_server.pyw" echo import time
>> "data\_bg_server.pyw" echo import traceback
>> "data\_bg_server.pyw" echo from pathlib import Path
>> "data\_bg_server.pyw" echo.
>> "data\_bg_server.pyw" echo BASE_DIR = Path(__file__).resolve().parent.parent
>> "data\_bg_server.pyw" echo DATA_DIR = BASE_DIR / "data"
>> "data\_bg_server.pyw" echo DATA_DIR.mkdir(parents=True, exist_ok=True)
>> "data\_bg_server.pyw" echo LOG_FILE = DATA_DIR / "server_bg.log"
>> "data\_bg_server.pyw" echo PID_FILE = DATA_DIR / "server_bg.pid"
>> "data\_bg_server.pyw" echo.
>> "data\_bg_server.pyw" echo os.chdir(str(BASE_DIR))
>> "data\_bg_server.pyw" echo if str(BASE_DIR) not in sys.path:
>> "data\_bg_server.pyw" echo     sys.path.insert(0, str(BASE_DIR))
>> "data\_bg_server.pyw" echo.
>> "data\_bg_server.pyw" echo os.environ["XIANJIAN_ALLOW_LAN"] = "1"
>> "data\_bg_server.pyw" echo os.environ["XIANJIAN_WORKERS"] = "4"
>> "data\_bg_server.pyw" echo os.environ["XIANJIAN_PORT"] = "8765"
>> "data\_bg_server.pyw" echo os.environ["XIANJIAN_ENABLE_BATCH"] = "1"
>> "data\_bg_server.pyw" echo os.environ["PYTHONIOENCODING"] = "utf-8"
>> "data\_bg_server.pyw" echo os.environ["PYTHONUTF8"] = "1"
>> "data\_bg_server.pyw" echo.
>> "data\_bg_server.pyw" echo try:
>> "data\_bg_server.pyw" echo     if LOG_FILE.exists() and LOG_FILE.stat().st_size ^> 10485760:
>> "data\_bg_server.pyw" echo         bak = DATA_DIR / "server_bg.log.old"
>> "data\_bg_server.pyw" echo         if bak.exists():
>> "data\_bg_server.pyw" echo             bak.unlink()
>> "data\_bg_server.pyw" echo         LOG_FILE.rename(bak)
>> "data\_bg_server.pyw" echo except Exception:
>> "data\_bg_server.pyw" echo     pass
>> "data\_bg_server.pyw" echo.
>> "data\_bg_server.pyw" echo log_fp = open(LOG_FILE, "a", encoding="utf-8", buffering=1)
>> "data\_bg_server.pyw" echo sys.stdout = log_fp
>> "data\_bg_server.pyw" echo sys.stderr = log_fp
>> "data\_bg_server.pyw" echo try:
>> "data\_bg_server.pyw" echo     sys.stdin = open(os.devnull, "r")
>> "data\_bg_server.pyw" echo except Exception:
>> "data\_bg_server.pyw" echo     pass
>> "data\_bg_server.pyw" echo.
>> "data\_bg_server.pyw" echo PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
>> "data\_bg_server.pyw" echo print("===== [" + time.ctime() + "] Creative Workbench BG Server Started (PID=" + str(os.getpid()) + ") =====")
>> "data\_bg_server.pyw" echo.
>> "data\_bg_server.pyw" echo try:
>> "data\_bg_server.pyw" echo     import uvicorn
>> "data\_bg_server.pyw" echo     uvicorn.run(
>> "data\_bg_server.pyw" echo         "app.main:app",
>> "data\_bg_server.pyw" echo         host="0.0.0.0",
>> "data\_bg_server.pyw" echo         port=int(os.environ.get("XIANJIAN_PORT", "8765")),
>> "data\_bg_server.pyw" echo         log_level="info",
>> "data\_bg_server.pyw" echo         use_colors=False,
>> "data\_bg_server.pyw" echo     )
>> "data\_bg_server.pyw" echo except Exception:
>> "data\_bg_server.pyw" echo     traceback.print_exc()
>> "data\_bg_server.pyw" echo finally:
>> "data\_bg_server.pyw" echo     log_fp.flush()
>> "data\_bg_server.pyw" echo     log_fp.close()
echo   [OK] 后台启动程序已生成。

REM Harden sensitive credential/session files on Windows NTFS
if exist "data\config.json" (
  icacls "data\config.json" /inheritance:r /grant:r "%USERNAME%:F" "*S-1-5-18:F" >nul 2>&1
)
if exist "data\storage_state.json" (
  icacls "data\storage_state.json" /inheritance:r /grant:r "%USERNAME%:F" "*S-1-5-18:F" >nul 2>&1
)

REM 3. Prevent Windows from sleeping/hibernating while plugged in
echo [3/6] 配置电源策略（接通电源永不睡眠/休眠，息屏省电保留）...
powercfg /change standby-timeout-ac 0 >nul 2>&1
set "PWR_ERR1=%errorlevel%"
powercfg /change hibernate-timeout-ac 0 >nul 2>&1
set "PWR_ERR2=%errorlevel%"
if "%PWR_ERR1%"=="0" (
  echo   [OK] 已设置接通电源时永不睡眠/休眠（锁屏或自动息屏不影响服务）。
) else (
  echo   [提示] 电源策略修改被系统限制，请手动在「设置 - 电源和电池」里把接电睡眠改为「从不」。
)

REM 4. Open Windows Firewall for TCP 8765 restricted strictly to local LAN subnet (if running as Admin)
echo [4/6] 检查并配置仅限局域网子网的防火墙 TCP %XJ_PORT% 规则...
net session >nul 2>&1
if "%errorlevel%"=="0" (
  netsh advfirewall firewall delete rule name="CreativeWorkbench8765" >nul 2>&1
  netsh advfirewall firewall add rule name="CreativeWorkbench8765" dir=in action=allow protocol=TCP localport=%XJ_PORT% remoteip=localsubnet >nul 2>&1
  echo   [OK] 已以管理员身份放行本地子网（localsubnet）TCP %XJ_PORT% 入站规则。
) else (
  echo   [提示] 当前未以管理员身份运行，跳过防火墙修改。
  echo          若之前已放行过或同事已可访问，则无需处理；若打不开，请右键本脚本「以管理员身份运行」一次。
)

REM 5. Register auto-start on Windows login (with -X utf8 so UTF-8 mode is active at interpreter startup)
echo [5/6] 注册开机登录后自动无黑框启动（强制 UTF-8 模式）...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $lnk = Join-Path ([Environment]::GetFolderPath('Startup')) 'CreativeWorkbenchBG.lnk'; $s = $ws.CreateShortcut($lnk); $q = [char]34; $s.TargetPath = Join-Path $env:XJ_DIR '.venv_win\Scripts\pythonw.exe'; $s.Arguments = '-X utf8 ' + $q + (Join-Path $env:XJ_DIR 'data\_bg_server.pyw') + $q; $s.WorkingDirectory = $env:XJ_DIR; $s.WindowStyle = 7; $s.Description = 'Creative Workbench LAN Server (8765)'; $s.Save()" >nul 2>&1
if "%errorlevel%"=="0" (
  echo   [OK] 已写入开机启动项（CreativeWorkbenchBG.lnk），电脑重启登录后会自动后台拉起。
) else (
  echo   [提示] 自动创建开机启动项失败，可按 Win+R 输入 shell:startup，将 data\_bg_server.pyw 快捷方式拖入即可。
)

REM 6. Stop any existing listener on 8765 (verifying termination against UAC-elevated processes), then start silently
echo [6/6] 重启为无黑框后台常驻服务并校验连通性...
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /R /C:":%XJ_PORT% .*LISTENING"') do (
  if not "%%p"=="0" taskkill /F /T /PID %%p >nul 2>&1
)
timeout /t 1 /nobreak >nul

set "STILL_LISTENING=0"
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /R /C:":%XJ_PORT% .*LISTENING"') do (
  if not "%%p"=="0" set "STILL_LISTENING=1"
)
if "%STILL_LISTENING%"=="1" (
  echo.
  echo ====================================================================
  echo   [错误] 无法结束端口 %XJ_PORT% 上的旧后台进程！
  echo   原因：旧进程可能是以「管理员身份」启动的，普通权限无权关闭它。
  echo   解决：请右键本脚本，选择「以管理员身份运行」即可正常重启更新！
  echo ====================================================================
  echo.
  pause
  exit /b 1
)

start "" /D "%XJ_DIR%" "%XJ_DIR%\.venv_win\Scripts\pythonw.exe" -X utf8 "%XJ_DIR%\data\_bg_server.pyw"

".venv_win\Scripts\python.exe" -X utf8 -c "import sys,time,urllib.request; u='http://127.0.0.1:8765/api/meta'; op=urllib.request.build_opener(urllib.request.ProxyHandler({})); exec('for _ in range(15):\n try:\n  if op.open(u,timeout=2).status==200: sys.exit(0)\n except Exception:\n  time.sleep(1)\nsys.exit(1)')"
if errorlevel 1 (
  echo.
  echo ====================================================================
  echo   [错误] 后台服务 15 秒内未就绪，请查看最近日志定位原因：
  echo ====================================================================
  if exist "data\server_bg.log" (
    powershell -NoProfile -Command "Get-Content -Path 'data\server_bg.log' -Tail 25 -Encoding UTF8"
  ) else (
    echo   未生成 data\server_bg.log，请检查 .venv_win 环境是否完整。
  )
  echo.
  pause
  exit /b 1
)

echo.
echo ====================================================================
echo   [成功] 创意买量拉片工作台已在后台静默启动！（4 路并发 · 批量合集已启用）
echo --------------------------------------------------------------------
echo   [管理员本机配置入口]  http://127.0.0.1:%XJ_PORT%
echo   [发给组员的内网网址]：
setlocal EnableDelayedExpansion
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /R /C:"IPv4"') do (
  set "IP_RAW=%%a"
  set "IP_CLEAN=!IP_RAW: =!"
  echo     http://!IP_CLEAN!:%XJ_PORT%
)
endlocal
echo.
echo   [后台运行日志]  data\server_bg.log
echo   [停止后台服务]  如需停服请运行「stop_windows_background.bat」
echo --------------------------------------------------------------------
echo   现在可以放心关闭本提示窗口！
echo   桌面上不会再有黑框，锁屏/息屏不会断开，电脑重启登录后也会自动启动。
echo ====================================================================
echo.

start "" "http://127.0.0.1:%XJ_PORT%"
pause
