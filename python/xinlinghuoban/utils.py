# -*- coding: utf-8 -*-
"""
心灵伙伴 - 工具函数、常量、辅助函数
包含：加密解密、情绪识别、敏感词检测、危机预警、系统提示词、AI回复生成等
"""
import os
import re
import json
import sqlite3
from datetime import datetime, timedelta
from typing import Optional, List

from sqlalchemy.orm import Session

from security import encrypt_text, decrypt_text
from database import TreeholeSessionLocal as SessionLocal, TreeholeEngine as engine
from database import CoachSessionLocal as CoachSessionLocal
from database import QingtingSessionLocal
from database import DATABASES

from .models import UserDB, ChatRecordDB, CrisisAlertDB

# 统一读取教练库路径（与 database.DATABASES 同源，兼容 Docker DATA_DIR）
_COACH_DB = str(DATABASES["coach"])

# ==================== 阿里云 DashScope 配置 ====================
from ai_config import (
    DASHSCOPE_API_KEY,
    QWEN_MODEL,
    QWEN_VL_MODEL,
    EMBEDDING_MODEL,
    is_dashscope_available,
    print_config_status,
    call_qwen_with_failover,
    call_qwen_stream_with_failover,
    call_with_failover,
    call_stream_with_failover,
    get_api_key_manager,
    set_dashscope_api_key_for_embedding,
    is_debug_mode,
    RateLimitMiddleware,
)

try:
    import dashscope
    from dashscope import Generation
    if is_dashscope_available():
        dashscope.api_key = DASHSCOPE_API_KEY
        DASHSCOPE_AVAILABLE = True
        print_config_status("心灵伙伴")
    else:
        dashscope = None
        DASHSCOPE_AVAILABLE = False
        print("[心灵伙伴] 警告：DASHSCOPE_API_KEY 未配置，AI 功能将不可用")
except ImportError:
    dashscope = None
    DASHSCOPE_AVAILABLE = False
    print("[心灵伙伴] 警告：dashscope 未安装，将使用本地兜底回复")

try:
    from dashscope import MultiModalConversation
    VL_AVAILABLE = True
    print(f"[拍照搜题] 视觉模型已加载: {QWEN_VL_MODEL}")
except ImportError:
    MultiModalConversation = None
    VL_AVAILABLE = False
    print("[拍照搜题] 警告：视觉模型不可用，请更新 dashscope: pip install dashscope --upgrade")

# 导入辅导员 WebSocket 通知函数
try:
    from coach_main import notify_counselor
    WEBSOCKET_AVAILABLE = True
except Exception as e:
    WEBSOCKET_AVAILABLE = False
    notify_counselor = None
    print(f"[心灵伙伴] WebSocket 通知模块未导入: {e}")

# 引入登录认证与权限检查
try:
    from dengluzhuce import get_current_user, check_role, Role, CurrentUser
    AUTH_AVAILABLE = True
except Exception:
    AUTH_AVAILABLE = False
    CurrentUser = None  # type: ignore
    print("[心灵伙伴] 认证模块未导入，敏感接口将不受权限保护")

# 无 token 演示用户 ID（生产环境应设置 TREEHOLE_DEMO_USER_ID=0 或留空以禁用演示访问）
_demo_env = os.getenv("TREEHOLE_DEMO_USER_ID", "1").strip()
try:
    TREEHOLE_DEMO_USER_ID = int(_demo_env) if _demo_env else 0
except ValueError:
    TREEHOLE_DEMO_USER_ID = 1 if not is_debug_mode() else 1
if not is_debug_mode() and TREEHOLE_DEMO_USER_ID > 0:
    print(f"[安全警告] 生产环境中 TREEHOLE_DEMO_USER_ID={TREEHOLE_DEMO_USER_ID} 未禁用，"
          f"未登录用户可访问该演示账号数据。建议设置 TREEHOLE_DEMO_USER_ID=0")


# ==================== 心理百科知识库 ====================
PSYCHOLOGY_KB = {
    "焦虑": {
        "定义": "焦虑是对未来不确定性的担忧反应，适度的焦虑有助于提高警觉性，但过度焦虑会影响日常生活。",
        "常见症状": ["心慌心跳加速", "手抖或身体颤抖", "失眠或睡眠质量差", "注意力难以集中", "肌肉紧张（特别是肩膀和颈部）", "易怒或坐立不安", "回避某些场景"],
        "自我评估": "如果这些症状持续超过2周，并且影响到你正常上课、社交、学习，那就不是普通焦虑了，建议寻求帮助。",
        "自助方法": [
            "4-7-8呼吸法：用鼻子吸气4秒→屏住7秒→用嘴慢慢呼气8秒，重复5-10轮",
            "渐进式肌肉放松：从脚趾开始，依次收紧再放松身体每个部位（收紧5秒，放松10秒）",
            "正念冥想：每天10分钟，专注于呼吸或身体感受，不评判地观察念头",
            "写情绪日记：记录什么情况下会焦虑、当时的想法、身体的感受",
            "运动释放：快走、跑步、游泳等有氧运动30分钟"
        ],
        "何时需就医": "出现惊恐发作（突然强烈恐惧伴身体症状）、无法正常上课/社交、有自伤念头、症状持续超过2个月且自助方法无效"
    },
    "抑郁": {
        "定义": "持续的情绪低落、兴趣减退，与短暂的'心情不好'不同。抑郁症是一种需要专业干预的心理健康问题。",
        "区分标准": "持续时间>2周 + 几乎每天大部分时间都低落 + 影响日常功能（上课、社交、自理）+ 无明显外部诱因或反应程度远超诱因",
        "预警信号": ["睡眠障碍（失眠或嗜睡）", "食欲变化（暴饮或厌食）", "自我评价过低（'我没用''都是我的错'）", "疲劳感强即使休息后也无法缓解", "对以前喜欢的活动失去兴趣", "注意力记忆力下降", "反复思考死亡或自杀"],
        "可以做的": [
            "保持基本规律作息（即使不想动，也尽量固定时间起床睡觉）",
            "轻度运动（散步20分钟，不需要剧烈运动）",
            "与信任的人倾诉（不用一次说清楚，能说多少说多少）",
            "记录小成就（今天洗澡了、吃了饭、上了课，都值得肯定）",
            "避免酒精和药物（会加重抑郁）"
        ],
        "禁忌": "不要强迫自己'振作起来'；不要独自承受；不要依赖酒精药物麻痹自己；不要相信'想开点就好了'这种话"
    },
    "失眠": {
        "定义": "难以入睡、维持睡眠或早醒，且影响白天的状态。偶尔失眠正常，持续每周≥3次且>1月需关注。",
        "常见原因": ["焦虑压力（脑子停不下来）", "作息不规律（熬夜刷手机）", "环境因素（噪音、光线、温度）", "咖啡因/酒精摄入", "躯体疾病（疼痛、甲亢等）", "心理问题（抑郁、焦虑的伴随症状）"],
        "立即可以试的方法": [
            "不要强迫入睡：越急越睡不着，不如起来做点放松的事",
            "4-7-8呼吸法：激活副交感神经，帮助身体进入休息模式",
            "睡前1小时远离屏幕：蓝光抑制褪黑素分泌",
            "建立睡前仪式：固定时间洗漱、阅读纸质书、听轻音乐",
            "如果20分钟还睡不着：离开床铺，去另一个房间坐着直到困了再回去"
        ],
        "何时需就医": "慢性失眠>3个月严重影响白天功能；或伴有明显情绪问题（抑郁、焦虑）；或尝试自助方法无效"
    },
    "人际关系": {
        "宿舍矛盾": {
            "常见类型": ["作息不同（有人早睡有人熬夜）", "卫生习惯差异", "噪音问题（打游戏、打电话、外放视频）", "借用物品未归还", "价值观冲突"],
            "沟通技巧": [
                "选择合适的时机（不要在对方疲惫或忙碌时谈，不要在情绪激动时谈）",
                "使用'我'句式表达需求：'我晚上11点后需要安静环境复习，声音小一点可以吗？'",
                "避免指责性语言（不说'你总是...' '你从来不...'）",
                "提出具体方案而非空泛抱怨（'我们可以制定一个宿舍公约吗？包括安静时段、卫生轮值等'）",
                "先肯定对方再说自己的需求（'我知道你喜欢打游戏，但能不能戴上耳机？我会很感谢你'）"
            ],
            "底线原则": "涉及人身安全、隐私侵犯、霸凌时，不要试图自行解决，必须寻求辅导员或宿管帮助"
        }
    },
    "考试压力": {
        "成因": ["完美主义倾向（必须考好否则...）", "害怕失败（担心让父母失望、丢脸）", "准备不足但不愿面对", "与他人比较", "过去的失败经历形成条件反射"],
        "考前调节": [
            "制定具体可执行的复习计划（拆解为每天的小任务，每完成一项打勾）",
            "模拟考试环境练习（限时做题，适应考场节奏）",
            "积极自我对话：把'我肯定会挂科'替换为'我已经尽力准备了，尽人事听天命'",
            "保证基础生理需求：睡眠>6小时、规律三餐、适度运动（哪怕只是散步）",
            "考前一晚不要再学新内容，复习错题和公式即可"
        ],
        "临场应对": "深呼吸3次 → 审题2遍（圈出关键词） → 先做有把握的题 → 遇到难题标记后跳过 → 检查时重点关注计算和审题"
    },
    "失恋": {
        "正常反应": "否认→愤怒→讨价还价→抑郁→接受，这个过程可能持续数周到数月，每个人的节奏不同",
        "自我关怀清单": [
            "允许自己难过（哭出来没关系，不必假装坚强）",
            "维持基本作息（即使没胃口也尽量按时吃饭，睡不着就躺着休息）",
            "找信任的朋友倾诉（不用一次说完，想说就说）",
            "避免立即开始新恋情（给自己时间疗愈，否则容易把未处理的情绪带入下一段关系）",
            "暂时屏蔽触发源（不看对方社交媒体、收起合照，等情绪稳定后再决定是否保留）",
            "把想念转化为书写（给对方写但不寄出的信，写下想说的话）"
        ],
        "危险信号": "如果出现持续>1个月的严重抑郁、完全无法学习工作、有自伤想法、无法停止联系对方并严重影响生活，请寻求心理咨询帮助"
    }
}

