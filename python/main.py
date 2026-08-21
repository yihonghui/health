from contextlib import asynccontextmanager
from pathlib import Path
import os
import sys
import time

# 确保 python/ 目录在模块搜索路径中，使 security 等模块可直接导入
_py_dir = Path(__file__).resolve().parent
if str(_py_dir) not in sys.path:
    sys.path.insert(0, str(_py_dir))

# 本地依赖目录（如 websockets），供 uvicorn 在应用加载后识别 WebSocket 协议
_local_libs = _py_dir / "local_libs"
if _local_libs.exists() and str(_local_libs) not in sys.path:
    sys.path.insert(0, str(_local_libs))

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.routing import APIRoute
from starlette.routing import WebSocketRoute
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware

from app_logger import get_logger, setup_all_loggers
from security import get_cors_origins
from ai_config import is_debug_mode

# 统一限流中间件（保护 AI/TTS/ASR 接口，防止公网被刷导致免费额度耗尽）
from ai_config import RateLimitMiddleware

_IS_PRODUCTION = not is_debug_mode()

import coach_main
try:
    import dengluzhuce
except Exception:
    dengluzhuce = None
import study_main
import xinlinghuoban
import monitor
from audit_log import include_audit_routes

# 初始化日志系统
setup_all_loggers()
logger = get_logger(__name__)


BASE_DIR = Path(__file__).resolve().parent.parent
HTML_DIR = BASE_DIR / "html"
INDEX_FILE = HTML_DIR / "qingting.html"
PAGE_ALIASES = {
    "student_dashboard.html": "counselor_dashboard.html",
    "counselor_workbench.html": "counselor_dashboard.html",
}


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("青听服务启动中...")
    _run_startup_security_check()
    monitor.start_background_health_check()
    yield
    monitor.stop_background_health_check()
    logger.info("青听服务已关闭")


def _run_startup_security_check():
    """启动时安全配置检查，在生产环境输出警告"""
    warnings = []
    secret_key = os.getenv("SECRET_KEY", "")
    if not secret_key or len(secret_key) < 32 or "dev" in secret_key.lower() or "secret" in secret_key.lower():
        warnings.append("SECRET_KEY 强度不足，建议设置至少32位随机字符串")
    encryption_key = os.getenv("ENCRYPTION_KEY", "")
    if not encryption_key:
        warnings.append("ENCRYPTION_KEY 未设置")
    preset_pwd = os.getenv("PRESET_PASSWORD", "")
    if preset_pwd and preset_pwd in ("123456", "admin", "password", "admin888"):
        warnings.append(f"PRESET_PASSWORD 使用了弱密码 '{preset_pwd}'，请修改")
    if _IS_PRODUCTION:
        if dengluzhuce is None:
            warnings.append("认证模块(dengluzhuce)未加载！所有接口将无认证保护，这在生产环境极其危险")
        if not os.getenv("CORS_ORIGINS"):
            warnings.append("生产环境未设置 CORS_ORIGINS，当前使用默认本地源（可能导致跨域问题）")
        demo_id = os.getenv("TREEHOLE_DEMO_USER_ID", "1")
        if demo_id and demo_id != "0":
            warnings.append(f"生产环境 TREEHOLE_DEMO_USER_ID={demo_id} 未禁用，建议设置为0")
    if warnings:
        logger.warning("========== 启动安全检查警告 ==========")
        for w in warnings:
            logger.warning("  ⚠ %s", w)
        logger.warning("======================================")
    else:
        logger.info("启动安全检查通过")


class ExceptionHandlerMiddleware(BaseHTTPMiddleware):
    """全局异常处理中间件：捕获所有未处理异常，返回 JSON 500 响应"""

    async def dispatch(self, request: Request, call_next):
        try:
            return await call_next(request)
        except Exception as exc:
            logger.exception("未处理的异常: %s", exc)
            return JSONResponse(
                status_code=500,
                content={"detail": "服务器内部错误"},
            )


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """请求日志中间件：记录方法、路径、状态码和耗时"""

    async def dispatch(self, request: Request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        duration_ms = (time.perf_counter() - start) * 1000
        logger.info(
            "%s %s -> %d (%.1fms)",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
        )
        return response


class RequestCountMiddleware(BaseHTTPMiddleware):
    """请求计数中间件：统计所有 HTTP 请求"""

    async def dispatch(self, request: Request, call_next):
        monitor.increment_request_count()
        response = await call_next(request)
        return response


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """安全响应头中间件：在生产环境添加 HSTS、CSP、X-Frame-Options 等安全头"""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if _IS_PRODUCTION:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response


_docs_kwargs = {}
if _IS_PRODUCTION:
    _docs_kwargs = {"docs_url": None, "redoc_url": None, "openapi_url": None}
    logger.warning("[安全] 生产环境模式：API文档(/docs)已关闭")

app = FastAPI(title="青听 - 统一后端服务", lifespan=lifespan, **_docs_kwargs)

# 请求计数中间件（最内层：统计所有请求）
app.add_middleware(RequestCountMiddleware)

# 请求日志中间件（记录所有请求）
app.add_middleware(RequestLoggingMiddleware)

# CORS 跨域处理（必须在限流之前，确保 OPTIONS 预检请求正常返回）
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_cors_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-Requested-With"],
)

# AI/TTS/ASR 接口限流
app.add_middleware(RateLimitMiddleware)

