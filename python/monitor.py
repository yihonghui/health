"""
系统监控和告警模块
提供系统健康状态监控、API 配额检查和告警功能
"""

import time
import threading
from typing import Dict, Any
from datetime import datetime

from fastapi import FastAPI, Depends
from app_logger import get_logger

logger = get_logger(__name__)

# ==================== 全局状态跟踪 ====================

# 服务启动时间
_start_time = time.time()

# 请求计数器
_request_count = 0
_request_count_lock = threading.Lock()

# WebSocket 连接计数器
_ws_connections = 0
_ws_connections_lock = threading.Lock()

# 后台健康检查定时器
_health_check_timer = None
_health_check_running = False


def increment_request_count():
    """增加请求计数（供中间件调用）"""
    global _request_count
    with _request_count_lock:
        _request_count += 1


def get_request_count() -> int:
    """获取当前请求计数"""
    with _request_count_lock:
        return _request_count


def increment_ws_connections():
    """增加 WebSocket 连接计数"""
    global _ws_connections
    with _ws_connections_lock:
        _ws_connections += 1


def decrement_ws_connections():
    """减少 WebSocket 连接计数"""
    global _ws_connections
    with _ws_connections_lock:
        _ws_connections = max(0, _ws_connections - 1)


def get_ws_connection_count() -> int:
    """获取当前 WebSocket 连接数"""
    with _ws_connections_lock:
        return _ws_connections


# ==================== 系统健康检查 ====================

def get_system_health() -> Dict[str, Any]:
    """
    获取系统健康状态
    
    返回：
    - 服务器运行时间
    - 内存使用情况（如果 psutil 可用）
    - 数据库文件大小
    - API Key 状态
    - 活跃 WebSocket 连接数
    - 请求计数
    """
    health = {
        "timestamp": datetime.now().isoformat(),
        "uptime_seconds": int(time.time() - _start_time),
        "request_count": get_request_count(),
        "websocket_connections": get_ws_connection_count(),
    }
    
    # 内存使用情况
    try:
        import psutil
        mem = psutil.virtual_memory()
        health["memory"] = {
            "total_mb": round(mem.total / (1024 * 1024), 2),
            "available_mb": round(mem.available / (1024 * 1024), 2),
            "used_mb": round(mem.used / (1024 * 1024), 2),
            "percent": mem.percent,
        }
    except ImportError:
        health["memory"] = "psutil not available"
    except Exception as e:
        health["memory"] = f"error: {str(e)}"
    
    # 数据库文件大小
    try:
        from database import DATABASES
        db_files = DATABASES
        db_sizes = {}
        for name, path in db_files.items():
            if path.exists():
                size_mb = path.stat().st_size / (1024 * 1024)
                db_sizes[name] = f"{size_mb:.2f} MB"
            else:
                db_sizes[name] = "not found"
        health["database_sizes"] = db_sizes
    except Exception as e:
        health["database_sizes"] = f"error: {str(e)}"
    
    # API Key 状态（公开接口不暴露 key 掩码等敏感细节，仅统计可用数量）
    try:
        from ai_config import get_api_key_manager
        key_mgr = get_api_key_manager()
        key_status = key_mgr.status()
        available_count = sum(1 for k in key_status if k["available"])
        health["api_keys"] = {
            "total": len(key_status),
            "available": available_count,
            "failed": len(key_status) - available_count,
        }
    except Exception as e:
        health["api_keys"] = f"error: {str(e)}"
    
    return health


def check_api_quota() -> Dict[str, Any]:
    """
    检查 API Key 配额状态
    
    返回：
    - 所有 API Key 的状态
    - 是否有 Key 被标记为失败
    - 可用 Key 数量
    """
    try:
        from ai_config import get_api_key_manager
        key_mgr = get_api_key_manager()
        key_status = key_mgr.status()
        
        available_keys = [k for k in key_status if k["available"]]
        failed_keys = [k for k in key_status if not k["available"]]
        
        result = {
            "total_keys": len(key_status),
            "available_keys": len(available_keys),
            "failed_keys": len(failed_keys),
            "all_keys_status": key_status,
        }
        
        # 告警信息
        warnings = []
        if len(failed_keys) > 0:
            warnings.append(f"警告：{len(failed_keys)} 个 API Key 已失败，正在冷却中")
        
        if len(available_keys) == 0:
            warnings.append("严重警告：所有 API Key 均不可用！")
        
        result["warnings"] = warnings
        return result
        
    except Exception as e:
        return {
            "error": str(e),
            "warnings": ["无法检查 API Key 状态"],
        }


# ==================== 后台健康检查 ====================

def _background_health_check():
    """后台健康检查任务"""
    global _health_check_timer
    
    try:
        # 检查系统健康
        health = get_system_health()
        
        # 检查 API Key 状态
        api_status = check_api_quota()
        
        # 记录警告
        if api_status.get("warnings"):
            for warning in api_status["warnings"]:
                logger.warning(f"[健康检查] {warning}")
        
        # 检查内存使用
        if isinstance(health.get("memory"), dict):
            mem_percent = health["memory"].get("percent", 0)
            if mem_percent > 90:
                logger.warning(f"[健康检查] 内存使用率过高：{mem_percent}%")
        
        # 检查数据库大小
        if isinstance(health.get("database_sizes"), dict):
            for db_name, size_str in health["database_sizes"].items():
                if "MB" in size_str:
                    try:
                        size_mb = float(size_str.replace(" MB", ""))
                        if size_mb > 1000:  # 超过 1GB
                            logger.warning(f"[健康检查] 数据库 {db_name} 过大：{size_str}")
                    except:
                        pass
        
        logger.info(f"[健康检查] 系统状态正常 - 运行时间: {health['uptime_seconds']}s, "
                   f"请求数: {health['request_count']}, "
                   f"WebSocket: {health['websocket_connections']}, "
                   f"API Keys: {api_status['available_keys']}/{api_status['total_keys']}")
        
    except Exception as e:
        logger.error(f"[健康检查] 执行失败: {e}")
    
    # 重新调度下一次检查
    if _health_check_running:
        _health_check_timer = threading.Timer(60, _background_health_check)
        _health_check_timer.daemon = True
        _health_check_timer.start()