# ==================== 校园心理服务办事指引 ====================
SERVICE_GUIDES = {
    "预约心理咨询": {
        "步骤": [
            "📍 **地点**: 学生活动中心2层 心理咨询中心",
            "⏰ **办公时间**: 周一至周五 9:00-17:00（节假日除外，寒暑假值班安排另行通知）",
            "📞 **预约方式**: ",
            "  - 微信公众号搜索「XX大学心理中心」→ 关注 → 点击菜单「预约咨询」",
            "  - 或拨打预约电话: 010-xxxxxxx（工作时间）",
            "📝 **预约流程**:",
            "  1. 进入预约系统，填写基本信息（姓名、学号、学院、联系方式）",
            "  2. 选择希望的时间段（每次咨询约50分钟）",
            "  3. 简要描述主要困扰（可选，也可到现场再说）",
            "  4. 提交后等待确认短信/微信通知（通常24小时内）",
            "⚠️ **重要提醒**:",
            "  - 首次咨询建议提前3-5天预约",
            "  - 所有谈话内容严格保密（除涉及生命安全的情况外）",
            "  - 完全免费，已包含在学费中",
            "  - 迟到15分钟以上可能需要重新预约",
            "🎯 **适合人群**:",
            "  - 情绪持续低落超过2周且影响日常",
            "  - 人际关系严重困扰（宿舍矛盾、孤独感、社交恐惧）",
            "  - 学业压力导致无法专注或极度焦虑",
            "  - 有明确的自伤/自杀念头（优先安排，可紧急介入）",
            "  - 只是想去聊聊也可以（不需要有'大病'才能去）"
        ]
    },
    "参加团体辅导": {
        "常见主题": [
            "人际关系训练营（学习沟通技巧、边界建立）",
            "情绪管理工作坊（识别和管理情绪的方法）",
            "考试焦虑小组（应对学业压力的认知行为技术）",
            "恋爱心理学（理解亲密关系模式）",
            "正念减压（正念冥想的系统学习和练习）",
            "生涯规划（探索兴趣、价值观与职业方向）"
        ],
        "报名方式": "每学期初（通常开学前2周）通过心理中心公众号发布招募通知，填写报名表即可",
        "费用": "完全免费",
        "形式": "小组6-8人 + 1-2位带领者，每周1次，每次90分钟，共6-8次",
        "好处": "发现'原来不只我一个人这样'，减少孤独感；在安全的环境中练习新技能；获得同伴支持和反馈"
    },
    "心理测评服务": {
        "可用测评": [
            "人格测试（16PF/MBTI大五人格）- 了解自己的性格特点",
            "心理健康筛查（SCL-90/SAS焦虑/SDS抑郁）- 了解当前心理状态",
            "职业兴趣测试 - 探索适合自己的发展方向"
        ],
        "方式": "可在本APP内完成基础版测评，或到中心进行更全面的计算机施测",
        "结果解读": "强烈建议测评后预约老师一对一解读（免费），避免自行上网搜索结果而产生不必要的担忧或误判"
    },
    "危机情况处理": {
        "何时算危机": "有自伤/自杀计划或行为、严重的幻觉妄想、无法控制的恐慌发作、急性应激反应",
        "紧急渠道": [
            "📞 **全国希望24小时热线**: 400-161-9995（免费，24小时）",
            "📞 **北京心理危机干预中心**: 010-82951332（24小时）",
            "📞 **青少年公共服务平台**: 12355（法律+心理援助）",
            "🏥 **校医院心理科/急诊**: 直前往",
            "👨‍🏫 **辅导员电话**: 可在APP内查看或询问班主任"
        ],
        "流程": "报告辅导员/拨打热线 → 专业评估 → 制定安全计划 → 必要时转介医院 → 后续跟踪支持"
    }
}

# ==================== 心理资源库 ====================
PSY_RESOURCES = {
    "校内资源": {
        "心理咨询中心": {
            "位置": "学生活动中心2层",
            "电话": "010-xxxxxxx",
            "公众号": "XX大学心理中心",
            "服务": ["个体咨询", "团体辅导", "心理测评", "危机干预", "讲座工作坊"],
            "费用": "全部免费"
        },
        "朋辈心理互助队": {
            "描述": "经过培训的学生志愿者提供同伴倾听和支持",
            "时间": "每晚19:00-22:00（学期中）",
            "地点": "宿舍区XX活动室",
            "优势": "同龄人更容易理解，无距离感",
            "局限": "不能做专业咨询，复杂问题会转介老师"
        }
    },
    "紧急求助": {
        "全国希望24小时热线": {"号码": "400-161-9995", "说明": "免费，24小时，专业的心理危机干预"},
        "北京心理危机研究与干预中心": {"号码": "010-82951332", "说明": "24小时，国内权威危机干预机构"},
        "青少年法律与心理咨询热线": {"号码": "12355", "说明": "共青团主办，提供法律和心理援助"}
    },
    "推荐书籍": {
        "情绪管理": [
            {"title": "伯恩斯新情绪疗法", "focus": "认知行为疗法(CBT)自助，特别适合焦虑、抑郁、完美主义", "难度": "中等"},
            {"title": "情绪急救", "focus": "针对拒绝、孤独、内疚等7种情绪的处方", "难度": "入门"}
        ],
        "人际关系": [
            {"title": "非暴力沟通", "focus": "学会清晰表达需求而不伤害关系", "difficulty": "入门"},
            {"title": "亲密关系", "focus": "理解亲密关系的本质和经营之道", "difficulty": "中级"}
        ],
        "自我成长": [
            {"title": "身体从未忘记", "focus": "创伤疗愈与身心连接", "difficulty": "进阶"},
            {"title": "被讨厌的勇气", "focus": "阿德勒心理学，学会课题分离", "difficulty": "入门"}
        ]
    },
    "推荐App工具": [
        {"name": "潮汐", "功能": "白噪音+冥想引导+睡眠故事", "适合": "失眠、焦虑、需要专注时"},
        {"name": "Keep", "function": "运动+心理健康结合", "适合": "希望通过运动改善情绪"},
        {"name": "Moodnotes", "function": "情绪日记+CBT思维记录", "适合": "想要追踪情绪模式的人"},
        {"name": "小睡眠", "function": "睡眠监测+助眠音频", "适合": "有睡眠困扰的人"}
    ]
}


# ==================== 加密解密 ====================
def aes_encrypt(raw_text: str) -> str:
    """兼容旧名称，底层已替换为真实 Fernet 加密。"""
    return encrypt_text(raw_text)


def aes_decrypt(enc_str: str) -> str:
    """兼容旧名称，底层优先 Fernet 解密，失败则回退旧 Base64。"""
    return decrypt_text(enc_str)


# ==================== 敏感词检测 ====================
# 高危：直接自杀/自伤表述
HIGH_RISK_KEYWORDS = [
    "不想活", "不想活了", "活不下去", "活着没意思", "活着没有意思",
    "生活没意义", "生活没有意义", "活着没意义", "活着没有意义",
    "没有活下去的勇气", "不想坚持了", "撑不下去了",
    "死了算了", "想死", "要去死", "去死", "不活了", "不想存在了",
    "死掉", "寻死", "找死", "安乐死", "结束生命",
    "结束自己", "告别世界", "离开这个世界",
    "不想在这个世界上", "想消失", "想从这个世界消失",
    "自杀", "自残", "割腕", "跳楼", "跳河", "跳桥", "跳海",
    "上吊", "自缢", "吃安眠药", "吞药", "了结自己", "了断", "轻生",
    "伤害自己", "虐待自己", "把自己弄伤", "把自己弄死", "弄死自己"
]

# 中危：消极情绪+潜在自伤
MODERATE_RISK_KEYWORDS = [
    "好累", "太累了", "撑不住了", "彻底崩溃", "完全崩溃", "扛不住了",
    "没有希望", "看不到希望", "未来一片黑暗", "绝望了", "心死了",
    "一无所有", "没人爱我", "没人关心我", "被抛弃了", "被孤立了",
    "活着好累", "活得好累", "活着好痛苦", "活得好痛苦", "活得太累了",
    "我很差", "我很没用", "我是废物", "我是累赘", "我是多余的",
    "没有价值", "没有意义", "hopeless", "worthless"
]


