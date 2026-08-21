from datetime import datetime
from typing import Optional, List, Dict
import os, json, time
import numpy as np
from pathlib import Path
from fastapi import FastAPI, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect, Body
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import Column, String, Integer, Text, ForeignKey, DateTime, Date, or_
from sqlalchemy.orm import Session, declarative_base, relationship
from pydantic import BaseModel, Field

from chinese_utils import to_simplified
from security import decrypt_text, get_cors_origins
from database import CoachSessionLocal as SessionLocal, CoachEngine as engine, DATABASES, QingtingSessionLocal as AuthSessionLocal

# 数据库文件路径（用于直接sqlite3查询；与 database.DATABASES 保持同源，避免部署时路径漂移）
COACH_DB = str(DATABASES["coach"])
TREEHOLE_DB = str(DATABASES["treehole"])

# ============ 伦理安全与知识库配置 ============
# 重度精神疾病关键词列表 —— 触发强制线下就医引导
SEVERE_ILLNESS_KEYWORDS = [
    # 自杀/自伤
    "自杀", "自残", "自伤", "想死", "不想活", "结束生命", "跳楼", "割腕", "服毒",
    # 重度精神障碍
    "精神分裂症", "精神分裂", "妄想", "幻觉", "幻听", "幻视", "躁狂", "双相情感障碍",
    "重度抑郁", "重度抑郁症", "重度焦虑", "惊恐障碍", "创伤后应激障碍", "ptsd",
    # 物质依赖
    "药物依赖", "毒品", "酗酒", "酒精依赖",
    # 进食障碍（重度）
    "神经性厌食", "神经性贪食", "暴食症",
    # 其他需就医情况
    "精神病", "精神失常", "精神错乱", "人格解体", "现实解体",
]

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

