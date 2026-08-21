"""
安全配置模块 - 处理CORS、认证、加密等安全相关配置
"""

import os
import re
import hmac
import hashlib
from cryptography.fernet import Fernet

# 尝试从 .env 文件加载环境变量
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# 加密密钥（必须通过环境变量 ENCRYPTION_KEY 注入，禁止硬编码默认值）
ENCRYPTION_KEY = os.getenv("ENCRYPTION_KEY")
if not ENCRYPTION_KEY:
    raise RuntimeError(
        "环境变量 ENCRYPTION_KEY 未设置！"
        "请使用 Fernet.generate_key() 生成 32 字节 URL-safe base64 密钥并设置到环境变量。"
    )

_fernet = Fernet(ENCRYPTION_KEY.encode())

# 密码哈希（直接使用 bcrypt 库，避免 passlib 与 bcrypt 5.x 的兼容性问题）
import bcrypt as _bcrypt_lib


def encrypt_text(plaintext: str) -> str:
    """使用Fernet对称加密文本"""
    return _fernet.encrypt(plaintext.encode()).decode()


def decrypt_text(ciphertext: str) -> str:
    """使用Fernet对称解密文本，兼容旧版Base64明文数据"""
    try:
        return _fernet.decrypt(ciphertext.encode()).decode()
    except Exception:
        # 兼容旧数据：如果Fernet解密失败，尝试Base64解码（向后兼容）
        import base64
        try:
            return base64.b64decode(ciphertext).decode()
        except Exception:
            return ciphertext  # 无法解密时返回原文


def hash_password(password: str) -> str:
    """使用bcrypt对密码进行哈希"""
    return _bcrypt_lib.hashpw(password.encode("utf-8"), _bcrypt_lib.gensalt()).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """验证密码，仅支持 bcrypt 哈希"""
    # 拒绝旧版 SHA256 哈希，强制用户重置密码
    if is_legacy_password_hash(hashed_password):
        return False
    # bcrypt 验证
    try:
        return _bcrypt_lib.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
    except Exception:
        return False


def is_legacy_password_hash(hashed_password: str) -> bool:
    """判断是否为旧版SHA256哈希（64位十六进制字符串）"""
    return (
        isinstance(hashed_password, str)
        and len(hashed_password) == 64
        and re.fullmatch(r"[0-9a-fA-F]{64}", hashed_password) is not None
    )


def get_cors_origins():
    """
    获取允许的CORS来源列表
    生产环境应从环境变量或配置文件读取，禁止使用 ["*"]
    """
    # 从环境变量读取允许的域名列表
    cors_env = os.getenv("CORS_ORIGINS", "")

    if cors_env:
        # 支持逗号分隔的多个域名
        origins = [origin.strip() for origin in cors_env.split(",") if origin.strip()]
        if origins:
            return origins

    # 开发环境默认允许本地访问
    return [
        "http://localhost:8080",
        "http://localhost:8081",
        "http://127.0.0.1:8080",
        "http://127.0.0.1:8081",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]
