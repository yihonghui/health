import sqlite3

conn = sqlite3.connect(r'd:\qingting\huang\coach.db')
cur = conn.cursor()
cur.execute('SELECT id, title, extracted_summary FROM kb_article_links WHERE extracted_summary IS NOT NULL AND extracted_summary != "" ORDER BY id LIMIT 10')
rows = cur.fetchall()

for r in rows:
    summary = r[2] or ""
    print(f"[{r[0]}] {r[1][:30]}...")
    print(f"  字数: {len(summary)}")
    print(f"  前100字: {summary[:100]}")
    print()

conn.close()