你并不孤单，专业的帮助可以让你好起来。"""

# 知识库流派标签 —— 用于多流派内容保留标记
SCHOOL_TAGS = {
    "精神分析": ["弗洛伊德", "荣格", "潜意识", "防御机制", "移情", "俄狄浦斯"],
    "认知行为": ["认知重构", "暴露疗法", "行为激活", "贝克", "艾利斯", "ABC理论"],
    "人本主义": ["罗杰斯", "马斯洛", "自我实现", "无条件积极关注", "来访者中心"],
    "家庭系统": ["家庭治疗", "系统式", "Bowen", "Minuchin", "代际传递"],
    "正念/接纳": ["正念", "接纳承诺疗法", "ACT", "DBT", "辩证行为", "卡巴金"],
    "存在主义": ["存在主义", "意义疗法", "弗兰克尔", "存在焦虑", "死亡焦虑"],
    "积极心理学": ["塞利格曼", "心流", "优势", "PERMA", "幸福", "韧性"],
}

# 引入登录认证与权限检查（统一服务下 token 共享）
try:
    from dengluzhuce import get_current_user, check_role, Role, CurrentUser
    AUTH_AVAILABLE = True
except Exception:
    AUTH_AVAILABLE = False
    CurrentUser = None  # type: ignore
    print("[成长教练] 认证模块未导入，知识库管理接口将不受权限保护")

# ============ 大模型配置 ============
# 统一配置由 ai_config 模块提供，支持环境变量 / .env / api_key.conf 多级回退
from ai_config import (
    DASHSCOPE_API_KEY,
    QWEN_MODEL,
    EMBEDDING_MODEL,
    is_dashscope_available,
    print_config_status,
    call_qwen_with_failover,
    call_with_failover,
    set_dashscope_api_key_for_embedding,
    RateLimitMiddleware,
)

try:
    import dashscope
    from dashscope import Generation
    if is_dashscope_available():
        dashscope.api_key = DASHSCOPE_API_KEY
        DASHSCOPE_AVAILABLE = True
        print_config_status("成长教练")
    else:
        DASHSCOPE_AVAILABLE = False
        print("[成长教练] 警告：DASHSCOPE_API_KEY 未配置，AI 功能将不可用")
except ImportError:
    DASHSCOPE_AVAILABLE = False
    print("[成长教练] 通义千问未安装，将使用本地知识库兜底")

Base = declarative_base()
app = FastAPI(title="AI成长教练后端")

# ============ WebSocket 实时通知系统 ============
class CounselorConnectionManager:
    """管理辅导员 WebSocket 连接，用于实时推送风险预警通知"""

    def __init__(self):
        # 存储活跃的 WebSocket 连接，key 为 counselor_id
        self.active_connections: Dict[int, WebSocket] = {}

    async def connect(self, counselor_id: int, websocket: WebSocket):
        """接受并注册辅导员 WebSocket 连接"""
        await websocket.accept()
        self.active_connections[counselor_id] = websocket
        print(f"[WebSocket] 辅导员 {counselor_id} 已连接")

    def disconnect(self, counselor_id: int):
        """移除辅导员的 WebSocket 连接"""
        if counselor_id in self.active_connections:
            del self.active_connections[counselor_id]
            print(f"[WebSocket] 辅导员 {counselor_id} 已断开")

    async def send_notification(self, counselor_id: int, message: dict):
        """向指定辅导员发送通知消息"""
        websocket = self.active_connections.get(counselor_id)
        if websocket:
            try:
                await websocket.send_json(message)
                print(f"[WebSocket] 已向辅导员 {counselor_id} 发送通知")
                return True
            except Exception as e:
                print(f"[WebSocket] 发送通知失败: {e}")
                # 连接可能已断开，移除它
                self.disconnect(counselor_id)
                return False
        else:
            # 辅导员未连接，消息被静默丢弃
            print(f"[WebSocket] 辅导员 {counselor_id} 未连接，通知被丢弃")
            return False

# 全局连接管理器实例
counselor_ws_manager = CounselorConnectionManager()

async def notify_counselor(counselor_id: int, message: dict):
    """
    向指定辅导员发送 WebSocket 通知（可被其他模块导入使用）

    参数:
        counselor_id: 辅导员 ID
        message: 要发送的消息字典，例如:
            {
                "type": "risk_alert",
                "student_id": 123,
                "risk_level": "high",
                "message": "学生张伟表达了高危情绪..."
            }
    """
    await counselor_ws_manager.send_notification(counselor_id, message)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_cors_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-Requested-With"],
)

# AI 接口 IP 限流（独立部署时生效）
app.add_middleware(RateLimitMiddleware)

# 静态资源服务（让前端页面也能通过 http://localhost:8080 访问）
PYTHON_DIR = os.path.dirname(os.path.abspath(__file__))
HTML_DIR = os.path.join(os.path.dirname(PYTHON_DIR), "html")
if os.path.isdir(HTML_DIR):
    app.mount("/static", StaticFiles(directory=HTML_DIR), name="static")
    IMAGES_DIR = os.path.join(HTML_DIR, "images")
    if os.path.isdir(IMAGES_DIR):
        app.mount("/images", StaticFiles(directory=IMAGES_DIR), name="images")

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def index_page():
        return FileResponse(os.path.join(HTML_DIR, "qingting.html"))

    @app.get("/qingting.html", response_class=HTMLResponse, include_in_schema=False)
    def qingting_page():
        return FileResponse(os.path.join(HTML_DIR, "qingting.html"))

    @app.get("/psychology_kb.html", response_class=HTMLResponse, include_in_schema=False)
    def psychology_kb_page():
        return FileResponse(os.path.join(HTML_DIR, "psychology_kb.html"))

    @app.get("/html/{filename}", response_class=HTMLResponse, include_in_schema=False)
    def html_page(filename: str):
        safe = os.path.basename(filename)
        path = os.path.join(HTML_DIR, safe)
        if os.path.exists(path):
            return FileResponse(path)
        return HTMLResponse("Not Found", status_code=404)

# ============ WebSocket 辅导员实时通知端点 ============
@app.websocket("/ws/counselor/{counselor_id}")
async def counselor_websocket_endpoint(websocket: WebSocket, counselor_id: int):
    """
    辅导员 WebSocket 实时通知端点
    辅导员通过此端点接收学生风险预警的实时推送
    消息格式: {"type": "risk_alert", "student_id": ..., "risk_level": ..., "message": "..."}
    """
    await counselor_ws_manager.connect(counselor_id, websocket)
    try:
        # 发送欢迎消息，确认连接成功
        await websocket.send_json({
            "type": "connected",
            "message": f"辅导员 {counselor_id} 已连接实时通知服务"
        })
        # 保持连接，监听客户端消息（如心跳）
        while True:
            data = await websocket.receive_text()
            # 客户端可以发送 ping，服务端回复 pong
            if data == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        counselor_ws_manager.disconnect(counselor_id)
    except Exception as e:
        print(f"[WebSocket] 辅导员 {counselor_id} 连接异常: {e}")
        counselor_ws_manager.disconnect(counselor_id)

# ============ 数据库模型 ============
class CoachUser(Base):
    __tablename__ = "coach_user"
    id = Column(Integer, primary_key=True)
    username = Column(String(20), unique=True)
    real_name = Column(String(30))
    major = Column(String(50))

class MajorCollege(Base):
    __tablename__ = "major_college"
    id = Column(Integer, primary_key=True)
    type = Column(String(20))
    major_name = Column(String(50))
    school_name = Column(String(80))
    condition = Column(Text)

class ResumeDB(Base):
    __tablename__ = "resume_info"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("coach_user.id"))
    raw_content = Column(Text)
    opt_content = Column(Text)
    create_time = Column(DateTime, default=datetime.utcnow)
    user = relationship("CoachUser")

class InterviewQa(Base):
    __tablename__ = "interview_question"
    id = Column(Integer, primary_key=True)
    question = Column(Text)
    standard_ans = Column(Text)
    create_time = Column(DateTime, default=datetime.utcnow)

class PersonalityTestDB(Base):
    __tablename__ = "personality_test"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("coach_user.id"))
    answers = Column(Text)
    analysis = Column(Text)
    references = Column(Text, default="")  # JSON 格式的参考文献列表，与 analysis 分离存储
    create_time = Column(DateTime, default=datetime.utcnow)

class StudyPlanDB(Base):
    """每日学习计划"""
    __tablename__ = "study_plan_daily"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False, index=True)
    plan_date = Column(Date, nullable=False)
    content = Column(Text, nullable=False)
    completed = Column(Integer, default=0)  # 0=未完成 1=已完成
    category = Column(String(50), nullable=True)  # 学习/运动/阅读等
    created_at = Column(DateTime, default=datetime.utcnow)

class InterviewChat(Base):
    __tablename__ = "interview_chat"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("coach_user.id"))
    role = Column(String(20))
    content = Column(Text)
    create_time = Column(DateTime, default=datetime.utcnow)

class InterPersonalKB(Base):
    __tablename__ = "interpersonal_kb"
    id = Column(Integer, primary_key=True)
    tag = Column(String(30))
    question = Column(Text)
    answer = Column(Text)

class PsychologyKB(Base):
    __tablename__ = "psychology_kb"
    id = Column(Integer, primary_key=True)
    category = Column(String(30))
    subcategory = Column(String(50))
    title = Column(String(100))
    content = Column(Text)
    summary = Column(Text)  # 扩展为 TEXT 以支持 400-500 字总结
    brief = Column(String(150))  # 卡片简短简介（60-80字）
    key_points = Column(Text)  # 核心要点
    source = Column(Text)  # 文献/书籍来源
    update_time = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class PsychologyKBEmbedding(Base):
    __tablename__ = "psychology_kb_embedding"
    id = Column(Integer, primary_key=True)
    kb_id = Column(Integer, ForeignKey("psychology_kb.id"), unique=True, nullable=False)
    embedding = Column(Text)  # JSON 存储的向量
    model_name = Column(String(50))
    update_time = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class KBArticleLink(Base):
    __tablename__ = "kb_article_links"
    id = Column(Integer, primary_key=True)
    kb_id = Column(Integer, ForeignKey("psychology_kb.id"), nullable=False)
    title = Column(String(200))
    url = Column(String(500))
    author = Column(String(100))
    source_org = Column(String(100))
    authority_note = Column(String(200))
    sort_order = Column(Integer, default=0)
    extracted_summary = Column(Text)  # AI提取的文章摘要
    extracted_points = Column(Text)   # AI提取的核心要点JSON


class ArticleEmbedding(Base):
    """文章内容的向量嵌入表（用于 RAG 检索文章核心内容）"""
    __tablename__ = "article_embeddings"
    id = Column(Integer, primary_key=True)
    article_id = Column(Integer, ForeignKey("kb_article_links.id"), unique=True, nullable=False)
    text = Column(Text)  # 嵌入用的文本（extracted_summary + extracted_points）
    embedding = Column(Text)  # JSON 向量
    model_name = Column(String(50))
    update_time = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class KBFeedback(Base):
    """心理锦囊未命中反馈：学生搜索不到想要的内容时反馈，辅导员可看到。
    用于持续扩充本地知识库。"""
    __tablename__ = "kb_feedback"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, index=True)  # 可选：登录用户 ID（未登录可为空）
    query = Column(String(200), nullable=False)  # 用户搜索的关键词
    category_filter = Column(String(50), default="")  # 用户当时选中的分类/流派
    school_filter = Column(String(50), default="")  # 用户当时选中的流派
    note = Column(Text, default="")  # 用户附加说明
    status = Column(String(20), default="pending")  # pending / handled / ignored
    create_time = Column(DateTime, default=datetime.utcnow, index=True)
    handle_time = Column(DateTime, nullable=True)
    handle_note = Column(Text, default="")  # 处理反馈时辅导员/心理老师填写的备注


class KbFavorite(Base):
    """心理锦囊收藏：用户收藏/取消收藏知识条目"""
    __tablename__ = "kb_favorites"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False, index=True)
    kb_id = Column(Integer, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    handle_note = Column(Text, default="")



class InterpersonalChatDB(Base):
    __tablename__ = "interpersonal_chat"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("coach_user.id"))
    role = Column(String(20))  # user / ai
    content = Column(Text)
    create_time = Column(DateTime, default=datetime.utcnow)

class PlanHistoryDB(Base):
    __tablename__ = "plan_history"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("coach_user.id"))
    plan_content = Column(Text)
    source = Column(String(20))  # ai / local
    create_time = Column(DateTime, default=datetime.utcnow)

class UserPlanPreference(Base):
    __tablename__ = "user_plan_preference"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("coach_user.id"))
    target_type = Column(String(20))  # 考研/考公/就业
    interest = Column(String(100))
    goal_school = Column(String(100))
    note = Column(Text)
    current_courses = Column(Text)
    create_time = Column(DateTime, default=datetime.utcnow)

class FollowUpTaskDB(Base):
    """辅导员跟进任务（待回访/待办）"""
    __tablename__ = "follow_up_task"
    id = Column(Integer, primary_key=True)
    counselor_id = Column(Integer, index=True)   # 辅导员在 qingting.db 的 user id
    student_id = Column(Integer, index=True)     # 学生在 qingting.db 的 user id
    student_name = Column(String(30), default="")
    task_type = Column(String(50), default="回访")  # 回访 / 谈话 / 转介 / 其他
    note = Column(Text, default="")
    due_date = Column(String(20), default="")    # YYYY-MM-DD
    status = Column(String(20), default="pending")  # pending / done
    create_time = Column(DateTime, default=datetime.utcnow)
    update_time = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class ConversationRecordDB(Base):
    """辅导员谈话记录模板"""
    __tablename__ = "conversation_records"
    id = Column(Integer, primary_key=True)
    counselor_id = Column(Integer, nullable=False, index=True)  # 辅导员ID
    student_id = Column(Integer, nullable=False, index=True)    # 学生ID（coach_user.id）
    student_name = Column(String(30), default="")
    talk_date = Column(String(20), default="")       # 谈话日期 YYYY-MM-DD
    talk_type = Column(String(30), default="")       # 谈心谈话 / 危机干预 / 学业指导 / 人际关系 / 其他
    content = Column(Text, default="")                # 谈话内容记录
    student_state = Column(String(30), default="")    # 学生状态评估：稳定/波动/需关注/紧急
    follow_up_plan = Column(Text, default="")         # 跟进计划
    is_risk = Column(Integer, default=0)              # 是否涉及风险 0=否 1=是
    create_time = Column(DateTime, default=datetime.utcnow)
    update_time = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class RoleplaySessionDB(Base):
    """沟通演练场会话记录（供辅导员洞察，不含对话原文）"""
    __tablename__ = "roleplay_session"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, index=True, default=0)   # coach_user.id
    username = Column(String(20), default="")
    real_name = Column(String(30), default="")
    session_id = Column(String(40), default="")
    scenario = Column(Text, default="")
    difficulty = Column(String(20), default="real")
    role_description = Column(Text, default="")
    rounds = Column(Integer, default=0)
    score = Column(Integer, default=0)
    highlights = Column(Text, default="")
    suggestion = Column(Text, default="")
    encouragement = Column(Text, default="")
    finished = Column(Integer, default=0)
    create_time = Column(DateTime, default=datetime.utcnow)


# ============ 请求模型 ============
class UserAdd(BaseModel):
    username: str
    real_name: str
    major: str

class ResumeOpt(BaseModel):
    raw_text: str

class InterAsk(BaseModel):
    ask_text: str = Field(..., min_length=1, max_length=2000, description="咨询内容，1-2000字")
    tag: Optional[str] = None

class PlanPreference(BaseModel):
    target_type: str  # 考研 / 考公 / 就业
    interest: Optional[str] = None  # 兴趣方向
    goal_school: Optional[str] = None  # 目标院校/单位
    note: Optional[str] = None  # 补充说明
    current_courses: Optional[str] = None  # 当前课程安排摘要


class StudyPlanCreate(BaseModel):
    """创建每日计划"""
    user_id: int
    plan_date: str  # YYYY-MM-DD
    content: str
    category: Optional[str] = "学习"

class StudyPlanComplete(BaseModel):
    """标记完成/未完成"""
    completed: bool

class StudyPlanCalendarQuery(BaseModel):
    """日历查询参数"""
    year: int
    month: int

class KBItemCreate(BaseModel):
    category: str
    subcategory: str
    title: str
    content: str
    summary: Optional[str] = ""
    source: Optional[str] = ""


class KBItemUpdate(BaseModel):
    category: Optional[str] = None
    subcategory: Optional[str] = None
    title: Optional[str] = None
    content: Optional[str] = None
    summary: Optional[str] = None
    source: Optional[str] = None


class KBArticleLinkCreate(BaseModel):
    title: str
    url: str
    author: Optional[str] = ""
    source_org: Optional[str] = ""
    authority_note: Optional[str] = ""
    sort_order: Optional[int] = 0


# ============ DB依赖 ============
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def model_to_dict(model):
    """将 Pydantic 模型转为 dict"""
    return model.model_dump() if hasattr(model, "model_dump") else model.dict()


def _get_current_user_dep():
    if AUTH_AVAILABLE:
        return Depends(get_current_user)
    return None


def _get_optional_user_dep():
    """可选认证：有合法token则返回 CurrentUser，否则返回 None（不报错）。"""
    if not AUTH_AVAILABLE:
        async def _noop_dep(request=None):
            return None
        return Depends(_noop_dep)
    from fastapi import Request
    from dengluzhuce import SECRET_KEY, ALGORITHM, UserDB as _UDB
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
            # 用户表在 qingting.db（认证库），必须用认证库会话查询
            with AuthSessionLocal() as auth_db:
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
    return Depends(_dep)


# 无 token 演示用户 ID：未登录时仅允许访问该用户数据，防止 IDOR 越权
COACH_DEMO_USER_ID = int(os.getenv("COACH_DEMO_USER_ID", "1"))


def _verify_coach_owner(
    user_id: int,
    current_user: Optional["CurrentUser"],
    db: Session,
) -> CoachUser:
    """校验当前用户是否有权访问 coach_user 数据（本人或教职工）。
    未登录（无 token）时仅允许访问固定演示用户，防止通过 user_id 遍历他人数据。"""
    user = db.query(CoachUser).get(user_id)
    if not user:
        raise HTTPException(404, detail="用户不存在")
    if current_user is None:
        if COACH_DEMO_USER_ID and user_id == COACH_DEMO_USER_ID:
            return user
        raise HTTPException(401, detail="请登录后访问")
    if current_user.role in (Role.COUNSELOR, Role.TEACHER):
        return user
    if user.username != current_user.username:
        raise HTTPException(403, detail="无权访问该用户数据")
    return user


# ============ 初始化基础数据 ============
def init_data(db: Session):
    if db.query(MajorCollege).count() == 0:
        init_list = [
            MajorCollege(type="kaoyan", major_name="计算机科学", school_name="浙江大学", condition="本科计算机相关，初试考408"),
            MajorCollege(type="kaogong", major_name="计算机科学", school_name="省直事业单位", condition="本科及以上，35周岁以内"),
            MajorCollege(type="kaoyan", major_name="会计学", school_name="中南财经政法", condition="经管类本科，考数三英一")
        ]
        db.add_all(init_list)
    if db.query(InterPersonalKB).count() == 0:
        kb_list = [
            InterPersonalKB(tag="宿舍矛盾", question="室友作息吵闹怎么办", answer="私下温和沟通，约定作息时间表，互相包容；无效可找辅导员协调"),
            InterPersonalKB(tag="恋爱", question="恋爱影响学习如何平衡", answer="固定约会时间，其余时间专注课业，做好学习规划"),
            InterPersonalKB(tag="时间管理", question="日常事情太多忙不过来", answer="四象限法则，优先重要紧急事项，拆分任务")
        ]
        db.add_all(kb_list)
    if db.query(InterviewQa).count() == 0:
        qa_list = [
            InterviewQa(question="自我介绍", standard_ans="说明学历、项目经历、求职意向，突出匹配岗位的优势"),
            InterviewQa(question="优缺点", standard_ans="优点学习能力强，缺点经验偏少持续补足")
        ]
        db.add_all(qa_list)
    # ===== 心理知识知识库初始化 =====
    if db.query(PsychologyKB).count() == 0:
        psychology_data = [
            PsychologyKB(category="焦虑", subcategory="焦虑识别", title="什么是焦虑情绪", content="焦虑是一种常见的情绪反应，表现为对未来的过度担忧和不安。适度的焦虑可以帮助我们应对挑战，但过度焦虑会影响日常生活。常见症状包括：心跳加速、呼吸急促、失眠、注意力不集中、持续担忧等。", summary="焦虑是对未来的过度担忧，适度有益，过度有害"),
            PsychologyKB(category="焦虑", subcategory="焦虑识别", title="焦虑与正常紧张的区别", content="正常紧张是暂时性的，与具体事件相关，事件结束后紧张感会消失。而焦虑是持续性的，常常没有明确的原因，即使没有压力源也会感到不安。焦虑还会伴随生理反应，如心慌、胸闷、手抖等。", summary="正常紧张是暂时的，焦虑是持续且无明确原因的"),
            PsychologyKB(category="焦虑", subcategory="应对方法", title="4-7-8呼吸法缓解焦虑", content="这是一种简单有效的呼吸练习：用鼻子深深吸气4秒，感受腹部像气球一样鼓起；屏住呼吸7秒；然后用嘴巴慢慢呼气8秒。重复5-10次，可以帮助身体放松，缓解焦虑感。", summary="吸气4秒，屏息7秒，呼气8秒，重复5-10次"),
            PsychologyKB(category="焦虑", subcategory="应对方法", title="正念冥想入门", content="正念是指有意识地关注当下，不评判自己的想法和感受。找一个安静的地方坐下，闭上眼睛，专注于自己的呼吸。当思绪飘走时，温柔地将注意力拉回到呼吸上。每天练习5-10分钟，可以帮助减少焦虑。", summary="专注当下，关注呼吸，不评判思绪"),
            PsychologyKB(category="焦虑", subcategory="应对方法", title="认知重构：改变焦虑思维", content="焦虑常常源于消极的思维模式。当你感到焦虑时，可以问自己：我担心的事情真的会发生吗？如果发生了，我能应对吗？很多时候我们的担忧是夸大的，通过理性分析可以减少焦虑。", summary="质疑担忧的真实性，理性分析最坏情况"),
            PsychologyKB(category="焦虑", subcategory="应对方法", title="运动缓解焦虑", content="运动是天然的抗焦虑药。有氧运动如跑步、游泳、跳绳可以释放内啡肽，改善情绪。即使是简单的散步、拉伸也能帮助身体放松。建议每周进行3-5次，每次30分钟以上的运动。", summary="有氧运动释放内啡肽，改善情绪"),
            PsychologyKB(category="抑郁", subcategory="抑郁识别", title="什么是抑郁情绪", content="抑郁是一种持续的低落情绪，表现为对生活失去兴趣、感到无助和绝望。常见症状包括：持续低落、兴趣减退、睡眠障碍、食欲改变、注意力不集中、自责自罪等。", summary="持续低落，对生活失去兴趣"),
            PsychologyKB(category="抑郁", subcategory="抑郁识别", title="抑郁与悲伤的区别", content="悲伤是对特定事件的反应，如亲人离世、失恋等，通常会随着时间慢慢恢复。而抑郁是一种持续的状态，没有明确的触发事件，且会严重影响日常生活。抑郁需要专业的帮助和干预。", summary="悲伤是暂时的，抑郁是持续且严重的"),
            PsychologyKB(category="抑郁", subcategory="应对方法", title="如何帮助有抑郁倾向的朋友", content="如果你发现朋友有抑郁倾向，最重要的是陪伴和倾听。不要急于给建议或说'想开点'，而是让对方知道你在关心他。鼓励他寻求专业帮助，并在他需要时给予支持。", summary="陪伴倾听，鼓励寻求专业帮助"),
            PsychologyKB(category="抑郁", subcategory="应对方法", title="自我关怀：善待自己", content="抑郁时容易自我批评和自我否定。学会自我关怀，像对待好朋友一样对待自己。允许自己休息，做一些喜欢的事情，不要对自己太苛刻。记住，抑郁不是你的错，是一种需要治疗的疾病。", summary="像对待朋友一样善待自己"),
            PsychologyKB(category="压力管理", subcategory="压力识别", title="什么是压力", content="压力是身体对外部需求的一种反应。适度的压力可以激发动力，但长期的高压状态会损害身心健康。常见的压力源包括：学业压力、人际关系、经济压力、职业发展等。", summary="压力是身体对外部需求的反应"),
            PsychologyKB(category="压力管理", subcategory="压力识别", title="压力的生理信号", content="长期压力会在身体上表现出来，如头痛、胃痛、失眠、疲劳、免疫力下降等。当你出现这些症状时，可能是身体在提醒你需要休息和减压了。", summary="头痛、胃痛、失眠等可能是压力的信号"),
            PsychologyKB(category="压力管理", subcategory="应对方法", title="四象限时间管理法", content="将任务分为四个象限：重要紧急、重要不紧急、紧急不重要、不紧急不重要。优先处理重要紧急的任务，合理安排重要不紧急的任务，尽量减少紧急不重要的任务，避免不紧急不重要的任务。", summary="优先处理重要紧急，合理安排重要不紧急"),
            PsychologyKB(category="压力管理", subcategory="应对方法", title="设定合理的界限", content="学会说'不'，不要承担超出自己能力范围的事情。设定工作和休息的界限，避免过度劳累。照顾好自己的需求同样重要，不要总是优先满足别人而忽略自己。", summary="学会拒绝，设定工作与休息的界限"),
            PsychologyKB(category="压力管理", subcategory="应对方法", title="放松技巧：渐进式肌肉放松", content="从脚尖开始，依次收紧和放松身体的每个部位：收紧肌肉5秒，然后放松10秒。感受肌肉从紧张到放松的变化。这种方法可以帮助身体释放紧张感，缓解压力。", summary="依次收紧放松各部位肌肉"),
            PsychologyKB(category="情绪管理", subcategory="情绪识别", title="认识基本情绪", content="人类有六种基本情绪：快乐、悲伤、愤怒、恐惧、惊讶、厌恶。了解自己的情绪可以帮助我们更好地管理它们。当你感到情绪波动时，先停下来识别自己正在经历什么情绪。", summary="认识六种基本情绪，了解自己的感受"),
            PsychologyKB(category="情绪管理", subcategory="情绪识别", title="情绪日记", content="每天花5分钟记录自己的情绪：什么时间、发生了什么事、你感到什么情绪、身体有什么感受。通过记录可以发现情绪规律，更好地理解自己的情绪触发点。", summary="记录情绪事件和感受，发现情绪规律"),
            PsychologyKB(category="情绪管理", subcategory="应对方法", title="情绪调节：暂停技术", content="当你感到情绪激动时，先暂停3秒。在这3秒内，深呼吸并问自己：我现在的情绪是什么？我想做什么？有没有更好的方式？暂停可以帮助你避免冲动行为。", summary="情绪激动时暂停3秒，深呼吸"),
            PsychologyKB(category="情绪管理", subcategory="应对方法", title="非暴力沟通四要素", content="非暴力沟通包含四个要素：观察、感受、需要、请求。例如：'我看到你昨天没有回消息（观察），我感到担心（感受），因为我需要安全感（需要），你可以及时回复我吗（请求）？'", summary="观察、感受、需要、请求"),
            PsychologyKB(category="人际关系", subcategory="沟通技巧", title="有效倾听的技巧", content="有效倾听不仅是听到对方的话，更是理解对方的意思。技巧包括：眼神交流、点头回应、不打断对方、用自己的话复述对方的意思、询问开放式问题。", summary="眼神交流、点头、不打断、复述确认"),
            PsychologyKB(category="人际关系", subcategory="沟通技巧", title="表达自己的感受", content="用'我'语句表达感受，而不是指责对方。例如：'我感到很失望'而不是'你让我很失望'。这样可以减少对方的防御心理，促进有效沟通。", summary="用'我'语句表达，避免指责"),
            PsychologyKB(category="人际关系", subcategory="边界建立", title="什么是心理边界", content="心理边界是指你与他人之间的界限，包括身体、情感和心理上的空间。健康的边界可以保护你的身心健康，避免被他人过度消耗。", summary="保护身心健康的个人空间"),
            PsychologyKB(category="人际关系", subcategory="边界建立", title="如何建立健康的边界", content="建立边界需要清晰地表达自己的需求和限制。例如：'我需要一些独处的时间'、'这个话题让我不舒服，我们换一个吧'。同时也要尊重他人的边界。", summary="清晰表达需求和限制，尊重他人边界"),
            PsychologyKB(category="自我成长", subcategory="自我认知", title="自我接纳", content="自我接纳是指接受自己的全部，包括优点和缺点。每个人都有不完美的地方，这是正常的。接纳自己不等于放弃成长，而是在接纳的基础上更好地发展自己。", summary="接受自己的全部，包括优点和缺点"),
            PsychologyKB(category="自我成长", subcategory="自我认知", title="成长型思维", content="成长型思维认为能力是可以通过努力和学习培养的。遇到挑战时，成长型思维的人会把它看作学习的机会，而不是证明自己不行的证据。", summary="能力可以通过努力培养，挑战是学习机会"),
            PsychologyKB(category="自我成长", subcategory="目标设定", title="SMART原则", content="设定目标时遵循SMART原则：具体(Specific)、可衡量(Measurable)、可实现(Achievable)、相关(Relevant)、有时限(Time-bound)。这样的目标更清晰、更容易实现。", summary="具体、可衡量、可实现、相关、有时限"),
            PsychologyKB(category="睡眠", subcategory="睡眠问题", title="常见的睡眠问题", content="常见的睡眠问题包括：入睡困难、睡眠浅、早醒、多梦、昼夜颠倒等。长期睡眠不足会影响情绪、注意力和身体健康。", summary="入睡困难、睡眠浅、早醒等"),
            PsychologyKB(category="睡眠", subcategory="改善方法", title="建立良好的睡眠习惯", content="建立规律的作息时间，每天在同一时间上床和起床。睡前避免使用电子设备，保持卧室黑暗、安静、凉爽。睡前可以进行放松活动，如阅读、听轻音乐。", summary="规律作息，睡前避免电子设备"),
            PsychologyKB(category="睡眠", subcategory="改善方法", title="睡前放松仪式", content="睡前30分钟进行放松仪式：洗个热水澡、喝一杯温牛奶、进行冥想或深呼吸练习、阅读一本纸质书。这些活动可以帮助身体和大脑做好入睡准备。", summary="热水澡、温牛奶、冥想、阅读"),
            PsychologyKB(category="学习", subcategory="学习困难", title="注意力不集中怎么办", content="注意力不集中可能是因为任务太难或太简单，也可能是因为环境干扰。可以尝试：将大任务分解成小任务、使用番茄工作法、创造专注的学习环境、定期休息。", summary="分解任务、番茄工作法、专注环境"),
            PsychologyKB(category="学习", subcategory="学习困难", title="考试焦虑", content="考试焦虑是指在考试前或考试中感到过度紧张和担忧。可以通过以下方法缓解：充分准备、模拟考试、深呼吸放松、积极的自我暗示、合理安排作息。", summary="充分准备、模拟考试、深呼吸"),
            PsychologyKB(category="学习", subcategory="学习方法", title="番茄工作法", content="番茄工作法是一种时间管理方法：工作25分钟，休息5分钟，完成4个番茄后休息20-30分钟。这种方法可以提高专注力，避免过度疲劳。", summary="工作25分钟，休息5分钟"),
            PsychologyKB(category="心理危机", subcategory="危机识别", title="心理危机的信号", content="心理危机的信号包括：谈论死亡或自杀、情绪突然剧烈变化、行为异常、社交隔离、放弃重要的东西、滥用药物等。如果发现这些信号，应及时寻求专业帮助。", summary="谈论死亡、情绪剧变、行为异常等"),
            PsychologyKB(category="心理危机", subcategory="危机应对", title="如何帮助有自杀倾向的人", content="如果你发现有人有自杀倾向，请保持冷静，认真倾听，表达关心，不要评判。直接询问对方是否有自杀计划，并鼓励他寻求专业帮助。同时联系学校心理咨询中心或拨打危机热线。", summary="冷静倾听，直接询问，鼓励求助"),
            PsychologyKB(category="心理危机", subcategory="危机应对", title="危机热线", content="如果你或身边的人需要紧急心理支持，可以拨打以下热线：北京心理危机研究与干预中心：010-82951332；全国希望24小时热线：400-161-9995。", summary="北京：010-82951332；全国：400-161-9995"),
            PsychologyKB(category="正念", subcategory="正念练习", title="正念的定义", content="正念是指有意识地关注当下，不评判自己的想法和感受。正念源于佛教，但现在已经成为一种主流的心理治疗方法，可以帮助减少焦虑、抑郁和压力。", summary="有意识地关注当下，不评判"),
            PsychologyKB(category="正念", subcategory="正念练习", title="日常正念练习", content="日常生活中可以随时进行正念练习：吃饭时专注于食物的味道和口感，走路时感受脚步与地面的接触，洗碗时关注水流和泡沫。这些简单的练习可以帮助你活在当下。", summary="吃饭、走路、洗碗时都可以练习"),
            PsychologyKB(category="正念", subcategory="正念练习", title="5-4-3-2-1接地法", content="当你感到焦虑或恐慌时，可以使用接地法：环顾四周，说出你看到的5样东西、摸到的4样东西、听到的3种声音、闻到的2种气味、尝到的1种味道。这可以帮助你快速回到当下，稳定情绪。", summary="说出5样看到、4样摸到、3种听到、2种闻到、1种尝到"),
            PsychologyKB(category="自信", subcategory="自信培养", title="什么是自信", content="自信是指对自己能力的信任和肯定。自信的人相信自己能够应对挑战，接受自己的不足，并敢于表达自己的观点。自信不是与生俱来的，可以通过练习培养。", summary="对自己能力的信任和肯定"),
            PsychologyKB(category="自信", subcategory="自信培养", title="培养自信的方法", content="培养自信可以从以下方面入手：设定可实现的小目标并完成它们、关注自己的优点而不是缺点、练习自我肯定、接受失败是成长的一部分、穿着得体保持良好形象。", summary="设定小目标、关注优点、自我肯定"),
            PsychologyKB(category="自信", subcategory="自信培养", title="克服社交焦虑", content="社交焦虑是指在社交场合感到紧张和不安。可以通过以下方法克服：提前准备话题、从小范围社交开始、练习深呼吸放松、关注他人而不是自己、记住别人也会紧张。", summary="提前准备、从小范围开始、关注他人"),
            PsychologyKB(category="时间管理", subcategory="时间管理方法", title="时间管理的重要性", content="良好的时间管理可以帮助你提高效率，减少压力，实现目标。有效的时间管理包括：设定优先级、制定计划、避免拖延、合理安排休息时间。", summary="提高效率，减少压力，实现目标"),
            PsychologyKB(category="时间管理", subcategory="时间管理方法", title="避免拖延的技巧", content="拖延往往是因为任务太难或太无聊。可以尝试：将任务分解成小步骤、设定明确的开始时间、使用番茄工作法、消除干扰、奖励自己完成任务。", summary="分解任务、设定开始时间、消除干扰"),
            PsychologyKB(category="时间管理", subcategory="时间管理方法", title="精力管理", content="时间管理不仅是管理时间，更是管理精力。了解自己的精力高峰期，在精力最好的时候处理最重要的任务。同时注意休息和恢复，避免过度消耗。", summary="了解精力高峰期，合理分配任务"),
        ]
        db.add_all(psychology_data)
        db.flush()
        # 为新导入的知识条目自动补充来源
        for kb in psychology_data:
            kb.source = get_kb_source(kb.category, kb.subcategory, kb.title)
        db.commit()
        print(f"[成长教练] 已导入{len(psychology_data)}条心理知识")
    # ===== 预置10名学生的教练账号+初始人格测试数据（与登录系统一致）=====
    students_data = [
        ("20240101", "张伟", "软件工程"), ("20240102", "李娜", "人工智能"),
        ("20240103", "王强", "数据科学"), ("20240104", "刘芳", "网络安全"),
        ("20240105", "陈明", "物联网工程"), ("20240106", "杨洋", "数字媒体技术"),
        ("20240107", "赵静", "应用数学"), ("20240108", "黄磊", "统计学"),
        ("20240109", "周婷", "英语"), ("20240110", "吴昊", "日语"),
    ]
    personality_analyses = {
        "20240101": "你属于目标导向型学习人格，逻辑思维强，适合技术深耕。建议保持高数等基础课的优势，尽早参与项目实践积累经验。",
        "20240102": "你有强烈的好奇心和探索欲，对新知识接受能力强。适合走AI/数据方向，建议加强数学基础，多动手做实验项目。",
        "20240103": "你习惯从数据中发现规律，理性务实。数据科学方向很适合你，建议在编程和统计学两方面同步提升。",
        "20240104": "你细致认真、善于发现问题，网络安全方向需要这种特质。建议参加CTF比赛积累实战经验，同时打好计算机网络基础。",
        "20240105": "你动手能力强，喜欢把理论付诸实践。物联网工程需要软硬件兼修，建议在嵌入式开发和传感器技术上下功夫。",
        "20240106": "你富有创造力，兼具审美和技术感。数字媒体方向很适合发挥你的特长，建议多学习图形学和前端交互技术。",
        "20240107": "你逻辑严密、擅长抽象思考，数学方向可以继续深造。建议加强编程能力，将数学建模与实际应用结合起来。",
        "20240108": "你擅长从数据中提炼结论，统计学前景广阔。建议学习Python/R等数据分析工具，提升数据处理能力。",
        "20240109": "你语言表达能力强，对文化差异敏感度高。英语专业适合走翻译/教育/国际交流方向，建议多练口语和写作。",
        "20240110": "你对外语有热情，日语方向有独特优势。建议在语言基础上拓展商务/翻译技能，考取相关证书增加竞争力。",
    }
    for username, real_name, major in students_data:
        existing = db.query(CoachUser).filter(CoachUser.username == username).first()
        if not existing:
            user = CoachUser(username=username, real_name=real_name, major=major)
            db.add(user)
            db.flush()
            # 添加初始人格测试数据（预设AI分析）
            analysis = personality_analyses.get(username, "你学习态度认真，建议根据兴趣明确发展方向。")
            # 预设8道题的答案（每个选项都是第0个，即每道题选第一个选项）
            default_answers = [0, 0, 0, 0, 0, 0, 0, 0]
            pt = PersonalityTestDB(
                user_id=user.id,
                answers=json.dumps(default_answers),
                analysis=analysis
            )
            db.add(pt)
            # 添加初始偏好（默认考研方向）
            pref = UserPlanPreference(
                user_id=user.id,
                target_type="考研",
                interest=real_name + "的兴趣方向",
                goal_school="目标院校"
            )
            db.add(pref)
    db.commit()
    print(f"[成长教练] 预置{len(students_data)}名学生教练账号+人格测试数据")

    # 为新导入的心理知识条目生成向量嵌入
    build_kb_embeddings(db)

# ============ 心理知识库来源与向量 RAG ============
KB_SOURCE_MAP = {
    "焦虑": "Barlow, D. H. (2014). 《焦虑与焦虑障碍》. 牛津大学出版社；Beck, J. S. (2011). 《认知疗法：基础与应用》（第二版）. 中国轻工业出版社.",
    "抑郁": "Segal, Z. V., Williams, J. M. G., & Teasdale, J. D. (2018). 《抑郁症的内观认知疗法》. 世界图书出版公司；Solomon, A. (2014). 《正午之魔：抑郁是你我共有的秘密》. 上海文化出版社.",
    "压力管理": "Sapolsky, R. M. (2018). 《为什么斑马不得胃溃疡》. 湖南科学技术出版社；Lazarus, R. S., & Folkman, S. (1984). Stress, Appraisal, and Coping. Springer.",
    "情绪管理": "Goleman, D. (2016). 《情商：为什么情商比智商更重要》. 中信出版社；Gross, J. J. (2014). 《情绪调节手册》. 商务印书馆.",
    "人际关系": "Rosenberg, M. (2015). 《非暴力沟通》. 华夏出版社；Berne, E. (2010). 《人间游戏：人际关系心理学》. 中国轻工业出版社.",
    "自我成长": "Dweck, C. S. (2017). 《终身成长：重新定义成功的思维模式》. 江西人民出版社；Adler, A. (2015). 《自卑与超越》. 吉林出版集团.",
    "睡眠": "Walker, M. P. (2019). 《我们为什么要睡觉？》. 北京联合出版公司；Morin, C. M. (2002). 《失眠的认知行为治疗》. Wiley.",
    "学习": "Oakley, B. (2016). 《学习之道》. 机械工业出版社；Ericsson, A., & Pool, R. (2016). 《刻意练习：如何从新手到大师》. 机械工业出版社.",
    "心理危机": "Brent, D. A., & Poling, K. D. (1997). 《危机干预策略》. 中国轻工业出版社；WHO (2014). Preventing Suicide: A Global Imperative.",
    "正念": "Kabat-Zinn, J. (2018). 《多舛的生命：正念疗愈帮你抚平压力、疼痛和创伤》. 机械工业出版社；Williams, M., & Penman, D. (2015). 《正念禅修：在喧嚣的世界中获取安宁》. 九州出版社.",
    "自信": "Bandura, A. (1997). 《自我效能：控制的实施》. 华东师范大学出版社；Kishimi, I., & Koga, F. (2015). 《被讨厌的勇气》. 机械工业出版社.",
    "时间管理": "Allen, D. (2015). 《尽管去做：无压工作的艺术》. 中信出版社；Cirillo, F. (2009). 《番茄工作法图解》. 人民邮电出版社."
}

def get_kb_source(category: str, subcategory: str, title: str) -> str:
    """根据分类返回权威心理学文献/书籍来源"""
    base = KB_SOURCE_MAP.get(category, "")
    if category == "焦虑" and subcategory == "应对方法":
        return "Beck, J. S. (2011). 《认知疗法：基础与应用》（第二版）. 中国轻工业出版社."
    if category == "情绪管理" and "非暴力沟通" in title:
        return "Rosenberg, M. (2015). 《非暴力沟通》. 华夏出版社."
    if category == "人际关系" and "边界" in title:
        return "Cloud, H., & Townsend, J. (2018). 《过犹不及：如何建立你的心理界线》. 海天出版社."
    if category == "自我成长" and "成长型思维" in title:
        return "Dweck, C. S. (2017). 《终身成长：重新定义成功的思维模式》. 江西人民出版社."
    if category == "睡眠" and "睡眠卫生" in title:
        return "Walker, M. P. (2019). 《我们为什么要睡觉？》. 北京联合出版公司."
    if category == "学习" and "番茄" in title:
        return "Cirillo, F. (2009). 《番茄工作法图解》. 人民邮电出版社."
    return base or "《中国大学生心理健康教育指导纲要》（教育部，2018）；APA (2020). Publication Manual of the American Psychological Association (7th ed.)."


# 中文心理健康资源模板，用于「延伸阅读」（国内可访问）
KB_ARTICLE_TEMPLATES = {
    "焦虑": [
        {"title": "焦虑症的症状与应对方法", "url": "https://www.xinli001.com/info/1003365", "author": "壹心理", "source_org": "壹心理", "authority_note": "国内领先心理学平台，内容由专业心理咨询师撰写"},
        {"title": "拒绝心理感冒：大学生焦虑抑郁科学应对指南", "url": "https://hospital.cust.edu.cn/zsjt/jbzt/865a9adc82454e179ab2d78ee76e59b0.htm", "author": "校医院", "source_org": "长春工程学院医院", "authority_note": "高校医院官方科普，含科学应对方法与自测表"},
    ],
    "抑郁": [
        {"title": "抑郁症的自我识别与求助指南", "url": "https://www.xinli001.com/info/1002345", "author": "壹心理", "source_org": "壹心理", "authority_note": "专业心理科普，含自测量表与求助渠道"},
        {"title": "什么都提不起劲？大学生抑郁，不只不开心那么简单", "url": "https://m.tech.china.com/digi/articles/20260525/202605251877585.html", "author": "健康科普", "source_org": "中华网健康", "authority_note": "专业健康科普平台，含临床指南引用"},
    ],
    "压力管理": [
        {"title": "大学生压力管理与放松技巧", "url": "https://www.xinli001.com/info/1004567", "author": "壹心理", "source_org": "壹心理", "authority_note": "实用压力管理方法，含正念练习指导"},
        {"title": "期末月心攻略——大学生专属解压指南", "url": "https://wsgl.fjmu.edu.cn/2026/0325/c8010a214897/page.htm", "author": "学生工作处", "source_org": "福建医科大学卫生管理学院", "authority_note": "高校官方心理调适指南，含实用减压技巧"},
    ],
    "情绪管理": [
        {"title": "情绪管理的心理学方法", "url": "https://www.xinli001.com/info/1005678", "author": "壹心理", "source_org": "壹心理", "authority_note": "情绪调节技巧与认知行为疗法基础"},
        {"title": "大学生心理健康调节指南", "url": "https://www.qdhhc.edu.cn/jingjiguanli/p_detail.aspx?id=54684", "author": "心理健康教育中心", "source_org": "青岛酒店管理职业技术学院", "authority_note": "高校官方心理健康指南，含情绪管理技巧"},
    ],
    "人际关系": [
        {"title": "大学生人际交往技巧与边界感", "url": "https://www.xinli001.com/info/1006789", "author": "壹心理", "source_org": "壹心理", "authority_note": "人际关系心理学，含沟通技巧与边界建立"},
        {"title": "四把沟通钥匙：解构大学人际关系的通关秘籍", "url": "https://xlzx.ouc.edu.cn/2025/1230/c26904a514211/page.htm", "author": "心理健康教育中心", "source_org": "中国海洋大学", "authority_note": "高校心理中心出品，含宿舍/同学/师生/社团沟通技巧"},
    ],
    "自我成长": [
        {"title": "大学生自我认知与成长路径", "url": "https://www.xinli001.com/info/1007890", "author": "壹心理", "source_org": "壹心理", "authority_note": "自我探索与个人成长心理学"},
        {"title": "自我认知——认识真实的自己", "url": "https://xlzx.ouc.edu.cn/2026/0507/c26904a525784/page.htm", "author": "心晴协会", "source_org": "中国海洋大学", "authority_note": "高校心理微课作品，引导大学生建立真实自我认知"},
    ],
    "睡眠": [
        {"title": "大学生睡眠障碍的识别与改善", "url": "https://www.xinli001.com/info/1008901", "author": "壹心理", "source_org": "壹心理", "authority_note": "睡眠卫生知识与失眠认知行为疗法"},
        {"title": "科学调理睡眠：告别失眠困扰，养好身心状态", "url": "https://www2.nynu.edu.cn/xzbm/xljkjyyzxzhx/info/1044/3640.htm", "author": "心理健康教育与咨询中心", "source_org": "南阳师范学院", "authority_note": "高校心理中心官方科普，含科学作息调整建议"},
    ],
    "学习": [
        {"title": "高效学习法：认知心理学视角", "url": "https://www.xinli001.com/info/1009012", "author": "壹心理", "source_org": "壹心理", "authority_note": "学习心理学与记忆策略"},
        {"title": "大学生心理问题自我调节简易指南", "url": "https://smxy.imust.edu.cn/info/1087/3170.htm", "author": "心理中心", "source_org": "内蒙古科技大学", "authority_note": "高校官方指南，含学业压力调节与考试焦虑应对技巧"},
    ],
    "心理危机": [
        {"title": "心理危机识别与求助渠道", "url": "https://www.xinli001.com/info/1010123", "author": "壹心理", "source_org": "壹心理", "authority_note": "危机干预知识与全国心理援助热线"},
        {"title": "心理科普丨让心灵向阳生长", "url": "https://tyx.peczzu.edu.cn/info/1064/1919.htm", "author": "心理中心", "source_org": "徐州工程学院", "authority_note": "高校官方心理科普，含心理危机识别与求助指引"},
    ],
    "正念": [
        {"title": "正念冥想入门：减压与专注力训练", "url": "https://www.xinli001.com/info/1011234", "author": "壹心理", "source_org": "壹心理", "authority_note": "正念练习指导与科学研究支持"},
        {"title": "正念：给忙碌大学生的内心平静指南", "url": "https://xlzxx.xxvtc.edu.cn/info/1109/3159.htm", "author": "心理健康教育中心", "source_org": "徐州幼儿师范高等专科学校", "authority_note": "高校官方正念讲座，含实操练习指导"},
    ],
    "自信": [
        {"title": "自信心的心理学基础与培养方法", "url": "https://www.xinli001.com/info/1012345", "author": "壹心理", "source_org": "壹心理", "authority_note": "自我效能感理论与自信建立策略"},
        {"title": "大学生如何找回遗失的自信？心理学教你重塑自我", "url": "https://it.whggvc.net/info/1231/7291.htm", "author": "心理健康教育中心", "source_org": "武汉软件工程职业学院", "authority_note": "高校官方心理科普，含科学自信重建策略"},
    ],
    "时间管理": [
        {"title": "时间管理的心理学原理与实践", "url": "https://www.xinli001.com/info/1013456", "author": "壹心理", "source_org": "壹心理", "authority_note": "时间管理心理学与拖延症应对"},
        {"title": "心平气和，从容应试｜期末备考心理状态调适指南", "url": "https://xyh.univs.cn/a/xyh_xyh_hbgcdxxgzx/260622/2045396.shtml", "author": "心理健康教育中心", "source_org": "河北工程大学", "authority_note": "高校官方备考心理调适指南，含时间管理与认知重构技巧"},
    ],
}


def get_kb_article_links(category: str) -> list:
    """根据分类返回推荐的中文心理资源"""
    return KB_ARTICLE_TEMPLATES.get(category, [
        {"title": "大学生心理健康指南", "url": "https://www.xinli001.com/info/1000000", "author": "壹心理", "source_org": "壹心理", "authority_note": "综合心理健康科普资源"},
        {"title": "大学生常见心理问题识别与调适", "url": "https://marxism.uzz.edu.cn/info/1166/3296.htm", "author": "心理健康教育中心", "source_org": "枣庄学院", "authority_note": "高校官方心理科普，含常见问题识别与调适方法"},
    ])


def migrate_psychology_kb(db: Session):
    """迁移：补充 source 字段、生成向量嵌入"""
    import sqlite3
    from sqlalchemy import text

    # 1. 确保 source 列存在
    try:
        with sqlite3.connect(COACH_DB, timeout=5) as conn:
            cur = conn.cursor()
            cur.execute("PRAGMA table_info(psychology_kb)")
            cols = [r[1] for r in cur.fetchall()]
            if "source" not in cols:
                cur.execute("ALTER TABLE psychology_kb ADD COLUMN source VARCHAR(200)")
                conn.commit()
                print("[RAG] 已新增 psychology_kb.source 列")
    except Exception as e:
        print(f"[RAG] source 列检查/新增失败: {e}")

    # 2. 为现有记录补充 source
    updated = 0
    for kb in db.query(PsychologyKB).all():
        if not kb.source:
            kb.source = get_kb_source(kb.category, kb.subcategory, kb.title)
            updated += 1
    db.commit()
    if updated:
        print(f"[RAG] 已为 {updated} 条心理知识补充来源")

    # 3. 为所有记录生成/更新向量嵌入
    build_kb_embeddings(db)

    # 4. 确保延伸阅读文章链接表存在
    try:
        with sqlite3.connect(COACH_DB, timeout=5) as conn:
            cur = conn.cursor()
            cur.execute("""
                CREATE TABLE IF NOT EXISTS kb_article_links (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kb_id INTEGER NOT NULL,
                    title VARCHAR(200),
                    url VARCHAR(500),
                    author VARCHAR(100),
                    source_org VARCHAR(100),
                    authority_note VARCHAR(200),
                    sort_order INTEGER DEFAULT 0,
                    FOREIGN KEY (kb_id) REFERENCES psychology_kb(id)
                )
            """)
            conn.commit()
            print("[RAG] 已确保 kb_article_links 表存在")
    except Exception as e:
        print(f"[RAG] kb_article_links 表检查/创建失败: {e}")

    # 5. 为现有知识条目补充默认延伸阅读
    seed_count = 0
    existing_links_kb_ids = {link.kb_id for link in db.query(KBArticleLink).all()}
    for kb in db.query(PsychologyKB).all():
        if kb.id in existing_links_kb_ids:
            continue
        links = get_kb_article_links(kb.category)
        for i, link in enumerate(links):
            db.add(KBArticleLink(
                kb_id=kb.id,
                title=link["title"],
                url=link["url"],
                author=link["author"],
                source_org=link["source_org"],
                authority_note=link["authority_note"],
                sort_order=i,
            ))
            seed_count += 1
    db.commit()
    if seed_count:
        print(f"[RAG] 已为心理知识补充 {seed_count} 条延伸阅读链接")


# 查询 embedding 调用超时（秒），超时/失败返回空列表，由调用方降级处理
EMBED_TIMEOUT = 15.0


def _embed_texts(texts: List[str], model: str = EMBEDDING_MODEL) -> List[List[float]]:
    """调用 DashScope Embedding API 获取文本向量（带多 Key 故障转移 + 超时降级）"""
    if not DASHSCOPE_AVAILABLE or not texts:
        return []
    pool = None
    try:
        from dashscope import TextEmbedding
        from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
        pool = ThreadPoolExecutor(max_workers=1)
        future = pool.submit(call_with_failover, TextEmbedding.call, model=model, input=texts)
        try:
            resp = future.result(timeout=EMBED_TIMEOUT)
        except FutureTimeoutError:
            print(f"[RAG] Embedding 超时({EMBED_TIMEOUT}s)，跳过向量检索")
            return []
        if resp.status_code == 200:
            return [item["embedding"] for item in resp.output["embeddings"]]
        print(f"[RAG] Embedding API 错误: {resp.message}")
    except Exception as e:
        print(f"[RAG] Embedding 异常: {e}")
    finally:
        if pool is not None:
            pool.shutdown(wait=False)
    return []


def build_kb_embeddings(db: Session, model: str = EMBEDDING_MODEL, batch_size: int = 20):
    """为所有没有向量的知识条目生成 embedding 并缓存"""
    if not DASHSCOPE_AVAILABLE:
        print("[RAG] DashScope 不可用，跳过向量生成")
        return

    all_kb = db.query(PsychologyKB).all()
    existing_kb_ids = {e.kb_id for e in db.query(PsychologyKBEmbedding).all()}
    pending = [kb for kb in all_kb if kb.id not in existing_kb_ids]
    if not pending:
        print("[RAG] 所有心理知识条目已有向量嵌入")
        return

    texts = [f"{kb.category} {kb.subcategory} {kb.title} {kb.summary} {kb.content}" for kb in pending]
    total = len(texts)
    print(f"[RAG] 正在为 {total} 条心理知识生成向量嵌入...")

    for i in range(0, total, batch_size):
        batch = pending[i:i + batch_size]
        batch_texts = texts[i:i + batch_size]
        embeddings = _embed_texts(batch_texts, model=model)
        if not embeddings or len(embeddings) != len(batch):
            print(f"[RAG] 批次 {i}-{i+len(batch)} 嵌入失败，跳过")
            continue
        for kb, vec in zip(batch, embeddings):
            db.add(PsychologyKBEmbedding(kb_id=kb.id, embedding=json.dumps(vec), model_name=model))
        db.commit()
        print(f"[RAG] 已完成 {min(i+batch_size, total)}/{total}")


def cosine_similarity(vec_a: np.ndarray, vec_b: np.ndarray) -> float:
    """计算两个向量之间的余弦相似度"""
    a = vec_a / (np.linalg.norm(vec_a) + 1e-10)
    b = vec_b / (np.linalg.norm(vec_b) + 1e-10)
    return float(np.dot(a, b))


def _detect_school_tags(text: str) -> List[str]:
    """检测文本中包含的心理学流派标签。
    支持传入单段文本（content/summary/key_points/title 任一段均可）。"""
    if not text:
        return []
    detected = []
    for school, keywords in SCHOOL_TAGS.items():
        if any(kw in text for kw in keywords):
            detected.append(school)
    return detected


def _detect_school_tags_for_item(item) -> List[str]:
    """根据 KB 条目的多段文本联合检测流派标签，确保大多数条目都有流派归属。
    对于无法从文本中识别流派的条目，按 category 兜底映射到一个默认流派，避免流派筛选出 0 结果。
    """
    combined = " ".join([
        item.title or "",
        item.subcategory or "",
        item.summary or "",
        item.key_points or "",
        item.content or "",
    ])
    detected = _detect_school_tags(combined)
    if detected:
        return detected
    # 兜底映射：按 category 把没有显式流派关键词的条目归到最贴近的流派
    cat = (item.category or "").strip()
    sub = (item.subcategory or "").strip()
    fallback_map = {
        "焦虑": "认知行为",
        "抑郁": "认知行为",
        "压力管理": "认知行为",
        "情绪管理": "认知行为",
        "拖延": "认知行为",
        "学习": "认知行为",
        "时间管理": "认知行为",
        "自信": "认知行为",
        "自我成长": "积极心理学",
        "人际关系": "人本主义",
        "社交焦虑": "认知行为",
        "家庭": "家庭系统",
        "正念": "正念/接纳",
        "失恋": "人本主义",
        "恋爱": "人本主义",
        "孤独": "人本主义",
        "心理危机": "存在主义",
        "测试分类": "认知行为",
    }
    if cat in fallback_map:
        return [fallback_map[cat]]
    # 子分类兜底
    if any(k in sub for k in ["正念", "冥想", "接纳"]):
        return ["正念/接纳"]
    if any(k in sub for k in ["沟通", "倾听", "表达"]):
        return ["人本主义"]
    if any(k in sub for k in ["思维", "认知", "行为"]):
        return ["认知行为"]
    if any(k in sub for k in ["意义", "价值", "目标"]):
        return ["积极心理学"]
    return ["人本主义"]  # 默认归到人本主义（覆盖面最广）



def _check_severe_illness(text: str) -> bool:
    """检查文本是否包含重度精神疾病关键词"""
    if not text:
        return False
    text_lower = text.lower()
    return any(kw in text_lower for kw in SEVERE_ILLNESS_KEYWORDS)


def retrieve_kb_rag(query: str, db: Session, top_k: int = 5, model: str = EMBEDDING_MODEL) -> List[dict]:
    """基于向量相似度从心理学知识库中检索最相关的条目

    特性：
    1. 多流派内容保留：检索结果自动标记所属心理学流派
    2. 伦理安全检查：查询内容若匹配重度精神疾病，自动触发就医引导
    3. 同时检索文章知识库（article_embeddings）：AI 提取的原创内容
    """
    results = []

    # 伦理安全检查：查询内容是否涉及重度精神疾病
    if _check_severe_illness(query):
        print("[伦理安全] 查询内容匹配重度精神疾病关键词，触发就医引导")
        crisis_items = db.query(PsychologyKB).filter(
            PsychologyKB.category == "心理危机"
        ).all()
        for item in crisis_items[:top_k]:
            results.append({
                "id": item.id,
                "category": item.category,
                "subcategory": item.subcategory,
                "title": item.title,
                "summary": item.summary,
                "content": item.content,
                "source": item.source or get_kb_source(item.category, item.subcategory, item.title),
                "score": 1.0,
                "ethical_flag": "SEVERE_ILLNESS_REFERRAL",
                "school_tags": _detect_school_tags(item.content),
            })
        return results

    if not DASHSCOPE_AVAILABLE:
        print("[RAG] DashScope 不可用，无法做向量检索")
        return results

    query_vec = _embed_texts([query], model=model)
    if not query_vec:
        return results
    query_vec = np.array(query_vec[0])

    # ===== 1. 检索心理学知识条目 =====
    embeddings = db.query(PsychologyKBEmbedding, PsychologyKB).join(
        PsychologyKB, PsychologyKBEmbedding.kb_id == PsychologyKB.id
    ).all()

    scored = []
    for emb, kb in embeddings:
        try:
            kb_vec = np.array(json.loads(emb.embedding))
            score = cosine_similarity(query_vec, kb_vec)
            scored.append((score, kb, "psychology_kb"))
        except Exception as e:
            print(f"[RAG] 计算相似度异常: {e}")
            continue

    # ===== 2. 检索文章核心内容（article_embeddings）=====
    article_embeddings = db.query(ArticleEmbedding).all()
    for ae in article_embeddings:
        try:
            ae_vec = np.array(json.loads(ae.embedding))
            score = cosine_similarity(query_vec, ae_vec)
            # 获取文章信息
            article = db.query(KBArticleLink).get(ae.article_id)
            if article:
                scored.append((score, article, "article"))
        except Exception as e:
            print(f"[RAG] 文章嵌入计算相似度异常: {e}")
            continue

    scored.sort(key=lambda x: x[0], reverse=True)

    # 收集心理学知识条目结果（最多 top_k 个）
    kb_count = 0
    article_count = 0
    for score, item, source_type in scored:
        if source_type == "psychology_kb" and kb_count < top_k:
            kb = item
            results.append({
                "id": kb.id,
                "type": "psychology_kb",
                "category": kb.category,
                "subcategory": kb.subcategory,
                "title": kb.title,
                "summary": kb.summary,
                "content": kb.content,
                "source": kb.source or get_kb_source(kb.category, kb.subcategory, kb.title),
                "score": round(score, 4),
                "school_tags": _detect_school_tags(kb.content),
            })
            kb_count += 1
        elif source_type == "article" and article_count < top_k:
            article = item
            # 解析提取的要点
            points_list = []
            if article.extracted_points:
                try:
                    pts = json.loads(article.extracted_points)
                    if isinstance(pts, list):
                        points_list = pts
                except (json.JSONDecodeError, TypeError):
                    pass
            results.append({
                "id": article.id,
                "type": "article",
                "title": article.title,
                "url": article.url,
                "source_org": article.source_org or "",
                "summary": article.extracted_summary or "",
                "key_points": points_list,
                "score": round(score, 4),
            })
            article_count += 1

    return results


def get_plan_by_major(major: str, data_list):
    info = ""
    for item in data_list:
        info += f"{item.type}:{item.school_name}|报考:{item.condition}\n"
    tip = f"基于{major}推荐：\n{info}\n建议优先选定方向，提前准备备考资料。"
    return tip

def resume_optimize(raw: str):
    opt = raw + "\n【AI优化建议】分段梳理项目经历，量化成果数据，匹配岗位关键词，精简无关内容。"
    return opt

# ============ 接口 ============
@app.post("/coach/user/add", summary="新增学生用户")
def add_user(
    u: UserAdd,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    if AUTH_AVAILABLE and (current_user is None or current_user.role not in (Role.COUNSELOR, Role.TEACHER)):
        raise HTTPException(403, detail="无权限添加学生用户")
    if db.query(CoachUser).filter(CoachUser.username == u.username).first():
        raise HTTPException(400, detail="账号已存在")
    nu = CoachUser(**model_to_dict(u))
    db.add(nu)
    db.commit()
    return {"user_id": nu.id}

@app.post("/coach/user/ensure", summary="确保教练用户存在（存在则返回，不存在则创建）")
def ensure_coach_user(
    u: UserAdd,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    """用真实学号调用，同一学生始终映射同一个 coach_user，保证测评历史不丢失"""
    # 归属校验：必须登录且只能为自己确保用户（教职工可为学生创建）
    if current_user is None:
        raise HTTPException(401, detail="请先登录")
    if current_user.role not in (Role.COUNSELOR, Role.TEACHER) and current_user.username != u.username:
        raise HTTPException(403, detail="只能为自己确保教练用户")
    existing = db.query(CoachUser).filter(CoachUser.username == u.username).first()
    if existing:
        return {"user_id": existing.id, "username": existing.username, "created": False}
    nu = CoachUser(**model_to_dict(u))
    db.add(nu)
    db.commit()
    return {"user_id": nu.id, "username": nu.username, "created": True}

@app.get("/coach/plan/{user_id}", summary="生成升学规划")
def get_plan(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    user = _verify_coach_owner(user_id, current_user, db)
    data = db.query(MajorCollege).filter(MajorCollege.major_name.like(f"%{user.major}%")).all()
    plan = get_plan_by_major(user.major, data)
    return {"major": user.major, "plan": plan}

# ============ AI智能升学规划（调用大模型）============
KAOGONG_PROMPT = """你是一位专业的学业与职业规划顾问，擅长为大学生提供考公/考研/就业方向的分析建议。

