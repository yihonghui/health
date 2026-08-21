import socket
import subprocess
import time
import os
import sys
import signal
import logging
from datetime import datetime

# 配置
HOST = "127.0.0.1"
PORT = 8080
CHECK_INTERVAL = 10  # 秒
MAX_RESTART_ATTEMPTS = 10
RESTART_COOLDOWN = 5  # 秒
WORKING_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(WORKING_DIR, "watchdog.log")

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)


def is_port_listening(host, port, timeout=2):
    """检查端口是否在监听"""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        result = sock.connect_ex((host, port))
        sock.close()
        return result == 0
    except Exception as e:
        logger.error(f"检查端口时出错: {e}")
        return False


def kill_process_on_port(port):
    """杀死占用指定端口的进程"""
    try:
        # 使用 netstat 查找占用端口的进程
        result = subprocess.run(
            f'netstat -ano | findstr :{port}',
            shell=True,
            capture_output=True,
            text=True,
            encoding="gbk"
        )

        pids = set()
        for line in result.stdout.strip().split("\n"):
            if f":{port}" in line and "LISTENING" in line:
                parts = line.split()
                if parts:
                    pid = parts[-1]
                    if pid.isdigit():
                        pids.add(int(pid))

        for pid in pids:
            try:
                # 先尝试优雅终止
                subprocess.run(f"taskkill /PID {pid} /T /F", shell=True, capture_output=True)
                logger.info(f"已终止进程 PID: {pid}")
            except Exception as e:
                logger.error(f"终止进程 PID {pid} 失败: {e}")

        return len(pids) > 0
    except Exception as e:
        logger.error(f"查找端口进程时出错: {e}")
        return False


def start_uvicorn():
    """启动 uvicorn 服务器"""
    try:
        cmd = [
            sys.executable, "-m", "uvicorn",
            "main:app",
            "--host", HOST,
            "--port", str(PORT),
            "--workers", "1"
        ]

        process = subprocess.Popen(
            cmd,
            cwd=WORKING_DIR,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW
        )

        logger.info(f"Uvicorn 服务器已启动, PID: {process.pid}")
        return process
    except Exception as e:
        logger.error(f"启动 Uvicorn 失败: {e}")
        return None


def check_server_health():
    """检查服务器是否健康运行"""
    if not is_port_listening(HOST, PORT):
        return False

    # 可选: 发送 HTTP 请求检查响应
    try:
        import urllib.request
        url = f"http://{HOST}:{PORT}/"
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=3) as response:
            return response.status == 200 or response.status == 404
    except Exception:
        # 如果 HTTP 请求失败但端口在监听，可能服务器还在启动中
        # 给一些时间让它完全启动
        return is_port_listening(HOST, PORT)


def main():
    """主监控循环"""
    logger.info("=" * 50)
    logger.info("Watchdog 启动")
    logger.info(f"监控端口: {HOST}:{PORT}")
    logger.info(f"检查间隔: {CHECK_INTERVAL} 秒")
    logger.info(f"最大重启次数: {MAX_RESTART_ATTEMPTS}")
    logger.info(f"重启冷却时间: {RESTART_COOLDOWN} 秒")
    logger.info("=" * 50)

    server_process = None
    restart_count = 0
    running = True

    def signal_handler(signum, frame):
        nonlocal running
        logger.info("收到停止信号，正在优雅关闭...")
        running = False

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    # 首次启动服务器
    logger.info("首次启动 Uvicorn 服务器...")
    server_process = start_uvicorn()
    if server_process:
        logger.info(f"服务器进程已启动，PID: {server_process.pid}")
        # 等待服务器启动
        time.sleep(3)
    else:
        logger.error("无法启动服务器进程")

    while running:
        try:
            # 检查服务器是否健康
            if check_server_health():
                logger.debug("服务器运行正常")
                restart_count = 0  # 重置重启计数
            else:
                logger.warning("服务器无响应或已崩溃!")

                # 检查进程是否还在运行
                if server_process and server_process.poll() is not None:
                    logger.info(f"服务器进程已退出，退出码: {server_process.returncode}")

                # 尝试重启
                if restart_count >= MAX_RESTART_ATTEMPTS:
                    logger.error(f"已达到最大重启次数 ({MAX_RESTART_ATTEMPTS})，放弃重启")
                    logger.error("请手动检查服务器问题")
                    break

                restart_count += 1
                logger.info(f"尝试重启服务器 ({restart_count}/{MAX_RESTART_ATTEMPTS})...")

                # 杀死可能残留的进程
                kill_process_on_port(PORT)

                # 冷却时间
                time.sleep(RESTART_COOLDOWN)

                # 重新启动
                server_process = start_uvicorn()
                if server_process:
                    logger.info(f"服务器重启成功，新 PID: {server_process.pid}")
                    time.sleep(3)  # 等待启动
                else:
                    logger.error("重启失败")

            time.sleep(CHECK_INTERVAL)

        except KeyboardInterrupt:
            logger.info("收到 Ctrl+C，正在关闭...")
            running = False
        except Exception as e:
            logger.error(f"监控循环出错: {e}")
            time.sleep(CHECK_INTERVAL)

    # 清理
    logger.info("正在关闭服务器...")
    if server_process and server_process.poll() is None:
        try:
            server_process.terminate()
            server_process.wait(timeout=5)
            logger.info("服务器已正常关闭")
        except subprocess.TimeoutExpired:
            logger.warning("服务器未响应终止信号，强制关闭...")
            server_process.kill()
            server_process.wait()
        except Exception as e:
            logger.error(f"关闭服务器时出错: {e}")

    logger.info("Watchdog 已停止")
    logger.info("=" * 50)


if __name__ == "__main__":
    main()
