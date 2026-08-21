# -*- coding: utf-8 -*-
"""青听平台 - 综合稳定性与准确性测试 v2
覆盖：
  1. 服务连通性 / 页面访问
  2. 登录准确性（正确密码 / 错误密码 / 不存在用户）
  3. 核心 API（含需要鉴权的接口，使用正确 token）
  4. 稳定性：重复请求、并发请求、边界输入
注意：
  - 预置密码来自 .env PRESET_PASSWORD（当前为 123456）
  - 登录限流：同一账号 5 分钟失败 5 次会被锁定，测试时控制失败次数
"""
import sys
import io
import json
import time
import threading
import statistics
import traceback

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

import requests

BASE = "http://127.0.0.1:8080"
TIMEOUT = 60

# 预置密码从 .env 的 PRESET_PASSWORD 读取（不硬编码）
PWD = ""
try:
    import os as _os
    _env_path = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".env")
    with open(_env_path, encoding="utf-8") as _f:
        for _line in _f:
            _line = _line.strip()
            if _line.startswith("PRESET_PASSWORD="):
                PWD = _line.split("=", 1)[1].strip().strip('"').strip("'")
                break
except Exception:
    pass
if not PWD:
    PWD = "test123456"

PASS = 0
FAIL = 0
FAILURES = []
STUDENT_TOKEN = None
TEACHER_TOKEN = None


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        FAILURES.append(f"{name}: {detail}")
        print(f"  [FAIL] {name} -> {detail}")


def safe_get(path, timeout=TIMEOUT, token=None, **kwargs):
    headers = kwargs.pop("headers", {})
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        r = requests.get(BASE + path, timeout=timeout, headers=headers, **kwargs)
        return r.status_code, r
    except Exception as e:
        return 0, str(e)


def safe_post(path, payload, timeout=TIMEOUT, token=None, **kwargs):
    headers = kwargs.pop("headers", {})
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        r = requests.post(BASE + path, json=payload, timeout=timeout, headers=headers, **kwargs)
        return r.status_code, r
    except Exception as e:
        return 0, str(e)


def safe_delete(path, timeout=TIMEOUT, token=None):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        r = requests.delete(BASE + path, timeout=timeout, headers=headers)
        return r.status_code, r
    except Exception as e:
        return 0, str(e)


# ============ 1. 基础连通性 ============
def test_connectivity():
    print("\n=== 1. 服务连通性与页面 ===")
    st, r = safe_get("/api/status", timeout=10)
    check("GET /api/status -> 200", st == 200, f"status={st}")
    if st == 200:
        data = r.json()
        check("status返回message", "message" in data and "青听" in data.get("message", ""), str(data)[:100])

    pages = ["/login.html", "/qingting.html", "/modules.html", "/student_chat.html",
             "/student_profile.html", "/psychology_kb.html", "/kb_admin.html",
             "/counselor_dashboard.html", "/photo_search.html"]
    for p in pages:
        st, r = safe_get(p, timeout=10)
        check(f"GET {p} -> 200", st == 200, f"status={st}")
    st, r = safe_get("/not_exist_page_123.html", timeout=10)
    check("GET 不存在页面 -> 404", st == 404, f"status={st}")


