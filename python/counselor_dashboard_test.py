# -*- coding: utf-8 -*-
"""辅导员看板新增功能验证：跟进任务/情绪趋势/AI纪要/干预建议/演练场洞察/班级统计"""
import json, sys, time, urllib.request, urllib.error

BASE = "http://127.0.0.1:8080"
PASS, FAIL = 0, 0

def req(method, path, data=None, token=None, timeout=30):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = json.dumps(data).encode("utf-8") if data is not None else None
    r = urllib.request.Request(BASE + path, data=body, headers=headers, method=method)
    try:
        resp = urllib.request.urlopen(r, timeout=timeout)
        raw = resp.read().decode("utf-8", "ignore")
        try:
            return resp.status, json.loads(raw)
        except Exception:
            return resp.status, raw
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "ignore")

def check(desc, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {desc}")
    else:
        FAIL += 1
        print(f"  [FAIL] {desc} {extra}")

print("=" * 58)
print("  辅导员看板新增功能验证")
print("=" * 58)

# 登录辅导员
st, body = req("POST", "/login", {"username": "T001", "password": "123456"})
co_token = body.get("access_token", "")
co_id = body.get("user_id")
check("辅导员登录", st == 200 and co_token, str(body)[:120])

# 登录学生（用于获取 student_id）
st, body = req("POST", "/login", {"username": "20240101", "password": "123456"})
stu_token = body.get("access_token", "")
stu_id = body.get("user_id")
check("学生登录", st == 200 and stu_id, str(body)[:120])

# ---- 1. 跟进任务 ----
print("\n[1] 跟进任务系统")
st, body = req("GET", "/counselor/follow-ups", token=co_token)
check("跟进任务列表", st == 200 and isinstance(body, dict) and isinstance(body.get("tasks"), list), str(body)[:120])
st, body = req("GET", "/counselor/follow-ups/today", token=co_token)
check("今日待回访", st == 200 and isinstance(body, dict) and isinstance(body.get("tasks"), list), str(body)[:120])
# 创建任务
st, body = req("POST", "/counselor/follow-ups", {
    "student_id": stu_id,
    "student_name": "测试学生",
    "task_type": "回访",
    "note": "验证测试任务",
    "due_date": "2026-08-20"
}, token=co_token)
task_id = body.get("task_id") or body.get("id") if isinstance(body, dict) else None
check("创建跟进任务", st == 200, str(body)[:150])

# ---- 2. 情绪趋势 ----
print("\n[2] 情绪趋势图")
st, body = req("GET", f"/counselor/emotion-trend/{stu_id}?days=7", token=co_token)
check("7天情绪趋势", st == 200, str(body)[:150])
st, body = req("GET", f"/counselor/emotion-trend/{stu_id}?days=30", token=co_token)
check("30天情绪趋势", st == 200, str(body)[:150])

# ---- 3. 班级情绪统计 ----
print("\n[3] 班级情绪统计")
st, body = req("GET", "/counselor/class/emotion-stats", token=co_token)
check("班级情绪统计", st == 200, str(body)[:150])

# ---- 4. 谈话记录（JSON body 修复验证）----
print("\n[4] 谈话记录")
st, body = req("POST", "/counselor/conversation-record", {
    "student_id": stu_id,
    "content": "验证谈话记录JSON提交",
    "tags": "压力,焦虑",
    "student_state": "稳定"
}, token=co_token)
check("创建谈话记录(JSON body)", st == 200, str(body)[:150])
record_id = body.get("id") if isinstance(body, dict) else None
st, body = req("GET", "/counselor/conversation-records", token=co_token)
check("谈话记录列表", st == 200 and isinstance(body, dict) and isinstance(body.get("records"), list), str(body)[:150])

# ---- 5. AI辅助谈话纪要 ----
print("\n[5] AI辅助谈话纪要")
st, body = req("POST", "/counselor/conversation-record/ai", {
    "content": "学生最近因为期末考试压力很大，晚上经常失眠，说感觉撑不住了，想退学。"
}, token=co_token, timeout=120)
check("AI辅助纪要", st == 200, str(body)[:200])

# ---- 6. AI干预建议 ----
print("\n[6] AI干预建议")
st, body = req("POST", "/counselor/intervention-advice", {
    "student_id": stu_id,
    "risk_level": "中",
    "keywords": "焦虑,失眠,学业压力",
    "context": "学生近期因考试压力出现失眠和焦虑情绪"
}, token=co_token, timeout=120)
check("AI干预建议", st == 200, str(body)[:200])

# ---- 7. 演练场数据洞察 ----
print("\n[7] 演练场数据洞察")
st, body = req("GET", "/counselor/roleplay-stats", token=co_token)
check("演练场数据洞察", st == 200, str(body)[:150])

# ---- 8. IDOR 校验：学生无法访问辅导员接口 ----
print("\n[8] 权限校验")
st, body = req("GET", "/counselor/follow-ups", token=stu_token)
check("学生访问跟进任务被拒(403)", st == 403, f"got {st}")

# ---- 9. 心理知识库管理 ----
print("\n[9] 心理知识库")
st, body = req("GET", "/coach/kb/categories", token=co_token)
check("知识库分类", st == 200)
st, body = req("GET", "/coach/kb/items?page=1&page_size=5", token=co_token)
check("知识库条目分页", st == 200)

# 清理测试数据
if task_id:
    st, body = req("DELETE", f"/counselor/follow-ups/{task_id}", token=co_token)
    print(f"  清理跟进任务({task_id}): {st}")
if record_id:
    st, body = req("PUT", f"/counselor/conversation-record/{record_id}", {
        "content": "验证谈话记录更新",
        "student_state": "良好"
    }, token=co_token)
    check("更新谈话记录", st == 200, str(body)[:100])

print("\n" + "=" * 58)
print(f"  结果: {PASS} 通过, {FAIL} 失败")
print("  结论:", "全部通过 - 辅导员看板功能正常" if FAIL == 0 else "存在失败项，需处理")
print("=" * 58)
sys.exit(1 if FAIL else 0)
