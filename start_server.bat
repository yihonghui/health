@echo off
chcp 65001 >nul
cd /d d:\qingting\huang\qingtingshiwu\qingting\huang

echo ================================================
echo    青听平台 - 正在启动服务...
echo ================================================
echo.

python -m uvicorn python.main:app --host 0.0.0.0 --port 8080
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo ❌ 启动失败，请确保已安装 Python 和 uvicorn
    pause
)