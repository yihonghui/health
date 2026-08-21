"""
AI 服务统一配置模块
====================

集中管理 DashScope (通义千问) API Key 与所有模型名称，
供 xinlinghuoban.py、coach_main.py、study_main.py 等业务模块共享使用。

支持多 API Key 自动故障转移：
    - 在 .env 中配置 DASHSCOPE_API_KEYS=key1,key2,key3（逗号分隔）
    - 单个 Key 额度用尽或返回 401/403/429 时，自动切换到下一个 Key 重试
    - 故障 Key 有冷却期（默认 60 秒），冷却后自动恢复可用

配置优先级（从高到低）：
    1. 环境变量  DASHSCOPE_API_KEY(S) / QWEN_MODEL / EMBEDDING_MODEL / ...
    2. 项目根目录 .env 文件（KEY=VALUE 格式）
    3. 项目根目录 api_key.conf 文件（纯 Key 或 KEY=VALUE 格式）
    4. 内置默认值

使用示例：
    from ai_config import call_qwen_with_failover, get_api_key_manager

    # 非流式调用（自动重试）
    response = call_qwen_with_failover(model=..., messages=..., ...)

    # 流式调用
    key_mgr = get_api_key_manager()
    api_key = key_mgr.get_available_key()
    responses = Generation.call(api_key=api_key, stream=True, ...)
"""
import os
import time
import threading
from pathlib import Path
from typing import Optional, List, Dict, Any, Tuple


# ==================== 内部工具 ====================

def _get_project_root() -> Path:
    return Path(__file__).resolve().parent.parent


# 优先加载项目根目录 .env，保证 ai_config 被任意脚本独立导入时也能读到 Key/模型配置
try:
    from dotenv import load_dotenv
    _env_file = _get_project_root() / ".env"
    if _env_file.exists():
        load_dotenv(_env_file)
except Exception:
    pass


def _parse_env_line_for_key(line: str) -> Optional[str]:
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    if "=" in line:
        key, value = line.split("=", 1)
        k = key.strip()
        if k in ("DASHSCOPE_API_KEYS", "DASHSCOPE_API_KEY"):
            return value.strip().strip('"').strip("'")
        return None
    return line


def _read_keys_from_file(file_path: Path) -> List[str]:
    if not file_path.exists():
        return []
    keys = []
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            for line in f:
                value = _parse_env_line_for_key(line)
                if value:
                    for k in value.split(","):
                        k = k.strip()
                        if k:
                            keys.append(k)
    except OSError:
        return []
    return keys


# ==================== 多 API Key 管理器 ====================

# DashScope 额度/认证相关错误码与 HTTP 状态码
_QUOTA_ERROR_CODES = {
    "InvalidApiKey",
    "QuotaExceeded",
    "Throttling",
    "Throttling.RateQuota",
    "Throttling.UserQPS",
    "ServiceUnavailable",
    "RequestLimitExceeded",
}

_QUOTA_HTTP_STATUS = {401, 403, 429}

# 故障 Key 冷却时间（秒）
_FAIL_COOLDOWN_SECONDS = 60


