"""
学生信息管理系统数据库模块

提供学生基本信息、课程、成绩、选课等完整管理功能。
可独立运行，也可集成到现有 FastAPI 项目。
"""

from datetime import datetime, date
from typing import Optional, List

from sqlalchemy import Column, String, Integer, Float, Date, DateTime, Text, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Session, declarative_base, relationship
from pydantic import BaseModel, Field

from database import StudentSessionLocal as SessionLocal, StudentEngine as engine, DATABASES

# ============ 数据库配置 ============
Base = declarative_base()


# ============ 数据库模型 ============
class Student(Base):
    """学生基本信息表"""
    __tablename__ = "student"

    id = Column(Integer, primary_key=True, index=True)
    student_no = Column(String(20), unique=True, nullable=False, index=True)
    name = Column(String(30), nullable=False)
    gender = Column(String(10))           # 男 / 女
    birth_date = Column(Date)
    phone = Column(String(20))
    email = Column(String(100))
    # 注意：id_card 为敏感个人信息，生产环境应在入库前加密存储（如使用 AES-256 或 SM4），
    # 查询时按需解密，日志中严禁明文打印。本行仅作示例，实际部署前请务必替换加密逻辑。
    id_card = Column(String(18), unique=True)
    enrollment_year = Column(Integer)     # 入学年份
    department = Column(String(50))       # 院系
    major = Column(String(50))            # 专业
    class_name = Column(String(30))       # 班级
    status = Column(String(20), default="在读")  # 在读 / 休学 / 毕业 / 退学
    address = Column(Text)
    create_time = Column(DateTime, default=datetime.utcnow)
    update_time = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # 关联关系
    scores = relationship("Score", back_populates="student", cascade="all, delete-orphan")
    course_selections = relationship("CourseSelection", back_populates="student", cascade="all, delete-orphan")


class Course(Base):
    """课程信息表"""
    __tablename__ = "course"

    id = Column(Integer, primary_key=True, index=True)
    course_no = Column(String(20), unique=True, nullable=False)
    name = Column(String(100), nullable=False)
    credit = Column(Float, default=0.0)   # 学分
    hours = Column(Integer, default=0)    # 课时
    category = Column(String(30))         # 必修 / 选修 / 通识
    department = Column(String(50))       # 开课院系
    semester = Column(String(20))         # 开课学期，如 2024-2025-1
    teacher = Column(String(30))          # 授课教师
    description = Column(Text)
    create_time = Column(DateTime, default=datetime.utcnow)

    # 关联关系
    scores = relationship("Score", back_populates="course", cascade="all, delete-orphan")
    selections = relationship("CourseSelection", back_populates="course", cascade="all, delete-orphan")


class Score(Base):
    """成绩表"""
    __tablename__ = "score"

    id = Column(Integer, primary_key=True)
    student_id = Column(Integer, ForeignKey("student.id"), nullable=False)
    course_id = Column(Integer, ForeignKey("course.id"), nullable=False)
    regular_score = Column(Float)         # 平时成绩
    midterm_score = Column(Float)         # 期中成绩
    final_score = Column(Float)           # 期末成绩
    total_score = Column(Float)           # 总评成绩
    gpa = Column(Float)                   # 绩点
    grade = Column(String(10))            # 等级：优秀/良好/中等/及格/不及格
    exam_time = Column(Date)
    remark = Column(Text)
    create_time = Column(DateTime, default=datetime.utcnow)
    update_time = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # 关联关系
    student = relationship("Student", back_populates="scores")
    course = relationship("Course", back_populates="scores")

    __table_args__ = (
        UniqueConstraint('student_id', 'course_id', name='uix_student_course'),
    )


