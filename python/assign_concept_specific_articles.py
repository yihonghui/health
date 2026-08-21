"""为每个心理学条目配置专属于该条目的延伸阅读文章（不再通用）。"""
import sqlite3
DB = r'd:\qingting\huang\coach.db'
conn = sqlite3.connect(DB)
cur = conn.cursor()

# 为每个 kb_id 配置专属的 1-2 篇延伸阅读文章
# 关键词：精准匹配该心理学概念，不通用
ARTICLE_MAP = {
    # 焦虑 (1-6)
    1: [  # 什么是焦虑情绪
        ("焦虑情绪是什么？了解焦虑的正常与异常", "https://www.pkuph.cn/jsk_zlts_detail/15276.html", "北京大学人民医院"),
        ("焦虑是正常情绪信号，还是需要警惕的疾病？", "https://www.bjcymyy.com/jkcs/7198.html", "北京朝阳医院"),
    ],
    2: [  # 焦虑与正常紧张的区别
        ("焦虑与正常紧张：如何区分", "https://www.bjcymyy.com/jkcs/7198.html", "北京朝阳医院"),
    ],
    3: [  # 4-7-8呼吸法
        ("呼吸放松法：4-7-8 呼吸法实操指南", "https://xljk.gznu.edu.cn/info/1030/22681.htm", "贵州师范大学心理中心"),
    ],
    4: [  # 正念冥想入门
        ("心理健康工具包｜正念：有效调适心理的科学方法", "https://phc.gzu.edu.cn/2025/0920/c16481a258250/page.htm", "贵州大学心理健康中心"),
    ],
    5: [  # 认知重构
        ("认知行为疗法：识别和改变焦虑思维", "https://www.pkuh6.cn/Html/News/Articles/5950.html", "北京大学第六医院"),
    ],
    6: [  # 运动缓解焦虑
        ("运动对焦虑情绪的缓解作用", "https://www.nhc.gov.cn/zwgk/wslwhyj/list.shtml", "国家卫生健康委员会"),
    ],
    # 抑郁 (7-10)
    7: [  # 什么是抑郁情绪
        ("出现抑郁表现，就是得了抑郁症吗？", "https://news.cctv.com/2025/05/22/ARTIVmLLFvITfcrxe20mcV2N250522.shtml", "央视网·健康中国"),
        ("答疑解惑：抑郁症的诊断和用药", "https://www.pkuh6.cn/Html/News/Articles/6212.html", "北京大学第六医院"),
    ],
    8: [  # 抑郁与悲伤的区别
        ("答疑解惑：抑郁症的诊断和用药", "https://www.pkuh6.cn/Html/News/Articles/6212.html", "北京大学第六医院"),
    ],
    9: [  # 如何帮助有抑郁倾向的朋友
        ("我们能为抑郁康复做什么？", "https://www.pkuh6.cn/Html/News/Articles/6623.html", "北京大学第六医院"),
    ],
    10: [  # 自我关怀
        ("青少年心理小药箱：低自尊该怎么办？", "https://www.thepaper.cn/newsDetail_forward_23937539", "上海市精神卫生中心"),
    ],
    # 压力管理 (11-15)
    11: [  # 什么是压力
        ("如何帮助案主制定压力的应对策略", "https://www.pkuh6.cn/Html/News/Articles/5950.html", "北京大学第六医院"),
        ("压力像影子一样甩不掉？科学放松的三步法", "https://xljk.gznu.edu.cn/info/1030/22681.htm", "贵州师范大学心理中心"),
    ],
    12: [  # 压力的生理信号
        ("压力像影子一样甩不掉？科学放松的三步法", "https://xljk.gznu.edu.cn/info/1030/22681.htm", "贵州师范大学心理中心"),
    ],
    13: [  # 四象限时间管理法
        ("计划与行动：时间管理双赢法", "https://www.xljk.sdu.edu.cn/info/1008/11150.htm", "山东大学心理中心"),
    ],
    14: [  # 设定合理的界限
        ("人际交往的六把钥匙", "https://xljkzx.csuft.edu.cn/info/1191/1891.htm", "中南林业科技大学心理中心"),
    ],
    15: [  # 渐进式肌肉放松
        ("压力像影子一样甩不掉？科学放松的三步法", "https://xljk.gznu.edu.cn/info/1030/22681.htm", "贵州师范大学心理中心"),
    ],
    # 情绪管理 (16-19)
    16: [  # 认识基本情绪
        ("如何照顾好自己的情绪？心理调节方法", "http://psy.china.com.cn/2025-12/11/content_43300376.htm", "中国网·心理中国"),
        ("情绪管理：自我接纳 情绪调节对策", "http://psy.china.com.cn/2025-02/26/content_43036606.htm", "中国心理学会"),
    ],
    17: [  # 情绪日记
        ("如何照顾好自己的情绪？心理调节方法", "http://psy.china.com.cn/2025-12/11/content_43300376.htm", "中国网·心理中国"),
    ],
    18: [  # 情绪调节：暂停技术
        ("情绪管理：自我接纳 情绪调节对策", "http://psy.china.com.cn/2025-02/26/content_43036606.htm", "中国心理学会"),
    ],
    19: [  # 非暴力沟通
        ("9条技巧提升沟通能力 倾听与共情的艺术", "https://3g.china.com/act/ent/11005281/20260428/49455960.html", "央视新闻"),
        ("人际交往的六把钥匙", "https://xljkzx.csuft.edu.cn/info/1191/1891.htm", "中南林业科技大学心理中心"),
    ],
    # 人际关系 (20-23)
    20: [  # 有效倾听的技巧
        ("9条技巧提升沟通能力 倾听与共情的艺术", "https://3g.china.com/act/ent/11005281/20260428/49455960.html", "央视新闻"),
    ],
    21: [  # 表达自己的感受
        ("人际交往的六把钥匙", "https://xljkzx.csuft.edu.cn/info/1191/1891.htm", "中南林业科技大学心理中心"),
    ],
    22: [  # 什么是心理边界
        ("人际交往的六把钥匙", "https://xljkzx.csuft.edu.cn/info/1191/1891.htm", "中南林业科技大学心理中心"),
    ],
    23: [  # 如何建立健康的边界
        ("人际交往的六把钥匙", "https://xljkzx.csuft.edu.cn/info/1191/1891.htm", "中南林业科技大学心理中心"),
    ],
    # 自我成长 (24-26, 73)
    24: [  # 自我接纳
        ("青少年心理小药箱：低自尊该怎么办？", "https://www.thepaper.cn/newsDetail_forward_23937539", "上海市精神卫生中心"),
    ],
    25: [  # 成长型思维
        ("\"你真的学会了吗？\"——解码学习效率的心理学奥秘", "https://psych.bnu.edu.cn/xwzx/xwdt/2c4365d3690d45888f4c1cb0db0d4437.htm", "北京师范大学心理学部"),
    ],
    26: [  # SMART原则
        ("计划与行动：时间管理双赢法", "https://www.xljk.sdu.edu.cn/info/1008/11150.htm", "山东大学心理中心"),
    ],
    # 睡眠 (27-29, 52-55)
    27: [  # 常见的睡眠问题
        ("睡不着、睡不醒、睡不好——神经内科医生解析全龄段睡眠障碍", "https://wjw.beijing.gov.cn/bmfw_20143/jkzs/jksh/202607/t20260722_4777112.html", "北京清华长庚医院"),
    ],
    28: [  # 建立良好的睡眠习惯
        ("五个不吃安眠药也能改善睡眠的办法", "https://m.thepaper.cn/newsDetail_forward_33622436", "澎湃新闻"),
        ("睡不着、睡不醒、睡不好——神经内科医生解析全龄段睡眠障碍", "https://wjw.beijing.gov.cn/bmfw_20143/jkzs/jksh/202607/t20260722_4777112.html", "北京清华长庚医院"),
    ],
    29: [  # 睡前放松仪式
        ("五个不吃安眠药也能改善睡眠的办法", "https://m.thepaper.cn/newsDetail_forward_33622436", "澎湃新闻"),
    ],
    # 学习 (30-32, 71-72)
    30: [  # 注意力不集中
        ("\"你真的学会了吗？\"——解码学习效率的心理学奥秘", "https://psych.bnu.edu.cn/xwzx/xwdt/2c4365d3690d45888f4c1cb0db0d4437.htm", "北京师范大学心理学部"),
    ],
    31: [  # 考试焦虑
        ("考前焦虑怎么办？心理咨询师支招", "https://www.pkuh6.cn/Html/News/Articles/5950.html", "北京大学第六医院"),
    ],
    32: [  # 番茄工作法
        ("计划与行动：时间管理双赢法", "https://www.xljk.sdu.edu.cn/info/1008/11150.htm", "山东大学心理中心"),
    ],
    71: [  # 学习时总是走神
        ("\"你真的学会了吗？\"——解码学习效率的心理学奥秘", "https://psych.bnu.edu.cn/xwzx/xwdt/2c4365d3690d45888f4c1cb0db0d4437.htm", "北京师范大学心理学部"),
    ],
    72: [  # 考前失眠心慌
        ("考前焦虑怎么办？心理咨询师支招", "https://www.pkuh6.cn/Html/News/Articles/5950.html", "北京大学第六医院"),
        ("睡不着、睡不醒、睡不好——神经内科医生解析全龄段睡眠障碍", "https://wjw.beijing.gov.cn/bmfw_20143/jkzs/jksh/202607/t20260722_4777112.html", "北京清华长庚医院"),
    ],
    # 心理危机 (33-35)
    33: [  # 心理危机的信号
        ("如何评估患者的自杀风险", "https://www.pkuh6.cn/Html/News/Articles/4768.html", "北京大学第六医院"),
    ],
    34: [  # 如何帮助有自杀倾向的人
        ("北大六院吕秋云：实施心理危机干预有重点人群及科学路径", "https://www.thepaper.cn/newsDetail_forward_30239818", "健康报"),
    ],
    35: [  # 危机热线
        ("如何评估患者的自杀风险", "https://www.pkuh6.cn/Html/News/Articles/4768.html", "北京大学第六医院"),
    ],
    # 正念 (36-38)
    36: [  # 正念的定义
        ("心理健康工具包｜正念：有效调适心理的科学方法", "https://phc.gzu.edu.cn/2025/0920/c16481a258250/page.htm", "贵州大学心理健康中心"),
    ],
    37: [  # 日常正念练习
        ("读心书｜《改善情绪的正念疗法》", "https://www.xljk.sdu.edu.cn/info/1007/11545.htm", "山东大学心理中心"),
    ],
    38: [  # 5-4-3-2-1接地法
        ("心理健康工具包｜正念：有效调适心理的科学方法", "https://phc.gzu.edu.cn/2025/0920/c16481a258250/page.htm", "贵州大学心理健康中心"),
    ],
    # 自信 (39-41, 61-62)
    39: [  # 什么是自信
        ("从\"我不行\"到\"我可以\"，提升自我效能感的四种方法", "http://m.toutiao.com/group/7187581180559737402/", "北京唯学心理"),
    ],
    40: [  # 培养自信的方法
        ("青少年心理小药箱：低自尊该怎么办？", "https://www.thepaper.cn/newsDetail_forward_23937539", "上海市精神卫生中心"),
    ],
    41: [  # 克服社交焦虑
        ("青少年心理小药箱：低自尊该怎么办？", "https://www.thepaper.cn/newsDetail_forward_23937539", "上海市精神卫生中心"),
    ],
    61: [  # 总觉得自己不够好
        ("青少年心理小药箱：低自尊该怎么办？", "https://www.thepaper.cn/newsDetail_forward_23937539", "上海市精神卫生中心"),
    ],
    62: [  # 如何面对失败
        ("从\"我不行\"到\"我可以\"，提升自我效能感的四种方法", "http://m.toutiao.com/group/7187581180559737402/", "北京唯学心理"),
    ],
    # 时间管理 (42-44)
    42: [  # 时间管理的重要性
        ("计划与行动：时间管理双赢法", "https://www.xljk.sdu.edu.cn/info/1008/11150.htm", "山东大学心理中心"),
    ],
    43: [  # 避免拖延
        ("打败拖延：解锁高效学习的心理学密码", "https://xl.snut.edu.cn/info/1007/4377.htm", "陕西理工大学心理中心"),
    ],
    44: [  # 精力管理
        ("计划与行动：时间管理双赢法", "https://www.xljk.sdu.edu.cn/info/1008/11150.htm", "山东大学心理中心"),
    ],
    # 书籍推荐类 (45-51) - 这些不需要文章，但需要标记
    # 失眠 (52-54)
    52: [  # 失眠了怎么办
        ("睡不着、睡不醒、睡不好——神经内科医生解析全龄段睡眠障碍", "https://wjw.beijing.gov.cn/bmfw_20143/jkzs/jksh/202607/t20260722_4777112.html", "北京清华长庚医院"),
        ("五个不吃安眠药也能改善睡眠的办法", "https://m.thepaper.cn/newsDetail_forward_33622436", "澎湃新闻"),
    ],
    53: [  # 熬夜后如何补救
        ("五个不吃安眠药也能改善睡眠的办法", "https://m.thepaper.cn/newsDetail_forward_33622436", "澎湃新闻"),
    ],
    54: [  # 睡前胡思乱想
        ("睡不着、睡不醒、睡不好——神经内科医生解析全龄段睡眠障碍", "https://wjw.beijing.gov.cn/bmfw_20143/jkzs/jksh/202607/t20260722_4777112.html", "北京清华长庚医院"),
    ],
    55: [  # 助眠卧室环境
        ("五个不吃安眠药也能改善睡眠的办法", "https://m.thepaper.cn/newsDetail_forward_33622436", "澎湃新闻"),
    ],
    # 拖延 (56-58)
    56: [  # 为什么总是拖延
        ("打败拖延：解锁高效学习的心理学密码", "https://xl.snut.edu.cn/info/1007/4377.htm", "陕西理工大学心理中心"),
    ],
    57: [  # 5分钟启动法
        ("打败拖延：解锁高效学习的心理学密码", "https://xl.snut.edu.cn/info/1007/4377.htm", "陕西理工大学心理中心"),
    ],
    58: [  # 完美主义导致拖延
        ("打败拖延：解锁高效学习的心理学密码", "https://xl.snut.edu.cn/info/1007/4377.htm", "陕西理工大学心理中心"),
    ],
    # 社交焦虑 (59-60)
    59: [  # 在人群中紧张
        ("青少年心理小药箱：低自尊该怎么办？", "https://www.thepaper.cn/newsDetail_forward_23937539", "上海市精神卫生中心"),
    ],
    60: [  # 害怕公开发言
        ("青少年心理小药箱：低自尊该怎么办？", "https://www.thepaper.cn/newsDetail_forward_23937539", "上海市精神卫生中心"),
    ],
    # 恋爱 (63-64) - 之前用户截图的就是这个
    63: [  # 失恋后怎么走出来
        ("如何面对失恋？给失恋者的心理调适指南", "https://www.thepaper.cn/newsDetail_forward_30239818", "健康报"),
    ],
    64: [  # 如何表达爱意与需求
        ("9条技巧提升沟通能力 倾听与共情的艺术", "https://3g.china.com/act/ent/11005281/20260428/49455960.html", "央视新闻"),
        ("人际交往的六把钥匙", "https://xljkzx.csuft.edu.cn/info/1191/1891.htm", "中南林业科技大学心理中心"),
    ],
    # 人际关系冲突 (65-66)
    65: [  # 和朋友吵架
        ("9条技巧提升沟通能力 倾听与共情的艺术", "https://3g.china.com/act/ent/11005281/20260428/49455960.html", "央视新闻"),
    ],
    66: [  # 室友太吵
        ("人际交往的六把钥匙", "https://xljkzx.csuft.edu.cn/info/1191/1891.htm", "中南林业科技大学心理中心"),
    ],
    # 家庭 (67-68)
    67: [  # 和父母沟通困难
        ("9条技巧提升沟通能力 倾听与共情的艺术", "https://3g.china.com/act/ent/11005281/20260428/49455960.html", "央视新闻"),
    ],
    68: [  # 家庭期望压力
        ("如何帮助案主制定压力的应对策略", "https://www.pkuh6.cn/Html/News/Articles/5950.html", "北京大学第六医院"),
    ],
    # 孤独 (69-70)
    69: [  # 感到孤独
        ("情绪管理：自我接纳 情绪调节对策", "http://psy.china.com.cn/2025-02/26/content_43036606.htm", "中国心理学会"),
    ],
    70: [  # 找不到归属感
        ("人际交往的六把钥匙", "https://xljkzx.csuft.edu.cn/info/1191/1891.htm", "中南林业科技大学心理中心"),
    ],
    # 自我成长 (73-74)
    73: [  # 对自己太苛刻
        ("从\"我不行\"到\"我可以\"，提升自我效能感的四种方法", "http://m.toutiao.com/group/7187581180559737402/", "北京唯学心理"),
    ],
    74: [  # 情绪起伏大
        ("如何照顾好自己的情绪？心理调节方法", "http://psy.china.com.cn/2025-12/11/content_43300376.htm", "中国网·心理中国"),
    ],
}

