# -*- coding: utf-8 -*-
"""清理验证产生的测试数据（指向服务器实际使用的 DB 文件）"""
import sqlite3, os

DB_DIR = r"d:\qingting\huang\qingtingshiwu\qingting\huang"
coach_db = os.path.join(DB_DIR, "coach.db")    # follow_up_task, conversation_records, roleplay_session
treehole_db = os.path.join(DB_DIR, "treehole.db")  # crisis_alert, chat_session, chat_record
qingting_db = os.path.join(DB_DIR, "qingting.db")  # conversation_record(谈话记录)

# 1. coach.db: 测试跟进任务 / 测试谈话记录
c = sqlite3.connect(coach_db)
for t, where in [
    ("follow_up_task", "note LIKE '%测试%' OR note LIKE '%验证%' OR student_name LIKE '%测试%'"),
    ("conversation_records", "content LIKE '%验证%' OR content LIKE '%测试%'"),
]:
    try:
        cur = c.execute(f"DELETE FROM {t} WHERE {where}")
        print(f"删除 coach.db {t}: {cur.rowcount}")
    except Exception as e:
        print(t, "err:", e)
c.commit(); c.close()

# 2. treehole.db: 测试危机预警（e2e 自动生成的标准文案）
c = sqlite3.connect(treehole_db)
for summary in [
    "该学生在树洞对话中表达了中危消极情绪（极端消极），建议辅导员适时关注。",
    "该学生在树洞对话中表达了高危情绪（自杀倾向），建议辅导员及时关注并介入。",
]:
    try:
        cur = c.execute("DELETE FROM crisis_alert WHERE alert_summary = ?", (summary,))
        if cur.rowcount:
            print(f"删除 treehole.db 危机预警({summary[:20]}...): {cur.rowcount}")
    except Exception as e:
        print("crisis_alert err:", e)
# 测试会话
try:
    cur = c.execute("DELETE FROM chat_session WHERE session_name IN ('e2e测试','最终验证会话')")
    print(f"删除 treehole.db 测试会话: {cur.rowcount}")
except Exception as e:
    print("chat_session err:", e)
c.commit(); c.close()

# 3. qingting.db: 测试谈话记录
c = sqlite3.connect(qingting_db)
try:
    cur = c.execute("DELETE FROM conversation_record WHERE content LIKE '%验证%' OR content LIKE '%测试%'")
    print(f"删除 qingting.db 测试谈话记录: {cur.rowcount}")
except Exception as e:
    print("conversation_record err:", e)
c.commit(); c.close()
print("清理完成")
