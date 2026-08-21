import subprocess
import sys
import os
import time

os.chdir(r"d:\qingting\huang\qingtingshiwu\qingting\huang")

print("=" * 50)
print("  青听平台 - 正在启动服务...")
print("=" * 50)
print()

# 启动uvicorn
proc = subprocess.Popen(
    [sys.executable, "-m", "uvicorn", "python.main:app", "--host", "0.0.0.0", "--port", "8080"],
    cwd=r"d:\qingting\huang\qingtingshiwu\qingting\huang",
    creationflags=subprocess.CREATE_NEW_CONSOLE if hasattr(subprocess, 'CREATE_NEW_CONSOLE') else 0
)

# 等待启动
print("等待服务启动...")
time.sleep(5)

# 验证
try:
    import requests
    r = requests.get("http://localhost:8080/api/status", timeout=3)
    print(f"\n✅ 服务已成功启动!")
    print(f"   状态码: {r.status_code}")
    print(f"\n📱 请打开浏览器访问:")
    print(f"   http://localhost:8080/login.html")
    print(f"\n🔐 登录账号:")
    print(f"   学号: 20240102")
    print(f"   密码: 123456")
except Exception as e:
    print(f"\n⚠️ 服务可能还在启动中，请稍等几秒后刷新页面")

print("\n" + "=" * 50)
print("按回车键停止服务并退出...")
input()
proc.terminate()
