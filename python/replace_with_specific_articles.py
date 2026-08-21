"""将延伸阅读中的机构主页链接替换为具体文章URL，并去重只保留1-2篇最相关文章。"""
import sqlite3, os
DB = os.path.join(os.path.dirname(__file__), '..', 'coach.db')
conn = sqlite3.connect(DB)
cur = conn.cursor()

# 每个心理学概念对应 1-2 篇具体的中文权威文章
# 优先使用具体文章 URL，而非机构主页
ARTICLE_MAP = {
    # (新标题, 新URL, 来源) 列表
    "Anxiety Disorders": [
        ("焦虑障碍：症状、类型与科学应对", "https://www.pkuph.cn/jsk_zlts_detail/15276.html", "北京大学人民医院"),
        ("焦虑是正常情绪信号，还是需要警惕的疾病？", "https://www.bjcymyy.com/jkcs/7198.html", "北京朝阳医院"),
    ],
    "Anxiety: Overview": [
        ("焦虑是正常情绪信号，还是需要警惕的疾病？", "https://www.bjcymyy.com/jkcs/7198.html", "北京朝阳医院"),
    ],
    "Depression: What You Need to Know": [
        ("出现抑郁表现，就是得了抑郁症吗？", "https://news.cctv.com/2025/05/22/ARTIVmLLFvITfcrxe20mcV2N250522.shtml", "央视网·健康中国"),
        ("我们能为抑郁康复做什么？", "https://www.pkuh6.cn/Html/News/Articles/6623.html", "北京大学第六医院"),
    ],
    "Depression (major depressive disorder)": [
        ("答疑解惑：抑郁症的诊断和用药", "https://www.pkuh6.cn/Html/News/Articles/6212.html", "北京大学第六医院"),
    ],
    "Stress: How to cope better with life's challenges": [
        ("如何帮助案主制定压力的应对策略", "https://www.pkuh6.cn/Html/News/Articles/5950.html", "北京大学第六医院"),
        ("压力像影子一样甩不掉？科学放松的三步法", "https://xljk.gznu.edu.cn/info/1030/22681.htm", "贵州师范大学心理中心"),
    ],
    "Stress Management": [
        ("如何帮助案主制定压力的应对策略", "https://www.pkuh6.cn/Html/News/Articles/5950.html", "北京大学第六医院"),
    ],
    "Emotions": [
        ("如何照顾好自己的情绪？心理调节方法", "http://psy.china.com.cn/2025-12/11/content_43300376.htm", "中国网·心理中国"),
        ("情绪管理：自我接纳 情绪调节对策", "http://psy.china.com.cn/2025-02/26/content_43036606.htm", "中国心理学会"),
    ],
    "Emotional Intelligence": [
        ("如何照顾好自己的情绪？心理调节方法", "http://psy.china.com.cn/2025-12/11/content_43300376.htm", "中国网·心理中国"),
    ],
    "Relationships": [
        ("人际交往的六把钥匙", "https://xljkzx.csuft.edu.cn/info/1191/1891.htm", "中南林业科技大学心理中心"),
        ("9条技巧提升沟通能力 倾听与共情的艺术", "https://3g.china.com/act/ent/11005281/20260428/49455960.html", "央视新闻"),
    ],
    "Healthy Relationships": [
        ("9条技巧提升沟通能力 倾听与共情的艺术", "https://3g.china.com/act/ent/11005281/20260428/49455960.html", "央视新闻"),
    ],
    "Resilience": [
        ("孩子一遇挫折就崩溃？帮孩子淬炼心理韧性", "https://www.beijing.gov.cn/fuwu/bmfw/sy/jrts/202605/t20260527_4668817.html", "国家卫生健康委员会"),
        ("聚焦压力与成长 解码国民心理韧性", "https://czgclinic.pku.edu.cn/xwzx/xyxw/cbd9dc80dee245afa5b2bd6c68cc06c6.htm", "北京大学心理与认知科学学院"),
    ],
    "Self-esteem: Take steps to feel better about yourself": [
        ("青少年心理小药箱：低自尊该怎么办？", "https://www.thepaper.cn/newsDetail_forward_23937539", "上海市精神卫生中心"),
    ],
    "Sleep Disorders": [
        ("睡不着、睡不醒、睡不好——神经内科医生解析全龄段睡眠障碍", "https://wjw.beijing.gov.cn/bmfw_20143/jkzs/jksh/202607/t20260722_4777112.html", "北京清华长庚医院"),
    ],
    "Sleep tips: 6 steps to better sleep": [
        ("五个不吃安眠药也能改善睡眠的办法", "https://m.thepaper.cn/newsDetail_forward_33622436", "澎湃新闻"),
    ],
    "Learning & Memory": [
        ("\"你真的学会了吗？\"——解码学习效率的心理学奥秘", "https://psych.bnu.edu.cn/xwzx/xwdt/2c4365d3690d45888f4c1cb0db0d4437.htm", "北京师范大学心理学部"),
    ],
    "Study Skills": [
        ("计划与行动：时间管理双赢法", "https://www.xljk.sdu.edu.cn/info/1008/11150.htm", "山东大学心理中心"),
        ("打败拖延：解锁高效学习的心理学密码", "https://xl.snut.edu.cn/info/1007/4377.htm", "陕西理工大学心理中心"),
    ],
    "Mental Health: Strengthening Our Response": [
        ("国家卫健委《心理健康素养十条》（上）", "https://yjh.cnnmh.cn/peixun/255.html", "国家心理健康和精神卫生防治中心"),
    ],
    "Suicide Prevention": [
        ("如何评估患者的自杀风险", "https://www.pkuh6.cn/Html/News/Articles/4768.html", "北京大学第六医院"),
        ("北大六院吕秋云：实施心理危机干预有重点人群及科学路径", "https://www.thepaper.cn/newsDetail_forward_30239818", "健康报"),
    ],
    "Mindfulness Meditation: A research-proven way to reduce stress": [
        ("心理健康工具包 | 正念：有效调适心理的科学方法", "https://phc.gzu.edu.cn/2025/0920/c16481a258250/page.htm", "贵州大学心理健康中心"),
    ],
    "Mindfulness": [
        ("正念：解锁心灵平静的钥匙", "https://xljk.jsut.edu.cn/2025/0216/c6426a192851/page.htm", "江苏理工学院心理中心"),
        ("读心书 |《改善情绪的正念疗法》", "https://www.xljk.sdu.edu.cn/info/1007/11545.htm", "山东大学心理中心"),
    ],
    "Self-efficacy": [
        ("从\"我不行\"到\"我可以\"，提升自我效能感的四种方法", "http://m.toutiao.com/group/7187581180559737402/", "北京唯学心理"),
    ],
    "Self-esteem check: Too low or just right?": [
        ("青少年心理小药箱：低自尊该怎么办？", "https://www.thepaper.cn/newsDetail_forward_23937539", "上海市精神卫生中心"),
    ],
    "Time Management": [
        ("计划与行动：时间管理双赢法", "https://www.xljk.sdu.edu.cn/info/1008/11150.htm", "山东大学心理中心"),
    ],
    "Time management: How to set priorities and take control": [
        ("打败拖延：解锁高效学习的心理学密码", "https://xl.snut.edu.cn/info/1007/4377.htm", "陕西理工大学心理中心"),
    ],
    "Mental Health": [
        ("国家卫健委《心理健康素养十条》（上）", "https://yjh.cnnmh.cn/peixun/255.html", "国家心理健康和精神卫生防治中心"),
    ],
    "Understanding Mental Health": [
        ("国家卫健委发布《中国公民健康素养——基本知识与技能（2024年版）》", "http://www.scdc.sh.cn/shjk/rdxx/20240813/8583.html", "国家卫生健康委员会"),
    ],
}

