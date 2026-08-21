#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验证扩充后的心理疾病知识库：搜索召回 + 树洞医嘱声明注入（非流式/流式）。"""
import json
import urllib.request
import urllib.parse

BASE = "http://127.0.0.1:8080"

def post(path, body):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=180) as resp:
        return json.loads(resp.read().decode("utf-8"))

def get(path):
    with urllib.request.urlopen(BASE + path, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))

def stream(path, body):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "Accept": "text/event-stream"}, method="POST")
    with urllib.request.urlopen(req, timeout=180) as resp:
        return resp.read().decode("utf-8", errors="replace")

# 1. 搜索召回检查
print("===== 1. 知识库搜索召回 =====")
for kw in ["ADHD", "考试焦虑", "产后抑郁", "酒精依赖", "广场恐惧", "躯体变形"]:
    url = BASE + "/coach/kb/items?limit=3&offset=0&search=" + urllib.parse.quote(kw)
    r = get(url)
    titles = [i["title"] for i in r["items"]]
    print(f"  [{kw}] total={r['total']} -> {titles[:3]}")

# 2. 树洞用户与会话
u = post("/treehole/ensure-user?" + urllib.parse.urlencode({"username": "20240101", "name": "测试同学"}), {})
uid = u["user_id"]
sess = post(f"/treehole/session/{uid}", {"session_name": "知识库扩充验证"})
sid = sess["session_id"]
print(f"\n===== 2. 树洞非流式医嘱声明 =====")
for q in ["我总在考试前就心慌，是不是考试焦虑", "我怀疑自己有ADHD，上课完全集中不了注意力", "产后总是想哭是不是产后抑郁"]:
    r = post(f"/treehole/chat/{uid}", {"session_id": sid, "content": q})
    reply = r["ai_reply"]
    print(f"  [{q[:12]}...] 含遵医嘱: {'是' if ('遵医嘱' in reply) else '否'} | 尾部: {reply[-42:]}")

# 3. 树洞流式医嘱声明
print(f"\n===== 3. 树洞流式医嘱声明 =====")
q = "我最近老是担心自己生病，反复检查身体，会不会是躯体变形障碍"
text = stream(f"/treehole/chat/stream/{uid}", {"session_id": sid, "content": q})
print(f"  [{q[:12]}...] SSE含遵医嘱: {'是' if ('遵医嘱' in text) else '否'}")
print("  SSE尾部片段:", text[-200:].replace("\n", " "))