class ApiKeyManager:
    """
    多 API Key × 多模型 轮转管理器。

    职责：
    - 维护一个 API Key 列表
    - 记录每个 Key 在某个模型下的故障状态与冷却到期时间（按 (model, key) 维度隔离，
      某个 Key 在模型 A 上额度用尽不会影响它在模型 B 上的可用性）
    - 提供获取可用 Key、标记故障 Key 的线程安全接口
    """

    def __init__(self, keys: List[str], cooldown: int = _FAIL_COOLDOWN_SECONDS):
        self._keys: List[str] = []
        seen = set()
        for k in keys:
            k = k.strip()
            if k and k not in seen:
                self._keys.append(k)
                seen.add(k)
        self._cooldown = cooldown
        # 键可以是 str（全局故障）或 (model, key)（模型维度故障）
        self._fail_until: Dict[Any, float] = {}
        self._idx = 0
        self._lock = threading.Lock()

    @property
    def key_count(self) -> int:
        return len(self._keys)

    def get_available_key(self, model: Optional[str] = None) -> Optional[str]:
        with self._lock:
            now = time.time()
            n = len(self._keys)
            for _ in range(n):
                key = self._keys[self._idx]
                fail_key: Any = (model, key) if model else key
                fail_time = self._fail_until.get(fail_key, 0)
                if fail_time <= now:
                    return key
                self._idx = (self._idx + 1) % n
            return None

    def mark_key_failed(self, key: str, reason: str = "", model: Optional[str] = None) -> None:
        if not key:
            return
        with self._lock:
            until = time.time() + self._cooldown
            fail_key: Any = (model, key) if model else key
            self._fail_until[fail_key] = until
            try:
                self._idx = (self._keys.index(key) + 1) % len(self._keys)
            except ValueError:
                pass
            masked = key[:8] + "..." + key[-4:] if len(key) > 12 else "***"
            scope = f"模型[{model}] " if model else ""
            print(f"[API Key] {scope}Key {masked} 标记为故障（{reason}），冷却 {self._cooldown}s 后重试")

    def mark_key_ok(self, key: str, model: Optional[str] = None) -> None:
        if not key:
            return
        with self._lock:
            fail_key: Any = (model, key) if model else key
            self._fail_until.pop(fail_key, None)

    def status(self, model: Optional[str] = None) -> List[Dict[str, Any]]:
        now = time.time()
        with self._lock:
            result = []
            for k in self._keys:
                fail_key: Any = (model, k) if model else k
                fail_until = self._fail_until.get(fail_key, 0)
                result.append({
                    "key_masked": k[:8] + "..." + k[-4:] if len(k) > 12 else "***",
                    "available": fail_until <= now,
                    "retry_after": max(0, int(fail_until - now)) if fail_until > now else 0,
                })
            return result


def _is_quota_error(status_code: int, error_code: str = "", message: str = "") -> bool:
    if status_code in _QUOTA_HTTP_STATUS:
        return True
    if error_code in _QUOTA_ERROR_CODES:
        return True
    msg_lower = (message or "").lower()
    for kw in ("quota", "exceed", "rate limit", "throttl", "invalid api key", "unauthorized", "forbidden"):
        if kw in msg_lower:
            return True
    return False


def _is_network_error(e: Exception) -> bool:
    """判断异常是否为网络类错误（连接失败/超时等），用于流式调用重试。

    兼容 dashscope SDK 底层可能抛出的 requests / urllib / socket 异常，
    以及纯内置异常，避免引入额外依赖。
    """
    # 内置网络异常
    if isinstance(e, (ConnectionError, TimeoutError, ConnectionRefusedError, ConnectionResetError, BrokenPipeError)):
        return True
    # 常见第三方网络异常（按需导入，避免硬依赖）
    for exc_type_name in (
        "requests.exceptions.ConnectionError",
        "requests.exceptions.Timeout",
        "requests.exceptions.ReadTimeout",
        "urllib.error.URLError",
        "http.client.RemoteDisconnected",
    ):
        try:
            module_name, _, class_name = exc_type_name.rpartition(".")
            import importlib
            mod = importlib.import_module(module_name)
            exc_type = getattr(mod, class_name, None)
            if exc_type and isinstance(e, exc_type):
                return True
        except Exception:
            continue
    # 兜底：按异常消息关键字判断
    msg = str(e).lower()
    for kw in ("connection", "timed out", "timeout", "network", "unreachable", "reset by peer", "broken pipe", "eof"):
        if kw in msg:
            return True
    return False


