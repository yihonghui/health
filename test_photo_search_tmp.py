# -*- coding: utf-8 -*-
"""临时测试脚本：验证拍照搜题接口（测试后删除）"""
import base64
import io
import json
import sys
import urllib.request

from PIL import Image, ImageDraw

# 1. 生成一张带数学题的测试图片
img = Image.new("RGB", (800, 300), "white")
draw = ImageDraw.Draw(img)
draw.text((40, 60), "Solve the equation: 2x + 5 = 17", fill="black")
draw.text((40, 140), "What is the value of x?", fill="black")
buf = io.BytesIO()
img.save(buf, format="PNG")
b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
print(f"[1] 测试图片生成完成, base64长度={len(b64)}")

# 2. 测试非流式接口
payload = json.dumps({"image_base64": b64, "subject_hint": "数学", "user_id": 0}).encode("utf-8")
req = urllib.request.Request(
    "http://localhost:8080/photo_search/analyze",
    data=payload,
    headers={"Content-Type": "application/json"},
    method="POST",
)
try:
    with urllib.request.urlopen(req, timeout=90) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        print(f"[2] 非流式接口 status={resp.status}")
        print(f"    返回字段: {list(data.keys())}")
        answer = data.get("answer", "")
        print(f"    答案长度: {len(answer)} 字")
        print(f"    答案前200字: {answer[:200]}")
        if "x = 6" in answer or "x=6" in answer or "6" in answer:
            print("    [OK] 答案包含正确结果")
        else:
            print("    [WARN] 答案中未找到预期结果，请人工确认")
except urllib.error.HTTPError as e:
    body = e.read().decode("utf-8", errors="replace")
    print(f"[2] 非流式接口失败 HTTP {e.code}: {body[:300]}")
    sys.exit(1)
except Exception as e:
    print(f"[2] 非流式接口异常: {e}")
    sys.exit(1)

# 3. 测试流式接口
req2 = urllib.request.Request(
    "http://localhost:8080/photo_search/analyze/stream",
    data=payload,
    headers={"Content-Type": "application/json"},
    method="POST",
)
try:
    with urllib.request.urlopen(req2, timeout=120) as resp:
        print(f"[3] 流式接口 status={resp.status}")
        chunks = []
        got_done = False
        got_reset = False
        for raw_line in resp:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if line.startswith("event: reset"):
                got_reset = True
                print("    [INFO] 收到 reset 事件（Key故障转移）")
            elif line.startswith("data: "):
                try:
                    d = json.loads(line[6:])
                    if d.get("done"):
                        got_done = True
                        print(f"    [INFO] done事件, history_id={d.get('history_id')}")
                    elif d.get("content"):
                        chunks.append(d["content"])
                    elif d.get("error"):
                        print(f"    [ERROR] 流内错误: {d['error']}")
                except json.JSONDecodeError:
                    pass
        full = "".join(chunks)
        print(f"    流式输出总长度: {len(full)} 字, 分片数: {len(chunks)}")
        print(f"    流式前200字: {full[:200]}")
        print(f"    done事件: {'收到' if got_done else '未收到'}")
        if got_done and len(full) > 20:
            print("[3] 流式接口 OK")
        else:
            print("[3] 流式接口异常：未收到done或内容过短")
except urllib.error.HTTPError as e:
    body = e.read().decode("utf-8", errors="replace")
    print(f"[3] 流式接口失败 HTTP {e.code}: {body[:300]}")
except Exception as e:
    print(f"[3] 流式接口异常: {e}")

# 4. 测试无效图片校验
bad_payload = json.dumps({"image_base64": "not_a_valid_base64_image!!!", "user_id": 0}).encode("utf-8")
req3 = urllib.request.Request(
    "http://localhost:8080/photo_search/analyze",
    data=bad_payload,
    headers={"Content-Type": "application/json"},
    method="POST",
)
try:
    with urllib.request.urlopen(req3, timeout=30) as resp:
        print(f"[4] 无效图片未被拦截（异常）status={resp.status}")
except urllib.error.HTTPError as e:
    if e.code == 400:
        print("[4] 无效图片校验 OK（返回400）")
    else:
        print(f"[4] 无效图片返回非预期状态码 {e.code}")
except Exception as e:
    print(f"[4] 无效图片测试异常: {e}")

print("\n测试完成")
