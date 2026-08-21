"""为 kb_article_links 表添加 AI 提取字段"""
import sqlite3
import re

DB = r'd:\qingting\huang\coach.db'
conn = sqlite3.connect(DB)
cur = conn.cursor()

# 检查现有列
cur.execute("PRAGMA table_info(kb_article_links)")
existing = {row[1] for row in cur.fetchall()}

# 需要添加的列
new_cols = [
    ("extracted_summary", "TEXT", "AI 提取的 200 字总结"),
    ("extracted_points", "TEXT", "AI 提取的核心要点（JSON 数组）"),
    ("extracted_at", "DATETIME", "提取时间"),
    ("extraction_status", "VARCHAR(20) DEFAULT 'pending'", "pending/done/failed"),
    ("content_hash", "VARCHAR(32)", "原文 hash，用于检测更新"),
]

# 安全校验：列名只允许字母、数字、下划线
def safe_column_name(name):
    if not re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', name):
        raise ValueError(f"非法列名: {name}")
    return name

# 安全校验：类型定义白名单
SAFE_TYPES = {'TEXT', 'INTEGER', 'REAL', 'BLOB', 'DATETIME', 'VARCHAR(20)', 'VARCHAR(32)', 
              "VARCHAR(20) DEFAULT 'pending'"}

def safe_column_type(typ):
    # 提取基础类型（去掉 DEFAULT 等修饰符）
    base_type = typ.split()[0] if ' ' in typ else typ
    if base_type not in SAFE_TYPES and not re.match(r'^VARCHAR\(\d+\)$', base_type):
        raise ValueError(f"非法列类型: {typ}")
    return typ

added = 0
for col, typ, comment in new_cols:
    if col not in existing:
        # 使用白名单校验后的列名和类型
        safe_col = safe_column_name(col)
        safe_typ = safe_column_type(typ)
        cur.execute(f"ALTER TABLE kb_article_links ADD COLUMN {safe_col} {safe_typ}")
        print(f"  + 添加列: {safe_col}  ({comment})")
        added += 1
    else:
        print(f"  = 已存在: {col}")

# 创建索引加速按状态查询
cur.execute("CREATE INDEX IF NOT EXISTS idx_kb_article_status ON kb_article_links(extraction_status)")

conn.commit()
print(f"\n完成，新增 {added} 列")
cur.execute("PRAGMA table_info(kb_article_links)")
print("\n当前表结构:")
for row in cur.fetchall():
    print(f"  {row[1]:25s} {row[2]}")
conn.close()
