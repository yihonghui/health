import requests, json
# 测试用户截图中的"失恋"条目 id=63
r = requests.get('http://127.0.0.1:8080/coach/kb/item/63')
d = r.json()
print("标题:", d.get('title'))
print("分类:", d.get('category'), '/', d.get('subcategory'))
print("延伸阅读文章数:", len(d.get('related_articles', [])))
for a in d.get('related_articles', []):
    print(f"  - [{a['title']}]")
    print(f"    来源: {a.get('source_org')}")
    print(f"    URL: {a.get('url')}")

# 测试搜索 失眠
print("\n=== 搜索 '失眠' ===")
r2 = requests.get('http://127.0.0.1:8080/coach/kb/items?search=' + '失眠' + '&limit=20')
d2 = r2.json()
print(f"总数: {d2.get('total')}")
for it in d2.get('items', []):
    print(f"  - id={it['id']} | {it['title']} ({it['category']}/{it.get('subcategory', '')})")
