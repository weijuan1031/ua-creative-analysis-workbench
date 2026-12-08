@echo off
chcp 65001 >nul
setlocal DisableDelayedExpansion
cd /d "%~dp0"
set "XJ_PORT=8765"
title 创意买量拉片工作台 · 停止后台常驻服务

echo ====================================================================
echo   创意买量拉片工作台 · 停止后台常驻服务
echo ====================================================================
echo.

set "FOUND=0"
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /R /C:":%XJ_PORT% .*LISTENING"') do (
  if not "%%p"=="0" (
    set "FOUND=1"
    echo 正在停止后台服务进程及子进程树 PID=%%p ...
    taskkill /F /T /PID %%p >nul 2>&1
  )
)

if "%FOUND%"=="1" timeout /t 1 /nobreak >nul

set "STILL_ALIVE=0"
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /R /C:":%XJ_PORT% .*LISTENING"') do (
  if not "%%p"=="0" set "STILL_ALIVE=1"
)

if "%STILL_ALIVE%"=="1" (
  echo.
  echo [错误] 停止失败：端口 %XJ_PORT% 的后台进程仍在运行！
  echo        原因：该服务之前是以「管理员身份」启动的，普通权限无法结束高权限进程。
  echo        解决：请右键本脚本，选择「以管理员身份运行」后再试。
  echo.
  pause
  exit /b 1
)

if exist "data\server_bg.pid" del /f /q "data\server_bg.pid" >nul 2>&1

if "%FOUND%"=="1" (
  echo [OK] 端口 %XJ_PORT% 的后台服务已彻底停止。
) else (
  echo [提示] 当前未检测到正在运行的 %XJ_PORT% 后台服务。
)

echo.
set "DEL_AUTO="
set /p "DEL_AUTO=是否同时取消「开机自动启动」？输入 Y 后回车取消，直接回车保留自启: "
if /i "%DEL_AUTO%"=="Y" (
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$lnk = Join-Path ([Environment]::GetFolderPath('Startup')) 'CreativeWorkbenchBG.lnk'; if (Test-Path $lnk) { Remove-Item -Force $lnk }" >nul 2>&1
  echo [OK] 已移除开机启动项（CreativeWorkbenchBG.lnk）。
) else (
  echo [提示] 已保留开机自动启动配置。
)

echo.
pause