def _extract_error_info(response_or_exc) -> Tuple[int, str, str]:
    status_code = 0
    error_code = ""
    message = ""
    if response_or_exc is None:
        return 0, "", ""
    if isinstance(response_or_exc, Exception):
        message = str(response_or_exc)
        if hasattr(response_or_exc, "status_code"):
            try:
                status_code = int(getattr(response_or_exc, "status_code") or 0)
            except (TypeError, ValueError):
                pass
        if hasattr(response_or_exc, "code"):
            error_code = str(getattr(response_or_exc, "code") or "")
        if hasattr(response_or_exc, "message"):
            message = str(getattr(response_or_exc, "message") or message)
    else:
        status_code = getattr(response_or_exc, "status_code", 0) or 0
        if hasattr(response_or_exc, "code"):
            error_code = str(getattr(response_or_exc, "code") or "")
        if hasattr(response_or_exc, "message"):
            message = str(getattr(response_or_exc, "message") or "")
        if hasattr(response_or_exc, "output") and response_or_exc.output:
            out = response_or_exc.output
            if hasattr(out, "code") and out.code:
                error_code = error_code or str(out.code)
            if hasattr(out, "message") and out.message:
                message = message or str(out.message)
    return status_code, error_code, message


# ==================== 公开配置读取 ====================

def _load_all_keys() -> List[str]:
    keys: List[str] = []
    seen = set()

    def _add(val: str):
        for k in val.split(","):
            k = k.strip().strip('"').strip("'")
            if k and k not in seen:
                keys.append(k)
                seen.add(k)

    env_val = os.getenv("DASHSCOPE_API_KEYS", "").strip()
    if env_val:
        _add(env_val)
    else:
        single = os.getenv("DASHSCOPE_API_KEY", "").strip()
        if single:
            _add(single)

    root = _get_project_root()
    for file_path in (root / ".env", root / "api_key.conf"):
        for k in _read_keys_from_file(file_path):
            if k not in seen:
                keys.append(k)
                seen.add(k)
    return keys


def get_model_config(env_var: str, default_value: str) -> str:
    return os.getenv(env_var, default_value).strip()


# ==================== 全局单例 ====================

_ALL_KEYS = _load_all_keys()
_api_key_manager = ApiKeyManager(_ALL_KEYS) if _ALL_KEYS else ApiKeyManager([])

DASHSCOPE_API_KEY = _ALL_KEYS[0] if _ALL_KEYS else ""
DASHSCOPE_API_KEYS = list(_ALL_KEYS)

QWEN_MODEL = get_model_config("QWEN_MODEL", "qwen-flash")
QWEN_VL_MODEL = get_model_config("QWEN_VL_MODEL", "qwen-vl-max")
# VL 模型故障转移顺序（额度用尽自动切换下一个）— 单 Key 多模型轮转
_VL_MODELS_ENV = os.getenv("QWEN_VL_MODELS", "").strip()
QWEN_VL_MODELS = [m.strip() for m in _VL_MODELS_ENV.split(",") if m.strip()] if _VL_MODELS_ENV else [
    QWEN_VL_MODEL,           # qwen-vl-max（最强）
    "qwen-vl-plus",          # qwen-vl-plus（均衡）
    "qwen2.5-vl-72b-instruct",  # 72B 指令版
    "qwen2.5-vl-7b-instruct",   # 7B 轻量版
    "qwen-vl-chat-v1",       # 旧版兜底
]
EMBEDDING_MODEL = get_model_config("EMBEDDING_MODEL", "text-embedding-v2")

_legacy_dashscope_model = os.getenv("DASHSCOPE_MODEL", "").strip()
if _legacy_dashscope_model:
    QWEN_MODEL = _legacy_dashscope_model

# 免费额度模型轮转列表：配置的模型优先，随后依次回退到其它免费模型。
# 可通过环境变量 QWEN_MODELS=model1,model2,model3 覆盖，优先级最高。
def _load_qwen_models() -> List[str]:
    models: List[str] = []
    seen = set()

    def _add(val: str):
        for m in val.split(","):
            m = m.strip()
            if m and m not in seen:
                models.append(m)
                seen.add(m)

    _add(os.getenv("QWEN_MODELS", ""))
    _add(QWEN_MODEL)
    # 可用模型兜底（按可用性从高到低排列；qwen-flash/qwen-turbo 免费额度已耗尽，从列表移除避免无效轮转）
    _add("qwen-plus")
    _add("qwen-max")
    _add("qwen-long")
    # qwen3 开源系列：账户实测可用，作为额外兜底（非流式调用需 enable_thinking=False，已由调用封装自动处理）
    _add("qwen3-32b")
    _add("qwen3-14b")
    _add("qwen3-8b")
    return models

