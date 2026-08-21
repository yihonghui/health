import os
import sys
import subprocess
import time
import webbrowser

# 设置工作目录
work_dir = r"d:\qingting\huang\qingtingshiwu\qingting\huang"
os.chdir(work_dir)

print("=" * 50)
print("  青听平台 - 自动启动中...")
print("=" * 50)

# 启动uvicorn服务（后台运行）
print("\n[1/3] 正在启动后端服务...")
proc = subprocess.Popen(
    [sys.executable, "-m", "uvicorn", "python.main:app", "--host", "0.0.0.0", "--port", "8080"],
    cwd=work_dir,
    creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, 'CREATE_NO_WINDOW') else 0,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE
)

# 等待服务启动
print("[2/3] 等待服务启动（5秒）...")
time.sleep(5)

# 打开浏览器
print("[3/3] 正在打开浏览器...")
login_url = "http://localhost:8080/login.html"
webbrowser.open(login_url)

print("\n" + "=" * 50)
print("  ✅ 完成！")
print("=" * 50)
print(f"\n📱 登录页面已打开: {login_url}")
print(f"\n🔐 测试账号:")
print(f"   学号: 20240102")
print(f"   密码: 123456")
print(f"\n💡 提示: 关闭此窗口会停止服务")

# 保持运行
try:
    proc.wait()
except KeyboardInterrupt:
    proc.terminate()
    print("\n\n服务已停止")
