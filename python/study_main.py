from datetime import datetime, date, timedelta
import os, json, logging
from pathlib import Path
from typing import Optional, List

logger = logging.getLogger(__name__)

from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import Column, String, Integer, Date, DateTime, Float, Text, ForeignKey
from sqlalchemy.orm import Session, declarative_base, relationship
from pydantic import BaseModel, Field
from chinese_utils import to_simplified
from security import decrypt_text, get_cors_origins
from database import StudySessionLocal as SessionLocal, StudyEngine as engine, DATABASES

# 交叉查询其它业务库时使用统一路径（与 database.DATABASES 同源，兼容 Docker DATA_DIR）
_TREEHOLE_DB = str(DATABASES["treehole"])
_COACH_DB = str(DATABASES["coach"])

# 引入统一认证
try:
    from dengluzhuce import get_current_user, check_role, Role, CurrentUser
    AUTH_AVAILABLE = True
except Exception:
    AUTH_AVAILABLE = False
    CurrentUser = None  # type: ignore
    print("[study_main] 认证模块未导入，学业接口将不受权限保护")


def _decrypt_chat_content(enc_str: str) -> str:
    """解密 treehole.db 中 encrypt_content（兼容旧版 Base64 与新版 Fernet）。"""
    return decrypt_text(enc_str)

# ====================== DashScope AI配置 ======================
# 统一配置由 ai_config 模块提供，支持环境变量 / .env / api_key.conf 多级回退
from ai_config import (
    DASHSCOPE_API_KEY,
    QWEN_MODEL,
    is_dashscope_available,
    print_config_status,
    call_qwen_with_failover,
    RateLimitMiddleware,
)

try:
    import dashscope
    from dashscope import Generation
    if is_dashscope_available():
        dashscope.api_key = DASHSCOPE_API_KEY
        DASHSCOPE_AVAILABLE = True
        print_config_status("study_main")
    else:
        dashscope = None
        DASHSCOPE_AVAILABLE = False
        print("[study_main] 警告：DASHSCOPE_API_KEY 未配置，AI 功能将不可用")
except ImportError:
    dashscope = None
    DASHSCOPE_AVAILABLE = False
    print("[study_main] DashScope 未安装，刷新分析将使用规则模式")

# ====================== 配置区 ======================
# 使用绝对路径，避免工作目录影响数据库位置
BASE_DIR = Path(__file__).resolve().parent.parent
UPLOAD_DIR = BASE_DIR / "study_upload"
Base = declarative_base()
app = FastAPI(title="智慧学业陪伴后端")

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_cors_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-Requested-With"],
)

# AI 接口 IP 限流（独立部署时生效）
app.add_middleware(RateLimitMiddleware)

# 文件上传目录
os.makedirs(UPLOAD_DIR, exist_ok=True)

# ====================== 数据库模型 ======================
# 用户表
class StudentDB(Base):
    __tablename__ = "student"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(20), unique=True, nullable=False)
    real_name = Column(String(30))
    department = Column(String(50))

# 课程课表
class ScheduleDB(Base):
    __tablename__ = "schedule"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("student.id"))
    course_name = Column(String(50))
    week_day = Column(Integer)  #1~7 周一到周日
    start_time = Column(String(20))
    end_time = Column(String(20))
    classroom = Column(String(50))
    homework = Column(Text, nullable=True)
    exam_date = Column(Date, nullable=True)
    student = relationship("StudentDB")

# 备考计划表
class StudyPlanDB(Base):
    __tablename__ = "study_plan"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("student.id"))
    plan_title = Column(String(100))
    plan_content = Column(Text)
    end_date = Column(Date)
    create_time = Column(DateTime, default=datetime.utcnow)

# 成绩记录表
class ScoreDB(Base):
    __tablename__ = "score"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("student.id"))
    subject = Column(String(50))
    score = Column(Float)
    exam_date = Column(Date)
    file_path = Column(String(200), nullable=True) #成绩单附件路径

# 学业分析档案（优势/薄弱/压力/AI建议）
class StudyArchiveDB(Base):
    __tablename__ = "study_archive"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("student.id"))
    good_subject = Column(String(200))
    weak_subject = Column(String(200))
    stress_tag = Column(String(30)) #正常/轻度压力/高压力
    ai_suggest = Column(Text)
    create_time = Column(DateTime, default=datetime.utcnow)

# 待办事项表
class TodoDB(Base):
    __tablename__ = "todo"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("student.id"))
    title = Column(String(200), nullable=False)
    done = Column(Integer, default=0)  # 0=未完成，1=已完成
    create_time = Column(DateTime, default=datetime.utcnow)

# ====================== 请求入参模型 ======================
class StudentCreate(BaseModel):
    username: str
    real_name: str
    department: str

class ScheduleCreate(BaseModel):
    course_name: str
    week_day: int = Field(ge=1, le=7)
    start_time: str
    end_time: str
    classroom: str
    homework: Optional[str] = None
    exam_date: Optional[date] = None

class PlanCreate(BaseModel):
    plan_title: str
    plan_content: str
    end_date: date

# ====================== 数据库依赖 ======================
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def model_to_dict(model: BaseModel):
    return model.model_dump() if hasattr(model, "model_dump") else model.dict()


def _get_current_user_dep():
    if AUTH_AVAILABLE:
        return Depends(get_current_user)
    # 认证不可用时返回一个始终拒绝的虚拟依赖
    async def _deny_dep():
        raise HTTPException(503, detail="认证服务不可用，请稍后重试")
    return Depends(_deny_dep)


def _get_optional_user_dep():
    """可选认证：有合法token则返回 CurrentUser，无token返回None（不报错）。"""
    if not AUTH_AVAILABLE:
        async def _noop_dep(request=None):
            return None
        return Depends(_noop_dep)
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
            # 用户表在 qingting.db（认证库），必须用认证库会话查询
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
    return Depends(_dep)


def _verify_student_owner(
    user_id: Optional[int] = None,
    username: Optional[str] = None,
    current_user: Optional["CurrentUser"] = None,
    db: Session = None,
) -> StudentDB:
    """校验当前用户是否有权访问目标学生数据（本人或教职工）。"""
    if db is None:
        raise HTTPException(500, detail="数据库会话未传入")
    if username is not None:
        student = db.query(StudentDB).filter(StudentDB.username == username).first()
    elif user_id is not None:
        student = db.query(StudentDB).get(user_id)
    else:
        raise HTTPException(400, detail="缺少用户标识")
    if not student:
        raise HTTPException(404, detail="学生不存在")
    # 认证可用时强制校验权限
    if AUTH_AVAILABLE:
        if current_user is None:
            raise HTTPException(401, detail="请登录后访问")
        if current_user.role in (Role.COUNSELOR, Role.TEACHER):
            return student
        if student.username != current_user.username:
            raise HTTPException(403, detail="无权访问该学生数据")
    # 认证不可用时（开发/降级模式），仅允许访问
    return student

# ====================== 本地模拟逻辑（OCR、AI成绩分析、搜题答疑，无需第三方大模型） ======================
def analysis_score_data(score_list):
    """自动分析优势/薄弱学科、压力标签、生成建议"""
    sub_avg = {}
    for s in score_list:
        if s.subject not in sub_avg:
            sub_avg[s.subject] = []
        sub_avg[s.subject].append(s.score)
    good = []
    weak = []
    for sub, score_arr in sub_avg.items():
        # 过滤 None 成绩，避免 NULL 时 sum() 抛 TypeError
        valid = [x for x in score_arr if x is not None]
        if not valid:
            continue
        avg = sum(valid)/len(valid)
        if avg >= 80:
            good.append(sub)
        elif avg < 60:
            weak.append(sub)
    #压力判定
    if len(weak)>=3:
        stress = "高压力"
    elif len(weak)>=2:
        stress = "轻度压力"
    else:
        stress = "正常"
    suggest = f"优势学科：{','.join(good) if good else '无'}；薄弱学科：{','.join(weak) if weak else '无'}，建议优先补强薄弱科目，拆分每日复习任务。"
    return ",".join(good), ",".join(weak), stress, suggest

