# -*- coding: utf-8 -*-
"""AI 智能体稳定性压测：树洞倾听 / 日常陪伴 / 人际沟通 三模式全覆盖。
覆盖：串行、并发、SSE流式完整性、边界输入、历史记录接口。
"""
import requests
import time
import threading
import statistics
import sqlite3
import os
import json

BASE = "http://127.0.0.1:8080"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

TREEHOLE_TEXTS = [
    "最近压力好大，总觉得喘不过气来。",
    "室友关系让我很烦恼，不知道该怎么相处。",
    "马上就要考试了，我好焦虑，睡不着觉。",
    "最近失恋了，感觉做什么都没意思。",
    "和爸妈吵架了，心里很难受。",
    "感觉人生很迷茫，不知道未来该做什么。",
    "今天被老师批评了，有点委屈。",
    "最近总是失眠，脑子停不下来。",
]
FRIEND_TEXTS = [
    "今天天气不错，想聊聊。",
    "有什么好看的剧推荐吗？",
    "最近听什么歌好？",
    "周末去哪玩比较好？",
    "推荐点好吃的吧。",
    "今天有点无聊，陪我聊聊天。",
]
INTER_TEXTS = [
    ("如何拒绝室友的不合理请求？", "宿舍关系"),
    ("怎么跟不喜欢的人合作？", "同学关系"),
    ("跟老师沟通时紧张怎么办？", "师生关系"),
    ("如何向同学表达自己的想法？", "同学关系"),
    ("跟朋友产生误会怎么化解？", "朋友关系"),
]


def find_user_id():
    """在候选数据库中找到第一个有效用户 id。"""
    dbs = ["users.db", "qingting.db", "treehole.db", "coach.db", "study.db"]
    for db in dbs:
        p = os.path.join(BASE_DIR, "python", db)
        if not os.path.exists(p):
            p = os.path.join(BASE_DIR, db)
        if not os.path.exists(p):
            continue
        try:
            con = sqlite3.connect(p)
            cur = con.cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='users'")
            if cur.fetchone():
                cur.execute("SELECT id FROM users ORDER BY id LIMIT 1")
                row = cur.fetchone()
                con.close()
                if row:
                    return row[0]
            con.close()
        except Exception:
            continue
    raise RuntimeError("未找到有效用户")


def parse_sse(resp):
    """从响应文本中解析 SSE 事件，返回 (事件列表, 是否收到done, 拼接内容)。"""
    events = []
    done = False
    content = ""
    for line in resp.splitlines():
        if line.startswith("data: "):
            try:
                obj = json.loads(line[6:])
                events.append(obj)
                if obj.get("done"):
                    done = True
                if obj.get("content"):
                    content += obj["content"]
            except Exception:
                pass
        elif line.startswith("event: "):
            pass
    return events, done, content


def sse_post(path, payload, timeout=120):
    """请求 SSE 流式接口，返回 (status, done, content_len, elapsed_ms, err)。"""
    t0 = time.time()
    try:
        with requests.post(BASE + path, json=payload, stream=True, timeout=timeout) as r:
            text = ""
            for chunk in r.iter_content(chunk_size=None):
                if chunk:
                    text += chunk.decode("utf-8", errors="replace")
            elapsed = (time.time() - t0) * 1000
            events, done, content = parse_sse(text)
            return r.status_code, done, len(content), elapsed, None
    except Exception as e:
        return 0, False, 0, (time.time() - t0) * 1000, str(e)[:80]


def report(name, results, n):
    succ = [x for x in results if x[0] == 200]
    times = [x[3] for x in succ]
    fail = [x for x in results if x[0] != 200]
    print(f"[{name}] 请求{n}次  成功{len(succ)}  失败{len(fail)}")
    if times:
        print(f"        耗时ms: min={min(times):.0f} max={max(times):.0f} avg={statistics.mean(times):.0f} p95={sorted(times)[int(len(times)*0.95)]:.0f}")
    if fail:
        for f in fail[:3]:
            print(f"        失败样本: status={f[0]} err={f[5] or ''} done={f[1]}")


def serial_stream(path, payloads, label):
    print(f"\n=== 串行测试: {label} ({len(payloads)}次) ===")
    results = []
    for i, p in enumerate(payloads):
        status, done, clen, elapsed, err = sse_post(path, p)
        results.append((status, done, clen, elapsed, i, err))
    for status, done, clen, elapsed, i, err in results:
        if status != 200:
            print(f"  [FAIL] #{i} status={status} done={done} err={err}")
        elif not done:
            print(f"  [FAIL] #{i} status=200 但未收到 done 事件! content_len={clen}")
    ok = sum(1 for s, d, c, e, i, err in results if s == 200 and d)
    print(f"  结果: 完成 {ok}/{len(results)}")
    return results


def concurrent_stream(path, payloads, threads_n, label):
    print(f"\n=== 并发测试: {label} ({threads_n}线程) ===")
    results = []
    lock = threading.Lock()

    def worker(tid):
        for i in range(2):
            p = payloads[(tid * 2 + i) % len(payloads)]
            status, done, clen, elapsed, err = sse_post(path, p)
            with lock:
                results.append((status, done, clen, elapsed, f"t{tid}-{i}", err))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(threads_n)]
    t0 = time.time()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    wall = time.time() - t0
    ok = sum(1 for s, d, c, e, tag, err in results if s == 200 and d)
    print(f"  结果: 完成 {ok}/{len(results)}  总耗时 {wall:.2f}s  吞吐 {len(results)/wall:.1f} req/s")
    for s, d, c, e, tag, err in results:
        if s != 200 or not d:
            print(f"  [FAIL] {tag} status={s} done={d} err={err}")
    return results


