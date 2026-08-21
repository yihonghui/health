# -*- coding: utf-8 -*-
"""测试配置 - 设置环境变量和共享 fixture"""
import os
import sys
from pathlib import Path

# 确保环境变量在导入 app 之前设置
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-for-testing-only")
os.environ.setdefault("ENCRYPTION_KEY", "dGVzdC1lbmNyeXB0aW9uLWtleS0xMjM0NTY3OA==")
os.environ.setdefault("QWEN_MODEL", "qwen-flash")

# 将 python/ 目录加入路径
_py_dir = Path(__file__).resolve().parent
if str(_py_dir) not in sys.path:
    sys.path.insert(0, str(_py_dir))
