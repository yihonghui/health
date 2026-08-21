@echo off
REM ============================================================
REM  青听平台启动脚本
REM  公网部署前必须设置以下环境变量（或写入项目根目录 .env 文件）：
REM    DASHSCOPE_API_KEY=你的阿里云API Key
REM    SECRET_KEY=随机长字符串（至少32位）
REM    ENCRYPTION_KEY=Fernet密钥（python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"）
REM    CORS_ORIGINS=https://你的域名
REM    APP_ENV=production
REM    TREEHOLE_DEMO_USER_ID=0
REM ============================================================

cd /d "%~dp0"

if "%DASHSCOPE_API_KEY%"=="" (
    echo [警告] 未设置 DASHSCOPE_API_KEY，AI功能将使用本地兜底回复
)

python -m uvicorn main:app --host 127.0.0.1 --port 8080 --workers 1