def edge_cases(user_id):
    print("\n=== 边界测试 ===")
    # 创建会话用于边界测试
    r = requests.post(f"{BASE}/treehole/session/{user_id}", json={"session_name": "边界测试"}, timeout=15)
    sid = r.json().get("session_id") if r.status_code == 200 else None
    print(f"  创建会话: status={r.status_code} session_id={sid}")

    cases = [
        ("空内容", {"session_id": sid, "content": ""}, 422),
        ("超长2001字", {"session_id": sid, "content": "压" * 2001}, 422),
        ("恰好2000字", {"session_id": sid, "content": "压" * 2000}, 200),
        ("纯标点", {"session_id": sid, "content": "。。。？？"}, 200),
        ("emoji", {"session_id": sid, "content": "今天好累 😩😩"}, 200),
        ("英文", {"session_id": sid, "content": "I feel so tired today."}, 200),
    ]
    for name, body, expect in cases:
        try:
            rr = requests.post(f"{BASE}/treehole/chat/{user_id}", json=body, timeout=120)
            verdict = "PASS" if rr.status_code == expect else "FAIL"
            print(f"  {verdict}  {name:12s} -> {rr.status_code} (期望{expect}) reply_len={len(rr.json().get('ai_reply','')) if rr.status_code==200 else 0}")
        except Exception as e:
            print(f"  EXC   {name:12s} -> {str(e)[:50]}")


def history_tests(user_id):
    print("\n=== 历史记录接口 ===")
    try:
        r = requests.get(f"{BASE}/treehole/sessions/{user_id}", timeout=15)
        print(f"  /treehole/sessions/{user_id} -> {r.status_code}")
    except Exception as e:
        print(f"  /treehole/sessions/{user_id} -> EXC {str(e)[:40]}")
    try:
        r = requests.get(f"{BASE}/treehole/chat/friend/history/{user_id}", timeout=15)
        print(f"  /treehole/chat/friend/history/{user_id} -> {r.status_code} count={len(r.json()) if r.status_code==200 else '-'}")
    except Exception as e:
        print(f"  /treehole/chat/friend/history/{user_id} -> EXC {str(e)[:40]}")


def main():
    print("=" * 60)
    print("AI 智能体稳定性压测开始")
    print("=" * 60)
    uid = find_user_id()
    print(f"测试用户 id = {uid}")

    # 0. 基础连通性
    r = requests.get(BASE + "/", timeout=10)
    print(f"根路径: {r.status_code}")

    # 1. 创建树洞会话
    r = requests.post(f"{BASE}/treehole/session/{uid}", json={"session_name": "稳定性压测"}, timeout=15)
    print(f"创建树洞会话: {r.status_code} {r.json() if r.status_code==200 else r.text[:100]}")
    sid = r.json().get("session_id") if r.status_code == 200 else None
    if not sid:
        print("!! 无法创建树洞会话，测试中止")
        return
    print(f"session_id = {sid}")

    # 2. 树洞倾听 - 非流式串行
    print("\n=== 树洞倾听 非流式 /treehole/chat/{uid} ===")
    results = []
    for i, txt in enumerate(TREEHOLE_TEXTS):
        t0 = time.time()
        try:
            rr = requests.post(f"{BASE}/treehole/chat/{uid}", json={"session_id": sid, "content": txt}, timeout=120)
            results.append((rr.status_code, True, 0, (time.time()-t0)*1000, i, ""))
        except Exception as e:
            results.append((0, False, 0, (time.time()-t0)*1000, i, str(e)[:50]))
    report("树洞非流式", results, len(TREEHOLE_TEXTS))

    # 3. 树洞倾听 - SSE 串行
    stream_payloads = [{"session_id": sid, "content": t} for t in TREEHOLE_TEXTS]
    serial_stream("/treehole/chat/stream/" + str(uid), stream_payloads, "树洞SSE串行")

    # 4. 树洞倾听 - SSE 并发
    concurrent_stream("/treehole/chat/stream/" + str(uid), stream_payloads, 5, "树洞SSE并发5线程")

    # 5. 日常陪伴 - SSE 串行
    friend_payloads = [{"content": t} for t in FRIEND_TEXTS]
    serial_stream("/treehole/chat/friend/stream/" + str(uid), friend_payloads, "日常陪伴SSE串行")

    # 6. 日常陪伴 - SSE 并发
    concurrent_stream("/treehole/chat/friend/stream/" + str(uid), friend_payloads, 5, "日常陪伴SSE并发5线程")

    # 7. 人际沟通 - 串行
    print("\n=== 人际沟通 /coach/chat/interpersonal/{uid} ===")
    results = []
    for i, (ask, tag) in enumerate(INTER_TEXTS):
        t0 = time.time()
        try:
            rr = requests.post(f"{BASE}/coach/chat/interpersonal/{uid}", json={"ask_text": ask, "tag": tag}, timeout=120)
            rlen = len(rr.json().get("reply", "")) if rr.status_code == 200 else 0
            results.append((rr.status_code, rlen > 0, rlen, (time.time()-t0)*1000, i, ""))
        except Exception as e:
            results.append((0, False, 0, (time.time()-t0)*1000, i, str(e)[:50]))
    report("人际沟通", results, len(INTER_TEXTS))

    # 8. 边界
    edge_cases(uid)

    # 9. 历史接口
    history_tests(uid)

    print("\n" + "=" * 60)
    print("压测完成")
    print("=" * 60)


if __name__ == "__main__":
    main()
