# -*- coding: utf-8 -*-
"""最终综合验证：登录/树洞/情绪/危机预警/日常陪伴/兴趣推荐/减压素材/拍照搜题"""
import json, sys, time, urllib.request, urllib.error, urllib.parse

BASE = "http://127.0.0.1:8080"
PASS, FAIL = 0, 0

def req(method, path, data=None, token=None, timeout=20, stream=False):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = json.dumps(data).encode("utf-8") if data is not None else None
    r = urllib.request.Request(BASE + path, data=body, headers=headers, method=method)
    try:
        resp = urllib.request.urlopen(r, timeout=timeout)
        raw = resp.read().decode("utf-8", "ignore")
        if stream:
            return resp.status, raw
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
print("  青听平台 最终综合验证")
print("=" * 58)

# ---- 1. 基础端点 ----
print("\n[1] 基础端点")
st, body = req("GET", "/")
check("首页 HTML", st == 200)
st, body = req("GET", "/api/status")
check("API 状态", st == 200 and "modules" in body)
for page in ["login.html", "student_chat.html", "qingting.html", "photo_search.html",
             "counselor_dashboard.html", "psychology_kb.html", "modules.html", "student_profile.html"]:
    st, _ = req("GET", f"/{page}", timeout=8)
    check(f"页面 {page}", st == 200)
st, _ = req("GET", "/docs", timeout=8)
check("API 文档 /docs 已关闭(生产模式404)", st == 404)

# ---- 2. 登录（学生+辅导员）----
print("\n[2] 登录认证")
st, body = req("POST", "/login", {"username": "20240101", "password": "123456"})
check("学生登录", st == 200 and body.get("access_token"))
stu_token = body.get("access_token", "")
stu_id = body.get("user_id")
check("登录返回 user_id", bool(stu_id))
time.sleep(1)  # 间隔1s，避免触发登录限流(5次/分钟)
st, body = req("POST", "/login", {"username": "T001", "password": "123456"})
check("辅导员登录", st == 200 and body.get("access_token"))
co_token = body.get("access_token", "")
co_id = body.get("user_id")
time.sleep(1)  # 间隔1s，避免触发登录限流(5次/分钟)
st, body = req("POST", "/login", {"username": "20240101", "password": "wrongpass"})
check("错误密码被拒绝(401)", st == 401)
st, body = req("GET", "/profile", token=stu_token)
check("获取当前用户档案", st == 200 and body.get("username") == "20240101")

# ---- 3. 树洞会话与对话 ----
print("\n[3] 树洞会话与对话")
st, body = req("POST", f"/treehole/ensure-user?username=20240101", token=stu_token, timeout=10)
check("树洞用户确认", st in (200, 201) or (isinstance(body, dict)))
st, body = req("POST", f"/treehole/session/{stu_id}", {"session_name": "最终验证会话"}, token=stu_token)
sess_ok = st == 200 and isinstance(body, dict) and ("session_id" in body or "id" in body)
sess_id = body.get("session_id") or body.get("id")
check("创建树洞会话", sess_ok, str(body)[:120])
st, body = req("POST", f"/treehole/chat/{stu_id}", {"session_id": sess_id, "content": "最近学习压力很大，有点焦虑"}, token=stu_token, timeout=120)
check("树洞对话(非流式)", st == 200, str(body)[:150])
# 空内容应被 422 拒绝
st, body = req("POST", f"/treehole/chat/{stu_id}", {"session_id": sess_id, "content": ""}, token=stu_token, timeout=10)
check("空内容被拒绝(422)", st == 422, f"got {st}")
st, body = req("GET", f"/treehole/sessions/{stu_id}", token=stu_token)
check("获取会话列表", st == 200 and isinstance(body, dict) and isinstance(body.get("sessions"), list), str(body)[:120])

# ---- 4. 情绪打卡与趋势 ----
print("\n[4] 情绪打卡与趋势")
st, body = req("POST", "/treehole/mood/checkin", {"user_id": stu_id, "score": 3, "mood_emoji": "😐", "mood_text": "平静", "note": "测试"}, token=stu_token, timeout=15)
check("情绪打卡", st == 200 or st == 201, str(body)[:120])
st, body = req("GET", f"/treehole/mood/trend/{stu_id}", token=stu_token)
check("情绪趋势", st == 200)
st, body = req("GET", f"/treehole/mood/summary/{stu_id}", token=stu_token)
check("情绪摘要", st == 200)

# ---- 5. 减压素材 ----
print("\n[5] 减压素材")
for t in ["all", "white_noise", "breath", "mindfulness", "asmr_video"]:
    st, body = req("GET", f"/relax/{t}", timeout=10)
    check(f"减压素材 /relax/{t}", st == 200 and "list" in body)
st, body = req("GET", "/relax/emotion-match/" + urllib.parse.quote("焦虑"), timeout=10)
check("情绪匹配减压", st == 200)

# ---- 6. 日常陪伴 + 兴趣推荐 ----
print("\n[6] 日常陪伴 + 兴趣推荐")
st, body = req("GET", "/interest/categories", timeout=10)
check("兴趣分类", st == 200)
st, body = req("GET", "/interest/recommend?q=" + urllib.parse.quote("好吃的"), timeout=10)
check("美食关键词推荐(好吃的)", st == 200, str(body)[:150])
rec_body = json.dumps(body, ensure_ascii=False) if isinstance(body, (dict, list)) else str(body)
check("推荐结果含美食分类", "美食" in rec_body or "好吃的" in rec_body, rec_body[:150])
st, body = req("GET", "/interest/stats", timeout=10)
check("兴趣知识库统计", st == 200)
st, body = req("POST", f"/treehole/chat/friend/stream/{stu_id}",
               {"content": "给我推荐点好吃的"}, token=stu_token, timeout=120, stream=True)
check("日常陪伴流式回复", st == 200 and len(body) > 0, f"st={st} len={len(body)}")

# ---- 7. 危机预警（辅导员）----
print("\n[7] 危机预警（辅导员权限）")
st, body = req("GET", "/treehole/crisis/list", token=co_token, timeout=10)
check("危机预警列表", st == 200)
st, body = req("GET", "/treehole/crisis/stats", token=co_token, timeout=10)
check("危机预警统计", st == 200)
st, body = req("GET", "/counselor/crisis-intervention-guide", token=co_token, timeout=10)
check("干预指引", st == 200)
st, body = req("GET", "/counselor/crisis-alerts", token=co_token, timeout=10)
check("辅导员危机预警(counselor)", st == 200)
# 学生不应访问辅导员接口
st, body = req("GET", "/treehole/crisis/list", token=stu_token, timeout=10)
check("学生访问辅导员接口被拒绝(403)", st == 403, f"got {st}")

# ---- 8. 拍照搜题 ----
print("\n[8] 拍照搜题")
st, body = req("GET", f"/photo_search/history/{stu_id}", token=stu_token, timeout=10)
check("拍照搜题历史", st == 200)

# ---- 9. 知识库 ----
print("\n[9] 知识库")
st, body = req("GET", "/kb/list", token=co_token, timeout=15)
check("知识库列表(辅导员)", st == 200 and isinstance(body, dict) and "items" in body, str(body)[:120])

print("\n" + "=" * 58)
print(f"  结果: {PASS} 通过, {FAIL} 失败")
print("  结论:", "全部通过 - 功能正常" if FAIL == 0 else "存在失败项，需处理")
print("=" * 58)
sys.exit(1 if FAIL else 0)