# ============ 2. 登录准确性 ============
def test_login():
    print("\n=== 2. 登录准确性 ===")
    global STUDENT_TOKEN, TEACHER_TOKEN
    # 正确账号密码（学生）
    st, r = safe_post("/login", {"username": "20240104", "password": PWD}, timeout=15)
    check("登录(学生) -> 200", st == 200, f"status={st} body={r.text[:120] if st != 200 else ''}")
    if st == 200:
        data = r.json()
        STUDENT_TOKEN = data.get("access_token", "")
        check("登录返回token", len(STUDENT_TOKEN) > 20, f"token_len={len(STUDENT_TOKEN)}")
        check("登录返回user_id", data.get("user_id") is not None, str(data)[:120])
        check("登录返回role=student", data.get("role") == "student", str(data)[:120])
    # 正确账号密码（辅导员 T001）
    st, r = safe_post("/login", {"username": "T001", "password": PWD}, timeout=15)
    check("登录(辅导员T001) -> 200", st == 200, f"status={st} body={r.text[:120] if st != 200 else ''}")
    if st == 200:
        TEACHER_TOKEN = r.json().get("access_token", "")
        check("辅导员返回role=counselor", r.json().get("role") == "counselor", str(r.json())[:120])
    # 错误密码（用不同账号避免限流）
    st, r = safe_post("/login", {"username": "20240102", "password": "wrongpass"}, timeout=15)
    check("登录(错误密码) -> 401", st == 401, f"status={st}")
    # 不存在用户
    st, r = safe_post("/login", {"username": "nonexist9999", "password": PWD}, timeout=15)
    check("登录(不存在用户) -> 401", st == 401, f"status={st}")
    # 空参数
    st, r = safe_post("/login", {}, timeout=15)
    check("登录(空参数) -> 422", st == 422, f"status={st}")
    # profile
    if STUDENT_TOKEN:
        st, r = safe_get("/profile", token=STUDENT_TOKEN, timeout=10)
        check("GET /profile(带token) -> 200", st == 200, f"status={st} body={r.text[:100] if st != 200 else ''}")
        if st == 200:
            check("profile返回username", r.json().get("username") == "20240104", str(r.json())[:120])
    st, r = safe_get("/profile", timeout=10)
    check("GET /profile(无token) -> 401", st == 401, f"status={st}")


# ============ 3. 核心 API ============
def test_readonly_apis():
    print("\n=== 3. 核心 API ===")
    uid = 1
    tk = STUDENT_TOKEN
    tkt = TEACHER_TOKEN

    api_cases = [
        ("/treehole/sessions/1", 200, None),
        ("/treehole/chat/friend/history/1", 200, None),
        ("/relax/all", 200, None),
        ("/relax/white_noise", 200, None),
        ("/relax/breath", 200, None),
        ("/relax/mindfulness", 200, None),
        ("/interest/categories", 200, None),
        ("/kb/list", 200, tk),
        ("/coach/psychology/categories", 200, None),
        ("/coach/psychology/list", 200, None),
        ("/coach/interpersonal/topics", 200, None),
        ("/coach/interview/question", 200, None),
        ("/coach/kb/categories", 200, None),
        ("/coach/kb/items", 200, None),
        ("/coach/kb/embedding-status/all", 200, None),
        ("/student-list", 403, tkt),  # 仅 teacher 角色可访问，T001 是 counselor
        ("/schedule/today/1", 200, None),
        ("/plan/list/1", 200, None),
        ("/archive/get/1", 200, None),
        ("/todo/list/1", 200, None),
        ("/score/list/20240104", 200, None),
        ("/teacher/abnormal_student", 200, tkt),
        ("/counselor/my-students", 200, tkt),
        ("/counselor/alerts", 200, tkt),
        ("/counselor/crisis-stats", 200, None),
        ("/counselor/crisis-alerts", 200, None),
        ("/tts/voices", 200, None),
        ("/coach/plan/personality_test/1", 200, None),
        ("/coach/plan/history/1", 200, None),
        ("/photo_search/history/1", 200, None),
        ("/coach/psychology/detail/2", 200, None),
        ("/coach/kb/item/2", 200, None),
    ]
    for path, expect, tok in api_cases:
        st, r = safe_get(path, timeout=20, token=tok)
        body_preview = ""
        if st != 200:
            try:
                body_preview = r.text[:100] if not isinstance(r, str) else str(r)[:100]
            except Exception:
                body_preview = ""
        check(f"GET {path} -> {expect}", st == expect, f"status={st} {body_preview}")

    # 需要特定角色的接口：学生访问辅导员接口应 403
    st, r = safe_get("/teacher/abnormal_student", token=tk, timeout=15)
    check("学生访问教师接口 -> 403", st == 403, f"status={st} body={r.text[:100] if st != 200 else ''}")
    st, r = safe_get("/counselor/my-students", token=tk, timeout=15)
    check("学生访问辅导员接口 -> 403", st == 403, f"status={st} body={r.text[:100] if st != 200 else ''}")
    # 学生访问他人课表应 403（user_id=1 是 20240101，登录账号 20240104）
    st, r = safe_get("/schedule/today/1", token=tk, timeout=15)
    check("学生访问他人课表 -> 403", st == 403, f"status={st} body={r.text[:100] if st != 200 else ''}")
    # 学生访问自己课表应 200（user_id=4 是 20240104）
    st, r = safe_get("/schedule/today/4", token=tk, timeout=15)
    check("学生访问自己课表 -> 200", st == 200, f"status={st} body={r.text[:100] if st != 200 else ''}")


