@echo off
chcp 65001 >nul 2>&1
title 青听平台 - 后端服务

echo ========================================
echo   青听平台 - 正在启动后端服务...
echo ========================================
echo.

cd /d "%~dp0"

:: 检查Python是否安装
where python >nul 2>&1
if %errorlevel% neq 0 (
    echo [错误] 未找到Python，请先安装Python
    pause
    exit /b 1
)

:: 启动服务
echo [启动] 正在启动 uvicorn 服务器...
echo [地址] http://localhost:8080
echo [登录] http://localhost:8080/login.html
echo.
echo 按 Ctrl+C 停止服务
echo ----------------------------------------
echo.

python -m uvicorn python.main:app --host 0.0.0.0 --port 8080

pause
