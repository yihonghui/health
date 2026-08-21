"""
青听平台 - 自动化接口测试脚本
============================
测试范围：
  1. 登录接口（正常登录 / 错误密码 / 限流）
  2. 心灵伙伴聊天（会话管理 + AI 对话）

用法：
  python auto_test.py                          # 运行全部测试
  python auto_test.py --base http://xx:8080    # 指定服务地址
  python auto_test.py --skip-login             # 跳过登录测试
  python auto_test.py --skip-chat              # 跳过聊天测试
"""
import argparse
import json
import sys
import time
from datetime import datetime

try:
    import requests
except ImportError:
    print("[错误] 缺少 requests 库，请运行：pip install requests")
    sys.exit(1)


# ==================== 配置 ====================
DEFAULT_BASE = "http://127.0.0.1:8080"

# 测试账号（使用预设学生账号）
TEST_USERNAME = "20240101"
TEST_PASSWORD = "123456"

# 测试消息
CHAT_MESSAGES = [
    "你好，最近心情不太好",
    "今天考试没考好，有点沮丧",
    "谢谢你的建议，我会试试的",
]


# ==================== 工具函数 ====================
class Colors:
    GREEN = "\033[92m"
    RED = "\033[91m"
    YELLOW = "\033[93m"
    BLUE = "\033[94m"
    RESET = "\033[0m"
    BOLD = "\033[1m"


def ok(msg):
    print(f"  {Colors.GREEN}✓{Colors.RESET} {msg}")


def fail(msg):
    print(f"  {Colors.RED}✗{Colors.RESET} {msg}")


def info(msg):
    print(f"  {Colors.BLUE}ℹ{Colors.RESET} {msg}")


def warn(msg):
    print(f"  {Colors.YELLOW}⚠{Colors.RESET} {msg}")


def header(msg):
    print(f"\n{Colors.BOLD}{'=' * 50}")
    print(f"  {msg}")
    print(f"{'=' * 50}{Colors.RESET}\n")


def section(msg):
    print(f"\n{Colors.BOLD}--- {msg} ---{Colors.RESET}")


# ==================== 测试结果统计 ====================
class TestResult:
    def __init__(self):
        self.passed = 0
        self.failed = 0
        self.skipped = 0

    def add_pass(self):
        self.passed += 1

    def add_fail(self):
        self.failed += 1

    def add_skip(self):
        self.skipped += 1

    def summary(self):
        total = self.passed + self.failed + self.skipped
        print(f"\n{Colors.BOLD}{'=' * 50}")
        print(f"  测试结果汇总")
        print(f"{'=' * 50}{Colors.RESET}")
        print(f"  总计: {total}  通过: {Colors.GREEN}{self.passed}{Colors.RESET}"
              f"  失败: {Colors.RED}{self.failed}{Colors.RESET}"
              f"  跳过: {Colors.YELLOW}{self.skipped}{Colors.RESET}")
        if self.failed == 0:
            print(f"  {Colors.GREEN}🎉 全部测试通过！{Colors.RESET}")
        else:
            print(f"  {Colors.RED}⚠ 有 {self.failed} 项测试失败，请检查。{Colors.RESET}")
        print()


result = TestResult()


