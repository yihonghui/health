import sqlite3

conn = sqlite3.connect(r'd:\qingting\huang\coach.db')
cur = conn.cursor()

# 检查知识库条目的总结字数
print("=== 知识库条目总结字数 ===")
cur.execute("""
    SELECT id, title, length(summary) as summary_len, length(content) as content_len
    FROM psychology_kb
    ORDER BY id DESC
    LIMIT 10
""")
for row in cur.fetchall():
    print(f"[{row[0]}] {row[1][:30]}... 摘要:{row[2]}字 内容:{row[3]}字")

# 检查延伸阅读链接
print("\n=== 延伸阅读链接 ===")
cur.execute("""
    SELECT kb_id, title, url, extracted_summary
    FROM kb_article_links
    WHERE extracted_summary IS NOT NULL AND extracted_summary != ''
    ORDER BY kb_id DESC
    LIMIT 10
""")
for row in cur.fetchall():
    summary = row[3] or ""
    print(f"KB[{row[0]}] {row[1][:30]}...")
    print(f"  URL: {row[2]}")
    print(f"  摘要字数: {len(summary)}")
    print(f"  摘要前100字: {summary[:100]}...")
    print()

conn.close()