QWEN_MODELS: List[str] = _load_qwen_models()


def get_api_key_manager() -> ApiKeyManager:
    return _api_key_manager


def is_debug_mode() -> bool:
    """判断当前是否为开发/调试模式。

    生产环境应设置 APP_ENV=production 或 DEBUG=0 关闭调试功能。
    - APP_ENV=production → 返回 False（禁用调试接口）
    - DEBUG 环境变量为 1/true/yes/on 时 → 返回 True
    - 其它情况默认视为调试模式（开发便利），生产部署务必显式设置 APP_ENV=production
    """
    env = os.getenv("APP_ENV", "").strip().lower()
    if env == "production":
        return False
    debug = os.getenv("DEBUG", "").strip().lower()
    if debug in ("1", "true", "yes", "on"):
        return True
    if env in ("development", "dev", "staging", "test"):
        return True
    return True


def is_dashscope_available() -> bool:
    return _api_key_manager.key_count > 0


def print_config_status(module_name: str = "AI服务", show_models: bool = True) -> None:
    n = _api_key_manager.key_count
    key_status = f"已配置（{n} 个 Key，支持故障转移）" if n > 0 else "未配置"
    print(f"[{module_name}] API Key: {key_status}")
    if show_models:
        print(f"[{module_name}] 文本模型: {QWEN_MODEL}")
        print(f"[{module_name}] 文本模型轮转: {', '.join(QWEN_MODELS)}")
        print(f"[{module_name}] 视觉模型: {QWEN_VL_MODEL}")
        print(f"[{module_name}] 嵌入模型: {EMBEDDING_MODEL}")


# ==================== 带故障转移的调用封装 ====================

def _import_generation_call():
    import dashscope
    return dashscope.Generation.call


def call_with_failover(call_fn, **call_kwargs):
    """
    通用非流式故障转移封装，可包装任意 dashscope 调用（Generation.call、
    MultiModalConversation.call、TextEmbedding.call 等）。

    支持「多模型 × 多 Key」双重故障转移：
    - 未显式传 model 时，按 QWEN_MODELS 顺序轮转模型（免费额度用尽自动切换下一模型）
    - 每个模型内按 API Key 轮转（单个 Key 额度用尽自动切换下一 Key）
    - 显式传 model 时（如视觉/嵌入模型），仅在指定模型内轮转 Key

    用法:
        from dashscope import MultiModalConversation
        resp = call_with_failover(MultiModalConversation.call, model=..., messages=...)
    """
    last_exc = None
    last_resp = None
    explicit_model = call_kwargs.get("model")
    # 显式指定默认文本模型时视为未指定，使其参与 QWEN_MODELS 免费额度轮转
    # （qwen-plus 额度用尽自动切 qwen-max/qwen-long/qwen3 系列）；
    # 显式指定其它模型（如视觉 QWEN_VL_MODEL）保持锁定不参与轮转。
    if explicit_model and explicit_model == QWEN_MODEL:
        explicit_model = None
    explicit_key = call_kwargs.get("api_key")  # 调用方显式指定的 Key（一经指定全程使用）
    models = [explicit_model] if explicit_model else list(QWEN_MODELS)
    key_count = _api_key_manager.key_count

    for model in models:
        if explicit_model is None:
            call_kwargs["model"] = model
        # qwen3 开源系列：非流式调用必须显式关闭思考模式，否则报 InvalidParameter
        if model.startswith("qwen3-") and "enable_thinking" not in call_kwargs:
            call_kwargs["enable_thinking"] = False
        max_attempts = max(1, key_count)
        for attempt in range(max_attempts):
            api_key = explicit_key or _api_key_manager.get_available_key(model=model if explicit_model is None else None)
            if not api_key:
                break
            call_kwargs["api_key"] = api_key
            try:
                response = call_fn(**call_kwargs)
                status_code, error_code, message = _extract_error_info(response)
                if status_code == 200:
                    _api_key_manager.mark_key_ok(api_key, model=model)
                    return response
                if _is_quota_error(status_code, error_code, message):
                    _api_key_manager.mark_key_failed(
                        api_key, f"HTTP {status_code} {error_code} {message[:80]}", model=model
                    )
                    last_resp = response
                    continue
                return response
            except Exception as e:
                status_code, error_code, message = _extract_error_info(e)
                if _is_quota_error(status_code, error_code, message):
                    _api_key_manager.mark_key_failed(
                        api_key, f"异常 {type(e).__name__}: {message[:80]}", model=model
                    )
                    last_exc = e
                    continue
                raise
        if len(models) > 1:
            print(f"[API Key] 模型 [{model}] 所有 Key 均不可用，尝试下一个模型...")

    if last_exc:
        raise last_exc
    if last_resp is None:
        raise RuntimeError("所有 API Key 均不可用，请检查 DASHSCOPE_API_KEY 或 DASHSCOPE_API_KEYS 环境变量配置")
    return last_resp


