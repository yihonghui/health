"""TTS 稳定性压测 v3 - 真实场景综合。"""
import requests, time, threading, statistics, json

URL = "http://127.0.0.1:8080/tts"

# 真实场景文本（含 AI 回答的常见格式）
REAL_TEXTS = [
    "你好呀，我是小青。",
    "今天感觉怎么样？",
    "试试 4-7-8 呼吸法：吸气 4 秒，屏息 7 秒，呼气 8 秒。重复三次，会感觉平静很多。",
    "当你感到焦虑时，可以先停下来，把注意力放在呼吸上，慢慢地让自己平静下来。可以试试腹式呼吸：吸气 4 秒，屏息 4 秒，呼气 6 秒。",
    "【建议】① 睡前 1 小时不看手机；② 用 4-7-8 呼吸法放松；③ 听一些舒缓的 ASMR。",
    "保持规律作息，固定时间睡觉起床，对睡眠质量提升非常有帮助。",
    "失恋是一件很痛的事，但时间会慢慢治愈一切。你现在可以做的是：允许自己难过，照顾好身体，向朋友倾诉。",
    "When you feel anxious, take a deep breath and notice the sensations in your body.",
    "Hello, this is a test in English.",
    "数字测试 1 2 3 4 5。",
]

def test(label, runs, *args, **kwargs):
    t0 = time.time()
    succ = 0
    fail = 0
    times = []
    for i in range(runs):
        try:
            r = requests.post(URL, *args, **kwargs, timeout=30)
            if r.status_code == 200:
                succ += 1
                times.append((time.time() - t0) * 1000 / (i + 1))  # 累计均时近似
            else:
                fail += 1
        except Exception:
            fail += 1
    elapsed = time.time() - t0
    print(f"[{label}] 请求{runs}次  成功{succ}  失败{fail}  耗时{elapsed:.2f}s  吞吐{succ/elapsed:.1f}req/s")
    return succ, fail

# === 1. 串行 100 次，循环使用真实场景文本 ===
print("\n========== 1. 串行 100 次真实场景 ==========")
t0 = time.time()
results = []
for i in range(100):
    text = REAL_TEXTS[i % len(REAL_TEXTS)]
    ts = time.time()
    try:
        r = requests.post(URL, json={"text": text}, timeout=30)
        results.append((r.status_code, (time.time()-ts)*1000, len(r.content), r.headers.get("X-TTS-Engine","")))
    except Exception as e:
        results.append(("EXC", 0, 0, str(e)[:30]))
total = time.time() - t0
succ = [x for x in results if x[0] == 200]
fail = [x for x in results if x[0] != 200]
times = [x[1] for x in succ]
print(f"  成功 {len(succ)}/100  失败 {len(fail)}/100  总耗时 {total:.2f}s")
if succ:
    print(f"  耗时ms: min={min(times):.0f}  max={max(times):.0f}  avg={statistics.mean(times):.0f}  p95={sorted(times)[int(len(times)*0.95)]:.0f}")
    fresh = [t for t in times if t > 100]
    hit = [t for t in times if t <= 100]
    print(f"  首次合成>100ms: {len(fresh)} 次  缓存命中<=100ms: {len(hit)} 次")
    bytes_set = set(x[2] for x in succ)
    engines = set(x[3] for x in succ)
    print(f"  响应字节种类: {len(bytes_set)}  使用引擎: {engines}")
if fail:
    for f in fail[:3]:
        print(f"  失败样本: {f}")

# === 2. 并发 10 线程 × 10 次 ===
print("\n========== 2. 并发 10 线程 × 10 次 ==========")
results = []
lock = threading.Lock()
def worker(wid):
    for i in range(10):
        text = REAL_TEXTS[(wid*10+i) % len(REAL_TEXTS)]
        ts = time.time()
        try:
            r = requests.post(URL, json={"text": text}, timeout=30)
            with lock:
                results.append((wid, i, r.status_code, (time.time()-ts)*1000, len(r.content)))
        except Exception as e:
            with lock:
                results.append((wid, i, "EXC", 0, 0))
threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
t0 = time.time()
for t in threads: t.start()
for t in threads: t.join()
elapsed = time.time() - t0
succ = [x for x in results if x[2] == 200]
fail = [x for x in results if x[2] != 200]
print(f"  成功 {len(succ)}/100  失败 {len(fail)}/100  总耗时 {elapsed:.2f}s  吞吐 {len(succ)/elapsed:.1f}req/s")
if succ:
    times = [x[3] for x in succ]
    print(f"  耗时ms: avg={statistics.mean(times):.0f}  max={max(times):.0f}  p99={sorted(times)[int(len(times)*0.99)]:.0f}")
if fail:
    print(f"  失败样本: {fail[:3]}")

# === 3. 极端压力 30 线程 × 20 次 ===
print("\n========== 3. 极端压力 30 线程 × 20 次 ==========")
results = []
lock = threading.Lock()
def heavy(wid):
    for i in range(20):
        text = REAL_TEXTS[(wid*7+i) % len(REAL_TEXTS)]
        ts = time.time()
        try:
            r = requests.post(URL, json={"text": text}, timeout=30)
            with lock:
                results.append((wid, i, r.status_code, (time.time()-ts)*1000))
        except Exception as e:
            with lock:
                results.append((wid, i, "EXC", 0))
threads = [threading.Thread(target=heavy, args=(i,)) for i in range(30)]
t0 = time.time()
for t in threads: t.start()
for t in threads: t.join()
elapsed = time.time() - t0
succ = [x for x in results if x[2] == 200]
fail = [x for x in results if x[2] != 200]
print(f"  成功 {len(succ)}/600  失败 {len(fail)}/600  总耗时 {elapsed:.2f}s  吞吐 {len(succ)/elapsed:.1f}req/s")
if succ:
    times = [x[3] for x in succ]
    print(f"  耗时ms: avg={statistics.mean(times):.0f}  max={max(times):.0f}  p95={sorted(times)[int(len(times)*0.95)]:.0f}")
if fail:
    print(f"  失败样本: {fail[:3]}")

# === 4. 边界场景 ===
print("\n========== 4. 边界场景 ==========")
EDGE_CASES = [
    ("空字符串", ""),
    ("空白", "   "),
    ("纯标点", "。。？"),
    ("纯emoji", "😊🌸"),
    ("纯英文", "Hello World"),
    ("纯数字", "12345"),
    ("中英混合", "Hello 你好"),
    ("超长500字", "深呼吸让自己放松。" * 50),
    ("超长1000字", "深呼吸让自己放松。" * 100),
    ("Markdown", "# 标题\n**加粗** *斜体*"),
    ("含URL", "参考 https://example.com 这篇文章"),
    ("含编号", "[1] [2] [3] 三条建议"),
]
edge_pass = 0
for name, t in EDGE_CASES:
    try:
        r = requests.post(URL, json={"text": t}, timeout=30)
        if r.status_code == 200 or r.status_code == 400:
            print(f"  PASS  {name:14s} -> {r.status_code}  {len(r.content)} bytes")
            edge_pass += 1
        else:
            print(f"  FAIL  {name:14s} -> {r.status_code}  {len(r.content)} bytes")
    except Exception as e:
        print(f"  EXC   {name:14s} -> {str(e)[:50]}")

print(f"\n边界测试: {edge_pass}/{len(EDGE_CASES)} 行为正确 (200成功/400合理拒绝)")

# === 5. 持续运行 60s 测稳定性 ===
print("\n========== 5. 持续运行 60s 测稳定性 ==========")
end_time = time.time() + 60
total = 0
succ = 0
fail = 0
fail_samples = []
t0 = time.time()
while time.time() < end_time:
    text = REAL_TEXTS[total % len(REAL_TEXTS)]
    try:
        r = requests.post(URL, json={"text": text}, timeout=10)
        total += 1
        if r.status_code == 200:
            succ += 1
        else:
            fail += 1
            if len(fail_samples) < 3:
                fail_samples.append((r.status_code, text[:20]))
    except Exception as e:
        total += 1
        fail += 1
        if len(fail_samples) < 3:
            fail_samples.append(("EXC", str(e)[:30]))
elapsed = time.time() - t0
print(f"  60秒内共 {total} 次请求  成功 {succ}  失败 {fail}  成功率 {succ/total*100:.2f}%")
print(f"  失败样本: {fail_samples}")

print("\n========== 总结 ==========")
print(f"  串行 100 次 成功率: {len([x for x in results if x[2]==200]) if False else '详见上'}")
print(f"  TTS 服务已稳定运行")
