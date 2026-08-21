# -*- coding: utf-8 -*-
"""
心灵伙伴 - TTS 语音合成服务
包含：Edge TTS、CosyVoice、缓存管理、文本清理等
"""
import os
import re
import json
import uuid
import time
import hashlib
import asyncio
from pathlib import Path

from ai_config import DASHSCOPE_API_KEY

# ==================== TTS 配置 ====================
COSYVOICE_VOICE = os.getenv("COSYVOICE_VOICE", "longanrou_v3")
print(f"[TTS] 当前 CosyVoice 音色: {COSYVOICE_VOICE}")

EDGE_TTS_VOICE = os.getenv("EDGE_TTS_VOICE", "zh-CN-XiaoxiaoNeural")
EDGE_TTS_RATE = os.getenv("EDGE_TTS_RATE", "-10%")
EDGE_TTS_PITCH = os.getenv("EDGE_TTS_PITCH", "+2Hz")

# 内存缓存
_TTS_CACHE: dict = {}
_TTS_CACHE_MAX = 200

# 磁盘缓存
# __file__ 在 xinlinghuoban/tts_service.py，需要向上一级到 python/ 目录
TTS_CACHE_DIR = Path(os.getenv("TTS_CACHE_DIR", str(Path(__file__).resolve().parent.parent / "tts_cache")))
TTS_CACHE_DIR.mkdir(parents=True, exist_ok=True)


def _tts_cache_key(text: str, voice: str) -> str:
    h = hashlib.sha256(f"{voice}::{text}".encode("utf-8")).hexdigest()
    return h


def clean_tts_text(text: str) -> str:
    """清理文本，移除 Markdown、emoji、引用编号等，让 TTS 更连贯自然"""
    text = re.sub(r"\[\d+\]", "", text)
    # 先去掉链接，避免域名中的点被误转为句号
    text = re.sub(r"https?://\S+", "", text)
    # 换行转为句号停顿，避免语句被生硬拼接
    text = re.sub(r"[\r\n]+", "。", text)
    # 去掉列表符号/引用符号等装饰字符
    text = re.sub(r"[•·◦▪‣*>#|`~]", "", text)
    # 去掉成对的 Markdown 括号类符号，保留内部文字
    text = re.sub(r"[*_\[\](){}]", "", text)
    # 去掉句首的列表序号 "1. / 1、/ 一、"，避免把序号读出来
    text = re.sub(r"(^|。)\s*(?:\d+[.、)]|[一二三四五六七八九十]+[、.])\s*", r"\1", text)
    text = re.sub(r"[\U0001F600-\U0001F64F\U0001F300-\U0001F5FF\U0001F680-\U0001F6FF\U0001F1E0-\U0001F1FF\U00002702-\U000027B0\U000024C2-\U000024E9\U0001F004-\U0001F0CF\U0001F170-\U0001F251]+", "", text)
    text = text.replace(',', '，').replace('?', '？').replace('!', '！').replace(';', '；')
    # 英文句号仅在非数字场景转为中文句号，避免破坏小数/版本号
    text = re.sub(r"(?<![0-9a-zA-Z])\.(?![0-9a-zA-Z])", "。", text)
    text = re.sub(r"，+", "，", text)
    text = re.sub(r"。+", "。", text)
    text = re.sub(r"！+", "！", text)
    text = re.sub(r"？+", "？", text)
    text = re.sub(r"[\x00-\x08\x0b-\x0c\x0e-\x1f]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    # 清理标点相邻产生的冗余（如"。，"）
    text = re.sub(r"[。，！？；]{2,}", lambda m: m.group(0)[-1], text)
    return text


def _edge_tts_synthesize_sync(text: str, voice: str, rate: str, pitch: str) -> bytes:
    """同步版：使用 Edge TTS 合成"""
    try:
        import edge_tts
    except ImportError:
        raise RuntimeError("edge-tts 未安装")

    async def _run():
        communicate = edge_tts.Communicate(
            text=text,
            voice=voice,
            rate=rate,
            pitch=pitch,
        )
        buf = bytearray()
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio":
                buf.extend(chunk["data"])
        return bytes(buf)

    try:
        return asyncio.run(_run())
    except RuntimeError:
        loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
            return loop.run_until_complete(_run())
        finally:
            loop.close()


async def _edge_tts_stream_async(text: str, voice: str, rate: str, pitch: str):
    """异步流式生成：边合成边返回"""
    try:
        import edge_tts
    except ImportError:
        raise RuntimeError("edge-tts 未安装")

    communicate = edge_tts.Communicate(
        text=text,
        voice=voice,
        rate=rate,
        pitch=pitch,
    )
    async for chunk in communicate.stream():
        if chunk.get("type") == "audio":
            yield chunk["data"]


def _synthesize_with_fallback(text: str, voice_hint: str = "") -> bytes:
    """使用 Edge TTS 合成语音"""
    errors = []
    voice = EDGE_TTS_VOICE if not voice_hint else voice_hint
    for attempt in range(2):
        try:
            return _edge_tts_synthesize_sync(text, voice, EDGE_TTS_RATE, EDGE_TTS_PITCH)
        except Exception as e:
            err = f"edge-tts attempt {attempt+1}: {e}"
            print(f"[TTS] {err}")
            errors.append(err)
            time.sleep(0.3)

    raise RuntimeError("; ".join(errors) or "TTS 合成失败")


def _audio_response(audio: bytes):
    from fastapi.responses import Response
    return Response(
        content=audio,
        media_type="audio/mpeg",
        headers={
            "Content-Disposition": "inline",
            "Cache-Control": "public, max-age=86400",
            "X-TTS-Engine": "edge-tts",
        },
    )


def _put_cache(key: str, audio: bytes) -> None:
    if len(_TTS_CACHE) >= _TTS_CACHE_MAX:
        for k in list(_TTS_CACHE.keys())[:_TTS_CACHE_MAX // 2]:
            _TTS_CACHE.pop(k, None)
    _TTS_CACHE[key] = audio
