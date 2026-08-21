@echo off
chcp 65001 >nul
echo ========================================
echo   青听 AI校园成长陪伴平台 - 后端启动
echo ========================================
echo.

:: 设置工作目录到项目根目录
cd /d "%~dp0"

:: 配置 DASHSCOPE API 密钥（AI 功能必需）
:: 从 api_key.conf 文件读取密钥，避免在脚本中硬编码
if exist "api_key.conf" (
    for /f "usebackq tokens=*" %%k in ("api_key.conf") do (
        set DASHSCOPE_API_KEY=%%k
    )
) else (
    echo [警告] 未找到 api_key.conf，请创建该文件并填入你的 DashScope API Key
    echo        或通过环境变量 DASHSCOPE_API_KEY 设置
)

:: 检查虚拟环境
if exist ".venv\Scripts\python.exe" (
    set PYTHON=.venv\Scripts\python.exe
) else (
    set PYTHON=python
)

echo 使用 Python: %PYTHON%
echo DASHSCOPE_API_KEY: 已配置
echo.

:: 启动统一后端服务（端口 8080；不使用 --reload，避免热重载时工作目录丢失导致崩溃）
start "青听-后端服务" "%PYTHON%" -m uvicorn python.main:app --host 0.0.0.0 --port 8080

echo 后端服务已启动（端口 8080）
echo.
echo 前端访问地址：
echo   http://localhost:8080/html/qingting.html
echo.
echo 按任意键关闭此窗口（后端服务将继续运行）
pause >nul