# -*- coding: utf-8 -*-
"""
心灵伙伴 - 模块化包入口
组装 FastAPI app 并导出关键函数以保持向后兼容
"""
import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from security import get_cors_origins
from ai_config import RateLimitMiddleware

from .routes import register_routes

# 创建 FastAPI app 实例
app = FastAPI(title="心灵伙伴-心理树洞后端")

# 挂载静态文件服务（ASMR 视频等）
# __file__ 在 xinlinghuoban/__init__.py，需要向上两级到 python/ 目录
VIDEOS_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "html", "videos")
os.makedirs(VIDEOS_DIR, exist_ok=True)
app.mount("/videos", StaticFiles(directory=VIDEOS_DIR), name="videos")

# 添加 CORS 中间件
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_cors_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-Requested-With"],
)

# AI/TTS/ASR 接口 IP 限流
app.add_middleware(RateLimitMiddleware)

# 注册所有路由
register_routes(app)

# 导出关键函数以保持向后兼容性
from .utils import (
    aes_encrypt, aes_decrypt, check_crisis_risk, create_crisis_alert,
    llm_emotion_classify, ai_counselor_reply, ai_friend_reply,
    get_personality_context, SYSTEM_PROMPT, FRIEND_SYSTEM_PROMPT,
    PROACTIVE_CARE_PROMPT, get_user_state_for_care, build_care_context
)

from .kb import (
    needs_kb_reference, retrieve_kb_rag_for_chat, build_kb_prompt_with_refs,
    get_psychology_kb_context
)

from .tts_service import (
    clean_tts_text, _synthesize_with_fallback, _audio_response
)

from .models import (
    UserDB, ChatSessionDB, ChatRecordDB, RelaxSourceDB,
    PhotoSearchHistory, WrongQuestion, MoodRecord, CrisisAlertDB,
    InterestKB, InterestKBEmbedding, UserInterestPreference, FriendChatRecordDB,
    ChatFeedbackDB
)

__all__ = [
    "app",
    "aes_encrypt", "aes_decrypt", "check_crisis_risk", "create_crisis_alert",
    "llm_emotion_classify", "ai_counselor_reply", "ai_friend_reply",
    "get_personality_context", "SYSTEM_PROMPT", "FRIEND_SYSTEM_PROMPT",
    "PROACTIVE_CARE_PROMPT", "get_user_state_for_care", "build_care_context",
    "needs_kb_reference", "retrieve_kb_rag_for_chat", "build_kb_prompt_with_refs",
    "get_psychology_kb_context",
    "clean_tts_text", "_synthesize_with_fallback", "_audio_response",
    "UserDB", "ChatSessionDB", "ChatRecordDB", "RelaxSourceDB",
    "PhotoSearchHistory", "WrongQuestion", "MoodRecord", "CrisisAlertDB",
    "InterestKB", "InterestKBEmbedding", "UserInterestPreference", "FriendChatRecordDB",
    "ChatFeedbackDB"
]