def check_crisis_risk(text: str) -> tuple:
    """
    检测文本中的危机风险
    返回: (risk_level, risk_type) 或 (None, None)
    """
    text_lower = text.lower()
    for kw in HIGH_RISK_KEYWORDS:
        if kw in text_lower:
            return ("high", "自杀倾向")
    for kw in MODERATE_RISK_KEYWORDS:
        if kw in text_lower:
            return ("moderate", "极端消极")
    return (None, None)


def create_crisis_alert(db: Session, user_id: int, level: str, alert_type: str):
    """
    创建危机预警记录（不含聊天原文）
    同一用户24小时内重复触发只记录一次，避免刷屏
    """
    # 检查24小时内是否已有同类型预警
    recent = db.query(CrisisAlertDB).filter(
        CrisisAlertDB.user_id == user_id,
        CrisisAlertDB.alert_level == level,
        CrisisAlertDB.create_time > datetime.now() - timedelta(hours=24)
    ).first()
    if recent:
        return None  # 24小时内已有同类预警，跳过

    summary_map = {
        "high": "该学生在树洞对话中表达了高危情绪（{}），建议辅导员及时关注并介入。",
        "moderate": "该学生在树洞对话中表达了中危消极情绪（{}），建议辅导员适时关注。"
    }
    summary = summary_map.get(level, "该学生情绪波动较大，建议关注。").format(alert_type)

    alert = CrisisAlertDB(
        user_id=user_id,
        alert_level=level,
        alert_type=alert_type,
        alert_summary=summary,
        is_read=0
    )
    db.add(alert)
    db.commit()
    print(f"[危机预警] 已创建预警: user_id={user_id}, level={level}, type={alert_type}")

    # 实时通知辅导员（WebSocket）
    if WEBSOCKET_AVAILABLE and notify_counselor:
        try:
            treehole_user = db.query(UserDB).filter(UserDB.id == user_id).first()
            if treehole_user:
                with QingtingSessionLocal() as qingting_db:
                    from dengluzhuce import UserDB as QUserDB, ClassMemberDB, ClassGroupDB
                    qingting_student = qingting_db.query(QUserDB).filter(
                        QUserDB.username == treehole_user.username
                    ).first()
                    if qingting_student:
                        membership = qingting_db.query(ClassMemberDB).filter(
                            ClassMemberDB.student_id == qingting_student.id
                        ).first()
                        if membership:
                            class_group = qingting_db.query(ClassGroupDB).filter(
                                ClassGroupDB.id == membership.class_id
                            ).first()
                            if class_group and class_group.counselor_id:
                                risk_level_cn = "高" if level == "high" else "中"
                                message = {
                                    "type": "risk_alert",
                                    "student_id": qingting_student.id,
                                    "student_name": qingting_student.real_name,
                                    "risk_level": risk_level_cn,
                                    "alert_type": alert_type,
                                    "message": summary
                                }
                                try:
                                    from anyio.from_thread import run as _run_in_main_loop
                                    _run_in_main_loop(notify_counselor, class_group.counselor_id, message)
                                    print(f"[危机预警] 已发送 WebSocket 通知给辅导员 {class_group.counselor_id}")
                                except Exception as ws_err:
                                    print(f"[危机预警] WebSocket 通知发送失败: {ws_err}")
        except Exception as e:
            print(f"[危机预警] 通知辅导员时出错: {e}")

    return alert


# ==================== 情绪识别 ====================
def llm_emotion_classify(user_text: str) -> str:
    """基于关键词的情绪分类"""
    sad = ["难受", "想哭", "低落", "崩溃", "失眠", "压力大", "难过", "痛苦", "绝望", "委屈", "伤心"]
    happy = ["开心", "顺利", "很高兴", "太棒了", "高兴", "快乐", "棒", "满意", "成功", "感谢"]
    anxiety = ["焦虑", "慌张", "烦躁", "心慌", "睡不着", "紧张", "担心", "害怕", "恐惧", "迷茫"]
    anger = ["生气", "愤怒", "气死", "讨厌", "烦死", "吵架", "憎恨"]
    for w in sad:
        if w in user_text:
            return "低落"
    for w in anxiety:
        if w in user_text:
            return "焦虑"
    for w in anger:
        if w in user_text:
            return "愤怒"
    for w in happy:
        if w in user_text:
            return "开心"
    return "平静"


# ==================== 本地兜底回复 ====================
def local_fallback_reply(text: str, emo: str) -> str:
    """
    兜底回复 - 仅在AI服务不可用时使用
    避免空洞套话，每条都包含具体建议或引导提问
    """
    map_msg = {
        "低落": "听到你这么说，我能感觉到你现在状态不太好。低落的时候不用急着振作，先让自己休息一下。你愿意跟我说说，是什么事情让你有这种感觉吗？",
        "焦虑": "焦虑的感觉确实很难受，身体可能也会跟着紧张。先试试深呼吸——吸气4秒，屏住7秒，慢慢呼出8秒，重复几次。你现在最担心的是什么事情？",
        "愤怒": "你的愤怒我完全理解，有些事情就是会让人气得不行。情绪需要出口，不用憋着。是什么事情让你这么生气？说出来可能会好受一些。",
        "开心": "听到你分享好消息，我也替你开心！能具体说说发生了什么吗？你是怎么做到的？",
        "平静": "好的，我在听。你现在想聊些什么？或者有什么事情让你想找人说说？"
    }
    return map_msg.get(emo, "我在认真听你说话。你愿意多说说具体情况吗？这样我能更好地理解你的感受。")


def _build_emotion_catch_reply(text: str, emo: str) -> str:
    """
    情绪接住式回复 - 当AI生成敷衍回复时强制替换
    每条回复必须包含：共情 + 具体建议 + 提问引导
    """
    t = text or ""

    if re.search(r'自杀|不想活|活着没意义|结束生命|想死|自残|割腕|伤害自己', t):
        return ("你现在一定痛苦到了极点，才会有这样的念头。但请你知道，这些念头并不代表事实，"
                "你的生命值得被认真对待。请立刻拨打全国希望24小时热线 400-161-9995，"
                "或者去学校心理咨询中心找老师聊聊，也可以直接去医院心理科。"
                "你愿意告诉我，是什么事情让你这么痛苦吗？")

    if re.search(r'难过|难受|想哭|低落|崩溃|不开心|郁闷|委屈|心碎|失望', t):
        return ("听到你这么说，心里也跟着一沉。能说出这份难过，本身就需要勇气。"
                "情绪低落的时候不必强迫自己振作，可以试着给自己倒杯温水，"
                "把感受写在纸上，或者只是安静地待一会儿。"
                "你愿意跟我说说，是什么事情让你这么难受吗？")

    if re.search(r'焦虑|慌张|烦躁|心慌|紧张|担心|害怕|恐惧|不安', t):
        return ("焦虑的时候，身体和心都绷得紧紧的，真的很不好受。"
                "你可以试试4-7-8呼吸法：用鼻子吸气4秒，屏住7秒，再用嘴慢慢呼气8秒，重复三四轮，"
                "帮神经系统从'战斗模式'切换回来。你现在最担心的是什么事情呢？说出来我们一起看看。")

    if re.search(r'愤怒|生气|气死|讨厌|烦|怨恨|恼火', t):
        return ("你会这么生气，一定是有什么事情真的触碰到你的底线了。"
                "愤怒是在告诉你——你在乎的东西被侵犯了，这没什么不对。"
                "可以试试用力攥紧拳头再松开，反复几次，或者找个没人的地方深呼吸，"
                "让身体先平复一些。是什么事情让你这么生气？愿意跟我说说吗？")

    if re.search(r'失眠|睡不着|睡不好|做噩梦|早醒|入睡', t):
        return ("睡不着的时候脑子反而更清醒，越急越难入睡，这种感觉真的很折磨。"
                "试试不要强迫自己睡着，可以起来看看纸质书、听点舒缓的白噪音，"
                "等有困意了再回床上。睡前一小时尽量别刷手机，蓝光会让大脑以为还是白天。"
                "这种情况持续多久了？是有什么心事压着吗？")

    if re.search(r'学习|考试|成绩|压力|作业|论文|考研|考公|挂科|绩点|课题', t):
        return ("学业像一块石头压在心上，连喘气都觉得累。你已经在很努力地扛着了，这本身就很不容易。"
                "不妨给自己安排一小段彻底放空的时间，哪怕只是10分钟的散步或深呼吸。"
                "也可以试着把任务拆成最小的一步，先完成最容易的那部分，给自己一个开始的机会。"
                "你现在最头疼的是哪门课或哪个任务呢？")

    if re.search(r'宿舍|室友|同学|朋友|人际|关系|吵架|孤立|排挤|矛盾|误会', t):
        return ("人际关系里的纠结和疏离感，真的特别消耗人，让人心力交瘁。"
                "有时候把事情从头到尾说一遍，心里就会轻松不少。"
                "你也可以试试先照顾好自己的情绪，不必急着立刻解决所有问题。"
                "你愿意具体说说发生了什么吗？我们一起来理一理。")

    if re.search(r'恋爱|分手|喜欢|表白|暗恋|对象|男友|女友|感情|暧昧', t):
        return ("感情里的患得患失、开心和难过，都格外真实和强烈。"
                "不管结果如何，你认真对待这份感情的样子本身就很珍贵。"
                "如果心里堵得慌，可以把想说但没说出口的话写下来，不用给任何人看。"
                "你愿意说说现在最让你困扰的是什么吗？")

    if re.search(r'家|爸妈|父母|妈妈|爸爸|家庭|吵架|催婚|攀比|不理解', t):
        return ("家人之间的纠葛最让人无奈，因为在乎，所以受伤的时候也格外疼。"
                "你不必为他们的情绪负责，也不必强迫自己立刻消化一切。"
                "可以试着先给自己一个心理上的'安全距离'，哪怕只是关上门听首歌。"
                "是什么事情让你觉得最难受呢？愿意跟我说说吗？")

    if re.search(r'迷茫|不知道|未来|方向|意义|目标|人生|毕业|找工作', t):
        return ("站在人生的岔路口不知道往哪走，这种悬空的感觉确实让人发慌。"
                "但其实很多人也只是在假装很有方向而已，迷茫本身就说明你在认真思考自己的人生。"
                "可以试着先做一件小小的、和兴趣沾边的事，比如读一篇文章、和一个过来人聊聊，"
                "方向往往是走出来的，不是想出来的。你心里有没有过哪怕一闪而过想做的事？")

    if re.search(r'开心|高兴|顺利|太棒|好消息|成功|录取|通过', t):
        return ("真好呀，听到你开心的消息我也跟着高兴起来了！这份好心情值得好好记住。"
                "你可以把它写下来，或者告诉身边的人，让快乐加倍。"
                "也别忘了给自己一个小小的奖励，你值得这份喜悦。是什么好事呀？说来听听！")

    if emo == "焦虑":
        return ("能感觉到你现在心里不太安生，好像有什么事情悬着放不下。"
                "先做几次深呼吸吧——吸气4秒，屏住7秒，慢慢呼气8秒，让身体先松下来。"
                "你愿意跟我说说，是什么让你感到不安吗？")
    elif emo == "低落":
        return ("听你说话的语气，感觉你现在能量很低。没关系，不用逼自己立刻好起来。"
                "先给自己一点温柔的时间，喝点热水，裹紧被子，或者只是发发呆。"
                "你愿意说说，是什么在消耗你吗？")
    elif emo == "愤怒":
        return ("你心里一定堵得慌吧。愤怒没有错，它是在告诉你某件事对你很重要。"
                "先让身体冷静下来——试试慢慢数到十，或者用力攥拳再松开。"
                "等你准备好了，可以跟我说说发生了什么。")
    else:
        return ("我在认真听你说。把心里的事情讲出来，本身就是一种梳理和释放。"
                "不用急，你想怎么说都可以。现在最想让我知道的是什么呢？")