def call_stream_with_failover(call_fn, **call_kwargs):
    """
    通用流式故障转移封装，可包装任意支持 stream=True 的 dashscope 调用。

    特性：
    - 多 API Key 故障转移（额度用尽自动切换）
    - 多模型故障转移（未显式传 model 时，免费额度用尽自动切换下一模型）
    - 网络错误自动重试（最多 3 次，指数退避）

    切换 Key/模型 时会 yield {"__failover__": True, "reason": "..."}，
    调用方应清空之前已输出的内容后继续迭代。
    """
    call_kwargs["stream"] = True
    network_retry = 3
    explicit_model = call_kwargs.get("model")
    # 同 call_with_failover：显式指定默认文本模型时视为未指定，参与 QWEN_MODELS 轮转
    if explicit_model and explicit_model == QWEN_MODEL:
        explicit_model = None
    explicit_key = call_kwargs.get("api_key")  # 调用方显式指定的 Key（一经指定全程使用）
    models = [explicit_model] if explicit_model else list(QWEN_MODELS)
    key_count = _api_key_manager.key_count

    for model in models:
        if explicit_model is None:
            call_kwargs["model"] = model
        # qwen3 开源系列：流式调用同样显式关闭思考模式，避免输出思考过程污染对话流
        if model.startswith("qwen3-") and "enable_thinking" not in call_kwargs:
            call_kwargs["enable_thinking"] = False
        max_attempts = max(1, key_count)
        failed_in_model = False
        for attempt in range(max_attempts):
            api_key = explicit_key or _api_key_manager.get_available_key(model=model if explicit_model is None else None)
            if not api_key:
                failed_in_model = True
                break
            call_kwargs["api_key"] = api_key

            for net_retry in range(network_retry + 1):
                try:
                    responses = call_fn(**call_kwargs)
                    for chunk in responses:
                        status_code, error_code, message = _extract_error_info(chunk)
                        if status_code != 200 and _is_quota_error(status_code, error_code, message):
                            _api_key_manager.mark_key_failed(
                                api_key, f"流式 HTTP {status_code} {error_code} {message[:80]}", model=model
                            )
                            failed_in_model = True
                            yield {"__failover__": True, "reason": f"{error_code} {message[:60]}"}
                            break
                        yield chunk
                    else:
                        _api_key_manager.mark_key_ok(api_key, model=model)
                        return
                    break  # 额度问题，跳出网络重试切换到下一个 Key
                except Exception as e:
                    if _is_network_error(e) and net_retry < network_retry:
                        wait = 2 ** net_retry
                        print(f"[API Key] 流式网络错误（{type(e).__name__}），{wait}s 后第 {net_retry+1} 次重试...")
                        import time
                        time.sleep(wait)
                        continue
                    status_code, error_code, message = _extract_error_info(e)
                    if _is_quota_error(status_code, error_code, message):
                        _api_key_manager.mark_key_failed(
                            api_key, f"流式异常 {type(e).__name__}: {message[:80]}", model=model
                        )
                        failed_in_model = True
                        yield {"__failover__": True, "reason": str(e)[:80]}
                        break
                    raise
        if failed_in_model and len(models) > 1:
            print(f"[API Key] 流式模型 [{model}] 所有 Key 均不可用，尝试下一个模型...")

    raise RuntimeError("所有 API Key 均已额度用尽或不可用")


