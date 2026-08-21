#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
向 coach.db 的心理知识库补充更多条目，覆盖学生常见困惑，并自动生成向量嵌入。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sqlalchemy.orm import Session
from coach_main import (
    SessionLocal, PsychologyKB,
    _rebuild_kb_embedding, DASHSCOPE_AVAILABLE
)


def get_kb_source_fallback(category: str, subcategory: str, title: str) -> str:
    """为新增条目补充权威来源"""
    sources = {
        "睡眠": "《中国失眠障碍诊断和治疗指南》（中华医学会神经病学分会，2017）；《Sleep Medicine Reviews》相关研究综述",
        "焦虑": "《中国焦虑障碍防治指南》（中华医学会精神医学分会，2018）; Barlow, D. H. (2014). Anxiety and Its Disorders (2nd ed.). Guilford Press",
        "抑郁": "《中国抑郁障碍防治指南》（中华医学会精神医学分会，2020）; American Psychiatric Association. (2013). Diagnostic and Statistical Manual of Mental Disorders (5th ed.)",
        "人际关系": "《非暴力沟通》（马歇尔·卢森堡，华夏出版社，2009）；《关键对话》（科里·帕特森等，机械工业出版社，2017）",
        "情绪管理": "Gross, J. J. (2015). Emotion Regulation: Conceptual and Empirical Foundations. Handbook of Emotion Regulation (2nd ed.). Guilford Press",
        "压力管理": "Lazarus, R. S., & Folkman, S. (1984). Stress, Appraisal, and Coping. Springer Publishing Company",
        "自我成长": "《自卑与超越》（阿尔弗雷德·阿德勒，吉林出版集团，2015）; Dweck, C. S. (2006). Mindset: The New Psychology of Success. Random House",
        "自信": "《自信的陷阱》（路斯·哈里斯，机械工业出版社，2019）",
        "恋爱": "《亲密关系》（罗兰·米勒，人民邮电出版社，2015）",
        "家庭": "Bowen, M. (1978). Family Therapy in Clinical Practice. Jason Aronson",
        "孤独": "《应对孤独》（J. T. Cacioppo & W. Patrick, 2009）",
        "学习": "《认知天性》（Peter C. Brown 等，中信出版社，2018）",
        "拖延": "《拖延心理学》（简·博克、莱诺拉·袁，中国人民大学出版社，2009）",
        "心理危机": "《危机干预策略》（Richard K. James 等，中国轻工业出版社，2018）",
    }
    return sources.get(category, "综合自发展与教育心理学教材及临床心理干预指南")


