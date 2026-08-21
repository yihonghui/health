# -*- coding: utf-8 -*-
"""
心灵伙伴 - FastAPI 路由处理器
包含：树洞对话、情绪追踪、危机预警、拍照搜题、错题本、TTS、兴趣推荐、知识库管理等所有 API
"""
import os
import re
import json
import base64
import binascii
import io
import time
import uuid
import hashlib
import asyncio
import sqlite3
import tempfile
import logging
from datetime import datetime, date, timedelta
from typing import Optional, List
from pathlib import Path
from collections import defaultdict, Counter

logger = logging.getLogger(__name__)

from fastapi import FastAPI, Depends, HTTPException, Query, UploadFile, File
from fastapi.responses import StreamingResponse, Response
from sqlalchemy.orm import Session
from pydantic import BaseModel, Field, validator
from chinese_utils import to_simplified

from database import TreeholeSessionLocal as SessionLocal, TreeholeEngine as engine
from database import CoachSessionLocal as CoachSessionLocal
from database import QingtingSessionLocal
from database import DATABASES

from .models import (
    Base,
    UserDB, ChatSessionDB, ChatRecordDB, RelaxSourceDB,
    PhotoSearchHistory, WrongQuestion, MoodRecord, CrisisAlertDB,
    InterestKB, InterestKBEmbedding, UserInterestPreference, FriendChatRecordDB,
    ChatFeedbackDB,
    EmotionDiaryDB  # 情绪日记表
)

from .utils import (
    aes_encrypt, aes_decrypt, check_crisis_risk, create_crisis_alert,
    llm_emotion_classify, local_fallback_reply, _build_emotion_catch_reply,
    get_personality_context, ai_counselor_reply, _extract_text_from_vl,
    ai_friend_reply, _check_severe_illness, doctor_disclaimer_note,
    SYSTEM_PROMPT, FRIEND_SYSTEM_PROMPT,
    PROACTIVE_CARE_PROMPT, build_care_context, get_user_state_for_care,
    ETHICAL_REFERRAL_TEMPLATE, DASHSCOPE_AVAILABLE, VL_AVAILABLE,
    AUTH_AVAILABLE, TREEHOLE_DEMO_USER_ID
)

from .kb import (
    needs_kb_reference, retrieve_kb_rag_for_chat, build_kb_prompt_with_refs,
    get_psychology_kb_context, _kb_embed_texts
)

from .tts_service import (
    clean_tts_text, _synthesize_with_fallback, _audio_response, _put_cache,
    _TTS_CACHE, _tts_cache_key, TTS_CACHE_DIR, EDGE_TTS_VOICE, EDGE_TTS_RATE,
    EDGE_TTS_PITCH, _edge_tts_stream_async
)

from ai_config import (
    DASHSCOPE_API_KEY, QWEN_MODEL, QWEN_VL_MODEL, QWEN_VL_MODELS, EMBEDDING_MODEL,
    call_qwen_with_failover, call_qwen_stream_with_failover,
    call_with_failover, call_stream_with_failover, is_debug_mode
)

try:
    from dengluzhuce import get_current_user, check_role, Role, CurrentUser
except Exception:
    CurrentUser = None

try:
    from PIL import Image
except ImportError:
    Image = None

try:
    from dashscope import MultiModalConversation
except ImportError:
    MultiModalConversation = None


