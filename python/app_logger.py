"""
结构化日志模块
- 同时输出到控制台（带颜色）和轮转文件（logs/app.log，最大 10MB，保留 5 个备份）
- 默认级别 INFO，可通过环境变量 LOG_LEVEL 配置
"""

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

# 日志目录：python/ 的父目录下的 logs/
LOGS_DIR = Path(__file__).resolve().parent.parent / "logs"

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"

# ANSI 颜色映射
_LEVEL_COLORS = {
    "DEBUG": "\033[36m",     # 青色
    "INFO": "\033[32m",      # 绿色
    "WARNING": "\033[33m",   # 黄色
    "ERROR": "\033[31m",     # 红色
    "CRITICAL": "\033[35m",  # 紫色
}
_RESET = "\033[0m"


class _ColorFormatter(logging.Formatter):
    """为控制台输出添加 ANSI 颜色"""

    def format(self, record: logging.LogRecord) -> str:
        msg = super().format(record)
        color = _LEVEL_COLORS.get(record.levelname, "")
        if color and _supports_color():
            return f"{color}{msg}{_RESET}"
        return msg


def _supports_color() -> bool:
    """判断当前终端是否支持颜色输出"""
    if os.environ.get("NO_COLOR"):
        return False
    if not hasattr(sys.stderr, "isatty") or not sys.stderr.isatty():
        return False
    return True


def _get_log_level() -> int:
    """从环境变量 LOG_LEVEL 读取日志级别"""
    level_name = os.environ.get("LOG_LEVEL", "INFO").upper()
    return getattr(logging, level_name, logging.INFO)


def get_logger(name: str) -> logging.Logger:
    """
    返回一个配置好的 logger。
    - 输出到控制台（带颜色）
    - 输出到轮转文件 logs/app.log（最大 10MB，保留 5 个备份）
    """
    logger = logging.getLogger(name)

    # 避免重复添加 handler
    if logger.handlers:
        return logger

    level = _get_log_level()
    logger.setLevel(level)

    formatter = logging.Formatter(LOG_FORMAT)
    color_formatter = _ColorFormatter(LOG_FORMAT)

    # 确保 logs/ 目录存在
    LOGS_DIR.mkdir(parents=True, exist_ok=True)

    # 轮转文件 handler
    file_handler = RotatingFileHandler(
        LOGS_DIR / "app.log",
        maxBytes=10 * 1024 * 1024,  # 10MB
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    # 控制台 handler
    console_handler = logging.StreamHandler(sys.stderr)
    console_handler.setLevel(level)
    console_handler.setFormatter(color_formatter)
    logger.addHandler(console_handler)

    return logger


def setup_all_loggers() -> None:
    """
    配置根 logger，使所有未单独配置的模块也使用统一的日志格式。
    应在应用启动时调用一次。
    """
    root = logging.getLogger()
    if root.handlers:
        return

    level = _get_log_level()
    root.setLevel(level)

    formatter = logging.Formatter(LOG_FORMAT)
    color_formatter = _ColorFormatter(LOG_FORMAT)

    LOGS_DIR.mkdir(parents=True, exist_ok=True)

    file_handler = RotatingFileHandler(
        LOGS_DIR / "app.log",
        maxBytes=10 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    console_handler = logging.StreamHandler(sys.stderr)
    console_handler.setLevel(level)
    console_handler.setFormatter(color_formatter)
    root.addHandler(console_handler)