NEW_ENTRIES = [
    # 睡眠 / 失眠
    {
        "category": "睡眠",
        "subcategory": "失眠",
        "title": "失眠了怎么办",
        "summary": "难以入睡、睡眠浅、早醒的处理方法",
        "content": """失眠表现为难以入睡、睡眠浅、早醒或醒后无法再入睡。常见原因包括：睡前使用电子设备、咖啡因摄入、焦虑情绪、作息不规律、环境不适等。

建议：
1. 固定起床和入睡时间，即使周末也尽量保持一致。
2. 睡前1小时远离手机、电脑等电子屏幕，减少蓝光刺激。
3. 避免午后喝咖啡或浓茶，晚餐不宜过饱。
4. 若躺20分钟仍无法入睡，可起床做放松活动，有睡意再回床，避免把床和清醒建立联系。
5. 白天适度运动，但避免睡前剧烈运动。""",
    },
    {
        "category": "睡眠",
        "subcategory": "失眠",
        "title": "大学生熬夜后如何补救",
        "summary": "偶尔熬夜后的补救与作息恢复",
        "content": """偶尔熬夜后，次日不要过度补觉，以免打乱生物钟。可在中午小睡20-30分钟；多喝水、适度运动；晚上提前1小时上床，帮助恢复正常节律。

长期熬夜会损害记忆力、情绪调节和免疫力，应尽量避免。如果连续熬夜超过3天，建议逐步提前上床时间，每次提前15-30分钟，而不是一次性早睡数小时。""",
    },
    {
        "category": "睡眠",
        "subcategory": "失眠",
        "title": "睡前总是胡思乱想停不下来",
        "summary": "睡前思维反刍的应对",
        "content": """睡前大脑活跃是常见现象，尤其在压力大时。可以尝试「大脑倾倒」：把脑中想法写在纸上，告诉自己「明天再处理」。

配合4-7-8呼吸或身体扫描，将注意力引向呼吸和身体感受，减少思维反刍。如果反刍内容反复出现，可以在白天安排固定的「担忧时间」集中处理这些想法。""",
    },
    {
        "category": "睡眠",
        "subcategory": "睡眠环境",
        "title": "打造助眠卧室环境",
        "summary": "黑暗、安静、凉爽的卧室更易入睡",
        "content": """理想的睡眠环境应黑暗、安静、凉爽。可使用遮光窗帘、耳塞或白噪音；将室温保持在18-22℃；床垫和枕头应舒适。

卧室只用于睡觉和休息，避免在床上学习、工作或玩手机，让大脑把床与睡眠建立强关联。""",
    },

    # 拖延
    {
        "category": "拖延",
        "subcategory": "拖延心理",
        "title": "为什么总是拖延",
        "summary": "拖延多源于情绪调节困难",
        "content": """拖延往往不是时间管理问题，而是情绪调节问题。任务带来的焦虑、无聊、完美主义或对失败的恐惧，会让人通过拖延来逃避不适。

意识到这一点，可以减少自我批评，转而去处理背后的情绪。问自己：我在逃避什么感受？这个任务让我联想到什么？""",
    },
    {
        "category": "拖延",
        "subcategory": "拖延应对",
        "title": "5分钟启动法战胜拖延",
        "summary": "先做5分钟，降低启动阻力",
        "content": """告诉自己「只做5分钟」，降低开始的心理门槛。一旦启动，通常会继续做下去。

把大任务拆成可执行的下一步，设定明确的开始时间和结束时间，完成后给自己小奖励。重点是让行动先于动机。""",
    },
    {
        "category": "拖延",
        "subcategory": "拖延应对",
        "title": "完美主义导致的拖延",
        "summary": "完成比完美更重要",
        "content": """完美主义者常因害怕做得不够好而不敢开始。告诉自己「完成比完美更重要」，先做出粗糙的第一版，再迭代改进。

允许自己犯错，把错误看作学习的一部分。设定「足够好」的标准，而不是「完美」的标准。""",
    },

    # 社交 / 自信
    {
        "category": "社交焦虑",
        "subcategory": "社交恐惧",
        "title": "在人群中感到紧张怎么办",
        "summary": "提前准备话题，关注对方，从小范围练习",
        "content": """社交焦虑是对被他人负面评价的过度担忧。应对方法：
1. 提前准备几个常见话题，减少临场压力。
2. 把注意力从「我看起来怎么样」转向「对方在说什么」。
3. 从小范围、低压力的社交开始练习。
4. 记住大多数人也关注自己，而非时刻评判你。""",
    },
    {
        "category": "社交焦虑",
        "subcategory": "社交恐惧",
        "title": "害怕公开发言",
        "summary": "充分准备、深呼吸、把观众当支持者",
        "content": """公开发言前充分准备、反复练习；开场前深呼吸放松；把观众看作支持者而非审判者；允许自己紧张，紧张是正常反应。

可以先在镜子前或朋友面前试讲，逐渐增加听众人数。发言时目光与不同区域的听众短暂接触，避免只盯着一个点。""",
    },
    {
        "category": "自信",
        "subcategory": "自我否定",
        "title": "总是觉得自己不够好",
        "summary": "记录优点，善待自己，区分事实与想法",
        "content": """自我否定往往源于长期被比较或苛责。尝试记录自己的3个优点和3件做得好的小事；用对待朋友的方式对待自己；区分「事实」和「自我批评的想法」。

如果持续影响生活，建议寻求心理咨询。自我关怀不是自我放纵，而是更可持续的成长方式。""",
    },
    {
        "category": "自信",
        "subcategory": "自我否定",
        "title": "如何面对失败",
        "summary": "失败是反馈，不是定义",
        "content": """失败是成长的一部分，不代表你的全部。可以分析失败的原因，总结经验，但避免过度自责。设定下一次的小目标，用行动重建信心。

记住，成功人士也经历过无数次失败。区别在于他们如何看待失败：把它当作数据，而不是判决书。""",
    },

    # 恋爱 / 人际
    {
        "category": "恋爱",
        "subcategory": "失恋",
        "title": "失恋后怎么走出来",
        "summary": "允许难过，减少触媒，重建生活重心",
        "content": """失恋是一种丧失，需要哀悼和时间。允许自己难过，但避免反复查看对方动态；把生活重心拉回朋友、兴趣和学业。

如果情绪持续超过两周且严重影响生活，建议寻求专业帮助。不要试图用新恋情快速覆盖旧伤，先处理好分离带来的情绪。""",
    },
    {
        "category": "恋爱",
        "subcategory": "亲密关系",
        "title": "如何表达爱意与需求",
        "summary": "用对方的方式表达爱，用「我」语句表达需求",
        "content": """健康的关系需要真诚沟通。表达爱意可以用对方能感受到的方式（肯定的言语、陪伴、小礼物等）；表达需求时用「我」语句，例如「我希望我们每周能有一次深度聊天」。

避免指责和冷战，定期与伴侣交流彼此的感受和期待。""",
    },
    {
        "category": "人际关系",
        "subcategory": "冲突处理",
        "title": "和朋友吵架了怎么办",
        "summary": "冷静后沟通，表达感受，共同寻找方案",
        "content": """冷静后再沟通，避免情绪化指责。可以先表达自己的感受：「那次争吵让我很难过」，再倾听对方的想法。

共同寻找双方都能接受的解决方案，必要时道歉或接受道歉。真正的友谊经得起冲突，关键是如何修复。""",
    },
    {
        "category": "人际关系",
        "subcategory": "宿舍关系",
        "title": "室友太吵影响休息",
        "summary": "温和沟通，制定公约，必要时请辅导员协助",
        "content": """先选择合适时机私下温和沟通，说明自己的需求；共同制定宿舍公约（如熄灯时间、安静时段）。

如果多次沟通无效，可以请辅导员或宿管协助调解。沟通时聚焦具体行为，而不是攻击对方人格。""",
    },

    # 家庭
    {
        "category": "家庭",
        "subcategory": "亲子沟通",
        "title": "和父母沟通困难",
        "summary": "肯定关心，表达感受，避免情绪对抗",
        "content": """代际差异会导致沟通障碍。试着用父母能理解的方式表达，先肯定他们的关心，再说自己的感受和需求；避免在情绪激动时争论；必要时可以写信或借助第三方沟通。

理解父母的担心往往源于爱，但这不意味着你要完全顺从。""",
    },
    {
        "category": "家庭",
        "subcategory": "家庭压力",
        "title": "家庭期望让自己喘不过气",
        "summary": "沟通争取理解，建立自己的支持系统",
        "content": """父母的期望常出于爱和担忧，但人生选择最终由你承担。可以和他们分享自己的压力和规划，争取理解；同时建立自己的支持系统，明确自己的价值观和目标。

必要时可以寻求学校心理咨询中心或职业规划的指导。""",
    },

    # 孤独
    {
        "category": "孤独",
        "subcategory": "孤独感",
        "title": "感到孤独怎么办",
        "summary": "参加兴趣活动，主动联系，学会独处",
        "content": """孤独是一种信号，提示我们需要连接。可以先从建立弱关系开始：参加社团、志愿活动、兴趣小组；主动联系老朋友。

如果暂时找不到合适的人，也可以通过阅读、写作、养宠物等方式与自己相处。独处能力和社交能力同样重要。""",
    },
    {
        "category": "孤独",
        "subcategory": "归属感",
        "title": "在新环境中找不到归属感",
        "summary": "主动参与，寻找相似群体，给自己时间",
        "content": """归属感需要时间和主动投入。给自己适应期；主动参与集体活动；寻找与自己价值观或兴趣相似的小群体；不要期待立刻融入，建立深度关系通常需要多次互动。

在新环境中感到疏离是正常的，不要因此否定自己的价值。""",
    },

    # 学习 / 专注
    {
        "category": "学习",
        "subcategory": "专注力",
        "title": "学习时总是走神",
        "summary": "番茄工作法，清理干扰，温和拉回注意力",
        "content": """走神是大脑的本能，不必自责。可以使用番茄工作法训练专注；清理学习环境的干扰源；把手机放到视线外；走神时温和地把注意力拉回任务，就像训练肌肉一样。

如果频繁走神，可能是任务太难、太累或不够具体，可以调整任务难度或安排休息。""",
    },
    {
        "category": "学习",
        "subcategory": "考试焦虑",
        "title": "考前失眠、心慌怎么办",
        "summary": "制定计划，放松训练，保证作息",
        "content": """考前焦虑是正常反应。提前制定复习计划减少失控感；考前进行深呼吸或渐进式肌肉放松；保证基本睡眠和饮食；避免和他人比较复习进度，专注自己的节奏。

记住，适度焦虑有助于提升表现，过度焦虑才需要干预。""",
    },

    # 自我关怀
    {
        "category": "自我成长",
        "subcategory": "自我关怀",
        "title": "对自己太苛刻怎么办",
        "summary": "善待自己，记住共性，正念观察",
        "content": """自我关怀包括善待自己、共通人性和正念。遇到挫折时，问自己：我会对好朋友说什么？告诉自己「大家都会遇到困难」；用正念观察痛苦而不放大它。

自我关怀不是降低标准，而是在努力的同时不把自己逼到崩溃。""",
    },
    {
        "category": "情绪管理",
        "subcategory": "情绪调节",
        "title": "情绪起伏大怎么办",
        "summary": "记录情绪，暂停技术，健康表达",
        "content": """情绪起伏可能与睡眠、压力、生理周期有关。可以记录情绪日记，找出触发因素；学习暂停技术；通过运动、音乐、艺术等方式表达和释放情绪。

若情绪严重影响生活，建议咨询专业人士。情绪波动本身不是问题，如何应对才是关键。""",
    },
]