# ============ 4. 稳定性：重复请求 ============
def test_repeat():
    print("\n=== 4. 稳定性：重复请求(20次) ===")
    times = []
    ok = 0
    for i in range(20):
        t0 = time.time()
        try:
            r = requests.get(BASE + "/api/status", timeout=5)
            times.append((time.time() - t0) * 1000)
            if r.status_code == 200:
                ok += 1
        except Exception:
            times.append(0)
    check(f"重复 /api/status 20次 成功 {ok}/20", ok == 20, f"ok={ok}")
    if times:
        print(f"         耗时ms: min={min(times):.0f} max={max(times):.0f} avg={statistics.mean(times):.0f}")

    ok = 0
    times = []
    for i in range(20):
        t0 = time.time()
        try:
            r = requests.post(BASE + "/login", json={"username": "20240103", "password": PWD}, timeout=10)
            times.append((time.time() - t0) * 1000)
            if r.status_code == 200:
                ok += 1
        except Exception:
            pass
    check(f"重复登录 20次 成功 {ok}/20", ok == 20, f"ok={ok} (若因限流失败，属正常安全机制)")
    if times:
        print(f"         耗时ms: min={min(times):.0f} max={max(times):.0f} avg={statistics.mean(times):.0f}")

    # 带token的接口重复
    if STUDENT_TOKEN:
        ok = 0
        for i in range(20):
            try:
                r = requests.get(BASE + "/kb/list", headers={"Authorization": f"Bearer {STUDENT_TOKEN}"}, timeout=10)
                if r.status_code == 200:
                    ok += 1
            except Exception:
                pass
        check(f"重复 /kb/list(带token) 20次 成功 {ok}/20", ok == 20, f"ok={ok}")


# ============ 5. 并发测试 ============
def test_concurrent():
    print("\n=== 5. 并发测试 ===")
    results = []
    lock = threading.Lock()

    def worker_read(tid):
        for i in range(10):
            try:
                r = requests.get(BASE + "/api/status", timeout=10)
                code = r.status_code
            except Exception:
                code = 0
            with lock:
                results.append(code)

    def worker_read_auth(tid):
        for i in range(5):
            try:
                h = {"Authorization": f"Bearer {STUDENT_TOKEN}"} if STUDENT_TOKEN else {}
                r = requests.get(BASE + "/kb/list", headers=h, timeout=10)
                code = r.status_code
            except Exception:
                code = 0
            with lock:
                results.append(code)

    def worker_relax(tid):
        for i in range(5):
            try:
                r = requests.get(BASE + "/relax/all", timeout=10)
                code = r.status_code
            except Exception:
                code = 0
            with lock:
                results.append(code)

    threads = [threading.Thread(target=worker_read, args=(i,)) for i in range(4)]
    threads += [threading.Thread(target=worker_read_auth, args=(i,)) for i in range(2)]
    threads += [threading.Thread(target=worker_relax, args=(i,)) for i in range(2)]
    t0 = time.time()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    wall = time.time() - t0
    total = len(results)
    ok = sum(1 for c in results if c == 200)
    check(f"并发(8线程,{total}请求) 成功 {ok}/{total}", ok == total, f"ok={ok}/{total}")
    print(f"         总耗时 {wall:.2f}s 吞吐 {total / wall:.1f} req/s")


