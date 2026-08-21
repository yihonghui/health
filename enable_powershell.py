"""启用 PowerShell 执行策略，并启动青听服务"""
import winreg
import os
import sys
import subprocess
import time
import webbrowser

def set_execution_policy():
    """通过注册表设置 PowerShell 执行策略为 RemoteSigned"""
    key_path = r"SOFTWARE\Microsoft\PowerShell\1\ShellIds\Microsoft.PowerShell"
    try:
        key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path)
        winreg.SetValueEx(key, "ExecutionPolicy", 0, winreg.REG_SZ, "RemoteSigned")
        winreg.CloseKey(key)
        print("✅ PowerShell 执行策略已设置为 RemoteSigned")
        return True
    except Exception as e:
        print(f"❌ 设置失败: {e}")
        return False

def start_server():
    """启动青听服务"""
    base_dir = r"d:\qingting\huang\qingtingshiwu\qingting\huang"
    os.chdir(base_dir)

    # 加载环境变量
    try:
        from dotenv import load_dotenv
        load_dotenv(os.path.join(base_dir, ".env"))
    except ImportError:
        pass

    print("\n" + "=" * 50)
    print("  青听平台 - 正在启动服务...")
    print("=" * 50)
    print()

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "python.main:app", "--host", "0.0.0.0", "--port", "8080"],
        cwd=base_dir
    )

    time.sleep(5)

    try:
        import urllib.request
        r = urllib.request.urlopen("http://localhost:8080/api/status", timeout=3)
        print(f"\n✅ 服务已成功启动! (状态码: {r.status})")
        print(f"\n📱 访问地址: http://localhost:8080/login.html")
        print(f"\n🔐 测试账号:")
        print(f"   学生: 20240101 / 123456")
        print(f"   辅导员: T001 / 123456")
        webbrowser.open("http://localhost:8080/login.html")
    except Exception:
        print(f"\n⚠️ 服务启动中，请稍后访问: http://localhost:8080/login.html")

    print("\n按 Ctrl+C 停止服务")
    try:
        proc.wait()
    except KeyboardInterrupt:
        print("\n正在停止服务...")
        proc.terminate()
        proc.wait()
        print("服务已停止")

if __name__ == "__main__":
    set_execution_policy()
    start_server()