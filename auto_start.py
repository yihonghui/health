"""自动启动青听服务"""
import os
import sys
import subprocess
import time
import webbrowser

# 切换到项目目录
BASE_DIR = r"d:\qingting\huang\qingtingshiwu\qingting\huang"
os.chdir(BASE_DIR)

# 确保环境变量加载
from dotenv import load_dotenv
load_dotenv(os.path.join(BASE_DIR, ".env"))

print("=" * 50)
print("  青听平台 - 正在启动服务...")
print("=" * 50)
print()

# 启动 uvicorn
proc = subprocess.Popen(
    [sys.executable, "-m", "uvicorn", "python.main:app", "--host", "0.0.0.0", "--port", "8080"],
    cwd=BASE_DIR
)

# 等待服务启动
print("等待服务启动...")
time.sleep(5)

# 验证
try:
    import urllib.request
    r = urllib.request.urlopen("http://localhost:8080/api/status", timeout=3)
    print(f"\n✅ 服务已成功启动! (状态码: {r.status})")
    print(f"\n📱 请打开浏览器访问:")
    print(f"   http://localhost:8080/login.html")
    print(f"\n🔐 测试账号:")
    print(f"   学生: 20240101 / 123456")
    print(f"   辅导员: T001 / 123456")
    # 自动打开浏览器
    webbrowser.open("http://localhost:8080/login.html")
except Exception as e:
    print(f"\n⚠️ 服务启动中，请稍等几秒后刷新页面: http://localhost:8080/login.html")

print("\n" + "=" * 50)
print("按 Ctrl+C 停止服务")
try:
    proc.wait()
except KeyboardInterrupt:
    print("\n正在停止服务...")
    proc.terminate()
    proc.wait()
    print("服务已停止")