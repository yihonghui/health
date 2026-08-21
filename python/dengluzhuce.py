"""
用户管理模块 - 三角色权限系统
实现要点：
1. 学生使用学号自主注册
2. 教职工由后台统一录入
3. RBAC权限控制（学生/辅导员/心理老师）
4. 成长档案ID自动绑定
"""

# ======================
# 1. 配置与依赖
# ======================
from datetime import datetime, timedelta
from enum import Enum
from typing import Optional, List, Dict, Any
import json
import os
import threading
from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from pydantic import BaseModel, Field, validator
from sqlalchemy import Column, String, Integer, DateTime, Enum as SQLEnum, ForeignKey, Text
from sqlalchemy.orm import declarative_base, Session

from security import hash_password, verify_password, get_cors_origins
from database import QingtingSessionLocal as SessionLocal, QingtingEngine as engine, DATABASES

# 交叉查询其它业务库时使用统一路径（与 database.DATABASES 同源，兼容 Docker DATA_DIR）
_TREEHOLE_DB = str(DATABASES["treehole"])
_COACH_DB = str(DATABASES["coach"])

# 配置
SECRET_KEY = os.getenv("SECRET_KEY")
if not SECRET_KEY:
    raise RuntimeError(
        "环境变量 SECRET_KEY 未设置！请生成随机 256 位密钥并设置到环境变量。"
    )
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 720  # 12小时，避免演示时频繁过期

# 数据库配置 (SQLite示例，生产环境用MySQL)
Base = declarative_base()

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="login")

app = FastAPI(title="青听 - 用户管理系统")

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_cors_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-Requested-With"],
)

# ======================
# 2. 数据模型
# ======================
class Role(str, Enum):
    STUDENT = "student"     # 学生
    COUNSELOR = "counselor" # 辅导员
    TEACHER = "teacher"     # 心理老师

class UserDB(Base):
    """数据库存储模型"""
    __tablename__ = "users"
    
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(20), unique=True, nullable=False)  # 学号/工号
    hashed_password = Column(String(60), nullable=False)
    role = Column(SQLEnum(Role), default=Role.STUDENT)
    
    # 档案信息
    real_name = Column(String(50))
    department = Column(String(100))
    major = Column(String(100))
    enrollment_date = Column(DateTime)  # 入学时间
    growth_profile_id = Column(String(50), unique=True)  # 成长档案ID

# ---- 辅导员-学生关联模型 ----
class ClassGroupDB(Base):
    __tablename__ = "class_group"
    id = Column(Integer, primary_key=True)
    name = Column(String(50), nullable=False)
    counselor_id = Column(Integer, ForeignKey("users.id"))
    create_time = Column(DateTime, default=datetime.utcnow)

class ClassMemberDB(Base):
    __tablename__ = "class_member"
    id = Column(Integer, primary_key=True)
    class_id = Column(Integer, ForeignKey("class_group.id"))
    student_id = Column(Integer, ForeignKey("users.id"))

class ConversationRecordDB(Base):
    __tablename__ = "conversation_record"
    id = Column(Integer, primary_key=True)
    student_id = Column(Integer, ForeignKey("users.id"))
    counselor_id = Column(Integer, ForeignKey("users.id"))
    content = Column(Text)
    tags = Column(String(100))
    create_time = Column(DateTime, default=datetime.utcnow)

class UserCreate(BaseModel):
    """学生注册请求模型"""
    username: str = Field(..., min_length=8, max_length=12, description="学号(8-12位数字)")
    password: str = Field(..., min_length=8)
    real_name: str
    department: str
    major: str
    enrollment_date: str  # 格式: YYYY-MM-DD

    @validator('username')
    def validate_student_id(cls, v):
        if not v.isdigit():
            raise ValueError("学号必须是数字")
        if len(v) < 8 or len(v) > 12:
            raise ValueError("学号长度应为8-12位")
        return v

    @validator('enrollment_date')
    def validate_date(cls, v):
        try:
            datetime.strptime(v, "%Y-%m-%d")
            return v
        except ValueError:
            raise ValueError("入学日期格式应为YYYY-MM-DD")


class StaffCreate(BaseModel):
    """教职工账号创建请求模型"""
    username: str = Field(..., min_length=2, max_length=20, description="工号")
    password: str = Field(..., min_length=8)
    real_name: str
    department: str
    major: str = ""
    enrollment_date: str = "2020-09-01"  # 教职工复用该字段作为入职日期

class UserLogin(BaseModel):
    """登录请求模型"""
    username: str
    password: str

class Token(BaseModel):
    """令牌响应模型"""
    access_token: str
    token_type: str
    role: Role
    user_id: Optional[int] = None
    username: str = ""
    growth_profile_id: str
    real_name: str = ""

class CurrentUser(BaseModel):
    """当前用户信息"""
    id: int
    username: str
    role: Role
    real_name: str
    growth_profile_id: str