class CourseSelection(Base):
    """选课记录表"""
    __tablename__ = "course_selection"

    id = Column(Integer, primary_key=True)
    student_id = Column(Integer, ForeignKey("student.id"), nullable=False)
    course_id = Column(Integer, ForeignKey("course.id"), nullable=False)
    select_time = Column(DateTime, default=datetime.utcnow)
    status = Column(String(20), default="已选")  # 已选 / 退选 / 已完成

    # 关联关系
    student = relationship("Student", back_populates="course_selections")
    course = relationship("Course", back_populates="selections")

    __table_args__ = (
        UniqueConstraint('student_id', 'course_id', name='uix_student_course_selection'),
    )


# ============ Pydantic 请求/响应模型 ============
class StudentCreate(BaseModel):
    student_no: str
    name: str
    gender: Optional[str] = None
    birth_date: Optional[date] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    id_card: Optional[str] = None
    enrollment_year: Optional[int] = None
    department: Optional[str] = None
    major: Optional[str] = None
    class_name: Optional[str] = None
    address: Optional[str] = None


class StudentUpdate(BaseModel):
    name: Optional[str] = None
    gender: Optional[str] = None
    birth_date: Optional[date] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    id_card: Optional[str] = None
    enrollment_year: Optional[int] = None
    department: Optional[str] = None
    major: Optional[str] = None
    class_name: Optional[str] = None
    status: Optional[str] = None
    address: Optional[str] = None


class StudentOut(BaseModel):
    id: int
    student_no: str
    name: str
    gender: Optional[str]
    birth_date: Optional[date]
    phone: Optional[str]
    email: Optional[str]
    enrollment_year: Optional[int]
    department: Optional[str]
    major: Optional[str]
    class_name: Optional[str]
    status: str
    create_time: datetime

    class Config:
        from_attributes = True


class CourseCreate(BaseModel):
    course_no: str
    name: str
    credit: Optional[float] = 0.0
    hours: Optional[int] = 0
    category: Optional[str] = None
    department: Optional[str] = None
    semester: Optional[str] = None
    teacher: Optional[str] = None
    description: Optional[str] = None


class CourseUpdate(BaseModel):
    name: Optional[str] = None
    credit: Optional[float] = None
    hours: Optional[int] = None
    category: Optional[str] = None
    department: Optional[str] = None
    semester: Optional[str] = None
    teacher: Optional[str] = None
    description: Optional[str] = None


class CourseOut(BaseModel):
    id: int
    course_no: str
    name: str
    credit: float
    hours: int
    category: Optional[str]
    department: Optional[str]
    semester: Optional[str]
    teacher: Optional[str]
    create_time: datetime

    class Config:
        from_attributes = True


class ScoreCreate(BaseModel):
    student_id: int
    course_id: int
    regular_score: Optional[float] = None
    midterm_score: Optional[float] = None
    final_score: Optional[float] = None
    total_score: Optional[float] = None
    gpa: Optional[float] = None
    grade: Optional[str] = None
    exam_time: Optional[date] = None
    remark: Optional[str] = None


class ScoreUpdate(BaseModel):
    regular_score: Optional[float] = None
    midterm_score: Optional[float] = None
    final_score: Optional[float] = None
    total_score: Optional[float] = None
    gpa: Optional[float] = None
    grade: Optional[str] = None
    exam_time: Optional[date] = None
    remark: Optional[str] = None


class ScoreOut(BaseModel):
    id: int
    student_id: int
    course_id: int
    student_name: Optional[str] = None
    course_name: Optional[str] = None
    regular_score: Optional[float]
    midterm_score: Optional[float]
    final_score: Optional[float]
    total_score: Optional[float]
    gpa: Optional[float]
    grade: Optional[str]
    exam_time: Optional[date]
    create_time: datetime

    class Config:
        from_attributes = True


class CourseSelectionCreate(BaseModel):
    student_id: int
    course_id: int


class CourseSelectionOut(BaseModel):
    id: int
    student_id: int
    course_id: int
    student_name: Optional[str] = None
    course_name: Optional[str] = None
    select_time: datetime
    status: str

    class Config:
        from_attributes = True


