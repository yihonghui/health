# -*- coding: utf-8 -*-
"""青听项目 API 冒烟测试（自包含版，无需任何第三方依赖）
对运行中的后端服务进行冒烟测试。
用法：
  python tests/test_api.py            # 默认 http://127.0.0.1:8090
  TEST_BASE=http://127.0.0.1:8090 python tests/test_api.py
"""
import os
import json
import urllib.request
import urllib.error

BASE = os.getenv("TEST_BASE", "http://127.0.0.1:8090")
TIMEOUT = 15
PASS = FAIL = 0
ERRORS = []


def http(method, path, data=None, headers=None, timeout=TIMEOUT):
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=body, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
        return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:
        return -1, str(e).encode("utf-8")


def login(username="20240101", password="123456"):
    code, body = http("POST", "/login", {"username": username, "password": password})
    if code == 200:
        try:
            return json.loads(body).get("access_token")
        except Exception:
            return None
    return None


def record(desc, ok, err=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [PASS] {desc}")
    else:
        FAIL += 1
        ERRORS.append(f"{desc}: {err}")
        print(f"  [FAIL] {desc}: {err}")


print("=" * 56)
print("  青听 API 冒烟测试 (BASE=%s)" % BASE)
print("=" * 56)

# 1. 服务状态
code, body = http("GET", "/api/status")
record("GET /api/status -> 200", code == 200, f"code={code}")
if code == 200:
    d = json.loads(body)
    record("status 含 modules 字段", "modules" in d and isinstance(d["modules"], list), f"{d}")

# 2. 健康检查
code, body = http("GET", "/api/health")
record("GET /api/health -> 200 且非空", code == 200 and len(json.loads(body)) > 0, f"code={code}")

# 3. 登录流程
token = login("20240101", "123456")
record("学生登录获取 token", token is not None)
code, _ = http("POST", "/login", {"username": "invalid_user", "password": "wrong_password"})
record("错误密码返回 401", code == 401, f"code={code}")

# 4. 认证保护
code, _ = http("GET", "/profile")
record("未认证访问 /profile 拒绝", code == 401, f"code={code}")
if token:
    code, body = http("GET", "/profile", headers={"Authorization": f"Bearer {token}"})
    record("带 token 访问 /profile -> 200", code == 200, f"code={code}")
    if code == 200:
        d = json.loads(body)
        record("profile 含 username/role", "username" in d and "role" in d, f"{d}")

# 5. 树洞
if token:
    code, body = http("GET", "/treehole/sessions/1",
                      headers={"Authorization": f"Bearer {token}"})
    record("树洞会话列表 -> 200 且含 sessions 列表", code == 200 and isinstance(json.loads(body).get("sessions"), list), f"code={code}")

# 6. 教练/学业
code, body = http("GET", "/coach/interpersonal/topics")
record("人际沟通话题 -> 200 列表", code == 200 and isinstance(json.loads(body), list), f"code={code}")

print("=" * 56)
print(f"  结果: {PASS} 通过, {FAIL} 失败")
if ERRORS:
    print("  失败明细:")
    for e in ERRORS:
        print("    -", e)
print("=" * 56)
raise SystemExit(0 if FAIL == 0 else 1)
