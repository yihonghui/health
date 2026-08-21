import requests, json

BASE = 'http://127.0.0.1:8080'

# Login
r = requests.post(f'{BASE}/login', json={'username':'20240101','password':'123456'})
token = r.json()['access_token']
uid = r.json()['user_id']
headers = {'Authorization': f'Bearer {token}'}

print('=== 扩展功能验证 ===')

results = []

# 1. TTS
r = requests.post(f'{BASE}/tts', json={'text':'你好，这是测试','user_id':uid,'speed':0.92})
results.append(('TTS合成', r.status_code == 200, r.status_code))

# 2. 人际沟通对话
r = requests.post(f'{BASE}/coach/chat/interpersonal/{uid}', json={'ask_text':'怎么和室友沟通'}, headers=headers)
results.append(('人际沟通对话', r.status_code == 200, r.status_code))

# 3. 话术风格
r = requests.post(f'{BASE}/coach/interpersonal/phrase-styles', json={'uid':uid,'scenario':'和室友有矛盾','original_text':'你不要这样了'}, headers=headers)
results.append(('话术风格生成', r.status_code == 200, r.status_code))

# 4. 角色扮演start
r = requests.post(f'{BASE}/coach/interpersonal/roleplay/start', json={'uid':uid,'scenario':'室友矛盾','role':'学生'}, headers=headers)
results.append(('角色扮演开始', r.status_code == 200, r.status_code))

# 5. 知识库搜索
r = requests.get(f'{BASE}/coach/kb/items?search=焦虑&limit=5')
results.append(('知识库搜索', r.status_code == 200, r.status_code))

# 6. 知识库分类
r = requests.get(f'{BASE}/coach/kb/categories')
results.append(('知识库分类', r.status_code == 200, r.status_code))

# 7. 心理锦囊列表
r = requests.get(f'{BASE}/coach/kb/items?limit=5')
results.append(('心理锦囊列表', r.status_code == 200, r.status_code))

# 8. 辅导员登录测试
r = requests.post(f'{BASE}/login', json={'username':'T001','password':'123456'})
c_token = r.json()['access_token']
c_headers = {'Authorization': f'Bearer {c_token}'}
c_uid = r.json()['user_id']

# 9. 辅导员面板
r = requests.get(f'{BASE}/counselor/student/{uid}/detail', headers=c_headers)
results.append(('辅导员-学生详情', r.status_code in [200,404], r.status_code))

# 10. 辅导员危机预警
r = requests.get(f'{BASE}/counselor/crisis-alerts', headers=c_headers)
results.append(('辅导员-危机预警', r.status_code == 200, r.status_code))

# 11. 辅导员会话记录
r = requests.get(f'{BASE}/counselor/conversation-records', headers=c_headers)
results.append(('辅导员-会话记录', r.status_code in [200,404], r.status_code))

# 12. 空消息拒绝
r = requests.post(f'{BASE}/coach/chat/interpersonal/{uid}', json={'ask_text':''}, headers=headers)
results.append(('人际沟通空消息拒绝', r.status_code == 422, r.status_code))

# 13. 错误密码拒绝
r = requests.post(f'{BASE}/login', json={'username':'20240101','password':'wrong'})
results.append(('错误密码拒绝', r.status_code == 401, r.status_code))

# 14. 无token访问辅导员接口
r = requests.get(f'{BASE}/counselor/crisis-alerts')
results.append(('无token拒绝', r.status_code in [401,403], r.status_code))

# 15. 树洞流式（需要先创建会话）
r = requests.post(f'{BASE}/treehole/session/{uid}', json={'title':'测试会话'}, headers=headers)
if r.status_code == 200:
    sid = r.json().get('session_id')
    r = requests.post(f'{BASE}/treehole/chat/stream/{uid}', json={'content':'我今天心情不太好','session_id':sid}, headers=headers, stream=True)
    chunks = []
    for chunk in r.iter_content(chunk_size=None):
        if chunk:
            chunks.append(chunk.decode('utf-8'))
    results.append(('树洞流式对话', len(chunks) > 0, r.status_code))
else:
    results.append(('树洞流式对话', False, r.status_code))

# 16. 日常陪伴流式
r = requests.post(f'{BASE}/treehole/chat/friend/stream/{uid}', json={'content':'推荐点好吃的'}, headers=headers, stream=True)
chunks = []
for chunk in r.iter_content(chunk_size=None):
    if chunk:
        chunks.append(chunk.decode('utf-8'))
results.append(('日常陪伴流式', len(chunks) > 0, r.status_code))

pass_count = sum(1 for _, ok, _ in results if ok)
fail_count = sum(1 for _, ok, _ in results if not ok)

for name, ok, code in results:
    print(f'[{"PASS" if ok else "FAIL"}] {name} ({code})')

print(f'\n扩展验证: {pass_count} 通过, {fail_count} 失败')