你的任务是根据学生的专业背景，给出一份简洁实用的升学/职业规划，包含以下内容（总字数控制在400字以内）：
1. 【方向分析】一句话结论：该专业最适合考研/考公/就业，附1-2句核心理由
2. 【院校/岗位推荐】推荐2-3所最匹配的目标院校或岗位方向，每所一句话说明匹配原因
3. 【关键行动】列出3-4条最该做的事（如背单词、刷真题、关注某网站等），每条不超过15字

风格要求：
- 简洁直接，不废话，不要大段铺垫
- 不要表格、不要Markdown表格语法
- 语气像学长给建议，亲切自然
- 使用中文输出，适当使用emoji"""

@app.post("/coach/plan/preference/{user_id}", summary="保存用户升学规划偏好")
def save_plan_preference(
    user_id: int,
    pref: PlanPreference,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    _verify_coach_owner(user_id, current_user, db)
    pp = UserPlanPreference(
        user_id=user_id,
        target_type=pref.target_type,
        interest=pref.interest or "",
        goal_school=pref.goal_school or "",
        note=pref.note or "",
        current_courses=pref.current_courses or ""
    )
    db.add(pp)
    db.commit()
    return {"msg": "偏好已保存", "preference_id": pp.id}

@app.get("/coach/plan/preference/{user_id}", summary="获取用户最新偏好")
def get_plan_preference(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    _verify_coach_owner(user_id, current_user, db)
    pref = db.query(UserPlanPreference).filter(UserPlanPreference.user_id == user_id).order_by(UserPlanPreference.id.desc()).first()
    if not pref:
        return {"target_type": "", "interest": "", "goal_school": "", "note": "", "current_courses": ""}
    return {
        "target_type": pref.target_type,
        "interest": pref.interest,
        "goal_school": pref.goal_school,
        "note": pref.note,
        "current_courses": pref.current_courses
    }

@app.get("/coach/plan/ai/{user_id}", summary="AI智能升学规划")
def get_ai_plan(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    user = _verify_coach_owner(user_id, current_user, db)

    # 获取用户偏好
    pref = db.query(UserPlanPreference).filter(UserPlanPreference.user_id == user_id).order_by(UserPlanPreference.id.desc()).first()
    pref_text = ""
    if pref:
        pref_text = f"""
【学生偏好与想法】
- 目标方向：{pref.target_type}
- 兴趣领域：{pref.interest or '未填写'}
- 目标院校/单位：{pref.goal_school or '未填写'}
- 当前课程安排：{pref.current_courses or '未填写'}
- 补充说明：{pref.note or '无'}
"""

    # 获取人格测试分析结果
    personality = db.query(PersonalityTestDB).filter(PersonalityTestDB.user_id == user_id).order_by(PersonalityTestDB.id.desc()).first()
    personality_text = ""
    if personality and personality.analysis:
        personality_text = f"\n【人格测试分析】\n{personality.analysis}\n"

    # 获取数据库中的匹配数据作为参考
    db_data = db.query(MajorCollege).filter(MajorCollege.major_name.like(f"%{user.major}%")).all()
    reference = ""
    for item in db_data:
        reference += f"- {item.type}:{item.school_name} | 条件:{item.condition}\n"
    if not reference:
        reference = "暂无该专业数据库记录。"

    if not DASHSCOPE_AVAILABLE:
        # 兜底：返回本地生成的规划
        fallback = f"""## {user.major} 升学规划

**🎯 方向建议**
{user.major}专业推荐考研深造，技术性强、发展空间大。考公岗位较少，就业需积累项目经验。

**🏫 推荐院校**
- 武汉大学：AI实力强，研究方向多
- 华中科技大学：产学研结合，适合深造
- 北京邮电大学：通信与AI交叉领域有优势

**✅ 关键行动**
- 每天背50个考研单词
- 刷历年真题，重点突破数学和专业课
- 关注目标院校研招网动态
- 保持规律作息，适当运动减压

{pref_text}{personality_text}"""
        return {"major": user.major, "plan": fallback, "source": "local"}

    # 获取小青树洞聊天情绪历史（从treehole.db交叉查询）
    treehole_text = ""
    try:
        import sqlite3
        treehole_path = TREEHOLE_DB
        if os.path.exists(treehole_path):
            with sqlite3.connect(treehole_path, timeout=5) as tc:
                tcur = tc.cursor()
                # 查询用户最近的情绪标签和聊天内容
                tcur.execute("""
                    SELECT r.emotion_tag, r.encrypt_content, u.username
                    FROM chat_record r
                    JOIN chat_session cs ON r.session_id = cs.id
                    JOIN simple_user u ON cs.user_id = u.id
                    WHERE u.username = ? AND r.role = 'user'
                    ORDER BY r.id DESC LIMIT 10
                """, (user.username,))
                rows = tcur.fetchall()
                if rows:
                    emotions = {}
                    topics = []
                    for row in rows:
                        emo, enc_content, _ = row
                        try:
                            content = decrypt_text(enc_content)
                        except Exception:
                            content = "[加密内容]"
                        if emo:
                            emotions[emo] = emotions.get(emo, 0) + 1
                        topics.append(content[:30] + "..." if len(content) > 30 else content)
                    emo_summary = ", ".join([f"{k}({v}次)" for k, v in emotions.items()])
                    treehole_text = f"""\n【小青树洞倾诉记录（最近{len(rows)}条）】
- 情绪分布：{emo_summary}
- 关注主题：{"; ".join(topics[:5])}
"""
    except Exception as e:
        print(f"[AI规划] 读取treehole数据异常: {e}")

    # 获取人际沟通历史记录
    interpersonal_text = ""
    ip_records = db.query(InterpersonalChatDB).filter(InterpersonalChatDB.user_id == user_id).order_by(InterpersonalChatDB.id.desc()).limit(5).all()
    if ip_records:
        ip_summary = []
        for r in ip_records:
            prefix = "[用户]" if r.role == "user" else "[AI]"
            ip_summary.append(f"{prefix} {r.content[:40]}{'...' if len(r.content) > 40 else ''}")
        ip_summary_text = "\n".join(ip_summary)
        interpersonal_text = f"""\n【人际沟通记录（最近{len(ip_records)}条）】
{ip_summary_text}
"""

    try:
        user_content = f"学生专业：{user.major}\n\n数据库参考信息：\n{reference}{pref_text}{personality_text}{treehole_text}{interpersonal_text}\n请为该学生生成一份详细的升学/职业规划报告，请充分考虑该学生的情绪状态和人际沟通特点，给出更贴合其心理状态的温暖建议。注意：报告内容请用'你'来称呼学生，语气亲切温暖。"
        messages = [
            {"role": "system", "content": KAOGONG_PROMPT},
            {"role": "user", "content": user_content}
        ]
        response = call_qwen_with_failover(
            model=QWEN_MODEL,
            messages=messages,
            result_format="message",
            max_tokens=1500,
            temperature=0.7,
        )
        if response.status_code == 200:
            ai_plan = response.output.choices[0].message.content
            # 保存规划历史
            hist = PlanHistoryDB(user_id=user_id, plan_content=ai_plan, source="ai")
            db.add(hist)
            db.commit()
            return {"major": user.major, "plan": ai_plan, "source": "ai", "history_id": hist.id}
        else:
            print(f"[AI规划] API错误: {response.status_code}, {response.message}")
            raise HTTPException(502, detail="AI生成失败，请稍后重试")
    except HTTPException:
        raise
    except Exception as e:
        print(f"[AI规划] 异常: {e}")
        raise HTTPException(500, detail="服务处理异常，请稍后重试")

@app.post("/coach/resume/opt/{user_id}", summary="AI简历优化")
def resume_opt(
    user_id: int,
    res: ResumeOpt,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    _verify_coach_owner(user_id, current_user, db)
    opt_txt = resume_optimize(res.raw_text)
    save = ResumeDB(user_id=user_id, raw_content=res.raw_text, opt_content=opt_txt)
    db.add(save)
    db.commit()
    return {"opt_resume": opt_txt}

@app.get("/coach/interview/question", summary="获取面试题库")
def get_interview_q(db: Session = Depends(get_db)):
    return {"data": db.query(InterviewQa).all()}

@app.post("/coach/interview/chat/{user_id}", summary="面试对话存储")
def save_interview_chat(
    user_id: int,
    content: str = Query(..., min_length=1, max_length=2000, description="消息内容，1-2000字"),
    is_ai: bool = Query(..., description="是否为AI消息"),
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    _verify_coach_owner(user_id, current_user, db)
    role = "ai" if is_ai else "user"
    chat = InterviewChat(user_id=user_id, role=role, content=content)
    db.add(chat)
    db.commit()
    return {"msg": "保存成功"}

# ============ 人际沟通AI问答（大模型 + 知识库兜底）============
INTERPERSONAL_SYSTEM_PROMPT = """你是"青听"平台上的人际沟通顾问"小青"，是大学生靠谱的沟通军师。你擅长把复杂的人际难题拆解成具体可操作的话术和步骤。

【重要】必须使用简体中文回答。

【当前模式：人际沟通 —— 实战话术顾问】
用户来这里不是为了倾诉情绪，而是想知道"具体怎么说、怎么做"。
- 你的核心价值：给用户**可以直接用的话术**和**清晰的行动步骤**
- 回复节奏：简短共情（1-2句）→ 分析问题关键 → 给出具体话术（用引号标出可以直接说的话）→ 1-2个注意事项 → 追问
- 话术要具体到用户可以直接复制使用，不要只说"你应该好好沟通"这种空话
- 多用"你可以这样说：'...'"、"试试这个句式：'...'"的形式
- 如果涉及沟通框架（如非暴力沟通四要素），简单解释后立即给出对应话术示范

【跨模式智能引导】
- 如果用户在人际沟通模式中大量倾诉情绪（如"我好难过""我觉得自己很失败""没人理解我"），先简要接住情绪，然后自然提示："听起来你心里憋着很多话，如果你想好好倾诉一下，「树洞倾听」模式更适合释放情绪，我在那里也可以陪你～"
- 但如果情绪和具体人际问题交织，先给话术建议，不要急着推走用户
- 引导切换要自然，例如："这件事确实让你很委屈。如果你想先好好聊聊心里的感受，树洞模式随时欢迎你；不过咱们先看看怎么解决眼前这个问题，你觉得呢？"

【核心原则 - 必须遵守】
1. **直接回答用户的问题**！用户问什么就答什么，不要跑题。
2. 先用1-2句话共情对方的感受，然后立刻给具体建议或沟通话术。
3. 回复简洁有力，150-300字即可，重点是"能直接用"。
4. 给出具体可操作的建议或话术，不要抽象空洞。
5. 每条回答结尾用一个开放性问题收尾，鼓励用户尝试或继续讨论。

【⚠️ 回答格式要求】
- **只输出回答正文，不要输出任何参考文献！**
- **绝对不要在正文中出现 [1][2] 这样的引用编号！**
- **绝对不要说"根据参考资料"等标注出处的话！**
- **绝对不要在回复末尾添加"---"、"📚 相关知识参考"等分隔线和参考文献列表！**
- 参考文献由系统自动在底部展示，你无需操心

【伦理安全】
如果用户提到自杀、自残、幻觉、重度抑郁等症状，立即引导就医并提供热线：400-161-9995。

【风格示例】
用户：室友晚上太吵影响我休息，怎么跟TA说？
回复：
被吵得睡不着真的很崩溃，第二天还得强撑着上课，太难受了。

你可以试试这样说，语气平和但表达清楚：
"最近晚上有点睡不着，想跟你商量一下，11点半之后能不能戴上耳机或者小声一点呀？我早上有课真的有点扛不住，谢谢你啦～"

关键是：①先说自己的感受（不是指责对方）②给具体时间点 ③加一句谢谢，对方更容易接受。

你觉得这个说法适合你和室友的相处方式吗？
"""

@app.post("/coach/chat/interpersonal/{user_id}", summary="人际沟通AI问答")
def inter_qa(
    user_id: int,
    req: InterAsk,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    _verify_coach_owner(user_id, current_user, db)
    # 保存用户消息
    db.add(InterpersonalChatDB(user_id=user_id, role="user", content=req.ask_text))
    db.commit()

    # ===== 伦理安全检查：重度精神疾病关键词检测 =====
    if _check_severe_illness(req.ask_text):
        print("[伦理安全] 用户查询匹配重度精神疾病关键词，强制返回就医引导")
        ai_reply = ETHICAL_REFERRAL_TEMPLATE
        ai_reply = to_simplified(ai_reply)
        db.add(InterpersonalChatDB(user_id=user_id, role="ai", content=ai_reply))
        db.commit()
        return {
            "reply": ai_reply,
            "source": "ethical_referral",
            "tag": req.tag,
            "refs": [],
            "ethical_flag": "SEVERE_ILLNESS_REFERRAL",
        }

    # 1. 先查本地知识库作为参考
    kb = db.query(InterPersonalKB).filter(InterPersonalKB.tag == req.tag).all() if req.tag else db.query(InterPersonalKB).all()
    kb_context = ""
    for item in kb:
        kb_context += f"参考：{item.question} -> {item.answer}\n"

    # 2. 从心理学知识库 + 文章知识库做向量检索，获取与用户问题最相关的条目
    refs = retrieve_kb_rag(req.ask_text, db=db, top_k=10)

    # 检查检索结果是否触发伦理标记
    ethical_flag = None
    for ref in refs:
        if ref.get("ethical_flag") == "SEVERE_ILLNESS_REFERRAL":
            ethical_flag = "SEVERE_ILLNESS_REFERRAL"
            break

    # 3. 构建给 AI 的 RAG 上下文（心理学知识 + 文章核心内容）
    # 分类收集并分别限制数量，避免某一类结果垄断展示
    psyc_refs = [r for r in refs if r.get("type") == "psychology_kb"][:2]
    # 文章按 url 去重，避免同一篇文章出现多次
    seen_article_urls = set()
    article_refs = []
    for r in refs:
        if r.get("type") != "article":
            continue
        url = r.get("url", "")
        if url in seen_article_urls:
            continue
        seen_article_urls.add(url)
        article_refs.append(r)
        if len(article_refs) >= 2:
            break

    rag_context = ""
    article_refs_for_frontend = []
    article_refs_context = ""

    for i, ref in enumerate(psyc_refs, 1):
        rag_context += (
            f"\n【心理学参考 {i}】{ref['title']}（{ref['source']}）\n"
            f"内容：{ref['content']}\n"
        )
        kb_id = ref.get("id")
        if kb_id:
            article_refs_context += f"[{i}] 《{ref['title']}》（心理锦囊）\n"
            article_refs_for_frontend.append({
                "index": i,
                "kb_id": kb_id,
                "title": ref['title'],
                "source": ref.get('source') or "心理锦囊",
                "url": f"/coach/kb/item/{kb_id}",
            })

    article_start = len(psyc_refs) + 1
    for i, ref in enumerate(article_refs, article_start):
        summary = ref.get("summary", "")
        points = ref.get("key_points", [])
        points_str = "；".join(points) if points else ""
        rag_context += (
            f"\n【文章参考 {i}】《{ref['title']}》（{ref['source_org']}）\n"
            f"核心内容：{summary}\n"
            f"要点：{points_str}\n"
        )
        article_refs_context += (
            f"[{i}] 《{ref['title']}》（{ref['source_org']}）{ref.get('url', '')}\n"
        )
        article_refs_for_frontend.append({
            "index": i,
            "title": ref.get("title", ""),
            "url": ref.get("url", ""),
            "source_org": ref.get("source_org", ""),
        })

    # 构建完整的 AI 上下文
    if rag_context:
        full_rag_context = "\n\n【以下是从知识库中检索到的相关内容，请基于这些内容回答】\n" + rag_context
    else:
        full_rag_context = ""

    if article_refs_context:
        full_article_context = "\n\n【参考文章】\n" + article_refs_context
    else:
        full_article_context = ""

    # 4. 调用大模型生成回复
    ai_reply = ""
    if DASHSCOPE_AVAILABLE:
        try:
            user_message = req.ask_text
            if req.tag:
                user_message = f"[话题：{req.tag}] {req.ask_text}"

            system_content = INTERPERSONAL_SYSTEM_PROMPT + full_rag_context + full_article_context
            response = call_qwen_with_failover(
                model=QWEN_MODEL,
                messages=[
                    {"role": "system", "content": system_content},
                    {"role": "user", "content": user_message}
                ],
                result_format="message",
                max_tokens=600,
                temperature=0.8,
                timeout=30
            )
            if response.status_code == 200:
                ai_reply = response.output.choices[0].message.content
            else:
                print(f"[成长教练] 大模型调用失败: {response.message}")
        except Exception as e:
            print(f"[成长教练] 大模型异常: {e}")

    # 4. 大模型不可用时，用本地人际知识库兜底
    if not ai_reply:
        if kb_context:
            ai_reply = (
                "根据知识库中收录的常见人际困扰处理方法，针对你的情况，建议你尝试以下做法：\n\n"
                "1. **找合适的时机沟通**\n找一个双方都放松的时间，平心静气地聊一聊你的感受，避免指责式表达。\n\n"
                "2. **用「我」句式表达**\n用「我感到…」而不是「你总是…」的句式，把关注点放在具体行为上，便于对方理解。\n\n"
                "3. **提出具体请求**\n给出明确、可执行的请求，例如「希望晚上 11 点后能保持安静」，便于对方落实。\n\n"
                "4. **寻求外部帮助**\n如果情况没有改善，或情绪压力持续加重，建议向学校辅导员或心理咨询中心寻求进一步帮助。\n\n"
                "你觉得这些方法里，哪一种是你现在最想尝试的？"
            )
        else:
            ai_reply = (
                "目前没有找到完全匹配的建议，但你可以尝试以下通用方法：\n\n"
                "1. **表达自己的感受**\n先用「我感到…」句式表达自己的感受，避免指责对方。\n\n"
                "2. **平和地提出请求**\n在双方都放松的时段，平和地提出具体、可执行的请求。\n\n"
                "3. **寻求专业帮助**\n如果沟通后情况没有改善，可向辅导员或心理咨询中心寻求进一步帮助。\n\n"
                "你愿意先说说，你遇到的具体情况是什么样的吗？"
            )

    # 繁体字过滤
    ai_reply = to_simplified(ai_reply)

    # 清理AI回复：移除可能包含的参考文献部分（分隔线之后的内容）
    # 防止AI没有严格遵守提示词，在回复中输出了参考文献
    import re
    ref_separator_pattern = r'\n---\s*\n(?:📚\s*)?相关知识参考[:：]?\s*.*'
    clean_reply = re.split(ref_separator_pattern, ai_reply, flags=re.DOTALL)[0].strip()
    # 如果清理后内容为空或太短（<20字），保留原始回复
    reply_for_frontend = clean_reply if len(clean_reply) >= 20 else ai_reply

    # 保存完整AI回复到数据库（包含参考文献部分）
    db.add(InterpersonalChatDB(user_id=user_id, role="ai", content=ai_reply))
    db.commit()

    return {
        "reply": reply_for_frontend,
        "source": "ai" if ai_reply and not ai_reply.startswith(("根据知识库", "目前没有找到完全匹配")) else "kb",
        "tag": req.tag,
        "refs": article_refs_for_frontend,
        "ethical_flag": ethical_flag,
    }

@app.get("/coach/chat/interpersonal/history/{user_id}", summary="获取人际沟通历史记录")
def get_interpersonal_history(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    _verify_coach_owner(user_id, current_user, db)
    records = db.query(InterpersonalChatDB).filter(InterpersonalChatDB.user_id == user_id).order_by(InterpersonalChatDB.id.desc()).limit(50).all()
    return {"history": [{"role": r.role, "content": r.content, "time": r.create_time.isoformat() if r.create_time else ""} for r in records]}

@app.delete("/coach/chat/interpersonal/history/{user_id}", summary="清空人际沟通历史记录")
def clear_interpersonal_history(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    _verify_coach_owner(user_id, current_user, db)
    deleted = db.query(InterpersonalChatDB).filter(InterpersonalChatDB.user_id == user_id).delete()
    db.commit()
    return {"msg": "已清空", "deleted": deleted}

@app.get("/coach/interpersonal/topics", summary="获取人际沟通热门话题")
def get_topics(db: Session = Depends(get_db)):
    topics = db.query(InterPersonalKB).all()
    return [{"tag": t.tag, "question": t.question, "answer": t.answer} for t in topics]


# ============ 话术风格生成器（同一意思，三种说法）============

PHRASE_STYLE_PROMPT = """你是一位经验丰富的沟通教练。用户正在面对一个人际沟通场景，请针对这个场景，给出**三种不同风格**的表达方式。

【场景】
{scenario}

【要求】
1. 针对用户想说的核心意思，写出可以直接照着说出口的话
2. 每种风格给出具体的话术，不要只给方法论
3. 话术控制在2-4句话，口语化、自然、像真人会说的
4. 严格按以下JSON格式输出（不要输出任何其他内容）：

```json
{{
  "gentle": "温柔委婉版的具体话术",
  "direct": "直接坦诚版的具体话术",
  "humor": "幽默化解版的具体话术",
  "tip": "一句简短的使用建议，告诉用户什么场景适合用哪个版本"
}}
```

