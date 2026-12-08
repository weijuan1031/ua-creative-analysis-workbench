@echo off
chcp 65001 >nul
title RTX 3060 Remote Ollama + Qwen3-VL Setup

echo ============================================================
echo   RTX 3060 远程 Ollama + Qwen3-VL 一键部署脚本（备用引擎）
echo ============================================================
echo.

echo [1/5] 检测 NVIDIA 显卡与显存...
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>nul
echo.

echo [2/5] 写入局域网与 3060 显存保护环境变量（并清理旧版通配 OLLAMA_ORIGINS 配置）...
setx OLLAMA_HOST "0.0.0.0:11434" /M >nul 2>&1 || setx OLLAMA_HOST "0.0.0.0:11434" >nul
setx OLLAMA_NUM_PARALLEL "1" /M >nul 2>&1 || setx OLLAMA_NUM_PARALLEL "1" >nul
setx OLLAMA_MAX_LOADED_MODELS "1" /M >nul 2>&1 || setx OLLAMA_MAX_LOADED_MODELS "1" >nul
setx OLLAMA_FLASH_ATTENTION "1" /M >nul 2>&1 || setx OLLAMA_FLASH_ATTENTION "1" >nul
setx OLLAMA_KV_CACHE_TYPE "q8_0" /M >nul 2>&1 || setx OLLAMA_KV_CACHE_TYPE "q8_0" >nul

REM Remove any previously persisted wildcard OLLAMA_ORIGINS from both System and User registry hives
reg delete "HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Environment" /v OLLAMA_ORIGINS /f >nul 2>&1
reg delete "HKCU\Environment" /v OLLAMA_ORIGINS /f >nul 2>&1
reg query "HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Environment" /v OLLAMA_ORIGINS >nul 2>&1
if "%errorlevel%"=="0" (
  echo   [提示] 检测到系统级注册表仍残留旧 OLLAMA_ORIGINS，请右键以管理员身份运行本脚本一次以彻底清除！
)

set "OLLAMA_HOST=0.0.0.0:11434"
set "OLLAMA_ORIGINS="
set "OLLAMA_NUM_PARALLEL=1"
set "OLLAMA_MAX_LOADED_MODELS=1"
set "OLLAMA_FLASH_ATTENTION=1"
set "OLLAMA_KV_CACHE_TYPE=q8_0"
echo 完成（已保留 Ollama 默认跨站 Origin 防护，后端直连不受影响）。
echo.

echo [3/5] 防火墙放行仅限局域网子网（localsubnet）访问 TCP 11434 端口...
net session >nul 2>&1
if "%errorlevel%"=="0" (
  netsh advfirewall firewall delete rule name="Ollama Remote 11434" >nul 2>&1
  netsh advfirewall firewall add rule name="Ollama Remote 11434" dir=in action=allow protocol=TCP localport=11434 remoteip=localsubnet >nul 2>&1
  echo 完成。
) else (
  echo   [提示] 当前未以管理员身份运行，跳过防火墙修改（若需修改防火墙规则请右键以管理员身份运行）。
)
echo.

echo [4/5] 检查 Ollama 安装状态...
set "OLLAMA_BIN="
where ollama >nul 2>&1 && set "OLLAMA_BIN=ollama"
if "%OLLAMA_BIN%"=="" if exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" set "OLLAMA_BIN=%LOCALAPPDATA%\Programs\Ollama\ollama.exe"
if "%OLLAMA_BIN%"=="" (
  echo 未安装 Ollama，正在下载官方安装包 OllamaSetup.exe...
  curl -L -o "%TEMP%\OllamaSetup.exe" "https://ollama.com/download/OllamaSetup.exe"
  if exist "%TEMP%\OllamaSetup.exe" (
    echo 请在弹出的安装向导里点 Install 完成安装，装完后回到本窗口按任意键继续...
    start "" "%TEMP%\OllamaSetup.exe"
    pause
  ) else (
    echo 下载失败，请手动打开 https://ollama.com/download/windows 安装后重跑本脚本。
    pause
    exit /b 1
  )
  if exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" set "OLLAMA_BIN=%LOCALAPPDATA%\Programs\Ollama\ollama.exe"
)

if "%OLLAMA_BIN%"=="" (
  echo 仍未找到 ollama.exe，请重启一次命令行后再运行。
  pause
  exit /b 1
)

taskkill /F /IM "ollama app.exe" >nul 2>&1
taskkill /F /IM "ollama.exe" >nul 2>&1
timeout /t 2 /nobreak >nul
start "" /B "%OLLAMA_BIN%" serve
timeout /t 3 /nobreak >nul
echo.

echo [5/5] 选择要拉取的 Qwen3-VL 模型：
echo   1 = qwen3-vl:8b [推荐 12GB 显存 3060]
echo   2 = qwen3-vl:4b [推荐 8GB 显存 3060 或追求极速]
set /p MODEL_CHOICE="请输入 1 或 2（直接回车默认 1）: "
set "TARGET_MODEL=qwen3-vl:8b"
if "%MODEL_CHOICE%"=="2" set "TARGET_MODEL=qwen3-vl:4b"

echo.
echo 正在拉取 %TARGET_MODEL% ...
"%OLLAMA_BIN%" pull %TARGET_MODEL%
echo.

echo ============================================================
echo   部署完成！请把下面 IP 填到工作台「引擎设置 -> 备用 Ollama」中：
echo ============================================================
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /R /C:"IPv4"') do echo   局域网 IP:%%a
echo   端口: 11434
echo   模型名称: %TARGET_MODEL%
echo ============================================================
pause
