@echo off
chcp 65001 >nul
title Watchdog Launcher

echo 正在启动 Watchdog 服务...
echo 日志文件: %~dp0python\watchdog.log
echo.
echo 按 Ctrl+C 可停止 Watchdog
echo.

:: 使用 pythonw 在后台运行，不显示窗口
start /b pythonw "%~dp0python\watchdog.py"

echo Watchdog 已在后台启动
echo 可以通过任务管理器查看 pythonw.exe 进程
echo 或查看日志文件了解运行状态
echo.
pause