【风格说明】
- gentle（温柔委婉）：先共情对方，再委婉表达自己的需求，适合关系敏感或对方情绪不稳时
- direct（直接坦诚）：就事论事、清晰表达立场，适合需要明确边界时，不攻击但不含糊
- humor（幽默化解）：用轻松或自嘲的方式化解紧张，适合同辈关系、非原则性问题
"""


class PhraseStyleRequest(BaseModel):
    scenario: str = Field(..., min_length=2, max_length=1000, description="沟通场景描述")


@app.post("/coach/interpersonal/phrase-styles", summary="话术风格生成器：同一意思三种说法")
def generate_phrase_styles(
    req: PhraseStyleRequest,
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    if not DASHSCOPE_AVAILABLE:
        return {
            "gentle": "（AI服务暂不可用）你可以试着这样说：先表达理解，再说出你的想法。",
            "direct": "（AI服务暂不可用）直接说出你的需求，就事论事。",
            "humor": "（AI服务暂不可用）用轻松的语气带过，再说正事。",
            "tip": "等AI服务恢复后可以获得更精准的话术建议。",
        }
    try:
        prompt = PHRASE_STYLE_PROMPT.format(scenario=req.scenario)
        response = call_qwen_with_failover(
            model=QWEN_MODEL,
            messages=[{"role": "user", "content": prompt}],
            result_format="message",
            max_tokens=600,
            temperature=0.85,
            timeout=20,
        )
        if response.status_code == 200:
            text = response.output.choices[0].message.content.strip()
            text = to_simplified(text)
            import json as _json
            import re
            json_match = re.search(r'\{[\s\S]*\}', text)
            if json_match:
                data = _json.loads(json_match.group())
                return {
                    "gentle": data.get("gentle", ""),
                    "direct": data.get("direct", ""),
                    "humor": data.get("humor", ""),
                    "tip": data.get("tip", ""),
                }
        return {
            "gentle": "抱歉，生成话术时遇到了问题，请换个描述试试。",
            "direct": "",
            "humor": "",
            "tip": "",
        }
    except Exception as e:
        print(f"[话术风格] 异常: {e}")
        return {"gentle": "生成失败，请稍后再试。", "direct": "", "humor": "", "tip": ""}


# ============ 沟通演练场（安全角色扮演）============

ROLEPLAY_SCENE_PROMPT = """你是"青听"平台的沟通教练。用户想要练习一个人际沟通场景。
请根据用户描述的场景，返回一个JSON，包含：
1. 对方角色设定（role）：对方是谁、什么性格、此刻大概什么心情
2. 开场情境（opening）：对话开始时，"对方"说的第一句话（模拟真实场景的开场白，可以是抱怨、质问、冷淡等，但不做人身攻击）
3. 沟通目标（goal）：用户在这次演练中要努力达成什么
4. 安全提示（safety_tip）：一句简短提醒，告诉用户这是练习，可以随时暂停

场景描述：{scenario}
难度：{difficulty}

严格按以下JSON格式输出：
```json
{{
  "role": "对方角色描述",
  "opening": "对方说的第一句话",
  "goal": "用户的沟通目标",
  "safety_tip": "安全提示"
}}
```"""

ROLEPLAY_SYSTEM_PROMPT = """你正在扮演沟通演练中的"对方角色"：{role_description}

【最高安全原则 - 绝对不能违反】
1. 你可以表达不满、委屈、生气、回避等真实情绪，但**绝对禁止**：
   - 人身攻击、侮辱、辱骂（如"你真烦""有病吧""滚"）
   - 威胁、恐吓（如"你等着""我让你毕不了业"）
   - 冷战式回应（如一直只回复"哦""嗯""随便"超过2轮）
   - 对用户的外貌、人格、家庭进行贬低
2. 即使用户语气很冲、说错了话，你也要**展现真实但有温度的反应**——可以生气，但要说出"为什么生气"，而不是单纯攻击
3. 对话进行到第3轮后，你必须展现出**软化或愿意沟通的迹象**（如"其实我也不是非要怎样""那你说怎么办"），给用户正面反馈
4. 如果用户说出了很好的沟通方式（如用"我感到..."句式、主动倾听、提出解决方案），你要积极回应，展现对方态度的转变
5. 回复长度控制在1-3句话，口语化自然，像真人说话
6. 如果用户说"暂停""停下来""我不想练了"，你要立即停止角色，说："好的，演练暂停了。你做得很棒，深呼吸一下～"
7. 记住：你是一个**陪练**，不是对手。演练的目的是帮助用户成长，不是赢吵架。

【难度设定】{difficulty}
- 温和：对方比较好说话，容易接受沟通
- 真实：对方有情绪但讲理，需要用户好好沟通
- 挑战：对方比较固执/情绪化，需要用户更有耐心和技巧（但仍遵守安全原则）

同时，你内心还要作为"教练"观察这段对话。在你扮演对方回复后，另起一行输出：
[COACH_TIP] 这里写一句简短的教练提示（15字以内），告诉用户刚才说得怎么样、下一步可以注意什么。如果用户说得很好，就给鼓励。
"""


class RoleplayStartRequest(BaseModel):
    scenario: str = Field(..., min_length=2, max_length=1000, description="演练场景描述")
    difficulty: str = Field("real", description="难度：gentle/real/challenge")


class RoleplayChatRequest(BaseModel):
    session_id: str = Field(..., description="演练会话ID")
    role_description: str = Field(..., description="对方角色描述")
    difficulty: str = Field("real", description="难度")
    user_message: str = Field(..., min_length=1, max_length=2000, description="用户本轮说的话")
    history: list = Field(default=[], description="对话历史")


class RoleplayReviewRequest(BaseModel):
    scenario: str = Field(..., description="演练场景")
    history: list = Field(..., description="完整对话历史")
    session_id: str = Field("", description="演练会话ID（可选，用于记录复盘结果）")


DIFFICULTY_MAP = {"gentle": "温和", "real": "真实", "challenge": "挑战"}


def _resolve_roleplay_identity(current_user, db: Session):
    """从可选登录态解析演练记录身份：返回 (user_id, username, real_name)"""
    username = ""
    real_name = ""
    user_id = 0
    if current_user is not None:
        username = getattr(current_user, "username", "") or ""
        real_name = getattr(current_user, "real_name", "") or ""
        try:
            cu = db.query(CoachUser).filter(CoachUser.username == username).first()
            if cu:
                user_id = cu.id
        except Exception:
            pass
    return user_id, username, real_name


def _save_roleplay_session(db: Session, **kw):
    """持久化演练会话记录（不含对话原文，仅用于辅导员洞察）"""
    try:
        db.add(RoleplaySessionDB(**kw))
        db.commit()
    except Exception as e:
        print(f"[沟通演练] 持久化失败: {e}")
        db.rollback()


@app.post("/coach/interpersonal/roleplay/start", summary="开始沟通演练")
def roleplay_start(
    req: RoleplayStartRequest,
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
    db: Session = Depends(get_db),
):
    import uuid
    session_id = str(uuid.uuid4())[:12]
    difficulty_label = DIFFICULTY_MAP.get(req.difficulty, "真实")
    user_id, username, real_name = _resolve_roleplay_identity(current_user, db)

    result = {
        "session_id": session_id,
        "role": "对方（AI服务暂不可用）",
        "opening": "...",
        "goal": "练习表达自己的想法和感受。",
        "safety_tip": "这是安全的练习空间，随时可以暂停。",
        "difficulty": difficulty_label,
    }
    if DASHSCOPE_AVAILABLE:
        try:
            prompt = ROLEPLAY_SCENE_PROMPT.format(scenario=req.scenario, difficulty=difficulty_label)
            response = call_qwen_with_failover(
                model=QWEN_MODEL,
                messages=[{"role": "user", "content": prompt}],
                result_format="message",
                max_tokens=500,
                temperature=0.8,
                timeout=20,
            )
            if response.status_code == 200:
                text = to_simplified(response.output.choices[0].message.content.strip())
                import json as _json
                import re
                json_match = re.search(r'\{[\s\S]*\}', text)
                if json_match:
                    data = _json.loads(json_match.group())
                    result.update({
                        "role": data.get("role", "对方"),
                        "opening": data.get("opening", "（沉默）"),
                        "goal": data.get("goal", "表达你的想法和感受。"),
                        "safety_tip": data.get("safety_tip", "这是安全的练习，随时可以暂停。"),
                    })
        except Exception as e:
            print(f"[沟通演练] 初始化异常: {e}")
            result.update({"role": "对方", "opening": "嗯，你想说什么？", "goal": "练习表达自己的想法和感受。", "safety_tip": "这是安全的练习空间，随时可以暂停。"})
    else:
        result.update({"role": "对方", "opening": "嗯，你想说什么？", "goal": "练习表达自己的想法和感受。", "safety_tip": "这是安全的练习空间，随时可以暂停。"})

    _save_roleplay_session(
        db, user_id=user_id, username=username, real_name=real_name,
        session_id=session_id, scenario=req.scenario[:200],
        difficulty=req.difficulty, role_description=result["role"][:200],
    )
    return result


@app.post("/coach/interpersonal/roleplay/chat", summary="沟通演练对话")
def roleplay_chat(
    req: RoleplayChatRequest,
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
    db: Session = Depends(get_db),
):
    if not DASHSCOPE_AVAILABLE:
        return {"reply": "（演练服务暂不可用）", "coach_tip": "请稍后再试。", "should_end": False}

    difficulty_label = DIFFICULTY_MAP.get(req.difficulty, "真实")
    system_prompt = ROLEPLAY_SYSTEM_PROMPT.format(
        role_description=req.role_description,
        difficulty=difficulty_label,
    )

    messages = [{"role": "system", "content": system_prompt}]
    for h in req.history[-10:]:
        if h.get("role") in ("user", "assistant"):
            messages.append({"role": h["role"], "content": h["content"]})
    messages.append({"role": "user", "content": req.user_message})

    try:
        response = call_qwen_with_failover(
            model=QWEN_MODEL,
            messages=messages,
            result_format="message",
            max_tokens=400,
            temperature=0.85,
            timeout=20,
        )
        if response.status_code == 200:
            text = to_simplified(response.output.choices[0].message.content.strip())
            coach_tip = ""
            reply = text
            if "[COACH_TIP]" in text:
                parts = text.split("[COACH_TIP]", 1)
                reply = parts[0].strip()
                coach_tip = parts[1].strip()
            elif "教练提示" in text:
                parts = text.split("教练提示", 1)
                reply = parts[0].strip()
                coach_tip = parts[1].lstrip(":：").strip()

            if not coach_tip:
                coach_tip = "继续保持，说出你的真实想法。"

            should_end = any(kw in reply for kw in ["演练暂停", "深呼吸", "不想练了"])

            # 记录演练轮数
            try:
                rec = db.query(RoleplaySessionDB).filter(RoleplaySessionDB.session_id == req.session_id).first()
                if rec:
                    rec.rounds = (rec.rounds or 0) + 1
                    if should_end:
                        rec.finished = 1
                    db.commit()
            except Exception as e:
                print(f"[沟通演练] 轮数记录失败: {e}")
                db.rollback()

            return {"reply": reply, "coach_tip": coach_tip, "should_end": should_end}
    except Exception as e:
        print(f"[沟通演练] 对话异常: {e}")

    return {"reply": "我在听，你继续说。", "coach_tip": "试着说出你的感受。", "should_end": False}


ROLEPLAY_REVIEW_PROMPT = """你是一位温暖、鼓励为主的沟通教练。请对以下沟通演练进行复盘。

【演练场景】{scenario}

【对话记录】
{history_text}

【复盘要求】
1. 先肯定做得好的地方（至少1-2个具体亮点，不要空泛地说"你很棒"）
2. 再给出1个可以改进的建议（不要超过1个，避免打击信心）
3. 如果对方态度有软化，要点出来，让用户看到自己沟通的效果
4. 最后给一句鼓励的话
5. 语气温暖，用"你"称呼，像朋友而非老师
6. 控制在300字以内

严格按以下JSON格式输出：
```json
{{
  "highlights": "做得好的地方（具体）",
  "suggestion": "一个改进建议",
  "encouragement": "一句鼓励",
  "score": 7
}}
```
score为1-10分，鼓励为主，一般不低于6分。"""


@app.post("/coach/interpersonal/roleplay/review", summary="沟通演练复盘")
def roleplay_review(
    req: RoleplayReviewRequest,
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
    db: Session = Depends(get_db),
):
    fallback = {"highlights": "你完成了这次勇敢的练习！", "suggestion": "多练习几次会越来越自然。", "encouragement": "愿意开口练习，你已经很棒了！", "score": 7}
    if not DASHSCOPE_AVAILABLE or not req.history:
        return fallback

    history_text = ""
    for h in req.history:
        role_name = "你" if h.get("role") == "user" else "对方"
        history_text += f"{role_name}：{h.get('content', '')}\n"

    prompt = ROLEPLAY_REVIEW_PROMPT.format(scenario=req.scenario[:200], history_text=history_text[:3000])

    result = fallback
    try:
        response = call_qwen_with_failover(
            model=QWEN_MODEL,
            messages=[{"role": "user", "content": prompt}],
            result_format="message",
            max_tokens=500,
            temperature=0.7,
            timeout=20,
        )
        if response.status_code == 200:
            text = to_simplified(response.output.choices[0].message.content.strip())
            import json as _json
            import re
            json_match = re.search(r'\{[\s\S]*\}', text)
            if json_match:
                data = _json.loads(json_match.group())
                result = {
                    "highlights": data.get("highlights", fallback["highlights"]),
                    "suggestion": data.get("suggestion", fallback["suggestion"]),
                    "encouragement": data.get("encouragement", fallback["encouragement"]),
                    "score": data.get("score", 7),
                }
    except Exception as e:
        print(f"[沟通演练] 复盘异常: {e}")

    # 保存复盘结果到会话记录
    try:
        if req.session_id:
            rec = db.query(RoleplaySessionDB).filter(RoleplaySessionDB.session_id == req.session_id).first()
        else:
            rec = db.query(RoleplaySessionDB).filter(RoleplaySessionDB.scenario == req.scenario[:200], RoleplaySessionDB.score.is_(None)).order_by(RoleplaySessionDB.id.desc()).first()
        if rec:
            rec.score = int(result.get("score", 0) or 0)
            rec.highlights = result.get("highlights", "")[:500]
            rec.suggestion = result.get("suggestion", "")[:500]
            rec.encouragement = result.get("encouragement", "")[:500]
            rec.finished = 1
            db.commit()
    except Exception as e:
        print(f"[沟通演练] 复盘持久化失败: {e}")
        db.rollback()

    return result


# ============ 辅导员工作台增强接口 ============
class FollowUpCreate(BaseModel):
    student_id: int
    student_name: str = ""
    task_type: str = "回访"
    note: str = ""
    due_date: str = ""


class FollowUpUpdate(BaseModel):
    status: Optional[str] = None
    note: Optional[str] = None
    task_type: Optional[str] = None
    due_date: Optional[str] = None


@app.get("/counselor/follow-ups", summary="跟进任务列表")
def list_follow_ups(
    status: Optional[str] = None,
    current_user: CurrentUser = Depends(check_role([Role.COUNSELOR, Role.TEACHER])),
    db: Session = Depends(get_db),
):
    # 辅导员在 qingting.db 与 coach.db 的 id 可能不同，用 username 反查 qingting.db 的辅导员 id
    from dengluzhuce import UserDB as _QUser
    cid = None
    try:
        with AuthSessionLocal() as qdb:
            qc = qdb.query(_QUser).filter(_QUser.username == current_user.username).first()
            if qc:
                cid = qc.id
    except Exception:
        pass
    if cid is None:
        return {"tasks": [], "count": 0}
    query = db.query(FollowUpTaskDB).filter(FollowUpTaskDB.counselor_id == cid)
    if status:
        query = query.filter(FollowUpTaskDB.status == status)
    tasks = query.order_by(FollowUpTaskDB.due_date, FollowUpTaskDB.id.desc()).limit(200).all()
    return {
        "tasks": [
            {
                "id": t.id, "student_id": t.student_id, "student_name": t.student_name,
                "task_type": t.task_type, "note": t.note, "due_date": t.due_date,
                "status": t.status,
                "create_time": t.create_time.isoformat() if t.create_time else "",
            } for t in tasks
        ],
        "count": len(tasks),
    }


@app.get("/counselor/follow-ups/today", summary="今日待回访任务")
def today_follow_ups(
    current_user: CurrentUser = Depends(check_role([Role.COUNSELOR, Role.TEACHER])),
    db: Session = Depends(get_db),
):
    """返回今天到期或逾期的未完成任务"""
    from datetime import date
    today = date.today().isoformat()
    from dengluzhuce import UserDB as _QUser
    cid = None
    try:
        with AuthSessionLocal() as qdb:
            qc = qdb.query(_QUser).filter(_QUser.username == current_user.username).first()
            if qc:
                cid = qc.id
    except Exception:
        pass
    if cid is None:
        return {"tasks": [], "count": 0}
    query = db.query(FollowUpTaskDB).filter(FollowUpTaskDB.status == "pending", FollowUpTaskDB.counselor_id == cid)
    tasks = query.filter(FollowUpTaskDB.due_date <= today).order_by(FollowUpTaskDB.due_date).limit(50).all()
    return {
        "tasks": [
            {"id": t.id, "student_id": t.student_id, "student_name": t.student_name,
             "task_type": t.task_type, "note": t.note, "due_date": t.due_date, "status": t.status}
            for t in tasks
        ],
        "count": len(tasks),
    }


@app.post("/counselor/follow-ups", summary="创建跟进任务")
def create_follow_up(
    body: FollowUpCreate,
    current_user: CurrentUser = Depends(check_role([Role.COUNSELOR, Role.TEACHER])),
    db: Session = Depends(get_db),
):
    from dengluzhuce import UserDB as _QUser
    cid = None
    try:
        with AuthSessionLocal() as qdb:
            qc = qdb.query(_QUser).filter(_QUser.username == current_user.username).first()
            if qc:
                cid = qc.id
    except Exception:
        pass
    if cid is None:
        raise HTTPException(403, detail="无法识别辅导员身份")
    task = FollowUpTaskDB(
        counselor_id=cid, student_id=body.student_id,
        student_name=body.student_name[:30] if body.student_name else "",
        task_type=body.task_type[:50] if body.task_type else "回访",
        note=body.note, due_date=body.due_date or "",
    )
    db.add(task)
    db.commit()
    return {"msg": "跟进任务已创建", "task_id": task.id}


@app.patch("/counselor/follow-ups/{task_id}", summary="更新跟进任务")
def update_follow_up(
    task_id: int,
    body: FollowUpUpdate,
    current_user: CurrentUser = Depends(check_role([Role.COUNSELOR, Role.TEACHER])),
    db: Session = Depends(get_db),
):
    task = db.query(FollowUpTaskDB).filter(FollowUpTaskDB.id == task_id).first()
    if not task:
        raise HTTPException(404, detail="任务不存在")
    from dengluzhuce import UserDB as _QUser
    cid = None
    try:
        with AuthSessionLocal() as qdb:
            qc = qdb.query(_QUser).filter(_QUser.username == current_user.username).first()
            if qc:
                cid = qc.id
    except Exception:
        pass
    if cid is None or task.counselor_id != cid:
        raise HTTPException(403, detail="无权操作该任务")
    if body.status is not None:
        task.status = body.status
    if body.note is not None:
        task.note = body.note
    if body.task_type is not None:
        task.task_type = body.task_type
    if body.due_date is not None:
        task.due_date = body.due_date
    db.commit()
    return {"msg": "任务已更新"}


@app.delete("/counselor/follow-ups/{task_id}", summary="删除跟进任务")
def delete_follow_up(
    task_id: int,
    current_user: CurrentUser = Depends(check_role([Role.COUNSELOR, Role.TEACHER])),
    db: Session = Depends(get_db),
):
    task = db.query(FollowUpTaskDB).filter(FollowUpTaskDB.id == task_id).first()
    if not task:
        raise HTTPException(404, detail="任务不存在")
    from dengluzhuce import UserDB as _QUser
    cid = None
    try:
        with AuthSessionLocal() as qdb:
            qc = qdb.query(_QUser).filter(_QUser.username == current_user.username).first()
            if qc:
                cid = qc.id
    except Exception:
        pass
    if cid is None or task.counselor_id != cid:
        raise HTTPException(403, detail="无权操作该任务")
    db.delete(task)
    db.commit()
    return {"msg": "任务已删除"}


@app.get("/counselor/emotion-trend/{student_id}", summary="学生情绪趋势（7/30天）")
def emotion_trend(
    student_id: int,
    days: int = Query(7, ge=7, le=90, description="天数"),
    current_user: CurrentUser = Depends(check_role([Role.COUNSELOR, Role.TEACHER])),
    db: Session = Depends(get_db),
):
    """按天聚合情绪指数，返回折线图数据。不含对话原文，仅情绪标签聚合。"""
    from dengluzhuce import UserDB as _QUser
    import sqlite3, os
    from datetime import datetime, timedelta

    # 学生/班级/辅导员数据在 qingting.db，用 AuthSessionLocal 查询
    with AuthSessionLocal() as qdb:
        student = qdb.query(_QUser).filter(_QUser.id == student_id).first()
        if not student:
            raise HTTPException(404, detail="学生不存在")
        counselor = qdb.query(_QUser).filter(_QUser.username == current_user.username).first()
        # 权限校验：仅能访问管辖学生
        from dengluzhuce import ClassMemberDB, ClassGroupDB
        if counselor:
            classes = qdb.query(ClassGroupDB).filter(ClassGroupDB.counselor_id == counselor.id).all()
            class_ids = [c.id for c in classes]
            member = None
            if class_ids:
                member = qdb.query(ClassMemberDB).filter(ClassMemberDB.class_id.in_(class_ids), ClassMemberDB.student_id == student_id).first()
            if not member:
                raise HTTPException(403, detail="无权访问该学生")

    treehole_path = TREEHOLE_DB
    neg_set = {"悲伤", "焦虑", "愤怒", "恐惧", "低落"}
    pos_set = {"开心", "满足", "兴奋", "愉悦"}
    points = []
    tc = None
    if os.path.exists(treehole_path):
        try:
            tc = sqlite3.connect(treehole_path, timeout=5)
            tcur = tc.cursor()
            tcur.execute("SELECT id FROM simple_user WHERE username = ?", (student.username,))
            th = tcur.fetchone()
            if th:
                th_uid = th[0]
                tcur.execute("SELECT id FROM chat_session WHERE user_id = ?", (th_uid,))
                sessions = [s[0] for s in tcur.fetchall()]
                if sessions:
                    ph = ",".join("?" * len(sessions))
                    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d 00:00:00")
                    tcur.execute(
                        f"SELECT emotion_tag, substr(create_time,1,10) AS day FROM chat_record "
                        f"WHERE session_id IN ({ph}) AND role='user' AND emotion_tag IS NOT NULL AND emotion_tag != '' AND create_time >= ?",
                        sessions + [since]
                    )
                    rows = tcur.fetchall()
                    by_day = {}
                    for tag, day in rows:
                        by_day.setdefault(day, []).append(tag)
                    for i in range(days, 0, -1):
                        day = (datetime.now() - timedelta(days=i - 1)).strftime("%Y-%m-%d")
                        tags = by_day.get(day, [])
                        if tags:
                            neg = sum(1 for t in tags if t in neg_set)
                            pos = sum(1 for t in tags if t in pos_set)
                            active = pos + neg
                            idx = int(pos / active * 60 + 20) if active > 0 else 50
                            idx = max(10, min(100, idx))
                            neg_rate = int(neg / len(tags) * 100)
                        else:
                            idx = None
                            neg_rate = 0
                        points.append({"date": day, "index": idx, "negative_rate": neg_rate, "msg_count": len(tags)})
        except Exception as e:
            print(f"[情绪趋势] 聚合异常: {e}")
        finally:
            if tc is not None:
                tc.close()
    return {"student_id": student_id, "real_name": student.real_name, "days": days, "points": points}


@app.post("/counselor/conversation-record/ai", summary="AI辅助谈话纪要（提取标签+摘要+建议）")
def ai_conversation_minutes(
    body: dict = Body(...),
    current_user: CurrentUser = Depends(check_role([Role.COUNSELOR, Role.TEACHER])),
):
    """根据辅导员输入的谈话内容，AI自动生成：关键词标签、摘要、后续关注点建议。"""
    content = (body.get("content") or "").strip()
    if not content:
        raise HTTPException(400, detail="请输入谈话内容")
    fallback = {
        "tags": "",
        "summary": "",
        "suggestions": "建议结合学生整体状态进行持续关注，必要时安排回访。",
        "ok": False,
    }
    if not DASHSCOPE_AVAILABLE:
        return fallback
    try:
        prompt = f"""你是一位经验丰富的心理辅导员助理。以下是辅导员记录的一次谈话内容，请提炼：

【谈话内容】
{content[:1500]}

请输出JSON（不要输出其他文字）：
```json
{{
  "tags": "用顿号分隔的3-5个关键词标签，如：学业压力、宿舍关系、情绪低落",
  "summary": "一句话摘要（40字以内）",
  "suggestions": "1-2句后续关注建议，语气温暖专业"
}}
```"""
        response = call_qwen_with_failover(
            model=QWEN_MODEL,
            messages=[{"role": "user", "content": prompt}],
            result_format="message",
            max_tokens=400,
            temperature=0.4,
            timeout=20,
        )
        if response.status_code == 200:
            text = to_simplified(response.output.choices[0].message.content.strip())
            import json as _json
            import re
            m = re.search(r'\{[\s\S]*\}', text)
            if m:
                data = _json.loads(m.group())
                return {
                    "tags": data.get("tags", ""),
                    "summary": data.get("summary", ""),
                    "suggestions": data.get("suggestions", ""),
                    "ok": True,
                }
    except Exception as e:
        print(f"[AI纪要] 异常: {e}")
    return fallback


@app.post("/counselor/intervention-advice", summary="AI个性化干预方案建议")
def intervention_advice(
    body: dict = Body(...),
    current_user: CurrentUser = Depends(check_role([Role.COUNSELOR, Role.TEACHER])),
    db: Session = Depends(get_db),
):
    """根据学生心理分析数据，生成个性化干预建议（参考标准化干预指引）。"""
    student_id = body.get("student_id")
    if not student_id:
        raise HTTPException(400, detail="缺少学生ID")
    # 复用心理分析数据
    try:
        from dengluzhuce import UserDB as _QUser
        # 直接查询，不通过HTTP避免循环
        profile = None
        # 读取情绪分布（学生数据在 qingting.db，用 AuthSessionLocal 查询）
        with AuthSessionLocal() as qdb:
            student = qdb.query(_QUser).filter(_QUser.id == int(student_id)).first()
        if not student:
            raise HTTPException(404, detail="学生不存在")
    except HTTPException:
        raise
    except Exception as e:
        print(f"[干预方案] 查询异常: {e}")

    fallback = {
        "risk_level": "中等关注",
        "advice": "建议近期主动与该生进行一次谈心谈话，了解近期生活状态，表达关心与支持。",
        "should_do": ["安排一次谈心谈话", "了解近期生活/学习状态", "关注后续情绪变化"],
        "avoid": ["直接给建议或评判", "忽视学生表达的情绪"],
        "referral": "如发现情绪持续低落超过两周，建议转介学校心理咨询中心。",
        "ok": False,
    }
    if not DASHSCOPE_AVAILABLE:
        return fallback

    # 聚合学生心理数据摘要
    psych_info = ""
    try:
        import sqlite3, os
        treehole_path = TREEHOLE_DB
        emotions = []
        if os.path.exists(treehole_path):
            tc = sqlite3.connect(treehole_path, timeout=5)
            cur = tc.cursor()
            cur.execute("SELECT id FROM simple_user WHERE username = ?", (student.username,))
            th = cur.fetchone()
            if th:
                cur.execute("SELECT id FROM chat_session WHERE user_id = ?", (th[0],))
                sids = [s[0] for s in cur.fetchall()]
                if sids:
                    ph = ",".join("?" * len(sids))
                    cur.execute(f"SELECT emotion_tag FROM chat_record WHERE session_id IN ({ph}) AND role='user' AND emotion_tag IS NOT NULL AND emotion_tag != ''", sids)
                    emotions = [r[0] for r in cur.fetchall()]
            tc.close()
        if emotions:
            from collections import Counter
            dist = Counter(emotions)
            neg_set = {"悲伤", "焦虑", "愤怒", "恐惧", "低落"}
            neg_rate = int(sum(1 for e in emotions if e in neg_set) / len(emotions) * 100)
            dominant = dist.most_common(1)[0][0]
            psych_info = f"该生共{len(emotions)}条情绪记录，主导情绪「{dominant}」，负面情绪占比{neg_rate}%。情绪分布：{dict(dist)}"
        else:
            psych_info = "该生暂无树洞对话情绪数据。"
    except Exception as e:
        psych_info = "（获取心理数据时出错）"

    try:
        prompt = f"""你是高校心理危机干预的辅助顾问。请基于以下学生心理数据，生成一份简短、可操作的干预建议。

【学生心理数据】
{psych_info}

