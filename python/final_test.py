import urllib.request, json

def test_chat(query, label):
    data = json.dumps({"content": query}).encode('utf-8')
    req = urllib.request.Request(
        'http://localhost:8080/treehole/chat/friend/stream/1',
        data=data,
        headers={'Content-Type': 'application/json'},
        method='POST'
    )
    resp = urllib.request.urlopen(req, timeout=60)
    full_text = ''
    recs = []
    raw = resp.read().decode('utf-8', errors='replace')
    for event_text in raw.split('\n\n'):
        if not event_text.strip():
            continue
        lines = event_text.strip().split('\n')
        event_name = 'message'
        data_payload = ''
        for line in lines:
            if line.startswith('event: '):
                event_name = line[7:].strip()
            elif line.startswith('data: '):
                data_payload += line[6:]
        if event_name == 'recommendations':
            d = json.loads(data_payload)
            recs = d['recommendations']
        elif event_name == 'message':
            try:
                d = json.loads(data_payload)
                if d.get('content'):
                    full_text += d['content']
            except:
                pass
    print(f"\n{'='*60}")
    print(f"[{label}] 用户: {query}")
    print(f"[AI回复]: {full_text[:300]}")
    if recs:
        print(f"[推荐卡片] {len(recs)} 个:")
        for r in recs:
            print(f"  - [{r['category']}] {r['title']} (评分{r['rating']})")
    else:
        print("[推荐卡片] 无")

test_chat("最近有什么好看的剧吗？2026年新出的那种", "近期热播剧")
test_chat("书荒了！有没有2026年最火的网文小说推荐，悬疑或者仙侠都行", "网文推荐")
test_chat("有什么好听的歌吗？最近流行的", "流行音乐")
