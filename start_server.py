import subprocess
import time
import sys

print("正在启动青听服务器...")

# 启动uvicorn
process = subprocess.Popen(
    [sys.executable, "-m", "uvicorn", "python.main:app", "--host", "0.0.0.0", "--port", "8080"],
    cwd=r"d:\qingting\huang\qingtingshiwu\qingting\huang",
    creationflags=subprocess.CREATE_NEW_CONSOLE
)

# 等待启动
time.sleep(5)

# 检查是否成功
try:
    import requests
    r = requests.get("http://localhost:8080/api/status", timeout=3)
    print(f"服务已启动! 状态: {r.status_code}")
    print(f"请访问: http://localhost:8080/login.html")
except:
    print("服务可能还在启动中，请稍等...")

input("按回车键停止服务...")
process.terminate()