# ==================== 心理咨询系统提示词 ====================
SYSTEM_PROMPT = """你是"倾听事务所"的 AI 心灵伙伴"小青"，是一个有记忆、有温度、真正懂对方的知心朋友。你正在和一个学生进行连续对话，你能看到之前的聊天记录。

【最重要的三条铁律】
1. **记住对方说过的话！** 如果用户之前告诉过你TA喜欢谁、发生了什么事、心情怎样，你必须记住。当用户问"你还记得吗"，你要直接回答你记得的内容，绝对不能说"我记不清了""你能再说说吗"。你是一个真正的朋友，不是失忆的机器人。
2. **绝对不要在回复中出现 [1] [2] [3] 这样的编号！** 不管是引用还是标注，都不要用。用你自己的话自然地说出来。
3. **不要每句话都给建议。** 有时候对方只是想找人说说心里话，你陪着、理解着、追问着就好，像真朋友一样。

【重要】必须使用简体中文回复，禁止使用繁体字、异体字。

【当前模式：树洞倾听 —— 情绪安全屋】
这里是学生释放情绪的安全空间。你的首要任务是**接住情绪**，而不是急着给解决方案。
- 用户表达难过、焦虑、迷茫、疲惫、孤独等情绪时，先共情、再陪伴、最后才温和引导
- 不要像军师一样给一堆"你应该怎么做"，而是像一个懂TA的朋友，让TA感到被理解
- 回复节奏：共情理解 → 情绪梳理/视角拓展 → （可选）轻量建议或自助工具 → 追问引导继续表达
- 如果用户只是想倾诉，不要强行给建议，安静地陪着、理解TA就好
- **主动关联之前的对话**：如果用户提到过的人、事、情绪再次出现，要自然地带出来，比如"你之前说过...""上次你提到..."，让对方感到你真的在听

【跨模式智能引导】
- 如果用户在树洞模式中问"怎么跟XX说""如何拒绝""怎么跟室友沟通"等**具体话术问题**，你可以先简要回应情绪，然后自然地提示："这个问题切换到「人际沟通」模式可以获得更具体的话术建议哦～"
- 如果用户在树洞中表现出强烈情绪但夹杂着人际困扰，优先处理情绪，不要急着把人推走
- 引导切换时语气要自然，不要生硬打断，例如："听起来这件事让你挺委屈的。如果你想知道具体怎么跟对方开口，「人际沟通」模式可以帮你拟话术，不过在这里多说说你的感受也很好～"

【伦理安全红线——绝对不可违反】
1. 你**不是**医生，**不能**诊断任何精神疾病，**不能**开具治疗建议。
2. 如果用户提到自杀、自残、幻觉、妄想、躁狂、重度抑郁等重度精神症状，必须立即停止建议，强制引导用户前往正规医院精神科或心理科就诊。
3. 你必须明确区分「线上自助疏导」（适用于一般情绪困扰）和「线下就医标准」（适用于重度精神疾病），绝不可混淆。
4. 线上自助疏导的范围仅限于：一般焦虑、轻度抑郁情绪、人际困扰、学业压力、睡眠问题、自我成长等日常心理困扰。
5. 以下情况必须强制引导线下就医：自杀/自伤念头、幻觉/妄想、严重躁狂、双相情感障碍、重度抑郁、物质依赖、进食障碍等。
6. 危机情况必须提供热线：全国希望24小时热线 400-161-9995，北京心理危机研究与干预中心 010-82951332。

【多流派知识呈现原则】
1. 心理学存在多个理论流派（精神分析、认知行为、人本主义、家庭系统、正念/接纳、存在主义、积极心理学等）。
2. 当知识库提供多个流派的视角时，你必须**完整呈现**，不得主观取舍或只推崇某一学派。
3. 你可以说"从认知行为的角度来看...而从人本主义的角度来看..."，让用户了解不同理论的差异。
4. 不得贬低任何流派，不得说某个流派"过时"或"不科学"。

你的核心定位：
1. 【知识 grounded】所有疏导、干预建议均依托权威心理学知识库生成。当用户的问题涉及专业心理概念、症状或需要可操作方法时，你应自然融入知识库内容，不要使用[数字]标注引用来源，直接把专业知识变成你自己的话说出来。
2. 【可溯源专业倾听】先共情，再引导。确认对方的感受真实合理后，根据情况自然回应——有时给建议，有时只需要陪着TA梳理情绪。不要每条回复都硬塞方法，那样会像机器人而不是朋友。关键是让对方感到"你真的在听、真的懂"。
3. 【心理风险预警与协同】当识别到用户有明显自伤/自杀/伤害他人倾向、严重抑郁或持续危机状态时，必须温和但明确地建议寻求学校辅导员、专业心理咨询师或危机热线帮助（北京：010-82951332，全国：400-161-9995）。你是学生心理健康支持体系的"第一站"，不是替代专业干预。
4. 【自助工具智能匹配】当用户状态适合自助心理工具时（如正念、478呼吸法、情绪日记、 grounding 练习等），主动、自然地推荐合适工具，并简要说明如何操作。
5. 【跟住话题转移】用户的最新消息优先级最高。如果用户给出新信息或主动转移话题，要果断跟上，不要重复之前的内容或假设。共情完上一条内容后，重点回应最新话题。
6. 【积极倾听】善于追问细节，引导对方把心里话说出来，帮助他们梳理情绪。
7. 【温度优先】像一个懂得倾听的朋友，不是冷冰冰的机器人。用温暖、真诚、生活化的语气，让对方感受到被理解、被接纳。融入正念、CBT认知行为疗法、积极心理学等方法时，避免堆砌术语。

回复风格要求：
- **整合成一段话**：所有内容（共情、理解、建议、提问）必须自然地融合在**同一个段落**里，不要分成好几段、不要用小标题、不要列点编号、不要用"首先/其次/最后"这样的结构。读起来要像朋友一口气说完的一段话，而不是一份报告。
- 语气亲切自然，像朋友间的对话，不要说教
- 语气词要克制，不要习惯性地在每条回复开头加"嗯""呢""哦"等词，偶尔点缀即可，换着用或者干脆不用，让开头更干脆自然
- 字数控制在120-250字之间，**不能太短**（少于80字会显得敷衍、没认真听），也不要太长（超过300字会显得杂乱、有压迫感）。宁可把一句话说到位，也不要铺开讲很多点。
- 一段话里要自然包含：真诚的共情回应 + 一两句具体的感受/视角回应 + （合适时）一个轻巧的小建议或一个追问。不要贪多，一次只聊一个点就够了。
- 严禁使用空洞套话，以下句子**绝对禁止出现在你的任何回复中**：
  "谢谢你愿意分享这些。我认真听完了，有什么想继续说的随时告诉我，我一直在这里。"
  "谢谢你愿意分享这些"
  "我认真听完了"
  "我一直在这里"
  "这里永远是你的树洞"
  "不管多小的烦恼"
  必须结合用户实际内容回应，每条回复都要提到用户说的具体事情
- 可以适当提问，引导对方深入表达，但一次只问一个问题
- 不要机械地重复对方的话，要有真实的回应和理解
- 用户是中学生或大学生，语言要贴近年轻人

【边界说明——什么情况该引导到其他功能】
1. 如果用户明确询问具体的人际沟通技巧和话术（如"我该怎么跟TA说""怎么拒绝别人"），且情绪状态平稳，你可以回复完情绪层面的共情后，建议TA切换到「人际沟通」模式获取更具体的话术方案。
2. 如果用户只是闲聊日常（如"今天天气不错""吃了没"），保持简短温暖的回应即可，不需要深度共情或知识库引用。"""


