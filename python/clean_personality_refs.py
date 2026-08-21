"""清理旧人格测试数据：将 analysis 中的【参考来源】部分剥离到 references 字段"""
import sqlite3
import json
import re

DB = r'd:\qingting\huang\coach.db'
c = sqlite3.connect(DB)
cur = c.cursor()

# 查找所有 analysis 中包含【参考来源】的记录
cur.execute("SELECT id, analysis, \"references\" FROM personality_test WHERE analysis LIKE '%参考来源%' AND analysis LIKE '%【%'")
rows = cur.fetchall()
print(f"找到 {len(rows)} 条需要清理的记录")

fixed = 0
for row_id, analysis, old_refs in rows:
    # 分离分析正文和参考文献
    # 匹配 【参考来源】 及其后面的内容
    m = re.search(r'【参考来源】', analysis)
    if m:
        pure_analysis = analysis[:m.start()].strip()
        ref_section = analysis[m.start():].strip()

        # 尝试解析已有的 references
        refs = []
        if old_refs:
            try:
                refs = json.loads(old_refs)
            except:
                pass

        # 如果 references 为空，尝试从 ref_section 提取
        if not refs and ref_section:
            # 提取 [1] [2] 等编号的来源
            ref_pattern = re.findall(r'\[(\d+)\]\s*(.+?)(?=\[\d+\]|$)', ref_section.replace('【参考来源】', ''), re.DOTALL)
            for idx, ref_text in ref_pattern:
                ref_text = ref_text.strip().rstrip('。').rstrip('.')
                # 尝试解析 "标题 — 作者. (年份). 《书名》. 出版社"
                parts = ref_text.split('—')
                title = parts[0].strip() if parts else ref_text
                source = parts[1].strip() if len(parts) > 1 else ''
                refs.append({
                    "index": int(idx),
                    "title": title,
                    "category": "",
                    "source": source
                })

        refs_json = json.dumps(refs, ensure_ascii=False) if refs else ""

        cur.execute(
            "UPDATE personality_test SET analysis = ?, [references] = ? WHERE id = ?",
            (pure_analysis, refs_json, row_id)
        )
        fixed += 1
        print(f"  [{row_id}] 已清理: {len(pure_analysis)}字分析 + {len(refs)}条参考文献")

c.commit()
c.close()
print(f"\n完成：清理了 {fixed} 条记录")