def start_background_health_check():
    """启动后台健康检查（每 60 秒执行一次）"""
    global _health_check_running, _health_check_timer
    
    if _health_check_running:
        logger.warning("后台健康检查已在运行")
        return
    
    _health_check_running = True
    logger.info("启动后台健康检查（每 60 秒）")
    
    # 立即执行一次
    _health_check_timer = threading.Timer(0, _background_health_check)
    _health_check_timer.daemon = True
    _health_check_timer.start()


def stop_background_health_check():
    """停止后台健康检查"""
    global _health_check_running, _health_check_timer
    
    _health_check_running = False
    if _health_check_timer:
        _health_check_timer.cancel()
        _health_check_timer = None
    
    logger.info("后台健康检查已停止")


# ==================== FastAPI 路由 ====================

app = FastAPI(title="系统监控", tags=["系统监控"])


@app.get("/api/health", summary="系统健康状态（公开）")
def api_health():
    """
    获取系统健康状态（公开接口，无需认证）

    返回：
    - 服务器运行时间
    - 内存使用情况
    - 数据库文件大小
    - API Key 状态
    - WebSocket 连接数
    - 请求计数
    """
    return get_system_health()


def _build_monitor_response() -> Dict[str, Any]:
    """构建详细监控响应"""
    health = get_system_health()
    quota = check_api_quota()
    return {
        "health": health,
        "quota": quota,
        "detailed_metrics": {
            "uptime_formatted": _format_uptime(health["uptime_seconds"]),
            "requests_per_second": _calculate_rps(health["uptime_seconds"], health["request_count"]),
            "memory_pressure": _assess_memory_pressure(health.get("memory")),
            "database_health": _assess_database_health(health.get("database_sizes")),
        }
    }


def register_monitor_routes(target_app, counselor_dep=None):
    """
    注册监控路由到目标 FastAPI 应用。

    由 main.py 在路由注册阶段调用，传入已构建好的辅导员/心理老师权限依赖。
    这样可避免 monitor 模块在导入时反向依赖 dengluzhuce（此时 dengluzhuce 尚未完成加载）。

    Args:
        target_app: 目标 FastAPI 应用实例
        counselor_dep: 辅导员/心理老师角色检查依赖（来自 dengluzhuce.check_role）
    """
    if counselor_dep is not None:
        # 需要辅导员/心理老师权限
        @target_app.get(
            "/api/monitor/status",
            summary="详细监控状态（需要辅导员权限）",
            tags=["系统监控"],
        )
        def api_monitor_status(current_user: Any = Depends(counselor_dep)):
            return _build_monitor_response()
    else:
        # dengluzhuce 模块不可用，跳过权限检查
        @target_app.get(
            "/api/monitor/status",
            summary="详细监控状态（需要辅导员权限）",
            tags=["系统监控"],
        )
        def api_monitor_status():
            return _build_monitor_response()


def _format_uptime(seconds: int) -> str:
    """格式化运行时间"""
    days = seconds // 86400
    hours = (seconds % 86400) // 3600
    minutes = (seconds % 3600) // 60
    secs = seconds % 60
    
    parts = []
    if days > 0:
        parts.append(f"{days}天")
    if hours > 0:
        parts.append(f"{hours}小时")
    if minutes > 0:
        parts.append(f"{minutes}分钟")
    parts.append(f"{secs}秒")
    
    return "".join(parts)


def _calculate_rps(uptime: int, request_count: int) -> float:
    """计算每秒请求数"""
    if uptime <= 0:
        return 0.0
    return round(request_count / uptime, 2)


def _assess_memory_pressure(memory_info) -> str:
    """评估内存压力"""
    if not isinstance(memory_info, dict):
        return "unknown"
    
    percent = memory_info.get("percent", 0)
    if percent > 90:
        return "critical"
    elif percent > 75:
        return "high"
    elif percent > 50:
        return "moderate"
    else:
        return "low"


def _assess_database_health(db_sizes) -> Dict[str, str]:
    """评估数据库健康状态"""
    if not isinstance(db_sizes, dict):
        return {"overall": "unknown"}
    
    health_status = {}
    for db_name, size_str in db_sizes.items():
        if "not found" in size_str:
            health_status[db_name] = "missing"
        elif "MB" in size_str:
            try:
                size_mb = float(size_str.replace(" MB", ""))
                if size_mb > 1000:
                    health_status[db_name] = "critical"
                elif size_mb > 500:
                    health_status[db_name] = "warning"
                else:
                    health_status[db_name] = "healthy"
            except:
                health_status[db_name] = "unknown"
        else:
            health_status[db_name] = "unknown"
    
    return health_status