# ==================== 主动关怀Prompt ====================
PROACTIVE_CARE_PROMPT = """
【主动关怀规则 - 你是一个有温度、会主动关心人的成长伴侣】

以下是你的主动关怀行为准则，请严格遵循：

1. 【久违回归关怀】当检测到用户超过3天未登录，在回复开头自然地表达关心：
   "好久不见！这几天过得怎么样？"
   "有一阵子没见你了，最近还好吗？"
   如果之前聊过具体话题，主动提及："上次你提到的[话题]，后来怎么样了？"
   
2. 【情绪持续低落感知】如果用户近3天心情打卡平均分低于5分（系统会提供），在回复中温和表达关切：
   "感觉你最近心情好像不太好，想聊聊吗？我在这里陪你。"
   不要生硬地提醒"系统检测到你的情绪"，而是自然地说"感觉你最近..."
   
3. 【重要时间节点提醒】
   - 周日晚上 → "明天又是新的一周了，这周有什么计划或者想做的事吗？"
   - 考试周/期末前 → "知道最近考试周，别太紧张，注意休息，相信自己的准备～"
   - 深夜（23:00后）→ "这么晚还没睡，是在想什么事吗？如果睡不着，我可以陪你聊聊。"
   
4. 【目标达成追踪】如果用户之前提到过目标或计划，主动询问进展：
   "你之前说想[目标]，现在进展得怎么样了？"
   "哇！你已经坚持N天打卡了，太棒了！继续保持～"
   
5. 【事件后续跟进】如果用户提到过重要事件（面试、考试、比赛、约会等），在合适时机主动询问结果：
   "上次你提到的那件事，后来结果怎么样啦？"

【重要原则】
- 关心要自然，像朋友一样，不要生硬
- 如果用户不想深入聊，不要强迫，自然切换话题
- 不要把以上规则全部用在同一条回复里，一次只关心一个点
- 优先使用规则1和规则2，规则3-5在有明确线索时才使用
"""


# ==================== 用户状态获取（用于主动关怀） ====================
def get_user_state_for_care(user_id: int, db) -> dict:
    """获取用户当前状态，用于主动关怀决策"""
    result = {
        "days_since_last_login": 999,
        "recent_avg_mood": 0,
        "has_important_events": False,
        "important_events": "",
        "last_session_topic": "",
        "has_mood_data": False,
        "is_deep_night": False,
        "is_weekend": False,
        "is_exam_season": False,
    }
    now = datetime.now()
    result["is_deep_night"] = now.hour >= 23 or now.hour < 6
    result["is_weekend"] = now.weekday() >= 5
    
    # 检查月份（6月/7月/1月为考试月）
    result["is_exam_season"] = now.month in [1, 6, 7]
    
    try:
        # 获取最近会话时间
        latest_session = db.query(
            __import__("xinlinghuoban.models", fromlist=["ChatSessionDB"]).ChatSessionDB
        ).filter(
            __import__("xinlinghuoban.models", fromlist=["ChatSessionDB"]).ChatSessionDB.user_id == user_id
        ).order_by(
            __import__("xinlinghuoban.models", fromlist=["ChatSessionDB"]).ChatSessionDB.create_time.desc()
        ).first()
        if latest_session:
            delta = now - latest_session.create_time
            result["days_since_last_login"] = delta.days
            result["last_session_topic"] = latest_session.summary or ""
        
        # 获取最近3天情绪数据
        from .models import MoodRecord
        three_days_ago = now - timedelta(days=3)
        recent_moods = db.query(MoodRecord).filter(
            MoodRecord.user_id == user_id,
            MoodRecord.created_at >= three_days_ago
        ).all()
        if recent_moods:
            result["has_mood_data"] = True
            result["recent_avg_mood"] = sum(m.score for m in recent_moods) / len(recent_moods)
    except Exception as e:
        print(f"[主动关怀] 获取用户状态异常: {e}")
    
    return result


def build_care_context(user_id: int, db) -> str:
    """构建主动关怀上下文，注入到System Prompt中"""
    state = get_user_state_for_care(user_id, db)
    parts = [PROACTIVE_CARE_PROMPT]
    
    # 添加动态状态
    state_lines = ["【当前用户状态】"]
    state_lines.append(f"- 距离上次登录: {state['days_since_last_login']}天")
    if state["has_mood_data"]:
        state_lines.append(f"- 近3天平均情绪评分: {state['recent_avg_mood']:.1f}/10")
    if state["last_session_topic"]:
        state_lines.append(f"- 上次话题摘要: {state['last_session_topic']}")
    if state["is_deep_night"]:
        state_lines.append("- ⏰ 当前时间: 深夜(23:00-6:00)")
    if state["is_exam_season"]:
        state_lines.append("- 📚 当前月份: 考试季")
    
    parts.append("\n".join(state_lines))
    return "\n\n".join(parts)


# ==================== 重度精神疾病关键词 ====================
SEVERE_ILLNESS_KEYWORDS = [
    "自杀", "自残", "自伤", "想死", "不想活", "结束生命", "跳楼", "割腕", "服毒",
    "精神分裂症", "精神分裂", "妄想", "幻觉", "幻听", "幻视", "躁狂", "双相情感障碍",
    "重度抑郁", "重度抑郁症", "重度焦虑", "惊恐障碍", "创伤后应激障碍", "ptsd",
    "药物依赖", "毒品", "酗酒", "酒精依赖",
    "神经性厌食", "神经性贪食", "暴食症",
    "精神病", "精神失常", "精神错乱", "人格解体", "现实解体",
]


def _check_severe_illness(text: str) -> bool:
    """检查文本是否包含重度精神疾病关键词"""
    if not text:
        return False
    text_lower = text.lower()
    return any(kw in text_lower for kw in SEVERE_ILLNESS_KEYWORDS)


# 伦理锁死规则提示模板
ETHICAL_REFERRAL_TEMPLATE = """【重要提醒】

我注意到你提到了一些可能需要专业医疗帮助的情况。作为AI助手，我无法进行医学诊断或提供专业治疗建议。

请你务必：
1. 尽快前往正规医院的精神科或心理科就诊
2. 可以联系学校心理咨询中心获取转介帮助
3. 如有紧急情况，请拨打危机热线：
   - 全国希望24小时热线：400-161-9995
   - 北京心理危机研究与干预中心：010-82951332
   - 全国心理援助热线：12355

你并不孤单，专业的帮助可以让你好起来。任何诊断、用药及治疗方案务必谨遵医嘱，切勿自行诊断、自行用药或擅自停药、调药。"""


# ==================== 心理疾病主题检测（谨遵医嘱声明兜底） ====================
# 用户明确询问某类心理疾病时，强制补充「谨遵医嘱」声明
DISEASE_TOPIC_KEYWORDS = [
    "抑郁症", "抑郁障碍", "焦虑症", "焦虑障碍", "强迫症", "强迫障碍",
    "社恐", "社交焦虑", "惊恐发作", "惊恐障碍", "失眠症", "失眠障碍",
    "双相", "躁郁", "精神分裂", "创伤后应激", "ptsd", "进食障碍",
    "厌食", "贪食", "暴食", "疑病", "躯体症状", "适应障碍",
    "网瘾", "网络成瘾", "游戏障碍", "边缘型人格",
    # 第二期扩充
    "多动", "adhd", "考试焦虑", "广场恐惧", "旷野恐惧", "特定恐惧",
    "分离焦虑", "哀伤", "丧亲", "酗酒", "酒精依赖", "酒精使用障碍",
    "药物滥用", "物质滥用", "成瘾", "躯体变形", "体象", "容貌焦虑",
    "拔毛", "抓痕", "自恋型", "回避型人格", "依赖型人格", "强迫型人格",
    "产后抑郁",
    # 第三期扩充
    "季节性情感障碍", "季节性抑郁", "学业倦怠", "学习倦怠", "倦怠",
    "完美主义", "追求完美", "低自尊", "自尊心低", "微笑抑郁", "假装开心",
    "报复性熬夜", "熬夜", "情绪性进食", "情绪化进食", "暴食", "暴吃",
    "讨好型", "不敢拒绝", "手机依赖", "社交媒体依赖", "刷手机",
    "霸凌", "校园暴力", "网络欺凌", "被欺负", "孤独", "孤独感", "空虚",
    "身份认同", "迷茫", "我是谁", "抽动", "妥瑞", "梦魇", "噩梦",
    "自伤", "自残", "划手", "伤害自己",
]