class ScoreStats(BaseModel):
    """成绩统计"""
    student_id: int
    student_name: str
    total_courses: int
    total_credits: float
    avg_score: float
    avg_gpa: float
    highest_score: float
    lowest_score: float


# ============ DB 依赖 ============
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ============ CRUD 操作 ============
class StudentCRUD:
    @staticmethod
    def create(db: Session, data: StudentCreate) -> Student:
        student = Student(**data.model_dump())
        db.add(student)
        db.commit()
        db.refresh(student)
        return student

    @staticmethod
    def get_by_id(db: Session, student_id: int) -> Optional[Student]:
        return db.query(Student).filter(Student.id == student_id).first()

    @staticmethod
    def get_by_no(db: Session, student_no: str) -> Optional[Student]:
        return db.query(Student).filter(Student.student_no == student_no).first()

    @staticmethod
    def list_students(
        db: Session,
        department: Optional[str] = None,
        major: Optional[str] = None,
        class_name: Optional[str] = None,
        status: Optional[str] = None,
        skip: int = 0,
        limit: int = 100
    ) -> List[Student]:
        query = db.query(Student)
        if department:
            query = query.filter(Student.department == department)
        if major:
            query = query.filter(Student.major == major)
        if class_name:
            query = query.filter(Student.class_name == class_name)
        if status:
            query = query.filter(Student.status == status)
        return query.offset(skip).limit(limit).all()

    @staticmethod
    def update(db: Session, student_id: int, data: StudentUpdate) -> Optional[Student]:
        student = db.query(Student).filter(Student.id == student_id).first()
        if not student:
            return None
        for field, value in data.model_dump(exclude_unset=True).items():
            setattr(student, field, value)
        db.commit()
        db.refresh(student)
        return student

    @staticmethod
    def delete(db: Session, student_id: int) -> bool:
        student = db.query(Student).filter(Student.id == student_id).first()
        if not student:
            return False
        db.delete(student)
        db.commit()
        return True


class CourseCRUD:
    @staticmethod
    def create(db: Session, data: CourseCreate) -> Course:
        course = Course(**data.model_dump())
        db.add(course)
        db.commit()
        db.refresh(course)
        return course

    @staticmethod
    def get_by_id(db: Session, course_id: int) -> Optional[Course]:
        return db.query(Course).filter(Course.id == course_id).first()

    @staticmethod
    def get_by_no(db: Session, course_no: str) -> Optional[Course]:
        return db.query(Course).filter(Course.course_no == course_no).first()

    @staticmethod
    def list_courses(
        db: Session,
        department: Optional[str] = None,
        semester: Optional[str] = None,
        category: Optional[str] = None,
        skip: int = 0,
        limit: int = 100
    ) -> List[Course]:
        query = db.query(Course)
        if department:
            query = query.filter(Course.department == department)
        if semester:
            query = query.filter(Course.semester == semester)
        if category:
            query = query.filter(Course.category == category)
        return query.offset(skip).limit(limit).all()

    @staticmethod
    def update(db: Session, course_id: int, data: CourseUpdate) -> Optional[Course]:
        course = db.query(Course).filter(Course.id == course_id).first()
        if not course:
            return None
        for field, value in data.model_dump(exclude_unset=True).items():
            setattr(course, field, value)
        db.commit()
        db.refresh(course)
        return course

    @staticmethod
    def delete(db: Session, course_id: int) -> bool:
        course = db.query(Course).filter(Course.id == course_id).first()
        if not course:
            return False
        db.delete(course)
        db.commit()
        return True


