"""Inspect psychology_kb for understanding data."""
import sqlite3
import os
import sys

sys.stdout.reconfigure(encoding='utf-8')
out_lines = []
out_path = os.path.join(os.path.dirname(__file__), "kb_inspect.txt")

# Try several locations
candidates = [
    "d:/qingting/huang/qingtingshiwu/qingting/huang/python/qingting.db",
    "d:/qingting/huang/qingtingshiwu/qingting/huang/python/coach.db",
    "d:/qingting/huang/qingtingshiwu/qingting/huang/python/study.db",
    "d:/qingting/huang/qingtingshiwu/qingting/huang/python/treehole.db",
    "d:/qingting/huang/qingtingshiwu/qingting/huang/qingting.db",
    "d:/qingting/huang/qingtingshiwu/qingting/huang/coach.db",
]

db = None
for p in candidates:
    if not os.path.exists(p):
        continue
    con = sqlite3.connect(p)
    cur = con.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='psychology_kb'")
    if cur.fetchone():
        db = p
        break
    con.close()

if not db:
    out_lines.append("ERROR: psychology_kb not found in any db")
else:
    out_lines.append(f"DB: {db}")
    cur = con.cursor()
    cur.execute("SELECT id, category, subcategory, title, brief FROM psychology_kb ORDER BY category, id")
    out_lines.append(f"Total rows: {cur.rowcount}")
    out_lines.append("")
    out_lines.append("All items:")
    for r in cur.fetchall():
        out_lines.append(f"  [{r[0]:3d}] [{r[1]}] {r[2] or ''} | {r[3]}")

    cur.execute("SELECT category, COUNT(*) FROM psychology_kb GROUP BY category ORDER BY category")
    out_lines.append("")
    out_lines.append("Category counts:")
    for r in cur.fetchall():
        out_lines.append(f"  {r[0]!r}: {r[1]}")
    con.close()

with open(out_path, "w", encoding="utf-8") as f:
    f.write("\n".join(out_lines))
print(f"Wrote {out_path}")