def call_qwen_with_failover(**call_kwargs):
    """封装 dashscope.Generation.call，自动在多个 API Key/模型 之间故障转移（非流式）。"""
    return call_with_failover(_import_generation_call(), **call_kwargs)


def call_qwen_stream_with_failover(**call_kwargs):
    """封装 dashscope.Generation.call，自动在多个 API Key/模型 之间故障转移（流式）。"""
    return call_stream_with_failover(_import_generation_call(), **call_kwargs)


def set_dashscope_api_key_for_embedding():
    """
    为 dashscope 全局设置一个可用的 api_key（供 embedding 等非 Generation 接口使用）。
    返回设置的 key，若没有可用 key 返回 None。
    """
    import dashscope
    key = _api_key_manager.get_available_key()
    if key:
        dashscope.api_key = key
    return key


# ==================== 通用限流器（滑动窗口） ====================

class RateLimiter:
    """
    进程内滑动窗口限流器（线程安全）。

    按 key（默认客户端 IP）在 period 秒内最多允许 max_calls 次调用。
    用于保护 AI/TTS/ASR 等成本敏感接口，防止被刷导致免费额度耗尽。
    """

    def __init__(self, max_calls: int, period: float = 60.0):
        self._max_calls = max(max_calls, 1)
        self._period = max(period, 1.0)
        self._hits: Dict[str, List[float]] = {}
        self._lock = threading.Lock()
        self._last_cleanup = time.time()

    def check(self, key: str) -> Tuple[bool, float]:
        """
        返回 (是否允许, 距可重试剩余秒数)。允许时该调用会计入窗口。
        """
        with self._lock:
            now = time.time()
            self._cleanup(now)
            bucket = self._hits.setdefault(key, [])
            bucket[:] = [t for t in bucket if now - t < self._period]
            if len(bucket) >= self._max_calls:
                retry_after = max(0.0, self._period - (now - bucket[0]))
                return False, retry_after
            bucket.append(now)
            return True, 0.0

    def _cleanup(self, now: float) -> None:
        """每 10 秒清理一次过期桶，防止内存无限增长（原 60s 在高峰期内存可能膨胀）。"""
        if now - self._last_cleanup < 10:
            return
        self._last_cleanup = now
        expired = [
            k for k, v in self._hits.items()
            if not v or now - v[-1] >= self._period
        ]
        for k in expired:
            self._hits.pop(k, None)


# 限流规则：{路径前缀: (窗口内最大次数, 窗口秒数)}，可按环境变量 RATE_LIMIT_RULES 覆盖
# 例如：RATE_LIMIT_RULES=/tts:5:60,/treehole/chat:20:60
_DEFAULT_RATE_LIMIT_RULES: Dict[str, Tuple[int, float]] = {
    "/login": (5, 60),                 # 登录接口（防暴力破解，每分钟5次）
    "/register": (3, 60),              # 注册接口（防批量注册）
    "/treehole/chat": (10, 60),          # 树洞倾诉 AI（流式/非流式）
    "/tts": (10, 60),                    # 语音合成
    "/asr": (10, 60),                    # 语音识别
    "/api/asr": (10, 60),                # 语音识别（旧路径 /api/asr 兼容入口）
    "/photo_search": (10, 60),           # 拍照搜题（视觉大模型）
    "/coach/plan/ai": (10, 60),          # AI 升学规划
    "/coach/resume/opt": (10, 60),       # AI 简历优化
    "/coach/chat/interpersonal": (10, 60),  # 人际沟通 AI
    "/coach/interpersonal/phrase-styles": (10, 60),  # AI 话术风格生成器
    "/coach/plan/personality_test": (10, 60),  # 人格测试 AI 分析
    "/archive/refresh": (10, 60),        # 档案 AI 刷新分析
    "/interest/recommend": (20, 60),     # 兴趣推荐
    "/treehole/ai_test": (2, 60),        # AI 连通性自检（调试用，严格限流）
}


