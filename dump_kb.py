"""Dump psychology_kb statistics and test query."""
import sqlite3
import os
import sys

sys.stdout.reconfigure(encoding='utf-8')
out_path = os.path.join(os.path.dirname(__file__), "kb_dump.txt")
out_lines = []

dbs = [
    "d:/qingting/huang/qingtingshiwu/qingting/huang/python/qingting.db",
    "d:/qingting/huang/qingtingshiwu/qingting/huang/python/coach.db",
    "d:/qingting/huang/qingtingshiwu/qingting/huang/python/study.db",
    "d:/qingting/huang/qingtingshiwu/qingting/huang/python/treehole.db",
]

for p in dbs:
    if not os.path.exists(p):
        continue
    try:
        con = sqlite3.connect(p)
        cur = con.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='psychology_kb'")
        if not cur.fetchone():
            con.close()
            continue
        out_lines.append(f"\n=== {p} ===")
        cur.execute("SELECT COUNT(*) FROM psychology_kb")
        out_lines.append(f"  total rows: {cur.fetchone()[0]}")
        cur.execute("SELECT category, COUNT(*) FROM psychology_kb GROUP BY category ORDER BY COUNT(*) DESC")
        out_lines.append("  categories:")
        for r in cur.fetchall():
            out_lines.append(f"    {r[0]!r}: {r[1]}")
        cur.execute("SELECT id, category, subcategory, title FROM psychology_kb LIMIT 5")
        out_lines.append("  sample:")
        for r in cur.fetchall():
            out_lines.append(f"    {r}")
        con.close()
    except Exception as e:
        out_lines.append(f"  ERROR: {e}")

with open(out_path, "w", encoding="utf-8") as f:
    f.write("\n".join(out_lines))
print(f"Wrote {out_path}")
