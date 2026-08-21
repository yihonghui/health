import requests, time
url = "http://127.0.0.1:8080/tts"
text = "你好，我是小青。今天感觉怎么样？"
print(f"开始测试: {text}")
t0 = time.time()
r = requests.post(url, json={"text": text}, timeout=60)
elapsed = time.time() - t0
print(f"状态: {r.status_code}  耗时: {elapsed:.2f}s  大小: {len(r.content)} bytes  类型: {r.headers.get('Content-Type')}  引擎: {r.headers.get('X-TTS-Engine')}")
if r.status_code == 200:
    with open("tts_test.mp3", "wb") as f:
        f.write(r.content)
    print("已保存 tts_test.mp3")
else:
    print("响应:", r.text)

# 测试缓存（再请求一次相同文本，应该很快）
print("\n第二次请求（应命中缓存）:")
t0 = time.time()
r2 = requests.post(url, json={"text": text}, timeout=10)
elapsed2 = time.time() - t0
print(f"状态: {r2.status_code}  耗时: {elapsed2:.2f}s  大小: {len(r2.content)} bytes")