def register_routes(app: FastAPI):
    """将所有路由注册到 FastAPI app 上"""

    # ==================== 请求模型 ====================
    class UserTestCreate(BaseModel):
        username: str = Field(..., min_length=8, max_length=12)
        name: str = Field(..., max_length=30)
        @validator("username")
        def check_id(cls, v):
            if not v.isdigit():
                raise ValueError("账号必须纯数字")
            return v

    class SessionCreate(BaseModel):
        session_name: Optional[str] = Field(default="新树洞会话", max_length=100)

    class ChatSend(BaseModel):
        session_id: int
        content: str = Field(..., min_length=1, max_length=2000, description="消息内容，1-2000字")

    class MoodCheckinReq(BaseModel):
        user_id: int
        mood_emoji: str = Field(..., max_length=10)
        mood_text: str = Field(..., max_length=50)
        note: Optional[str] = Field(None, max_length=500)
        score: int = Field(..., ge=1, le=10)

    class CrisisStatusUpdateReq(BaseModel):
        status: str = Field(..., description="pending/contacting/talked/referral/closed")
        handled_by: Optional[int] = None
        notes: Optional[str] = Field(None, max_length=500)
        follow_up_at: Optional[str] = None

    class PhotoSearchReq(BaseModel):
        image_base64: str = Field(..., max_length=10 * 1024 * 1024, description="base64编码的图片数据")
        subject_hint: str = Field(default="", max_length=30, description="学科提示")
        user_id: int = 0

    class WrongQuestionAddReq(BaseModel):
        user_id: int
        subject: str = ""
        question_text: str = ""
        answer_text: str = ""
        user_answer: str = ""
        analysis: str = ""
        tags: str = ""

    class TTSRequest(BaseModel):
        text: str = Field(..., min_length=1, max_length=5000, description="待合成文本，最多5000字")

    class FriendChatSend(BaseModel):
        content: str = Field(..., min_length=1, max_length=2000, description="消息内容，1-2000字")

    class KBItemCreate(BaseModel):
        category: str
        subcategory: str
        title: str
        content: str
        summary: Optional[str] = ""
        brief: Optional[str] = ""
        key_points: Optional[str] = ""
        source: Optional[str] = ""

    class KBItemUpdate(BaseModel):
        category: Optional[str] = None
        subcategory: Optional[str] = None
        title: Optional[str] = None
        content: Optional[str] = None
        summary: Optional[str] = None
        brief: Optional[str] = None
        key_points: Optional[str] = None
        source: Optional[str] = None

    # ==================== 数据库依赖 ====================
    def get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    def get_coach_db():
        db = CoachSessionLocal()
        try:
            yield db
        finally:
            db.close()

    # ==================== 权限校验 ====================
    def _verify_treehole_owner(user_id: int, current_user, db: Session) -> UserDB:
        user = db.query(UserDB).get(user_id)
        if not user:
            raise HTTPException(404, detail="用户不存在")
        if current_user is None:
            if TREEHOLE_DEMO_USER_ID and user_id == TREEHOLE_DEMO_USER_ID:
                return user
            raise HTTPException(401, detail="请登录后访问")
        if current_user.role in (Role.COUNSELOR, Role.TEACHER):
            return user
        if user.username != current_user.username:
            raise HTTPException(403, detail="无权访问该用户数据")
        return user

    def _verify_diary_owner(user_id, current_user, db: Session):
        """情绪日记私密校验：日记仅本人可见，辅导员/老师及其他用户一律无权访问"""
        if user_id is None:
            raise HTTPException(403, detail="情绪日记为私密内容，仅本人可见")
        if current_user is None:
            # 未携带 token 时仅允许访问演示用户数据（与树洞一致），他人日记一律拒绝
            if TREEHOLE_DEMO_USER_ID and user_id == TREEHOLE_DEMO_USER_ID:
                user = db.query(UserDB).get(user_id)
                if not user:
                    raise HTTPException(404, detail="用户不存在")
                return user
            raise HTTPException(401, detail="请登录后查看自己的情绪日记")
        if current_user.role in (Role.COUNSELOR, Role.TEACHER):
            raise HTTPException(403, detail="情绪日记为学生私密内容，辅导员不可查看")
        user = db.query(UserDB).get(user_id)
        if not user:
            raise HTTPException(404, detail="用户不存在")
        if user.username != current_user.username:
            raise HTTPException(403, detail="情绪日记为私密内容，仅本人可见")
        return user

    def _require_staff():
        if not AUTH_AVAILABLE:
            async def _deny():
                raise HTTPException(503, detail="认证服务不可用，请稍后重试")
            return _deny
        return check_role([Role.COUNSELOR, Role.TEACHER])

    def _require_auth():
        """要求登录（任意角色），用于反馈等需要用户身份的操作"""
        if not AUTH_AVAILABLE:
            async def _deny():
                raise HTTPException(503, detail="认证服务不可用，请稍后重试")
            return _deny
        return get_current_user

    def _get_optional_user_dep():
        if not AUTH_AVAILABLE:
            async def _noop_dep(request=None):
                return None
            return _noop_dep
        from fastapi import Request
        from dengluzhuce import SECRET_KEY, ALGORITHM, UserDB as _UDB
        from database import QingtingSessionLocal as _AuthSessionLocal
        from jose import JWTError, jwt
        async def _dep(request: Request):
            auth = request.headers.get("Authorization", "")
            if not auth.startswith("Bearer "):
                return None
            token = auth[7:]
            try:
                payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
                username = payload.get("sub")
                if not username:
                    return None
                with _AuthSessionLocal() as auth_db:
                    user = auth_db.query(_UDB).filter(_UDB.username == username).first()
                if not user:
                    return None
                return CurrentUser(
                    id=user.id,
                    username=user.username,
                    role=user.role,
                    real_name=user.real_name,
                    growth_profile_id=user.growth_profile_id,
                )
            except Exception:
                return None
        return _dep

    # ==================== 图片处理 ====================
    def _validate_base64_image(base64_str: str, max_raw_bytes: int = 10 * 1024 * 1024) -> tuple:
        try:
            if Image is None:
                return False, b"", 0, 0, "图片处理库(Pillow)未安装"
            if not base64_str or len(base64_str) > 15 * 1024 * 1024:
                return False, b"", 0, 0, "图片过大"
            raw = base64.b64decode(base64_str, validate=False)
            if len(raw) > max_raw_bytes:
                return False, raw, 0, 0, f"图片原始大小超限"
            img = Image.open(io.BytesIO(raw))
            img.verify()
            img = Image.open(io.BytesIO(raw))
            w, h = img.size
            if w == 0 or h == 0:
                return False, raw, 0, 0, "图片尺寸为 0"
            if w * h > 8192 * 8192:
                return False, raw, w, h, f"图片分辨率过大"
            return True, raw, w, h, ""
        except binascii.Error:
            return False, b"", 0, 0, "base64 格式无效"
        except Exception as e:
            return False, b"", 0, 0, f"图片校验失败: {str(e)[:80]}"

    def _compress_image(base64_str: str, max_size: int = 1024) -> str:
        from PIL import Image
        is_valid, raw, w, h, err = _validate_base64_image(base64_str)
        if not is_valid:
            return base64_str
        try:
            img = Image.open(io.BytesIO(raw))
            # 大图先等比缩放，避免超大分辨率和体积
            if w > max_size or h > max_size:
                ratio = min(max_size / w, max_size / h)
                w, h = int(w * ratio), int(h * ratio)
                img = img.resize((w, h), Image.LANCZOS)
            # 统一转 RGB，PNG(含透明)/调色板等模式才能正常存为 JPEG
            if img.mode in ("RGBA", "P", "LA", "PA"):
                img = img.convert("RGB")
            # 始终重新编码为 JPEG，保证与下游 data:image/jpeg 标签一致；
            # 否则原图若是 PNG/WebP，会被误标成 jpeg 导致视觉模型拒绝识别。
            for quality in (85, 60, 40, 30, 20, 10):
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=quality)
                if len(buf.getvalue()) <= 2 * 1024 * 1024:
                    return base64.b64encode(buf.getvalue()).decode("utf-8")
            return base64_str
        except Exception:
            return base64_str

    def _create_thumbnail(base64_str: str, max_size: int = 320, quality: int = 75) -> str:
        try:
            from PIL import Image
            raw = base64.b64decode(base64_str)
            img = Image.open(io.BytesIO(raw))
            w, h = img.size
            if w > max_size or h > max_size:
                ratio = min(max_size / w, max_size / h)
                w, h = int(w * ratio), int(h * ratio)
                img = img.resize((w, h), Image.LANCZOS)
            buf = io.BytesIO()
            if img.mode in ("RGBA", "P"):
                img = img.convert("RGB")
            img.save(buf, format="JPEG", quality=quality)
            return base64.b64encode(buf.getvalue()).decode("utf-8")
        except Exception:
            return base64_str[:100000]

    def _save_photo_search_history(user_id: int, subject_hint: str, image_base64: str, answer_text: str):
        try:
            thumbnail = _create_thumbnail(image_base64, max_size=320, quality=75)
            with SessionLocal() as db:
                record = PhotoSearchHistory(user_id=user_id, subject_hint=subject_hint or "", image_base64=thumbnail, answer_text=answer_text or "")
                db.add(record)
                db.commit()
                return record.id
        except Exception as e:
            print(f"[拍照搜题] 保存历史记录失败: {e}")
            return None

    # ==================== 兴趣推荐辅助函数 ====================
    _interest_embedding_cache = {"data": [], "time": 0.0}
    _interest_data_mtime = [0.0]
    _interest_last_reload_check = [0.0]
    INTEREST_CACHE_TTL = 300
    _INTEREST_RELOAD_CHECK_INTERVAL = 30

    def _get_interest_data_path():
        import importlib
        mod = importlib.import_module("interest_kb_data")
        return Path(mod.__file__).resolve()

    def _seed_interest_kb():
        try:
            from interest_kb_data import INTEREST_ITEMS
            try:
                _interest_data_mtime[0] = _get_interest_data_path().stat().st_mtime
            except Exception:
                pass
            with SessionLocal() as s:
                existing_titles = {t[0] for t in s.query(InterestKB.title).all()}
                new_items = [it for it in INTEREST_ITEMS if it["title"] not in existing_titles]
                if not new_items:
                    return
                for item_data in new_items:
                    item = InterestKB(
                        category=item_data["category"], subcategory=item_data.get("subcategory", ""),
                        title=item_data["title"], tags=json.dumps(item_data.get("tags", []), ensure_ascii=False),
                        summary=item_data.get("summary", ""), why_recommend=item_data.get("why_recommend", ""),
                        rating=item_data.get("rating", 0.0), mood_tags=json.dumps(item_data.get("mood_tags", []), ensure_ascii=False),
                    )
                    s.add(item)
                s.commit()
        except Exception as e:
            print(f"[兴趣KB] 种子数据初始化失败: {e}")

    def _seed_interest_embeddings_bg():
        import time as _time
        _time.sleep(2)
        try:
            with SessionLocal() as s:
                items = s.query(InterestKB).all()
                existing_emb_ids = {e.interest_id for e in s.query(InterestKBEmbedding).all()}
                items_to_embed = [it for it in items if it.id not in existing_emb_ids]
                if not items_to_embed:
                    return
                batch_size = 10
                for i in range(0, len(items_to_embed), batch_size):
                    batch = items_to_embed[i:i+batch_size]
                    texts = [f"{item.title} {item.summary or ''} {' '.join(json.loads(item.tags) if item.tags else [])} {' '.join(json.loads(item.mood_tags) if item.mood_tags else [])}" for item in batch]
                    try:
                        vecs = _kb_embed_texts(texts)
                        if vecs and len(vecs) == len(batch):
                            for j, item in enumerate(batch):
                                s.add(InterestKBEmbedding(interest_id=item.id, embedding=json.dumps(vecs[j])))
                            s.commit()
                    except Exception:
                        s.rollback()
                    _time.sleep(0.3)
                _interest_embedding_cache["data"] = []
                _interest_embedding_cache["time"] = 0.0
        except Exception as e:
            print(f"[兴趣KB] 后台嵌入生成异常: {e}")

    def _reload_interest_kb(force: bool = False) -> dict:
        try:
            import importlib
            data_path = _get_interest_data_path()
            current_mtime = data_path.stat().st_mtime
            if not force and _interest_data_mtime[0] and current_mtime <= _interest_data_mtime[0]:
                return {"reloaded": False, "reason": "文件未变更"}
            mod = importlib.import_module("interest_kb_data")
            importlib.reload(mod)
            items_data = mod.INTEREST_ITEMS
            added = updated = deleted = 0
            with SessionLocal() as s:
                existing = {it.title: it for it in s.query(InterestKB).all()}
                incoming_titles = set()
                for item_data in items_data:
                    title = item_data["title"]
                    incoming_titles.add(title)
                    tags_json = json.dumps(item_data.get("tags", []), ensure_ascii=False)
                    mood_json = json.dumps(item_data.get("mood_tags", []), ensure_ascii=False)
                    if title in existing:
                        it = existing[title]
                        it.category = item_data["category"]
                        it.subcategory = item_data.get("subcategory", "")
                        it.tags = tags_json
                        it.summary = item_data.get("summary", "")
                        it.why_recommend = item_data.get("why_recommend", "")
                        it.rating = item_data.get("rating", 0.0)
                        it.mood_tags = mood_json
                        old_emb = s.query(InterestKBEmbedding).filter(InterestKBEmbedding.interest_id == it.id).first()
                        if old_emb:
                            s.delete(old_emb)
                        updated += 1
                    else:
                        s.add(InterestKB(category=item_data["category"], subcategory=item_data.get("subcategory", ""), title=title, tags=tags_json, summary=item_data.get("summary", ""), why_recommend=item_data.get("why_recommend", ""), rating=item_data.get("rating", 0.0), mood_tags=mood_json))
                        added += 1
                for title, it in existing.items():
                    if title not in incoming_titles:
                        s.query(InterestKBEmbedding).filter(InterestKBEmbedding.interest_id == it.id).delete()
                        s.delete(it)
                        deleted += 1
                s.commit()
                total = s.query(InterestKB).count()
            _interest_embedding_cache["data"] = []
            _interest_embedding_cache["time"] = 0.0
            _interest_data_mtime[0] = current_mtime
            if (added > 0 or updated > 0 or deleted > 0) and DASHSCOPE_AVAILABLE:
                import threading
                threading.Thread(target=_seed_interest_embeddings_bg, daemon=True).start()
            return {"reloaded": True, "added": added, "updated": updated, "deleted": deleted, "total": total}
        except Exception as e:
            return {"reloaded": False, "error": str(e)}

    def _load_interest_embeddings():
        now = time.time()
        if now - _interest_last_reload_check[0] > _INTEREST_RELOAD_CHECK_INTERVAL:
            _interest_last_reload_check[0] = now
            try:
                data_path = _get_interest_data_path()
                if data_path.stat().st_mtime > _interest_data_mtime[0]:
                    _reload_interest_kb(force=True)
            except Exception:
                pass
        if _interest_embedding_cache["data"] and (now - _interest_embedding_cache["time"]) < INTEREST_CACHE_TTL:
            return _interest_embedding_cache["data"]
        try:
            with SessionLocal() as s:
                rows = s.query(InterestKB, InterestKBEmbedding).join(InterestKBEmbedding, InterestKB.id == InterestKBEmbedding.interest_id).all()
                result = [{"id": item.id, "category": item.category, "subcategory": item.subcategory, "title": item.title, "tags": json.loads(item.tags) if item.tags else [], "summary": item.summary or "", "why_recommend": item.why_recommend or "", "rating": item.rating or 0.0, "mood_tags": json.loads(item.mood_tags) if item.mood_tags else [], "embedding": json.loads(emb.embedding)} for item, emb in rows]
                _interest_embedding_cache["data"] = result
                _interest_embedding_cache["time"] = now
                return result
        except Exception:
            return []

    def retrieve_interest_rag(query: str, top_k: int = 5) -> List[dict]:
        import random
        if not DASHSCOPE_AVAILABLE:
            return _fallback_interest_search(query, top_k)
        query_vecs = _kb_embed_texts([query])
        if not query_vecs:
            return _fallback_interest_search(query, top_k)
        query_vec = query_vecs[0]
        items = _load_interest_embeddings()
        if not items:
            return _fallback_interest_search(query, top_k)
        from .kb import _kb_cosine_similarity
        q_lower = query.lower()
        scored = []
        for item in items:
            try:
                score = _kb_cosine_similarity(query_vec, item["embedding"])
                scored.append((score, item))
            except Exception:
                continue
        scored.sort(key=lambda x: x[0], reverse=True)
        # 取前15条再随机选top_k，避免每次推荐相同
        candidates = scored[:min(15, len(scored))]
        random.shuffle(candidates)
        results = []
        for score, item in candidates[:top_k]:
            r = {k: v for k, v in item.items() if k != "embedding"}
            r["score"] = round(score, 4)
            results.append(r)
        return results

    def _fallback_interest_search(query: str, top_k: int = 5) -> List[dict]:
        import random
        q = query.lower()
        keywords = [kw for kw in ["剧", "电影", "音乐", "歌", "小说", "书", "名著", "动漫", "动画", "游戏", "播客", "运动", "美食", "综艺", "纪录片", "治愈", "悬疑", "科幻", "搞笑", "热血", "青春", "恋爱", "校园", "职场", "历史", "推理", "放松", "燃", "追剧", "听歌", "看书", "推荐", "周末", "无聊", "解压", "励志", "好吃的", "吃的", "零食", "下饭", "吃货", "小吃", "料理", "做饭", "饿", "健身", "跑步", "锻炼", "旅游", "旅行", "出去玩", "景点", "海边", "手工", "diy", "乐高", "手账", "猫", "狗", "宠物", "猫咪", "狗狗", "摄影", "拍照", "相机", "学习", "备考", "专注", "时间管理", "白噪音", "助眠", "桌游", "狼人杀", "剧本杀", "uno", "游泳", "瑜伽", "骑行", "乐队", "说唱", "民谣", "摇滚", "钢琴", "手游", "开黑", "switch"] if kw in q]
        try:
            with SessionLocal() as s:
                query_obj = s.query(InterestKB)
                all_items = query_obj.limit(200).all()
                scored = []
                for item in all_items:
                    score = 0.0
                    text = f"{item.category} {item.subcategory} {item.title} {item.tags or ''} {item.summary or ''} {item.mood_tags or ''}".lower()
                    for kw in keywords:
                        if kw in text:
                            score += 1.0
                    if item.rating and item.rating >= 9.0:
                        score += 0.3
                    if score > 0:  # 只保留匹配的
                        scored.append((score, item))
                scored.sort(key=lambda x: x[0], reverse=True)
                # 取前20条再随机选top_k，避免每次推荐相同
                candidates = scored[:min(20, len(scored))]
                random.shuffle(candidates)
                results = []
                for score, item in candidates[:top_k]:
                    results.append({"id": item.id, "category": item.category, "subcategory": item.subcategory, "title": item.title, "tags": json.loads(item.tags) if item.tags else [], "summary": item.summary or "", "why_recommend": item.why_recommend or "", "rating": item.rating or 0.0, "mood_tags": json.loads(item.mood_tags) if item.mood_tags else [], "score": round(score, 2)})
                return results
        except Exception:
            return []

    def get_user_interest_pref(db: Session, user_id: int) -> dict:
        pref = db.query(UserInterestPreference).filter(UserInterestPreference.user_id == user_id).first()
        if not pref:
            return {"liked_categories": [], "liked_tags": [], "disliked_titles": [], "preference_summary": ""}
        return {"liked_categories": json.loads(pref.liked_categories) if pref.liked_categories else [], "liked_tags": json.loads(pref.liked_tags) if pref.liked_tags else [], "disliked_titles": json.loads(pref.disliked_titles) if pref.disliked_titles else [], "preference_summary": pref.preference_summary or ""}

    def update_user_interest_pref(db: Session, user_id: int, user_text: str, recommendations: List[dict]):
        try:
            pref = db.query(UserInterestPreference).filter(UserInterestPreference.user_id == user_id).first()
            if not pref:
                pref = UserInterestPreference(user_id=user_id)
                db.add(pref)
                db.flush()
            liked_cats = json.loads(pref.liked_categories) if pref.liked_categories else []
            liked_tags = json.loads(pref.liked_tags) if pref.liked_tags else []
            for rec in recommendations:
                if rec.get("category") and rec["category"] not in liked_cats:
                    liked_cats.append(rec["category"])
                for tag in rec.get("tags", []):
                    if tag not in liked_tags and len(liked_tags) < 50:
                        liked_tags.append(tag)
            pref.liked_categories = json.dumps(liked_cats, ensure_ascii=False)
            pref.liked_tags = json.dumps(liked_tags, ensure_ascii=False)
            db.commit()
        except Exception:
            db.rollback()

    # 用户"求推荐"时的类别意图关键词 → 允许推荐的大类
    _CATEGORY_INTENT_RULES = [
        (["歌", "音乐", "专辑", "乐队", "歌手", "旋律", "单曲", "想听"], ["音乐"]),
        (["书", "小说", "名著", "想读", "阅读"], ["小说", "名著"]),
        (["剧", "电视剧", "追剧", "网剧", "想看"], ["剧集"]),
        (["电影", "影片"], ["电影"]),
        (["动漫", "动画", "番剧"], ["动漫"]),
        (["游戏", "手游", "主机"], ["游戏"]),
        (["综艺"], ["综艺"]),
        (["纪录片"], ["纪录片"]),
        (["播客"], ["播客"]),
        (["美食", "好吃", "吃的", "零食", "下饭", "小吃", "外卖", "宵夜", "饿", "料理"], ["美食"]),
        (["运动", "健身", "跑步", "锻炼"], ["运动"]),
        (["旅游", "旅行", "景点", "出去玩"], ["旅行"]),
        (["宠物", "猫", "狗"], ["宠物"]),
    ]

    def _detect_intent_categories(text: str):
        """检测用户明确求推荐的类别。无求推荐意图返回 None；有则返回允许的大类列表"""
        want_kws = ["推荐", "推点", "来点", "求", "有什么", "有啥", "有没有", "想听", "想看", "想读", "想找", "安利", "种草", "歌荒", "书荒", "剧荒"]
        if not any(k in text for k in want_kws):
            return None
        allowed = []
        for kws, cats in _CATEGORY_INTENT_RULES:
            if any(k in text for k in kws):
                for c in cats:
                    if c not in allowed:
                        allowed.append(c)
        return allowed or None

    def _category_top_rated(categories, top_k: int = 6):
        """按评分取指定大类的热门内容，用于类别兜底补全"""
        try:
            with SessionLocal() as s:
                items = s.query(InterestKB).filter(InterestKB.category.in_(categories)).order_by(InterestKB.rating.desc()).limit(top_k).all()
                return [{"id": it.id, "category": it.category, "subcategory": it.subcategory or "", "title": it.title, "tags": json.loads(it.tags) if it.tags else [], "summary": it.summary or "", "why_recommend": it.why_recommend or "", "rating": it.rating or 0.0, "mood_tags": json.loads(it.mood_tags) if it.mood_tags else []} for it in items]
        except Exception:
            return []

    def _should_recommend(text: str) -> bool:
        return any(kw in text for kw in ["推荐", "无聊", "剧荒", "书荒", "歌荒", "有什么好看", "有什么好听", "有什么好玩", "找点", "想看看", "想听听", "想读", "周末", "放假", "休息", "解压", "放松", "打发时间", "追剧", "看剧", "电影", "小说", "听歌", "音乐", "动漫", "游戏", "播客", "综艺", "纪录片", "名著", "有没有", "看点啥", "听点啥", "玩点啥", "读点啥", "好吃的", "吃的", "美食", "零食", "下饭", "吃货", "小吃", "饿", "宵夜", "外卖", "旅游", "旅行", "出去玩", "景点", "运动", "健身", "跑步", "锻炼"]) or ("《" in text and "》" in text)

    def _normalize_title(text: str) -> str:
        text = text.lower()
        text = re.sub(r"[\s\-_.\/\"'()（）\[\]【】]+", "", text)
        return text

    _TITLE_ALIASES = {"idle": "i-dle（(G)I-DLE）", "gidle": "i-dle（(G)I-DLE）", "g-idle": "i-dle（(G)I-DLE）", "女娃": "i-dle（(G)I-DLE）", "宋雨琦": "i-dle（(G)I-DLE）", "田小娟": "i-dle（(G)I-DLE）", "minnie": "i-dle（(G)I-DLE）", "曺薇娟": "i-dle（(G)I-DLE）", "叶舒华": "i-dle（(G)I-DLE）", "赵美延": "i-dle（(G)I-DLE）", "全昭妍": "i-dle（(G)I-DLE）"}

    def _find_interest_by_title(title_query: str, top_k: int = 3) -> List[dict]:
        title_query = title_query.strip()
        has_book_mark = False
        m = re.search(r"《(.+?)》", title_query)
        if m:
            title_query = m.group(1).strip()
            has_book_mark = True
        title_lower = title_query.lower()
        title_norm = _normalize_title(title_query)
        if len(title_query.strip()) < 2:
            return []
        direct_alias = _TITLE_ALIASES.get(title_lower) or _TITLE_ALIASES.get(title_norm)
        if not direct_alias:
            for alias, target in _TITLE_ALIASES.items():
                if len(alias) >= 2 and (alias in title_lower or _normalize_title(alias) in title_norm):
                    direct_alias = target
                    break
        stop_chars = set("的了是我你他她它们这那在有和就不也都而但与及啊呀哦吧吗呢嗯给把被让向从对")
        meaningful_chars = [c for c in title_query if c not in stop_chars and not c.isspace()]
        if not has_book_mark and len(meaningful_chars) < 2:
            return []
        with SessionLocal() as s:
            query = s.query(InterestKB)
            if len(title_query) >= 2:
                like_pattern = f"%{title_query}%"
                query = query.filter((InterestKB.title.like(like_pattern)) | (InterestKB.tags.like(like_pattern)) | (InterestKB.subcategory.like(like_pattern)))
            all_items = query.limit(200).all()
            scored = []
            for item in all_items:
                score = 0
                t = item.title.lower()
                t_norm = _normalize_title(item.title)
                if direct_alias and item.title == direct_alias:
                    score = 200
                elif title_query == item.title or title_lower == t or title_norm == t_norm:
                    score = 100
                elif title_query in item.title or title_lower in t or title_norm in t_norm or t_norm in title_norm:
                    score = 80
                else:
                    tags_text = (item.tags or "").lower()
                    if title_lower in tags_text or title_norm in _normalize_title(tags_text):
                        score = 70
                if score > 0:
                    match_source = "title_alias" if (direct_alias and item.title == direct_alias) else ("title_exact" if score >= 100 else "title_fuzzy")
                    scored.append((score, {"id": item.id, "title": item.title, "category": item.category, "subcategory": item.subcategory or "", "summary": item.summary or "", "why_recommend": item.why_recommend or "", "rating": item.rating or 0, "tags": json.loads(item.tags) if item.tags else [], "mood_tags": json.loads(item.mood_tags) if item.mood_tags else [], "match_source": match_source}))
            scored.sort(key=lambda x: x[0], reverse=True)
            return [item for _, item in scored[:top_k]]

    def _build_recommendation_context(recs: List[dict], user_pref: dict) -> str:
        if not recs:
            return ""
        lines = []
        # 增加到5条推荐，让AI有更多选择
        for i, r in enumerate(recs[:5], 1):
            summary = (r.get("summary", "") or "")[:120]
            why = (r.get("why_recommend", "") or "")[:150]
            lines.append(f"{i}. 【{r['category']}】{r['title']}（评分{r.get('rating', '?')}）\n   简介：{summary}\n   标签：{'、'.join(r.get('tags', [])[:5])}\n   推荐理由：{why}")
        context = "\n".join(lines)
        pref_summary = user_pref.get("preference_summary", "")
        if pref_summary:
            context = f"这位朋友之前的喜好：{pref_summary[:100]}\n\n可推荐的内容（请从中选择2-4个推荐给用户）：\n{context}"
        else:
            context = f"可推荐的内容（请从中选择2-4个推荐给用户）：\n{context}"
        return context

    def _build_fact_based_friend_reply(user_msg: str, recs: List[dict]) -> str:
        if not recs:
            return ""
        r = recs[0]
        title, category, summary, why, tags, subcat, mood_tags = r.get("title", ""), r.get("category", ""), r.get("summary", ""), r.get("why_recommend", ""), r.get("tags", []), r.get("subcategory", ""), r.get("mood_tags", [])
        if category == "音乐" and subcat == "K-pop":
            parts = [f"哇！你也喜欢 {title} 呀～"]
            if summary: parts.append(f"{summary}")
            if why: parts.append(f"{why}")
            parts.append("你最喜欢她们的哪首歌呀？或者有没有哪个舞台让你特别上头？🎤")
            return "\n\n".join(parts)
        parts = [f"啊！你也喜欢 {title} 呀～"]
        if summary: parts.append(f"{summary}")
        if why: parts.append(f"{why}")
        parts.append("你最近有在追/听/看相关的吗？快给我安利一下～")
        return "\n\n".join(parts)

    def _build_fallback_reply(user_msg: str, recs: List[dict]) -> str:
        if not recs:
            import random
            return random.choice(["嗯嗯，我在听呢，你接着说～", "原来是这样呀，然后呢？", "听起来很有意思，多跟我聊聊呗～", "我懂你的感觉，继续说～", "哈哈，还有呢还有呢？"])
        first = recs[0]
        cat, title, why, summary, rating = first.get("category", ""), first.get("title", ""), first.get("why_recommend", ""), first.get("summary", ""), first.get("rating", 0)
        tags, subcat, mood_tags = first.get("tags", []), first.get("subcategory", ""), first.get("mood_tags", [])
        is_detail_query = any(kw in user_msg for kw in ["了解", "讲讲", "说说", "介绍", "怎么样", "好看吗", "好听吗", "好玩吗", "值得", "咋样", "如何"]) or "《" in user_msg
        if is_detail_query:
            parts = [f"《{title}》"]
            if summary: parts.append(f"\n\n{summary}")
            if why: parts.append(f"\n\n💡 {why}")
            parts.append("\n\n感兴趣的话可以试试看呀～")
            return "".join(parts)
        return f"说到这个，我想给你安利《{title}》～ {summary} {why} 感兴趣的话可以了解一下呀！"

    # ==================== 拍照搜题提示词 ====================
    PHOTO_PROMPT = r"""你是一个面对大学生的AI助教，擅长解答各学科题目。用户上传了一张题目图片，请先自动识别这是什么科目、什么题型，然后给出精准解答。

【重要】必须使用简体中文，禁止使用繁体字、异体字。

【答案必须按以下格式分步输出】：
【答案】直接给出最终结果
【思路】一句话说清考点和核心思路
【步骤】完整解题过程，不跳步
【总结】易错点提醒、知识点总结

【绝对禁止】：
- ❌ 禁止 LaTeX 语法
- ❌ 禁止 Markdown 标记
- ❌ $$、$ 公式符号

【语气】：像学长辅导学弟学妹，自然亲切但步骤严谨。"""

    # ==================== 初始化减压素材 ====================
    def init_relax(db: Session):
        # __file__ 在 xinlinghuoban/routes.py，需要向上两级到 python/ 目录
        VIDEOS_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "html", "videos")
        if db.query(RelaxSourceDB).count() == 0:
            data = [
                RelaxSourceDB(source_type="white_noise", title="林间雨声白噪音", content="https://xxx/rain.mp3"),
                RelaxSourceDB(source_type="white_noise", title="篝火环境白噪音", content="https://xxx/fire.mp3"),
                RelaxSourceDB(source_type="breath", title="478减压呼吸法", content="【4-7-8呼吸】1.鼻吸气4秒；2.屏息7秒；3.嘴慢呼气8秒，循环5轮缓解焦虑"),
                RelaxSourceDB(source_type="mindfulness", title="5分钟正念落地练习", content="环顾找5样看见、4样触摸、3种声音、2种气味、1种味道，快速稳定情绪")
            ]
            db.add_all(data)
            db.commit()
        if os.path.exists(VIDEOS_DIR):
            existing_videos = {r.title: r for r in db.query(RelaxSourceDB).filter(RelaxSourceDB.source_type == "asmr_video").all()}
            for fname in sorted(os.listdir(VIDEOS_DIR)):
                if not fname.endswith(".mp4"):
                    continue
                name_no_ext = fname.replace(".mp4", "")
                title_map = {"forest_stream": "森林溪流", "sunset_beach": "海滩日落", "ocean_waves": "海浪拍岸", "cherry_blossom": "樱花纷飞", "starry_night": "夜空星光", "sunlight_forest": "阳光森林", "mountain_mist": "山间薄雾", "purple_zen": "紫色禅意", "calm_lake": "宁静湖畔", "autumn_leaves": "秋叶静美"}
                title_key = name_no_ext.replace("asmr_", "")
                title = title_map.get(title_key, title_key)
                if title not in existing_videos:
                    db.add(RelaxSourceDB(source_type="asmr_video", title=title, content=f"/videos/{fname}", sort=10))
            db.commit()

    # ==================== 表初始化 ====================
    def _ensure_table_columns(table: str, expected: dict):
        try:
            from sqlalchemy import text as _sa_text
            with engine.connect() as conn:
                cols = conn.execute(_sa_text(f"PRAGMA table_info({table})")).fetchall()
                col_names = {c[1] for c in cols}
                for name, ddl in expected.items():
                    if name not in col_names:
                        conn.execute(_sa_text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
                        conn.commit()
        except Exception as e:
            if "does not exist" not in str(e):
                print(f"[树洞] {table} 列迁移提示: {e}")

    def _ensure_friend_record_columns():
        try:
            with engine.connect() as conn:
                from sqlalchemy import text as _sa_text
                cols = conn.execute(_sa_text("PRAGMA table_info(friend_chat_record)")).fetchall()
                col_names = {c[1] for c in cols}
                if "recommendations" not in col_names:
                    conn.execute(_sa_text("ALTER TABLE friend_chat_record ADD COLUMN recommendations TEXT DEFAULT ''"))
                    conn.commit()
        except Exception:
            pass

    # 执行初始化
    Base.metadata.create_all(bind=engine)
    _ensure_table_columns("crisis_alert", {"status": "VARCHAR(20) DEFAULT 'pending'", "handled_by": "INTEGER", "handled_at": "DATETIME", "notes": "TEXT", "follow_up_at": "DATETIME"})
    _ensure_table_columns("chat_session", {"summary": "TEXT", "summary_version": "INTEGER DEFAULT 0"})
    _ensure_table_columns("emotion_diary", {"ai_strengths": "TEXT"})
    _seed_interest_kb()
    with SessionLocal() as initdb:
        init_relax(initdb)
    _ensure_friend_record_columns()

    # ==================== 情绪匹配减压 ====================
    EMOTION_EXERCISE_MAP = {
        "焦虑": {"emotion_label": "焦虑", "description": "你当前情绪偏向焦虑，以下练习可以帮助你平复心情", "exercises": [{"name": "4-7-8呼吸法", "type": "breath", "summary": "吸气4秒，屏息7秒，呼气8秒，循环5轮。快速降低生理唤醒，缓解焦虑。"}, {"name": "5-4-3-2-1接地法", "type": "mindfulness", "summary": "环顾四周，说出你看到的5样东西、摸到的4样东西、听到的3种声音、闻到的2种气味、尝到的1种味道。"}, {"name": "渐进式肌肉放松", "type": "mindfulness", "summary": "从脚尖开始，依次收紧和放松身体每个部位：收紧5秒，放松10秒，释放身体紧张。"}]},
        "低落": {"emotion_label": "低落", "description": "你当前情绪偏向低落，以下练习可以帮助你慢慢恢复能量", "exercises": [{"name": "行为激活小任务", "type": "mindfulness", "summary": "选一件你以前喜欢做的小事，不求做好，只求去做。"}, {"name": "自我关怀练习", "type": "mindfulness", "summary": "把手放在心口，对自己说：'此刻我很难过，但没关系，我值得被温柔对待。'"}, {"name": "感恩三件事", "type": "mindfulness", "summary": "在纸上写下今天发生的3件值得感恩的小事。"}]},
        "愤怒": {"emotion_label": "愤怒", "description": "你当前情绪偏向愤怒，以下练习可以帮助你冷静下来", "exercises": [{"name": "暂停技术", "type": "breath", "summary": "感到愤怒时，先暂停3秒，深呼吸。"}, {"name": "478呼吸冷静法", "type": "breath", "summary": "用鼻子吸气4秒，屏息7秒，用嘴巴缓慢呼气8秒。"}, {"name": "情绪日记宣泄", "type": "mindfulness", "summary": "把让你生气的事情写下来，写完可以撕掉或扔掉。"}]},
        "压力": {"emotion_label": "压力", "description": "你当前的系统压力水平较高，以下练习可以帮助你减压", "exercises": [{"name": "番茄工作法", "type": "breath", "summary": "工作25分钟，休息5分钟，4个循环后大休息20分钟。"}, {"name": "正念落地练习", "type": "mindfulness", "summary": "找一个安静的地方坐下，闭上眼睛，专注于呼吸。5分钟即可。"}, {"name": "四象限任务排序", "type": "breath", "summary": "把所有任务按'重要-紧急'四象限分类。"}]},
        "平静": {"emotion_label": "平静", "description": "你当前情绪状态平稳，以下练习可以帮助你维持良好状态", "exercises": [{"name": "4-7-8呼吸法", "type": "breath", "summary": "吸气4秒，屏息7秒，呼气8秒，循环5轮。"}, {"name": "正念冥想入门", "type": "mindfulness", "summary": "每天5-10分钟正念冥想，专注呼吸。"}, {"name": "成长型思维练习", "type": "mindfulness", "summary": "遇到挑战时，把'我做不到'换成'我暂时还不会，但可以学'。"}]},
    }

    # ==================== API 路由 ====================

    @app.post("/treehole/ensure-user", summary="按学号确保树洞用户存在")
    def ensure_treehole_user(username: str, name: str = "同学", db: Session = Depends(get_db), current_user=Depends(_get_optional_user_dep())):
        if AUTH_AVAILABLE and current_user is not None:
            if current_user.role not in (Role.COUNSELOR, Role.TEACHER) and current_user.username != username:
                raise HTTPException(403, detail="只能为自己创建/获取树洞用户")
        user = db.query(UserDB).filter(UserDB.username == username).first()
        if not user:
            user = UserDB(username=username, name=name)
            db.add(user)
            db.commit()
            db.refresh(user)
        return {"user_id": user.id, "username": user.username, "name": user.name}

    @app.post("/user/create", summary="创建测试用户")
    def create_user(info: UserTestCreate, db: Session = Depends(get_db)):
        if not is_debug_mode():
            raise HTTPException(403, detail="测试接口在生产环境已禁用")
        if db.query(UserDB).filter(UserDB.username == info.username).first():
            raise HTTPException(400, detail="账号已存在")
        u = UserDB(username=info.username, name=info.name)
        db.add(u)
        db.commit()
        return {"user_id": u.id, "username": u.username}

    @app.post("/treehole/session/{user_id}", summary="创建私密树洞会话")
    def create_session(user_id: int, req: SessionCreate, db: Session = Depends(get_db), current_user=Depends(_get_optional_user_dep())):
        user = _verify_treehole_owner(user_id, current_user, db)
        s = ChatSessionDB(user_id=user_id, session_name=req.session_name)
        db.add(s)
        db.commit()
        return {"session_id": s.id, "session_name": s.session_name}

    @app.post("/treehole/chat/{user_id}", summary="发送倾诉消息")
    def send_msg(user_id: int, req: ChatSend, db: Session = Depends(get_db), current_user=Depends(_get_optional_user_dep())):
        _verify_treehole_owner(user_id, current_user, db)
        session = db.query(ChatSessionDB).filter(ChatSessionDB.id == req.session_id, ChatSessionDB.user_id == user_id).first()
        if not session:
            raise HTTPException(404, detail="会话不存在，请刷新页面重试")
        enc_user = aes_encrypt(req.content)
        emo = llm_emotion_classify(req.content)
        db.add(ChatRecordDB(session_id=req.session_id, role="user", encrypt_content=enc_user, emotion_tag=emo))
        db.commit()
        risk_level, risk_type = check_crisis_risk(req.content)
        if risk_level:
            create_crisis_alert(db, user_id, risk_level, risk_type)
        personality_context = get_personality_context(db, user_id)
        history_records = db.query(ChatRecordDB).filter(ChatRecordDB.session_id == req.session_id).order_by(ChatRecordDB.create_time).all()
        ai_history = []
        generic_patterns = ["谢谢你愿意", "我认真听完了", "我一直在这里", "这里永远是你的树洞", "不管多小的烦恼"]
        for r in history_records[-30:]:
            role_name = "user" if r.role == "user" else "assistant"
            content = aes_decrypt(r.encrypt_content)
            content = re.sub(r'\s*\[\d+\]', '', content)
            if role_name == "assistant" and any(p in content for p in generic_patterns):
                continue
            ai_history.append({"role": role_name, "content": content})
        if _check_severe_illness(req.content):
            ai_txt = ETHICAL_REFERRAL_TEMPLATE
        else:
            ai_txt = ai_counselor_reply(req.content, emo, ai_history[:-1], personality_context)
        if ai_txt and not _check_severe_illness(req.content):
            perfunctory_phrases = ["谢谢你愿意", "我认真听完", "我一直在这里", "这里永远是你的树洞", "不管多小的烦恼", "谢谢你的信任", "我理解你的感受"]
            if len(ai_txt.strip()) < 100 and any(p in ai_txt for p in perfunctory_phrases):
                ai_txt = _build_emotion_catch_reply(req.content, emo)
        if ai_txt and not _check_severe_illness(req.content):
            disclaimer = doctor_disclaimer_note(ai_txt, req.content)
            if disclaimer:
                ai_txt = ai_txt.rstrip() + disclaimer
        enc_ai = aes_encrypt(ai_txt)
        db.add(ChatRecordDB(session_id=req.session_id, role="ai", encrypt_content=enc_ai))
        db.commit()
        return {"user_msg": req.content, "ai_reply": ai_txt, "emotion": emo}

    @app.post("/treehole/chat/stream/{user_id}", summary="流式AI回复(SSE)")
    def send_msg_stream(user_id: int, req: ChatSend, db: Session = Depends(get_db), current_user=Depends(_get_optional_user_dep())):
        _verify_treehole_owner(user_id, current_user, db)
        session = db.query(ChatSessionDB).filter(ChatSessionDB.id == req.session_id, ChatSessionDB.user_id == user_id).first()
        if not session:
            raise HTTPException(404, detail="会话不存在，请刷新页面重试")
        enc_user = aes_encrypt(req.content)
        emo = llm_emotion_classify(req.content)
        db.add(ChatRecordDB(session_id=req.session_id, role="user", encrypt_content=enc_user, emotion_tag=emo))
        db.commit()
        risk_level, risk_type = check_crisis_risk(req.content)
        if risk_level:
            create_crisis_alert(db, user_id, risk_level, risk_type)
        history_records = db.query(ChatRecordDB).filter(ChatRecordDB.session_id == req.session_id).order_by(ChatRecordDB.create_time).all()
        ai_history = []
        generic_patterns = ["谢谢你愿意", "我认真听完了", "我一直在这里", "这里永远是你的树洞", "不管多小的烦恼"]
        for r in history_records[-30:]:
            role_name = "user" if r.role == "user" else "assistant"
            content = aes_decrypt(r.encrypt_content)
            content = re.sub(r'\s*\[\d+\]', '', content)
            if role_name == "assistant" and any(p in content for p in generic_patterns):
                continue
            ai_history.append({"role": role_name, "content": content})
        personality_context = get_personality_context(db, user_id)

        def event_stream():
            full_reply = ""
            kb_refs = []
            ethical_triggered = False
            try:
                if _check_severe_illness(req.content):
                    ethical_triggered = True
                    referral = ETHICAL_REFERRAL_TEMPLATE
                    data = json.dumps({"content": referral, "done": False}, ensure_ascii=False)
                    yield f"data: {data}\n\n"
                    full_reply = referral
                    data = json.dumps({"done": True, "emotion": emo}, ensure_ascii=False)
                    yield f"data: {data}\n\n"
                    eth_data = json.dumps({"ethical_flag": "SEVERE_ILLNESS_REFERRAL"}, ensure_ascii=False)
                    yield f"event: ethical_flag\ndata: {eth_data}\n\n"
                    return
                try:
                    if not DASHSCOPE_AVAILABLE:
                        fallback = local_fallback_reply(req.content, emo)
                        data = json.dumps({"content": fallback, "done": False}, ensure_ascii=False)
                        yield f"data: {data}\n\n"
                        full_reply = fallback
                        data = json.dumps({"done": True, "emotion": emo}, ensure_ascii=False)
                        yield f"data: {data}\n\n"
                    else:
                        system_content = SYSTEM_PROMPT
                        if personality_context:
                            system_content += f"\n\n【学生个性化信息 - 仅作参考，帮助你了解对方性格】\n以下是对这位学生性格特点的分析（来自其先前的测评），请根据这些特点调整回应方式：\n{personality_context}\n"
                        # 注入主动关怀上下文
                        try:
                            care_context = build_care_context(user_id, db)
                            system_content += f"\n\n{care_context}"
                        except Exception as e:
                            print(f"[主动关怀] 注入上下文异常: {e}")
                        messages = [{"role": "system", "content": system_content}]
                        kb_context, kb_refs = "", []
                        if needs_kb_reference(req.content, emo):
                            kb_items = retrieve_kb_rag_for_chat(req.content, top_k=4)
                            kb_context, kb_refs = build_kb_prompt_with_refs(req.content, kb_items)
                            if kb_context:
                                messages.append({"role": "system", "content": f"以下是与用户话题相关的心理学知识，供你参考。如果合适，自然地融入回复中；如果用户只是想倾诉情绪、不需要专业建议，可以不使用这些知识，专注于陪伴和倾听即可。不要使用[数字]标注。\n\n{kb_context}"})
                            elif not kb_context:
                                fallback_kb = get_psychology_kb_context(req.content, emo)
                                if fallback_kb:
                                    messages.append({"role": "system", "content": f"请参考以下心理知识，在回复中自然融入相关建议。如果本次回复用不到这些知识，就请不要引用：{fallback_kb}"})
                        if ai_history:
                            history_for_ai = ai_history[:-1] if len(ai_history) > 1 else []
                            recent = history_for_ai[-20:] if len(history_for_ai) > 20 else history_for_ai
                            for h in recent:
                                messages.append(h)
                        emotion_hint = f"（系统检测到用户当前情绪：{emo}）" if emo != "平静" else ""
                        messages.append({"role": "user", "content": f"{req.content}{emotion_hint}"})
                        stream_responses = call_qwen_stream_with_failover(model=QWEN_MODEL, messages=messages, result_format="message", max_tokens=600, temperature=0.8, top_p=0.9, stream=True, incremental_output=True)
                        for resp in stream_responses:
                            if isinstance(resp, dict) and resp.get("__failover__"):
                                full_reply = ""
                                reset_data = json.dumps({"reset": True, "reason": resp.get("reason", "")}, ensure_ascii=False)
                                yield f"event: reset\ndata: {reset_data}\n\n"
                                continue
                            if resp.status_code == 200 and resp.output and resp.output.choices:
                                chunk = resp.output.choices[0].message.content
                                if chunk:
                                    chunk = to_simplified(chunk)
                                    chunk = re.sub(r'\s*\[\d+\]', '', chunk)
                                    full_reply += chunk
                                    data = json.dumps({"content": chunk, "done": False}, ensure_ascii=False)
                                    yield f"data: {data}\n\n"
                        data = json.dumps({"done": True, "emotion": emo}, ensure_ascii=False)
                        yield f"data: {data}\n\n"
                except Exception as e:
                    print(f"[心灵伙伴流式] 异常: {e}")
                    if not full_reply:
                        fallback = local_fallback_reply(req.content, emo)
                        data = json.dumps({"content": fallback, "done": False}, ensure_ascii=False)
                        yield f"data: {data}\n\n"
                        full_reply = fallback
                    data = json.dumps({"done": True, "emotion": emo}, ensure_ascii=False)
                    yield f"data: {data}\n\n"
                if full_reply and not ethical_triggered:
                    perfunctory_templates = ["谢谢你愿意分享这些。我认真听完了，有什么想继续说的随时告诉我，我一直在这里。", "谢谢你愿意分享", "我认真听完了", "这里永远是你的树洞", "不管多小的烦恼"]
                    is_template = any(t in full_reply for t in perfunctory_templates)
                    too_short = len(full_reply.strip()) < 50
                    if is_template and too_short:
                        replacement = _build_emotion_catch_reply(req.content, emo)
                        replace_data = json.dumps({"replacement": replacement}, ensure_ascii=False)
                        yield f"event: replace\ndata: {replace_data}\n\n"
                        full_reply = replacement
                if full_reply and not ethical_triggered:
                    disclaimer = doctor_disclaimer_note(full_reply, req.content)
                    if disclaimer:
                        full_reply = full_reply.rstrip() + disclaimer
                        data = json.dumps({"content": disclaimer, "done": False}, ensure_ascii=False)
                        yield f"data: {data}\n\n"
                if not ethical_triggered:
                    for ref in kb_refs:
                        if ref.get("ethical_flag") == "SEVERE_ILLNESS_REFERRAL":
                            eth_data = json.dumps({"ethical_flag": "SEVERE_ILLNESS_REFERRAL"}, ensure_ascii=False)
                            yield f"event: ethical_flag\ndata: {eth_data}\n\n"
                            break
            finally:
                if full_reply:
                    try:
                        with SessionLocal() as local_db:
                            enc_ai = aes_encrypt(full_reply)
                            local_db.add(ChatRecordDB(session_id=req.session_id, role="ai", encrypt_content=enc_ai))
                            local_db.commit()
                            try:
                                msg_count = local_db.query(ChatRecordDB).filter(ChatRecordDB.session_id == req.session_id, ChatRecordDB.role == "user").count()
                                if msg_count >= 5 and msg_count % 5 == 0:
                                    session = local_db.query(ChatSessionDB).filter(ChatSessionDB.id == req.session_id).first()
                                    if session and DASHSCOPE_AVAILABLE:
                                        recent_records = local_db.query(ChatRecordDB).filter(ChatRecordDB.session_id == req.session_id).order_by(ChatRecordDB.create_time.desc()).limit(10).all()
                                        recent_records.reverse()
                                        dialogue_text = ""
                                        for r in recent_records:
                                            content = aes_decrypt(r.encrypt_content)
                                            role_label = "用户" if r.role == "user" else "AI"
                                            dialogue_text += f"{role_label}：{content}\n"
                                        old_summary = session.summary or ""
                                        summary_prompt = f"""你是一个心理咨询助手，请为以下树洞倾诉对话生成一段简洁的摘要。\n\n{'之前的摘要：' + old_summary if old_summary else ''}\n\n最新对话内容：\n{dialogue_text}\n\n请用一段话（50-100字）概括这段对话的核心主题和用户当前的情绪状态。不要添加任何建议。"""
                                        summary_resp = call_qwen_with_failover(model=QWEN_MODEL, messages=[{"role": "system", "content": "你是一个专业的心理咨询助手，擅长概括对话要点。"}, {"role": "user", "content": summary_prompt}], result_format="message", max_tokens=200, temperature=0.3)
                                        if summary_resp.status_code == 200:
                                            session.summary = summary_resp.output.choices[0].message.content.strip()
                                            session.summary_version = (session.summary_version or 0) + 1
                                            local_db.commit()
                            except Exception:
                                pass
                    except Exception as e:
                        print(f"[心灵伙伴流式] 保存AI回复失败: {e}")

        return StreamingResponse(event_stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/treehole/list/{user_id}/{session_id}", summary="查看会话记录")
    def get_log(user_id: int, session_id: int, db: Session = Depends(get_db), current_user=Depends(_get_optional_user_dep())):
        _verify_treehole_owner(user_id, current_user, db)
        session = db.query(ChatSessionDB).filter(ChatSessionDB.id == session_id, ChatSessionDB.user_id == user_id).first()
        if not session:
            raise HTTPException(404, detail="会话不存在")
        records = db.query(ChatRecordDB).filter(ChatRecordDB.session_id == session_id).order_by(ChatRecordDB.create_time).all()
        res = [{"id": item.id, "role": item.role, "content": aes_decrypt(item.encrypt_content), "emotion_tag": item.emotion_tag, "time": item.create_time} for item in records]
        return {"data": res}

    @app.delete("/treehole/message/{user_id}/{message_id}", summary="删除单条聊天记录")
    def delete_message(user_id: int, message_id: int, db: Session = Depends(get_db), current_user=Depends(_get_optional_user_dep())):
        _verify_treehole_owner(user_id, current_user, db)
        record = db.query(ChatRecordDB).get(message_id)
        if not record:
            raise HTTPException(404, detail="消息不存在")
        session = db.query(ChatSessionDB).filter(ChatSessionDB.id == record.session_id, ChatSessionDB.user_id == user_id).first()
        if not session:
            raise HTTPException(403, detail="无权删除该消息")
        db.delete(record)
        db.commit()
        return {"msg": "删除成功"}

    @app.delete("/treehole/session/{user_id}/{session_id}", summary="删除整个会话")
    def delete_session(user_id: int, session_id: int, db: Session = Depends(get_db), current_user=Depends(_get_optional_user_dep())):
        _verify_treehole_owner(user_id, current_user, db)
        session = db.query(ChatSessionDB).filter(ChatSessionDB.id == session_id, ChatSessionDB.user_id == user_id).first()
        if not session:
            raise HTTPException(404, detail="会话不存在")
        db.query(ChatRecordDB).filter(ChatRecordDB.session_id == session_id).delete()
        db.delete(session)
        db.commit()
        return {"msg": "会话已删除"}

    @app.get("/relax/all", summary="获取全部减压素材")
    def all_relax(db: Session = Depends(get_db)):
        list_data = db.query(RelaxSourceDB).all()
        out = [{"id": d.id, "type": d.source_type, "title": d.title, "content": d.content} for d in list_data]
        return {"list": out}

    @app.get("/relax/{stype}", summary="按分类获取")
    def filter_relax(stype: str, db: Session = Depends(get_db)):
        return {"list": db.query(RelaxSourceDB).filter(RelaxSourceDB.source_type == stype).all()}

    @app.get("/relax/emotion-match/{emotion}", summary="根据情绪自动匹配减压练习")
    def emotion_match_relax(emotion: str):
        emotion = emotion.strip()
        emotion_map = {"焦虑": "焦虑", "紧张": "焦虑", "担心": "焦虑", "害怕": "焦虑", "心慌": "焦虑", "低落": "低落", "抑郁": "低落", "悲伤": "低落", "难过": "低落", "绝望": "低落", "无助": "低落", "愤怒": "愤怒", "生气": "愤怒", "烦躁": "愤怒", "不满": "愤怒", "压力": "压力", "累": "压力", "忙": "压力", "疲惫": "压力", "压力大": "压力", "平静": "平静", "开心": "平静", "愉悦": "平静"}
        matched = emotion_map.get(emotion, "平静")
        result = EMOTION_EXERCISE_MAP.get(matched, EMOTION_EXERCISE_MAP["平静"])
        return {"emotion": matched, "description": result["description"], "exercises": result["exercises"], "kb_source_note": "以上练习均源自心理学专业文献，可点击查看原文来源。"}

    @app.post("/treehole/mood/checkin", summary="心情打卡")
    def mood_checkin(req: MoodCheckinReq, db: Session = Depends(get_db), current_user=Depends(_get_optional_user_dep())):
        _verify_treehole_owner(req.user_id, current_user, db)
        record = MoodRecord(user_id=req.user_id, mood_emoji=req.mood_emoji, mood_text=req.mood_text, note=req.note, score=req.score)
        db.add(record)
        db.commit()
        db.refresh(record)
        return {"id": record.id, "created_at": record.created_at.isoformat() if record.created_at else ""}

    @app.get("/treehole/mood/trend/{user_id}", summary="获取情绪趋势")
    def mood_trend(user_id: int, days: int = Query(7, ge=1, le=30), db: Session = Depends(get_db), current_user=Depends(_get_optional_user_dep())):
        _verify_treehole_owner(user_id, current_user, db)
        since = datetime.utcnow() - timedelta(days=days)
        records = db.query(MoodRecord).filter(MoodRecord.user_id == user_id, MoodRecord.created_at >= since).order_by(MoodRecord.created_at).all()
        daily_map = defaultdict(lambda: {"scores": [], "moods": defaultdict(int)})
        for r in records:
            day_key = r.created_at.strftime("%Y-%m-%d") if r.created_at else ""
            daily_map[day_key]["scores"].append(r.score)
            daily_map[day_key]["moods"][r.mood_text] += 1
        trends = []
        for day_key in sorted(daily_map.keys()):
            day_data = daily_map[day_key]
            scores = day_data["scores"]
            avg_score = round(sum(scores) / len(scores), 1) if scores else 0
            moods_list = [{"emoji": "", "text": mood_text, "count": count} for mood_text, count in day_data["moods"].items()]
            emoji_map = {}
            for r in records:
                day_key_r = r.created_at.strftime("%Y-%m-%d") if r.created_at else ""
                if day_key_r == day_key:
                    emoji_map[r.mood_text] = r.mood_emoji
            for m in moods_list:
                m["emoji"] = emoji_map.get(m["text"], "")
            trends.append({"date": day_key, "avg_score": avg_score, "moods": moods_list})
        return {"trends": trends, "total_days": len(trends)}

    @app.get("/treehole/mood/summary/{user_id}", summary="获取情绪摘要")
    def mood_summary(user_id: int, db: Session = Depends(get_db), current_user=Depends(_get_optional_user_dep())):
        _verify_treehole_owner(user_id, current_user, db)
        all_records = db.query(MoodRecord).filter(MoodRecord.user_id == user_id).order_by(MoodRecord.created_at.desc()).all()
        total_days = len(all_records)
        if total_days == 0:
            return {"total_days": 0, "avg_score": 0, "top_mood": "", "streak_days": 0}
        avg_score = round(sum(r.score for r in all_records) / total_days, 1)
        mood_counter = Counter(r.mood_text for r in all_records)
        top_mood = mood_counter.most_common(1)[0][0] if mood_counter else ""
        streak_days = 0
        if all_records:
            dates = sorted(set(r.created_at.strftime("%Y-%m-%d") for r in all_records if r.created_at), reverse=True)
            today = date.today()
            for i, d in enumerate(dates):
                expected = (today - timedelta(days=i)).isoformat()
                if d == expected:
                    streak_days += 1
                else:
                    break
        top_mood_emoji = ""
        for r in all_records:
            if r.mood_text == top_mood:
                top_mood_emoji = r.mood_emoji
                break
        return {"total_days": total_days, "avg_score": avg_score, "top_mood": top_mood, "top_mood_emoji": top_mood_emoji, "streak_days": streak_days, "mood_distribution": dict(mood_counter.most_common())}

    @app.get("/treehole/crisis/list", summary="获取危机预警列表")
    def list_crisis_alerts(status: Optional[str] = Query(None), level: Optional[str] = Query(None), is_read: Optional[int] = Query(None), db: Session = Depends(get_db), current_user=Depends(_require_staff())):
        query = db.query(CrisisAlertDB).order_by(CrisisAlertDB.create_time.desc())
        if status: query = query.filter(CrisisAlertDB.status == status)
        if level: query = query.filter(CrisisAlertDB.alert_level == level)
        if is_read is not None: query = query.filter(CrisisAlertDB.is_read == is_read)
        alerts = query.limit(100).all()
        result = []
        for a in alerts:
            user = db.query(UserDB).filter(UserDB.id == a.user_id).first()
            result.append({"alert_id": a.id, "user_id": a.user_id, "student_name": user.name if user else "未知", "student_username": user.username if user else "", "alert_level": a.alert_level, "alert_type": a.alert_type, "alert_summary": a.alert_summary, "is_read": a.is_read, "status": a.status, "handled_by": a.handled_by, "handled_at": a.handled_at.isoformat() if a.handled_at else None, "notes": a.notes, "follow_up_at": a.follow_up_at.isoformat() if a.follow_up_at else None, "create_time": a.create_time.isoformat() if a.create_time else ""})
        return {"alerts": result, "total": len(result)}

    @app.patch("/treehole/crisis/{alert_id}/status", summary="更新危机预警状态")
    def update_crisis_status(alert_id: int, req: CrisisStatusUpdateReq, db: Session = Depends(get_db), current_user=Depends(_require_staff())):
        alert = db.query(CrisisAlertDB).filter(CrisisAlertDB.id == alert_id).first()
        if not alert:
            raise HTTPException(404, detail="预警记录不存在")
        valid_statuses = ["pending", "contacting", "talked", "referral", "closed"]
        if req.status not in valid_statuses:
            raise HTTPException(400, detail=f"无效状态")
        alert.status = req.status
        alert.is_read = 1
        if req.handled_by is not None: alert.handled_by = req.handled_by
        if req.notes is not None: alert.notes = req.notes
        if req.follow_up_at:
            try: alert.follow_up_at = datetime.fromisoformat(req.follow_up_at)
            except ValueError: raise HTTPException(400, detail="follow_up_at 格式无效")
        alert.handled_at = datetime.now()
        db.commit()
        return {"msg": "预警状态已更新", "alert_id": alert_id, "status": alert.status}

    @app.get("/treehole/crisis/stats", summary="获取危机预警统计")
    def get_crisis_stats(db: Session = Depends(get_db), current_user=Depends(_require_staff())):
        total = db.query(CrisisAlertDB).count()
        unread = db.query(CrisisAlertDB).filter(CrisisAlertDB.is_read == 0).count()
        high = db.query(CrisisAlertDB).filter(CrisisAlertDB.alert_level == "high").count()
        moderate = db.query(CrisisAlertDB).filter(CrisisAlertDB.alert_level == "moderate").count()
        today_start = datetime.combine(date.today(), datetime.min.time())
        today = db.query(CrisisAlertDB).filter(CrisisAlertDB.create_time >= today_start).count()
        week_start = datetime.combine(date.today() - timedelta(days=date.today().weekday()), datetime.min.time())
        this_week = db.query(CrisisAlertDB).filter(CrisisAlertDB.create_time >= week_start).count()
        status_distribution = {}
        for s in ["pending", "contacting", "talked", "referral", "closed"]:
            count = db.query(CrisisAlertDB).filter(CrisisAlertDB.status == s).count()
            if count > 0: status_distribution[s] = count
        return {"total": total, "unread": unread, "high_risk": high, "moderate_risk": moderate, "today": today, "this_week": this_week, "status_distribution": status_distribution}

    @app.get("/counselor/crisis-intervention-guide", summary="获取高危预警标准化干预指引")
    def get_crisis_intervention_guide(current_user=Depends(_require_staff())):
        return {"guide": {"high": {"risk_label": "高危（红色预警）", "description": "学生表达明确的自杀/自伤意图或计划，需要立即干预", "standard_actions": ["【立即】联系学生本人，确认当前安全状况", "【立即】通知学校心理咨询中心值班老师", "【24小时内】联系学生家长", "【持续关注】安排同班同学/室友关注学生动向", "【记录】在系统中标记预警已处理"]}, "moderate": {"risk_label": "中危（黄色预警）", "description": "学生表现出持续消极情绪或潜在风险，需要关注和预防", "standard_actions": ["【当日】联系学生所在班级辅导员", "【48小时内】安排一次面谈", "【一周内】视情况联系心理咨询中心", "【持续关注】建议学生参加心理健康活动", "【记录】在系统中标记预警已处理"]}}, "privacy_notice": "本指引不包含任何学生聊天原文。"}

    @app.get("/treehole/sessions/{user_id}", summary="获取用户所有会话列表")
    def list_sessions(user_id: int, db: Session = Depends(get_db), current_user=Depends(_get_optional_user_dep())):
        _verify_treehole_owner(user_id, current_user, db)
        sessions = db.query(ChatSessionDB).filter(ChatSessionDB.user_id == user_id).order_by(ChatSessionDB.create_time.desc()).all()
        result = []
        for s in sessions:
            last_record = db.query(ChatRecordDB).filter(ChatRecordDB.session_id == s.id).order_by(ChatRecordDB.create_time.desc()).first()
            last_msg = ""
            if last_record:
                try: last_msg = aes_decrypt(last_record.encrypt_content)[:40]
                except Exception: last_msg = "[加密消息]"
            result.append({"session_id": s.id, "session_name": s.session_name, "create_time": s.create_time.isoformat() if s.create_time else "", "last_message": last_msg})
        return {"sessions": result}

    @app.get("/treehole/search/{user_id}", summary="搜索聊天记录")
    def search_chat_records(user_id: int, keyword: str = Query(..., min_length=1), limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0), db: Session = Depends(get_db), current_user=Depends(_get_optional_user_dep())):
        _verify_treehole_owner(user_id, current_user, db)
        sessions = db.query(ChatSessionDB).filter(ChatSessionDB.user_id == user_id).all()
        if not sessions: return {"data": [], "total": 0}
        session_map = {s.id: s.session_name for s in sessions}
        session_ids = [s.id for s in sessions]
        records = db.query(ChatRecordDB).filter(ChatRecordDB.session_id.in_(session_ids)).order_by(ChatRecordDB.create_time.desc()).all()
        keyword_lower = keyword.lower()
        matched = []
        for item in records:
            try: content = aes_decrypt(item.encrypt_content)
            except Exception: continue
            # 搜索范围：用户说的话 + 小青的回复（role in user/ai）
            if keyword_lower in content.lower():
                matched.append({"id": item.id, "session_id": item.session_id, "session_name": session_map.get(item.session_id, ""), "role": item.role, "content": content, "emotion_tag": item.emotion_tag, "create_time": item.create_time.isoformat() if item.create_time else ""})
        return {"data": matched[offset:offset + limit], "total": len(matched)}

    @app.get("/treehole/ai_test", summary="测试阿里云AI连通性")
    def test_ai():
        if not is_debug_mode(): raise HTTPException(403, detail="调试接口在生产环境已禁用")
        if not DASHSCOPE_AVAILABLE: return {"status": "error", "message": "dashscope 未安装"}
        try:
            resp = call_qwen_with_failover(model=QWEN_MODEL, messages=[{"role": "system", "content": "你是一个友好的助手"}, {"role": "user", "content": "你好，测试连接"}], result_format="message", max_tokens=50)
            if resp.status_code == 200: return {"status": "ok", "message": "阿里云通义千问连接成功！", "test_reply": resp.output.choices[0].message.content}
            else: return {"status": "error", "message": f"API返回错误: {resp.message}", "code": resp.status_code}
        except Exception as e: return {"status": "error", "message": str(e)}

    @app.post("/photo_search/analyze", summary="AI拍照搜题")
    def analyze_photo(req: PhotoSearchReq, current_user=Depends(_get_optional_user_dep())):
        if not req.user_id:
            raise HTTPException(400, detail="请先登录后使用拍照搜题功能")
        with SessionLocal() as db: _verify_treehole_owner(req.user_id, current_user, db)
        if not VL_AVAILABLE or not DASHSCOPE_AVAILABLE: raise HTTPException(503, detail="视觉模型未就绪")
        is_valid_img, _, _, _, img_err = _validate_base64_image(req.image_base64)
        if not is_valid_img: raise HTTPException(400, detail=f"图片无效: {img_err}")
        try:
            compressed = _compress_image(req.image_base64)
            messages = [{"role": "system", "content": [{"type": "text", "text": PHOTO_PROMPT}]}, {"role": "user", "content": [{"image": f"data:image/jpeg;base64,{compressed}"}, {"text": f"请先识别图片中是什么科目的题目，然后按对应科目的规则解答。{'（用户提示可能的科目：' + req.subject_hint + '）' if req.subject_hint else ''}"}]}]
            # VL 模型故障转移：依次尝试 QWEN_VL_MODELS 中的模型
            last_error = None
            for vl_model in QWEN_VL_MODELS:
                try:
                    response = call_with_failover(MultiModalConversation.call, model=vl_model, messages=messages, max_tokens=2048, temperature=0.3)
                    if response and response.status_code == 200:
                        raw_content = response.output.choices[0].message.content
                        answer = _extract_text_from_vl(raw_content)
                        answer = to_simplified(answer)
                        history_id = _save_photo_search_history(req.user_id, req.subject_hint, compressed, answer)
                        return {"status": "ok", "answer": answer, "history_id": history_id}
                    last_error = getattr(response, 'message', '未知错误') if response else '服务不可用'
                except Exception as e:
                    last_error = str(e)[:100]
                    logger.warning(f"VL模型 [{vl_model}] 调用失败: {last_error}，尝试下一个模型...")
                    continue
            raise HTTPException(502, detail="AI识别失败，请稍后重试")
        except HTTPException: raise
        except Exception as e:
            logger.exception("拍照搜题处理异常")
            raise HTTPException(500, detail="服务处理异常，请稍后重试")

    @app.post("/photo_search/analyze/stream", summary="AI拍照搜题-流式输出")
    def analyze_photo_stream(req: PhotoSearchReq, current_user=Depends(_get_optional_user_dep())):
        if not req.user_id:
            raise HTTPException(400, detail="请先登录后使用拍照搜题功能")
        with SessionLocal() as db: _verify_treehole_owner(req.user_id, current_user, db)
        if not VL_AVAILABLE or not DASHSCOPE_AVAILABLE: raise HTTPException(503, detail="视觉模型未就绪")
        is_valid_img, _, _, _, img_err = _validate_base64_image(req.image_base64)
        if not is_valid_img: raise HTTPException(400, detail=f"图片无效: {img_err}")
        compressed = _compress_image(req.image_base64)
        messages = [{"role": "system", "content": [{"type": "text", "text": PHOTO_PROMPT}]}, {"role": "user", "content": [{"image": f"data:image/jpeg;base64,{compressed}"}, {"text": f"请先识别图片中是什么科目的题目，然后按对应科目的规则解答。{'（用户提示可能的科目：' + req.subject_hint + '）' if req.subject_hint else ''}"}]}]
        def event_stream():
            full_text = ""
            history_saved = False
            try:
                # VL 模型故障转移：依次尝试 QWEN_VL_MODELS 中的模型
                stream_done = False
                for vl_model in QWEN_VL_MODELS:
                    if stream_done:
                        break
                    try:
                        responses = call_stream_with_failover(MultiModalConversation.call, model=vl_model, messages=messages, max_tokens=2048, temperature=0.3, stream=True, incremental_output=True)
                        for resp in responses:
                            if isinstance(resp, dict) and resp.get("__failover__"):
                                reset_data = json.dumps({"reset": True, "reason": resp.get("reason", ""), "partial": full_text}, ensure_ascii=False)
                                yield f"event: reset\ndata: {reset_data}\n\n"
                                continue
                            if resp.status_code == 200 and resp.output and resp.output.choices:
                                chunk_text = _extract_text_from_vl(resp.output.choices[0].message.content)
                                if chunk_text:
                                    chunk_text = to_simplified(chunk_text)
                                    full_text += chunk_text
                                    data = json.dumps({"content": chunk_text, "done": False}, ensure_ascii=False)
                                    yield f"data: {data}\n\n"
                        stream_done = True  # 流式正常结束
                    except Exception as e:
                        logger.warning(f"VL模型 [{vl_model}] 流式调用失败: {str(e)[:100]}，尝试下一个模型...")
                        if vl_model == QWEN_VL_MODELS[-1]:
                            raise  # 最后一个模型也失败，抛出异常
                if not stream_done:
                    raise RuntimeError("所有 VL 模型均不可用")
                history_id = _save_photo_search_history(req.user_id, req.subject_hint, compressed, full_text)
                if history_id is not None:
                    history_saved = True
                data = json.dumps({"done": True, "history_id": history_id}, ensure_ascii=False)
                yield f"data: {data}\n\n"
            except Exception as e:
                logger.exception("拍照搜题流式处理异常")
                yield f"data: {json.dumps({'error': '服务暂时不可用，请稍后重试', 'done': True}, ensure_ascii=False)}\n\n"
            finally:
                if not history_saved and full_text:
                    _save_photo_search_history(req.user_id, req.subject_hint, compressed, full_text)
        return StreamingResponse(event_stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/photo_search/history/{user_id}", summary="获取拍照搜题历史记录")
    def list_photo_search_history(user_id: int, limit: int = 20, offset: int = 0, current_user=Depends(_get_optional_user_dep())):
        try:
            with SessionLocal() as db:
                _verify_treehole_owner(user_id, current_user, db)
                q = db.query(PhotoSearchHistory).filter(PhotoSearchHistory.user_id == user_id)
                total = q.count()
                items = q.order_by(PhotoSearchHistory.create_time.desc()).offset(offset).limit(limit).all()
                return {"total": total, "limit": limit, "offset": offset, "items": [{"id": item.id, "user_id": item.user_id, "subject_hint": item.subject_hint, "image_base64": item.image_base64, "answer_preview": (item.answer_text or "")[:120], "create_time": item.create_time.strftime("%Y-%m-%d %H:%M:%S") if item.create_time else ""} for item in items]}
        except HTTPException: raise
        except Exception as e:
            logger.exception("查询拍照搜题历史列表失败")
            raise HTTPException(500, detail="查询历史记录失败，请稍后重试")

    @app.get("/photo_search/history/item/{history_id}", summary="获取单条拍照搜题历史详情")
    def get_photo_search_history_item(history_id: int, current_user=Depends(_get_optional_user_dep())):
        try:
            with SessionLocal() as db:
                item = db.query(PhotoSearchHistory).get(history_id)
                if not item: raise HTTPException(404, detail="历史记录不存在")
                _verify_treehole_owner(item.user_id, current_user, db)
                return {"id": item.id, "user_id": item.user_id, "subject_hint": item.subject_hint, "image_base64": item.image_base64, "answer_text": item.answer_text, "create_time": item.create_time.strftime("%Y-%m-%d %H:%M:%S") if item.create_time else ""}
        except HTTPException: raise
        except Exception as e:
            logger.exception("查询拍照搜题历史详情失败")
            raise HTTPException(500, detail="查询历史记录失败，请稍后重试")

    @app.delete("/photo_search/history/{history_id}", summary="删除拍照搜题历史记录")
    def delete_photo_search_history(history_id: int, current_user=Depends(_get_optional_user_dep())):
        try:
            with SessionLocal() as db:
                item = db.query(PhotoSearchHistory).get(history_id)
                if not item: raise HTTPException(404, detail="历史记录不存在")
                _verify_treehole_owner(item.user_id, current_user, db)
                db.delete(item)
                db.commit()
                return {"status": "ok", "message": "删除成功"}
        except HTTPException: raise
        except Exception as e:
            logger.exception("删除拍照搜题历史记录失败")
            raise HTTPException(500, detail="删除历史记录失败，请稍后重试")

    @app.get("/photo_search/similar/{user_id}", summary="获取相似题目推荐")
    def get_similar_questions(user_id: int, subject: str = "", limit: int = 5, current_user=Depends(_get_optional_user_dep())):
        """基于学科和历史记录推荐相似题目"""
        try:
            with SessionLocal() as db:
                _verify_treehole_owner(user_id, current_user, db)
                query = db.query(PhotoSearchHistory).filter(
                    PhotoSearchHistory.user_id == user_id,
                    PhotoSearchHistory.answer_text.isnot(None)
                )
                if subject and subject != "自动识别":
                    query = query.filter(
                        (PhotoSearchHistory.subject_hint == subject) |
                        (PhotoSearchHistory.subject_hint == "") |
                        (PhotoSearchHistory.subject_hint.is_(None))
                    )
                recent_ids = query.order_by(PhotoSearchHistory.create_time.desc()).limit(1).all()
                exclude_id = recent_ids[0].id if recent_ids else 0

                items = query.filter(
                    PhotoSearchHistory.id != exclude_id
                ).order_by(
                    PhotoSearchHistory.create_time.desc()
                ).limit(limit).all()

                return {
                    "total": len(items),
                    "items": [
                        {
                            "id": item.id,
                            "subject_hint": item.subject_hint,
                            "answer_preview": (item.answer_text or "")[:150],
                            "create_time": item.create_time.strftime("%Y-%m-%d %H:%M") if item.create_time else "",
                            "answer_summary": _extract_answer_summary(item.answer_text or "")
                        }
                        for item in items
                    ]
                }
        except HTTPException: raise
        except Exception as e:
            logger.exception("获取相似题目失败")
            raise HTTPException(500, detail="获取相似题目失败")

    def _extract_answer_summary(answer_text: str, max_length: int = 100) -> str:
        """从完整答案中提取【答案】部分的摘要"""
        if not answer_text: return ""
        import re
        match = re.search(r'【答案】([^【]+)', answer_text)
        if match:
            summary = match.group(1).strip()
            return summary[:max_length] + ("..." if len(summary) > max_length else "")
        return answer_text[:max_length] + ("..." if len(answer_text) > max_length else "")

    @app.post("/treehole/wrong-question/add", summary="添加错题")
    def add_wrong_question(req: WrongQuestionAddReq, current_user=Depends(_get_optional_user_dep())):
        try:
            with SessionLocal() as db:
                if req.user_id: _verify_treehole_owner(req.user_id, current_user, db)
                record = WrongQuestion(user_id=req.user_id, subject=req.subject or "", question_text=req.question_text or "", answer_text=req.answer_text or "", user_answer=req.user_answer or "", analysis=req.analysis or "", tags=req.tags or "")
                db.add(record)
                db.commit()
                db.refresh(record)
                return {"status": "ok", "id": record.id}
        except HTTPException: raise
        except Exception as e:
            logger.exception("添加错题失败")
            raise HTTPException(500, detail="添加错题失败，请稍后重试")

    @app.get("/treehole/wrong-question/list/{user_id}", summary="获取错题列表")
    def list_wrong_questions(user_id: int, subject: Optional[str] = None, limit: int = 50, offset: int = 0, current_user=Depends(_get_optional_user_dep())):
        try:
            with SessionLocal() as db:
                _verify_treehole_owner(user_id, current_user, db)
                q = db.query(WrongQuestion).filter(WrongQuestion.user_id == user_id)
                if subject: q = q.filter(WrongQuestion.subject == subject)
                total = q.count()
                items = q.order_by(WrongQuestion.created_at.desc()).offset(offset).limit(limit).all()
                return {"total": total, "limit": limit, "offset": offset, "items": [{"id": item.id, "user_id": item.user_id, "subject": item.subject, "question_text": item.question_text, "answer_text": item.answer_text, "user_answer": item.user_answer, "analysis": item.analysis, "tags": item.tags, "created_at": item.created_at.strftime("%Y-%m-%d %H:%M:%S") if item.created_at else "", "reviewed_count": item.reviewed_count, "last_reviewed_at": item.last_reviewed_at.strftime("%Y-%m-%d %H:%M:%S") if item.last_reviewed_at else ""} for item in items]}
        except HTTPException: raise
        except Exception as e:
            logger.exception("查询错题列表失败")
            raise HTTPException(500, detail="查询错题列表失败，请稍后重试")

    @app.delete("/treehole/wrong-question/{id}", summary="删除错题")
    def delete_wrong_question(id: int, current_user=Depends(_get_optional_user_dep())):
        try:
            with SessionLocal() as db:
                item = db.query(WrongQuestion).get(id)
                if not item: raise HTTPException(404, detail="错题不存在")
                _verify_treehole_owner(item.user_id, current_user, db)
                db.delete(item)
                db.commit()
                return {"status": "ok", "message": "删除成功"}
        except HTTPException: raise
        except Exception as e:
            logger.exception("删除错题失败")
            raise HTTPException(500, detail="删除错题失败，请稍后重试")

    @app.patch("/treehole/wrong-question/{id}/review", summary="标记错题已复习")
    def review_wrong_question(id: int, current_user=Depends(_get_optional_user_dep())):
        try:
            with SessionLocal() as db:
                item = db.query(WrongQuestion).get(id)
                if not item: raise HTTPException(404, detail="错题不存在")
                _verify_treehole_owner(item.user_id, current_user, db)
                item.reviewed_count = (item.reviewed_count or 0) + 1
                item.last_reviewed_at = datetime.utcnow()
                db.commit()
                return {"status": "ok", "message": "标记复习成功", "reviewed_count": item.reviewed_count}
        except HTTPException: raise
        except Exception as e:
            logger.exception("标记错题复习失败")
            raise HTTPException(500, detail="标记复习失败，请稍后重试")

    # ==================== TTS 路由 ====================
    @app.post("/tts", summary="AI语音合成")
    def text_to_speech(req: TTSRequest):
        if not req.text or not req.text.strip(): raise HTTPException(400, detail="文本不能为空")
        raw = req.text
        text = clean_tts_text(raw)
        if not text: raise HTTPException(400, detail="清理后文本为空")
        has_meaningful = any('\u4e00' <= c <= '\u9fff' or 'a' <= c.lower() <= 'z' or '0' <= c <= '9' or c in '☺😊🌸✨♡' for c in text)
        if not has_meaningful: raise HTTPException(400, detail="文本缺少可合成内容")
        max_len = 500
        if len(text) > max_len:
            truncated = text[:max_len]
            last_punc = max(truncated.rfind('。'), truncated.rfind('？'), truncated.rfind('！'), truncated.rfind('；'), truncated.rfind('\n'))
            if last_punc > max_len * 0.6: text = truncated[:last_punc + 1]
            else: text = truncated
        cache_key = _tts_cache_key(text, EDGE_TTS_VOICE)
        if cache_key in _TTS_CACHE:
            return _audio_response(_TTS_CACHE[cache_key])
        cache_file = TTS_CACHE_DIR / f"{cache_key}.mp3"
        if cache_file.exists() and cache_file.stat().st_size > 0:
            try:
                audio = cache_file.read_bytes()
                _put_cache(cache_key, audio)
                return _audio_response(audio)
            except Exception: pass
        try:
            audio = _synthesize_with_fallback(text)
            if not audio: raise RuntimeError("TTS 返回空")
            try: cache_file.write_bytes(audio)
            except Exception: pass
            _put_cache(cache_key, audio)
            return _audio_response(audio)
        except Exception as e:
            print(f"[TTS] 全部合成失败: {e}")
        raise HTTPException(503, detail="TTS服务暂不可用，请使用浏览器语音功能")

    @app.post("/tts/stream", summary="流式语音合成")
    async def text_to_speech_stream(req: TTSRequest):
        if not req.text or not req.text.strip(): raise HTTPException(400, detail="文本不能为空")
        text = clean_tts_text(req.text)
        if not text: raise HTTPException(400, detail="清理后文本为空")
        has_meaningful = any('\u4e00' <= c <= '\u9fff' or 'a' <= c.lower() <= 'z' or '0' <= c <= '9' for c in text)
        if not has_meaningful: raise HTTPException(400, detail="文本缺少可合成内容")
        max_len = 500
        if len(text) > max_len:
            truncated = text[:max_len]
            last_punc = max(truncated.rfind('。'), truncated.rfind('？'), truncated.rfind('！'))
            if last_punc > max_len * 0.6: text = truncated[:last_punc + 1]
            else: text = truncated
        async def generate():
            try:
                async for chunk in _edge_tts_stream_async(text, EDGE_TTS_VOICE, EDGE_TTS_RATE, EDGE_TTS_PITCH):
                    yield chunk
            except Exception as e: print(f"[TTS-Stream] 流式合成失败: {e}")
        return StreamingResponse(generate(), media_type="audio/mpeg", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "X-TTS-Voice": EDGE_TTS_VOICE})

    @app.get("/tts/voices", summary="获取可用的TTS音色列表")
    def get_tts_voices():
        return {"current_voice": EDGE_TTS_VOICE, "edge_tts_voices": [{"id": "zh-CN-XiaoxiaoNeural", "name": "晓晓", "desc": "22岁，温柔甜美，成熟知性（推荐）"}, {"id": "zh-CN-XiaoyiNeural", "name": "晓伊", "desc": "20岁，温柔知性，像闺蜜聊天"}, {"id": "zh-CN-XiaochenNeural", "name": "晓辰", "desc": "20岁，活泼开朗"}, {"id": "zh-CN-XiaomengNeural", "name": "晓梦", "desc": "19岁，甜美可爱"}, {"id": "zh-CN-XiaomoNeural", "name": "晓墨", "desc": "21岁，知性优雅"}], "cosyvoice_voices": [{"id": "longanrou_v3", "name": "龙安柔", "desc": "温柔闺蜜音"}, {"id": "longyan_v3", "name": "龙颜", "desc": "温暖温柔女声"}, {"id": "longyingling_v3", "name": "龙应灵", "desc": "温柔共情女声"}, {"id": "longxing_v3", "name": "龙星", "desc": "温柔邻家女孩"}, {"id": "longwan_v3", "name": "龙婉", "desc": "细腻柔和女声"}], "params": {"rate": EDGE_TTS_RATE, "pitch": EDGE_TTS_PITCH}}

    # ==================== 日常陪伴 ====================
    @app.post("/treehole/chat/friend/stream/{user_id}", summary="日常陪伴-AI对话+兴趣推荐(SSE)")
    def friend_chat_stream(user_id: int, req: FriendChatSend, db: Session = Depends(get_db), current_user=Depends(_get_optional_user_dep())):
        _verify_treehole_owner(user_id, current_user, db)
        db.add(FriendChatRecordDB(user_id=user_id, role="user", content=req.content))
        db.commit()
        risk_level, risk_type = check_crisis_risk(req.content)
        if risk_level: create_crisis_alert(db, user_id, risk_level, risk_type)
        personality_context = get_personality_context(db, user_id)
        user_pref = get_user_interest_pref(db, user_id)
        recommendations = []
        rec_context = ""
        title_matches = _find_interest_by_title(req.content, top_k=3)
        high_quality_title_match = bool(title_matches) and title_matches[0].get("match_source") in ("title_alias", "title_exact")
        if _should_recommend(req.content) or title_matches:
            if high_quality_title_match: recommendations = title_matches
            else:
                recommendations = retrieve_interest_rag(req.content, top_k=5)
                if not recommendations and title_matches: recommendations = title_matches
            # 类别严格匹配：用户问什么类别只推什么类别，不混入其他类别
            allowed_cats = _detect_intent_categories(req.content)
            if allowed_cats:
                filtered = [r for r in recommendations if r.get("category") in allowed_cats]
                if not filtered:
                    # 检索结果与用户要的类别完全不符时，用该类别热门内容兜底
                    filtered = _category_top_rated(allowed_cats, top_k=4)
                recommendations = filtered
            if recommendations:
                update_user_interest_pref(db, user_id, req.content, recommendations)
                rec_context = _build_recommendation_context(recommendations, user_pref)
        recent_friend_history = db.query(FriendChatRecordDB).filter(FriendChatRecordDB.user_id == user_id).order_by(FriendChatRecordDB.id.desc()).limit(11).all()
        friend_history_messages = []
        for h in reversed(recent_friend_history[1:]):
            msg_role = "assistant" if h.role == "ai" else h.role
            friend_history_messages.append({"role": msg_role, "content": h.content})
        recs_payload = [{"id": r["id"], "title": r["title"], "category": r["category"], "subcategory": r.get("subcategory", ""), "summary": r.get("summary", ""), "why_recommend": r.get("why_recommend", ""), "rating": r.get("rating", 0), "tags": r.get("tags", []), "mood_tags": r.get("mood_tags", [])} for r in recommendations[:4]]
        use_fact_template = bool(recommendations) and recommendations[0].get("match_source") == "title_alias"
        def event_stream():
            full_reply = ""
            try:
                if recs_payload:
                    yield f"event: recommendations\ndata: {json.dumps({'recommendations': recs_payload}, ensure_ascii=False)}\n\n"
                if use_fact_template:
                    fact_reply = _build_fact_based_friend_reply(req.content, recommendations)
                    if fact_reply:
                        full_reply = fact_reply
                        for i in range(0, len(fact_reply), 3):
                            chunk = fact_reply[i:i+3]
                            data = json.dumps({"content": chunk, "done": False}, ensure_ascii=False)
                            yield f"data: {data}\n\n"
                            time.sleep(0.02)
                        yield f"data: {json.dumps({'done': True}, ensure_ascii=False)}\n\n"
                        return
                try:
                    ai_success = False
                    if DASHSCOPE_AVAILABLE:
                        system_content = FRIEND_SYSTEM_PROMPT
                        if personality_context: system_content += f"\n\n【朋友小提示】\n{personality_context}\n"
                        if rec_context: system_content += f"\n\n【兴趣推荐】\n{rec_context}"
                        else: system_content += "\n\n【事实约束提示】本次用户提到的内容没有在本地的兴趣知识库中检索到匹配结果。你只能做一般性的朋友式回应，绝对禁止编造任何具体作品名、歌曲名、艺人信息。"
                        messages = [{"role": "system", "content": system_content}]
                        for h in friend_history_messages: messages.append(h)
                        messages.append({"role": "user", "content": req.content})

                        # 检测是否需要联网搜索（问最新/时事/新歌/询问某事物等）
                        search_keywords = ["最近", "最新", "新歌", "热门", "新闻", "今天", "刚出", "发布", "热搜",
                                          "知不知道", "听说过", "是什么", "谁演的", "什么时候出",
                                          "第几季", "第几部", "更新到", "大结局", "结局是什么",
                                          "恋综", "综艺", "动漫", "动画", "电视剧", "电影", "剧集"]
                        # 询问具体作品/人物时也启用搜索（避免用过时知识回答）
                        need_search = any(kw in req.content for kw in search_keywords) or \
                                    any(p in req.content for p in ["？", "?"]) and len(req.content) < 40

                        stream_params = {
                            "model": QWEN_MODEL,
                            "messages": messages,
                            "result_format": "message",
                            "max_tokens": 600,
                            "temperature": 0.9,
                            "top_p": 0.92,
                            "stream": True,
                            "incremental_output": True,
                        }
                        # 启用联网搜索获取实时信息
                        if need_search:
                            stream_params["enable_search"] = True

                        responses = call_qwen_stream_with_failover(**stream_params)
                        for resp in responses:
                            if isinstance(resp, dict) and resp.get("__failover__"):
                                full_reply = ""
                                reset_data = json.dumps({"reset": True, "reason": resp.get("reason", "")}, ensure_ascii=False)
                                yield f"event: reset\ndata: {reset_data}\n\n"
                                continue
                            if resp.status_code == 200 and resp.output and resp.output.choices:
                                chunk = resp.output.choices[0].message.content
                                if chunk:
                                    chunk = to_simplified(chunk)
                                    full_reply += chunk
                                    data = json.dumps({"content": chunk, "done": False}, ensure_ascii=False)
                                    yield f"data: {data}\n\n"
                                    ai_success = True
                    if not ai_success:
                        fallback = _build_fallback_reply(req.content, recommendations)
                        for i in range(0, len(fallback), 2):
                            chunk = fallback[i:i+2]
                            full_reply += chunk
                            data = json.dumps({"content": chunk, "done": False}, ensure_ascii=False)
                            yield f"data: {data}\n\n"
                            time.sleep(0.02)
                    yield f"data: {json.dumps({'done': True}, ensure_ascii=False)}\n\n"
                except Exception as e:
                    print(f"[日常陪伴流式] 异常: {e}")
                    if not full_reply:
                        fallback = _build_fallback_reply(req.content, recommendations)
                        for i in range(0, len(fallback), 2):
                            chunk = fallback[i:i+2]
                            full_reply += chunk
                            data = json.dumps({"content": chunk, "done": False}, ensure_ascii=False)
                            yield f"data: {data}\n\n"
                            time.sleep(0.02)
                    yield f"data: {json.dumps({'done': True}, ensure_ascii=False)}\n\n"
            finally:
                if full_reply:
                    try:
                        with SessionLocal() as local_db:
                            recs_json = json.dumps(recs_payload, ensure_ascii=False) if recs_payload else ""
                            local_db.add(FriendChatRecordDB(user_id=user_id, role="ai", content=full_reply, recommendations=recs_json))
                            local_db.commit()
                    except Exception: pass
        return StreamingResponse(event_stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/treehole/chat/friend/history/{user_id}", summary="获取日常陪伴聊天历史")
    def get_friend_chat_history(user_id: int, db: Session = Depends(get_db), current_user=Depends(_get_optional_user_dep())):
        _verify_treehole_owner(user_id, current_user, db)
        records = db.query(FriendChatRecordDB).filter(FriendChatRecordDB.user_id == user_id).order_by(FriendChatRecordDB.id.desc()).limit(50).all()
        history = []
        for r in records:
            item = {"role": r.role, "content": r.content, "time": r.create_time.isoformat() if r.create_time else ""}
            recs_raw = getattr(r, "recommendations", "") or ""
            if recs_raw:
                try: item["recommendations"] = json.loads(recs_raw)
                except Exception: item["recommendations"] = []
            else: item["recommendations"] = []
            history.append(item)
        return {"history": history}

    @app.get("/interest/recommend", summary="搜索兴趣推荐内容")
    def search_interest(q: str = Query(default="", max_length=100), category: str = Query(default="", max_length=50), top_k: int = Query(default=10, ge=1, le=50), db: Session = Depends(get_db), current_user=Depends(_get_optional_user_dep())):
        if q: results = retrieve_interest_rag(q, top_k=top_k)
        else:
            try:
                with SessionLocal() as s:
                    query = s.query(InterestKB)
                    if category: query = query.filter(InterestKB.category == category)
                    items = query.order_by(InterestKB.rating.desc()).limit(top_k).all()
                    results = [{"id": item.id, "category": item.category, "subcategory": item.subcategory or "", "title": item.title, "tags": json.loads(item.tags) if item.tags else [], "summary": item.summary or "", "why_recommend": item.why_recommend or "", "rating": item.rating or 0, "mood_tags": json.loads(item.mood_tags) if item.mood_tags else []} for item in items]
            except Exception: results = []
        if category and results: results = [r for r in results if r.get("category") == category]
        return {"results": results, "total": len(results)}

    @app.get("/interest/categories", summary="获取兴趣分类列表")
    def get_interest_categories():
        try:
            from interest_kb_data import get_interest_categories as _get_cats, get_interest_subcategories
            cats = _get_cats()
            result = [{"category": cat, "subcategories": [s["subcategory"] for s in get_interest_subcategories(cat)]} for cat in cats]
            return {"categories": result}
        except Exception: return {"categories": []}

    @app.post("/interest/reload", summary="手动热重载兴趣知识库")
    def reload_interest_kb(force: bool = Query(default=True), current_user=Depends(_require_staff())):
        return _reload_interest_kb(force=force)

    @app.get("/interest/stats", summary="获取兴趣知识库统计信息")
    def interest_stats():
        try:
            with SessionLocal() as s:
                total = s.query(InterestKB).count()
                emb_count = s.query(InterestKBEmbedding).count()
                cats = {}
                for it in s.query(InterestKB).all(): cats[it.category] = cats.get(it.category, 0) + 1
                return {"total": total, "embeddings": emb_count, "missing_embeddings": total - emb_count, "categories": cats}
        except Exception as e:
            logger.exception("获取兴趣知识库统计失败")
            return {"error": "查询失败，请稍后重试"}

    @app.get("/counselor/crisis-alerts", summary="查询危机预警列表（辅导员）")
    def get_crisis_alerts(is_read: Optional[int] = None, level: Optional[str] = None, db: Session = Depends(get_db), current_user=Depends(_require_staff())):
        query = db.query(CrisisAlertDB).order_by(CrisisAlertDB.create_time.desc())
        if is_read is not None: query = query.filter(CrisisAlertDB.is_read == is_read)
        if level: query = query.filter(CrisisAlertDB.alert_level == level)
        alerts = query.limit(100).all()
        result = []
        for a in alerts:
            user = db.query(UserDB).filter(UserDB.id == a.user_id).first()
            result.append({"alert_id": a.id, "user_id": a.user_id, "student_name": user.name if user else "未知", "student_username": user.username if user else "", "alert_level": a.alert_level, "alert_type": a.alert_type, "alert_summary": a.alert_summary, "is_read": a.is_read, "create_time": a.create_time.isoformat() if a.create_time else ""})
        return {"alerts": result, "total": len(result)}

    @app.post("/counselor/crisis-alert/{alert_id}/read", summary="标记预警为已读")
    def mark_alert_read(alert_id: int, db: Session = Depends(get_db), current_user=Depends(_require_staff())):
        alert = db.query(CrisisAlertDB).filter(CrisisAlertDB.id == alert_id).first()
        if not alert: raise HTTPException(404, detail="预警记录不存在")
        alert.is_read = 1
        db.commit()
        return {"msg": "已标记为已读"}

    @app.get("/counselor/crisis-stats", summary="危机预警统计")
    def get_counselor_crisis_stats(db: Session = Depends(get_db), current_user=Depends(_require_staff())):
        total = db.query(CrisisAlertDB).count()
        unread = db.query(CrisisAlertDB).filter(CrisisAlertDB.is_read == 0).count()
        high = db.query(CrisisAlertDB).filter(CrisisAlertDB.alert_level == "high").count()
        moderate = db.query(CrisisAlertDB).filter(CrisisAlertDB.alert_level == "moderate").count()
        today_start = datetime.combine(date.today(), datetime.min.time())
        today = db.query(CrisisAlertDB).filter(CrisisAlertDB.create_time >= today_start).count()
        return {"total": total, "unread": unread, "high_risk": high, "moderate_risk": moderate, "today": today}

    # ==================== 知识库管理 ====================
    @app.get("/kb/list", summary="获取知识库列表")
    def list_kb_items(category: Optional[str] = None, limit: int = 50, offset: int = 0, db: Session = Depends(get_coach_db), current_user=Depends(_get_optional_user_dep())):
        from coach_main import PsychologyKB
        query = db.query(PsychologyKB)
        if category: query = query.filter(PsychologyKB.category == category)
        total = query.count()
        items = query.order_by(PsychologyKB.id.desc()).offset(offset).limit(limit).all()
        return {"total": total, "items": [{"id": item.id, "category": item.category, "subcategory": item.subcategory, "title": item.title, "summary": item.summary or "", "brief": item.brief or "", "source": item.source or "", "update_time": item.update_time.strftime("%Y-%m-%d %H:%M:%S") if item.update_time else ""} for item in items]}

    @app.get("/kb/item/{kb_id}", summary="获取单条知识库详情")
    def get_kb_item(kb_id: int, db: Session = Depends(get_coach_db), current_user=Depends(_get_optional_user_dep())):
        from coach_main import PsychologyKB
        item = db.query(PsychologyKB).filter(PsychologyKB.id == kb_id).first()
        if not item: raise HTTPException(404, detail="知识库条目不存在")
        return {"id": item.id, "category": item.category, "subcategory": item.subcategory, "title": item.title, "content": item.content, "summary": item.summary or "", "brief": item.brief or "", "key_points": item.key_points or "", "source": item.source or "", "update_time": item.update_time.strftime("%Y-%m-%d %H:%M:%S") if item.update_time else ""}

    @app.post("/kb/add", summary="添加知识库条目")
    def add_kb_item(data: KBItemCreate, db: Session = Depends(get_coach_db), current_user=Depends(_require_staff())):
        from coach_main import PsychologyKB, PsychologyKBEmbedding
        if not data.title or not data.title.strip(): raise HTTPException(400, detail="标题不能为空")
        if not data.content or not data.content.strip(): raise HTTPException(400, detail="内容不能为空")
        new_item = PsychologyKB(category=data.category, subcategory=data.subcategory, title=data.title.strip(), content=data.content.strip(), summary=data.summary.strip() if data.summary else "", brief=data.brief.strip() if data.brief else "", key_points=data.key_points.strip() if data.key_points else "", source=data.source.strip() if data.source else "")
        db.add(new_item)
        db.commit()
        db.refresh(new_item)
        if DASHSCOPE_AVAILABLE:
            try:
                embed_text = f"{new_item.title} {new_item.summary or ''} {new_item.content or ''}"
                vectors = _kb_embed_texts([embed_text])
                if vectors:
                    db.add(PsychologyKBEmbedding(kb_id=new_item.id, embedding=json.dumps(vectors[0]), model_name=EMBEDDING_MODEL))
                    db.commit()
            except Exception: pass
        return {"kb_id": new_item.id, "msg": "添加成功"}

    @app.put("/kb/update/{kb_id}", summary="更新知识库条目")
    def update_kb_item(kb_id: int, data: KBItemUpdate, db: Session = Depends(get_coach_db), current_user=Depends(_require_staff())):
        from coach_main import PsychologyKB, PsychologyKBEmbedding
        item = db.query(PsychologyKB).filter(PsychologyKB.id == kb_id).first()
        if not item: raise HTTPException(404, detail="知识库条目不存在")
        content_changed = False
        if data.category is not None: item.category = data.category
        if data.subcategory is not None: item.subcategory = data.subcategory
        if data.title is not None:
            if not data.title.strip(): raise HTTPException(400, detail="标题不能为空")
            item.title = data.title.strip()
            content_changed = True
        if data.content is not None:
            if not data.content.strip(): raise HTTPException(400, detail="内容不能为空")
            item.content = data.content.strip()
            content_changed = True
        if data.summary is not None: item.summary = data.summary.strip(); content_changed = True
        if data.brief is not None: item.brief = data.brief.strip()
        if data.key_points is not None: item.key_points = data.key_points.strip()
        if data.source is not None: item.source = data.source.strip()
        db.commit()
        if content_changed and DASHSCOPE_AVAILABLE:
            try:
                embed_text = f"{item.title} {item.summary or ''} {item.content or ''}"
                vectors = _kb_embed_texts([embed_text])
                if vectors:
                    existing_emb = db.query(PsychologyKBEmbedding).filter(PsychologyKBEmbedding.kb_id == kb_id).first()
                    if existing_emb: existing_emb.embedding = json.dumps(vectors[0]); existing_emb.model_name = EMBEDDING_MODEL
                    else: db.add(PsychologyKBEmbedding(kb_id=kb_id, embedding=json.dumps(vectors[0]), model_name=EMBEDDING_MODEL))
                    db.commit()
            except Exception: pass
        return {"msg": "更新成功"}

    @app.delete("/kb/delete/{kb_id}", summary="删除知识库条目")
    def delete_kb_item(kb_id: int, db: Session = Depends(get_coach_db), current_user=Depends(_require_staff())):
        from coach_main import PsychologyKB, PsychologyKBEmbedding
        item = db.query(PsychologyKB).filter(PsychologyKB.id == kb_id).first()
        if not item: raise HTTPException(404, detail="知识库条目不存在")
        embedding = db.query(PsychologyKBEmbedding).filter(PsychologyKBEmbedding.kb_id == kb_id).first()
        if embedding: db.delete(embedding)
        db.delete(item)
        db.commit()
        return {"msg": "删除成功"}

    @app.post("/kb/rebuild-embeddings", summary="重建所有知识库向量嵌入")
    def rebuild_all_embeddings(db: Session = Depends(get_coach_db), current_user=Depends(_require_staff())):
        from coach_main import PsychologyKB, PsychologyKBEmbedding
        if not DASHSCOPE_AVAILABLE: raise HTTPException(503, detail="DashScope API 不可用")
        items = db.query(PsychologyKB).all()
        success_count = fail_count = 0
        for item in items:
            try:
                embed_text = f"{item.title} {item.summary or ''} {item.content or ''}"
                vectors = _kb_embed_texts([embed_text])
                if vectors:
                    existing_emb = db.query(PsychologyKBEmbedding).filter(PsychologyKBEmbedding.kb_id == item.id).first()
                    if existing_emb: existing_emb.embedding = json.dumps(vectors[0]); existing_emb.model_name = EMBEDDING_MODEL
                    else: db.add(PsychologyKBEmbedding(kb_id=item.id, embedding=json.dumps(vectors[0]), model_name=EMBEDDING_MODEL))
                    success_count += 1
            except Exception: fail_count += 1
        db.commit()
        return {"success": success_count, "failed": fail_count, "msg": "重建完成"}

    # ==================== ASR 语音识别 ====================
    @app.post("/api/asr", summary="语音识别（DashScope Paraformer）")
    @app.post("/asr", summary="语音识别（DashScope Paraformer，兼容前端旧路径）")
    async def asr_endpoint(audio: UploadFile = File(...)):
        if not DASHSCOPE_AVAILABLE: raise HTTPException(503, detail="DashScope 未配置")
        audio_bytes = await audio.read()
        if len(audio_bytes) < 1000: return {"text": "", "status": "empty", "message": "音频太短"}
        if len(audio_bytes) > 5 * 1024 * 1024: return {"text": "", "status": "too_large", "message": "音频超过 5MB"}
        mime = (audio.content_type or "").lower()
        if "wav" in mime: audio_format, file_suffix = "wav", ".wav"
        elif "mpeg" in mime or "mp3" in mime: audio_format, file_suffix = "mp3", ".mp3"
        elif "opus" in mime or "ogg" in mime: audio_format, file_suffix = "opus", ".opus"
        elif "aac" in mime or "mp4" in mime: audio_format, file_suffix = "aac", ".aac"
        else: audio_format, file_suffix = "opus", ".webm"
        # __file__ 在 xinlinghuoban/routes.py，需要向上两级到 python/ 目录
        tmp_dir = os.path.join(os.path.dirname(__file__), "..", "..", "tmp_audio")
        os.makedirs(tmp_dir, exist_ok=True)
        tmp_path = os.path.abspath(os.path.join(tmp_dir, f"asr_{int(time.time() * 1000)}{file_suffix}"))
        with open(tmp_path, "wb") as f: f.write(audio_bytes)
        try:
            from dashscope.audio.asr import Recognition
        except ImportError:
            os.remove(tmp_path)
            raise HTTPException(500, detail="dashscope.audio.asr 模块未安装")
        recognition = Recognition(model="paraformer-realtime-v2", callback=None, format=audio_format, sample_rate=16000, language_hints=["zh", "en"])
        try:
            result = recognition.call(tmp_path)
        except Exception as e:
            if os.path.exists(tmp_path): os.remove(tmp_path)
            raise HTTPException(500, detail=f"语音识别服务异常: {e}")
        finally:
            if os.path.exists(tmp_path):
                try: os.remove(tmp_path)
                except OSError: pass
        if result.status_code == 200:
            sentences = (result.output or {}).get("sentences") or []
            text = "".join([s.get("text", "") for s in sentences if isinstance(s, dict)]).strip()
            if not text: return {"text": "", "status": "no_speech", "message": "未识别到语音内容"}
            return {"text": text, "status": "ok"}
        else:
            return {"text": "", "status": "error", "message": getattr(result, "message", "识别失败")}

    # ==================== 对话反馈 ====================
    class FeedbackReq(BaseModel):
        user_id: int
        session_id: Optional[int] = None
        message_id: Optional[int] = None
        rating: str = Field(..., pattern="^(helpful|neutral|not_helpful)$")
        category: Optional[str] = None
        comment: Optional[str] = Field(None, max_length=500)

    @app.post("/treehole/feedback", summary="提交对话反馈")
    def submit_feedback(req: FeedbackReq, current_user = Depends(_require_auth()), db: Session = Depends(get_db)):
        # 校验 user_id 与当前用户一致
        if current_user is not None and current_user.id != req.user_id:
            if current_user.role not in (Role.COUNSELOR, Role.TEACHER):
                raise HTTPException(403, "无权为其他用户提交反馈")
        feedback = ChatFeedbackDB(
            user_id=req.user_id,
            session_id=req.session_id,
            message_id=req.message_id,
            rating=req.rating,
            category=req.category,
            comment=req.comment
        )
        db.add(feedback)
        db.commit()
        return {"status": "ok", "message": "感谢你的反馈！"}

    @app.get("/treehole/feedback/stats/{user_id}", summary="获取用户反馈统计")
    def get_user_feedback_stats(user_id: int, current_user = Depends(_require_auth()), db: Session = Depends(get_db)):
        # 校验权限：只能查看自己的反馈统计
        if current_user is not None and current_user.id != user_id:
            if current_user.role not in (Role.COUNSELOR, Role.TEACHER):
                raise HTTPException(403, "无权查看其他用户的反馈统计")
        from sqlalchemy import func
        total = db.query(func.count(ChatFeedbackDB.id)).filter(ChatFeedbackDB.user_id == user_id).scalar() or 0
        helpful = db.query(func.count(ChatFeedbackDB.id)).filter(ChatFeedbackDB.user_id == user_id, ChatFeedbackDB.rating == "helpful").scalar() or 0
        neutral = db.query(func.count(ChatFeedbackDB.id)).filter(ChatFeedbackDB.user_id == user_id, ChatFeedbackDB.rating == "neutral").scalar() or 0
        not_helpful = db.query(func.count(ChatFeedbackDB.id)).filter(ChatFeedbackDB.user_id == user_id, ChatFeedbackDB.rating == "not_helpful").scalar() or 0
        return {
            "total": total,
            "helpful": helpful,
            "neutral": neutral,
            "not_helpful": not_helpful,
            "helpful_rate": round(helpful / total * 100, 1) if total > 0 else 0
        }

    # ==================== 平台效果统计API ====================
    @app.get("/admin/stats/overview", summary="平台效果概览统计")
    def get_platform_stats(current_user = Depends(_require_staff()), db: Session = Depends(get_db)):
        """获取平台整体使用数据（仅辅导员/教师可访问）"""
        from sqlalchemy import func
        now = datetime.now()
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        week_ago = now - timedelta(days=7)
        month_ago = now - timedelta(days=30)
        
        # 日活用户数（当日有聊天记录的去重用户数，通过session_id关联user_id）
        dau = db.query(func.count(func.distinct(ChatSessionDB.user_id))).join(
            ChatRecordDB, ChatRecordDB.session_id == ChatSessionDB.id
        ).filter(
            ChatRecordDB.create_time >= today_start
        ).scalar() or 0
        
        # 周活用户数（近7天有聊天记录的去重用户数）
        wau = db.query(func.count(func.distinct(ChatSessionDB.user_id))).join(
            ChatRecordDB, ChatRecordDB.session_id == ChatSessionDB.id
        ).filter(
            ChatRecordDB.create_time >= week_ago
        ).scalar() or 0
        
        # 月活用户数（近30天有聊天记录的去重用户数）
        mau = db.query(func.count(func.distinct(ChatSessionDB.user_id))).join(
            ChatRecordDB, ChatRecordDB.session_id == ChatSessionDB.id
        ).filter(
            ChatRecordDB.create_time >= month_ago
        ).scalar() or 0
        
        # 总对话量
        total_chats = db.query(func.count(ChatRecordDB.id)).scalar() or 0
        
        # 今日新增对话
        today_chats = db.query(func.count(ChatRecordDB.id)).filter(
            ChatRecordDB.create_time >= today_start
        ).scalar() or 0
        
        # 总会话数
        total_sessions = db.query(func.count(ChatSessionDB.id)).scalar() or 0
        
        # 情绪打卡统计
        total_moods = db.query(func.count(MoodRecord.id)).scalar() or 0
        avg_mood_score = db.query(func.avg(MoodRecord.score)).scalar() or 0
        avg_mood_score = round(avg_mood_score, 1)
        
        # 预警统计
        total_crisis = db.query(func.count(CrisisAlertDB.id)).scalar() or 0
        pending_crisis = db.query(func.count(CrisisAlertDB.id)).filter(
            CrisisAlertDB.status == "pending"
        ).scalar() or 0
        high_level_crisis = db.query(func.count(CrisisAlertDB.id)).filter(
            CrisisAlertDB.alert_level == "high"
        ).scalar() or 0
        
        # 搜题统计
        total_photos = db.query(func.count(PhotoSearchHistory.id)).scalar() or 0
        
        # 反馈统计
        total_feedback = db.query(func.count(ChatFeedbackDB.id)).scalar() or 0
        helpful_feedback = db.query(func.count(ChatFeedbackDB.id)).filter(
            ChatFeedbackDB.rating == "helpful"
        ).scalar() or 0
        
        return {
            "active_users": {
                "dau": dau,
                "wau": wau,
                "mau": mau
            },
            "chats": {
                "total": total_chats,
                "today": today_chats,
                "total_sessions": total_sessions
            },
            "mood": {
                "total_checkins": total_moods,
                "avg_score": avg_mood_score
            },
            "crisis": {
                "total": total_crisis,
                "pending": pending_crisis,
                "high_level": high_level_crisis
            },
            "photo_search": {
                "total": total_photos
            },
            "feedback": {
                "total": total_feedback,
                "helpful": helpful_feedback,
                "helpful_rate": round(helpful_feedback / total_feedback * 100, 1) if total_feedback > 0 else 0
            },
            "generated_at": now.isoformat()
        }

    # ==================== 情绪日记（书写疗法） ====================
    class DiaryCreateReq(BaseModel):
        user_id: int
        content: str = Field(..., min_length=1, max_length=2000, description="日记内容")
        mood_emoji: str = Field(default="😐", description="心情表情")
        mood_intensity: int = Field(default=5, ge=1, le=10, description="情绪强度1-10")
        tags: str = Field(default="", max_length=100, description="标签，逗号分隔")

    @app.post("/diary/new", summary="创建新的情绪日记")
    def create_diary(req: DiaryCreateReq, current_user=Depends(_get_optional_user_dep())):
        """创建日记并异步触发AI分析"""
        try:
            with SessionLocal() as db:
                _verify_diary_owner(req.user_id, current_user, db)

                # 创建日记记录
                diary = EmotionDiaryDB(
                    user_id=req.user_id,
                    content=req.content.strip(),
                    word_count=len(req.content.strip()),
                    mood_emoji=req.mood_emoji,
                    mood_intensity=req.mood_intensity,
                    tags=req.tags,
                    is_analyzed=0
                )
                db.add(diary)
                db.commit()
                db.refresh(diary)

                # 异步触发AI分析（不阻塞响应）
                import threading
                def _async_analyze():
                    try:
                        from .utils import analyze_diary_with_ai
                        result = analyze_diary_with_ai(
                            content=req.content,
                            mood_emoji=req.mood_emoji,
                            mood_intensity=req.mood_intensity,
                            tags=req.tags
                        )
                        if not result.get("error"):
                            with SessionLocal() as db2:
                                d = db2.query(EmotionDiaryDB).get(diary.id)
                                if d:
                                    d.ai_insight = result.get("emotions_detected", "")
                                    d.ai_emotions_detected = result.get("emotions_detected", "")
                                    d.ai_thought_patterns = result.get("thought_patterns", "")
                                    d.ai_suggestions = result.get("suggestions", "")
                                    d.ai_strengths = result.get("strengths", "")
                                    d.ai_tomorrow_prompt = result.get("tomorrow_prompt", "")
                                    d.is_analyzed = 1
                                    d.analysis_time = datetime.utcnow()
                                    db2.commit()

                        # 危机检测（仅推送脱敏风险标签，不流转日记原文）
                        if result.get("crisis_detected") and req.user_id:
                            try:
                                with SessionLocal() as db3:
                                    create_crisis_alert(db3, req.user_id, "moderate", "日记危机信号")
                            except Exception as ce:
                                print(f"[情绪日记] 危机预警创建失败: {ce}")

                    except Exception as e:
                        print(f"[情绪日记] 异步分析异常: {e}")

                threading.Thread(target=_async_analyze, daemon=True).start()

                return {
                    "status": "ok",
                    "diary_id": diary.id,
                    "message": "日记已保存，AI正在分析中..."
                }

        except HTTPException: raise
        except Exception as e:
            logger.exception("创建情绪日记失败")
            raise HTTPException(500, detail=f"保存失败: {str(e)}")

    @app.get("/diary/list/{user_id}", summary="获取用户的日记列表")
    def list_diaries(user_id: int, limit: int = 20, offset: int = 0, current_user=Depends(_get_optional_user_dep())):
        """获取日记列表（含AI分析状态）"""
        try:
            with SessionLocal() as db:
                _verify_diary_owner(user_id, current_user, db)

                query = db.query(EmotionDiaryDB).filter(
                    EmotionDiaryDB.user_id == user_id
                ).order_by(EmotionDiaryDB.created_at.desc())

                total = query.count()
                items = query.offset(offset).limit(limit).all()

                return {
                    "total": total,
                    "limit": limit,
                    "offset": offset,
                    "items": [
                        {
                            "id": item.id,
                            "content_preview": (item.content or "")[:80] + ("..." if len(item.content or "") > 80 else ""),
                            "mood_emoji": item.mood_emoji,
                            "mood_intensity": item.mood_intensity,
                            "tags": item.tags,
                            "word_count": item.word_count,
                            "is_analyzed": bool(item.is_analyzed),
                            "created_at": item.created_at.strftime("%Y-%m-%d %H:%M") if item.created_at else ""
                        }
                        for item in items
                    ]
                }
        except HTTPException: raise
        except Exception as e:
            logger.exception("查询日记列表失败")
            raise HTTPException(500, detail="查询失败")

    @app.get("/diary/stats/monthly/{user_id}", summary="获取月度日记统计")
    def get_monthly_stats(user_id: int, year: int = Query(...), month: int = Query(..., ge=1, le=12), current_user=Depends(_get_optional_user_dep())):
        """获取月度统计数据（趋势、标签、连续天数等）"""
        try:
            with SessionLocal() as db:
                _verify_diary_owner(user_id, current_user, db)

            from .utils import get_monthly_diary_stats
            stats = get_monthly_diary_stats(user_id, year, month)
            return stats

        except HTTPException: raise
        except Exception as e:
            logger.exception("获取月度统计失败")
            raise HTTPException(500, detail="获取统计失败")

    @app.get("/diary/prompts", summary="获取日记写作提示")
    def get_daily_prompts():
        """返回每日轮换的写作提示"""
        from .utils import get_diary_prompts
        import random
        prompts = get_diary_prompts()
        return {"prompts": prompts, "today_prompt": random.choice(prompts)}

    @app.get("/diary/{diary_id}", summary="获取单篇日记详情及AI分析")
    def get_diary_detail(diary_id: int, current_user=Depends(_get_optional_user_dep())):
        """获取完整日记内容和AI分析结果"""
        try:
            with SessionLocal() as db:
                diary = db.query(EmotionDiaryDB).get(diary_id)
                if not diary: raise HTTPException(404, detail="日记不存在")
                _verify_diary_owner(diary.user_id, current_user, db)

                return {
                    "id": diary.id,
                    "content": diary.content,
                    "word_count": diary.word_count,
                    "mood_emoji": diary.mood_emoji,
                    "mood_intensity": diary.mood_intensity,
                    "tags": diary.tags,
                    "is_analyzed": bool(diary.is_analyzed),
                    "analysis_time": diary.analysis_time.strftime("%Y-%m-%d %H:%M") if diary.analysis_time else None,
                    "ai_analysis": {
                        "emotions_detected": diary.ai_emotions_detected,
                        "thought_patterns": diary.ai_thought_patterns,
                        "suggestions": diary.ai_suggestions,
                        "strengths": diary.ai_strengths,
                        "tomorrow_prompt": diary.ai_tomorrow_prompt,
                        "insight_summary": diary.ai_insight[:200] + "..." if len(diary.ai_insight or "") > 200 else diary.ai_insight
                    } if diary.is_analyzed else None,
                    "created_at": diary.created_at.strftime("%Y-%m-%d %H:%M") if diary.created_at else "",
                    "updated_at": diary.updated_at.strftime("%Y-%m-%d %H:%M") if diary.updated_at else ""
                }
        except HTTPException: raise
        except Exception as e:
            logger.exception("查询日记详情失败")
            raise HTTPException(500, detail="查询失败")

    @app.delete("/diary/{diary_id}", summary="删除一篇日记")
    def delete_diary(diary_id: int, current_user=Depends(_get_optional_user_dep())):
        """删除日记"""
        try:
            with SessionLocal() as db:
                diary = db.query(EmotionDiaryDB).get(diary_id)
                if not diary: raise HTTPException(404, detail="日记不存在")
                _verify_diary_owner(diary.user_id, current_user, db)
                db.delete(diary)
                db.commit()
                return {"status": "ok", "message": "删除成功"}
        except HTTPException: raise
        except Exception as e:
            logger.exception("删除日记失败")
            raise HTTPException(500, detail="删除失败")

    @app.post("/diary/{diary_id}/reanalyze", summary="重新分析日记")
    def reanalyze_diary(diary_id: int, current_user=Depends(_get_optional_user_dep())):
        """重新触发AI分析（如果之前分析失败或想更新）"""
        try:
            with SessionLocal() as db:
                diary = db.query(EmotionDiaryDB).get(diary_id)
                if not diary: raise HTTPException(404, detail="日记不存在")
                _verify_diary_owner(diary.user_id, current_user, db)

                from .utils import analyze_diary_with_ai
                result = analyze_diary_with_ai(
                    content=diary.content,
                    mood_emoji=diary.mood_emoji or "😐",
                    mood_intensity=diary.mood_intensity or 5,
                    tags=diary.tags or ""
                )

                if result.get("error"):
                    return {"status": "error", "message": f"分析失败: {result.get('error')}"}

                diary.ai_insight = result.get("emotions_detected", "")
                diary.ai_emotions_detected = result.get("emotions_detected", "")
                diary.ai_thought_patterns = result.get("thought_patterns", "")
                diary.ai_suggestions = result.get("suggestions", "")
                diary.ai_strengths = result.get("strengths", "")
                diary.ai_tomorrow_prompt = result.get("tomorrow_prompt", "")
                diary.is_analyzed = 1
                diary.analysis_time = datetime.utcnow()
                db.commit()

                return {"status": "ok", "message": "分析完成"}

        except HTTPException: raise
        except Exception as e:
            logger.exception("重新分析日记失败")
            raise HTTPException(500, detail="分析失败")