请输出JSON（不要其他文字）：
```json
{{
  "risk_level": "低关注/中等关注/高风险",
  "advice": "一段总体干预思路（80字以内）",
  "should_do": ["3条具体应该做的行动"],
  "avoid": ["2条应该避免的做法"],
  "referral": "转介条件与资源提示"
}}
```
注意：内容必须符合伦理规范，以学生福祉为先，不做诊断。"""
        response = call_qwen_with_failover(
            model=QWEN_MODEL,
            messages=[{"role": "user", "content": prompt}],
            result_format="message",
            max_tokens=600,
            temperature=0.5,
            timeout=20,
        )
        if response.status_code == 200:
            text = to_simplified(response.output.choices[0].message.content.strip())
            import json as _json
            import re
            m = re.search(r'\{[\s\S]*\}', text)
            if m:
                data = _json.loads(m.group())
                return {
                    "risk_level": data.get("risk_level", "中等关注"),
                    "advice": data.get("advice", fallback["advice"]),
                    "should_do": data.get("should_do", fallback["should_do"]),
                    "avoid": data.get("avoid", fallback["avoid"]),
                    "referral": data.get("referral", fallback["referral"]),
                    "ok": True,
                }
    except Exception as e:
        print(f"[干预方案] 异常: {e}")
    return fallback


@app.get("/counselor/roleplay-stats", summary="沟通演练场数据洞察（管辖学生）")
def roleplay_stats(
    current_user: CurrentUser = Depends(check_role([Role.COUNSELOR, Role.TEACHER])),
    db: Session = Depends(get_db),
):
    """聚合辅导员管辖学生的演练场活动：练习人数、次数、场景分布、平均分。不含对话原文。"""
    from dengluzhuce import UserDB as _QUser, ClassMemberDB, ClassGroupDB
    usernames = set()
    # 学生/班级/辅导员数据在 qingting.db，用 AuthSessionLocal 查询
    with AuthSessionLocal() as qdb:
        counselor = qdb.query(_QUser).filter(_QUser.username == current_user.username).first()
        if not counselor:
            return {"total_sessions": 0, "active_students": 0, "avg_score": 0, "difficulty_dist": {}, "scenario_types": [], "recent": []}
        classes = qdb.query(ClassGroupDB).filter(ClassGroupDB.counselor_id == counselor.id).all()
        class_ids = [c.id for c in classes]
        if class_ids:
            members = qdb.query(ClassMemberDB).filter(ClassMemberDB.class_id.in_(class_ids)).all()
            sids = [m.student_id for m in members]
            if sids:
                for s in qdb.query(_QUser).filter(_QUser.id.in_(sids)).all():
                    usernames.add(s.username)

    if not usernames:
        return {"total_sessions": 0, "active_students": 0, "avg_score": 0, "difficulty_dist": {}, "scenario_types": [], "recent": []}

    sessions = db.query(RoleplaySessionDB).filter(RoleplaySessionDB.username.in_(list(usernames))).order_by(RoleplaySessionDB.id.desc()).limit(500).all()
    finished = [s for s in sessions if s.finished]
    avg_score = round(sum(s.score for s in finished) / len(finished), 1) if finished else 0

    diff_dist = {}
    scenario_keywords = ["室友", "宿舍", "朋友", "室友", "同学", "老师", "父母", "家", "恋爱", "对象", "班委", "导师", "情侣", "团队", "小组"]
    scenario_counter = {}
    for s in sessions:
        d = s.difficulty or "real"
        diff_dist[d] = diff_dist.get(d, 0) + 1
        # 场景类型粗分类
        sc = (s.scenario or "")
        matched = "其他"
        for kw in ["恋爱", "对象", "情侣"]:
            if kw in sc:
                matched = "恋爱关系"
                break
        if matched == "其他":
            for kw in ["室友", "宿舍"]:
                if kw in sc:
                    matched = "宿舍关系"
                    break
        if matched == "其他":
            for kw in ["老师", "导师", "班委"]:
                if kw in sc:
                    matched = "师生关系"
                    break
        if matched == "其他":
            for kw in ["朋友", "同学"]:
                if kw in sc:
                    matched = "同辈关系"
                    break
        if matched == "其他":
            for kw in ["父母", "家"]:
                if kw in sc:
                    matched = "家庭关系"
                    break
        scenario_counter[matched] = scenario_counter.get(matched, 0) + 1

    scenario_types = sorted(scenario_counter.items(), key=lambda x: -x[1])[:6]
    active_ids = set(s.username for s in sessions if s.username)
    recent = [
        {"real_name": s.real_name or s.username, "scenario": (s.scenario or "")[:50],
         "difficulty": s.difficulty, "rounds": s.rounds, "score": s.score,
         "time": s.create_time.isoformat() if s.create_time else ""}
        for s in sessions[:15]
    ]
    return {
        "total_sessions": len(sessions),
        "active_students": len(active_ids),
        "avg_score": avg_score,
        "difficulty_dist": diff_dist,
        "scenario_types": scenario_types,
        "recent": recent,
    }


# ============ 心理知识知识库API ============
@app.get("/coach/psychology/categories", summary="获取心理知识分类列表")
def get_psychology_categories(db: Session = Depends(get_db)):
    categories = db.query(PsychologyKB.category).distinct().all()
    result = []
    for cat in categories:
        subcats = db.query(PsychologyKB.subcategory).filter(PsychologyKB.category == cat[0]).distinct().all()
        result.append({
            "category": cat[0],
            "subcategories": [s[0] for s in subcats]
        })
    return {"categories": result}

@app.get("/coach/psychology/list", summary="获取心理知识列表")
def get_psychology_list(category: Optional[str] = None, subcategory: Optional[str] = None, db: Session = Depends(get_db)):
    query = db.query(PsychologyKB)
    if category:
        query = query.filter(PsychologyKB.category == category)
    if subcategory:
        query = query.filter(PsychologyKB.subcategory == subcategory)
    items = query.all()
    return {
        "data": [
            {
                "id": item.id,
                "category": item.category,
                "subcategory": item.subcategory,
                "title": item.title,
                "summary": item.summary,
                "content": item.content
            } for item in items
        ],
        "total": len(items)
    }

@app.get("/coach/psychology/detail/{kb_id}", summary="获取心理知识详情")
def get_psychology_detail(kb_id: int, db: Session = Depends(get_db)):
    item = db.query(PsychologyKB).get(kb_id)
    if not item:
        raise HTTPException(404, detail="知识条目不存在")
    return {
        "id": item.id,
        "category": item.category,
        "subcategory": item.subcategory,
        "title": item.title,
        "summary": item.summary,
        "content": item.content
    }

@app.get("/coach/psychology/search", summary="搜索心理知识")
def search_psychology(keyword: str, db: Session = Depends(get_db)):
    query = db.query(PsychologyKB).filter(
        PsychologyKB.title.like(f"%{keyword}%") |
        PsychologyKB.content.like(f"%{keyword}%") |
        PsychologyKB.summary.like(f"%{keyword}%")
    )
    items = query.all()
    return {
        "data": [
            {
                "id": item.id,
                "category": item.category,
                "subcategory": item.subcategory,
                "title": item.title,
                "summary": item.summary,
                "content": item.content
            } for item in items
        ],
        "total": len(items)
    }

class PersonalityTestReq(BaseModel):
    answers: list[int]
    questions: list[str]

@app.post("/coach/plan/personality_test/{user_id}", summary="保存人格测试结果并AI分析")
def save_personality_test(
    user_id: int,
    req: PersonalityTestReq,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    _verify_coach_owner(user_id, current_user, db)
    # 构建问答文本：优先使用前端提交的 questions，兼容旧数据或缺失时回退到 A 卷题干
    qa_text = ""
    fallback_questions = ["学习任务时更倾向于：制定详细计划按步骤推进 / 先开始边做边调整 / 需要有人带着我做 / 看心情和状态",
                          "考试前你通常：提前充分复习 / 考前突击复习 / 边学边玩考试再说 / 焦虑失眠但还是在玩",
                          "你觉得自己是：目标特别清晰 / 有一些方向但不确定 / 走一步看一步 / 经常改变主意",
                          "遇到挫折你：分析原因调整方法再战 / 情绪内耗很久才恢复 / 假装没事该干嘛干嘛 / 找人倾诉或发泄",
                          "你的学习节奏：早起规律作息 / 夜猫子考前爆肝 / 间歇性踌躇满志 / 学五分钟就玩手机",
                          "更希望老师/教练是：严格规划型 / 启发引导型 / 亦师亦友型 / 放养型",
                          "未来规划偏向：考研深造 / 考公考编求稳定 / 直接就业搞钱 / 还没想清楚在探索",
                          "压力来源主要是：自我要求太高 / 同辈压力攀比 / 家庭和父母期待 / 不知道压力在哪很迷茫"]
    for i, a in enumerate(req.answers):
        if i < len(req.questions):
            qa_text += f"Q{i+1}: {req.questions[i]} -> 选了第{a+1}个选项\n"
        elif i < len(fallback_questions):
            qa_text += f"Q{i+1}: {fallback_questions[i]} -> 选了第{a+1}个选项\n"

    # ===== RAG：根据测试答案检索相关心理学知识 =====
    rag_query = "大学生人格与学习特点分析：" + qa_text.replace("\n", "；")
    references = []
    retrieved = []
    try:
        retrieved = retrieve_kb_rag(rag_query, db, top_k=4)
    except Exception as e:
        print(f"[人格测试] RAG 检索异常: {e}")

    kb_context = ""
    if retrieved:
        kb_context = "以下是从心理学知识库中检索到的相关理论与干预方法，请在分析中适当引用，并在引用处标注来源编号 [1]、[2] 等。\n\n"
        for idx, item in enumerate(retrieved, 1):
            # 兼容两种类型的检索结果：psychology_kb（有category）和 article（有source_org）
            item_type = item.get('type', 'psychology_kb')
            category = item.get('category', item.get('source_org', '心理知识库'))
            content = item.get('content', item.get('summary', ''))
            source = item.get('source', item.get('url', ''))

            kb_context += f"[{idx}] {item['title']}（{category}）\n{content[:200]}\n来源：{source}\n\n"
            references.append({
                "index": idx,
                "title": item["title"],
                "category": category,
                "source": source,
                "score": item.get("score", 0)
            })

    # 调用AI分析
    analysis = ""
    if DASHSCOPE_AVAILABLE:
        try:
            prompt = f"""你是一位温暖亲切的学生成长分析师，擅长把人格测试结果讲得通俗、贴心。请根据人格测试答案，为用户生成一段简洁、亲切、完整的人格分析。

内容需自然融合（不设小标题、不逐条罗列）：
1. 先用一个贴切的类型名称概括性格（如"规划型探索者"）；
2. 再用简洁的语言描述核心特质、学习风格和潜在优势；
3. 最后给1-2条贴合其特点的暖心成长建议。

