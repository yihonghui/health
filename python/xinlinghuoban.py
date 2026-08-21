# -*- coding: utf-8 -*-
"""
心灵伙伴 - 向后兼容包装器
实际实现已拆分至 xinlinghuoban/ 包目录下的模块：
  - models.py: 数据库模型
  - utils.py: 工具函数
  - kb.py: 知识库相关
  - tts_service.py: TTS 语音合成
  - routes.py: API 路由
  - __init__.py: 组装并导出 app

本文件保留用于向后兼容，所有功能均从包中导入。
"""

# 从包中导入所有内容以保持向后兼容
from xinlinghuoban import (
    app,
    # 工具函数
    aes_encrypt, aes_decrypt, check_crisis_risk, create_crisis_alert,
    llm_emotion_classify, ai_counselor_reply, ai_friend_reply,
    get_personality_context, SYSTEM_PROMPT, FRIEND_SYSTEM_PROMPT,
    # 知识库函数
    needs_kb_reference, retrieve_kb_rag_for_chat, build_kb_prompt_with_refs,
    get_psychology_kb_context,
    # TTS 函数
    clean_tts_text,
    # 数据库模型
    UserDB, ChatSessionDB, ChatRecordDB, RelaxSourceDB,
    PhotoSearchHistory, WrongQuestion, MoodRecord, CrisisAlertDB,
    InterestKB, InterestKBEmbedding, UserInterestPreference, FriendChatRecordDB,
)

# 导出所有公开接口
__all__ = [
    "app",
    "aes_encrypt", "aes_decrypt", "check_crisis_risk", "create_crisis_alert",
    "llm_emotion_classify", "ai_counselor_reply", "ai_friend_reply",
    "get_personality_context", "SYSTEM_PROMPT", "FRIEND_SYSTEM_PROMPT",
    "needs_kb_reference", "retrieve_kb_rag_for_chat", "build_kb_prompt_with_refs",
    "get_psychology_kb_context",
    "clean_tts_text",
    "UserDB", "ChatSessionDB", "ChatRecordDB", "RelaxSourceDB",
    "PhotoSearchHistory", "WrongQuestion", "MoodRecord", "CrisisAlertDB",
    "InterestKB", "InterestKBEmbedding", "UserInterestPreference", "FriendChatRecordDB",
]

# 独立运行时启动服务
if __name__ == "__main__":
    import os
    import uvicorn
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8080"))
    uvicorn.run(app, host=host, port=port, workers=int(os.getenv("WORKERS", "1")))
