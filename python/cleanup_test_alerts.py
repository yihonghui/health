# -*- coding: utf-8 -*-
"""检查 qingting.db 中测试谈话记录"""
import sqlite3

for dbname in ["qingting.db"]:
    db = r"d:\qingting\huang\qingtingshiwu\qingting\huang\\" + dbname
    c = sqlite3.connect(db)
    tabs = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    hit = [t for t in tabs if "conversation" in t or "record" in t]
    print(dbname, "tables:", hit)
    for t in hit:
        try:
            cols = [x[1] for x in c.execute(f"PRAGMA table_info({t})")]
            rows = c.execute(f"SELECT * FROM {t}").fetchall()
            print(" ", t, "rows:", len(rows), "cols:", cols)
        except Exception as e:
            print("  err", t, e)
    c.close()