def main():
    log_lines = [f"[seed_more_kb] DashScope 可用: {DASHSCOPE_AVAILABLE}"]
    db: Session = SessionLocal()
    try:
        added = 0
        skipped = 0
        for entry in NEW_ENTRIES:
            exists = db.query(PsychologyKB).filter_by(title=entry["title"]).first()
            if exists:
                log_lines.append(f"[seed_more_kb] 已存在，跳过: {entry['title']}")
                skipped += 1
                continue
            kb = PsychologyKB(
                category=entry["category"],
                subcategory=entry["subcategory"],
                title=entry["title"],
                content=entry["content"],
                summary=entry["summary"],
                source=get_kb_source_fallback(entry["category"], entry["subcategory"], entry["title"]),
            )
            db.add(kb)
            db.flush()
            db.refresh(kb)
            ok = _rebuild_kb_embedding(kb.id, db)
            log_lines.append(f"[seed_more_kb] 新增: {entry['title']} (id={kb.id}, embedding={'成功' if ok else '失败'})")
            added += 1
        db.commit()
        total = db.query(PsychologyKB).count()
        log_lines.append(f"[seed_more_kb] 完成。新增 {added} 条，跳过 {skipped} 条，知识库共 {total} 条。")
    except Exception as e:
        db.rollback()
        log_lines.append(f"[seed_more_kb] 出错: {e}")
        raise
    finally:
        db.close()
    print("\n".join(log_lines))
    with open("seed_more_kb.log", "w", encoding="utf-8") as f:
        f.write("\n".join(log_lines))


if __name__ == "__main__":
    main()
