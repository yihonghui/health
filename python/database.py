"""
数据库统一配置模块
====================

集中管理所有业务模块的数据库引擎和会话工厂，
避免各模块重复定义数据库连接配置。

各模块仍保留各自的 Base = declarative_base()，
以规避不同数据库间表名冲突（如多个库都有 student/score 表）。

使用方式：
    from database import CoachSessionLocal as SessionLocal
    from sqlalchemy.orm import declarative_base
    Base = declarative_base()
"""
import time
import functools
import os
from pathlib import Path
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool, QueuePool
from sqlalchemy.exc import OperationalError


# 项目根目录（python/ 的父目录）
BASE_DIR = Path(__file__).resolve().parent.parent

# 数据目录：默认与项目根目录一致（保持本地开发行为不变）；
# Docker/生产部署可通过 DATA_DIR 环境变量将数据库重定向到挂载卷，
# 避免整个 /app 被 named volume 覆盖导致代码更新不生效。
DATA_DIR = Path(os.getenv("DATA_DIR", str(BASE_DIR)))
DATA_DIR.mkdir(parents=True, exist_ok=True)


# 数据库文件路径映射
DATABASES = {
    "qingting": DATA_DIR / "qingting.db",   # 用户认证数据库
    "coach":    DATA_DIR / "coach.db",       # 成长教练数据库
    "study":    DATA_DIR / "study.db",       # 智慧学业数据库
    "treehole": DATA_DIR / "treehole.db",    # 心灵树洞数据库
    "student":  DATA_DIR / "student.db",     # 学生信息数据库
}


# ==================== 重试装饰器 ====================

def retry_on_db_locked(max_retries: int = 3, base_delay: float = 0.1):
    """数据库锁定重试装饰器，使用指数退避策略。

    Args:
        max_retries: 最大重试次数，默认 3 次。
        base_delay: 基础延迟时间（秒），实际延迟为 base_delay * 2^attempt。
    """
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            last_exc = None
            for attempt in range(max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except OperationalError as e:
                    last_exc = e
                    error_msg = str(e.orig) if hasattr(e, 'orig') and e.orig else str(e)
                    if "locked" in error_msg.lower() and attempt < max_retries:
                        delay = base_delay * (2 ** attempt)
                        time.sleep(delay)
                        continue
                    raise
            raise last_exc  # pragma: no cover
        return wrapper
    return decorator


def _create_engine_and_session(db_name: str):
    """创建指定数据库的引擎和会话工厂。

    对文件型 SQLite 使用 QueuePool 支持连接池参数（pool_size, max_overflow, pool_recycle），
    对内存型 SQLite 使用 StaticPool 保证内存兼容性。
    配置 pool_pre_ping 防止使用过期连接。
    """
    db_path = DATABASES.get(db_name)
    if not db_path:
        raise ValueError(f"未知的数据库名称: {db_name}")
    db_url = f"sqlite:///{db_path}"
    
    # 判断是否为内存数据库
    is_memory = db_path == ":memory:" or str(db_path).startswith(":memory:")
    
    if is_memory:
        # 内存数据库使用 StaticPool
        engine = create_engine(
            db_url,
            connect_args={"check_same_thread": False, "timeout": 5},
            poolclass=StaticPool,
            pool_pre_ping=True,
        )
    else:
        # 文件数据库使用 QueuePool，支持连接池参数
        engine = create_engine(
            db_url,
            connect_args={"check_same_thread": False, "timeout": 5},
            poolclass=QueuePool,
            pool_size=5,
            max_overflow=10,
            pool_pre_ping=True,
            pool_recycle=3600,
        )
    
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return engine, session_factory


# ==================== 各模块数据库引擎和会话工厂 ====================

# 用户认证（dengluzhuce.py）
QingtingEngine, QingtingSessionLocal = _create_engine_and_session("qingting")

# 成长教练（coach_main.py）
CoachEngine, CoachSessionLocal = _create_engine_and_session("coach")

# 智慧学业（study_main.py）
StudyEngine, StudySessionLocal = _create_engine_and_session("study")

# 心灵树洞（xinlinghuoban.py）
TreeholeEngine, TreeholeSessionLocal = _create_engine_and_session("treehole")

# 学生信息（student_db.py）
StudentEngine, StudentSessionLocal = _create_engine_and_session("student")


# ==================== 依赖注入函数（FastAPI Depends） ====================

def get_qingting_db():
    """获取 qingting 数据库会话的依赖注入函数，用于 FastAPI Depends()。"""
    db = QingtingSessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_coach_db():
    """获取 coach 数据库会话的依赖注入函数，用于 FastAPI Depends()。"""
    db = CoachSessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_study_db():
    """获取 study 数据库会话的依赖注入函数，用于 FastAPI Depends()。"""
    db = StudySessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_treehole_db():
    """获取 treehole 数据库会话的依赖注入函数，用于 FastAPI Depends()。"""
    db = TreeholeSessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_student_db():
    """获取 student 数据库会话的依赖注入函数，用于 FastAPI Depends()。"""
    db = StudentSessionLocal()
    try:
        yield db
    finally:
        db.close()


# ==================== 引擎清理 ====================

_ALL_ENGINES = [
    QingtingEngine,
    CoachEngine,
    StudyEngine,
    TreeholeEngine,
    StudentEngine,
]


def dispose_all_engines():
    """释放所有数据库引擎的连接资源，适用于应用关闭时调用。"""
    for engine in _ALL_ENGINES:
        try:
            engine.dispose()
        except Exception:
            pass