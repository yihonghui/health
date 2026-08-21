# -*- coding: utf-8 -*-
"""
心灵伙伴 - 数据库模型定义
"""
from datetime import datetime
from sqlalchemy import Column, String, Integer, DateTime, Text, ForeignKey, Float, Boolean
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()


class UserDB(Base):
    """树洞用户"""
    __tablename__ = "simple_user"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(20), unique=True, nullable=False)
    name = Column(String(30), nullable=False)


class ChatSessionDB(Base):
    """聊天会话"""
    __tablename__ = "chat_session"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("simple_user.id"), nullable=False)
    session_name = Column(String(100), default="新树洞倾诉")
    summary = Column(Text, nullable=True)  # 对话记忆摘要（每5轮自动生成）
    summary_version = Column(Integer, default=0)  # 摘要版本，用于追踪更新
    create_time = Column(DateTime, default=datetime.now)
    user = relationship("UserDB")


class ChatRecordDB(Base):
    """聊天记录"""
    __tablename__ = "chat_record"
    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey("chat_session.id"), nullable=False)
    role = Column(String(20))
    encrypt_content = Column(Text)
    emotion_tag = Column(String(50), nullable=True)
    create_time = Column(DateTime, default=datetime.now)
    session = relationship("ChatSessionDB")


class RelaxSourceDB(Base):
    """减压素材"""
    __tablename__ = "relax_source"
    id = Column(Integer, primary_key=True, index=True)
    source_type = Column(String(30))
    title = Column(String(100))
    content = Column(Text)
    sort = Column(Integer, default=0)


class PhotoSearchHistory(Base):
    """拍照搜题历史记录"""
    __tablename__ = "photo_search_history"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("simple_user.id"), nullable=False)
    subject_hint = Column(String(30))
    image_base64 = Column(Text)  # 存储经压缩后的缩略图 base64
    answer_text = Column(Text)
    create_time = Column(DateTime, default=datetime.now)


class WrongQuestion(Base):
    """错题本"""
    __tablename__ = "wrong_questions"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False, index=True)
    subject = Column(String(50), nullable=False)
    question_text = Column(Text, nullable=False)
    answer_text = Column(Text, nullable=False)
    user_answer = Column(Text, nullable=True)
    analysis = Column(Text, nullable=True)
    tags = Column(String(200), nullable=True)  # 逗号分隔
    created_at = Column(DateTime, default=datetime.utcnow)
    reviewed_count = Column(Integer, default=0)
    last_reviewed_at = Column(DateTime, nullable=True)


class MoodRecord(Base):
    """情绪记录表"""
    __tablename__ = "mood_records"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False, index=True)
    mood_emoji = Column(String(10), nullable=False)  # 😊😢😰等
    mood_text = Column(String(50), nullable=False)  # 开心/难过/焦虑等
    note = Column(String(500), nullable=True)  # 一句话心情
    score = Column(Integer, nullable=False)  # 1-10分
    created_at = Column(DateTime, default=datetime.utcnow)


class CrisisAlertDB(Base):
    """危机预警表（敏感词检测触发，不保存聊天原文，保护隐私）"""
    __tablename__ = "crisis_alert"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False)  # 学生ID（simple_user.id）
    alert_level = Column(String(20), nullable=False)  # high / moderate
    alert_type = Column(String(50), nullable=False)  # 自杀倾向 / 自伤倾向 / 极端消极
    alert_summary = Column(String(200), nullable=False)  # 隐私摘要，不含原文
    is_read = Column(Integer, default=0)  # 0=未读 1=已读
    status = Column(String(20), default="pending")  # pending, contacting, talked, referral, closed
    handled_by = Column(Integer, nullable=True)  # 处理人（辅导员ID）
    handled_at = Column(DateTime, nullable=True)
    notes = Column(Text, nullable=True)  # 处理备注
    follow_up_at = Column(DateTime, nullable=True)  # 下次跟进时间
    create_time = Column(DateTime, default=datetime.now)


class InterestKB(Base):
    """兴趣爱好推荐知识库"""
    __tablename__ = "interest_kb"
    id = Column(Integer, primary_key=True, index=True)
    category = Column(String(30), index=True)
    subcategory = Column(String(50))
    title = Column(String(200))
    tags = Column(Text)
    summary = Column(Text)
    why_recommend = Column(Text)
    rating = Column(Float, default=0.0)
    mood_tags = Column(Text)
    update_time = Column(DateTime, default=datetime.now)


class EmotionDiaryDB(Base):
    """情绪日记表（书写疗法）"""
    __tablename__ = "emotion_diary"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False, index=True)

    # 日记内容
    content = Column(Text, nullable=False)  # 日记正文
    word_count = Column(Integer, default=0)  # 字数统计

    # 情绪标注
    mood_emoji = Column(String(10), nullable=True)  # 😢😐😊😄
    mood_intensity = Column(Integer, default=5)  # 1-10 情绪强度
    tags = Column(String(100), nullable=True)  # 标签，逗号分隔：学业,人际,家庭

    # AI分析结果
    ai_insight = Column(Text, nullable=True)  # AI生成的洞察
    ai_emotions_detected = Column(String(200), nullable=True)  # "焦虑70%,疲惫30%"
    ai_thought_patterns = Column(Text, nullable=True)  # 发现的思维模式
    ai_suggestions = Column(Text, nullable=True)  # 建议
    ai_strengths = Column(Text, nullable=True)  # 积极表现/优势
    ai_tomorrow_prompt = Column(String(200), nullable=True)  # 明日写作提示

    # 时间戳
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # 元数据
    is_analyzed = Column(Integer, default=0)  # 0=未分析 1=已分析
    analysis_time = Column(DateTime, nullable=True)  # 分析完成时间


class InterestKBEmbedding(Base):
    """兴趣爱好知识库向量嵌入"""
    __tablename__ = "interest_kb_embedding"
    id = Column(Integer, primary_key=True, index=True)
    interest_id = Column(Integer, ForeignKey("interest_kb.id"), unique=True, index=True)
    embedding = Column(Text)
    create_time = Column(DateTime, default=datetime.now)


class UserInterestPreference(Base):
    """用户兴趣偏好"""
    __tablename__ = "user_interest_pref"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, unique=True, index=True)
    liked_categories = Column(Text, default="[]")
    liked_tags = Column(Text, default="[]")
    disliked_titles = Column(Text, default="[]")
    preference_summary = Column(Text, default="")
    update_time = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class FriendChatRecordDB(Base):
    """日常陪伴聊天记录"""
    __tablename__ = "friend_chat_record"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False)
    role = Column(String(20))
    content = Column(Text)
    recommendations = Column(Text, default="")
    create_time = Column(DateTime, default=datetime.now)


class ChatFeedbackDB(Base):
    """聊天反馈表"""
    __tablename__ = "chat_feedback"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False, index=True)
    session_id = Column(Integer, nullable=True, index=True)
    message_id = Column(Integer, nullable=True)  # 对应的ChatRecordDB.id
    rating = Column(String(20), nullable=False)  # helpful / neutral / not_helpful
    category = Column(String(50), nullable=True)  # wrong_response / technical_bug / safety_concern / feature_request / other
    comment = Column(String(500), nullable=True)
    created_at = Column(DateTime, default=datetime.now)