class ScoreCRUD:
    @staticmethod
    def create(db: Session, data: ScoreCreate) -> Score:
        score = Score(**data.model_dump())
        db.add(score)
        db.commit()
        db.refresh(score)
        return score

    @staticmethod
    def get_by_id(db: Session, score_id: int) -> Optional[Score]:
        return db.query(Score).filter(Score.id == score_id).first()

    @staticmethod
    def list_by_student(db: Session, student_id: int) -> List[Score]:
        return db.query(Score).filter(Score.student_id == student_id).all()

    @staticmethod
    def list_by_course(db: Session, course_id: int) -> List[Score]:
        return db.query(Score).filter(Score.course_id == course_id).all()

    @staticmethod
    def update(db: Session, score_id: int, data: ScoreUpdate) -> Optional[Score]:
        score = db.query(Score).filter(Score.id == score_id).first()
        if not score:
            return None
        for field, value in data.model_dump(exclude_unset=True).items():
            setattr(score, field, value)
        db.commit()
        db.refresh(score)
        return score

    @staticmethod
    def delete(db: Session, score_id: int) -> bool:
        score = db.query(Score).filter(Score.id == score_id).first()
        if not score:
            return False
        db.delete(score)
        db.commit()
        return True

    @staticmethod
    def get_stats(db: Session, student_id: int) -> Optional[dict]:
        scores = db.query(Score).filter(Score.student_id == student_id).all()
        if not scores:
            return None
        student = db.query(Student).filter(Student.id == student_id).first()
        total_courses = len(scores)
        total_credits = sum(s.course.credit for s in scores if s.course)
        valid_scores = [s.total_score for s in scores if s.total_score is not None]
        valid_gpas = [s.gpa for s in scores if s.gpa is not None]
        # 平均分/GPA 用有效值的条数做分母，避免 NULL 导致统计失真
        avg_score = sum(valid_scores) / len(valid_scores) if valid_scores else 0.0
        avg_gpa = sum(valid_gpas) / len(valid_gpas) if valid_gpas else 0.0
        score_list = valid_scores
        return {
            "student_id": student_id,
            "student_name": student.name if student else "",
            "total_courses": total_courses,
            "total_credits": total_credits,
            "avg_score": round(avg_score, 2),
            "avg_gpa": round(avg_gpa, 2),
            "highest_score": max(score_list) if score_list else 0,
            "lowest_score": min(score_list) if score_list else 0,
        }


class CourseSelectionCRUD:
    @staticmethod
    def create(db: Session, data: CourseSelectionCreate) -> CourseSelection:
        selection = CourseSelection(**data.model_dump())
        db.add(selection)
        db.commit()
        db.refresh(selection)
        return selection

    @staticmethod
    def list_by_student(db: Session, student_id: int) -> List[CourseSelection]:
        return db.query(CourseSelection).filter(CourseSelection.student_id == student_id).all()

    @staticmethod
    def list_by_course(db: Session, course_id: int) -> List[CourseSelection]:
        return db.query(CourseSelection).filter(CourseSelection.course_id == course_id).all()

    @staticmethod
    def withdraw(db: Session, selection_id: int) -> bool:
        selection = db.query(CourseSelection).filter(CourseSelection.id == selection_id).first()
        if not selection:
            return False
        selection.status = "退选"
        db.commit()
        return True