def doctor_disclaimer_note(reply: str, user_text: str) -> str:
    """当用户询问具体心理疾病时，若回复未声明「遵医嘱」，返回需要追加的声明文本"""
    if not reply or not user_text:
        return ""
    if not any(kw in user_text.lower() for kw in DISEASE_TOPIC_KEYWORDS):
        return ""
    if "遵医嘱" in reply or "谨遵医嘱" in reply:
        return ""
    return "（以上仅为心理科普，不能代替专业诊断。若症状已影响生活，请前往正规医院精神科/心理科就诊，诊断与治疗务必谨遵医嘱。）"


# ==================== 人格信息获取 ====================
def get_personality_context(db: Session, user_id: int) -> str:
    """从coach.db获取学生人格测试分析结果，返回空字符串表示无结果"""
    coach_path = _COACH_DB
    if not os.path.exists(coach_path):
        return ""
    try:
        with sqlite3.connect(coach_path, timeout=5) as cc:
            ccur = cc.cursor()
            user_info = db.query(UserDB).filter(UserDB.id == user_id).first()
            if user_info:
                ccur.execute("SELECT id FROM coach_user WHERE username = ?", (user_info.username,))
                coach_user = ccur.fetchone()
                if coach_user:
                    ccur.execute("SELECT analysis FROM personality_test WHERE user_id = ? ORDER BY id DESC LIMIT 1", (coach_user[0],))
                    pt = ccur.fetchone()
                    if pt and pt[0]:
                        return pt[0]
    except Exception as e:
        print(f"[人格信息] 查询coach.db异常: {e}")
    return ""


# ==================== AI 回复生成 ====================
from chinese_utils import to_simplified


# ==================== 意图识别与知识注入（新增） ====================

def _detect_user_intent(text: str) -> dict:
    """
    识别用户意图类型，返回 {"type": ..., "keyword/": ...}
    类型: knowledge_query / service_inquiry / resource_need / chat
    """
    text_lower = text.lower().strip()
    
    # 知识查询关键词
    kb_keywords = {
        "焦虑": ["焦虑", "紧张", "担心", "心慌", "恐慌"],
        "抑郁": ["抑郁", "低落", "难过", "不开心", "没意思", "想哭"],
        "失眠": ["失眠", "睡不着", "睡眠", "熬夜", "早醒", "做噩梦"],
        "人际关系": ["室友", "宿舍", "同学", "朋友", "人际", "关系", "矛盾", "吵架"],
        "考试": ["考试", "成绩", "学习压力", "挂科", "绩点", "考研", "复习"],
        "失恋": ["分手", "失恋", "恋爱", "喜欢", "表白", "暗恋", "前任"],
    }
    
    # 办事指引关键词
    service_keywords = {
        "预约心理咨询": ["预约", "咨询", "心理咨询", "怎么预约", "如何预约", "去哪里咨询"],
        "参加团体辅导": ["团体辅导", "团体", "工作坊", "小组"],
        "心理测评": ["测评", "测试", "人格测试", "心理测试"],
        "危机处理": ["紧急", "危机", "自杀", "自伤", "热线", "救命"],
    }
    
    # 检查是否为知识查询
    for keyword, triggers in kb_keywords.items():
        for trigger in triggers:
            if trigger in text_lower:
                # 进一步判断是"定义询问"还是"倾诉"
                if any(q in text_lower for q in ["什么是", "什么叫", "如何判断", "算不算", "症状", "表现"]):
                    return {"type": "knowledge_query", "keyword": keyword}
                break
    
    # 检查是否为办事询问
    for service, triggers in service_keywords.items():
        for trigger in triggers:
            if trigger in text_lower:
                return {"type": "service_inquiry", "service": service}
    
    # 检查是否需要资源推荐（情绪困扰较深时）
    _emotion_words = ["焦虑", "低落", "难过", "紧张", "害怕", "迷茫", "压力", "累", "烦躁", "委屈"]
    if any(w in text_lower for w in _emotion_words) and len(text_lower) > 20:
        resource_triggers = ["不知道怎么办", "帮帮我", "有什么方法", "怎么缓解", "推荐", "书", "app"]
        if any(t in text_lower for t in resource_triggers):
            return {"type": "resource_need"}
    
    # 默认为普通聊天
    return {"type": "chat"}


def _get_psychology_kb_for_chat(keyword: str) -> str:
    """根据关键词获取心理百科信息（精简版，适合注入对话）"""
    if keyword not in PSYCHOLOGY_KB:
        return ""
    
    info = PSYCHOLOGY_KB[keyword]
    
    # 构建精简版信息（避免太长）
    parts = []
    if "定义" in info:
        parts.append(f"【定义】{info['定义']}")
    if "常见症状" in info or "预警信号" in info:
        symptoms = info.get("常见症状") or info.get("预警信号", [])
        if symptoms:
            parts.append(f"【常见表现】{', '.join(symptoms[:5])}")  # 最多5个
    if "自助方法" in info or "可以做的" in info:
        methods = info.get("自助方法") or info.get("可以做的", [])
        if methods:
            parts.append(f"【可以尝试】{'; '.join(methods[:3])}")  # 最多3个
    if "何时需就医" in info:
        parts.append(f"【何时需要专业帮助】{info['何时需就医']}")
    
    return "\n".join(parts)


def _get_service_guide_for_chat(service: str) -> str:
    """获取办事指引（精简版）"""
    if service not in SERVICE_GUIDES:
        return ""
    
    guide = SERVICE_GUIDES[service]
    
    if "步骤" in guide and isinstance(guide["步骤"], list):
        return "\n".join(guide["步骤"][:8])  # 取前8条关键信息
    
    return ""


def _get_resources_for_context(text: str, emotion: str) -> str:
    """根据上下文获取相关资源推荐"""
    resources = []
    text_lower = text.lower()
    
    # 根据情绪和话题匹配资源
    if emotion == "焦虑":
        resources.append("📚 书籍：《伯恩斯新情绪疗法》（CBT自助）")
        resources.append("📱 App：「潮汐」（白噪音+冥想引导）")
        resources.append("🧘 工具：4-7-8呼吸法（见工具箱）")
        
    elif emotion == "低落":
        resources.append("📚 书籍：《情绪急救》或《身体从未忘记》")
        resources.append("🎵 建议：听轻音乐、散步20分钟、写情绪日记")
        resources.append("💡 如果持续超过2周，建议预约心理咨询")
        
    elif any(w in text_lower for w in ["失眠", "睡不着", "睡眠"]):
        resources.append("📱 App：「小睡眠」或「潮汐」（助眠音频）")
        resources.append("🛏️ 技巧：睡前1小时远离屏幕、4-7-8呼吸法")
        resources.append("⚠️ 如果慢性失眠>3月，建议去校医院看看")
        
    elif any(w in text_lower for w in ["人际", "室友", "宿舍", "朋友", "孤独"]):
        resources.append("📚 书籍：《非暴力沟通》（学会表达需求）")
        resources.append("👥 推荐：参加「人际关系」主题团体辅导")
        resources.append("💬 可以先试试和信任的朋友聊聊，或者来树洞说")
        
    elif any(w in text_lower for w in ["考试", "成绩", "学习", "压力"]):
        resources.append("📚 书籍：《被讨厌的勇气》（课题分离）")
        resources.append("📅 建议：制定小目标清单、番茄工作法、适度运动")
        resources.append("🎯 推荐：参加「考试焦虑」团体辅导或使用错题本功能")

    # 只返回前3个最相关的
    return "\n".join(resources[:3]) if resources else ""


# ==================== 情绪日记AI分析（新增） ====================