# 1) 先把每个 kb_id 下的所有现有文章链接删除，再插入新的
cur.execute("SELECT id, title, source_org FROM kb_article_links")
rows = cur.fetchall()
print(f"现有文章链接: {len(rows)} 条")

# 统计每个 psychology_kb id 下的旧标题
cur.execute("SELECT kb_id, title FROM kb_article_links")
kb_to_titles = {}
for kb_id, title in cur.fetchall():
    kb_to_titles.setdefault(kb_id, []).append(title)

# 2) 删除所有 kb_article_links 记录
cur.execute("DELETE FROM kb_article_links")
print("已清空 kb_article_links")

# 3) 重新插入具体文章，每个心理学条目只保留1-2篇最相关
inserted = 0
for kb_id, old_titles in kb_to_titles.items():
    # 去重保留每个旧标题对应的新文章
    seen_urls = set()
    new_rows = []
    for old_title in old_titles:
        for new_title, new_url, source in ARTICLE_MAP.get(old_title, []):
            if new_url in seen_urls:
                continue
            seen_urls.add(new_url)
            new_rows.append((new_title, new_url, source))
            if len(new_rows) >= 2:  # 每个 kb_id 最多2篇
                break
        if len(new_rows) >= 2:
            break
    for sort_order, (title, url, source) in enumerate(new_rows):
        cur.execute(
            "INSERT INTO kb_article_links (kb_id, title, url, source_org, sort_order) VALUES (?, ?, ?, ?, ?)",
            (kb_id, title, url, source, sort_order)
        )
        inserted += 1

conn.commit()
print(f"重新插入 {inserted} 条具体文章链接")

# 4) 验证
cur.execute("SELECT COUNT(*) FROM kb_article_links")
print(f"当前 kb_article_links 总数: {cur.fetchone()[0]}")

# 5) 列出所有唯一URL确认是文章而非主页
cur.execute("SELECT DISTINCT url FROM kb_article_links")
urls = [r[0] for r in cur.fetchall()]
homepage_patterns = ["cpsbeijing.org/", "psy.pku.edu.cn/", "psy.tsinghua.edu.cn/", "nhc.gov.cn/zwgk/wslwhyj/list.shtml"]
remaining = [u for u in urls if any(u == h or u == h.rstrip('/') + '/' for h in homepage_patterns)]
print(f"\n仍是机构主页的链接: {len(remaining)} 条")
for u in remaining:
    print(f"  {u}")

# 6) 展示部分新的文章URL
print(f"\n部分具体文章链接:")
for u in urls[:10]:
    print(f"  {u}")

conn.close()