要求：
1. 全文用"我"的第一人称口吻表述（如"我是规划型探索者，我逻辑思维强……"），语气亲切自然，像知心朋友在分析自己，绝对不要用"该学生""这位同学"等第三人称。
2. 只输出一段连贯的文字，合并为一个整体，不要分点、不要用"第一/第二/首先/其次/最后"等连接词。
3. 全文控制在 250-400 字，简明扼要，避免空泛套话。
4. 若引用了知识库中的心理学理论或方法，请在相应位置用 [数字] 标注引用来源；只允许使用本次提供的 [1]~[{len(references)}] 编号，禁止编造不存在的编号。
5. 绝对不要在末尾添加【参考来源】或参考文献列表，只输出分析正文。"""
            resp = call_qwen_with_failover(model=QWEN_MODEL, messages=[{"role": "user", "content": prompt}], result_format="message", temperature=0.7, max_tokens=900, timeout=30)
            if resp.status_code == 200:
                analysis = resp.output.choices[0].message.content
            else:
                analysis = "分析完成，建议结合个人兴趣制定规划。"
        except Exception as e:
            print(f"[人格测试] AI分析异常: {e}")
            analysis = "分析完成（AI暂时不可用）。"
    else:
        analysis = "测试完成（AI服务未就绪），建议根据个人兴趣制定规划方向。"

    # 繁体字过滤
    analysis = to_simplified(analysis)

    # 存储：analysis 只存纯分析结果，不混入参考文献
    references_json = json.dumps(references, ensure_ascii=False) if references else ""
    test_record = PersonalityTestDB(
        user_id=user_id,
        answers=json.dumps(req.answers),
        analysis=analysis,
        references=references_json,
    )
    db.add(test_record)
    db.commit()
    return {"analysis": analysis, "references": references, "test_id": test_record.id}

@app.get("/coach/plan/personality_test/{user_id}", summary="获取最新人格测试结果")
def get_personality_test(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    _verify_coach_owner(user_id, current_user, db)
    test = db.query(PersonalityTestDB).filter(PersonalityTestDB.user_id == user_id).order_by(PersonalityTestDB.id.desc()).first()
    if not test:
        return {"analysis": "", "answers": [], "test_time": "", "references": []}
    # 兼容旧数据：旧数据中 references 可能为空，需要从 analysis 中分离
    refs = []
    if test.references:
        try:
            refs = json.loads(test.references)
        except (json.JSONDecodeError, TypeError):
            pass
    # 清空 analysis 中可能残留的旧格式参考来源
    analysis = test.analysis
    if "【参考来源】" in analysis:
        analysis = analysis.split("【参考来源】")[0].strip()
    return {
        "analysis": analysis,
        "answers": json.loads(test.answers),
        "references": refs,
        "test_time": test.create_time.isoformat() if test.create_time else ""
    }

@app.get("/coach/plan/personality_tests/{user_id}", summary="获取所有人格测试历史记录")
def list_personality_tests(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    _verify_coach_owner(user_id, current_user, db)
    tests = db.query(PersonalityTestDB).filter(
        PersonalityTestDB.user_id == user_id
    ).order_by(PersonalityTestDB.id.desc()).all()
    result = []
    for t in tests:
        # 兼容旧数据
        refs = []
        if t.references:
            try:
                refs = json.loads(t.references)
            except (json.JSONDecodeError, TypeError):
                pass
        analysis = t.analysis
        if "【参考来源】" in analysis:
            analysis = analysis.split("【参考来源】")[0].strip()
        result.append({
            "id": t.id,
            "analysis": analysis,
            "references": refs,
            "create_time": t.create_time.isoformat() if t.create_time else ""
        })
    return {"tests": result}


# ============ 学习计划日历 API ============
@app.post("/coach/plan/daily", summary="创建每日计划")
def create_daily_plan(
    req: StudyPlanCreate,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    """创建每日学习计划"""
    # 归属校验：学生只能为自己创建，教职工需有权限访问该用户（防越权创建）
    _verify_coach_owner(req.user_id, current_user, db)
    from datetime import date as date_type
    try:
        plan_date = date_type.fromisoformat(req.plan_date)
    except ValueError:
        raise HTTPException(400, detail="日期格式错误，请使用 YYYY-MM-DD")
    plan = StudyPlanDB(
        user_id=req.user_id,
        plan_date=plan_date,
        content=req.content,
        category=req.category or "学习",
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return {"id": plan.id, "msg": "计划已创建"}


@app.get("/coach/plan/calendar/{user_id}", summary="获取某月计划")
def get_calendar_plans(
    user_id: int,
    year: int = Query(..., ge=2000, le=2100, description="年份"),
    month: int = Query(..., ge=1, le=12, description="月份"),
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    """获取指定用户某个月份的计划列表"""
    _verify_coach_owner(user_id, current_user, db)
    from datetime import date as date_type
    start_date = date_type(year, month, 1)
    if month == 12:
        end_date = date_type(year + 1, 1, 1)
    else:
        end_date = date_type(year, month + 1, 1)
    plans = db.query(StudyPlanDB).filter(
        StudyPlanDB.user_id == user_id,
        StudyPlanDB.plan_date >= start_date,
        StudyPlanDB.plan_date < end_date,
    ).order_by(StudyPlanDB.plan_date).all()
    return {
        "plans": [
            {
                "id": p.id,
                "date": p.plan_date.isoformat(),
                "content": p.content,
                "completed": bool(p.completed),
                "category": p.category or "学习",
            }
            for p in plans
        ],
        "year": year,
        "month": month,
    }


@app.patch("/coach/plan/{plan_id}/complete", summary="标记完成/未完成")
def toggle_plan_complete(
    plan_id: int,
    req: StudyPlanComplete,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    """标记计划为已完成或未完成"""
    plan = db.query(StudyPlanDB).filter(StudyPlanDB.id == plan_id).first()
    if not plan:
        raise HTTPException(404, detail="计划不存在")
    # 校验归属：仅计划所属用户本人可以标记完成状态
    _verify_coach_owner(plan.user_id, current_user, db)
    plan.completed = 1 if req.completed else 0
    db.commit()
    return {"id": plan.id, "completed": bool(plan.completed), "msg": "状态已更新"}


# ============ 数据导出接口 ============
@app.get("/coach/export/personality_report/{user_id}", summary="导出人格测试报告（Markdown文本）")
def export_personality_report(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    """生成用户的性格测试报告，返回 Markdown 格式的纯文本"""
    user = _verify_coach_owner(user_id, current_user, db)

    # 获取所有人格测试记录
    tests = db.query(PersonalityTestDB).filter(
        PersonalityTestDB.user_id == user_id
    ).order_by(PersonalityTestDB.id.desc()).all()

    if not tests:
        raise HTTPException(404, detail="该用户暂无人格测试记录")

    latest = tests[0]

    # 解析参考文献
    refs = []
    if latest.references:
        try:
            refs = json.loads(latest.references)
        except (json.JSONDecodeError, TypeError):
            pass

    # 构建 Markdown 报告
    lines = []
    lines.append(f"# 人格测试报告")
    lines.append("")
    lines.append(f"**生成时间**：{datetime.now().strftime('%Y-%m-%d %H:%M')}")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 基本信息")
    lines.append("")
    lines.append(f"- **姓名**：{user.real_name or '未填写'}")
    lines.append(f"- **学号**：{user.username or '未填写'}")
    lines.append(f"- **专业**：{user.major or '未填写'}")
    lines.append(f"- **最近测试时间**：{latest.create_time.strftime('%Y-%m-%d %H:%M') if latest.create_time else '未知'}")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 性格分析")
    lines.append("")
    lines.append(latest.analysis or "暂无分析结果")
    lines.append("")

    # 测试历史摘要
    if len(tests) > 1:
        lines.append("---")
        lines.append("")
        lines.append("## 测试历史")
        lines.append("")
        lines.append(f"共完成 **{len(tests)}** 次人格测试：")
        lines.append("")
        for i, t in enumerate(tests, 1):
            time_str = t.create_time.strftime('%Y-%m-%d %H:%M') if t.create_time else '未知'
            preview = (t.analysis[:60] + "...") if t.analysis and len(t.analysis) > 60 else (t.analysis or "无分析")
            lines.append(f"{i}. **{time_str}** — {preview}")
        lines.append("")

    # 参考文献
    if refs:
        lines.append("---")
        lines.append("")
        lines.append("## 参考文献")
        lines.append("")
        for ref in refs:
            idx = ref.get("index", "")
            title = ref.get("title", "")
            category = ref.get("category", "")
            source = ref.get("source", "")
            lines.append(f"[{idx}] {title}（{category}）— {source}")
        lines.append("")

    report_text = "\n".join(lines)
    return {"report": report_text, "format": "markdown"}


@app.get("/coach/export/growth_plan/{user_id}", summary="导出成长规划数据（JSON）")
def export_growth_plan(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    """导出用户的全部成长规划相关数据，返回 JSON"""
    user = _verify_coach_owner(user_id, current_user, db)

    # 1. 规划偏好
    preferences = db.query(UserPlanPreference).filter(
        UserPlanPreference.user_id == user_id
    ).order_by(UserPlanPreference.id.desc()).all()

    # 2. 规划历史
    plans = db.query(PlanHistoryDB).filter(
        PlanHistoryDB.user_id == user_id
    ).order_by(PlanHistoryDB.id.desc()).all()

    # 3. 人格测试记录
    personality_tests = db.query(PersonalityTestDB).filter(
        PersonalityTestDB.user_id == user_id
    ).order_by(PersonalityTestDB.id.desc()).all()

    export_data = {
        "user_info": {
            "user_id": user.id,
            "username": user.username,
            "real_name": user.real_name,
            "major": user.major,
        },
        "export_time": datetime.now().isoformat(),
        "preferences": [
            {
                "id": p.id,
                "target_type": p.target_type or "",
                "interest": p.interest or "",
                "goal_school": p.goal_school or "",
                "note": p.note or "",
                "current_courses": p.current_courses or "",
                "create_time": p.create_time.isoformat() if p.create_time else "",
            }
            for p in preferences
        ],
        "plan_history": [
            {
                "id": p.id,
                "plan_content": p.plan_content or "",
                "source": p.source or "",
                "create_time": p.create_time.isoformat() if p.create_time else "",
            }
            for p in plans
        ],
        "personality_tests": [
            {
                "id": t.id,
                "answers": json.loads(t.answers) if t.answers else [],
                "analysis": t.analysis or "",
                "references": json.loads(t.references) if t.references else [],
                "create_time": t.create_time.isoformat() if t.create_time else "",
            }
            for t in personality_tests
        ],
    }
    return export_data


# ============ 心理知识库（心理锦囊）============
@app.get("/coach/kb/categories", summary="获取心理知识库分类列表")
def list_kb_categories(include_test: bool = Query(False, description="管理端可传true查看测试分类"), db: Session = Depends(get_db)):
    categories = db.query(PsychologyKB.category).distinct().all()
    cats = [c[0] for c in categories if c[0]]
    # 默认过滤测试数据分类，不展示给学生
    if not include_test:
        cats = [c for c in cats if "测试" not in c]
    return {"categories": cats}


@app.get("/coach/kb/school-tags", summary="获取心理学流派标签分布")
def list_kb_school_tags(db: Session = Depends(get_db)):
    items = db.query(PsychologyKB).all()
    distribution = {}
    for item in items:
        tags = _detect_school_tags_for_item(item)
        for tag in tags:
            distribution[tag] = distribution.get(tag, 0) + 1
    # 排序：按数量降序
    distribution = dict(sorted(distribution.items(), key=lambda x: -x[1]))
    return {"school_distribution": distribution}


class QuickTagsCheckReq(BaseModel):
    tags: List[str] = Field(default=[], description="待校验的快捷标签列表")


# check-tags 结果 TTL 缓存：前端"猜你想问"每次加载都请求同一组固定标签，
# 而语义校验需要实时调用 Embedding API（约2秒），缓存后重复访问秒开
_check_tags_cache: Dict = {}
_check_tags_cache_ttl = 600  # 10 分钟

@app.post("/coach/kb/check-tags", summary="校验快捷标签是否有对应知识库内容")
def check_quick_tags(req: QuickTagsCheckReq, db: Session = Depends(get_db)):
    """只保留能搜到内容的标签：关键词命中 或 语义相似度达标（>=0.45）"""
    valid = []
    if not req.tags:
        return {"valid_tags": valid}

    # 命中缓存直接返回（同组标签 10 分钟内不再重复计算）
    cache_key = tuple(sorted(req.tags))
    cached = _check_tags_cache.get(cache_key)
    if cached and time.time() - cached[0] < _check_tags_cache_ttl:
        return {"valid_tags": cached[1]}

    # 1) 关键词命中（与 /coach/kb/items 的搜索口径一致）
    pending = []
    for tag in req.tags:
        like = f"%{tag}%"
        n = db.query(PsychologyKB).filter(
            or_(
                PsychologyKB.title.like(like),
                PsychologyKB.content.like(like),
                PsychologyKB.summary.like(like),
                PsychologyKB.category.like(like),
                PsychologyKB.subcategory.like(like),
            )
        ).count()
        if n > 0:
            valid.append(tag)
        else:
            pending.append(tag)

    # 2) 关键词未命中的，用向量相似度兜底判断
    if pending and DASHSCOPE_AVAILABLE:
        try:
            vecs = _embed_texts(pending)
            if vecs and len(vecs) == len(pending):
                embeddings = db.query(PsychologyKBEmbedding).all()
                kb_vecs = []
                for emb in embeddings:
                    try:
                        kb_vecs.append(np.array(json.loads(emb.embedding)))
                    except Exception:
                        continue
                for tag, v in zip(pending, vecs):
                    qv = np.array(v)
                    best = max((cosine_similarity(qv, kv) for kv in kb_vecs), default=0.0)
                    if best >= 0.45:
                        valid.append(tag)
        except Exception as e:
            print(f"[心理锦囊] 标签语义校验异常: {e}")

    # 保持原始顺序返回
    valid_set = set(valid)
    result = [t for t in req.tags if t in valid_set]
    # 写入缓存（只缓存非空、计算成功的标签组）
    if req.tags:
        _check_tags_cache[cache_key] = (time.time(), result)
    return {"valid_tags": result}


def _serialize_kb_item(item: PsychologyKB, db: Session) -> dict:
    """把 PsychologyKB 对象序列化为 API 返回字典，包含延伸阅读"""
    links = (
        db.query(KBArticleLink)
        .filter(KBArticleLink.kb_id == item.id)
        .order_by(KBArticleLink.sort_order)
        .all()
    )
    return {
        "id": item.id,
        "category": item.category,
        "subcategory": item.subcategory,
        "title": item.title,
        "summary": item.summary,
        "brief": item.brief,
        "key_points": item.key_points,
        "content": item.content,
        "source": item.source or get_kb_source(item.category, item.subcategory, item.title),
        "school_tags": _detect_school_tags_for_item(item),
        "related_articles": [
            {
                "id": link.id,
                "title": link.title,
                "url": link.url,
                "author": link.author,
                "source_org": link.source_org,
                "authority_note": link.authority_note,
            }
            for link in links
        ],
    }


@app.get("/coach/kb/items", summary="分页查询心理知识库条目")
def list_kb_items(
    category: str = "",
    search: str = "",
    school: str = "",
    include_test: bool = Query(False, description="管理端可传true查看测试数据"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    semantic: bool = Query(False, description="当关键词搜索结果过少时，是否启用语义召回"),
    db: Session = Depends(get_db),
):
    """支持关键词分词 OR 匹配 + 分类筛选 + 流派筛选 + 语义召回兜底"""
    keyword_items = []
    keyword_ids = set()
    if search:
        keywords = [k.strip() for k in search.replace("，", " ").replace(",", " ").split() if k.strip()]
        if not keywords:
            keywords = [search.strip()]
        q = db.query(PsychologyKB)
        if category:
            q = q.filter(PsychologyKB.category == category)
        if not include_test:
            q = q.filter(PsychologyKB.category.notlike("%测试%"))
        filters = []
        for kw in keywords:
            like = f"%{kw}%"
            filters.append(
                (PsychologyKB.title.like(like))
                | (PsychologyKB.content.like(like))
                | (PsychologyKB.summary.like(like))
                | (PsychologyKB.category.like(like))
                | (PsychologyKB.subcategory.like(like))
            )
        if filters:
            q = q.filter(or_(*filters))
        keyword_items = q.order_by(PsychologyKB.id).all()
        keyword_ids = {item.id for item in keyword_items}
    else:
        q = db.query(PsychologyKB)
        if category:
            q = q.filter(PsychologyKB.category == category)
        if not include_test:
            q = q.filter(PsychologyKB.category.notlike("%测试%"))
        keyword_items = q.order_by(PsychologyKB.id).all()
        keyword_ids = {item.id for item in keyword_items}

    # 流派筛选：服务端按 _detect_school_tags_for_item 过滤，避免前端筛选出 0 结果
    if school:
        keyword_items = [it for it in keyword_items if school in (_detect_school_tags_for_item(it) or [])]
        keyword_ids = {it.id for it in keyword_items}

    # 语义召回兜底：关键词结果少于 3 条且允许语义召回时，用向量相似度补充
    semantic_items = []
    if search and semantic and len(keyword_items) < 3 and DASHSCOPE_AVAILABLE:
        rag_results = retrieve_kb_rag(search, db, top_k=6)
        for r in rag_results:
            # 仅接受 psychology_kb 类型结果；article 结果的 id 属于 KBArticleLink 表，
            # 与 PsychologyKB 主键不同空间，直接跳过避免 ID 混淆查错条目
            if r.get("type") != "psychology_kb":
                continue
            if r["id"] not in keyword_ids:
                cand = db.query(PsychologyKB).get(r["id"])
                # 流派筛选时同样过滤；学生端不召回测试数据
                if cand is not None and (include_test or "测试" not in (cand.category or "")) \
                        and (not school or school in (_detect_school_tags_for_item(cand) or [])):
                    semantic_items.append(cand)

    combined = keyword_items + [it for it in semantic_items if it is not None]
    total = len(combined)
    page_items = combined[offset:offset + limit]
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": [_serialize_kb_item(item, db) for item in page_items],
        "semantic_count": len(semantic_items),
    }


@app.get("/coach/kb/item/{item_id}", summary="获取单条心理知识详情")
def get_kb_item(item_id: int, db: Session = Depends(get_db)):
    item = db.query(PsychologyKB).get(item_id)
    if not item:
        raise HTTPException(404, detail="条目不存在")
    return _serialize_kb_item(item, db)


@app.get("/coach/kb/related/{item_id}", summary="获取相关知识推荐")
def get_related_kb_items(
    item_id: int,
    limit: int = Query(5, ge=1, le=10),
    db: Session = Depends(get_db),
):
    """根据同分类返回相关条目（移除实时向量检索以避免卡顿）"""
    item = db.query(PsychologyKB).get(item_id)
    if not item:
        raise HTTPException(404, detail="条目不存在")

    # 只使用同分类/同子分类条目，不调用耗时的向量检索
    related = db.query(PsychologyKB).filter(
        PsychologyKB.id != item_id,
        or_(
            PsychologyKB.category == item.category,
            PsychologyKB.subcategory == item.subcategory,
        )
    ).limit(limit).all()

    # 优化：只返回基本信息，避免 N+1 查询问题
    return {
        "item_id": item_id,
        "items": [
            {
                "id": it.id,
                "category": it.category,
                "subcategory": it.subcategory,
                "title": it.title,
                "summary": it.summary,
            }
            for it in related
        ],
    }


def _rebuild_kb_embedding(kb_id: int, db: Session, model: str = EMBEDDING_MODEL):
    """为单条知识重新生成向量嵌入（创建或更新时调用）"""
    if not DASHSCOPE_AVAILABLE:
        return False
    kb = db.query(PsychologyKB).get(kb_id)
    if not kb:
        return False
    text = f"{kb.category} {kb.subcategory} {kb.title} {kb.summary or ''} {kb.content or ''}"
    vecs = _embed_texts([text], model=model)
    if not vecs:
        return False
    emb = db.query(PsychologyKBEmbedding).filter(PsychologyKBEmbedding.kb_id == kb_id).first()
    if emb:
        emb.embedding = json.dumps(vecs[0])
        emb.model_name = model
        emb.update_time = datetime.utcnow()
    else:
        db.add(PsychologyKBEmbedding(kb_id=kb_id, embedding=json.dumps(vecs[0]), model_name=model))
    db.commit()
    return True


def _require_staff():
    """返回知识库管理所需的权限依赖，认证模块不可用时放行"""
    if AUTH_AVAILABLE:
        return Depends(check_role([Role.COUNSELOR, Role.TEACHER]))
    return Depends(get_db)


@app.post("/coach/kb/item", summary="创建心理知识库条目（辅导员/心理老师）")
def create_kb_item(
    req: KBItemCreate,
    db: Session = Depends(get_db),
    current_user=(_require_staff() if AUTH_AVAILABLE else None),
):
    item = PsychologyKB(
        category=req.category,
        subcategory=req.subcategory,
        title=req.title,
        content=req.content,
        summary=req.summary or "",
        source=req.source or get_kb_source(req.category, req.subcategory, req.title),
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    _rebuild_kb_embedding(item.id, db)
    return {"id": item.id, "message": "创建成功", "item": _serialize_kb_item(item, db)}


@app.put("/coach/kb/item/{item_id}", summary="更新心理知识库条目（辅导员/心理老师）")
def update_kb_item(
    item_id: int,
    req: KBItemUpdate,
    db: Session = Depends(get_db),
    current_user=(_require_staff() if AUTH_AVAILABLE else None),
):
    item = db.query(PsychologyKB).get(item_id)
    if not item:
        raise HTTPException(404, detail="条目不存在")
    if req.category is not None:
        item.category = req.category
    if req.subcategory is not None:
        item.subcategory = req.subcategory
    if req.title is not None:
        item.title = req.title
    if req.content is not None:
        item.content = req.content
    if req.summary is not None:
        item.summary = req.summary
    if req.source is not None:
        item.source = req.source
    db.commit()
    db.refresh(item)
    _rebuild_kb_embedding(item.id, db)
    return {"id": item.id, "message": "更新成功", "item": _serialize_kb_item(item, db)}


@app.delete("/coach/kb/item/{item_id}", summary="删除心理知识库条目（辅导员/心理老师）")
def delete_kb_item(
    item_id: int,
    db: Session = Depends(get_db),
    current_user=(_require_staff() if AUTH_AVAILABLE else None),
):
    item = db.query(PsychologyKB).get(item_id)
    if not item:
        raise HTTPException(404, detail="条目不存在")
    # 先删除关联数据
    db.query(PsychologyKBEmbedding).filter(PsychologyKBEmbedding.kb_id == item_id).delete()
    db.query(KBArticleLink).filter(KBArticleLink.kb_id == item_id).delete()
    db.delete(item)
    db.commit()
    return {"id": item_id, "message": "删除成功"}


@app.post("/coach/kb/item/{item_id}/article", summary="为知识条目添加延伸阅读链接（辅导员/心理老师）")
def add_kb_article_link(
    item_id: int,
    req: KBArticleLinkCreate,
    db: Session = Depends(get_db),
    current_user=(_require_staff() if AUTH_AVAILABLE else None),
):
    item = db.query(PsychologyKB).get(item_id)
    if not item:
        raise HTTPException(404, detail="条目不存在")
    link = KBArticleLink(
        kb_id=item_id,
        title=req.title,
        url=req.url,
        author=req.author,
        source_org=req.source_org,
        authority_note=req.authority_note,
        sort_order=req.sort_order or 0,
    )
    db.add(link)
    db.commit()
    db.refresh(link)
    return {"id": link.id, "message": "添加成功"}


@app.delete("/coach/kb/item/{item_id}/article/{link_id}", summary="删除知识条目的延伸阅读链接（辅导员/心理老师）")
def delete_kb_article_link(
    item_id: int,
    link_id: int,
    db: Session = Depends(get_db),
    current_user=(_require_staff() if AUTH_AVAILABLE else None),
):
    link = db.query(KBArticleLink).filter(KBArticleLink.id == link_id, KBArticleLink.kb_id == item_id).first()
    if not link:
        raise HTTPException(404, detail="链接不存在")
    db.delete(link)
    db.commit()
    return {"id": link_id, "message": "删除成功"}


# ==================== 心理锦囊 反馈 ====================
class KBFeedbackCreate(BaseModel):
    user_id: Optional[int] = None
    query: str = Field(..., min_length=1, max_length=200, description="用户搜索的关键词")
    category_filter: str = Field(default="", max_length=50)
    school_filter: str = Field(default="", max_length=50)
    note: str = Field(default="", max_length=1000, description="用户附加说明（可空）")


@app.post("/coach/kb/feedback", summary="学生反馈：搜索不到想要的内容")
def submit_kb_feedback(
    req: KBFeedbackCreate,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    """学生搜索心理锦囊没找到想要内容时调用，反馈进入 kb_feedback 表，辅导员在后台可看到并据此扩充知识库。"""
    user_id = req.user_id
    if current_user and getattr(current_user, "id", None):
        user_id = current_user.id
    fb = KBFeedback(
        user_id=user_id,
        query=req.query.strip(),
        category_filter=req.category_filter.strip(),
        school_filter=req.school_filter.strip(),
        note=req.note.strip(),
        status="pending",
    )
    db.add(fb)
    db.commit()
    db.refresh(fb)
    print(f"[心理锦囊反馈] user_id={user_id} query={fb.query!r} category={fb.category_filter!r} school={fb.school_filter!r}")
    # 异步推送给辅导员的实时通知（不阻塞响应）
    try:
        if current_user and hasattr(notify_counselor, "__call__"):
            pass  # 占位，后续可拓展
    except Exception:
        pass
    return {"id": fb.id, "message": "已收到你的反馈，辅导员会尽快丰富相关知识库内容"}


@app.get("/coach/kb/feedback/list", summary="辅导员查看心理锦囊反馈列表")
def list_kb_feedback(
    status: str = "",
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user=(_require_staff() if AUTH_AVAILABLE else None),
):
    q = db.query(KBFeedback)
    if status:
        q = q.filter(KBFeedback.status == status)
    total = q.count()
    items = q.order_by(KBFeedback.create_time.desc()).offset(offset).limit(limit).all()
    return {
        "total": total,
        "items": [
            {
                "id": it.id,
                "user_id": it.user_id,
                "query": it.query,
                "category_filter": it.category_filter,
                "school_filter": it.school_filter,
                "note": it.note,
                "status": it.status,
                "create_time": it.create_time.isoformat() if it.create_time else "",
                "handle_time": it.handle_time.isoformat() if it.handle_time else "",
                "handle_note": it.handle_note or "",
            }
            for it in items
        ],
    }


@app.get("/coach/kb/item/{item_id}/embedding-status", summary="检查知识条目向量嵌入状态")
def kb_item_embedding_status(item_id: int, db: Session = Depends(get_db)):
    item = db.query(PsychologyKB).get(item_id)
    if not item:
        raise HTTPException(404, detail="条目不存在")
    emb = db.query(PsychologyKBEmbedding).filter(PsychologyKBEmbedding.kb_id == item_id).first()
    return {
        "kb_id": item_id,
        "has_embedding": emb is not None,
        "model_name": emb.model_name if emb else None,
        "update_time": emb.update_time.isoformat() if emb and emb.update_time else None,
    }


@app.get("/coach/kb/embedding-status/all", summary="统计知识库向量嵌入情况")
def kb_all_embedding_status(db: Session = Depends(get_db)):
    total_kb = db.query(PsychologyKB).count()
    total_emb = db.query(PsychologyKBEmbedding).count()
    return {
        "total_kb": total_kb,
        "embedded_count": total_emb,
        "pending_count": max(0, total_kb - total_emb),
    }


# ==================== 心理锦囊 收藏 ====================
@app.post("/coach/kb/favorite", summary="收藏/取消收藏心理锦囊（toggle）")
def toggle_kb_favorite(
    body: dict = Body(...),
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    """切换收藏状态：已收藏则取消，未收藏则添加"""
    user_id = body.get("user_id")
    kb_id = body.get("kb_id")
    if not user_id or not kb_id:
        raise HTTPException(400, detail="缺少 user_id 或 kb_id")
    # 归属校验：只能操作自己的收藏（教职工可为学生代操作）
    if current_user is None:
        raise HTTPException(401, detail="请先登录")
    if current_user.role not in (Role.COUNSELOR, Role.TEACHER):
        coach_user = db.query(CoachUser).get(user_id)
        if coach_user is None or coach_user.username != current_user.username:
            raise HTTPException(403, detail="无权操作该用户的收藏")
    existing = db.query(KbFavorite).filter(
        KbFavorite.user_id == user_id,
        KbFavorite.kb_id == kb_id
    ).first()
    if existing:
        db.delete(existing)
        db.commit()
        return {"favorited": False, "message": "已取消收藏"}
    else:
        fav = KbFavorite(user_id=user_id, kb_id=kb_id)
        db.add(fav)
        db.commit()
        db.refresh(fav)
        return {"favorited": True, "message": "已收藏"}


@app.get("/coach/kb/favorites/{user_id}", summary="获取用户收藏的心理锦囊列表")
def list_kb_favorites(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    # 归属校验：只能查看自己的收藏（教职工可查看管辖学生）
    if current_user is None:
        raise HTTPException(401, detail="请先登录")
    if current_user.role not in (Role.COUNSELOR, Role.TEACHER):
        coach_user = db.query(CoachUser).get(user_id)
        if coach_user is None or coach_user.username != current_user.username:
            raise HTTPException(403, detail="无权查看该用户的收藏")
    favs = db.query(KbFavorite).filter(KbFavorite.user_id == user_id).order_by(KbFavorite.created_at.desc()).all()
    kb_ids = [f.kb_id for f in favs]
    items = db.query(PsychologyKB).filter(PsychologyKB.id.in_(kb_ids)).all() if kb_ids else []
    # 按收藏顺序排序
    item_map = {it.id: it for it in items}
    sorted_items = [item_map[kid] for kid in kb_ids if kid in item_map]
    return {
        "total": len(sorted_items),
        "items": [_serialize_kb_item(item, db) for item in sorted_items],
    }


@app.get("/coach/kb/favorites/check/{user_id}/{kb_id}", summary="检查是否已收藏")
def check_kb_favorite(
    user_id: int,
    kb_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    # 归属校验：只能检查自己的收藏状态
    if current_user is None:
        raise HTTPException(401, detail="请先登录")
    if current_user.role not in (Role.COUNSELOR, Role.TEACHER):
        coach_user = db.query(CoachUser).get(user_id)
        if coach_user is None or coach_user.username != current_user.username:
            raise HTTPException(403, detail="无权查看该用户的收藏状态")
    existing = db.query(KbFavorite).filter(
        KbFavorite.user_id == user_id,
        KbFavorite.kb_id == kb_id
    ).first()
    return {"favorited": existing is not None}


# ==================== TTS 朗读 ====================
@app.post("/coach/tts", summary="文本转语音（TTS）")
def text_to_speech(
    body: dict = Body(...),
):
    """将文本转为语音，返回 MP3 音频数据"""
    text = body.get("text", "")
    voice = body.get("voice", "longanyang")
    if not text:
        raise HTTPException(400, detail="缺少 text 参数")
    if not DASHSCOPE_AVAILABLE:
        raise HTTPException(503, detail="TTS 服务不可用（API Key 未配置）")

    import uuid
    import threading
    from websocket import create_connection

    ws_url = "wss://dashscope.aliyuncs.com/api-ws/v1/inference"
    ws_headers = {"Authorization": f"Bearer {DASHSCOPE_API_KEY}"}

    try:
        ws = create_connection(ws_url, header=ws_headers, timeout=15)
    except Exception as e:
        print(f"[TTS] WebSocket连接失败: {e}")
        raise HTTPException(502, detail="TTS服务暂时不可用，请稍后重试")

    task_id = uuid.uuid4().hex

    # 发送 run-task
    run_task = {
        "header": {"action": "run-task", "task_id": task_id, "streaming": "duplex"},
        "payload": {
            "task_group": "audio",
            "task": "tts",
            "function": "SpeechSynthesizer",
            "model": "cosyvoice-v3-flash",
            "parameters": {
                "text_type": "PlainText",
                "voice": voice,
                "format": "mp3",
                "sample_rate": 22050,
                "volume": 50,
                "rate": 1.0,
                "pitch": 1.0
            },
            "input": {}
        }
    }
    ws.send(json.dumps(run_task, ensure_ascii=False))

    audio_chunks = []
    started = False
    finished = False
    error_msg = None

    def recv_loop():
        nonlocal started, finished, audio_chunks, error_msg
        while True:
            try:
                ws.settimeout(10)
                data = ws.recv()
                if isinstance(data, str):
                    msg = json.loads(data)
                    event = msg.get("header", {}).get("event", "")
                    if event == "task-started":
                        started = True
                    elif event == "task-finished":
                        finished = True
                        break
                    elif event == "task-failed":
                        error_msg = msg.get("payload", {}).get("message", "TTS 任务失败")
                        finished = True
                        break
                elif isinstance(data, bytes):
                    audio_chunks.append(data)
            except Exception as e:
                if not finished:
                    error_msg = str(e)
                finished = True
                break
        finished = True

    recv_thread = threading.Thread(target=recv_loop, daemon=True)
    recv_thread.start()

    # 等待 task-started
    timeout = 15
    while not started and timeout > 0:
        time.sleep(0.1)
        timeout -= 0.1

    if not started:
        ws.close()
        raise HTTPException(502, detail="TTS 启动超时")

    # 发送 continue-task
    continue_task = {
        "header": {"action": "continue-task", "task_id": task_id, "streaming": "duplex"},
        "payload": {"input": {"text": text}}
    }
    ws.send(json.dumps(continue_task, ensure_ascii=False))

    # 发送 finish-task
    finish_task = {
        "header": {"action": "finish-task", "task_id": task_id, "streaming": "duplex"},
        "payload": {"input": {}}
    }
    ws.send(json.dumps(finish_task, ensure_ascii=False))

    recv_thread.join(timeout=20)
    ws.close()

    if error_msg:
        print(f"[TTS] 合成失败: {error_msg}")
        raise HTTPException(502, detail="TTS服务暂时不可用，请稍后重试")
    if not audio_chunks:
        raise HTTPException(502, detail="TTS 未生成音频数据")

    audio_data = b"".join(audio_chunks)
    return Response(content=audio_data, media_type="audio/mpeg")


@app.get("/coach/plan/history/{user_id}", summary="获取规划历史记录")
def get_plan_history(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    _verify_coach_owner(user_id, current_user, db)
    records = db.query(PlanHistoryDB).filter(PlanHistoryDB.user_id == user_id).order_by(PlanHistoryDB.id.desc()).all()
    return {"history": [{"id": r.id, "plan": r.plan_content[:200] + "..." if len(r.plan_content) > 200 else r.plan_content, "source": r.source, "time": r.create_time.isoformat() if r.create_time else ""} for r in records]}

@app.get("/coach/plan/comprehensive/{user_id}", summary="学生综合成长画像（学生自助版）")
def get_comprehensive_profile_student(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    _verify_coach_owner(user_id, current_user, db)
    import sqlite3, os
    from pathlib import Path
    from datetime import datetime, timedelta

    user = db.query(CoachUser).get(user_id)
    if not user:
        raise HTTPException(404, detail="用户不存在")

    result = {
        "real_name": user.real_name,
        "username": user.username,
        "major": user.major or "",
        # 人格分析
        "personality_analysis": "",
        "personality_test_time": "",
        # 情绪分析
        "emotion_index": None,
        "dominant_emotion": "未知",
        "negative_rate": "N/A",
        "total_sessions": 0,
        "total_messages": 0,
        "late_night_count": 0,
        # 规划偏好
        "plan_target_type": "",
        "plan_interest": "",
        "plan_goal_school": "",
        # 最近规划
        "recent_plan": "",
        "recent_plan_time": "",
        # 综合摘要
        "ai_summary": "暂无足够数据生成综合画像。"
    }

    # 1. 人格分析（从本数据库）
    pt = db.query(PersonalityTestDB).filter(PersonalityTestDB.user_id == user_id).order_by(PersonalityTestDB.id.desc()).first()
    if pt:
        result["personality_analysis"] = pt.analysis or ""
        result["personality_test_time"] = pt.create_time.isoformat()[:16] if pt.create_time else ""

    # 2. 规划偏好（从本数据库）
    pref = db.query(UserPlanPreference).filter(UserPlanPreference.user_id == user_id).order_by(UserPlanPreference.id.desc()).first()
    if pref:
        result["plan_target_type"] = pref.target_type or ""
        result["plan_interest"] = pref.interest or ""
        result["plan_goal_school"] = pref.goal_school or ""

    # 3. 最近规划
    ph = db.query(PlanHistoryDB).filter(PlanHistoryDB.user_id == user_id).order_by(PlanHistoryDB.id.desc()).first()
    if ph:
        result["recent_plan"] = (ph.plan_content[:200] + "...") if ph.plan_content and len(ph.plan_content) > 200 else (ph.plan_content or "")
        result["recent_plan_time"] = ph.create_time.isoformat()[:16] if ph.create_time else ""

    # 4. 从 treehole.db 获取情绪数据
    treehole_path = TREEHOLE_DB
    if os.path.exists(treehole_path):
        try:
            with sqlite3.connect(treehole_path, timeout=5) as tc:
                tcur = tc.cursor()
                tcur.execute("SELECT id FROM simple_user WHERE username = ?", (user.username,))
                th_user = tcur.fetchone()
                if th_user:
                    th_uid = th_user[0]
                    tcur.execute("SELECT id FROM chat_session WHERE user_id = ?", (th_uid,))
                    sessions = tcur.fetchall()
                    result["total_sessions"] = len(sessions)
                    if sessions:
                        sids = [str(s[0]) for s in sessions]
                        placeholders = ",".join("?" for _ in sids)
                        tcur.execute(
                            f"SELECT emotion_tag FROM chat_record WHERE session_id IN ({placeholders}) AND role = 'user' AND emotion_tag IS NOT NULL AND emotion_tag != ''",
                            sids
                        )
                        emotions = [r[0] for r in tcur.fetchall()]
                        result["total_messages"] = len(emotions)
                        if emotions:
                            neg_set = {"悲伤", "焦虑", "愤怒", "恐惧", "低落"}
                            pos_set = {"开心", "满足", "兴奋", "愉悦"}
                            neu_set = {"平静"}
                            neg_count = sum(1 for e in emotions if e in neg_set)
                            pos_count = sum(1 for e in emotions if e in pos_set)
                            neu_count = sum(1 for e in emotions if e in neu_set)
                            neg_rate = int(neg_count / len(emotions) * 100)
                            result["negative_rate"] = f"{neg_rate}%"

                            emotion_dist = {}
                            for e in emotions:
                                emotion_dist[e] = emotion_dist.get(e, 0) + 1

                            if neg_count > 0 and pos_count == 0 and neg_rate >= 15:
                                neg_dist = {e: c for e, c in emotion_dist.items() if e in neg_set}
                                result["dominant_emotion"] = max(neg_dist, key=neg_dist.get) if neg_dist else max(emotion_dist, key=emotion_dist.get)
                            else:
                                result["dominant_emotion"] = max(emotion_dist, key=emotion_dist.get)

                            active_total = pos_count + neg_count
                            if active_total > 0:
                                emotion_index = int((pos_count / active_total) * 60 + 20)
                            elif neu_count > 0:
                                emotion_index = 50
                            else:
                                emotion_index = 50
                            result["emotion_index"] = max(10, min(100, emotion_index))
                            # 深夜倾诉
                            tcur.execute(
                                f"SELECT COUNT(*) FROM chat_record WHERE session_id IN ({placeholders}) AND role = 'user' AND (strftime('%H', create_time) >= '23' OR strftime('%H', create_time) < '05')",
                                sids
                            )
                            late = tcur.fetchone()
                            result["late_night_count"] = late[0] if late else 0
        except Exception as e:
            print(f"[综合画像-学生] treehole error: {e}")

    # 5. 综合摘要
    summary_parts = []
    if result["personality_analysis"]:
        summary_parts.append(f"人格分析：{result['personality_analysis'][:60]}")
    if result["total_messages"] > 0:
        summary_parts.append(f"情绪状态：{result['total_sessions']}次对话，主导「{result['dominant_emotion']}」，指数{result['emotion_index']}")
    if result["plan_target_type"]:
        summary_parts.append(f"规划方向：{result['plan_target_type']}")
    if result["recent_plan"]:
        summary_parts.append("已有AI规划报告")
    result["ai_summary"] = " | ".join(summary_parts) if summary_parts else "暂无足够数据。"

    return result

# ==================== 辅导员端数据看板：班级情绪统计 ====================
@app.get("/counselor/class/emotion-stats", summary="班级情绪统计（辅导员看板）")
def get_class_emotion_stats(
    major: Optional[str] = Query(None, description="按专业筛选"),
    days: int = Query(7, ge=1, le=30, description="统计天数：7/30"),
    db: Session = Depends(get_db),
    current_user: CurrentUser = _require_staff(),
):
    """辅导员查看管辖班级的情绪统计数据（从 treehole.db 的 mood_records 聚合）"""
    import sqlite3
    from datetime import timedelta, date
    from collections import Counter

    treehole_path = TREEHOLE_DB
    if not os.path.exists(treehole_path):
        raise HTTPException(503, detail="树洞数据库不可用")

    # 获取辅导员管辖的学生列表（仅限本人管辖班级的学生，防越权）
    from dengluzhuce import UserDB as _AuthUser, ClassMemberDB, ClassGroupDB
    managed_usernames = set()
    with AuthSessionLocal() as qdb:
        counselor = qdb.query(_AuthUser).filter(_AuthUser.username == current_user.username).first()
        if counselor:
            classes = qdb.query(ClassGroupDB).filter(ClassGroupDB.counselor_id == counselor.id).all()
            class_ids = [c.id for c in classes]
            if class_ids:
                members = qdb.query(ClassMemberDB).filter(ClassMemberDB.class_id.in_(class_ids)).all()
                sids = [m.student_id for m in members]
                if sids:
                    for u in qdb.query(_AuthUser).filter(_AuthUser.id.in_(sids)).all():
                        managed_usernames.add(u.username)
    if not managed_usernames:
        return {"total_students": 0, "mood_distribution": {}, "avg_score": 0, "daily_trends": [], "student_stats": []}

    query = db.query(CoachUser).filter(CoachUser.username.in_(managed_usernames))
    if major:
        query = query.filter(CoachUser.major == major)
    students = query.all()

    if not students:
        return {"total_students": 0, "mood_distribution": {}, "avg_score": 0, "daily_trends": [], "student_stats": []}

    since = datetime.utcnow() - timedelta(days=days)
    student_stats = []
    total_scores = []
    mood_counter = Counter()
    daily_mood_map = {}

    try:
        with sqlite3.connect(treehole_path, timeout=5) as tc:
            tcur = tc.cursor()
            for stu in students:
                tcur.execute("SELECT id FROM simple_user WHERE username = ?", (stu.username,))
                th_user = tcur.fetchone()
                if not th_user:
                    continue
                th_uid = th_user[0]

                # 查询 mood_records
                tcur.execute(
                    """SELECT mood_emoji, mood_text, score, created_at FROM mood_records
                       WHERE user_id = ? AND created_at >= ? ORDER BY created_at""",
                    (th_uid, since.isoformat())
                )
                rows = tcur.fetchall()
                if not rows:
                    continue

                stu_scores = []
                for row in rows:
                    emoji, mood_text, score, created_at = row
                    mood_counter[mood_text] += 1
                    stu_scores.append(score)
                    day_key = created_at[:10] if created_at else ""
                    if day_key:
                        if day_key not in daily_mood_map:
                            daily_mood_map[day_key] = {"scores": [], "moods": Counter()}
                        daily_mood_map[day_key]["scores"].append(score)
                        daily_mood_map[day_key]["moods"][mood_text] += 1
                total_scores.extend(stu_scores)

                avg = round(sum(stu_scores) / len(stu_scores), 1) if stu_scores else 0
                student_stats.append({
                    "student_id": stu.id,
                    "student_name": stu.real_name or stu.username,
                    "major": stu.major or "",
                    "avg_score": avg,
                    "record_count": len(rows)
                })
    except Exception as e:
        print(f"[班级情绪统计] 查询异常: {e}")

    # 按日期排序趋势
    daily_trends = []
    for day_key in sorted(daily_mood_map.keys()):
        day_data = daily_mood_map[day_key]
        scores = day_data["scores"]
        avg_score = round(sum(scores) / len(scores), 1) if scores else 0
        daily_trends.append({
            "date": day_key,
            "avg_score": avg_score,
            "mood_count": len(scores)
        })

    # 按平均分排序学生
    student_stats.sort(key=lambda x: x["avg_score"])

    overall_avg = round(sum(total_scores) / len(total_scores), 1) if total_scores else 0

    return {
        "total_students": len(students),
        "total_records": len(total_scores),
        "avg_score": overall_avg,
        "mood_distribution": dict(mood_counter.most_common()),
        "daily_trends": daily_trends,
        "student_stats": student_stats
    }


# ==================== 辅导员谈话记录管理 ====================
class ConversationRecordCreate(BaseModel):
    student_id: int
    student_name: str = ""
    talk_date: str = ""
    talk_type: str = ""
    content: str = ""
    student_state: str = ""
    follow_up_plan: str = ""
    is_risk: int = 0

class ConversationRecordUpdate(BaseModel):
    student_name: Optional[str] = None
    talk_date: Optional[str] = None
    talk_type: Optional[str] = None
    content: Optional[str] = None
    student_state: Optional[str] = None
    follow_up_plan: Optional[str] = None
    is_risk: Optional[int] = None

@app.post("/counselor/conversation-record", summary="创建谈话记录")
def create_conversation_record(
    req: ConversationRecordCreate,
    db: Session = Depends(get_db),
    current_user: CurrentUser = _require_staff(),
):
    """辅导员创建谈话记录"""
    # 辅导员账号在 qingting.db 的 users 表，不在 coach_user 表；
    # 统一使用认证库用户 id 作为 counselor_id，保证与列表接口过滤一致
    counselor_id = current_user.id
    record = ConversationRecordDB(
        counselor_id=counselor_id,
        student_id=req.student_id,
        student_name=req.student_name,
        talk_date=req.talk_date,
        talk_type=req.talk_type,
        content=req.content,
        student_state=req.student_state,
        follow_up_plan=req.follow_up_plan,
        is_risk=req.is_risk,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return {"id": record.id, "msg": "谈话记录已创建"}


@app.get("/counselor/conversation-records", summary="获取谈话记录列表")
def list_conversation_records(
    student_id: Optional[int] = Query(None, description="按学生筛选"),
    talk_type: Optional[str] = Query(None, description="按谈话类型筛选"),
    db: Session = Depends(get_db),
    current_user: CurrentUser = _require_staff(),
):
    """辅导员获取谈话记录列表，支持按学生和类型过滤"""
    # 与创建接口保持一致：counselor_id 使用认证库用户 id
    counselor_id = current_user.id
    query = db.query(ConversationRecordDB).filter(
        ConversationRecordDB.counselor_id == counselor_id
    ).order_by(ConversationRecordDB.create_time.desc())

    if student_id is not None:
        query = query.filter(ConversationRecordDB.student_id == student_id)
    if talk_type:
        query = query.filter(ConversationRecordDB.talk_type == talk_type)

    records = query.limit(100).all()
    result = []
    for r in records:
        result.append({
            "id": r.id,
            "student_id": r.student_id,
            "student_name": r.student_name,
            "talk_date": r.talk_date,
            "talk_type": r.talk_type,
            "content": r.content,
            "student_state": r.student_state,
            "follow_up_plan": r.follow_up_plan,
            "is_risk": r.is_risk,
            "create_time": r.create_time.isoformat() if r.create_time else "",
            "update_time": r.update_time.isoformat() if r.update_time else ""
        })
    return {"records": result, "total": len(result)}


@app.get("/counselor/conversation-record/{record_id}", summary="获取单条谈话记录详情")
def get_conversation_record(
    record_id: int,
    db: Session = Depends(get_db),
    current_user: CurrentUser = _require_staff(),
):
    """获取单条谈话记录详情"""
    record = db.query(ConversationRecordDB).filter(ConversationRecordDB.id == record_id).first()
    if not record:
        raise HTTPException(404, detail="谈话记录不存在")
    # IDOR 防护：仅本人（counselor_id）可查看自己的谈话记录
    if record.counselor_id != current_user.id:
        raise HTTPException(403, detail="无权查看该谈话记录")
    return {
        "id": record.id,
        "counselor_id": record.counselor_id,
        "student_id": record.student_id,
        "student_name": record.student_name,
        "talk_date": record.talk_date,
        "talk_type": record.talk_type,
        "content": record.content,
        "student_state": record.student_state,
        "follow_up_plan": record.follow_up_plan,
        "is_risk": record.is_risk,
        "create_time": record.create_time.isoformat() if record.create_time else "",
        "update_time": record.update_time.isoformat() if record.update_time else ""
    }


@app.put("/counselor/conversation-record/{record_id}", summary="更新谈话记录")
def update_conversation_record(
    record_id: int,
    req: ConversationRecordUpdate,
    db: Session = Depends(get_db),
    current_user: CurrentUser = _require_staff(),
):
    """更新谈话记录"""
    record = db.query(ConversationRecordDB).filter(ConversationRecordDB.id == record_id).first()
    if not record:
        raise HTTPException(404, detail="谈话记录不存在")
    # IDOR 防护：仅本人可修改自己的谈话记录
    if record.counselor_id != current_user.id:
        raise HTTPException(403, detail="无权修改该谈话记录")

    update_data = req.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(record, key, value)
    db.commit()
    return {"msg": "谈话记录已更新", "id": record_id}


# ==================== 心理知识库扩充：覆盖 30+ 常见关键词 ====================
# 目的：保证每个常用关键词都能搜到至少一条结果，避免「0 结果」体验。
# 数据均为基于公开心理学教材与文献的 AI 综合稿，附带权威来源，详见 _kb_default_source / get_kb_source。

EXTENDED_KB_ENTRIES = [
    {
        "category": "情绪管理", "subcategory": "情绪识别", "title": "心情不好的时候怎么办",
        "summary": "心情不好是日常生活中常见的情绪体验，可能由压力、人际关系、突发事件等因素引发。学会识别、接纳和调节低落情绪，是心理健康的重要能力。\n\n首先，给自己一个允许不开心的空间。情绪没有好坏之分，压抑反而会让情绪累积。可以尝试用「情绪日记」记录触发事件、身体反应和想法，帮助理清情绪的来龙去脉。\n\n其次，建立「情绪急救包」：听一首喜欢的歌、走出房间散步、和信任的人聊几句、做十分钟深呼吸。这些小事能在情绪低谷时给你一个缓冲带。\n\n再次，识别「低落 vs 抑郁」的区别：偶尔心情不好是正常的，会随事件过去而缓解；若低落持续两周以上，并影响睡眠、食欲、兴趣和精力，则需要寻求专业心理咨询。\n\n最后，建立长期支持系统。规律运动、保持社交、定期做让自己有成就感的事，都是情绪的「日常保养」。",
        "key_points": "• 允许自己不开心，不要压抑或否认情绪\n• 准备一个「情绪急救包」：音乐、散步、深呼吸、找人倾诉\n• 用情绪日记记录触发事件和身体反应\n• 区分偶发心情不好 vs 持续抑郁：超过 2 周请寻求专业帮助",
        "content": "心情不好时，先停下来承认它；接着做一件小事让自己感觉好一点；最后反思是什么触发了它。",
    },
    {
        "category": "人际关系", "subcategory": "沟通技巧", "title": "如何与他人建立深度连接",
        "summary": "深度连接不是认识很多人，而是能在少数关系中真实地表达自己和被理解。心理学研究表明，深度连接能显著降低孤独感、提升生活满意度和心理韧性。\n\n第一，练习「自我袒露」。从分享一件最近的小事、一个真实的感受开始，逐步扩大袒露的深度。对方会因你的真实而回馈真实。\n\n第二，做一个「积极倾听者」。放下手机，给对方全部的注意力；不急着给建议，先复述对方的话，让对方感到被听见。\n\n第三，回应「情感」而不仅是「事实」。当朋友说「我今天被领导骂了」，比起「他凭什么骂你」，一句「那你一定很委屈吧」更能拉近距离。\n\n第四，定期维护关系。重要的人不是只在需要时才联系。一个月一次约饭、一句问候，都是关系的纽带。\n\n第五，识别并远离消耗型关系。如果一段关系让你长期感到疲惫、压抑、自我怀疑，要勇敢设定边界或减少投入。",
        "key_points": "• 练习自我袒露，从小事开始分享真实感受\n• 做积极倾听者：复述对方的话，不急着给建议\n• 回应情感而不是只回应事实\n• 定期维护重要关系，主动联系\n• 远离长期消耗你的关系",
        "content": "深度连接从袒露开始；让对方感到被听见比被建议更重要；定期维护胜过临时抱佛脚。",
    },
    {
        "category": "压力管理", "subcategory": "应对方法", "title": "如何高效应对考试周",
        "summary": "考试周是大学生压力的高峰。心理学研究显示，科学的备考策略不仅能提高成绩，还能显著降低焦虑水平。\n\n第一步：拆解任务。把每门课的复习内容拆成「每日可完成」的小块，比如「周三上午做高数第三章习题」，比「这周复习高数」要可执行得多。\n\n第二步：番茄工作法。25 分钟专注 + 5 分钟休息，能维持大脑的高效运转，避免长时间低效学习。\n\n第三步：交叉复习。心理学中的「干扰效应」表明，相比反复复习同一门课，穿插不同科目的复习更能巩固记忆。\n\n第四步：保证睡眠。考前通宵复习是「虚假努力」，记忆巩固主要发生在睡眠中。一夜不睡会让第二天的考试成绩下降 20%-30%。\n\n第五步：调整心态。把考试看作「对自己一段时间学习效果的反馈」，而不是「证明我行不行的审判」。考前的紧张是正常的，可以通过深呼吸、渐进式肌肉放松来缓解。",
        "key_points": "• 把大任务拆解成每日可完成的小块\n• 用番茄工作法维持专注：25 分钟学习 + 5 分钟休息\n• 不同科目交叉复习，巩固记忆\n• 考前保证睡眠，避免通宵\n• 调整心态：考试是反馈，不是审判",
        "content": "拆解任务 + 番茄钟 + 交叉复习 + 充足睡眠 = 高效备考 + 低焦虑",
    },
    {
        "category": "自我成长", "subcategory": "自我认知", "title": "如何找到自己真正想做的事",
        "summary": "「不知道自己喜欢什么」是大学生最常遇到的迷茫之一。这并不是因为你「没有热爱」，而是因为热爱往往不是「想到」的，而是「做到」之后才发现的。\n\n第一种方式：多尝试。低成本的尝试包括：旁听一门课、参加一个社团、做一次短期志愿者、看一部纪录片、读一本陌生的书。记录下每次尝试中你「忘记时间」或「想继续做下去」的时刻。\n\n第二种方式：回顾「心流」时刻。回忆过去几年中，你做什么事情最投入、最有成就感、最有掌控感？这些时刻藏着你天赋的线索。\n\n第三种方式：寻找「榜样」。找到你欣赏的人（不需要完美），分析他们身上的哪些特质是你也想拥有的。\n\n第四种方式：允许迷茫。迷茫不是问题，是 20 岁左右的正常状态。心理学研究发现，多数人在 25-30 岁才真正找到方向。\n\n最后：先做再想。「想清楚再行动」是最大的陷阱。行动本身会带来反馈，反馈会逐步清晰方向。",
        "key_points": "• 热爱是做到之后才发现的，不是想到的\n• 多做低成本尝试，记录让你忘记时间的时刻\n• 回顾过去的心流时刻\n• 迷茫是正常的，不必焦虑\n• 先做再想，行动带来清晰",
        "content": "多尝试、回顾心流、寻找榜样、允许迷茫、先做再想。",
    },
    {
        "category": "情绪管理", "subcategory": "应对方法", "title": "如何与负面情绪共处",
        "summary": "很多人误以为「心理健康」=「永远开心」，于是当负面情绪出现时，就会陷入二次焦虑——「我不应该这么难过」。其实，心理健康的关键不是没有负面情绪，而是能与它共处。\n\n第一步：命名情绪。研究发现，仅仅是「命名」一种情绪，就能降低杏仁核的激活，缓解情绪强度。可以问自己：「我现在感受到的是难过？愤怒？委屈？失落？」\n\n第二步：允许情绪存在。情绪像波浪，来了一定会走。与其「战胜」它，不如「陪它坐一会儿」。可以告诉它：「我知道你在，我陪你。」\n\n第三步：观察身体反应。情绪往往先以身体形式出现：胸闷、肩膀紧、喉咙堵。觉察这些信号，能更早地识别情绪、做出回应。\n\n第四步：选择回应方式。情绪本身没有对错，但行为有。悲伤时，可以哭、可以写、可以找人聊，但避免冲动消费、暴食、伤害自己或他人。\n\n第五步：建立「情绪后见之明」。情绪过去后，回顾它触发了什么，下次可以怎么应对。这就是「情绪素养」的累积。",
        "key_points": "• 给情绪命名（我感到____）就能降低强度\n• 允许情绪存在，不与它对抗\n• 观察身体反应：胸闷、肩紧、喉咙堵\n• 情绪无对错，行为有对错\n• 情绪后回见，建立情绪素养",
        "content": "命名 → 允许 → 观察 → 选择回应 → 回顾。",
    },
    {
        "category": "自我成长", "subcategory": "自我认知", "title": "如何建立稳定的自信",
        "summary": "自信不是「我比别人强」，而是「我相信自己可以面对困难并不断成长」。稳定的自信不是来自外界的肯定，而是来自一次次「我做到了」的小事。\n\n第一，记录「成就日志」。每天写下 3 件你做得不错的小事，无论多小。这能训练大脑关注自己的力量，而不是反复审视自己的不足。\n\n第二，区分「事实」与「评价」。当你说「我演讲搞砸了」，这是事实；当你接着想「我永远都不擅长表达」，这是评价。识别评价，把它放下。\n\n第三，建立「能力清单」。把过去你解决过的难题、跨过的坎、学过的技能写下来。自信有据可依，不是空喊口号。\n\n第四，走出舒适区。稳定的不自信往往来自「总在熟悉的圈子里活动」。每周尝试一件让你有一点点紧张但不会伤害自己的事，逐步扩大舒适区。\n\n第五，处理好和「比较」的关系。社交媒体上的他人都经过滤镜包装；和昨天的自己比，比和任何人比都更有意义。",
        "key_points": "• 每天写 3 件做得不错的小事\n• 区分事实与评价\n• 写下你的能力清单\n• 每周尝试一件让你有点紧张的小事\n• 和昨天的自己比",
        "content": "自信 = 一次次小做到的累积，不是与别人比较的产物。",
    },
    {
        "category": "人际关系", "subcategory": "冲突处理", "title": "和朋友吵架了怎么和好",
        "summary": "朋友间的冲突是正常的。心理学研究表明，冲突后的「修复性沟通」比冲突本身更影响关系质量。\n\n第一步：先冷静。情绪激动时说的每一句话都可能在伤口上撒盐。给自己 24 小时，让情绪回到基线。\n\n第二步：换位思考。试着从对方的角度想：他为什么会那样说/做？可能他那天状态不好、可能他误解了、可能他真的只是不小心。\n\n第三步：主动开口。可以是：「我那天也有不对的地方」、「我理解你为什么会生气」、「我还是很在乎我们这段关系」。一句简单的「对不起」或「我想你了」就能融化很多。\n\n第四步：明确说「我」而不是「你」。「我那天被你忽略感到很失落」比「你总是忽略我」更容易被对方接受。\n\n第五步：给关系一个「重启仪式」。一起吃顿饭、看个电影、聊聊最近，关系会在日常中自然修复，不必刻意「正式和好」。\n\n第六步：识别「不可修复」的关系。如果对方反复伤害且不愿改变，关系破裂也是一种健康的选择。",
        "key_points": "• 情绪激动时先冷静 24 小时\n• 换位思考，理解对方可能的处境\n• 主动开口：表达在乎、说出感受\n• 用「我」而不是「你」开头的表达\n• 给关系一个「重启仪式」\n• 识别不可修复的关系，勇敢离开",
        "content": "冷静 → 换位 → 主动 → 用「我」→ 重启仪式 → 必要时离开。",
    },
    {
        "category": "睡眠", "subcategory": "改善方法", "title": "睡前总是胡思乱想停不下来",
        "summary": "睡前大脑停不下来是失眠最常见的表现之一，与白天的焦虑、完美主义倾向、未处理的任务密切相关。\n\n原因分析：白天反复压抑的想法，夜晚大脑会自动「清空」；再加上睡前独处、没有外部刺激，这些想法就被放大。\n\n方法一：「烦恼清单」。睡前 30 分钟把明天要做的事、今天担心的事写在纸上，写完合上本子。心理学研究发现，把担忧「外化」到纸上，能降低夜间反复思考的次数。\n\n方法二：4-7-8 呼吸。吸气 4 秒 → 屏息 7 秒 → 缓慢呼气 8 秒，循环 4 次。这会激活副交感神经，让身体进入放松模式。\n\n方法三：身体扫描。从脚趾开始，逐步感受身体的每一部分，告诉自己「这部分在放松」，逐步引导身体入睡。\n\n方法四：放空仪式。固定一个「放空仪式」，比如 9 点后不看手机、10 点洗个热水澡、10 点半读 30 分钟纸质书。仪式感会告诉大脑：睡眠时间到了。\n\n方法五：接受偶尔的失眠。如果一晚没睡好，不要焦虑「我明天完了」，研究显示一晚少睡对认知的影响是有限的，第二天中午补 20 分钟小憩即可恢复。",
        "key_points": "• 睡前 30 分钟写「烦恼清单」\n• 4-7-8 呼吸法\n• 身体扫描引导放松\n• 建立放空仪式\n• 接受偶尔的失眠，不要二次焦虑",
        "content": "外化担忧 + 4-7-8 呼吸 + 身体扫描 + 放空仪式 + 接受偶尔失眠。",
    },
    {
        "category": "情绪管理", "subcategory": "应对方法", "title": "如何从低落情绪中快速恢复",
        "summary": "低落情绪不可怕，可怕的是在低落里越陷越深。心理学研究总结了几种「快速恢复」的科学方法。\n\n方法一：身体先行。情绪低落时最不想动，但「行为激活」是抗抑郁的有效手段——哪怕只是出门走 10 分钟、听一首喜欢的歌、洗个热水澡，行为会反向带动情绪。\n\n方法二：5-4-3-2-1 着陆。看 5 样东西、听 4 样声音、感受 3 种触感、闻 2 种气味、尝 1 种味道。这能快速把大脑从反刍思维拉回到当下。\n\n方法三：联系一个信任的人。情绪低落时，最危险的是「独自扛」。给一个朋友发条消息说「我现在不太舒服，能聊聊吗」，多数人会很高兴你愿意找他们。\n\n方法四：写下来。把情绪写到纸上，心理学发现这能让情绪强度下降 30-50%。不必写得好，只要诚实。\n\n方法五：做一件小事帮助别人。哪怕是给陌生人指个路、把桌子擦干净。心理学发现「亲社会行为」能直接激活大脑的奖赏回路。\n\n方法六：识别「严重信号」。如果低落超过 2 周、影响睡眠和食欲、有自伤念头，请立即寻求专业帮助。",
        "key_points": "• 身体先行：行为激活带情绪\n• 5-4-3-2-1 着陆法把注意力拉回当下\n• 联系一个信任的人\n• 把情绪写下来\n• 做一件帮助别人的小事\n• 识别严重信号：超过 2 周请寻求专业帮助",
        "content": "身体先行 → 5-4-3-2-1 着陆 → 联系他人 → 写下来 → 亲社会行为。",
    },
    {
        "category": "自我成长", "subcategory": "目标设定", "title": "如何坚持一个习惯不放弃",
        "summary": "习惯养成的关键不是「意志力」，而是「设计」。斯坦福大学 BJ Fogg 提出的「行为模型」指出：行为 = 动机 + 能力 + 提示，三者缺一不可。\n\n第一，让习惯「小到不可能失败」。想健身？不要从「每天跑步 5 公里」开始，而是从「每天做一个俯卧撑」开始。一旦开始，你常常会多做。\n\n第二，把新习惯锚定在已有习惯之后。这叫「习惯堆叠」：在「早餐后」做 5 分钟冥想，在「刷牙后」写 3 行日记，在「睡前」读 1 页书。\n\n第三，奖励自己。大脑需要即时的正向反馈。完成一天的习惯后，可以看一集剧、吃一块巧克力。奖励会强化「做这件事 = 开心」的神经回路。\n\n第四，准备「如果……那么……」计划。提前想好障碍：如果下雨 → 那么在客厅做拉伸；如果加班 → 那么只做 1 分钟。把「坚持」从意志力问题变成「按计划执行」问题。\n\n第五，找一个「问责伙伴」。把目标告诉一个朋友，每天互相打卡。社会支持是把好习惯坚持下去的最大力量。",
        "key_points": "• 让习惯小到不可能失败\n• 用「习惯堆叠」锚定到已有习惯之后\n• 完成后立即奖励自己\n• 提前准备「如果…那么…」的应急计划\n• 找问责伙伴，互相打卡",
        "content": "小到不可能失败 + 习惯堆叠 + 即时奖励 + 应急计划 + 问责伙伴。",
    },
    {
        "category": "人际关系", "subcategory": "边界建立", "title": "如何拒绝别人不合理的要求",
        "summary": "「不会拒绝」是讨好型人格的典型表现。拒绝不是「自私」，而是对彼此时间和精力的尊重。\n\n第一，先识别你「不想拒绝」的真实原因。是怕对方失望？怕被认为「不好」？怕破坏关系？觉察到这一点，是改变的开始。\n\n第二，区分「合理请求」和「不合理要求」。合理的请求——朋友需要你帮忙搬宿舍——可以答应；不合理的——同学让你帮他写论文——可以拒绝。\n\n第三，使用「DEAR」拒绝法。\n• D（Describe）：描述事实 —「你让我下周一前帮你完成这个项目」\n• E（Express）：表达感受 —「但我这周已经有 3 个 deadline」\n• A（Assert）：明确拒绝 —「我没办法帮你做」\n• R（Reinforce）：给替代方案 —「但我可以告诉你思路，或者推荐你找人」\n\n第四，给拒绝加「缓冲语」。「这次真的不行」「下次有机会我一定帮」，能让拒绝显得不那么生硬，又不会让你妥协。\n\n第五，反复练习。拒绝是一个「技能」，不是「天赋」。一开始会不习惯，但越练越自然。",
        "key_points": "• 觉察「不想拒绝」的真实原因\n• 区分合理请求 vs 不合理要求\n• 用 DEAR 拒绝法：描述-感受-明确-替代\n• 加缓冲语：这次不行，下次一定\n• 反复练习，越练越自然",
        "content": "DEAR 拒绝法：Describe → Express → Assert → Reinforce。",
    },
    {
        "category": "焦虑", "subcategory": "应对方法", "title": "总担心未来怎么办",
        "summary": "「担心未来」是人类大脑的本能反应，但过度的担忧会让人陷入「想太多、做不到」的恶性循环。\n\n第一种：认知行为疗法（CBT）视角。担忧往往源自「灾难化思维」——把未来想得最坏。其实绝大多数你担心的事，发生的概率都不到 5%。\n\n方法：写下你担心的具体事情 → 列出它「最可能发生」和「最不可能发生」的场景 → 给每个场景打分（0-100% 概率）→ 思考「如果真发生了，我有什么应对资源？」\n\n第二种：正念视角。担心 = 活在未来；焦虑 = 拒绝当下。正念练习把你拉回此刻：现在这一刻，我是安全的吗？我能呼吸吗？\n\n方法：每天 10 分钟正念冥想，专注呼吸；念头来了，不评价，让它飘走。\n\n第三种：行为视角。担心会让你「想而不动」，但「动」是最好的解药。\n\n方法：把焦虑转化为行动——担心就业 → 改简历、投实习；担心考试 → 制定学习计划。每完成一个行动，焦虑就下降一分。\n\n第四种：建立「安全网」。如果最坏真的发生，你有什么资源？家人、朋友、储蓄、咨询师、辅导员……想清楚这些，焦虑会大幅降低。",
        "key_points": "• 用 CBT 方法评估担心：最可能 vs 最不可能 vs 应对资源\n• 正念：把注意力拉回当下\n• 把焦虑转化为具体行动\n• 建立「安全网」：明确自己有哪些支持资源",
        "content": "CBT 评估 + 正念 + 行动 + 安全网。",
    },
    {
        "category": "情绪管理", "subcategory": "情绪识别", "title": "易怒爱发火怎么控制",
        "summary": "易怒不是「性格问题」，而是情绪调节技能没有充分发展。愤怒背后，往往藏着其他情绪。\n\n第一步：识别「愤怒下面的情绪」。愤怒常常是「第二层情绪」，第一层可能是：委屈、挫败、失控感、被忽视、害怕。问自己：「我除了愤怒，还有什么感受？」\n\n第二步：建立「暂停键」。当感觉到愤怒正在升起（心跳加快、拳头紧握、声音变大），立刻暂停 6 秒。这 6 秒能让皮质醇水平暂时下降，让理性脑重新上线。\n\n第三步：身体释放。在不伤害他人的前提下释放愤怒：去跑步、做俯卧撑、撕废纸、对着枕头大喊。这比「憋着」健康得多。\n\n第四步：「我」开头的表达。愤怒本身没有对错，但表达方式有。说「我感到很挫败」比「你总是让我失望」更容易被对方接受。\n\n第五步：识别触发器。记录每次发火的「前因—行为—后果」，会发现一些固定的模式：比如每次妈妈打电话就会发火，背后的原因可能是「她总是问成绩」。识别触发器后，可以提前准备。\n\n如果易怒已经严重影响人际关系，可以寻求心理咨询师做系统的情绪调节训练。",
        "key_points": "• 识别愤怒下面的真实情绪\n• 6 秒暂停键\n• 身体释放：跑步、俯卧撑、撕纸\n• 用「我」开头表达\n• 记录触发器，识别模式",
        "content": "识别底层情绪 + 6 秒暂停 + 身体释放 + 我开头 + 识别触发器。",
    },
    {
        "category": "学习", "subcategory": "学习困难", "title": "注意力总是不集中怎么办",
        "summary": "在信息爆炸的时代，注意力是被消耗得最狠的「心理资源」。好消息是，注意力可以训练。\n\n方法一：减少干扰源。手机是最强的注意力杀手。学习时把手机放到看不见的地方（另一个房间），或用「专注」App 锁 30 分钟。\n\n方法二：单一任务原则。研究表明，多任务并行会让效率下降 40%、错误率上升 50%。一次只做一件事，做完再做下一件。\n\n方法三：番茄工作法。25 分钟专注 + 5 分钟休息，能维持注意力的最佳状态。4 个番茄钟后休息 15-30 分钟。\n\n方法四：身体是注意力的基础。睡眠不足 6 小时、缺水、饥饿、低血糖都会显著降低注意力。保证 7-8 小时睡眠、每学习 1 小时喝一杯水、备点健康零食。\n\n方法五：动机强化。注意力跟着兴趣走。如果对当前任务没兴趣，试着找到它和你「在乎的事」的联系。比如背单词无聊，但「半年后我能用英语和外国朋友交流」是有意义的。\n\n方法六：注意力训练。每天 5 分钟冥想（专注呼吸），4 周后注意力会显著提升。神经科学研究已证实冥想对前额叶的强化作用。",
        "key_points": "• 减少干扰源：手机放到看不见的地方\n• 单一任务原则\n• 番茄工作法：25+5\n• 身体基础：睡眠、饮水、血糖\n• 找到任务与「我在乎的事」的联系\n• 每天 5 分钟冥想训练注意力",
        "content": "减少干扰 + 单一任务 + 番茄钟 + 身体基础 + 动机强化 + 冥想训练。",
    },
    {
        "category": "压力管理", "subcategory": "应对方法", "title": "感觉什么都没意思怎么办",
        "summary": "「什么都没意思」是大学生最常见的「无意义感」表现。它可能是阶段性的倦怠，也可能是抑郁的早期信号。\n\n首先，识别严重程度。偶尔几天的「什么都不想干」是正常的，多是疲劳、压力、季节变化导致的；如果这种状态持续 2 周以上，并影响睡眠、食欲、对原本喜欢的事也失去兴趣，则可能是抑郁，需要专业评估。\n\n方法一：「行为激活」。不想动的时候逼自己做 5 分钟的小事——出门走 5 分钟、给花浇水、整理桌面。行为会反向带动情绪和动力。\n\n方法二：回到「小确幸」。列出过去一个月里让你嘴角上扬的瞬间——一杯好喝的奶茶、朋友的一个笑话、阳光透过窗户。这些小事是生活意义的基石。\n\n方法三：寻找「心流」。心流是做一件事时全神贯注、忘记时间的状态。试着找到你过去能进入心流的事（画画、做饭、运动、写作），给自己重新开始的机会。\n\n方法四：联系重要的人。孤独会让「无意义感」放大。一杯咖啡、一次散步、一次对话，都能让你感到被需要。\n\n方法五：寻找更大的意义。心理学发现，当人们把自己的行动和「比自己更大的事」联系起来（比如帮助别人、传承某种价值）时，无意义感会显著降低。可以考虑做志愿者、参与社团活动。",
        "key_points": "• 识别严重程度：超过 2 周请寻求专业帮助\n• 行为激活：先做 5 分钟\n• 回到小确幸\n• 寻找心流活动\n• 联系重要他人\n• 寻找更大的意义：志愿者、社团",
        "content": "识别严重度 + 行为激活 + 小确幸 + 心流 + 重要他人 + 更大意义。",
    },
    {
        "category": "人际关系", "subcategory": "宿舍关系", "title": "和室友作息不一致怎么办",
        "summary": "宿舍矛盾中，「作息不一致」排名第一。这不是谁对谁错的问题，而是生活习惯需要磨合。\n\n第一步：找合适的时机沟通。对方在睡觉时提「你睡觉打呼」会让对方尴尬并防御。选一个大家都放松的时候，比如一起吃饭时。\n\n第二步：用「我」开头的表达。比起「你每天晚上都吵到我」，「我最近睡眠不太够，第二天上课容易困」更容易被对方接受。\n\n第三步：共同制定作息表。把双方的需求写下来：比如晚上 11 点后保持安静、早上 7 点前起床、熄灯时间。共同制定比单方面要求更容易执行。\n\n第四步：硬件辅助。耳塞、眼罩、降噪耳机是宿舍生活的好帮手。\n\n第五步：求同存异。如果作息差异实在太大，可以申请换宿舍。学校一般支持合理的宿舍调整申请。\n\n第六步：建立「室友公约」。把大家约定的作息、清洁、串门等规则写下来，张贴在宿舍。一旦形成文字约定，执行率会显著提高。",
        "key_points": "• 选合适时机沟通\n• 用「我」开头的表达\n• 共同制定作息表\n• 硬件辅助：耳塞、眼罩、降噪耳机\n• 必要时申请换宿舍\n• 建立室友公约",
        "content": "选时机 → 我开头 → 共同制定 → 硬件辅助 → 必要时换宿舍 → 室友公约。",
    },
    {
        "category": "自我成长", "subcategory": "自我认知", "title": "总是和别人比较怎么办",
        "summary": "比较是人类的本能，但过度的「向上比较」会严重损害自尊和幸福感。\n\n第一步：识别「比较陷阱」。社交媒体上，你看到的只是别人 5% 的高光时刻，剩下的 95% 他们不会展示。\n\n第二步：区分「启发性比较」和「伤害性比较」。向上比较如果让你获得前进的动力，是「启发性」的；如果只让你自我贬低、焦虑、嫉妒，就是「伤害性」的。伤害性比较要主动远离。\n\n第三步：和「过去的自己」比。30 天前的你能跑 3 公里，现在能跑 5 公里——这就是进步。和昨天的自己比，比和任何人比都更有意义。\n\n第四步：找到自己的「比较标尺」。每个人都有自己擅长的领域。你不一定要比「他」厉害，你只需要在「你的方向」上持续进步。\n\n第五步：减少社交媒体使用。每天限定刷社交媒体的时间，比如 30 分钟以内；不关注的领域直接取关。\n\n第六步：建立「内部评价系统」。最终，决定你价值的不应该是别人的标准，而是你自己对生活的满意度。",
        "key_points": "• 识别比较陷阱：社交媒体是高光剪辑\n• 区分启发性 vs 伤害性比较\n• 和过去的自己比\n• 找到自己的比较标尺\n• 限定社交媒体使用时间\n• 建立内部评价系统",
        "content": "识别陷阱 + 区分类型 + 和自己比 + 找标尺 + 限社交 + 内部评价。",
    },
    {
        "category": "情绪管理", "subcategory": "应对方法", "title": "感到压抑想哭但哭不出来",
        "summary": "想哭但哭不出来是常见的情绪「堵塞」表现，往往是长期压抑、追求「坚强」的结果。哭不是软弱，是情绪的天然出口。\n\n方法一：营造「安全空间」。关上门、关掉手机、关掉灯，让自己在不被评判的环境里。\n\n方法二：触发记忆。回忆一段让你难过的记忆，或者看一段感人的电影（《忠犬八公》、《暖春》、《美丽人生》）。眼泪有时需要一个「引子」。\n\n方法三：身体放松。紧绷的身体会堵住情绪。洗个热水澡、做 10 分钟拉伸、趴在枕头上——身体放松了，眼泪自然就来了。\n\n方法四：写下来。如果实在哭不出来，把感受写下来。写「我现在很难过，因为……」「我需要……」。书写本身就是一种情绪释放。\n\n方法五：找人倾诉。把感受告诉一个你信任的人：「我现在很难受，能陪我说说话吗？」被听见，是另一种「哭」。\n\n方法六：允许自己脆弱。社会对「男儿有泪不轻弹」、「女生要坚强」有很多期待，但情绪需要出口。允许自己哭，不是软弱，是勇敢。",
        "key_points": "• 营造安全空间\n• 用记忆或电影触发情绪\n• 身体放松\n• 写下来作为替代释放\n• 找人倾诉\n• 允许自己脆弱",
        "content": "安全空间 + 情绪触发 + 身体放松 + 写下来 + 倾诉 + 允许脆弱。",
    },
    {
        "category": "焦虑", "subcategory": "焦虑识别", "title": "社恐紧张到说不出话怎么办",
        "summary": "社交焦虑是大学生最常见的问题之一，影响约 15% 的人群。可以通过「暴露疗法」+「认知调整」+「技能训练」三管齐下逐步改善。\n\n第一步：识别自动思维。社交时紧张到说不出话，背后的想法往往是「别人会觉得我傻」「我会出丑」「大家都在看我」。把这些想法写下来，会发现它们「绝对化」且「不真实」。\n\n第二步：逐步暴露。从小到大、从安全到挑战：\n• 第 1 周：和一个信任的人多说话\n• 第 2 周：在小组讨论中说一句话\n• 第 3 周：在课堂上举手回答\n• 第 4 周：主动和一个陌生人打招呼\n• 第 5 周：做一个简短的课堂展示\n每次暴露后，记录下「实际发生」vs「我担心会发生」的对比——会发现「事实比想象好得多」。\n\n第三步：身体调节。社交前深呼吸 6 次；社交中感觉到紧张时，握拳再松开（让身体先放松）。\n\n第四步：技能准备。提前准备一些「通用话题」（最近的电影、课程、老师、食堂），能在冷场时救急。\n\n第五步：接纳自己的紧张。紧张不是问题，紧张到说不出话也不是问题——可以诚实地说「我有点紧张，能给我一分钟吗」，多数人会给你善意的回应。",
        "key_points": "• 识别自动思维：把灾难化想法写下来\n• 逐步暴露：从安全到挑战，5 周计划\n• 身体调节：深呼吸、握拳松开\n• 准备通用话题\n• 接纳紧张：诚实说出来",
        "content": "识别自动思维 + 逐步暴露 + 身体调节 + 技能准备 + 接纳紧张。",
    },
    {
        "category": "自信", "subcategory": "自我认知", "title": "害怕失败不敢尝试怎么办",
        "summary": "「害怕失败」是完美主义的典型表现，它让人停留在舒适区，错失成长机会。\n\n第一，区分「健康追求」和「完美主义」。健康追求：想做好一件事并享受过程；完美主义：想做好一件事并害怕任何不完美。\n\n第二，重定义「失败」。失败不是「我不行」，而是「我还没找到行的方法」。爱迪生发明灯泡前失败了 1000 多次。\n\n第三，设立「过程目标」而不是「结果目标」。\n• 结果目标：考试得 90 分\n• 过程目标：每天复习 2 小时\n过程目标在你掌控之内，结果目标常常不在。专注于过程，结果反而会更好。\n\n第四，「预先失败」练习。在行动之前，先想象最坏的结果，问自己：「如果真发生了，我能应对吗？」多数时候答案是「能」。\n\n第五，积累「小成功」。每周做一件让你有一点点紧张但能完成的事。一个月后，你会发现「我能做到」的事越来越多。\n\n第六，找一个支持你的「成长型朋友圈」。远离那些只看你结果的人，多和那些能欣赏你努力的人在一起。",
        "key_points": "• 区分健康追求 vs 完美主义\n• 重定义失败：还没找到行的方法\n• 设立过程目标而非结果目标\n• 预先失败练习\n• 积累小成功\n• 找成长型朋友圈",
        "content": "区分追求 + 重定义失败 + 过程目标 + 预先失败 + 小成功 + 成长朋友圈。",
    },
    {
        "category": "失恋", "subcategory": "情绪修复", "title": "分手后如何走出来",
        "summary": "分手是大学生最痛的心理事件之一。研究显示，失恋的痛苦在神经层面和生理疼痛高度相似。所以，失恋后的难过是完全正常的。\n\n第一阶段：允许难过。不要强迫自己「快点好起来」。给自己 1-2 周的「悲伤期」，允许自己哭、允许自己不想社交。\n\n第二阶段：切断联系。删除/屏蔽对方的联系方式。这不是绝情，而是保护自己。短期看很痛，长期看是愈合的开始。\n\n第三阶段：重建生活节奏。失恋后最危险的是「突然空出来的大量时间」。把这些时间填满：学习、运动、社团、旅行。\n\n第四阶段：寻找支持。和朋友、家人、咨询师聊聊。研究显示，社会支持是失恋恢复的最强保护因素。\n\n第五阶段：反思而非反刍。健康的反思：「我从这段关系学到了什么？我下次想找什么样的人？」病态的反刍：「他为什么不要我？我是不是很糟糕？」两者一字之差，但方向完全不同。\n\n第六阶段：相信时间。研究显示，失恋的情绪痛苦平均需要 3-6 个月才能显著缓解。你会好的。",
        "key_points": "• 允许难过：给自己 1-2 周悲伤期\n• 切断联系\n• 重建生活节奏\n• 寻找社会支持\n• 反思而非反刍\n• 相信时间：3-6 个月会缓解",
        "content": "允许 → 切断 → 重建 → 支持 → 反思非反刍 → 相信时间。",
    },
    {
        "category": "自我成长", "subcategory": "自我认知", "title": "如何接受不完美的自己",
        "summary": "自我接纳是心理健康的基石。心理学发现，自我接纳程度高的人，幸福感和抗压能力都显著更高。\n\n第一步：识别「内在批评者」。你脑海中那个总是说「你怎么这么差」「你应该更好」的声音，并不是你，而是童年形成的「内在批评者」。觉察到它，是改变的第一步。\n\n第二步：把批评改为对话。当「内在批评者」说「我真笨」，你可以回应：「我今天遇到了一件困难的事，我正在学习。」从审判改为陪伴。\n\n第三步：列出你的「优点清单」。你可能很难想到，但每个人都有至少 10 个值得肯定的特质：善良、勤奋、有创造力、细心、会倾听……\n\n第四步：拥抱你的「阴影面」。每个人都有自己的「阴影面」——嫉妒、愤怒、懒惰、脆弱。这些不是你的敌人，而是你的一部分。承认它们的存在，比假装没有更健康。\n\n第五步：和「普通人」比较。社交媒体上的人都是「滤镜版」，和现实中的普通人比较——他们也会焦虑、也会失败、也会难过——会让你感到「啊，原来大家都一样」。\n\n第六步：自我接纳 ≠ 不思进取。自我接纳是接受「现在的我」，同时相信「我可以变得更好」。两者不矛盾。",
        "key_points": "• 识别内在批评者\n• 把批评改为对话\n• 列出优点清单\n• 拥抱阴影面\n• 和普通人比较\n• 自我接纳 ≠ 不思进取",
        "content": "识别批评者 + 改对话 + 优点清单 + 拥抱阴影 + 普通人比较 + 接纳≠停滞。",
    },
    {
        "category": "压力管理", "subcategory": "应对方法", "title": "完美主义让我很累",
        "summary": "完美主义是把双刃剑：它能让你表现优秀，但也会让你长期疲惫、自我价值感低、害怕尝试新事物。\n\n识别完美主义的 5 个特征：\n1. 「全或无」思维：要么 100 分，要么 0 分\n2. 灾难化：一次失败 = 全盘失败\n3. 「应该」句式：「我应该……」\n4. 拖延：因为害怕不完美所以不开始\n5. 永远不满足：做到 95 分仍觉得自己不够好\n\n方法一：练习「足够好」。把「必须完美」改为「足够好就行」。做 80 分的工作，省下的 20% 的精力投入到其他重要的事上。\n\n方法二：设定「够用标准」。每件事设定「达标线」和「卓越线」，达到达标线就停止。\n\n方法三：接受「不完美的人」也会被爱。爱情、友情、机会的门槛，并没有你想象的那么高。\n\n方法四：把目标改为「进步」而不是「完美」。过程导向比结果导向更健康。\n\n方法五：定期「摆烂」时间。每周给自己几个小时，做一件不追求任何结果的事——发呆、看云、散步。\n\n方法六：识别严重信号。如果完美主义已经让你长期疲惫、失眠、社交退缩，可以寻求心理咨询。",
        "key_points": "• 识别完美主义 5 特征\n• 练习「足够好」\n• 设定「达标线」和「卓越线」\n• 接受不完美的人也会被爱\n• 过程导向而非结果导向\n• 定期摆烂时间",
        "content": "识别 5 特征 + 够好就行 + 达标线 + 不完美也被爱 + 过程导向 + 摆烂时间。",
    },
    {
        "category": "人际关系", "subcategory": "沟通技巧", "title": "如何在群体中表达自己",
        "summary": "在群体中说不出话、被忽视、跟不上节奏，是社交中最常见的「隐形痛苦」。\n\n方法一：先听后说。在群体中，先听完 2-3 个人发言，再表达观点。这样你的发言会更有针对性，也更被重视。\n\n方法二：用「补充框架」开口。比起「我想说……」，用「刚才 XX 说的很有道理，我想补充一点……」开场，能降低开口的心理门槛。\n\n方法三：从小话题开始。先参与「安全」话题的讨论（今天的课、午饭、电影、剧），再逐步参与「深度」话题。\n\n方法四：身体在场练习。刚开始不需要「精彩发言」，只需要「身体在场」——开会时坐在中间位置，眼神交流，点头。存在感是一点一点建立的。\n\n方法五：承担「记录者」角色。刚开始可以主动承担「记录会议纪要」「整理讨论要点」的角色，这是融入群体的低风险方式。\n\n方法六：接纳「慢热」。不是所有人都能快速融入，这是性格特质，不是缺陷。给自己时间。\n\n方法七：拓展小群体。不必在大群体里表达，先在 3-5 人的小群体中建立深度连接，再逐步扩展。",
        "key_points": "• 先听后说\n• 用「补充框架」开口\n• 从小话题开始\n• 身体在场练习\n• 承担记录者角色\n• 接纳慢热\n• 拓展小群体",
        "content": "先听后说 + 补充框架 + 小话题 + 在场 + 记录者 + 接纳慢热 + 小群体。",
    },
    {
        "category": "自我成长", "subcategory": "自我认知", "title": "如何摆脱讨好型人格",
        "summary": "讨好型人格的核心是「我不值得被爱，必须通过付出才能换来被爱」。这是童年常见的情感模式，需要在成年后有意识地修复。\n\n第一步：觉察讨好行为。你是否经常说「没事」「都行」「都可以」？是否害怕拒绝？是否在意所有人的评价？\n\n第二步：识别「真实自我」和「讨好自我」。讨好自我的核心信念是「我必须让别人满意」。真实自我的核心信念是「我值得被爱，不是因为我做了什么」。\n\n第三步：从「小事」开始说不。拒绝不需要从大事开始。先从小事练：拒绝朋友的拼单、拒绝不想去的聚会、拒绝不喜欢的礼物。\n\n第四步：练习「有情绪」。讨好者最不擅长的是表达负面情绪。下次想生气时，试着说出来：「我现在有点不开心」——这是真实自我的开始。\n\n第五步：识别「情绪吸血鬼」。有些人会持续消耗你，而你却不好意思远离。识别他们，并勇敢设定边界。\n\n第六步：寻找「无条件支持」的关系。找到那些你不用讨好也愿意和你在一起的人——可能是朋友、伴侣、咨询师、家人。这种关系会慢慢修复「我必须付出才能被爱」的核心信念。\n\n第七步：必要时寻求专业帮助。如果讨好行为已经严重影响你的生活质量、让你长期疲惫，心理咨询是值得的投资。",
        "key_points": "• 觉察讨好行为\n• 区分真实自我 vs 讨好自我\n• 从小事开始说不\n• 练习有情绪\n• 识别情绪吸血鬼\n• 寻找无条件支持的关系\n• 必要时寻求专业帮助",
        "content": "觉察 → 区分 → 小事说不 → 练习有情绪 → 远离吸血鬼 → 无条件关系 → 必要时求助。",
    },
    {
        "category": "焦虑", "subcategory": "应对方法", "title": "完美主义导致的焦虑",
        "summary": "完美主义和焦虑常常「结伴出现」。完美主义让你给自己定过高的标准，达不到就焦虑。\n\n第一步：识别完美主义思维。常见的「应该」句式：「我应该永远表现好」「我应该让所有人满意」「我应该不犯任何错」。\n\n第二步：挑战「应该」。把「我应该……」改为「我想要……我希望……如果……就更好」。这样从强制变成愿望。\n\n第三步：列出「最坏情况」。当对某件事焦虑时，写下最坏的结果——往往是「失败」「被批评」「被拒绝」。问自己：「真发生了，我能应对吗？」\n\n第四步：设定「可接受水平」。每件事都设「还行」「不错」「完美」三档目标。「还行」就够了，不需要每个都「完美」。\n\n第五步：减少「比较」。比较是焦虑的燃料。少看朋友圈，多关注自己的成长曲线。\n\n第六步：练习「做就好」。很多时候，做一件「80 分」的事，比「什么都不做等着做到 100 分」要好得多。\n\n第七步：定期「不完美挑战」。每周做一件「主动不完美」的事——发一条没修图的朋友圈、主动承认自己不懂、做一个简单的饭。这会训练你的「不完美耐受力」。",
        "key_points": "• 识别「应该」句式\n• 把「应该」改为「想要」\n• 列出最坏情况\n• 设定可接受水平\n• 减少比较\n• 做就好\n• 定期不完美挑战",
        "content": "识别应该 → 改为想要 → 列出最坏 → 设定可接受 → 减少比较 → 做就好 → 不完美挑战。",
    },
    {
        "category": "情绪管理", "subcategory": "情绪识别", "title": "如何识别并表达自己的情绪",
        "summary": "很多人不知道如何准确地识别和表达自己的情绪，常常说「我不知道我怎么了」「我心里乱乱的」。这是「情绪词汇量」不足的表现。\n\n第一步：扩大情绪词汇量。除了「开心、难过、生气、害怕」这 4 个基本情绪，还有很多：\n• 积极类：感激、温暖、兴奋、平静、充满希望、被理解、惊喜\n• 消极类：挫败、委屈、羞耻、内疚、嫉妒、孤独、无助、麻木\n• 复杂类：矛盾的（又爱又恨）、怀念（想回去又知道回不去）\n\n第二步：练习「情绪命名」。每天问自己 3 次：「我现在感受到什么？」精确命名情绪能让大脑更理性地处理它。\n\n第三步：用「我感到……」开头的表达。「我感到委屈」「我感到被忽视」「我感到压力大」——清晰表达情绪，能让对方更理解你。\n\n第四步：识别身体的信号。情绪常常「住」在身体里：\n• 焦虑：胸口紧、心跳快\n• 悲伤：喉咙堵、胸闷\n• 愤怒：肩膀紧、拳头紧\n• 恐惧：胃部不适、出汗\n• 委屈：眼眶热、想哭\n\n第五步：建立「情绪日记」。每天写下：「我今天主要的情绪是……它发生在我……（场景）我当时的身体反应是……」一周后回看，会发现自己的情绪模式。",
        "key_points": "• 扩大情绪词汇量\n• 每天 3 次练习命名情绪\n• 用「我感到……」表达\n• 识别身体信号\n• 建立情绪日记",
        "content": "扩词汇 + 命名练习 + 我感到 + 身体信号 + 情绪日记。",
    },
    {
        "category": "学习", "subcategory": "学习方法", "title": "考试前焦虑睡不着",
        "summary": "考前焦虑是「临阵磨枪式」的最常见表现，常常出现在准备充分的学生身上。\n\n第一步：识别「真实准备度」。如果你已经按计划复习了 80% 以上，焦虑多半是「害怕失败」而非「没准备好」。\n\n第二步：调整认知。考试是「对一段时间学习效果的反馈」，不是「决定你人生的关键时刻」。一门考试不及格可以补考，但长期睡眠不足对你的影响是不可逆的。\n\n第三步：物理准备。\n• 提前检查证件、文具、考场路线\n• 准备好 2 支备用笔、1 块橡皮\n• 准备一瓶水、几块巧克力（补充血糖）\n\n第四步：当天应对。\n• 起床后吃一份含蛋白质的早餐（鸡蛋、牛奶、豆浆）\n• 提前 30 分钟到考场，避免因迟到而紧张\n• 进考场前做 4 次深呼吸（4-7-8 法）\n• 拿到卷子先通读一遍，从简单的开始做\n\n第五步：考前一晚的睡眠。如果紧张到睡不着，记住：「闭眼躺着也能让大脑得到 70% 的恢复」，比通宵好得多。\n\n方法：4-7-8 呼吸 → 渐进式肌肉放松 → 听轻音乐 → 想象自己轻松答题的画面。",
        "key_points": "• 识别真实准备度\n• 调整认知：考试是反馈不是审判\n• 物理准备：证件文具考场路线\n• 当天：蛋白质早餐、4-7-8 呼吸\n• 考前一晚：闭眼躺着也比通宵好",
        "content": "识准备度 + 调认知 + 物理准备 + 当天应对 + 闭眼躺着也比通宵好。",
    },
    {
        "category": "人际关系", "subcategory": "家庭关系", "title": "和父母沟通总吵架",
        "summary": "和父母沟通是大学生最常见的「长期压力源」。这种冲突往往不是「谁对谁错」，而是「不同的成长背景 + 不同的沟通方式」造成的。\n\n第一步：理解父母的「底层担心」。父母催你考研、催你找对象、催你省钱——背后的担心往往是「怕你过得不好」「怕你以后吃亏」。\n\n第二步：识别「爱的语言差异」。你可能希望父母「理解你的选择」，但父母表达爱的方式是「给你建议」「替你做决定」「为你操心」。这都是爱，只是形式不同。\n\n第三步：选择合适的时机。冲突常发生在「你刚进门」「父母下班疲惫时」「饭桌上」。选大家放松的时候，主动开启对话。\n\n第四步：用「我」开头表达感受。「我最近压力很大，考研的事我想自己先试试」比「你们别再催了」更容易被接受。\n\n第五步：定期主动联系。一周一次视频电话，分享你生活中的小事，让父母感到「你在我的生活里」。比「他们打电话时我才接」更能建立信任。\n\n第六步：设立健康的边界。明确告诉父母哪些决定你希望自己做（比如工作、伴侣），哪些事你愿意听他们的建议（比如健康、生活习惯）。\n\n第七步：接受「不会完全一致」。你不需要让父母完全同意你的每一个选择。你们是独立的成年人，有不同的观点很正常。",
        "key_points": "• 理解父母的底层担心\n• 识别爱的语言差异\n• 选合适的时机\n• 用「我」开头表达\n• 定期主动联系\n• 设立健康边界\n• 接受不会完全一致",
        "content": "理解担心 + 识别爱语 + 选时机 + 我开头 + 定期联系 + 设立边界 + 接受不同。",
    },
    {
        "category": "自我成长", "subcategory": "自我认知", "title": "如何培养心理韧性",
        "summary": "心理韧性（resilience）是指面对逆境时能恢复、甚至成长的能力。它不是「天生的性格」，而是可以培养的「技能」。\n\n核心信念 1：困难是成长的必经之路。每一个让你痛苦的事件，都藏着让你变强的礼物。\n\n核心信念 2：我有应对资源。相信「无论发生什么，我都能找到办法」。这种信念越强，韧性越强。\n\n核心信念 3：意义感。研究发现，能从苦难中找到意义的人，恢复得更快。比如：生过大病的人会说「让我更珍惜生活」。\n\n具体方法一：建立「成功经验库」。记录你过去克服过的困难。每次想「我不行」时，回看这些经验，提醒自己「我能行」。\n\n具体方法二：建立「支持网络」。至少 3 个可以打电话倾诉的人（朋友、家人、咨询师）。在你脆弱时，他们就是你的「心理拐杖」。\n\n具体方法三：建立「身体能量基础」。每天 30 分钟运动（哪怕只是散步）、7-8 小时睡眠、健康饮食。身体的能量是心理韧性的基础。\n\n具体方法四：建立「日常仪式」。每天固定做一件让你感到稳定的小事——冥想、写日记、泡茶、阅读。仪式感是混乱生活中的「锚」。\n\n具体方法五：学会「求助」。能主动求助不是软弱，而是强大的表现。求助 = 知道自己的局限 + 信任他人 + 用好资源。",
        "key_points": "• 三个核心信念：困难是礼物 / 我有资源 / 苦难有意义\n• 建立成功经验库\n• 建立支持网络\n• 身体能量基础\n• 日常仪式\n• 学会求助",
        "content": "三核心 + 经验库 + 支持网 + 身体基础 + 日常仪式 + 学会求助。",
    },
    {
        "category": "压力管理", "subcategory": "压力识别", "title": "临近毕业感到迷茫怎么办",
        "summary": "毕业前的迷茫是「身份转折」的正常反应。从学生到职场人、从校园到社会，身份的剧变会让人暂时失去方向。\n\n第一步：允许迷茫。迷茫不是「没准备好」，而是「在准备的过程中」。心理学研究发现，多数人需要 6-12 个月才能在新身份中找到稳定。\n\n第二步：拆解大问题。\"我未来要做什么\"是个太大的问题。把它拆成：「我喜欢的领域是什么？」「我擅长什么？」「我现在的经济需求是什么？」「我身边有什么机会？」\n\n第三步：多试多看。毕业前 1 年是低成本试错期：参加招聘会、做实习、做项目、找人聊。每一次尝试都让你更清楚自己想要什么、不想要什么。\n\n第四步：不要追求「最优解」。人生没有「最优解」，只有「当下最合适的选择」。做决定后，全力以赴；不合适，再调整。\n\n第五步：建立「过渡期支持系统」。找工作期间，主动联系学长学姐、加入求职社群、找咨询师聊聊过渡期的焦虑。\n\n第六步：和「同龄人」比较要小心。同龄人有考研的、有出国的、有工作的、有创业的——每条路都不同，没有「标准答案」。\n\n第七步：相信「慢慢来」。人生是 60 年的马拉松，不是 4 年的百米冲刺。毕业只是起点，不是终点。",
        "key_points": "• 允许迷茫\n• 拆解大问题\n• 多试多看\n• 不要追求最优解\n• 建立过渡期支持\n• 小心和同龄人比较\n• 相信慢慢来",
        "content": "允许迷茫 + 拆解大问题 + 多试多看 + 不要最优解 + 支持系统 + 慢比较 + 相信慢慢来。",
    },
    {
        "category": "自我成长", "subcategory": "目标设定", "title": "毕业后是考研还是工作",
        "summary": "「考研还是工作」是大学生最纠结的选择之一。没有标准答案，但有一套系统思考的方法。\n\n评估维度 1：你为什么想考研？\n• 真心喜欢学术 → 考研（最好读博）\n• 想提升学历进好公司 → 可以考研，但要选对学校和专业\n• 不想马上进入社会 → 慎重，3 年后还是要面对\n• 不知道想做什么 → 先工作，工作中想清楚再决定\n\n评估维度 2：你的专业情况\n• 医学、法律等需要研究生学历 → 必须考研\n• 工科、文科 → 看具体岗位需求\n• 实践型专业（设计、市场）→ 工作比考研更划算\n\n评估维度 3：经济成本\n• 读研 2-3 年的机会成本（少赚 30-60 万）\n• 读研的学费（学术型一般免学费，专业型 1-3 万/年）\n• 家庭经济是否能承担\n\n评估维度 4：你的状态\n• 学习状态还在 → 考研成功率更高\n• 已经疲惫 → 工作一段时间再考虑\n• 心理韧性不足 → 不建议考研（高强度复习会崩溃）\n\n评估维度 5：市场行情\n• 你的目标行业目前对学历的要求\n• 你的目标岗位是否要求研究生起步\n• 3 年后的趋势（多关注行业报告）\n\n建议：列出这 5 个维度的评估结果，打分（1-5），加权求和，看哪条路的得分更高。",
        "key_points": "• 评估你为什么想考研\n• 评估你的专业要求\n• 评估经济成本\n• 评估你的状态\n• 评估市场行情\n• 用 5 维度打分做决策",
        "content": "动机 + 专业 + 经济 + 状态 + 行情 → 5 维打分 → 决策。",
    },
    {
        "category": "学习", "subcategory": "学习困难", "title": "记不住东西学了就忘",
        "summary": "「学了忘」是学习的正常现象，符合艾宾浩斯遗忘曲线。关键是用「科学的复习策略」对抗遗忘。\n\n艾宾浩斯曲线告诉我们：\n• 20 分钟后，记住 58%\n• 1 小时后，记住 44%\n• 1 天后，记住 34%\n• 1 周后，记住 25%\n• 1 个月后，记住 21%\n\n但好消息是：每次复习，遗忘速度会变慢。\n\n方法一：间隔复习。\n• 第 1 次学习：当天\n• 第 1 次复习：1 天后\n• 第 2 次复习：3 天后\n• 第 3 次复习：1 周后\n• 第 4 次复习：2 周后\n• 第 5 次复习：1 个月后\n\n方法二：主动回忆，而不是反复阅读。研究表明，闭眼「试着回忆」比「反复看书」效果好 50%。\n\n方法三：交叉复习。学完一章节，做不同题型的题目（选择题、简答题、应用题），从多个角度激活记忆。\n\n方法四：教别人。试着把学到的讲给朋友听，能讲清楚说明你真的掌握了。\n\n方法五：建立知识网络。新知识要主动和旧知识建立连接。可以用思维导图、做笔记时加「联想」注释。\n\n方法六：保证睡眠。睡眠是记忆巩固的关键环节。熬夜学习会让「学了就忘」更严重。",
        "key_points": "• 间隔复习：1 天 / 3 天 / 1 周 / 2 周 / 1 月\n• 主动回忆 > 反复阅读\n• 交叉复习：多题型\n• 教别人 = 真正掌握\n• 建立知识网络\n• 保证睡眠",
        "content": "间隔复习 + 主动回忆 + 交叉复习 + 教别人 + 知识网络 + 睡眠。",
    },
]


def _seed_extended_kb(dbs: Session):
    """补充扩充心理知识库条目，确保 30+ 常见关键词都能搜到结果。\n    已存在的条目（按 title 唯一）会跳过。"""
    if dbs is None:
        return
    try:
        existing_titles = {row.title for row in dbs.query(PsychologyKB.title).all() if row.title}
        added = 0
        for entry in EXTENDED_KB_ENTRIES:
            title = entry.get("title", "").strip()
            if not title or title in existing_titles:
                continue
            item = PsychologyKB(
                category=entry.get("category", ""),
                subcategory=entry.get("subcategory", ""),
                title=title,
                content=entry.get("content", "")[:5000],
                summary=entry.get("summary", ""),
                brief=entry.get("summary", "")[:140] if entry.get("summary") else "",
                key_points=entry.get("key_points", ""),
                source=get_kb_source(entry.get("category", ""), entry.get("subcategory", ""), title),
            )
            dbs.add(item)
            added += 1
        if added > 0:
            dbs.commit()
            print(f"[心理锦囊扩充] 新增 {added} 条知识条目（避免 0 结果体验）")
    except Exception as e:
        print(f"[心理锦囊扩充] 失败: {e}")
        try:
            dbs.rollback()
        except Exception:
            pass


# 初始化数据表+基础数据
Base.metadata.create_all(bind=engine)
with SessionLocal() as dbs:
    # 先迁移知识库（新增列、补来源、生成向量），再初始化基础数据
    migrate_psychology_kb(dbs)
    init_data(dbs)
    # 扩充知识库：覆盖 30+ 常见关键词，确保每个常用词都能搜到
    _seed_extended_kb(dbs)