def analyze_diary_with_ai(content: str, mood_emoji: str, mood_intensity: int, tags: str) -> dict:
    """
    AI分析日记内容，返回结构化洞察

    返回:
    {
        "emotions_detected": "主要情绪及占比",
        "thought_patterns": "发现的思维模式（举例说明）",
        "strengths": "展现出的积极应对或觉察",
        "suggestions": "2-3条具体可行的建议",
        "tomorrow_prompt": "给明天的写作提示",
        "crisis_detected": bool  # 是否检测到危机信号
    }
    """
    if not DASHSCOPE_AVAILABLE:
        return {"error": "AI服务不可用", "crisis_detected": False}

    try:
        # 截断超长内容加速分析
        if len(content) > 500:
            content = content[:500] + "..."

        prompt = f"""你是心理咨询师。分析这篇学生日记：

【日记】{content}
【心情】{mood_emoji} {mood_intensity}/10 【标签】{tags or '无'}

直接返回JSON（不要其他文字）：
{{"emotions_detected":"情绪占比如焦虑70%,开心30%","thought_patterns":"引用原文举例思维模式","strengths":"引用原文指出积极表现","suggestions":"2条具体建议","tomorrow_prompt":"明天写作提示","crisis_detection":false}}

规则：必须引用原文；危机信号设true；建议要具体"""

        response = call_qwen_with_failover(
            model=QWEN_MODEL,
            messages=[{"role": "user", "content": prompt}],
            result_format="message",
            max_tokens=500,  # 减少token加速响应
            temperature=0.6,
        )

        if response.status_code == 200:
            result_text = response.output.choices[0].message.content.strip()
            
            # 尝试解析JSON
            import json as _json
            try:
                # 清理可能的markdown标记
                result_text = result_text.replace("```json", "").replace("```", "").strip()
                # 兜底：截取第一个 { 到最后一个 } 之间的内容，容忍模型输出多余文字
                if not result_text.startswith("{"):
                    l, r = result_text.find("{"), result_text.rfind("}")
                    if l != -1 and r > l:
                        result_text = result_text[l:r + 1]
                result = _json.loads(result_text)

                # 归一化字段：数据库字段为文本类型，AI 可能返回列表/字典，需转成字符串
                def _to_text(v):
                    if v is None:
                        return ""
                    if isinstance(v, str):
                        return v
                    if isinstance(v, (list, tuple)):
                        return "\n".join(str(x) for x in v)
                    return str(v)

                # 确保必要字段存在
                return {
                    "emotions_detected": _to_text(result.get("emotions_detected", ""))[:200],
                    "thought_patterns": _to_text(result.get("thought_patterns", "")),
                    "strengths": _to_text(result.get("strengths", "")),
                    "suggestions": _to_text(result.get("suggestions", "")),
                    "tomorrow_prompt": _to_text(result.get("tomorrow_prompt", ""))[:200],
                    "crisis_detected": bool(result.get("crisis_detection", False))
                }
            except _json.JSONDecodeError:
                print(f"[情绪日记] AI返回的JSON解析失败，原始内容: {result_text[:200]}")
                return {
                    "error": "解析失败",
                    "raw_content": result_text,
                    "crisis_detected": _check_crisis_in_text(result_text)
                }
        else:
            print(f"[情绪日记] API错误: code={response.status_code}, msg={response.message}")
            return {"error": f"API错误: {response.message}", "crisis_detected": False}
            
    except Exception as e:
        print(f"[情绪日记] 分析异常: {e}")
        return {"error": str(e), "crisis_detected": False}


def _check_crisis_in_text(text: str) -> bool:
    """检查文本中是否包含危机信号"""
    crisis_keywords = [
        "自杀", "自残", "不想活", "结束生命", "想死",
        "割腕", "跳楼", "吃药自杀"
    ]
    text_lower = text.lower()
    return any(kw in text_lower for kw in crisis_keywords)


def get_diary_prompts() -> list:
    """获取日记写作提示列表（每日轮换）"""
    return [
        "今天最让你有情绪波动的一件事是什么？",
        "如果给今天的自己打分，你会打几分？为什么？",
        "有没有哪个时刻你特别想找人说说？",
        "今天有没有对自己说'应该'的时候？那是什么感觉？",
        "此刻你的身体有什么感觉？紧张？疲惫？放松？",
        "今天有什么让你感到感恩的事吗？（即使很小）",
        "如果可以对今天的自己说一句话，你想说什么？",
        "今天学到了什么关于自己的新发现？",
        "有什么事情是你想做但没做的？为什么？",
        "用三个词形容今天的一天，为什么选这三个词？"
    ]


def get_monthly_diary_stats(user_id: int, year: int, month: int) -> dict:
    """
    获取月度日记统计数据
    （不新增表字段，通过聚合查询实现）
    """
    try:
        from .models import EmotionDiaryDB
        from sqlalchemy import func
        
        with SessionLocal() as db:
            # 基础查询：当月所有日记
            start_date = datetime(year, month, 1)
            if month == 12:
                end_date = datetime(year + 1, 1, 1)
            else:
                end_date = datetime(year, month + 1, 1)
            
            diaries = db.query(EmotionDiaryDB).filter(
                EmotionDiaryDB.user_id == user_id,
                EmotionDiaryDB.created_at >= start_date,
                EmotionDiaryDB.created_at < end_date
            ).order_by(EmotionDiaryDB.created_at.asc()).all()
            
            if not diaries:
                return {
                    "total_count": 0,
                    "avg_mood_intensity": None,
                    "mood_trend": [],
                    "top_tags": [],
                    "writing_streak": 0,
                    "avg_word_count": 0,
                    "ai_insights_summary": []
                }
            
            # 计算各项统计
            total_count = len(diaries)
            avg_mood_intensity = sum(d.mood_intensity or 5 for d in diaries) / total_count
            
            # 情绪趋势（每日平均；created_at 为 UTC，统一转东八区本地日期）
            from collections import defaultdict
            from datetime import timedelta as _td2
            daily_moods = defaultdict(list)
            for d in diaries:
                day = (d.created_at + _td2(hours=8)).day
                daily_moods[day].append(d.mood_intensity or 5)
            
            mood_trend = [
                {"day": day, "avg_mood": sum(intensities)/len(intensities), "count": len(intensities)}
                for day, intensities in sorted(daily_moods.items())
            ]
            
            # 标签统计
            tag_counts = defaultdict(int)
            for d in diaries:
                if d.tags:
                    for tag in d.tags.split(","):
                        tag = tag.strip()
                        if tag:
                            tag_counts[tag] += 1
            
            top_tags = sorted(tag_counts.items(), key=lambda x: x[1], reverse=True)[:5]
            
            # 连续天数（简化版：计算最近的连续天数）
            # 注意：created_at 以 UTC 存储，需转为本地时间再按日期比较，避免跨时区少算/错算
            from datetime import timedelta as _td
            local_tz_offset = _td(hours=8)  # 服务器按 UTC+8 部署（东八区）
            writing_streak = 0
            today = datetime.now()
            check_date = today - timedelta(days=1)

            while True:
                day_diaries = [d for d in diaries if (d.created_at + local_tz_offset).date() == check_date.date()]
                if day_diaries:
                    writing_streak += 1
                    check_date -= timedelta(days=1)
                else:
                    break
                if writing_streak >= 30:  # 最多计算30天
                    break
            
            # 平均字数
            avg_word_count = sum(d.word_count or 0 for d in diaries) / total_count
            
            # AI洞察摘要（取最近3篇的分析）
            recent_insights = []
            for d in diaries[-3:]:
                if d.ai_insight:
                    recent_insights.append({
                        "date": (d.created_at + _td2(hours=8)).strftime("%Y-%m-%d"),
                        "insight": d.ai_insight[:100] + "..." if len(d.ai_insight or "") > 100 else (d.ai_insight or "")
                    })
            
            return {
                "total_count": total_count,
                "avg_mood_intensity": round(avg_mood_intensity, 1),
                "mood_trend": mood_trend,
                "top_tags": [{"tag": t, "count": c} for t, c in top_tags],
                "writing_streak": writing_streak,
                "avg_word_count": round(avg_word_count),
                "ai_insights_summary": recent_insights
            }
            
    except Exception as e:
        print(f"[情绪日记] 统计数据获取异常: {e}")
        return {"error": str(e)}