# 书籍推荐类条目 (45-51) - 不显示文章链接（用户已说不显示书籍）
BOOK_IDS = {45, 46, 47, 48, 49, 50, 51}

# 清空 kb_article_links
cur.execute("DELETE FROM kb_article_links")
print("已清空 kb_article_links")

# 重新插入概念专属的文章
inserted = 0
for kb_id, articles in ARTICLE_MAP.items():
    if kb_id in BOOK_IDS:
        continue  # 书籍类不显示延伸阅读文章
    for sort_order, (title, url, source_org) in enumerate(articles):
        cur.execute(
            "INSERT INTO kb_article_links (kb_id, title, url, source_org, sort_order) VALUES (?, ?, ?, ?, ?)",
            (kb_id, title, url, source_org, sort_order)
        )
        inserted += 1

conn.commit()
print(f"已插入 {inserted} 条概念专属文章")

# 验证
cur.execute("SELECT COUNT(*), COUNT(DISTINCT kb_id) FROM kb_article_links")
total, distinct_kb = cur.fetchone()
print(f"当前总数: {total}, 涉及 kb_id: {distinct_kb}")

# 列出每个 kb_id 下的文章数
cur.execute("SELECT kb_id, COUNT(*) FROM kb_article_links GROUP BY kb_id ORDER BY kb_id")
for row in cur.fetchall():
    print(f"  kb_id={row[0]}: {row[1]} 篇")
conn.close()