def mock_ocr(img_bytes):
    """模拟OCR图片文字识别，真实项目装pytesseract"""
    return "高数题目：求lim(x→0)(1-cosx)/x²"

def mock_qa_answer(q_text):
    """模拟AI搜题返回答案+同类题"""
    ans = "解题：等价无穷小替换，1-cosx~1/2x²，极限=1/2；同类题：等价无穷小极限计算共5道。"
    return ans

# ====================== API接口 ======================
# 1.新增学生
@app.post("/student/add", summary="添加学生账号")
def add_student(
    data: StudentCreate,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    if AUTH_AVAILABLE and (current_user is None or current_user.role not in (Role.COUNSELOR, Role.TEACHER)):
        raise HTTPException(403, detail="无权限添加学生账号")
    if db.query(StudentDB).filter(StudentDB.username == data.username).first():
        raise HTTPException(400, detail="学号已存在")
    stu = StudentDB(**model_to_dict(data))
    db.add(stu)
    db.commit()
    return {"user_id": stu.id}

# 2.课表相关
@app.post("/schedule/add/{user_id}", summary="新增单条课程")
def add_sch(
    user_id: int,
    sch: ScheduleCreate,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    _verify_student_owner(user_id=user_id, current_user=current_user, db=db)
    new_sch = ScheduleDB(user_id=user_id, **model_to_dict(sch))
    db.add(new_sch)
    db.commit()
    return {"sid": new_sch.id}

class ScheduleBatchImport(BaseModel):
    courses: List[ScheduleCreate]

@app.post("/schedule/batch_import/{user_id}", summary="批量导入课表")
def batch_import_schedule(
    user_id: int,
    data: ScheduleBatchImport,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    _verify_student_owner(user_id=user_id, current_user=current_user, db=db)
    
    # 输入校验
    if not data.courses:
        raise HTTPException(400, detail="课程列表不能为空")
    if len(data.courses) > 100:
        raise HTTPException(400, detail="单次导入课程数量不能超过100条")
    
    # 逐条校验
    errors = []
    for idx, sch in enumerate(data.courses):
        if not sch.course_name or not sch.course_name.strip():
            errors.append(f"第{idx+1}条：课程名称不能为空")
        if sch.week_day is None or sch.week_day < 1 or sch.week_day > 7:
            errors.append(f"第{idx+1}条：星期几必须在1-7之间")
        if not sch.start_time or not sch.end_time:
            errors.append(f"第{idx+1}条：开始时间和结束时间不能为空")
        if sch.start_time >= sch.end_time:
            errors.append(f"第{idx+1}条：开始时间必须早于结束时间")
    
    if errors:
        raise HTTPException(400, detail="数据校验失败：" + "；".join(errors))
    
    sids = []
    for sch in data.courses:
        new_sch = ScheduleDB(user_id=user_id, **model_to_dict(sch))
        db.add(new_sch)
        db.flush()
        sids.append(new_sch.id)
    db.commit()
    return {"imported_count": len(sids), "sids": sids}

@app.get("/schedule/today/{user_id}", summary="今日课表+作业+考试倒计时")
def get_today_sch(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    _verify_student_owner(user_id=user_id, current_user=current_user, db=db)
    try:
        week = date.today().weekday()+1
        sch_list = db.query(ScheduleDB).filter(ScheduleDB.user_id==user_id, ScheduleDB.week_day==week).order_by(ScheduleDB.start_time).all()
        res = []
        count_down = {}
        today = date.today()
        for item in sch_list:
            cd = None
            try:
                if item.exam_date and isinstance(item.exam_date, date) and item.exam_date > today:
                    cd = (item.exam_date - today).days
                    count_down[item.course_name] = cd
            except Exception:
                pass
            res.append({
                "course":item.course_name or "",
                "time":f"{item.start_time or ''}~{item.end_time or ''}",
                "classroom":item.classroom or "",
                "homework":item.homework or "",
                "countdown_day":cd
            })
        return {"today_course":res,"exam_countdown":count_down}
    except Exception as e:
        logger.exception("按学号查询课表失败")
        raise HTTPException(status_code=500, detail="查询课表失败，请稍后重试")

#3 备考计划
@app.post("/plan/add/{user_id}", summary="创建备考计划")
def add_plan(
    user_id: int,
    p: PlanCreate,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    _verify_student_owner(user_id=user_id, current_user=current_user, db=db)
    pl = StudyPlanDB(user_id=user_id, **model_to_dict(p))
    db.add(pl)
    db.commit()
    return {"plan_id": pl.id}

@app.get("/plan/list/{user_id}", summary="查看全部备考计划")
def list_plan(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    _verify_student_owner(user_id=user_id, current_user=current_user, db=db)
    plans = db.query(StudyPlanDB).filter(StudyPlanDB.user_id == user_id).all()
    return {"list": [{"id": p.id, "plan_title": p.plan_title, "plan_content": p.plan_content, "end_date": str(p.end_date), "create_time": str(p.create_time)} for p in plans]}

#4 搜题答疑（演示版，先不依赖文件上传）
@app.post("/study/ocr_qa/{user_id}", summary="搜题OCR+答疑演示")
def ocr_qa(
    user_id: int,
    question: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    _verify_student_owner(user_id=user_id, current_user=current_user, db=db)
    
    # 输入校验
    if not question or not question.strip():
        raise HTTPException(400, detail="问题内容不能为空")
    
    text = question.strip()
    if len(text) > 500:
        raise HTTPException(400, detail="问题内容不能超过500字")
    
    # 简单内容校验（排除明显无效输入）
    if len(text) < 2:
        raise HTTPException(400, detail="问题内容太短，请描述更详细")
    
    ans = mock_qa_answer(text)
    return {"ocr_text": text, "answer": ans}

#5 成绩上传+自动生成学业档案
@app.post("/score/upload/{user_id}", summary="录入单科成绩+附件上传")
def add_score(
    user_id: int,
    subject: str,
    score: float,
    exam_date: date,
    file_path: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    student = _verify_student_owner(user_id=user_id, current_user=current_user, db=db)
    sc = ScoreDB(user_id=user_id, subject=subject, score=score, exam_date=exam_date, file_path=file_path)
    db.add(sc)
    db.commit()

    #录入后自动生成学业档案（更新已有档案，而非重复新建）
    all_score = db.query(ScoreDB).filter(ScoreDB.user_id==user_id).all()
    good,weak,stress,sug = analysis_score_data(all_score)
    archive = db.query(StudyArchiveDB).filter(StudyArchiveDB.user_id==user_id).order_by(StudyArchiveDB.id.desc()).first()
    if archive:
        archive.good_subject = good
        archive.weak_subject = weak
        archive.stress_tag = stress
        archive.ai_suggest = sug
    else:
        archive = StudyArchiveDB(user_id=user_id,good_subject=good,weak_subject=weak,stress_tag=stress,ai_suggest=sug)
        db.add(archive)
    db.commit()
    return {"msg":"成绩保存成功，已自动生成学业档案"}

@app.get("/archive/get/{user_id}", summary="查看个人学业成长档案")
def get_archive(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    _verify_student_owner(user_id=user_id, current_user=current_user, db=db)
    data = db.query(StudyArchiveDB).filter(StudyArchiveDB.user_id == user_id).order_by(StudyArchiveDB.id.desc()).first()
    if not data:
        return {"msg": "暂无学业档案，请先录入成绩"}
    return {
        "good_subject": data.good_subject or "",
        "weak_subject": data.weak_subject or "",
        "stress_tag": data.stress_tag or "正常",
        "ai_suggest": data.ai_suggest or ""
    }

@app.get("/archive/by-username/{username}", summary="按学号查看学业+情绪综合档案")
def get_archive_by_username(
    username: str,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    """通过学号查询学业档案+AI对话情绪分析，生成综合成长档案"""
    student = _verify_student_owner(username=username, current_user=current_user, db=db)

    # ===== 1. 学业数据 =====
    archive = db.query(StudyArchiveDB).filter(StudyArchiveDB.user_id == student.id).order_by(StudyArchiveDB.id.desc()).first()
    if not archive:
        scores = db.query(ScoreDB).filter(ScoreDB.user_id == student.id).all()
        if scores:
            good, weak, stress, suggest = analysis_score_data(scores)
            archive = StudyArchiveDB(user_id=student.id, good_subject=good, weak_subject=weak, stress_tag=stress, ai_suggest=suggest)
            db.add(archive)
            db.commit()
            db.refresh(archive)
        else:
            archive = None

    good_subject = archive.good_subject if archive else ""
    weak_subject = archive.weak_subject if archive else ""
    stress_tag = archive.stress_tag if archive else "正常"
    ai_suggest = archive.ai_suggest if archive else "暂无成绩数据。"

    # ===== 2. AI对话情绪分析 =====
    emotion_data = {"total_messages": 0, "dominant_emotion": "暂无", "emotion_index": None, "negative_rate": "N/A"}
    try:
        import sqlite3
        treehole_path = Path(_TREEHOLE_DB)
        tc = None
        if treehole_path.exists():
            tc = sqlite3.connect(str(treehole_path), timeout=5)
            tcur = tc.cursor()
            tcur.execute("SELECT id FROM simple_user WHERE username = ?", (username,))
            th_user = tcur.fetchone()
            if th_user:
                th_uid = th_user[0]
                tcur.execute("SELECT id FROM chat_session WHERE user_id = ?", (th_uid,))
                sessions = tcur.fetchall()
                if sessions:
                    sids = [str(s[0]) for s in sessions]
                    placeholders = ",".join("?" for _ in sids)
                    tcur.execute(
                        f"SELECT emotion_tag FROM chat_record WHERE session_id IN ({placeholders}) AND role = 'user' AND emotion_tag IS NOT NULL AND emotion_tag != ''",
                        sids
                    )
                    tags = [r[0] for r in tcur.fetchall()]
                    if tags:
                        emotion_data["total_messages"] = len(tags)
                        dist = {}
                        for t in tags:
                            dist[t] = dist.get(t, 0) + 1

                        # 情绪分类统计
                        pos_set = {"开心", "满足", "兴奋", "愉悦"}
                        neg_set = {"悲伤", "焦虑", "愤怒", "恐惧", "低落"}
                        pos_count = sum(1 for t in tags if t in pos_set)
                        neg_count = sum(1 for t in tags if t in neg_set)
                        neg_rate = int(neg_count / len(tags) * 100)

                        # 主导情绪：当负面情绪≥15%且正面为0时，反映负面情绪
                        if neg_count > 0 and pos_count == 0 and neg_rate >= 15:
                            neg_dist = {t: c for t, c in dist.items() if t in neg_set}
                            emotion_data["dominant_emotion"] = max(neg_dist, key=neg_dist.get) if neg_dist else max(dist, key=dist.get)
                        else:
                            emotion_data["dominant_emotion"] = max(dist, key=dist.get)

                        # 情绪指数
                        active_total = pos_count + neg_count
                        if active_total > 0:
                            emotion_data["emotion_index"] = max(10, min(100, int((pos_count / active_total) * 60 + 20)))
                        else:
                            emotion_data["emotion_index"] = 50
                        emotion_data["negative_rate"] = f"{neg_rate}%"
    except Exception as e:
        print(f"[综合档案] treehole查询异常: {e}")
    finally:
        if 'tc' in locals() and tc is not None:
            tc.close()

    # ===== 3. 人格测评 + 考研考公规划（从 coach.db 读取）=====
    personality = ""
    personality_refs = ""
    plan_target = ""
    plan_interest = ""
    plan_goal = ""
    cc = None
    try:
        import sqlite3
        coach_path = Path(_COACH_DB)
        if coach_path.exists():
            cc = sqlite3.connect(str(coach_path), timeout=5)
            ccur = cc.cursor()
            ccur.execute("SELECT id FROM coach_user WHERE username = ?", (username,))
            cu = ccur.fetchone()
            if cu:
                coach_uid = cu[0]
                # 最新人格测评
                ccur.execute(
                    "SELECT analysis, [references] FROM personality_test WHERE user_id = ? ORDER BY id DESC LIMIT 1",
                    (coach_uid,)
                )
                pt = ccur.fetchone()
                if pt and pt[0]:
                    personality = pt[0]
                    personality_refs = pt[1] or ""
                # 规划偏好
                ccur.execute(
                    "SELECT target_type, interest, goal_school FROM user_plan_preference WHERE user_id = ? ORDER BY id DESC LIMIT 1",
                    (coach_uid,)
                )
                pref = ccur.fetchone()
                if pref:
                    plan_target = pref[0] or ""
                    plan_interest = pref[1] or ""
                    plan_goal = pref[2] or ""
    except Exception as e:
        print(f"[综合档案] coach查询异常: {e}")
    finally:
        if cc is not None:
            cc.close()

    # ===== 4. 综合摘要（学业 + 情绪 + 人格 + 规划）=====
    summary_parts = []
    if personality:
        summary_parts.append(f"人格分析：{personality[:80]}")
    if good_subject:
        summary_parts.append(f"优势学科：{good_subject}")
    if weak_subject:
        summary_parts.append(f"需关注：{weak_subject}")
    if emotion_data["total_messages"] > 0:
        emo = emotion_data["dominant_emotion"]
        ei = emotion_data["emotion_index"]
        summary_parts.append(f"AI对话情绪：以「{emo}」为主，情绪指数{ei}")
    if plan_target:
        plan_text = f"规划方向：{plan_target}"
        if plan_interest:
            plan_text += f"（{plan_interest}）"
        if plan_goal:
            plan_text += f"，目标：{plan_goal}"
        summary_parts.append(plan_text)
    if stress_tag in ("轻度压力", "高压力"):
        summary_parts.append(f"当前压力状态：{stress_tag}")
    comprehensive_summary = "；".join(summary_parts) if summary_parts else "暂无综合数据。"

    # ===== 5. 个性化AI建议（结合四个维度）=====
    advice_parts = []
    if personality and emotion_data["total_messages"] > 0:
        emo = emotion_data["dominant_emotion"]
        if emo in ("焦虑", "悲伤", "恐惧"):
            advice_parts.append(f"结合人格特点和近期情绪（{emo}），建议适当放松，保持规律作息，必要时找心理老师聊聊天。")
        elif emo == "平静":
            advice_parts.append("当前情绪状态平稳，可以集中精力推进学习计划。")
        else:
            advice_parts.append(f"近期情绪以{emo}为主，保持积极状态，合理安排学习与休息。")
    if plan_target and weak_subject:
        advice_parts.append(f"目标是{plan_target}，建议优先补强薄弱科目「{weak_subject}」，拆分每日复习任务。")
    elif plan_target and good_subject:
        advice_parts.append(f"目标{plan_target}，优势科目「{good_subject}」可以继续保持，同时注意全面发展。")
    elif plan_target:
        advice_parts.append(f"规划方向为{plan_target}，建议尽早制定备考计划，保持执行力。")
    elif weak_subject:
        advice_parts.append(f"建议优先补强薄弱科目「{weak_subject}」，拆分每日复习任务。")
    if not advice_parts:
        advice_parts.append("建议结合个人兴趣和目标，尽早明确发展方向，制定阶段性学习计划。")
    ai_advice = " ".join(advice_parts)

    return {
        "good_subject": good_subject,
        "weak_subject": weak_subject,
        "stress_tag": stress_tag,
        "ai_suggest": ai_advice,
        "emotion": emotion_data,
        "personality": personality,
        "personality_refs": personality_refs,
        "plan_target": plan_target,
        "plan_interest": plan_interest,
        "plan_goal": plan_goal,
        "comprehensive_summary": comprehensive_summary
    }

# ===== 刷新分析接口：结合近期AI聊天记录重新生成个性化分析 =====
ARCHIVE_REFRESH_PROMPT = """你是"青听"平台的AI学业顾问。请根据以下学生的多维度数据，生成一份有深度、具体可操作的个性化分析报告。

【要求】
1. 必须使用简体中文
2. 语气温暖、专业，像一个关心学生的导师，用"你"称呼学生
3. 分四段，每段用【】标记小标题：
   【近期状态总结】结合情绪数据和聊天内容，描述学生当前的学习与情绪状态（3-4句话）
   【学业建议】结合优势学科、薄弱学科和规划目标，给出3条具体可执行的学习建议（如每天做什么、怎么拆分任务）
   【情绪与人际建议】结合主导情绪和人格特点，给出2-3条调节情绪、维护人际关系的建议
   【下一步行动】给出未来1-2周最优先的2个行动项，明确具体
4. 总字数400-600字，避免空泛套话，建议要结合数据中的具体科目、目标、情绪展开

【学生数据】
{data}
"""

@app.post("/archive/refresh/{username}", summary="重新分析成长档案（结合近期AI聊天记录）")
def refresh_archive(
    username: str,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    """结合近期AI聊天情绪、学业数据、人格测评、规划偏好，重新生成个性化分析"""
    student = _verify_student_owner(username=username, current_user=current_user, db=db)

    # ===== 1. 重新读取学业数据 =====
    archive = db.query(StudyArchiveDB).filter(StudyArchiveDB.user_id == student.id).order_by(StudyArchiveDB.id.desc()).first()
    scores = db.query(ScoreDB).filter(ScoreDB.user_id == student.id).all()
    if scores:
        good, weak, stress, suggest = analysis_score_data(scores)
        good_subject, weak_subject, stress_tag, ai_suggest = good, weak, stress, suggest
        if archive:
            archive.good_subject = good
            archive.weak_subject = weak
            archive.stress_tag = stress
            archive.ai_suggest = suggest
        else:
            archive = StudyArchiveDB(user_id=student.id, good_subject=good, weak_subject=weak, stress_tag=stress, ai_suggest=suggest)
            db.add(archive)
        db.commit()
    else:
        good_subject = archive.good_subject if archive else ""
        weak_subject = archive.weak_subject if archive else ""
        stress_tag = archive.stress_tag if archive else "正常"
        ai_suggest = archive.ai_suggest if archive else "暂无成绩数据"

    # ===== 2. 重新读取近期AI聊天记录（最近10条用户消息）=====
    recent_chats = []
    emotion_data = {"total_messages": 0, "dominant_emotion": "暂无", "emotion_index": None, "negative_rate": "N/A"}
    tc = None
    try:
        import sqlite3
        treehole_path = Path(_TREEHOLE_DB)
        if treehole_path.exists():
            tc = sqlite3.connect(str(treehole_path), timeout=5)
            tcur = tc.cursor()
            tcur.execute("SELECT id FROM simple_user WHERE username = ?", (username,))
            th_user = tcur.fetchone()
            if th_user:
                th_uid = th_user[0]
                tcur.execute("SELECT id FROM chat_session WHERE user_id = ?", (th_uid,))
                sessions = tcur.fetchall()
                if sessions:
                    sids = [str(s[0]) for s in sessions]
                    placeholders = ",".join("?" for _ in sids)
                    # 情绪标签统计
                    tcur.execute(
                        f"SELECT emotion_tag FROM chat_record WHERE session_id IN ({placeholders}) AND role = 'user' AND emotion_tag IS NOT NULL AND emotion_tag != ''",
                        sids
                    )
                    tags = [r[0] for r in tcur.fetchall()]
                    if tags:
                        emotion_data["total_messages"] = len(tags)
                        dist = {}
                        for t in tags:
                            dist[t] = dist.get(t, 0) + 1
                        pos_set = {"开心", "满足", "兴奋", "愉悦"}
                        neg_set = {"悲伤", "焦虑", "愤怒", "恐惧", "低落"}
                        pos_count = sum(1 for t in tags if t in pos_set)
                        neg_count = sum(1 for t in tags if t in neg_set)
                        neg_rate = int(neg_count / len(tags) * 100)
                        if neg_count > 0 and pos_count == 0 and neg_rate >= 15:
                            neg_dist = {t: c for t, c in dist.items() if t in neg_set}
                            emotion_data["dominant_emotion"] = max(neg_dist, key=neg_dist.get) if neg_dist else max(dist, key=dist.get)
                        else:
                            emotion_data["dominant_emotion"] = max(dist, key=dist.get)
                        active_total = pos_count + neg_count
                        if active_total > 0:
                            emotion_data["emotion_index"] = max(10, min(100, int((pos_count / active_total) * 60 + 20)))
                        else:
                            emotion_data["emotion_index"] = 50
                        emotion_data["negative_rate"] = f"{neg_rate}%"

                    # 近期聊天内容（取最近10条用户消息用于AI分析）
                    tcur.execute(
                        f"SELECT encrypt_content FROM chat_record WHERE session_id IN ({placeholders}) AND role = 'user' AND encrypt_content IS NOT NULL ORDER BY id DESC LIMIT 10",
                        sids
                    )
                    recent_chats = [_decrypt_chat_content(r[0]) for r in tcur.fetchall() if r[0]]
    except Exception as e:
        print(f"[刷新档案] treehole查询异常: {e}")
    finally:
        if tc is not None:
            tc.close()

    # ===== 3. 读取人格测评 + 规划偏好 =====
    personality = ""
    personality_refs = ""
    plan_target = plan_interest = plan_goal = ""
    cc = None
    try:
        import sqlite3
        coach_path = Path(_COACH_DB)
        if coach_path.exists():
            cc = sqlite3.connect(str(coach_path), timeout=5)
            ccur = cc.cursor()
            ccur.execute("SELECT id FROM coach_user WHERE username = ?", (username,))
            cu = ccur.fetchone()
            if cu:
                coach_uid = cu[0]
                ccur.execute("SELECT analysis, references FROM personality_test WHERE user_id = ? ORDER BY id DESC LIMIT 1", (coach_uid,))
                pt = ccur.fetchone()
                if pt and pt[0]:
                    personality = pt[0]
                    personality_refs = pt[1] or ""
                ccur.execute("SELECT target_type, interest, goal_school FROM user_plan_preference WHERE user_id = ? ORDER BY id DESC LIMIT 1", (coach_uid,))
                pref = ccur.fetchone()
                if pref:
                    plan_target = pref[0] or ""
                    plan_interest = pref[1] or ""
                    plan_goal = pref[2] or ""
    except Exception as e:
        print(f"[刷新档案] coach查询异常: {e}")
    finally:
        if cc is not None:
            cc.close()

    # ===== 4. AI智能分析（调用DashScope生成深度分析）=====
    ai_analysis = ""
    if DASHSCOPE_AVAILABLE:
        try:
            data_summary = f"学生：{username}\n"
            if good_subject:
                data_summary += f"优势学科：{good_subject}\n"
            if weak_subject:
                data_summary += f"薄弱学科：{weak_subject}\n"
            data_summary += f"压力状态：{stress_tag}\n"
            if emotion_data["total_messages"] > 0:
                data_summary += f"主导情绪：{emotion_data['dominant_emotion']}，情绪指数：{emotion_data['emotion_index']}\n"
            if personality:
                data_summary += f"人格分析：{personality[:100]}\n"
            if plan_target:
                data_summary += f"规划方向：{plan_target}"
                if plan_goal:
                    data_summary += f"，目标：{plan_goal}"
                data_summary += "\n"
            if recent_chats:
                data_summary += f"近期聊天内容（最近10条）：\n" + "\n".join([f"- {c[:60]}" for c in recent_chats])

            prompt = ARCHIVE_REFRESH_PROMPT.format(data=data_summary)
            response = call_qwen_with_failover(
                model=QWEN_MODEL,
                messages=[
                    {"role": "system", "content": "你是青听平台的AI学业顾问，必须使用简体中文回复。"},
                    {"role": "user", "content": prompt}
                ],
                result_format="message",
                max_tokens=400,
                temperature=0.7,
                timeout=15
            )
            if response.status_code == 200:
                ai_analysis = to_simplified(response.output.choices[0].message.content.strip())
                print(f"[刷新档案] AI分析生成成功: {ai_analysis[:50]}...")
        except Exception as e:
            print(f"[刷新档案] AI分析异常: {e}")

    # ===== 5. 规则模式备选分析 =====
    if not ai_analysis:
        parts = []
        if recent_chats:
            parts.append(f"近期你聊了{len(recent_chats)}条消息，")
        if emotion_data["total_messages"] > 0:
            parts.append(f"情绪以「{emotion_data['dominant_emotion']}」为主。")
        if weak_subject:
            parts.append(f"建议重点关注「{weak_subject}」，每天拆分30分钟专项练习。")
        if plan_target:
            parts.append(f"你的{plan_target}目标很明确，继续保持节奏。")
        if not parts:
            parts.append("暂无足够数据生成深度分析，建议多使用AI聊天和录入成绩。")
        ai_analysis = " ".join(parts)

    # ===== 6. 更新档案的ai_suggest字段 =====
    if archive:
        archive.ai_suggest = ai_analysis
        db.commit()

    # ===== 7. 综合摘要 =====
    summary_parts = []
    if personality:
        summary_parts.append(f"人格分析：{personality[:80]}")
    if good_subject:
        summary_parts.append(f"优势学科：{good_subject}")
    if weak_subject:
        summary_parts.append(f"需关注：{weak_subject}")
    if emotion_data["total_messages"] > 0:
        summary_parts.append(f"AI对话情绪：以「{emotion_data['dominant_emotion']}」为主，情绪指数{emotion_data['emotion_index']}")
    if plan_target:
        plan_text = f"规划方向：{plan_target}"
        if plan_interest:
            plan_text += f"（{plan_interest}）"
        if plan_goal:
            plan_text += f"，目标：{plan_goal}"
        summary_parts.append(plan_text)
    if stress_tag in ("轻度压力", "高压力"):
        summary_parts.append(f"当前压力状态：{stress_tag}")
    comprehensive_summary = "；".join(summary_parts) if summary_parts else "暂无综合数据。"

    return {
        "good_subject": good_subject,
        "weak_subject": weak_subject,
        "stress_tag": stress_tag,
        "ai_suggest": ai_analysis,
        "emotion": emotion_data,
        "personality": personality,
        "personality_refs": personality_refs,
        "plan_target": plan_target,
        "plan_interest": plan_interest,
        "plan_goal": plan_goal,
        "comprehensive_summary": comprehensive_summary,
        "refreshed": True,
        "recent_chat_count": len(recent_chats)
    }

#6 辅导员接口：异常学业学生统计
@app.get("/teacher/abnormal_student", summary="辅导员查询高压力学生列表")
def get_abnormal(
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    if AUTH_AVAILABLE and (current_user is None or current_user.role not in (Role.COUNSELOR, Role.TEACHER)):
        raise HTTPException(403, detail="无权限查看异常学生列表")

    # 仅统计辅导员管辖班级的学生，防全量泄露；无管辖班级则返回空
    managed_usernames = set()
    from database import QingtingSessionLocal as _AuthSessionLocal
    from dengluzhuce import UserDB as _AuthUser, ClassMemberDB, ClassGroupDB
    with _AuthSessionLocal() as auth_db:
        counselor = auth_db.query(_AuthUser).filter(_AuthUser.username == current_user.username).first()
        if counselor:
            classes = auth_db.query(ClassGroupDB).filter(ClassGroupDB.counselor_id == counselor.id).all()
            class_ids = [c.id for c in classes]
            if class_ids:
                members = auth_db.query(ClassMemberDB).filter(ClassMemberDB.class_id.in_(class_ids)).all()
                sids = [m.student_id for m in members]
                if sids:
                    for u in auth_db.query(_AuthUser).filter(_AuthUser.id.in_(sids)).all():
                        managed_usernames.add(u.username)
    if not managed_usernames:
        return {"abnormal_list": []}

    res = db.query(StudyArchiveDB).filter(StudyArchiveDB.stress_tag.in_(["轻度压力","高压力"])).all()
    out = []
    for item in res:
        stu = db.query(StudentDB).get(item.user_id)
        if not stu:
            continue
        if stu.username not in managed_usernames:
            continue
        out.append({
            "name":stu.real_name,
            "username":stu.username,
            "stress":item.stress_tag,
            "weak_subject":item.weak_subject
        })
    return {"abnormal_list":out}

#7 待办事项 CRUD
class TodoCreate(BaseModel):
    title: str

class TodoUpdate(BaseModel):
    title: Optional[str] = None
    done: Optional[bool] = None

@app.get("/todo/list/{user_id}", summary="获取待办事项列表")
def list_todos(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    _verify_student_owner(user_id=user_id, current_user=current_user, db=db)
    todos = db.query(TodoDB).filter(TodoDB.user_id == user_id).order_by(TodoDB.id.desc()).all()
    return {"todos": [{"id": t.id, "title": t.title, "done": bool(t.done)} for t in todos]}

@app.post("/todo/add/{user_id}", summary="添加待办事项")
def add_todo(
    user_id: int,
    data: TodoCreate,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    _verify_student_owner(user_id=user_id, current_user=current_user, db=db)
    t = TodoDB(user_id=user_id, title=data.title, done=0)
    db.add(t)
    db.commit()
    return {"todo_id": t.id}

@app.put("/todo/update/{todo_id}", summary="更新待办事项")
def update_todo(
    todo_id: int,
    data: TodoUpdate,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    t = db.query(TodoDB).get(todo_id)
    if not t:
        raise HTTPException(404, detail="待办事项不存在")
    _verify_student_owner(user_id=t.user_id, current_user=current_user, db=db)
    if data.title is not None:
        t.title = data.title
    if data.done is not None:
        t.done = 1 if data.done else 0
    db.commit()
    return {"msg": "更新成功"}

@app.delete("/todo/delete/{todo_id}", summary="删除待办事项")
def delete_todo(
    todo_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    t = db.query(TodoDB).get(todo_id)
    if not t:
        raise HTTPException(404, detail="待办事项不存在")
    _verify_student_owner(user_id=t.user_id, current_user=current_user, db=db)
    db.delete(t)
    db.commit()
    return {"msg": "删除成功"}

# ============ 按学号（username）查询课表 ============
@app.get("/schedule/today-by-username/{username}", summary="按学号查询今日课表")
def get_today_sch_by_username(
    username: str,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    """通过学号（username）查询今日课表，前端登录后可直接调用"""
    try:
        student = _verify_student_owner(username=username, current_user=current_user, db=db)
        return _query_today_schedule(student.id, db)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("按学号查询课表失败")
        raise HTTPException(status_code=500, detail="查询课表失败，请稍后重试")


def _query_today_schedule(user_id: int, db: Session):
    """查询指定学生今日课表的内部函数"""
    week = date.today().weekday() + 1
    sch_list = db.query(ScheduleDB).filter(
        ScheduleDB.user_id == user_id,
        ScheduleDB.week_day == week
    ).order_by(ScheduleDB.start_time).all()
    res = []
    count_down = {}
    today = date.today()
    for item in sch_list:
        cd = None
        try:
            if item.exam_date and isinstance(item.exam_date, date) and item.exam_date > today:
                cd = (item.exam_date - today).days
                count_down[item.course_name] = cd
        except Exception:
            pass
        res.append({
            "course": item.course_name or "",
            "time": f"{item.start_time or ''}~{item.end_time or ''}",
            "classroom": item.classroom or "",
            "homework": item.homework or "",
            "countdown_day": cd
        })
    return {"today_course": res, "exam_countdown": count_down}


# ============ 按学号查询成绩 ============
@app.get("/score/list/{username}", summary="按学号查询成绩")
def get_scores(
    username: str,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    """通过学号查询该学生的所有考试成绩"""
    student = _verify_student_owner(username=username, current_user=current_user, db=db)
    scores = db.query(ScoreDB).filter(ScoreDB.user_id == student.id).order_by(ScoreDB.exam_date.desc()).all()
    return {"scores": [{
        "id": s.id,
        "subject": s.subject,
        "score": s.score,
        "exam_date": s.exam_date.isoformat() if s.exam_date else ""
    } for s in scores]}


# ============ 数据导出接口 ============
@app.get("/study/export/transcript/{username}", summary="导出学生成绩单（文本报告）")
def export_transcript(
    username: str,
    db: Session = Depends(get_db),
    current_user: Optional[CurrentUser] = _get_optional_user_dep(),
):
    """导出学生的成绩记录，返回格式化的文本报告"""
    student = _verify_student_owner(username=username, current_user=current_user, db=db)

    # 查询所有成绩
    scores = db.query(ScoreDB).filter(
        ScoreDB.user_id == student.id
    ).order_by(ScoreDB.exam_date.desc()).all()

    if not scores:
        raise HTTPException(404, detail="该学生暂无成绩记录")

    # 构建文本报告
    lines = []
    lines.append("=" * 60)
    lines.append("学 生 成 绩 单")
    lines.append("=" * 60)
    lines.append("")
    lines.append(f"姓名：{student.real_name or '未填写'}")
    lines.append(f"学号：{student.username}")
    lines.append(f"学院：{student.department or '未填写'}")
    lines.append(f"导出时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}")
    lines.append("")
    lines.append("-" * 60)
    lines.append("课程成绩明细")
    lines.append("-" * 60)
    lines.append(f"{'科目':<20} {'分数':<10} {'考试日期':<15}")
    lines.append("-" * 60)

    total_score = 0.0
    count = 0
    for s in scores:
        subject = s.subject or "未知科目"
        score_str = f"{s.score:.1f}" if s.score is not None else "缺考"
        exam_date_str = s.exam_date.strftime('%Y-%m-%d') if s.exam_date else "未知"
        lines.append(f"{subject:<20} {score_str:<10} {exam_date_str:<15}")
        if s.score is not None:
            total_score += s.score
            count += 1

    lines.append("-" * 60)

    # 统计信息
    if count > 0:
        avg_score = total_score / count
        lines.append("")
        lines.append("统计信息")
        lines.append("-" * 60)
        lines.append(f"考试科目数：{count}")
        lines.append(f"平均分：{avg_score:.1f}")
        lines.append(f"最高分：{max(s.score for s in scores if s.score is not None):.1f}")
        lines.append(f"最低分：{min(s.score for s in scores if s.score is not None):.1f}")

    lines.append("")
    lines.append("=" * 60)
    lines.append("注：此成绩单由系统自动生成，仅供参考")
    lines.append("=" * 60)

    report_text = "\n".join(lines)
    return {"transcript": report_text, "format": "text"}


# ============ 初始化虚拟数据 ============
def init_data(db: Session):
    """初始化10名真实学生（与登录系统一致）的课程表和期中考试成绩"""
    # 检查是否已有课程数据
    existing_courses = db.query(ScheduleDB).count()
    if existing_courses > 0:
        existing_students = db.query(StudentDB).count()
        print(f"[study_main] 数据库已有 {existing_students} 名学生 + {existing_courses} 门课程，跳过初始化")
        return

    # ===== 创建10名学生（与 dengluzhuce.py PRESET_STUDENTS 一致）=====
    students_data = [
        # (学号, 姓名, 学院, 专业)
        ("20240101", "张伟",   "计算机学院", "软件工程"),
        ("20240102", "李娜",   "计算机学院", "人工智能"),
        ("20240103", "王强",   "计算机学院", "数据科学"),
        ("20240104", "刘芳",   "计算机学院", "网络安全"),
        ("20240105", "陈明",   "计算机学院", "物联网工程"),
        ("20240106", "杨洋",   "计算机学院", "数字媒体技术"),
        ("20240107", "赵静",   "数学学院",   "应用数学"),
        ("20240108", "黄磊",   "数学学院",   "统计学"),
        ("20240109", "周婷",   "外语学院",   "英语"),
        ("20240110", "吴昊",   "外语学院",   "日语"),
    ]
    students = []
    for data in students_data:
        stu = StudentDB(username=data[0], real_name=data[1], department=data[2])
        db.add(stu)
        db.flush()
        students.append(stu)

    # ===== 计算机学院课表（6人共享，user_id 1~6）=====
    computer_courses = [
        ScheduleDB(user_id=students[0].id, course_name="高等数学", week_day=1, start_time="08:00", end_time="09:40", classroom="A101", homework="P32 习题1-5", exam_date=date(2026, 7, 10)),
        ScheduleDB(user_id=students[0].id, course_name="大学英语", week_day=1, start_time="10:00", end_time="11:40", classroom="B203", homework="Unit 4 Reading", exam_date=date(2026, 7, 15)),
        ScheduleDB(user_id=students[0].id, course_name="C程序设计", week_day=1, start_time="14:00", end_time="15:40", classroom="C201", homework="指针练习题", exam_date=date(2026, 7, 18)),
        ScheduleDB(user_id=students[0].id, course_name="数据结构", week_day=2, start_time="08:00", end_time="09:40", classroom="C305", homework="实现链表反转", exam_date=date(2026, 7, 12)),
        ScheduleDB(user_id=students[0].id, course_name="离散数学", week_day=2, start_time="10:00", end_time="11:40", classroom="A203", homework="命题逻辑习题"),
        ScheduleDB(user_id=students[0].id, course_name="大学物理", week_day=2, start_time="14:00", end_time="15:40", classroom="B301", homework="力学实验报告", exam_date=date(2026, 7, 14)),
        ScheduleDB(user_id=students[0].id, course_name="线性代数", week_day=3, start_time="08:00", end_time="09:40", classroom="A102", homework="P45 习题3-2", exam_date=date(2026, 7, 8)),
        ScheduleDB(user_id=students[0].id, course_name="体育（篮球）", week_day=3, start_time="10:00", end_time="11:40", classroom="体育馆", homework="跑步打卡3次"),
        ScheduleDB(user_id=students[0].id, course_name="计算机网络", week_day=3, start_time="14:00", end_time="15:40", classroom="C301", homework="Wireshark抓包实验报告", exam_date=date(2026, 7, 20)),
        ScheduleDB(user_id=students[0].id, course_name="操作系统", week_day=4, start_time="08:00", end_time="09:40", classroom="C302", homework="进程调度算法实现", exam_date=date(2026, 7, 22)),
        ScheduleDB(user_id=students[0].id, course_name="数据库原理", week_day=4, start_time="10:00", end_time="11:40", classroom="C303", homework="SQL查询练习"),
        ScheduleDB(user_id=students[0].id, course_name="马克思主义基本原理", week_day=4, start_time="14:00", end_time="15:40", classroom="D401", homework="课后思考题第3题"),
        ScheduleDB(user_id=students[0].id, course_name="形势与政策", week_day=5, start_time="08:00", end_time="09:40", classroom="D501", homework="时事评论500字"),
        ScheduleDB(user_id=students[0].id, course_name="软件工程", week_day=5, start_time="10:00", end_time="11:40", classroom="C304", homework="需求分析文档"),
    ]
    # 计算机学生单独的专业课差异
    computer_special = {
        1: [],  # 张伟-软件工程：用默认
        2: [ScheduleDB(user_id=students[1].id, course_name="机器学习", week_day=5, start_time="14:00", end_time="15:40", classroom="C305", homework="KNN算法实现", exam_date=date(2026, 7, 21))],  # 李娜-人工智能
        3: [ScheduleDB(user_id=students[2].id, course_name="大数据技术", week_day=5, start_time="14:00", end_time="15:40", classroom="C306", homework="Hadoop安装部署", exam_date=date(2026, 7, 21))],  # 王强-数据科学
        4: [ScheduleDB(user_id=students[3].id, course_name="网络攻防", week_day=5, start_time="14:00", end_time="15:40", classroom="C307", homework="渗透测试实验", exam_date=date(2026, 7, 21))],  # 刘芳-网络安全
        5: [ScheduleDB(user_id=students[4].id, course_name="嵌入式系统", week_day=5, start_time="14:00", end_time="15:40", classroom="C308", homework="传感器数据采集", exam_date=date(2026, 7, 21))],  # 陈明-物联网
        6: [ScheduleDB(user_id=students[5].id, course_name="计算机图形学", week_day=5, start_time="14:00", end_time="15:40", classroom="C309", homework="3D建模练习", exam_date=date(2026, 7, 21))],  # 杨洋-数媒
    }

    # ===== 数学学院课表（2人，user_id 7~8）=====
    math_courses = [
        ScheduleDB(user_id=students[6].id, course_name="数学分析", week_day=1, start_time="08:00", end_time="09:40", classroom="M101", homework="P45 习题3-1", exam_date=date(2026, 7, 10)),
        ScheduleDB(user_id=students[6].id, course_name="高等代数", week_day=1, start_time="10:00", end_time="11:40", classroom="M102", homework="矩阵对角化", exam_date=date(2026, 7, 15)),
        ScheduleDB(user_id=students[6].id, course_name="大学英语", week_day=1, start_time="14:00", end_time="15:40", classroom="B205", homework="Unit 6 翻译练习"),
        ScheduleDB(user_id=students[6].id, course_name="解析几何", week_day=2, start_time="08:00", end_time="09:40", classroom="M103", homework="空间曲线方程", exam_date=date(2026, 7, 12)),
        ScheduleDB(user_id=students[6].id, course_name="概率论", week_day=2, start_time="10:00", end_time="11:40", classroom="M104", homework="全概率公式练习", exam_date=date(2026, 7, 16)),
        ScheduleDB(user_id=students[6].id, course_name="大学物理", week_day=2, start_time="14:00", end_time="15:40", classroom="B302", homework="电磁学实验报告"),
        ScheduleDB(user_id=students[6].id, course_name="常微分方程", week_day=3, start_time="08:00", end_time="09:40", classroom="M105", homework="一阶方程求解", exam_date=date(2026, 7, 18)),
        ScheduleDB(user_id=students[6].id, course_name="体育（乒乓球）", week_day=3, start_time="10:00", end_time="11:40", classroom="体育馆", homework="发球练习"),
        ScheduleDB(user_id=students[6].id, course_name="C程序设计", week_day=3, start_time="14:00", end_time="15:40", classroom="C202", homework="循环结构练习"),
        ScheduleDB(user_id=students[6].id, course_name="数理统计", week_day=4, start_time="08:00", end_time="09:40", classroom="M106", homework="参数估计习题"),
        ScheduleDB(user_id=students[6].id, course_name="马克思主义基本原理", week_day=4, start_time="10:00", end_time="11:40", classroom="D402", homework="哲学思考题"),
        ScheduleDB(user_id=students[6].id, course_name="数据结构", week_day=4, start_time="14:00", end_time="15:40", classroom="C305", homework="二叉树遍历"),
        ScheduleDB(user_id=students[6].id, course_name="大学生心理健康", week_day=5, start_time="08:00", end_time="09:40", classroom="D302", homework="压力管理日志"),
        ScheduleDB(user_id=students[6].id, course_name="形势与政策", week_day=5, start_time="10:00", end_time="11:40", classroom="D502", homework="科技强国主题报告"),
    ]

    # ===== 外语学院课表（2人，user_id 9~10）=====
    language_courses = [
        ScheduleDB(user_id=students[8].id, course_name="综合英语", week_day=1, start_time="08:00", end_time="09:40", classroom="F101", homework="Essay Draft", exam_date=date(2026, 7, 13)),
        ScheduleDB(user_id=students[8].id, course_name="英语听力", week_day=1, start_time="10:00", end_time="11:40", classroom="语音室F01", homework="BBC新闻听写"),
        ScheduleDB(user_id=students[8].id, course_name="英美文学", week_day=1, start_time="14:00", end_time="15:40", classroom="F102", homework="Reading Report", exam_date=date(2026, 7, 18)),
        ScheduleDB(user_id=students[8].id, course_name="英语写作", week_day=2, start_time="08:00", end_time="09:40", classroom="F103", homework="Argumentative Essay"),
        ScheduleDB(user_id=students[8].id, course_name="翻译理论与实践", week_day=2, start_time="10:00", end_time="11:40", classroom="F103", homework="中译英练习"),
        ScheduleDB(user_id=students[8].id, course_name="第二外语", week_day=2, start_time="14:00", end_time="15:40", classroom="F201", homework="单词默写", exam_date=date(2026, 7, 16)),
        ScheduleDB(user_id=students[8].id, course_name="跨文化交际", week_day=3, start_time="08:00", end_time="09:40", classroom="F202", homework="文化对比PPT"),
        ScheduleDB(user_id=students[8].id, course_name="英语口语", week_day=3, start_time="10:00", end_time="11:40", classroom="F104", homework="主题演讲准备"),
        ScheduleDB(user_id=students[8].id, course_name="体育（羽毛球）", week_day=3, start_time="14:00", end_time="15:40", classroom="体育馆", homework="颠球练习"),
        ScheduleDB(user_id=students[8].id, course_name="语言学导论", week_day=4, start_time="08:00", end_time="09:40", classroom="F105", homework="音标分析作业", exam_date=date(2026, 7, 21)),
        ScheduleDB(user_id=students[8].id, course_name="大学语文", week_day=4, start_time="10:00", end_time="11:40", classroom="D201", homework="古诗词赏析"),
        ScheduleDB(user_id=students[8].id, course_name="马克思主义基本原理", week_day=4, start_time="14:00", end_time="15:40", classroom="D401", homework="读书笔记"),
        ScheduleDB(user_id=students[8].id, course_name="大学生心理健康", week_day=5, start_time="08:00", end_time="09:40", classroom="D301", homework="情绪管理日志"),
        ScheduleDB(user_id=students[8].id, course_name="形势与政策", week_day=5, start_time="10:00", end_time="11:40", classroom="D501", homework="国际形势报告"),
    ]

    # ===== 批量写入课程数据 =====
    # 计算机学院：基础课14门给每人，再加1门专业课
    all_schedules = []
    for idx in range(6):
        stu_id = students[idx].id
        # 复制基础课模板，修改 user_id
        for c in computer_courses:
            new_c = ScheduleDB(
                user_id=stu_id, course_name=c.course_name, week_day=c.week_day,
                start_time=c.start_time, end_time=c.end_time, classroom=c.classroom,
                homework=c.homework, exam_date=c.exam_date
            )
            all_schedules.append(new_c)
        # 加专业课
        for sp in computer_special.get(idx + 1, []):
            sp.user_id = stu_id
            all_schedules.append(sp)

    # 数学学院
    for idx in range(6, 8):
        stu_id = students[idx].id
        for c in math_courses:
            new_c = ScheduleDB(
                user_id=stu_id, course_name=c.course_name, week_day=c.week_day,
                start_time=c.start_time, end_time=c.end_time, classroom=c.classroom,
                homework=c.homework, exam_date=c.exam_date
            )
            all_schedules.append(new_c)

    # 外语学院
    for idx in range(8, 10):
        stu_id = students[idx].id
        for c in language_courses:
            new_c = ScheduleDB(
                user_id=stu_id, course_name=c.course_name, week_day=c.week_day,
                start_time=c.start_time, end_time=c.end_time, classroom=c.classroom,
                homework=c.homework, exam_date=c.exam_date
            )
            all_schedules.append(new_c)

    db.add_all(all_schedules)
    db.flush()

    # ===== 期中考试成绩数据 =====
    from datetime import datetime
    midterm_date = date(2026, 5, 20)  # 期中考试日期

    # 计算机学院成绩（6人）
    computer_scores_data = [
        # (学生索引, 科目, 分数)
        (0, "高等数学", 85), (0, "大学英语", 78), (0, "C程序设计", 92), (0, "数据结构", 88), (0, "线性代数", 76),
        (1, "高等数学", 90), (1, "大学英语", 82), (1, "C程序设计", 95), (1, "机器学习", 91), (1, "线性代数", 80),
        (2, "高等数学", 72), (2, "大学英语", 85), (2, "C程序设计", 78), (2, "数据结构", 82), (2, "大数据技术", 88),
        (3, "高等数学", 88), (3, "大学英语", 90), (3, "C程序设计", 84), (3, "数据结构", 86), (3, "网络攻防", 93),
        (4, "高等数学", 78), (4, "大学英语", 76), (4, "C程序设计", 82), (4, "数据结构", 80), (4, "嵌入式系统", 85),
        (5, "高等数学", 82), (5, "大学英语", 88), (5, "C程序设计", 76), (5, "数据结构", 84), (5, "计算机图形学", 90),
    ]
    for (idx, subject, score) in computer_scores_data:
        db.add(ScoreDB(user_id=students[idx].id, subject=subject, score=score, exam_date=midterm_date))

    # 数学学院成绩（2人）
    math_scores_data = [
        (6, "数学分析", 91), (6, "高等代数", 88), (6, "解析几何", 85), (6, "概率论", 92), (6, "大学英语", 80),
        (7, "数学分析", 78), (7, "高等代数", 82), (7, "数理统计", 88), (7, "概率论", 85), (7, "大学英语", 76),
    ]
    for (idx, subject, score) in math_scores_data:
        db.add(ScoreDB(user_id=students[idx].id, subject=subject, score=score, exam_date=midterm_date))

    # 外语学院成绩（2人）
    language_scores_data = [
        (8, "综合英语", 92), (8, "英语听力", 88), (8, "英美文学", 85), (8, "英语写作", 90), (8, "翻译理论与实践", 86),
        (9, "综合英语", 80), (9, "英语听力", 82), (9, "语言学导论", 78), (9, "第二外语", 90), (9, "大学语文", 85),
    ]
    for (idx, subject, score) in language_scores_data:
        db.add(ScoreDB(user_id=students[idx].id, subject=subject, score=score, exam_date=midterm_date))

    # ===== 待办事项 =====
    todos = [
        # 计算机学院
        TodoDB(user_id=students[0].id, title="完成高数作业 P32", done=False),
        TodoDB(user_id=students[0].id, title="准备数据结构期末复习", done=False),
        TodoDB(user_id=students[1].id, title="机器学习KNN实验报告", done=False),
        TodoDB(user_id=students[1].id, title="英语听力练习 Unit 6", done=False),
        TodoDB(user_id=students[2].id, title="大数据技术Hadoop实验", done=False),
        TodoDB(user_id=students[3].id, title="网络攻防渗透测试报告", done=False),
        TodoDB(user_id=students[4].id, title="嵌入式系统传感器实验", done=False),
        TodoDB(user_id=students[5].id, title="计算机图形学3D建模作业", done=False),
        # 数学学院
        TodoDB(user_id=students[6].id, title="数学分析习题课作业", done=False),
        TodoDB(user_id=students[6].id, title="概率论复习题", done=False),
        TodoDB(user_id=students[7].id, title="数理统计实验报告", done=False),
        TodoDB(user_id=students[7].id, title="高等代数矩阵练习", done=True),
        # 外语学院
        TodoDB(user_id=students[8].id, title="英美文学 Reading Report", done=False),
        TodoDB(user_id=students[8].id, title="英语口语主题演讲稿", done=False),
        TodoDB(user_id=students[9].id, title="第二外语单词复习", done=False),
        TodoDB(user_id=students[9].id, title="语言学导论论文提纲", done=True),
    ]
    db.add_all(todos)
    db.commit()

    total_schedules = len(all_schedules)
    total_scores = len(computer_scores_data) + len(math_scores_data) + len(language_scores_data)
    print(f"[study_main] 初始化完成：{len(students)}名学生 + {total_schedules}门课程 + {total_scores}条成绩 + {len(todos)}条待办")

#建表
Base.metadata.create_all(bind=engine)
with SessionLocal() as dbs:
    init_data(dbs)