def _load_rate_limit_rules() -> Dict[str, Tuple[int, float]]:
    rules = dict(_DEFAULT_RATE_LIMIT_RULES)
    env = os.getenv("RATE_LIMIT_RULES", "").strip()
    if env:
        try:
            for part in env.split(","):
                part = part.strip()
                if not part:
                    continue
                seg = part.split(":")
                if len(seg) != 3:
                    continue
                prefix, max_calls, period = seg[0].strip(), int(seg[1]), float(seg[2])
                if prefix and max_calls > 0 and period > 0:
                    rules[prefix] = (max_calls, period)
        except ValueError:
            print("[限流] RATE_LIMIT_RULES 环境变量格式错误，使用默认规则")
    return rules


try:
    from fastapi import Request
    from fastapi.responses import JSONResponse
    from starlette.middleware.base import BaseHTTPMiddleware
    _FASTAPI_AVAILABLE = True
except Exception:  # 非 Web 环境（脚本导入 ai_config 时）不阻塞
    Request = None  # type: ignore
    JSONResponse = None  # type: ignore
    BaseHTTPMiddleware = None  # type: ignore
    _FASTAPI_AVAILABLE = False


class RateLimitMiddleware:
    """
    按路径前缀对 AI/TTS/ASR 等成本敏感接口进行客户端 IP 限流。

    特性：
    - 优先读取 X-Forwarded-For 取真实客户端 IP（公网反代场景）
    - 命中规则返回 429 + Retry-After
    - 另设全局 IP 上限，防止单个 IP 高并发打满所有接口
    - 支持进程内多 worker 之外的简单限流（适合单进程 uvicorn 部署）
    """
    GLOBAL_PER_MIN = max(1, int(os.getenv("RATE_LIMIT_GLOBAL_PER_MIN", "300")))

    def __init__(self, app, rules: Optional[Dict[str, Tuple[int, float]]] = None):
        if BaseHTTPMiddleware is None:
            raise RuntimeError("fastapi/starlette 未安装，无法使用 RateLimitMiddleware")
        self._app = app
        self._rules = rules if rules is not None else _load_rate_limit_rules()
        self._limiters: Dict[str, RateLimiter] = {}
        self._global_limiter = RateLimiter(self.GLOBAL_PER_MIN, 60.0)

    def _client_key(self, request) -> str:
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip() or "unknown"
        if request.client:
            return request.client.host
        return "unknown"

    def _match_rule(self, path: str) -> Optional[Tuple[str, Tuple[int, float]]]:
        best = None
        for prefix, rule in self._rules.items():
            if path.startswith(prefix):
                if best is None or len(prefix) > len(best[0]):
                    best = (prefix, rule)
        return best

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        path = scope.get("path", "")
        rule = self._match_rule(path)
        if rule is None:
            await self._app(scope, receive, send)
            return
        # 构造最小 Request 上下文用于取 IP
        request = Request(scope)
        ip = self._client_key(request)
        prefix, (max_calls, period) = rule
        limiter = self._limiters.get(prefix)
        if limiter is None:
            limiter = RateLimiter(max_calls, period)
            self._limiters[prefix] = limiter
        allowed, retry_after = limiter.check(f"{ip}|{prefix}")
        if not allowed:
            response = JSONResponse(
                status_code=429,
                content={"detail": f"操作过于频繁，请 {int(retry_after) + 1} 秒后再试"},
                headers={"Retry-After": str(int(retry_after) + 1)},
            )
            await response(scope, receive, send)
            return
        # 全局 IP 上限兜底
        g_allowed, _ = self._global_limiter.check(ip)
        if not g_allowed:
            response = JSONResponse(
                status_code=429,
                content={"detail": "访问过于频繁，请稍后再试"},
            )
            await response(scope, receive, send)
            return
        await self._app(scope, receive, send)