# ============ 初始化数据 ============
def init_demo_data(db: Session):
    """初始化演示数据"""
    # 学生数据
    if db.query(Student).count() == 0:
        students = [
            Student(student_no="2024001", name="张三", gender="男", enrollment_year=2024,
                    department="计算机学院", major="计算机科学", class_name="计科2401"),
            Student(student_no="2024002", name="李四", gender="女", enrollment_year=2024,
                    department="计算机学院", major="软件工程", class_name="软工2401"),
            Student(student_no="2024003", name="王五", gender="男", enrollment_year=2024,
                    department="经济学院", major="金融学", class_name="金融2401"),
            Student(student_no="2023001", name="赵六", gender="女", enrollment_year=2023,
                    department="计算机学院", major="计算机科学", class_name="计科2301"),
        ]
        db.add_all(students)
        db.commit()

    # 课程数据
    if db.query(Course).count() == 0:
        courses = [
            Course(course_no="CS101", name="数据结构与算法", credit=4.0, hours=64,
                   category="必修", department="计算机学院", semester="2024-2025-1", teacher="张教授"),
            Course(course_no="CS102", name="操作系统", credit=3.5, hours=56,
                   category="必修", department="计算机学院", semester="2024-2025-1", teacher="李教授"),
            Course(course_no="CS201", name="机器学习", credit=3.0, hours=48,
                   category="选修", department="计算机学院", semester="2024-2025-1", teacher="王教授"),
            Course(course_no="EC101", name="微观经济学", credit=3.0, hours=48,
                   category="必修", department="经济学院", semester="2024-2025-1", teacher="陈教授"),
        ]
        db.add_all(courses)
        db.commit()

    # 成绩数据
    if db.query(Score).count() == 0:
        scores = [
            Score(student_id=1, course_id=1, regular_score=85, midterm_score=88, final_score=90, total_score=88, gpa=3.7, grade="良好"),
            Score(student_id=1, course_id=2, regular_score=78, midterm_score=82, final_score=85, total_score=82, gpa=3.3, grade="良好"),
            Score(student_id=2, course_id=1, regular_score=92, midterm_score=95, final_score=93, total_score=93, gpa=4.0, grade="优秀"),
            Score(student_id=4, course_id=1, regular_score=80, midterm_score=85, final_score=88, total_score=85, gpa=3.7, grade="良好"),
            Score(student_id=4, course_id=3, regular_score=88, midterm_score=90, final_score=92, total_score=90, gpa=4.0, grade="优秀"),
        ]
        db.add_all(scores)
        db.commit()

    # 选课数据
    if db.query(CourseSelection).count() == 0:
        selections = [
            CourseSelection(student_id=1, course_id=1),
            CourseSelection(student_id=1, course_id=2),
            CourseSelection(student_id=2, course_id=1),
            CourseSelection(student_id=3, course_id=4),
            CourseSelection(student_id=4, course_id=1),
            CourseSelection(student_id=4, course_id=3),
        ]
        db.add_all(selections)
        db.commit()


# ============ 创建数据表 ============
Base.metadata.create_all(bind=engine)

# 初始化演示数据
with SessionLocal() as db:
    init_demo_data(db)
    print(f"[学生数据库] 已初始化，数据库路径: {DATABASES['student']}")


# ============ 命令行测试接口 ============
if __name__ == "__main__":
    with SessionLocal() as db:
        print("\n=== 学生列表 ===")
        students = StudentCRUD.list_students(db)
        for s in students:
            print(f"  {s.student_no} | {s.name} | {s.gender} | {s.department} | {s.major} | {s.class_name}")

        print("\n=== 课程列表 ===")
        courses = CourseCRUD.list_courses(db)
        for c in courses:
            print(f"  {c.course_no} | {c.name} | {c.credit}学分 | {c.teacher} | {c.semester}")

        print("\n=== 成绩列表 ===")
        scores = db.query(Score).all()
        for sc in scores:
            print(f"  {sc.student.name} | {sc.course.name} | 总评:{sc.total_score} | GPA:{sc.gpa} | 等级:{sc.grade}")

        print("\n=== 成绩统计 ===")
        for s in students:
            stats = ScoreCRUD.get_stats(db, s.id)
            if stats:
                print(f"  {s.name}: 课程数={stats['total_courses']}, 总学分={stats['total_credits']}, "
                      f"平均分={stats['avg_score']}, 平均GPA={stats['avg_gpa']}")

        print("\n=== 选课记录 ===")
        selections = db.query(CourseSelection).all()
        for sel in selections:
            print(f"  {sel.student.name} | {sel.course.name} | {sel.status} | {sel.select_time.strftime('%Y-%m-%d')}")
