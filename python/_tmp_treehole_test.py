# -*- coding: utf-8 -*-
import urllib.request, urllib.parse, json, sys
sys.stdout.reconfigure(encoding="utf-8")
BASE = "http://127.0.0.1:8080"

def post(path, body=None, headers=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode("utf-8"))

# 1. 确保用户存在
u = post("/treehole/ensure-user?" + urllib.parse.urlencode({"username": "20240101", "name": "测试"}))
uid = u["user_id"]
print("user_id:", uid)

# 2. 创建会话
s = post(f"/treehole/session/{uid}", {"session_name": "疾病科普测试"})
sid = s["session_id"]
print("session_id:", sid)

# 3. 发送强迫症相关消息
reply = post(f"/treehole/chat/{uid}", {"session_id": sid, "content": "我最近总是反复洗手，检查门锁很多次，停不下来，是不是得了强迫症？"})
text = reply.get("reply", "")
print("==== AI 回复 ====")
print(text)
print("==== 是否含谨遵医嘱 ====")
print("谨遵医嘱" in text)