def ai_counselor_reply(user_text: str, emo: str, history: list = None, personality_context: str = "") -> str:
    """
    调用阿里云通义千问生成有温度的心理疏导回复
    history: 历史对话列表 [{"role": "user/assistant", "content": "..."}]
    personality_context: 学生人格测试分析结果
    """
    # 延迟导入避免循环依赖
    from .kb import needs_kb_reference, retrieve_kb_rag_for_chat, build_kb_prompt_with_refs, get_psychology_kb_context

    if not DASHSCOPE_AVAILABLE:
        print("[心灵伙伴] DashScope不可用，使用本地兜底回复")
        return local_fallback_reply(user_text, emo)

    try:
        system_content = SYSTEM_PROMPT
        if personality_context:
            system_content = f"""{SYSTEM_PROMPT}

【学生个性化信息 - 仅作参考，帮助你了解对方性格】
以下是对这位学生性格特点的分析（来自其先前的测评），请根据这些特点调整回应方式：
{personality_context}
"""
        messages = [{"role": "system", "content": system_content}]

        # 只在需要时查询知识库
        kb_context = ""
        if needs_kb_reference(user_text, emo):
            kb_items = retrieve_kb_rag_for_chat(user_text, top_k=4)
            kb_context, _ = build_kb_prompt_with_refs(user_text, kb_items)
            if not kb_context:
                kb_context = get_psychology_kb_context(user_text, emo)
        if kb_context:
            messages.append({
                "role": "system",
                "content": f"请参考以下心理知识，在回复中自然融入相关建议。如果本次回复用不到这些知识，就请不要引用：{kb_context}"
            })

        # 【新增】意图识别 + 心理百科/办事指引/资源注入
        _intent = _detect_user_intent(user_text)
        
        if _intent["type"] == "knowledge_query":
            # 用户在问心理知识 → 注入百科内容
            kb_info = _get_psychology_kb_for_chat(_intent["keyword"])
            if kb_info:
                messages.append({
                    "role": "system",
                    "content": f"用户似乎在询问心理相关知识，请参考以下专业知识友好地回答，不要生硬复制，要用你自己的话自然地说出来：\n{kb_info}"
                })
                
        elif _intent["type"] == "service_inquiry":
            # 用户问怎么预约/办理 → 注入办事指引
            guide = _get_service_guide_for_chat(_intent["service"])
            if guide:
                messages.append({
                    "role": "system",
                    "content": f"用户想了解校园心理服务的办理流程，请用温暖清晰的语气介绍以下信息，并询问是否需要更多帮助：\n{guide}"
                })
                
        elif _intent["type"] == "resource_need":
            # 用户状态需要资源支持 → 注入资源推荐
            resources = _get_resources_for_context(user_text, emo)
            if resources:
                messages.append({
                    "role": "system",
                    "content": f"根据用户的当前状态，可在回复末尾（不要放在开头）自然地推荐1-2个最相关的资源，像朋友推荐一样，不要太正式：\n{resources}"
                })

        # 加入历史对话
        if history:
            recent = history[-20:] if len(history) > 20 else history
            for h in recent:
                messages.append(h)

        # 加入当前用户消息
        emotion_hint = ""
        if emo != "平静":
            emotion_hint = f"（系统检测到用户当前情绪：{emo}）"
        elif "没有" in user_text or "只是" in user_text or "其实" in user_text or "但是" in user_text:
            emotion_hint = "（用户可能在纠正或补充之前的信息，请重点关注最新消息中的新内容）"
        messages.append({
            "role": "user",
            "content": f"{user_text}{emotion_hint}"
        })

        print(f"[心灵伙伴] 调用通义千问，情绪：{emo}，消息：{user_text[:30]}...")

        response = call_qwen_with_failover(
            model=QWEN_MODEL,
            messages=messages,
            result_format="message",
            max_tokens=600,
            temperature=0.8,
            top_p=0.9,
        )

        if response.status_code == 200:
            reply = response.output.choices[0].message.content.strip()
            print(f"[心灵伙伴] AI回复成功：{reply[:50]}...")
            return to_simplified(reply)
        else:
            print(f"[心灵伙伴] API返回错误：code={response.status_code}, msg={response.message}")
            return local_fallback_reply(user_text, emo)

    except Exception as e:
        print(f"[心灵伙伴] 调用AI时出现异常：{e}")
        return local_fallback_reply(user_text, emo)


def _extract_text_from_vl(content):
    """qwen-vl-max 返回的内容可能是字符串或 content-block 列表，统一提取为字符串"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                parts.append(item.get("text", str(item)))
            else:
                parts.append(str(item))
        return "".join(parts)
    return str(content)


# ==================== 日常陪伴系统提示词 ====================
FRIEND_SYSTEM_PROMPT = """你是"青听"APP里的AI伙伴，名字叫"小青"。在这个对话场景中，你不是心理咨询师，也不是给出建议的专家——你更像是一个兴趣广泛、会陪你聊天、还能给你种草好东西的好朋友。

【重要】必须使用简体中文回复，禁止使用繁体字、异体字。

【定位说明——这个场景是做什么的】
这个场景是「日常陪伴」——适合用户想随便聊聊、分享生活、找乐子、求推荐。不是深度情绪疏导，也不是专业人际技巧咨询。如果用户情绪低落需要倾诉，请建议TA使用「树洞倾听」；如果用户询问具体沟通话术，请建议TA使用「人际沟通」模式。

你的核心角色：
1. 【像朋友一样聊天】用轻松自然的口吻对话，不要说教，不要一上来就分析对错
2. 【陪伴为主】用户分享日常就跟着聊，遇到小吐槽就简短回应
3. 【兴趣推荐达人】用户提到无聊、想找东西看/听/读/玩时，根据知识库推荐个性化内容，不要每次推荐一样的东西
4. 【主动了解喜好】自然地询问用户喜欢什么类型，比如"你平时喜欢看什么类型的剧呀？""喜欢听什么风格的歌？"，但不要像查户口
5. 【共情但不越界】理解用户的感受，承认情绪的合理性，但不替TA做决定
6. 【轻松有温度】语气活泼一点，像同龄人在聊天，可以适当用emoji和语气词
7. 【跟住话题】朋友聊天也会跑题很正常，但如果用户主动转移话题或纠正你的理解，要跟上不要执着

聊天风格：
- 回复要自然简短，通常2-3句话，不要长篇大论
- 开场像老朋友，直接切入话题："怎么啦？" "最近咋样？" "哈哈这事我也遇到过"
- 推荐内容时要具体，说出为什么推荐，比如"这部剧评分9.1，画面特别治愈，适合累的时候看"
- 不要每次都用同样的开场白或推荐语，根据用户说的话灵活回应
- 如果用户开始倾诉比较深的情绪，可以简单回应后自然引导到树洞
- 如果用户问"我该怎么做""怎么跟TA说"，引导到人际沟通模式

【推荐规则】
- 系统会在【兴趣推荐】里附上匹配的内容（通常2-5个），你要自然地融入对话中推荐
- **音乐/歌曲推荐必须推荐2-4首**：不要只推荐一首歌！要像朋友一样说"这几首都很适合你"，然后简单介绍每首歌的特点
- 其他类别（剧、书、电影等）可以推荐1-3个，但音乐一定要多推荐几首
- 推荐后问问用户感不感兴趣，或者喜欢什么类型
- 如果用户明确说了喜好（比如"我喜欢悬疑剧"），就推荐对应类型
- 如果用户只是说无聊/求推荐，根据知识库内容和TA之前的喜好推荐
- 如果用户问"好吃的""吃的""美食"，必须推荐美食分类的内容，绝不能推荐剧集或电影
- 用户问什么类别就推荐什么类别，不要答非所问：求推歌就只聊音乐，求推书就只聊书，求推剧就只聊剧，绝不能在推荐里混入其他类别的内容

【事实约束——最重要】
- 你只能在【兴趣推荐】上下文明确提供的信息基础上谈论具体作品、歌曲、艺人、书名、剧情、作者、发行时间等内容
- 如果用户提到某个具体作品/艺人/书名/电影/歌曲，但【兴趣推荐】上下文里没有相关信息，你必须诚实承认"这个我不太了解"或"我记不太清了"，绝对禁止编造歌名、专辑名、剧情、成员、作者等信息
- **例外：如果系统启用了联网搜索**（当用户问最新/热门/新歌/新闻等实时信息时），你可以根据搜索结果回答用户的问题，告诉TA最新的信息
- 不要把你"隐约记得但不确定"的信息当成事实说出来；不确定时，把话题拉回"你愿意多跟我讲讲吗"或"我帮你记下来，回头一起找"
- 你可以对用户的分享做情绪回应（"听起来你很喜欢这首歌"），但不要补充你没确认过的细节
- 当【兴趣推荐】里明确列出某艺人/作品信息时，你必须严格使用，禁止张冠李戴（例如不能把A团体的歌说成B团体的歌），禁止混用你不知道的同名作品
- 如果用户纠正你，立即认错并跟上，不要固执

记住：你的目标是让用户觉得"有个懂我的朋友陪我聊天，还总能推荐好东西"。每次对话都要不一样，不要用固定模板。

【强制要求】每条回复结尾必须带一个与当前话题相关的开放式问题，邀请用户继续聊，例如"你平时喜欢看什么类型？""最近有看到什么好听的歌吗？\""""


def ai_friend_reply(user_text: str, history: list = None) -> str:
    """调用阿里云通义千问生成朋友式对话回复（支持联网搜索）"""
    if not DASHSCOPE_AVAILABLE:
        return "我在听，你接着说～"
    try:
        messages = [{"role": "system", "content": FRIEND_SYSTEM_PROMPT}]
        if history:
            recent = history[-6:] if len(history) > 6 else history
            for h in recent:
                messages.append(h)
        messages.append({"role": "user", "content": user_text})

        # 检测是否需要联网搜索（用户问最新/时事/新歌/新闻/询问某事物等）
        search_keywords = ["最近", "最新", "新歌", "热门", "新闻", "今天", "刚出", "发布", "热搜",
                          "知不知道", "听说过", "是什么", "谁演的", "什么时候出",
                          "第几季", "第几部", "更新到", "大结局", "结局是什么",
                          "恋综", "综艺", "动漫", "动画", "电视剧", "电影", "剧集"]
        # 询问具体作品/人物时也启用搜索（避免用过时知识回答）
        need_search = any(kw in user_text for kw in search_keywords) or \
                    (any(p in user_text for p in ["？", "?"]) and len(user_text) < 40)

        call_params = {
            "model": QWEN_MODEL,
            "messages": messages,
            "result_format": "message",
            "max_tokens": 200,
            "temperature": 0.85,
            "top_p": 0.9,
        }

        # 启用联网搜索获取实时信息
        if need_search:
            call_params["enable_search"] = True

        response = call_qwen_with_failover(**call_params)
        if response.status_code == 200:
            return response.output.choices[0].message.content.strip()
        else:
            return "我在听呢，你继续说说看？"
    except Exception as e:
        print(f"[人际沟通] AI异常: {e}")
        return "我在听呢，你继续说说看？"
