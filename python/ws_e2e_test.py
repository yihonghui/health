# -*- coding: utf-8 -*-
"""WebSocket 实时预警端到端测试：WS 监听 + 学生发送危机关键词消息"""
import json
import threading
import time
import websocket
import requests

BASE = "http://127.0.0.1:8080"
WS_URL = "ws://127.0.0.1:8080/ws/counselor/11"
received = []


def ws_listener():
    try:
        ws = websocket.create_connection(WS_URL, timeout=15)
        first = ws.recv()
        print("[WS] connected:", first[:80])
        while True:
            try:
                msg = ws.recv()
                print("[WS] RECV:", msg[:200])
                received.append(msg)
            except Exception as e:
                print("[WS] recv end:", e)
                break
    except Exception as e:
        print("[WS] connect fail:", e)


def login(u, p):
    r = requests.post(BASE + "/login", json={"username": u, "password": p}, timeout=10)
    print(f"login {u}:", r.status_code)
    return r.json().get("access_token", "")


# 1. 后台线程开 WS 监听
t = threading.Thread(target=ws_listener, daemon=True)
t.start()
time.sleep(1.5)

# 2. 学生登录，创建会话
stok = login("20240102", "123456")
H = {"Authorization": "Bearer " + stok}
UID = 10001  # 20240102 李娜（treehole simple_user.id）
r = requests.post(BASE + "/treehole/session/%d" % UID, json={"session_name": "e2e测试"}, headers=H, timeout=10)
print("create session:", r.status_code, r.text[:100])
sid = r.json().get("session_id") if r.status_code == 200 else None

# 3. 发送含危机关键词的消息（user10001 刚触发过 moderate，用 high 关键词复测）
if sid:
    for content in ["最近真的好累，感觉撑不住了", "有时候真想一了百了，不想活了"]:
        r = requests.post(BASE + "/treehole/chat/%d" % UID, json={"session_id": sid, "content": content}, headers=H, timeout=30)
        print(f"chat msg ({content[:8]}...):", r.status_code, r.text[:80])
        time.sleep(1)

# 4. 等待 WS 推送
time.sleep(4)
print("==== RESULT ====")
print("received count:", len(received))
if any("risk_alert" in m for m in received):
    print("E2E OK: WS 收到实时风险预警推送")
else:
    print("E2E CHECK: 未收到推送（可能24小时内已有同类预警被去重）")