# ======================
# 3. 核心服务
# ======================
def get_db():
    """数据库会话依赖"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def create_growth_profile_id(username: str, enrollment_year: str) -> str:
    """生成成长档案ID (规则: GROWTH_学号_入学年)"""
    return f"GROWTH_{username}_{enrollment_year.split('-')[0]}"

def create_access_token(data: dict) -> str:
    """使用 JWT（HS256）创建访问令牌。"""
    to_encode = data.copy()
    expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db)
) -> CurrentUser:
    """获取当前认证用户（JWT 校验）。"""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="无法验证用户身份",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        if username is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception
    except Exception:
        raise credentials_exception

    user = db.query(UserDB).filter(UserDB.username == username).first()
    if user is None:
        raise credentials_exception

    return CurrentUser(
        id=user.id,
        username=user.username,
        role=user.role,
        real_name=user.real_name,
        growth_profile_id=user.growth_profile_id
    )


def verify_resource_owner(
    current_user: CurrentUser,
    target_username: Optional[str],
    target_user_id: Optional[int] = None,
    db: Optional[Session] = None,
) -> None:
    """校验当前用户是否有权访问目标用户的数据（本人或教职工）。

    - target_username: 目标资源上记录的用户名（学号/工号）。
    - target_user_id: 目标资源关联的主系统用户 ID（可选，当 username 无法获取时使用）。
    """
    if current_user.role in (Role.COUNSELOR, Role.TEACHER):
        return
    if target_username is not None and target_username == current_user.username:
        return
    if target_user_id is not None and db is not None:
        user = db.query(UserDB).filter(UserDB.id == target_user_id).first()
        if user and user.username == current_user.username:
            return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="无权访问该用户数据"
    )

def check_role(required_roles: List[Role]):
    """角色权限检查装饰器"""
    def role_checker(current_user: CurrentUser = Depends(get_current_user)):
        if current_user.role not in required_roles:
            raise HTTPException(
                status_code=403,
                detail=f"需要权限: {', '.join(r.value for r in required_roles)}"
            )
        return current_user
    return role_checker

# ======================
# 4. API接口
# ======================
@app.post("/register", response_model=Token, summary="学生注册")
def register(user: UserCreate, db: Session = Depends(get_db)):
    """
    学生使用学号自主注册
    - 仅限学生角色注册
    - 自动生成成长档案ID
    """
    # 检查学号是否已存在
    if db.query(UserDB).filter(UserDB.username == user.username).first():
        raise HTTPException(status_code=400, detail="学号已注册")
    
    # 生成成长档案ID
    growth_id = create_growth_profile_id(user.username, user.enrollment_date)
    
    # 创建用户
    db_user = UserDB(
        username=user.username,
        hashed_password=hash_password(user.password),
        role=Role.STUDENT,
        real_name=user.real_name,
        department=user.department,
        major=user.major,
        enrollment_date=datetime.strptime(user.enrollment_date, "%Y-%m-%d"),
        growth_profile_id=growth_id
    )
    
    db.add(db_user)
    db.commit()
    db.refresh(db_user)
    
    # 生成访问令牌
    access_token = create_access_token(
        data={"sub": db_user.username, "role": db_user.role.value}
    )
    
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "role": db_user.role,
        "growth_profile_id": db_user.growth_profile_id,
        "real_name": db_user.real_name
    }

@app.post("/admin/create-user", summary="后台创建用户（辅导员/心理老师）")
def create_staff(
    user: StaffCreate,
    role: Role,
    current_user: CurrentUser = Depends(check_role([Role.TEACHER])),  # 仅心理老师可创建
    db: Session = Depends(get_db)
):
    """
    由心理老师创建辅导员/心理老师账号
    - 禁止创建学生账号（学生需自主注册）
    - 需指定角色
    """
    if role == Role.STUDENT:
        raise HTTPException(status_code=400, detail="教职工账号不能创建学生角色")
    
    if db.query(UserDB).filter(UserDB.username == user.username).first():
        raise HTTPException(status_code=400, detail="账号已存在")
    
    # 生成成长档案ID（教职工使用工号）
    growth_id = f"STAFF_{user.username}_{datetime.now().year}"
    
    db_user = UserDB(
        username=user.username,
        hashed_password=hash_password(user.password),
        role=role,
        real_name=user.real_name,
        department=user.department,
        major=user.major,
        enrollment_date=datetime.strptime(user.enrollment_date, "%Y-%m-%d"),
        growth_profile_id=growth_id
    )
    
    db.add(db_user)
    db.commit()
    return {"message": f"{role.value}账号创建成功", "growth_profile_id": growth_id}

# 登录限流：同一账号 5 分钟内最多失败 5 次（线程安全）
from collections import defaultdict as _defaultdict
_login_attempts: dict = _defaultdict(list)  # username -> [timestamp, ...]
_login_lock = threading.Lock()

@app.post("/login", response_model=Token, summary="用户登录")
def login(user: UserLogin, db: Session = Depends(get_db)):
    """统一登录接口（学生/教职工）"""
    import time
    now = time.time()
    with _login_lock:
        # 定期清理其他用户的过期条目，防止内存泄漏
        if len(_login_attempts) > 100:
            for k in list(_login_attempts.keys()):
                if k != user.username and not _login_attempts[k]:
                    del _login_attempts[k]
        attempts = _login_attempts[user.username]
        # 清除 5 分钟前的记录
        attempts[:] = [t for t in attempts if now - t < 300]
        if len(attempts) >= 5:
            raise HTTPException(status_code=429, detail="登录尝试过于频繁，请 5 分钟后重试")
        attempts.append(now)  # 预占位，防止并发绕过

    db_user = db.query(UserDB).filter(UserDB.username == user.username).first()
    
    if not db_user or not verify_password(user.password, db_user.hashed_password):
        # 失败时无需额外操作，预占位即记录失败
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="学号或密码错误",
            headers={"WWW-Authenticate": "Bearer"},
        )
    # 登录成功，清除失败记录
    with _login_lock:
        _login_attempts[user.username] = []

    access_token = create_access_token(
        data={"sub": db_user.username, "role": db_user.role.value}
    )
    
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "role": db_user.role.lower(),
        "user_id": db_user.id,
        "username": db_user.username,
        "growth_profile_id": db_user.growth_profile_id,
        "real_name": db_user.real_name
    }

@app.get("/profile", response_model=CurrentUser, summary="获取当前用户信息")
def get_profile(current_user: CurrentUser = Depends(get_current_user)):
    """获取当前登录用户的档案信息"""
    return current_user

# ======================
# 5. 权限验证示例
# ======================
@app.get("/student-data", summary="学生数据访问（仅学生本人）")
def get_student_data(
    current_user: CurrentUser = Depends(check_role([Role.STUDENT])),
    db: Session = Depends(get_db)
):
    """学生只能访问自己的数据"""
    return {
        "message": "这是您的个人数据",
        "growth_profile_id": current_user.growth_profile_id,
        "access_level": "仅限本人"
    }

@app.get("/class-data", summary="班级数据访问（仅辅导员）")
def get_class_data(
    class_id: str,
    current_user: CurrentUser = Depends(check_role([Role.COUNSELOR])),
    db: Session = Depends(get_db)
):
    """辅导员只能访问本班数据（实际需关联班级表）"""
    return {"message": f"班级 {class_id} 的预警数据", "access_level": "本班数据"}

@app.get("/high-risk-data", summary="高危数据访问（教职工）")
def get_high_risk_data(
    current_user: CurrentUser = Depends(check_role([Role.COUNSELOR, Role.TEACHER])),
    db: Session = Depends(get_db)
):
    """教职工可访问全量高危数据（与全站教职工权限口径一致）"""
    return {"message": "全量高危学生数据", "access_level": "全量数据"}

# ======================
# 6. 预置学生账号（启动时自动初始化）
# ======================

# 预置账号使用随机强密码（由环境变量 PRESET_PASSWORD 统一控制，或通过管理后台分配）
import secrets as _secrets
_PRESET_PWD = os.getenv("PRESET_PASSWORD", _secrets.token_urlsafe(12))

PRESET_STUDENTS = [
    # 格式: (学号, 姓名, 密码, 学院, 专业, 入学日期)
    ("20240101", "张伟",       _PRESET_PWD, "计算机学院", "软件工程",     "2024-09-01"),
    ("20240102", "李娜",       _PRESET_PWD, "计算机学院", "人工智能",     "2024-09-01"),
    ("20240103", "王强",       _PRESET_PWD, "计算机学院", "数据科学",     "2024-09-01"),
    ("20240104", "刘芳",       _PRESET_PWD, "计算机学院", "网络安全",     "2024-09-01"),
    ("20240105", "陈明",       _PRESET_PWD, "计算机学院", "物联网工程",   "2024-09-01"),
    ("20240106", "杨洋",       _PRESET_PWD, "计算机学院", "数字媒体技术", "2024-09-01"),
    ("20240107", "赵静",       _PRESET_PWD, "数学学院",   "应用数学",     "2024-09-01"),
    ("20240108", "黄磊",       _PRESET_PWD, "数学学院",   "统计学",       "2024-09-01"),
    ("20240109", "周婷",       _PRESET_PWD, "外语学院",   "英语",         "2024-09-01"),
    ("20240110", "吴昊",       _PRESET_PWD, "外语学院",   "日语",         "2024-09-01"),
    # 辅导员账号
    ("T001",    "王老师",      _PRESET_PWD, "学工处",    "辅导员",       "2020-09-01"),
]
# 预置密码已在环境变量中配置，通过安全渠道分发给管理员，不记录到日志

def init_preset_users(db: Session):
    """服务启动时自动创建预置账号，已存在的跳过"""
    created_count = 0
    skipped_count = 0

    for stu in PRESET_STUDENTS:
        username, real_name, password, department, major, enroll_date = stu

        # 判断是否为教职工（用户名以 T 开头）
        is_staff = username.startswith("T")
        role = Role.COUNSELOR if is_staff else Role.STUDENT

        # 检查是否已存在
        existing = db.query(UserDB).filter(UserDB.username == username).first()
        if existing:
            skipped_count += 1
            continue

        growth_id = create_growth_profile_id(username, enroll_date) if not is_staff else f"STAFF_{username}_{datetime.now().year}"

        new_user = UserDB(
            username=username,
            hashed_password=hash_password(password),
            role=role,
            real_name=real_name,
            department=department,
            major=major,
            enrollment_date=datetime.strptime(enroll_date, "%Y-%m-%d"),
            growth_profile_id=growth_id
        )
        db.add(new_user)
        created_count += 1

    db.commit()
    print(f"[青听] 账号初始化完成: 新建 {created_count} 个, 已存在跳过 {skipped_count} 个")


@app.post("/init-students", summary="手动触发初始化预置学生账号")
def api_init_students(
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(check_role([Role.TEACHER]))
):
    """手动调用接口，重新初始化所有预置账号（仅心理老师）"""
    init_preset_users(db)
    return {"message": "预置账号初始化完成", "count": len(PRESET_STUDENTS)}

@app.get("/student-list", summary="获取所有预置学生账号列表（调试用）")
def get_student_list(
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(check_role([Role.TEACHER]))
):
    """返回所有学生的学号和姓名，方便确认账号是否正确（仅心理老师）"""
    users = db.query(UserDB).order_by(UserDB.username).all()
    return [
        {
            "username": u.username,
            "name": u.real_name,
            "role": u.role.value,
            "department": u.department,
            "major": u.major
        }
        for u in users
    ]

# ======================
# 6.5 辅导员工作台API
# ======================
@app.get("/counselor/dashboard", summary="辅导员工作台首页数据")
def counselor_dashboard(
    current_user: CurrentUser = Depends(check_role([Role.COUNSELOR, Role.TEACHER])),
    db: Session = Depends(get_db)
):
    """返回辅导员工作台首页核心数据"""
    counselor = db.query(UserDB).filter(UserDB.username == current_user.username).first()
    if not counselor:
        raise HTTPException(404, detail="辅导员账号不存在")
    classes = db.query(ClassGroupDB).filter(ClassGroupDB.counselor_id == counselor.id).all()
    class_ids = [c.id for c in classes]
    student_ids = [m.student_id for m in db.query(ClassMemberDB).filter(ClassMemberDB.class_id.in_(class_ids)).all()] if class_ids else []
    total_students = len(student_ids)
    # 谈话统计：统一读 coach.db 的 conversation_records（写入方也是 coach_main，避免跨库割裂）
    from coach_main import ConversationRecordDB as _CoachConvDB, SessionLocal as _CoachSession
    with _CoachSession() as cdb:
        today_count = cdb.query(_CoachConvDB).filter(_CoachConvDB.counselor_id == counselor.id).count()
        recent = cdb.query(_CoachConvDB).filter(_CoachConvDB.counselor_id == counselor.id).order_by(_CoachConvDB.id.desc()).limit(5).all()
        recent_records = [
            {"student_id": r.student_id, "content": (r.content or "")[:80],
             "tags": r.talk_type or "", "time": r.create_time.isoformat() if r.create_time else ""}
            for r in recent
        ]
    return {
        "counselor_id": counselor.id,
        "counselor_name": current_user.real_name,
        "total_students": total_students,
        "classes": [{"id": c.id, "name": c.name} for c in classes],
        "today_appointments": today_count,
        "recent_records": recent_records,
        "student_ids": student_ids
    }

@app.get("/counselor/my-students", summary="管辖学生列表")
def get_my_students(
    current_user: CurrentUser = Depends(check_role([Role.COUNSELOR, Role.TEACHER])),
    db: Session = Depends(get_db)
):
    counselor = db.query(UserDB).filter(UserDB.username == current_user.username).first()
    if not counselor:
        raise HTTPException(404, detail="辅导员账号不存在")
    classes = db.query(ClassGroupDB).filter(ClassGroupDB.counselor_id == counselor.id).all()
    class_ids = [c.id for c in classes]
    if not class_ids:
        return {"students": [], "count": 0}
    members = db.query(ClassMemberDB).filter(ClassMemberDB.class_id.in_(class_ids)).all()
    sids = [m.student_id for m in members]
    students = db.query(UserDB).filter(UserDB.id.in_(sids)).all()
    return {
        "students": [{"id": s.id, "username": s.username, "real_name": s.real_name,
                       "department": s.department, "major": s.major,
                       "growth_profile_id": s.growth_profile_id} for s in students],
        "count": len(students)
    }

def _is_student_under_counselor(db, counselor, student_id: int) -> bool:
    """IDOR防护：校验学生是否属于该辅导员的管辖班级"""
    if counselor is None:
        return False
    classes = db.query(ClassGroupDB).filter(ClassGroupDB.counselor_id == counselor.id).all()
    class_ids = [c.id for c in classes]
    if not class_ids:
        return False
    member = db.query(ClassMemberDB).filter(
        ClassMemberDB.class_id.in_(class_ids),
        ClassMemberDB.student_id == student_id
    ).first()
    return member is not None


@app.get("/counselor/student/{student_id}/detail", summary="学生详细档案")
def get_student_detail(
    student_id: int,
    current_user: CurrentUser = Depends(check_role([Role.COUNSELOR, Role.TEACHER])),
    db: Session = Depends(get_db)
):
    student = db.query(UserDB).filter(UserDB.id == student_id).first()
    if not student:
        raise HTTPException(404, "学生不存在")
    counselor = db.query(UserDB).filter(UserDB.username == current_user.username).first()
    # IDOR防护：仅能访问自己管辖班级的学生
    if not _is_student_under_counselor(db, counselor, student_id):
        raise HTTPException(403, "无权访问该学生的档案")
    # 谈话记录统一读 coach.db（与写入方 coach_main 保持一致）
    from coach_main import ConversationRecordDB as _CoachConvDB, SessionLocal as _CoachSession
    with _CoachSession() as cdb:
        records = cdb.query(_CoachConvDB).filter(
            _CoachConvDB.student_id == student_id,
            _CoachConvDB.counselor_id == counselor.id
        ).order_by(_CoachConvDB.id.desc()).all()
        conversation_records = [
            {"content": r.content or "", "tags": r.talk_type or "",
             "time": r.create_time.isoformat() if r.create_time else ""} for r in records
        ]
    return {
        "id": student.id, "username": student.username, "real_name": student.real_name,
        "department": student.department or "", "major": student.major or "",
        "growth_profile_id": student.growth_profile_id or "",
        "conversation_records": conversation_records
    }

class ConversationRecordIn(BaseModel):
    """谈话记录请求体"""
    student_id: int
    content: str
    tags: str = ""

# 注意：POST /counselor/conversation-record 已在 coach_main.py 中实现（读写统一走 coach.db 的 conversation_records 表），
# 这里不再重复注册，避免双路由冲突导致写入 qingting.db 而列表接口读 coach.db 的割裂问题。

@app.get("/counselor/alerts", summary="预警学生列表")
def get_alerts(
    current_user: CurrentUser = Depends(check_role([Role.COUNSELOR, Role.TEACHER])),
    db: Session = Depends(get_db)
):
    """从treehole.db交叉查询情绪标签 + crisis_alert敏感词预警, 返回预警学生"""
    import sqlite3, os, pathlib
    from datetime import datetime, timedelta
    counselor = db.query(UserDB).filter(UserDB.username == current_user.username).first()
    if not counselor:
        raise HTTPException(404, detail="辅导员账号不存在")
    classes = db.query(ClassGroupDB).filter(ClassGroupDB.counselor_id == counselor.id).all()
    class_ids = [c.id for c in classes]
    if not class_ids:
        return {"alerts": [], "stats": {"high_risk": 0, "moderate": 0, "new_abnormal": 0}}
    members = db.query(ClassMemberDB).filter(ClassMemberDB.class_id.in_(class_ids)).all()
    sids = [m.student_id for m in members]
    students = db.query(UserDB).filter(UserDB.id.in_(sids)).all()
    # 用字典去重，key=student_id
    alert_map = {}

    treehole_path = _TREEHOLE_DB
    tc = None
    if os.path.exists(treehole_path):
        try:
            tc = sqlite3.connect(str(treehole_path), timeout=5)
            tcur = tc.cursor()

            # ---- 2. 预警标签统计1. 情绪标签预警（原有逻辑）----
            for s in students:
                tcur.execute("""
                    SELECT r.emotion_tag FROM chat_record r
                    JOIN chat_session cs ON r.session_id = cs.id
                    JOIN simple_user u ON cs.user_id = u.id
                    WHERE u.username = ? AND r.role = 'user'
                    ORDER BY r.id DESC LIMIT 5
                """, (s.username,))
                rows = tcur.fetchall()
                if rows:
                    neg = sum(1 for r in rows if r[0] in ("低落","悲伤","焦虑","愤怒","恐惧"))
                    if neg >= 2:
                        risk_level = "高" if neg >= 3 else "中"
                        alert_map[s.id] = {
                            "student_id": s.id, "name": s.real_name,
                            "username": s.username, "risk": risk_level,
                            "latest_emotion": rows[0][0] or "未知",
                            "negative_rate": f"{int(neg/len(rows)*100)}%",
                            "source": "情绪分析"
                        }

            # ---- 2. 敏感词危机预警（新增）----
            # 查询最近7天内的危机预警记录
            seven_days_ago = (datetime.now() - timedelta(days=7)).isoformat()
            tcur.execute("""
                SELECT ca.user_id, ca.alert_level, ca.alert_type, ca.alert_summary, ca.create_time
                FROM crisis_alert ca
                WHERE ca.create_time > ?
                ORDER BY ca.create_time DESC
            """, (seven_days_ago,))
            crisis_rows = tcur.fetchall()
            for row in crisis_rows:
                treehole_uid = row[0]
                # 通过 username 匹配到 simple_user（qingting.db中的学生）
                tcur.execute("SELECT username FROM simple_user WHERE id = ?", (treehole_uid,))
                u_row = tcur.fetchone()
                if not u_row:
                    continue
                treehole_username = u_row[0]
                # 找到对应的学生
                matched_student = None
                for s in students:
                    if s.username == treehole_username:
                        matched_student = s
                        break
                if not matched_student:
                    continue
                sid = matched_student.id
                crisis_risk = "高" if row[1] == "high" else "中"
                if sid in alert_map:
                    # 已存在情绪预警，取最高风险等级，并追加来源
                    if crisis_risk == "高":
                        alert_map[sid]["risk"] = "高"
                    alert_map[sid]["source"] = alert_map[sid].get("source", "") + "+敏感词检测"
                    alert_map[sid]["latest_emotion"] = row[2]  # alert_type 如"自杀倾向"
                else:
                    alert_map[sid] = {
                        "student_id": sid, "name": matched_student.real_name,
                        "username": matched_student.username, "risk": crisis_risk,
                        "latest_emotion": row[2],  # 如"自杀倾向"
                        "negative_rate": "敏感词触发",
                        "source": "敏感词检测"
                    }
        except Exception as e:
            print(f"[Alerts] treehole query error: {e}")
        finally:
            if tc is not None:
                tc.close()

    alerts = list(alert_map.values())
    high = sum(1 for a in alerts if a["risk"] == "高")
    mid = sum(1 for a in alerts if a["risk"] == "中")
    return {"alerts": alerts, "stats": {"high_risk": high, "moderate": mid, "new_abnormal": 1 if alerts else 0}}


@app.get("/counselor/class-psych-profile", summary="班级心理画像（整体分析）")
def get_class_psych_profile(
    current_user: CurrentUser = Depends(check_role([Role.COUNSELOR, Role.TEACHER])),
    db: Session = Depends(get_db)
):
    """聚合全班学生的情绪数据，生成班级整体心理画像"""
    import sqlite3, os, pathlib
    from datetime import datetime, timedelta

    counselor = db.query(UserDB).filter(UserDB.username == current_user.username).first()
    if not counselor:
        raise HTTPException(404, "辅导员不存在")
    classes = db.query(ClassGroupDB).filter(ClassGroupDB.counselor_id == counselor.id).all()
    class_ids = [c.id for c in classes]
    if not class_ids:
        return {"total_students": 0, "students_with_data": 0, "class_name": "", "emotion_stats": {}, "student_list": [], "ai_summary": "暂无班级数据。"}

    members = db.query(ClassMemberDB).filter(ClassMemberDB.class_id.in_(class_ids)).all()
    sids = [m.student_id for m in members]
    students = db.query(UserDB).filter(UserDB.id.in_(sids)).all()

    # 班级信息
    class_name = classes[0].name if classes else "未命名班级"

    # 从 treehole.db 聚合全班情绪数据
    treehole_path = _TREEHOLE_DB
    all_emotions = []       # 所有学生的情绪标签
    student_emotion_list = []  # 每个人一条摘要
    students_with_data = 0
    tc = None

    if os.path.exists(treehole_path):
        try:
            tc = sqlite3.connect(str(treehole_path), timeout=5)
            tcur = tc.cursor()
            for stu in students:
                tcur.execute("SELECT id FROM simple_user WHERE username = ?", (stu.username,))
                th_user = tcur.fetchone()
                if not th_user:
                    continue
                th_uid = th_user[0]
                # 获取该学生所有会话ID
                tcur.execute("SELECT id FROM chat_session WHERE user_id = ?", (th_uid,))
                sessions = tcur.fetchall()
                if not sessions:
                    continue
                sids = [str(s[0]) for s in sessions]
                placeholders = ",".join("?" for _ in sids)
                # 获取情绪标签
                tcur.execute(
                    f"SELECT emotion_tag FROM chat_record WHERE session_id IN ({placeholders}) AND role = 'user' AND emotion_tag IS NOT NULL AND emotion_tag != ''",
                    sids
                )
                tags = [r[0] for r in tcur.fetchall()]
                if not tags:
                    continue
                students_with_data += 1
                all_emotions.extend(tags)
                # 计算个人的主导情绪
                dist = {}
                for t in tags:
                    dist[t] = dist.get(t, 0) + 1
                dominant = max(dist, key=dist.get)
                neg_set = {"悲伤", "焦虑", "愤怒", "恐惧", "低落"}
                neg_pct = int(sum(1 for t in tags if t in neg_set) / len(tags) * 100)
                student_emotion_list.append({
                    "student_id": stu.id,
                    "name": stu.real_name,
                    "username": stu.username,
                    "dominant_emotion": dominant,
                    "total_messages": len(tags),
                    "negative_pct": neg_pct
                })
        except Exception as e:
            print(f"[ClassProfile] treehole error: {e}")
        finally:
            if tc is not None:
                tc.close()

    # 计算班级总体情绪分布
    emotion_dist = {}
    for e in all_emotions:
        emotion_dist[e] = emotion_dist.get(e, 0) + 1

    # 班级平均情绪指数
    neg_set = {"悲伤", "焦虑", "愤怒", "恐惧", "低落"}
    pos_set = {"开心", "满足", "兴奋", "愉悦"}
    total_msgs = len(all_emotions)
    if total_msgs > 0:
        neg_count = sum(1 for e in all_emotions if e in neg_set)
        pos_count = sum(1 for e in all_emotions if e in pos_set)
        neu_count = total_msgs - neg_count - pos_count
        active_total = pos_count + neg_count
        class_emotion_index = int((pos_count / active_total) * 60 + 20) if active_total > 0 else 50
        class_emotion_index = max(10, min(100, class_emotion_index))
        neg_rate = int(neg_count / total_msgs * 100)

        # 主导情绪（全班出现最多的情绪）
        dominant_class = max(emotion_dist, key=emotion_dist.get) if emotion_dist else "未知"

        # 风险统计
        high_risk = sum(1 for s in student_emotion_list if s["negative_pct"] >= 60)
        moderate_risk = sum(1 for s in student_emotion_list if s["negative_pct"] >= 40 and s["negative_pct"] < 60)
        normal_count = students_with_data - high_risk - moderate_risk

        # AI分析摘要
        summary_parts = []
        if class_emotion_index >= 60:
            summary_parts.append(f"全班整体情绪状态良好（指数{class_emotion_index}），主导情绪为「{dominant_class}」")
        elif class_emotion_index >= 40:
            summary_parts.append(f"全班情绪状态整体平稳（指数{class_emotion_index}），但存在部分需要关注的学生")
        else:
            summary_parts.append(f"全班情绪指数偏低（{class_emotion_index}），建议重点关注整体心理状态")
        if high_risk > 0:
            summary_parts.append(f"有{high_risk}名高风险学生需立即关注")
        if moderate_risk > 0:
            summary_parts.append(f"有{moderate_risk}名中度关注学生建议近期谈心")
        summary_parts.append(f"在{students_with_data}名有对话记录的学生中，负面情绪占比{neg_rate}%")

        result = {
            "total_students": len(students),
            "students_with_data": students_with_data,
            "class_name": class_name,
            "class_emotion_index": class_emotion_index,
            "dominant_emotion": dominant_class,
            "emotion_distribution": emotion_dist,
            "neg_rate": f"{neg_rate}%",
            "risk_stats": {"high": high_risk, "moderate": moderate_risk, "normal": max(0, normal_count)},
            "student_emotion_list": student_emotion_list,
            "ai_summary": " | ".join(summary_parts)
        }
    else:
        result = {
            "total_students": len(students),
            "students_with_data": 0,
            "class_name": class_name,
            "class_emotion_index": None,
            "dominant_emotion": "暂无数据",
            "emotion_distribution": {},
            "neg_rate": "N/A",
            "risk_stats": {"high": 0, "moderate": 0, "normal": 0},
            "student_emotion_list": [],
            "ai_summary": "暂无足够对话数据生成班级画像。"
        }

    return result

@app.get("/counselor/student/{student_id}/psych-analysis", summary="学生心理AI分析摘要")
def get_psych_analysis(
    student_id: int,
    current_user: CurrentUser = Depends(check_role([Role.COUNSELOR, Role.TEACHER])),
    db: Session = Depends(get_db)
):
    """从treehole.db和coach.db聚合学生心理分析数据（不返回对话原文）"""
    import sqlite3, os
    from datetime import datetime, timedelta
    student = db.query(UserDB).filter(UserDB.id == student_id).first()
    if not student:
        raise HTTPException(404, "学生不存在")
    counselor = db.query(UserDB).filter(UserDB.username == current_user.username).first()
    # IDOR防护：仅能访问自己管辖班级的学生
    if not _is_student_under_counselor(db, counselor, student_id):
        raise HTTPException(403, "无权访问该学生的心理分析")

    result = {
        "student_id": student_id,
        "real_name": student.real_name,
        "username": student.username,
        "emotion_index": None,
        "dominant_emotion": "未知",
        "negative_rate": "N/A",
        "late_night_count": 0,
        "total_sessions": 0,
        "total_messages": 0,
        "emotion_distribution": {},
        "recent_trend": [],
        "ai_summary": "暂无足够对话数据生成分析。",
        "personality_analysis": "",
        "personality_test_time": "",
        "data_period": ""
    }

    # ===== 从 treehole.db 聚合情绪数据 =====
    import pathlib
    treehole_path = _TREEHOLE_DB
    tc = None
    if os.path.exists(treehole_path):
        try:
            tc = sqlite3.connect(str(treehole_path), timeout=5)
            tcur = tc.cursor()

            # 先找到该用户在treehole中的user_id
            tcur.execute("SELECT id FROM simple_user WHERE username = ?", (student.username,))
            treehole_user = tcur.fetchone()
            if not treehole_user:
                return result
            treehole_uid = treehole_user[0]

            # 获取该用户所有session
            tcur.execute("SELECT id, create_time FROM chat_session WHERE user_id = ?", (treehole_uid,))
            sessions = tcur.fetchall()
            result["total_sessions"] = len(sessions)

            if not sessions:
                return result

            session_ids = [s[0] for s in sessions]
            placeholders = ",".join("?" * len(session_ids))

            # 所有用户消息的情绪标签统计
            tcur.execute(
                f"SELECT emotion_tag FROM chat_record WHERE session_id IN ({placeholders}) AND role = 'user' AND emotion_tag IS NOT NULL AND emotion_tag != ''",
                session_ids
            )
            emotion_rows = tcur.fetchall()
            emotions = [r[0] for r in emotion_rows]
            result["total_messages"] = len(emotions)

            if emotions:
                # 情绪分布
                emotion_dist = {}
                for e in emotions:
                    emotion_dist[e] = emotion_dist.get(e, 0) + 1
                result["emotion_distribution"] = emotion_dist

                # 情绪分类统计
                negative_emotions = {"悲伤", "焦虑", "愤怒", "恐惧", "低落"}
                positive_emotions = {"开心", "满足", "兴奋", "愉悦"}
                neutral_emotions = {"平静"}
                neg_count = sum(1 for e in emotions if e in negative_emotions)
                pos_count = sum(1 for e in emotions if e in positive_emotions)
                neu_count = sum(1 for e in emotions if e in neutral_emotions)
                neg_rate = int(neg_count / len(emotions) * 100)
                result["negative_rate"] = f"{neg_rate}%"

                # 主导情绪：当负面情绪≥15%且正面为0时，反映负面情绪（情绪波动全为负面）
                if neg_count > 0 and pos_count == 0 and neg_rate >= 15:
                    neg_dist = {e: c for e, c in emotion_dist.items() if e in negative_emotions}
                    dominant = max(neg_dist, key=neg_dist.get) if neg_dist else max(emotion_dist, key=emotion_dist.get)
                else:
                    dominant = max(emotion_dist, key=emotion_dist.get)
                result["dominant_emotion"] = dominant

                # 综合情绪指数 (0-100, 正面越多越高)
                active_total = pos_count + neg_count  # 正+负的总数
                if active_total > 0:
                    # 基于积极/（积极+消极）的比例，满分80，中性调节
                    emotion_index = int((pos_count / active_total) * 60 + 20)
                elif neu_count > 0:
                    # 全部都是中性情绪
                    emotion_index = 50
                else:
                    emotion_index = 50
                emotion_index = max(10, min(100, emotion_index))
                result["emotion_index"] = emotion_index

                # 近7天情绪趋势
                tcur.execute(
                    f"SELECT emotion_tag, create_time FROM chat_record WHERE session_id IN ({placeholders}) AND role = 'user' AND emotion_tag IS NOT NULL AND emotion_tag != '' ORDER BY create_time DESC LIMIT 30",
                    session_ids
                )
                recent = tcur.fetchall()
                trend = []
                for r in recent[:10]:
                    trend.append({"emotion": r[0], "time": r[1][:16] if r[1] else ""})
                result["recent_trend"] = trend

            # 深夜倾诉统计 (23:00-05:00)
            tcur.execute(
                f"""SELECT COUNT(*) FROM chat_record 
                    WHERE session_id IN ({placeholders}) AND role = 'user'
                    AND (strftime('%H', create_time) >= '23' OR strftime('%H', create_time) < '05')""",
                session_ids
            )
            late_night = tcur.fetchone()
            result["late_night_count"] = late_night[0] if late_night else 0

            # 最早和最晚活跃时间
            tcur.execute(
                f"SELECT MIN(create_time), MAX(create_time) FROM chat_record WHERE session_id IN ({placeholders}) AND role = 'user'",
                session_ids
            )
            time_range = tcur.fetchone()
            if time_range and time_range[0]:
                result["data_period"] = f"{time_range[0][:10]} ~ {time_range[1][:10]}"

            # 生成AI分析摘要（基于统计数据，不含对话内容）
            summary_parts = []
            total_msg = result["total_messages"]
            if total_msg > 0:
                summary_parts.append(f"该生近30天内共进行{result['total_sessions']}次AI树洞对话，产生{total_msg}条情绪记录。")
                summary_parts.append(f"主导情绪为「{result['dominant_emotion']}」，负面情绪占比{result['negative_rate']}。")
                if result["late_night_count"] > 3:
                    summary_parts.append(f"深夜(23:00-05:00)活跃记录达{result['late_night_count']}次，需关注其作息状况。")
                elif result["late_night_count"] > 0:
                    summary_parts.append(f"深夜倾诉{result['late_night_count']}次，作息基本正常。")
                neg_emotions = {"悲伤", "焦虑", "愤怒", "恐惧", "低落"}
                if result["dominant_emotion"] in neg_emotions:
                    summary_parts.append("建议辅导员近期进行一次线下谈心，了解学生的实际困难与心理需求。")
                else:
                    summary_parts.append("当前心理状态整体平稳，建议持续关注。")
            result["ai_summary"] = "".join(summary_parts) if summary_parts else "暂无足够对话数据生成分析。"
        except Exception as e:
            print(f"[PsychAnalysis] treehole error: {e}")
        finally:
            if tc is not None:
                tc.close()

    # ===== 从 coach.db 获取人格测评分析（通过 username 桥接，两个库的 user_id 不同）=====
    import pathlib as _pl
    coach_path = _COACH_DB
    cc = None
    if os.path.exists(coach_path):
        try:
            cc = sqlite3.connect(str(coach_path), timeout=5)
            ccur = cc.cursor()
            # 先通过 username 找到 coach_user.id，再查 personality_test
            ccur.execute("SELECT id FROM coach_user WHERE username = ?", (student.username,))
            coach_user_row = ccur.fetchone()
            if coach_user_row:
                coach_uid = coach_user_row[0]
                ccur.execute(
                    "SELECT analysis, create_time FROM personality_test WHERE user_id = ? ORDER BY id DESC LIMIT 1",
                    (coach_uid,)
                )
                pt = ccur.fetchone()
                if pt:
                    result["personality_analysis"] = pt[0] or ""
                    result["personality_test_time"] = pt[1][:16] if pt[1] else ""
        except Exception as e:
            print(f"[PsychAnalysis] coach error: {e}")
        finally:
            if cc is not None:
                cc.close()

    return result


@app.get("/counselor/student/comprehensive-profile/{student_id}", summary="学生综合成长画像（人格+情绪+规划）")
def get_comprehensive_profile(
    student_id: int,
    current_user: CurrentUser = Depends(check_role([Role.COUNSELOR, Role.TEACHER])),
    db: Session = Depends(get_db)
):
    """综合学生的人格测试、AI对话情绪、考研考公规划偏好，生成完整成长画像"""
    import sqlite3, os, pathlib
    from datetime import datetime, timedelta

    student = db.query(UserDB).filter(UserDB.id == student_id).first()
    if not student:
        raise HTTPException(404, "学生不存在")

    result = {
        "student_id": student_id,
        "real_name": student.real_name,
        "username": student.username,
        "department": student.department or "",
        "major": student.major or "",
        # 人格分析
        "personality_analysis": "",
        "personality_test_time": "",
        # 情绪分析
        "emotion_index": None,
        "dominant_emotion": "未知",
        "negative_rate": "N/A",
        "total_sessions": 0,
        "total_messages": 0,
        "emotion_distribution": {},
        "recent_trend": [],
        "late_night_count": 0,
        "data_period": "",
        # 规划偏好
        "plan_target_type": "",
        "plan_interest": "",
        "plan_goal_school": "",
        "plan_last_time": "",
        # 最近规划历史
        "recent_plan": "",
        "recent_plan_time": "",
        # 综合AI摘要
        "ai_summary": "暂无足够数据生成综合画像。"
    }

    # ==== 1. 从 treehole.db 聚合情绪数据 ====
    treehole_path = _TREEHOLE_DB
    tc = None
    if os.path.exists(treehole_path):
        try:
            tc = sqlite3.connect(str(treehole_path), timeout=5)
            tcur = tc.cursor()
            tcur.execute("SELECT id FROM simple_user WHERE username = ?", (student.username,))
            treehole_user = tcur.fetchone()
            if treehole_user:
                treehole_uid = treehole_user[0]
                tcur.execute("SELECT id, create_time FROM chat_session WHERE user_id = ?", (treehole_uid,))
                sessions = tcur.fetchall()
                result["total_sessions"] = len(sessions)
                if sessions:
                    session_ids = [s[0] for s in sessions]
                    placeholders = ",".join("?" * len(session_ids))
                    tcur.execute(
                        f"SELECT emotion_tag FROM chat_record WHERE session_id IN ({placeholders}) AND role = 'user' AND emotion_tag IS NOT NULL AND emotion_tag != ''",
                        session_ids
                    )
                    emotion_rows = tcur.fetchall()
                    emotions = [r[0] for r in emotion_rows]
                    result["total_messages"] = len(emotions)
                    if emotions:
                        emotion_dist = {}
                        for e in emotions:
                            emotion_dist[e] = emotion_dist.get(e, 0) + 1
                        result["emotion_distribution"] = emotion_dist

                        negative_emotions = {"悲伤", "焦虑", "愤怒", "恐惧", "低落"}
                        positive_emotions = {"开心", "满足", "兴奋", "愉悦"}
                        neutral_emotions = {"平静"}
                        neg_count = sum(1 for e in emotions if e in negative_emotions)
                        pos_count = sum(1 for e in emotions if e in positive_emotions)
                        neu_count = sum(1 for e in emotions if e in neutral_emotions)
                        neg_rate = int(neg_count / len(emotions) * 100)
                        result["negative_rate"] = f"{neg_rate}%"

                        if neg_count > 0 and pos_count == 0 and neg_rate >= 15:
                            neg_dist = {e: c for e, c in emotion_dist.items() if e in negative_emotions}
                            dominant = max(neg_dist, key=neg_dist.get) if neg_dist else max(emotion_dist, key=emotion_dist.get)
                        else:
                            dominant = max(emotion_dist, key=emotion_dist.get)
                        result["dominant_emotion"] = dominant

                        active_total = pos_count + neg_count
                        if active_total > 0:
                            emotion_index = int((pos_count / active_total) * 60 + 20)
                        elif neu_count > 0:
                            emotion_index = 50
                        else:
                            emotion_index = 50
                        emotion_index = max(10, min(100, emotion_index))
                        result["emotion_index"] = emotion_index
                        # 近7天趋势
                        tcur.execute(
                            f"SELECT emotion_tag, create_time FROM chat_record WHERE session_id IN ({placeholders}) AND role = 'user' AND emotion_tag IS NOT NULL AND emotion_tag != '' ORDER BY create_time DESC LIMIT 30",
                            session_ids
                        )
                        recent = tcur.fetchall()
                        trend = []
                        for r in recent[:10]:
                            trend.append({"emotion": r[0], "time": r[1][:16] if r[1] else ""})
                        result["recent_trend"] = trend
                    # 深夜倾诉
                    tcur.execute(
                        f"""SELECT COUNT(*) FROM chat_record 
                            WHERE session_id IN ({placeholders}) AND role = 'user'
                            AND (strftime('%H', create_time) >= '23' OR strftime('%H', create_time) < '05')""",
                        session_ids
                    )
                    late_night = tcur.fetchone()
                    result["late_night_count"] = late_night[0] if late_night else 0
                    # 时间范围
                    tcur.execute(
                        f"SELECT MIN(create_time), MAX(create_time) FROM chat_record WHERE session_id IN ({placeholders}) AND role = 'user'",
                        session_ids
                    )
                    time_range = tcur.fetchone()
                    if time_range and time_range[0]:
                        result["data_period"] = f"{time_range[0][:10]} ~ {time_range[1][:10]}"
        except Exception as e:
            print(f"[ComprehensiveProfile] treehole error: {e}")
        finally:
            if tc is not None:
                tc.close()

    # ==== 2. 从 coach.db 获取人格分析 + 规划偏好 + 规划历史（通过 username 桥接）====
    coach_path = _COACH_DB
    cc = None
    if os.path.exists(coach_path):
        try:
            cc = sqlite3.connect(str(coach_path), timeout=5)
            ccur = cc.cursor()
            # 先通过 username 找到 coach_user.id
            ccur.execute("SELECT id FROM coach_user WHERE username = ?", (student.username,))
            _cu_row = ccur.fetchone()
            coach_uid = _cu_row[0] if _cu_row else None
            if coach_uid:
                # 2a. 最新人格测试
                ccur.execute(
                    "SELECT analysis, create_time FROM personality_test WHERE user_id = ? ORDER BY id DESC LIMIT 1",
                    (coach_uid,)
                )
                pt = ccur.fetchone()
                if pt:
                    result["personality_analysis"] = pt[0] or ""
                    result["personality_test_time"] = pt[1][:16] if pt[1] else ""

                # 2b. 最新规划偏好
                ccur.execute(
                    "SELECT target_type, interest, goal_school, create_time FROM user_plan_preference WHERE user_id = ? ORDER BY id DESC LIMIT 1",
                    (coach_uid,)
                )
                pref = ccur.fetchone()
                if pref:
                    result["plan_target_type"] = pref[0] or ""
                    result["plan_interest"] = pref[1] or ""
                    result["plan_goal_school"] = pref[2] or ""
                    result["plan_last_time"] = pref[3][:16] if pref[3] else ""

                # 2c. 最近规划历史
                ccur.execute(
                    "SELECT plan_content, create_time FROM plan_history WHERE user_id = ? ORDER BY id DESC LIMIT 1",
                    (coach_uid,)
                )
                ph = ccur.fetchone()
                if ph:
                    result["recent_plan"] = (ph[0][:200] + "...") if ph[0] and len(ph[0]) > 200 else (ph[0] or "")
                    result["recent_plan_time"] = ph[1][:16] if ph[1] else ""
        except Exception as e:
            print(f"[ComprehensiveProfile] coach error: {e}")
        finally:
            if cc is not None:
                cc.close()

    # ==== 3. 生成综合AI摘要 ====
    summary_parts = []
    # 人格部分
    if result["personality_analysis"]:
        short_personality = result["personality_analysis"][:80]
        summary_parts.append(f"人格类型：{short_personality}")
    # 情绪部分
    if result["total_messages"] > 0:
        summary_parts.append(f"AI对话{result['total_sessions']}次，主导情绪「{result['dominant_emotion']}」，负面率{result['negative_rate']}，综合情绪指数{result['emotion_index']}。")
        if result["late_night_count"] > 3:
            summary_parts.append(f"深夜倾诉{result['late_night_count']}次，需关注作息。")
    # 规划部分
    if result["plan_target_type"]:
        plan_text = f"规划方向：{result['plan_target_type']}"
        if result["plan_interest"]:
            plan_text += f"（{result['plan_interest']}）"
        if result["plan_goal_school"]:
            plan_text += f"，目标：{result['plan_goal_school']}"
        summary_parts.append(plan_text)
    if result["recent_plan"]:
        summary_parts.append("已有AI生成的个性化规划报告。")

    result["ai_summary"] = " | ".join(summary_parts) if summary_parts else "暂无足够数据生成综合画像。"

    return result
# 7. 数据库初始化 + 预置账号
# ======================
Base.metadata.create_all(bind=engine)

# 启动时自动初始化预置学生账号+辅导员班级关联
with SessionLocal() as init_db:
    init_preset_users(init_db)
    # 将预置学生分配给辅导员T001
    counselor = init_db.query(UserDB).filter(UserDB.username == "T001").first()
    if counselor:
        existing = init_db.query(ClassGroupDB).filter(ClassGroupDB.counselor_id == counselor.id).first()
        if not existing:
            cg = ClassGroupDB(name="计算机2024级1班", counselor_id=counselor.id)
            init_db.add(cg)
            init_db.flush()
            students = init_db.query(UserDB).filter(UserDB.role == Role.STUDENT).all()
            for s in students:
                init_db.add(ClassMemberDB(class_id=cg.id, student_id=s.id))
            # 示例谈话记录
            if len(students) >= 3:
                init_db.add(ConversationRecordDB(student_id=students[0].id, counselor_id=counselor.id,
                    content="开学初与张伟进行入学适应谈话，学生对课程安排有顾虑，已给出选课建议和学习规划指导。", tags="入学适应,学业规划"))
                init_db.add(ConversationRecordDB(student_id=students[1].id, counselor_id=counselor.id,
                    content="期中约谈李娜，沟通近期学习压力与宿舍适应，已帮助协调并给出建议。", tags="期中约谈,宿舍关系"))
                init_db.add(ConversationRecordDB(student_id=students[2].id, counselor_id=counselor.id,
                    content="王强近期频繁缺课，因家庭变故情绪低落，已移交心理咨询中心并持续关注。", tags="缺课预警,家庭变故"))
            init_db.commit()
            print("[青听] 辅导员班级关联数据已初始化")
