import requests, json, time
ts = int(time.time())
r = requests.post('http://127.0.0.1:8080/coach/chat/interpersonal/1', json={'ask_text': '怎样和室友有效沟通，解决作息冲突？', 'tag': '人际沟通'}, timeout=30)
d = r.json()
with open(f'test_result_{ts}.json', 'w', encoding='utf-8') as f:
    json.dump(d, f, ensure_ascii=False, indent=2)
print('saved test_result_' + str(ts) + '.json')