# 安全响应头（HSTS、X-Frame-Options 等）
app.add_middleware(SecurityHeadersMiddleware)

# 全局异常处理中间件（最外层，确保捕获所有下层中间件抛出的异常）
app.add_middleware(ExceptionHandlerMiddleware)

app.mount("/static", StaticFiles(directory=HTML_DIR), name="static")

IMAGES_DIR = BASE_DIR / "html" / "images"
IMAGES_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/images", StaticFiles(directory=str(IMAGES_DIR)), name="images")

# 挂载 ASMR 视频目录
VIDEOS_DIR = BASE_DIR / "html" / "videos"
VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/videos", StaticFiles(directory=str(VIDEOS_DIR)), name="videos")


@app.get("/", include_in_schema=False)
def index():
    return _html_response(INDEX_FILE)


@app.get("/{page_name}.html", include_in_schema=False)
def html_page(page_name: str):
    from fastapi.responses import PlainTextResponse
    file_name = PAGE_ALIASES.get(f"{page_name}.html", f"{page_name}.html")
    page_file = (HTML_DIR / file_name).resolve()
    resolved_html = HTML_DIR.resolve()
    if page_file.exists() and page_file.parent == resolved_html:
        return _html_response(page_file)
    return PlainTextResponse("页面不存在", status_code=404)


@app.get("/html/{path:path}", include_in_schema=False)
def html_subpage(path: str):
    """支持 html/ 子目录下的页面访问"""
    from fastapi.responses import PlainTextResponse
    page_file = (HTML_DIR / path).resolve()
    resolved_html = HTML_DIR.resolve()
    if page_file.exists() and resolved_html in page_file.parents:
        return _html_response(page_file)
    return PlainTextResponse("页面不存在", status_code=404)


def _html_response(path: Path) -> FileResponse:
    """HTML 页面禁用浏览器启发式缓存，确保用户始终拿到最新版本"""
    resp = FileResponse(path)
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp


@app.get("/api/status", summary="服务状态")
def api_status():
    return {
        "message": "青听统一前后端服务已启动",
        "home": "/",
        **({"docs": "/docs"} if not _IS_PRODUCTION else {}),
        "modules": ["用户登录注册", "AI心灵伙伴", "智慧学业", "AI成长教练"],
    }


def include_module_routes(source_app: FastAPI, tag: str):
    for route in source_app.routes:
        if isinstance(route, APIRoute):
            route.tags = list(route.tags or []) + [tag]
            app.router.routes.append(route)
        elif isinstance(route, WebSocketRoute):
            # WebSocket 路由不属于 APIRoute，需单独复制，否则 /ws/... 端点 404
            app.router.routes.append(route)


if dengluzhuce:
    include_module_routes(dengluzhuce.app, "用户登录注册")
include_module_routes(xinlinghuoban.app, "AI心灵伙伴")
include_module_routes(study_main.app, "智慧学业")
include_module_routes(coach_main.app, "AI成长教练")

# 注册审计日志路由
include_audit_routes(app)

# 注册监控路由
# /api/health 是公开接口，直接注册
include_module_routes(monitor.app, "系统监控")
# /api/monitor/status 需要辅导员/心理老师权限
if dengluzhuce:
    from dengluzhuce import check_role, Role
    counselor_dep = check_role([Role.COUNSELOR, Role.TEACHER])
    monitor.register_monitor_routes(app, counselor_dep=counselor_dep)
else:
    monitor.register_monitor_routes(app, counselor_dep=None)


# ---------- API 版本前缀中间件 ----------
# 使所有路由同时可通过 /api/v1/ 前缀访问，保持向后兼容
_API_V1_PREFIX = "/api/v1"


class ApiVersionPrefixMiddleware:
    """将 /api/v1/... 请求的路径前缀剥离，交由原有路由处理。

    例如：
      /api/v1/treehole/...  ->  /treehole/...
      /api/v1/login         ->  /login
      /api/v1/api/status    ->  /api/status
    不带前缀的请求原样透传，不影响现有调用方。
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            path = scope.get("path", "")
            if path.startswith(_API_V1_PREFIX + "/") or path == _API_V1_PREFIX:
                new_path = path[len(_API_V1_PREFIX):] or "/"
                scope = dict(scope)
                scope["path"] = new_path
                # 同步更新 raw_path（去掉 query string 部分只替换 path）
                raw_path = scope.get("raw_path")
                if raw_path is not None:
                    if isinstance(raw_path, bytes):
                        raw_bytes = raw_path
                    else:
                        raw_bytes = raw_path
                    # raw_path 可能是 bytes 或 str，统一处理
                    decoded = raw_bytes if isinstance(raw_bytes, str) else raw_bytes.decode("utf-8")
                    if "?" in decoded:
                        _, qs = decoded.split("?", 1)
                        new_raw = new_path + "?" + qs
                    else:
                        new_raw = new_path
                    scope["raw_path"] = new_raw.encode("utf-8")
        await self.app(scope, receive, send)


app.add_middleware(ApiVersionPrefixMiddleware)


if __name__ == "__main__":
    import uvicorn
    # 生产部署可通过环境变量配置监听地址与端口：
    #   直接公网暴露（不推荐）:  HOST=0.0.0.0 PORT=8080
    #   反向代理（推荐）:        HOST=127.0.0.1（保持默认，由 Nginx 转发）
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8080"))
    uvicorn.run(app, host=host, port=port, workers=int(os.getenv("WORKERS", "1")))