# ============ 6. 边界输入 ============
def test_edge():
    print("\n=== 6. 边界输入 ===")
    st, r = safe_post("/treehole/session/1", {"session_name": "边界测试"}, timeout=15)
    sid = r.json().get("session_id") if st == 200 else None
    check("创建树洞会话 -> 200", st == 200, f"status={st} body={r.text[:100] if st != 200 else ''}")
    if sid:
        cases = [
            ("空内容", {"session_id": sid, "content": ""}),
            ("超长2001字", {"session_id": sid, "content": "压" * 2001}),
            ("恰好2000字", {"session_id": sid, "content": "压" * 2000}),
            ("纯标点", {"session_id": sid, "content": "。。。？？"}),
            ("emoji", {"session_id": sid, "content": "今天好累 😩😩"}),
            ("英文", {"session_id": sid, "content": "I feel so tired today."}),
            ("数字", {"session_id": sid, "content": "1234567890"}),
            ("无session_id", {"content": "没有会话id"}),
        ]
        for name, body in cases:
            st, r = safe_post(f"/treehole/chat/1", body, timeout=120)
            if name == "空内容":
                check(f"边界[{name}] 非500", st != 500, f"status={st} body={r.text[:100] if st != 200 else ''}")
            elif name == "超长2001字":
                check(f"边界[{name}] -> 422", st == 422, f"status={st}")
            elif name == "无session_id":
                check(f"边界[{name}] 非500", st != 500, f"status={st} body={r.text[:100] if st != 200 else ''}")
            else:
                check(f"边界[{name}] -> 200", st == 200, f"status={st} body={r.text[:100] if st != 200 else ''}")
        # 清理
        st, r = safe_delete(f"/treehole/session/1/{sid}", timeout=10)
        check("清理边界测试会话 -> 200", st == 200, f"status={st}")
    # 会话不存在
    st, r = safe_delete("/treehole/session/1/999999999", timeout=10)
    check("删除不存在会话 非500", st != 500, f"status={st} body={r.text[:100] if st != 200 else ''}")


# ============ 7. AI 接口（选测） ============
def test_ai():
    print("\n=== 7. AI 接口（单次验证） ===")
    st, r = safe_post("/treehole/session/1", {"session_name": "AI测试"}, timeout=15)
    sid = r.json().get("session_id") if st == 200 else None
    if not sid:
        check("AI: 创建会话", False, "无法创建会话")
        return
    t0 = time.time()
    st, r = safe_post("/treehole/chat/1", {"session_id": sid, "content": "你好，最近压力有点大"}, timeout=120)
    el = (time.time() - t0) * 1000
    reply_len = 0
    if st == 200:
        reply_len = len(r.json().get("ai_reply", ""))
    check("AI: 树洞对话 -> 200 且有回复", st == 200 and reply_len > 10, f"status={st} reply_len={reply_len} 耗时={el:.0f}ms")
    # SSE 流式
    t0 = time.time()
    try:
        with requests.post(BASE + f"/treehole/chat/stream/1", json={"session_id": sid, "content": "最近失眠怎么办？"}, stream=True, timeout=120) as rr:
            text = ""
            for chunk in rr.iter_content(chunk_size=None):
                if chunk:
                    text += chunk.decode("utf-8", errors="replace")
        el = (time.time() - t0) * 1000
        done = "done" in text.lower() or '"done":true' in text
        has_content = "content" in text
        check(f"AI: SSE流式 status={rr.status_code} done={done} content={has_content}", rr.status_code == 200 and done and has_content, f"status={rr.status_code} done={done} len={len(text)} 耗时={el:.0f}ms")
    except Exception as e:
        check("AI: SSE流式", False, str(e)[:100])
    # 清理
    st, r = safe_delete(f"/treehole/session/1/{sid}", timeout=10)
    print(f"  清理AI测试会话: status={st}")


# ============ 主流程 ============
def main():
    print("=" * 60)
    print("青听平台综合稳定性测试 v2")
    print("=" * 60)
    try:
        test_connectivity()
        test_login()
        test_readonly_apis()
        test_repeat()
        test_concurrent()
        test_edge()
        test_ai()
    except Exception:
        traceback.print_exc()
        FAILURES.append("测试脚本自身异常: " + traceback.format_exc()[:300])

    print("\n" + "=" * 60)
    print(f"测试结果: PASS={PASS}  FAIL={FAIL}")
    if FAILURES:
        print("失败明细:")
        for f in FAILURES:
            print(f"  - {f}")
    else:
        print("全部测试通过！")
    print("=" * 60)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