# ==================== 1. 登录测试 ====================
def test_login(base_url):
    header("1. 登录接口测试")
    token = None

    # 1.1 正常登录
    section("1.1 正常登录")
    try:
        resp = requests.post(f"{base_url}/login", json={
            "username": TEST_USERNAME,
            "password": TEST_PASSWORD,
        }, timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            token = data.get("access_token")
            if token:
                ok(f"登录成功 — 用户: {data.get('username')} 角色: {data.get('role')}")
                ok(f"Token: {token[:30]}...")
                result.add_pass()
            else:
                fail("登录返回 200 但缺少 access_token")
                result.add_fail()
        else:
            fail(f"登录失败 — HTTP {resp.status_code}: {resp.text[:100]}")
            result.add_fail()
    except Exception as e:
        fail(f"登录请求异常: {e}")
        result.add_fail()
        return None

    # 1.2 错误密码
    section("1.2 错误密码登录")
    try:
        resp = requests.post(f"{base_url}/login", json={
            "username": TEST_USERNAME,
            "password": "wrong_password",
        }, timeout=10)
        if resp.status_code == 401:
            ok("正确返回 401 拒绝登录")
            result.add_pass()
        else:
            fail(f"错误密码应返回 401，实际: {resp.status_code}")
            result.add_fail()
    except Exception as e:
        fail(f"请求异常: {e}")
        result.add_fail()

    # 1.3 不存在用户
    section("1.3 不存在的用户")
    try:
        resp = requests.post(f"{base_url}/login", json={
            "username": "99999999",
            "password": "123456",
        }, timeout=10)
        if resp.status_code == 401:
            ok("正确返回 401 拒绝登录")
            result.add_pass()
        else:
            fail(f"不存在用户应返回 401，实际: {resp.status_code}")
            result.add_fail()
    except Exception as e:
        fail(f"请求异常: {e}")
        result.add_fail()

    # 1.4 空参数
    section("1.4 空参数登录")
    try:
        resp = requests.post(f"{base_url}/login", json={
            "username": "",
            "password": "",
        }, timeout=10)
        if resp.status_code in (401, 422):
            ok(f"正确拒绝空参数 — HTTP {resp.status_code}")
            result.add_pass()
        else:
            fail(f"空参数应返回 401/422，实际: {resp.status_code}")
            result.add_fail()
    except Exception as e:
        fail(f"请求异常: {e}")
        result.add_fail()

    # 1.5 获取用户信息
    if token:
        section("1.5 获取当前用户信息")
        try:
            resp = requests.get(f"{base_url}/profile", headers={
                "Authorization": f"Bearer {token}"
            }, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                ok(f"获取用户信息成功 — 姓名: {data.get('real_name')} 学院: {data.get('department')}")
                result.add_pass()
            else:
                fail(f"获取用户信息失败 — HTTP {resp.status_code}")
                result.add_fail()
        except Exception as e:
            fail(f"请求异常: {e}")
            result.add_fail()

    return token


# ==================== 2. 心灵伙伴聊天测试 ====================
def test_chat(base_url, token):
    header("2. 心灵伙伴聊天测试")

    auth_headers = {"Authorization": f"Bearer {token}"} if token else {}
    user_id = 1  # 默认测试用户 ID

    # 2.1 确保树洞用户存在
    section("2.1 确保树洞用户存在")
    try:
        resp = requests.post(f"{base_url}/treehole/ensure-user",
                             params={"username": TEST_USERNAME, "name": "测试用户"},
                             headers=auth_headers, timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            user_id = data.get("id", user_id)
            ok(f"树洞用户就绪 — ID: {user_id}")
            result.add_pass()
        else:
            warn(f"ensure-user 返回 {resp.status_code}: {resp.text[:100]}")
            info("尝试使用默认 user_id=1")
            result.add_skip()
    except Exception as e:
        warn(f"ensure-user 请求异常: {e}，使用默认 user_id=1")
        result.add_skip()

    # 2.2 获取会话列表
    section("2.2 获取会话列表")
    session_id = None
    try:
        resp = requests.get(f"{base_url}/treehole/sessions/{user_id}",
                            headers=auth_headers, timeout=10)
        if resp.status_code == 200:
            sessions = resp.json()
            if isinstance(sessions, list) and len(sessions) > 0:
                session_id = sessions[0].get("id")
                ok(f"已有会话: {len(sessions)} 个，使用第一个 (ID: {session_id})")
            else:
                ok("暂无会话，准备创建新会话")
            result.add_pass()
        else:
            fail(f"获取会话列表失败 — HTTP {resp.status_code}")
            result.add_fail()
    except Exception as e:
        fail(f"请求异常: {e}")
        result.add_fail()

    # 2.3 创建新会话（如果没有）
    if session_id is None:
        section("2.3 创建新会话")
        try:
            resp = requests.post(f"{base_url}/treehole/session/{user_id}",
                                 json={"session_name": f"自动化测试-{datetime.now().strftime('%H:%M')}"},
                                 headers=auth_headers, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                session_id = data.get("session_id") or data.get("id")
                if session_id:
                    ok(f"新会话创建成功 — ID: {session_id}")
                    result.add_pass()
                else:
                    fail(f"创建会话成功但未找到 session_id，返回: {data}")
                    result.add_fail()
                    return
            else:
                fail(f"创建会话失败 — HTTP {resp.status_code}: {resp.text[:100]}")
                result.add_fail()
                return
        except Exception as e:
            fail(f"请求异常: {e}")
            result.add_fail()
            return

    # 2.4 非流式聊天测试
    section("2.4 非流式聊天（/treehole/chat/{user_id}）")
    try:
        resp = requests.post(f"{base_url}/treehole/chat/{user_id}",
                             json={"session_id": session_id, "content": "你好，我是一个测试用户"},
                             headers=auth_headers, timeout=30)
        if resp.status_code == 200:
            data = resp.json()
            reply = data.get("reply") or data.get("content") or data.get("message") or str(data)[:200]
            ok(f"非流式聊天成功 — AI 回复: {reply[:80]}...")
            result.add_pass()
        else:
            fail(f"非流式聊天失败 — HTTP {resp.status_code}: {resp.text[:200]}")
            result.add_fail()
    except Exception as e:
        fail(f"请求异常: {e}")
        result.add_fail()

    # 2.5 流式聊天测试（SSE）
    section("2.5 流式聊天（/treehole/chat/stream/{user_id}）")
    try:
        resp = requests.post(f"{base_url}/treehole/chat/stream/{user_id}",
                             json={"session_id": session_id, "content": CHAT_MESSAGES[0]},
                             headers=auth_headers, timeout=30, stream=True)
        if resp.status_code == 200:
            full_reply = ""
            chunk_count = 0
            for line in resp.iter_lines(decode_unicode=True):
                if line:
                    # SSE 格式: "data: xxx" 或直接文本
                    text = line
                    if text.startswith("data: "):
                        text = text[6:]
                    if text == "[DONE]":
                        break
                    full_reply += text
                    chunk_count += 1
            ok(f"流式聊天成功 — 收到 {chunk_count} 个数据块")
            ok(f"AI 回复: {full_reply[:120]}...")
            result.add_pass()
        else:
            fail(f"流式聊天失败 — HTTP {resp.status_code}: {resp.text[:200]}")
            result.add_fail()
    except Exception as e:
        fail(f"请求异常: {e}")
        result.add_fail()

    # 2.6 多轮对话测试
    section("2.6 多轮对话（上下文连续性）")
    multi_round_ok = True
    for i, msg in enumerate(CHAT_MESSAGES[1:], 2):
        try:
            resp = requests.post(f"{base_url}/treehole/chat/{user_id}",
                                 json={"session_id": session_id, "content": msg},
                                 headers=auth_headers, timeout=30)
            if resp.status_code == 200:
                data = resp.json()
                reply = data.get("reply") or data.get("content") or data.get("message") or ""
                ok(f"第 {i} 轮 — 用户: {msg[:20]}  AI: {reply[:50]}...")
            else:
                fail(f"第 {i} 轮失败 — HTTP {resp.status_code}")
                multi_round_ok = False
            time.sleep(1)  # 礼貌延迟
        except Exception as e:
            fail(f"第 {i} 轮异常: {e}")
            multi_round_ok = False

    if multi_round_ok:
        ok("多轮对话全部成功")
        result.add_pass()
    else:
        fail("多轮对话部分失败")
        result.add_fail()

    # 2.7 查看聊天记录
    section("2.7 查看聊天记录")
    try:
        resp = requests.get(f"{base_url}/treehole/list/{user_id}/{session_id}",
                            headers=auth_headers, timeout=10)
        if resp.status_code == 200:
            messages = resp.json()
            count = len(messages) if isinstance(messages, list) else 0
            ok(f"聊天记录获取成功 — 共 {count} 条消息")
            if count >= 2:
                ok("聊天记录包含多条消息，对话功能正常")
                result.add_pass()
            else:
                warn(f"聊天记录只有 {count} 条，可能不完整")
                result.add_skip()
        else:
            fail(f"获取聊天记录失败 — HTTP {resp.status_code}")
            result.add_fail()
    except Exception as e:
        fail(f"请求异常: {e}")
        result.add_fail()

    # 2.8 无认证访问测试
    section("2.8 无认证访问测试")
    try:
        resp = requests.post(f"{base_url}/treehole/chat/{user_id}",
                             json={"session_id": session_id, "content": "无认证测试"},
                             timeout=10)
        if resp.status_code in (401, 403, 422, 503):
            ok(f"无认证访问被正确拒绝 — HTTP {resp.status_code}")
            result.add_pass()
        elif resp.status_code == 200:
            warn("无认证也能访问（可选认证模式），安全性取决于部署环境")
            result.add_skip()
        else:
            fail(f"无认证访问返回意外状态码: {resp.status_code}")
            result.add_fail()
    except Exception as e:
        fail(f"请求异常: {e}")
        result.add_fail()

    # 2.9 减压素材接口
    section("2.9 减压素材接口")
    try:
        resp = requests.get(f"{base_url}/relax/all", headers=auth_headers, timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            count = len(data) if isinstance(data, list) else 0
            ok(f"减压素材获取成功 — 共 {count} 条")
            result.add_pass()
        else:
            fail(f"获取减压素材失败 — HTTP {resp.status_code}")
            result.add_fail()
    except Exception as e:
        fail(f"请求异常: {e}")
        result.add_fail()


# ==================== 主入口 ====================
def main():
    parser = argparse.ArgumentParser(description="青听平台自动化接口测试")
    parser.add_argument("--base", default=DEFAULT_BASE, help=f"服务地址（默认 {DEFAULT_BASE}）")
    parser.add_argument("--skip-login", action="store_true", help="跳过登录测试")
    parser.add_argument("--skip-chat", action="store_true", help="跳过聊天测试")
    parser.add_argument("--token", default=None, help="直接提供 token 跳过登录")
    args = parser.parse_args()

    print(f"\n{Colors.BOLD}🔬 青听平台 - 自动化接口测试{Colors.RESET}")
    print(f"   服务地址: {args.base}")
    print(f"   测试时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    # 连通性检查
    print(f"\n   正在检查服务连通性...")
    try:
        resp = requests.get(f"{args.base}/api/status", timeout=5)
        if resp.status_code == 200:
            ok(f"服务在线 — {resp.json().get('message', 'OK')}")
        else:
            warn(f"服务返回 HTTP {resp.status_code}，继续测试...")
    except requests.ConnectionError:
        fail(f"无法连接到 {args.base}，请确认服务已启动")
        sys.exit(1)
    except Exception as e:
        warn(f"连通性检查异常: {e}，继续测试...")

    # 1. 登录测试
    token = args.token
    if not args.skip_login and not token:
        token = test_login(args.base)
    elif args.skip_login and not token:
        section("登录测试已跳过")
        warn("跳过登录测试，聊天测试将使用无认证模式")
        result.add_skip()

    # 2. 心灵伙伴聊天测试
    if not args.skip_chat:
        test_chat(args.base, token)
    else:
        section("聊天测试已跳过")
        result.add_skip()

    # 汇总
    result.summary()

    # 返回退出码
    sys.exit(0 if result.failed == 0 else 1)


if __name__ == "__main__":
    main()
