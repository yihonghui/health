# ============================================================
#  青听平台启动脚本
#  公网部署前必须设置以下环境变量（或写入项目根目录 .env 文件）：
#    $env:DASHSCOPE_API_KEY = "你的阿里云API Key"
#    $env:SECRET_KEY = "随机长字符串（至少32位）"
#    $env:ENCRYPTION_KEY = "Fernet密钥"
#    $env:CORS_ORIGINS = "https://你的域名"
#    $env:APP_ENV = "production"
#    $env:TREEHOLE_DEMO_USER_ID = "0"
# ============================================================

Set-Location $PSScriptRoot

if (-not $env:DASHSCOPE_API_KEY) {
    Write-Host "[警告] 未设置 DASHSCOPE_API_KEY，AI功能将使用本地兜底回复" -ForegroundColor Yellow
}

python -m uvicorn main:app --host 127.0.0.1 --port 8080 --workers 1
