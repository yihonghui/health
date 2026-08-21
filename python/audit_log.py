"""
审计日志模块
============

记录系统中的敏感操作，用于安全审计和问题追溯。
"""
import json
from datetime import datetime
from typing import Optional

from fastapi import FastAPI, Depends, Query, Request
from sqlalchemy import Column, Integer, String, Text, Boolean, DateTime, func, desc
from sqlalchemy.orm import Session, declarative_base

from database import get_qingting_db
from app_logger import get_logger

logger = get_logger(__name__)

Base = declarative_base()


class AuditLog(Base):
    __tablename__ = "audit_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(DateTime, default=func.now(), nullable=False)
    user_id = Column(Integer, nullable=True)
    username = Column(String(128), nullable=True)
    action = Column(String(64), nullable=False)
    module = Column(String(64), nullable=False)
    detail = Column(Text, nullable=True)
    ip_address = Column(String(64), nullable=True)
    success = Column(Boolean, default=True, nullable=False)


def init_audit_table(engine):
    """在指定引擎上创建 audit_log 表（如不存在）。"""
    Base.metadata.create_all(bind=engine)


def log_audit(
    db: Session,
    user_id: Optional[int],
    username: Optional[str],
    action: str,
    module: str,
    detail: Optional[dict] = None,
    ip_address: Optional[str] = None,
    success: bool = True,
):
    """插入一条审计日志记录。"""
    detail_str = json.dumps(detail, ensure_ascii=False) if detail else None
    record = AuditLog(
        user_id=user_id,
        username=username,
        action=action,
        module=module,
        detail=detail_str,
        ip_address=ip_address,
        success=success,
    )
    db.add(record)
    db.commit()
    return record


def get_audit_logs(
    db: Session,
    user_id: Optional[int] = None,
    module: Optional[str] = None,
    action: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
):
    """查询审计日志，支持按 user_id / module / action 过滤。"""
    q = db.query(AuditLog)
    if user_id is not None:
        q = q.filter(AuditLog.user_id == user_id)
    if module is not None:
        q = q.filter(AuditLog.module == module)
    if action is not None:
        q = q.filter(AuditLog.action == action)
    total = q.count()
    rows = (
        q.order_by(desc(AuditLog.timestamp))
        .offset(offset)
        .limit(limit)
        .all()
    )
    return total, rows


def include_audit_routes(app: FastAPI):
    """注册审计日志相关的管理端路由。"""
    from database import QingtingEngine
    init_audit_table(QingtingEngine)

    def _require_staff_dep():
        """要求辅导员/心理老师权限；认证模块不可用时显式拒绝（fail-closed），防止越权。"""
        from fastapi import HTTPException
        try:
            from dengluzhuce import check_role, Role
            return Depends(check_role([Role.COUNSELOR, Role.TEACHER]))
        except Exception:
            async def _deny():
                raise HTTPException(503, detail="认证服务不可用，请稍后重试")
            return Depends(_deny)

    def _get_client_ip(request: Request) -> Optional[str]:
        return request.client.host if request.client else None

    @app.get("/admin/audit-logs", summary="查看审计日志", tags=["管理后台"])
    def view_audit_logs(
        request: Request,
        user_id: Optional[int] = Query(None),
        module: Optional[str] = Query(None),
        action: Optional[str] = Query(None),
        limit: int = Query(100, ge=1, le=1000),
        offset: int = Query(0, ge=0),
        db: Session = Depends(get_qingting_db),
        current_user=_require_staff_dep(),
    ):
        total, rows = get_audit_logs(
            db, user_id=user_id, module=module, action=action,
            limit=limit, offset=offset,
        )
        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "logs": [
                {
                    "id": r.id,
                    "timestamp": r.timestamp.isoformat() if r.timestamp else None,
                    "user_id": r.user_id,
                    "username": r.username,
                    "action": r.action,
                    "module": r.module,
                    "detail": r.detail,
                    "ip_address": r.ip_address,
                    "success": r.success,
                }
                for r in rows
            ],
        }

    @app.get("/admin/audit-logs/stats", summary="审计日志统计", tags=["管理后台"])
    def audit_log_stats(
        db: Session = Depends(get_qingting_db),
        current_user=_require_staff_dep(),
    ):
        total = db.query(func.count(AuditLog.id)).scalar() or 0
        by_module = (
            db.query(AuditLog.module, func.count(AuditLog.id))
            .group_by(AuditLog.module)
            .all()
        )
        by_action = (
            db.query(AuditLog.action, func.count(AuditLog.id))
            .group_by(AuditLog.action)
            .all()
        )
        failed = (
            db.query(func.count(AuditLog.id))
            .filter(AuditLog.success == False)  # noqa: E712
            .scalar()
            or 0
        )
        return {
            "total": total,
            "failed_count": failed,
            "by_module": {m: c for m, c in by_module},
            "by_action": {a: c for a, c in by_action},
        }
