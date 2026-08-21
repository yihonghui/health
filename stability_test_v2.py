"""TTS 稳定性压测：单线程、并发、长文本、缓存命中率。"""
import requests, time, threading, statistics, json
from collections import Counter

URL = "http://127.0.0.1:8080/tts"
TEXTS = [
    "你好呀，我是小青。",
    "今天感觉怎么样？",
    "试试 4-7-8 呼吸法：吸气 4 秒，屏息 7 秒，呼气 8 秒。",
    "当你感到焦虑时，可以先停下来，把注意力放在呼吸上，慢慢地让自己平静下来。",
    "【心灵锦囊】① 睡前 1 小时不看手机；② 用 4-7-8 呼吸法放松；③ 听一些舒缓的 ASMR。",
    "https://example.com 这个链接可以参考一下。",
    "保持规律作息，固定时间睡觉起床，对睡眠质量提升非常有帮助。",
    "失恋是一件很痛的事，但时间会慢慢治愈一切。你现在可以做的是：允许自己难过，照顾好身体，向朋友倾诉。",
]

# ----- 1) 串行：测 50 次 -----
def serial_test():
    print("\n========== 1) 串行测试 50 次 ==========")
    results = []
    for i in range(50):
        text = TEXTS[i % len(TEXTS)]
        t0 = time.time()
        try:
            r = requests.post(URL, json={"text": text}, timeout=30)
            elapsed = time.time() - t0
            results.append({
                "i": i, "code": r.status_code,
                "ms": round(elapsed * 1000),
                "bytes": len(r.content) if r.status_code == 200 else 0,
                "engine": r.headers.get("X-TTS-Engine", ""),
                "cache": "memory" if r.elapsed.total_seconds() < 0.01 else "fresh"
            })
        except Exception as e:
            results.append({"i": i, "code": "EXC", "ms": 0, "bytes": 0, "error": str(e)[:60]})
    success = [x for x in results if x.get("code") == 200]
    times = [x["ms"] for x in success]
    fail = [x for x in results if x.get("code") != 200]
    print(f"成功: {len(success)}/50  失败: {len(fail)}")
    if success:
        print(f"耗时(ms): min={min(times)}  max={max(times)}  avg={int(statistics.mean(times))}  median={int(statistics.median(times))}")
        print(f"首字节≤100ms 的: {len([t for t in times if t <= 100])} 次 (缓存命中)")
        print(f"首字节>100ms 的: {len([t for t in times if t > 100])} 次 (真正合成)")
    if fail:
        print(f"失败样本: {fail[:3]}")
    return len(success), len(fail)


# ----- 2) 并发：5 个线程各 10 次 -----
def concurrency_test():
    print("\n========== 2) 并发测试 5线程 × 10次 ==========")
    results = []
    lock = threading.Lock()

    def worker(thread_id):
        for i in range(10):
            text = TEXTS[(thread_id * 10 + i) % len(TEXTS)]
            t0 = time.time()
            try:
                r = requests.post(URL, json={"text": text}, timeout=30)
                elapsed = time.time() - t0
                with lock:
                    results.append({
                        "t": thread_id, "i": i, "code": r.status_code,
                        "ms": round(elapsed * 1000),
                        "bytes": len(r.content) if r.status_code == 200 else 0
                    })
            except Exception as e:
                with lock:
                    results.append({"t": thread_id, "i": i, "code": "EXC", "error": str(e)[:60]})

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(5)]
    t0 = time.time()
    for t in threads: t.start()
    for t in threads: t.join()
    wall = time.time() - t0

    success = [x for x in results if x.get("code") == 200]
    fail = [x for x in results if x.get("code") != 200]
    times = [x["ms"] for x in success]
    print(f"总请求: 50  总耗时: {wall:.2f}s  吞吐: {len(success) / wall:.1f} req/s")
    print(f"成功: {len(success)}/50  失败: {len(fail)}")
    if success:
        print(f"耗时(ms): min={min(times)}  max={max(times)}  avg={int(statistics.mean(times))}  p95={int(sorted(times)[int(len(times)*0.95)])}")
    if fail:
        print(f"失败样本: {fail[:3]}")
    return len(success), len(fail)


# ----- 3) 长文本 -----
def long_text_test():
    print("\n========== 3) 长文本测试 ==========")
    long_text = "深呼吸，让自己放松。重复三次这样的呼吸节奏。" * 8  # ~120 字
    print(f"文本长度: {len(long_text)} 字")
    t0 = time.time()
    try:
        r = requests.post(URL, json={"text": long_text}, timeout=60)
        elapsed = time.time() - t0
        print(f"状态: {r.status_code}  耗时: {elapsed:.2f}s  大小: {len(r.content)} bytes")
        return r.status_code == 200
    except Exception as e:
        print(f"失败: {e}")
        return False


# ----- 4) 同一文本连发 20 次（验证缓存） -----
def cache_test():
    print("\n========== 4) 缓存命中测试 (同文本20次) ==========")
    text = "缓存测试：这是一个固定的文本。"
    times = []
    for i in range(20):
        t0 = time.time()
        r = requests.post(URL, json={"text": text}, timeout=15)
        elapsed = time.time() - t0
        if r.status_code == 200:
            times.append(round(elapsed * 1000))
    if times:
        hit = [t for t in times if t <= 50]
        miss = [t for t in times if t > 50]
        print(f"成功 {len(times)}/20  缓存命中(<=50ms): {len(hit)}  首次合成(>50ms): {len(miss)}")
        if times:
            print(f"耗时分布: 首请求 {times[0]}ms  末请求 {times[-1]}ms  平均 {int(statistics.mean(times))}ms")


# ----- 5) 特殊文本 -----
def edge_cases():
    print("\n========== 5) 边界测试 ==========")
    cases = [
        ("空字符串", ""),
        ("纯标点", "。。？？"),
        ("英文", "Hello, this is a test."),
        ("数字", "1234567890"),
        ("emoji", "你好 😊🌸"),
        ("极长单段(800字)", "学" * 800),
    ]
    for name, t in cases:
        try:
            r = requests.post(URL, json={"text": t}, timeout=30)
            print(f"  {name:20s} → {r.status_code}  {len(r.content)} bytes")
        except Exception as e:
            print(f"  {name:20s} → 异常: {str(e)[:60]}")


if __name__ == "__main__":
    print("TTS 稳定性压测开始...")
    s1, f1 = serial_test()
    s2, f2 = concurrency_test()
    long_text_test()
    cache_test()
    edge_cases()

    total = s1 + s2 + 50  # 50 串行 + 50 并发 + 20 缓存 = 120
    fail_total = f1 + f2
    print(f"\n========== 综合结果 ==========")
    print(f"主要请求成功率: {(s1+s2)/100*100:.1f}%  失败: {f1+f2}/100")
    if (s1 + s2) == 100:
        print("✅ 稳定性达标")
    else:
        print("⚠️  有失败请求")
