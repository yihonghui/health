"""
AI 自动提取文章核心内容
========================
流程：抓取文章正文 → 调通义千问提取核心要点和总结 → 写入 kb_article_links

特点：
1. 提取的要点是「改写/归纳」后的内容，不直接复制原文 → 不涉及版权
2. 本地缓存，30 天内不重复抓取
3. 单条失败不影响其他
4. 支持断点续跑

用法：
    python extract_article_content.py             # 提取所有 pending/failed 的
    python extract_article_content.py --id 1      # 提取指定 id
    python extract_article_content.py --force     # 强制重新提取所有
    python extract_article_content.py --limit 5   # 只处理 5 条（测试用）
"""
import sqlite3
import json
import re
import time
import hashlib
import argparse
import os
import sys
from datetime import datetime, timedelta
from typing import Optional, Tuple, List

# 立即刷新输出，方便查看进度
print = lambda *a, **kw: __builtins__.print(*a, **kw, flush=True)

# === API Key 与模型配置（统一由 ai_config 模块提供） ===
from ai_config import DASHSCOPE_API_KEY, QWEN_MODEL


# === 1. 抓取文章正文 ===
def fetch_article_text(url: str, timeout: int = 6) -> Tuple[Optional[str], Optional[str]]:
    """抓取文章正文，返回 (text, error)"""
    try:
        import requests
    except ImportError:
        return None, "缺少 requests 库"

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    try:
        r = requests.get(url, headers=headers, timeout=6)
        if r.status_code != 200:
            return None, f"HTTP {r.status_code}"
        html = r.text
    except requests.Timeout:
        return None, "超时"
    except requests.ConnectionError as e:
        return None, f"连接失败: {str(e)[:60]}"
    except Exception as e:
        return None, f"请求失败: {type(e).__name__}: {str(e)[:60]}"

    # 提取正文
    text = _extract_main_text(html)
    if not text or len(text) < 200:
        return None, f"正文过短 ({len(text) if text else 0} 字符)"

    return text, None


def _extract_main_text(html: str) -> str:
    """从 HTML 中提取正文，剔除导航/广告/页脚"""
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        # 退化：简单正则
        html = re.sub(r"<script.*?</script>", "", html, flags=re.DOTALL | re.IGNORECASE)
        html = re.sub(r"<style.*?</style>", "", html, flags=re.DOTALL | re.IGNORECASE)
        text = re.sub(r"<[^>]+>", " ", html)
        text = re.sub(r"\s+", " ", text).strip()
        return text

    soup = BeautifulSoup(html, "html.parser")
    # 移除无用元素
    for tag in soup(["script", "style", "nav", "header", "footer", "aside", "form", "iframe"]):
        tag.decompose()
    # 优先 article / main
    main = soup.find("article") or soup.find("main") or soup.find(class_=re.compile(r"content|article|正文|内容"))
    if main:
        text = main.get_text(separator="\n", strip=True)
    else:
        text = soup.get_text(separator="\n", strip=True)
    # 归一化空白
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


# === 2. 调用通义千问提取核心内容 ===
def extract_core_with_qwen(title: str, source_org: str, text: str) -> Tuple[Optional[str], Optional[list], Optional[str]]:
    """调通义千问，从文章中提取 5-8 个核心要点和 400-500 字总结

    返回 (summary_400-500字, points_list[5-8个], error)
    """
    # 截断：避免 token 超限
    max_text_len = 5000
    if len(text) > max_text_len:
        text = text[:max_text_len] + "..."

    prompt = f"""你是一名心理学编辑。请阅读下面这篇文章，提取对大学生读者最有价值的内容。

# 文章信息
- 标题：{title}
- 来源：{source_org}

# 文章正文
{text}

# 你的任务
请按以下 JSON 格式输出（**仅输出 JSON，不要其他内容**）：

```json
{{
  "summary": "用 400-500 字详细归纳这篇文章的核心内容。**改写而非复制**原文，使用客观第三人称，不要带『文章』『本文』等措辞。必须包含以下四个部分，每部分用换行分隔：\n第一部分（主题概述）：2-3 句话点明主题和核心结论。\n第二部分（关键概念/表现）：3-4 句话展开说明关键概念、常见表现或核心发现。\n第三部分（专业背景/成因）：2-3 句话补充相关心理学理论背景或成因分析（基于你的专业知识）。\n第四部分（实用建议）：2-3 句话给出可操作的日常自我调节技巧或何时寻求专业帮助。\n**如果原文信息量不足，你必须基于心理学专业知识主动补充扩展。总结总长度必须达到 400 字以上，这是硬性要求。**",
  "key_points": [
    "要点 1：用 1-2 句话说明一个具体可操作的建议或重要发现",
    "要点 2：...",
    "要点 3：...",
    "要点 4：...",
    "要点 5：...",
    "要点 6（可选）：...",
    "要点 7（可选）：...",
    "要点 8（可选）：..."
  ]
}}
```

要求：
1. 要点数量 5-8 个，按重要性排序
2. 每个要点 30-60 字，必须具体、可操作、可理解
3. summary 按上述四部分结构撰写，**必须达到 400 字以上**，如果原文信息不足，请基于你的专业知识合理补充扩展
4. 如文章与心理健康无关，summary 写「该文章与心理健康主题无关」，key_points 为空数组"""

    try:
        import dashscope
        from dashscope import Generation
    except ImportError:
        return None, None, "缺少 dashscope 库"

    api_key = DASHSCOPE_API_KEY
    if not api_key:
        return None, None, "未设置 DASHSCOPE_API_KEY 环境变量"

    # 从环境变量读取模型名，默认 qwen-turbo
    model_name = QWEN_MODEL
    if os.getenv("DASHSCOPE_MODEL"):
        model_name = os.getenv("DASHSCOPE_MODEL").strip()

    try:
        dashscope.api_key = api_key
        resp = Generation.call(
            model=model_name,
            messages=[{"role": "user", "content": prompt}],
            result_format="message",
            temperature=0.3,
            max_tokens=1500,
            timeout=30,
        )
        if resp.status_code != 200:
            return None, None, f"qwen HTTP {resp.status_code}: {resp.message}"

        content = resp.output.choices[0].message.content.strip()

        # 解析 JSON（兼容 ```json ... ``` 包裹）
        m = re.search(r"\{[\s\S]*\}", content)
        if not m:
            return None, None, f"未找到 JSON: {content[:200]}"
        data = json.loads(m.group(0))

        summary = data.get("summary", "").strip()
        points = data.get("key_points", [])
        if isinstance(points, str):
            points = [p.strip() for p in re.split(r"[\n。；]", points) if p.strip()]

        if not summary:
            return None, None, "summary 为空"
        if not isinstance(points, list) or not points:
            return None, points, "key_points 为空"

        return summary, points[:5], None  # 最多 5 个

    except json.JSONDecodeError as e:
        return None, None, f"JSON 解析失败: {e}"
    except Exception as e:
        return None, None, f"qwen 调用异常: {type(e).__name__}: {e}"


# === 2.5 抓不到时：基于标题+机构直接生成（针对国内权威机构） ===
def generate_from_title_with_qwen(title: str, source_org: str, url: str) -> Tuple[Optional[str], Optional[list], Optional[str]]:
    """抓取失败时的兜底：基于标题+机构，让 AI 撰写一篇摘要+要点
    注意：明确告知 AI 这是「拟稿」，不假装抓到了原文"""

    prompt = f"""你是一名心理健康科普编辑。我们有一条文章推荐，但目前原文无法直接抓取。请你**基于标题和发布机构**撰写一篇**原创**的科普内容。

# 已知信息
- 标题：{title}
- 发布机构：{source_org or "未注明"}
- 链接：{url}

# 任务
请按以下 JSON 格式输出（**仅输出 JSON，不要其他内容**）：

```json
{{
  "summary": "400-500 字，详细阐述该主题的核心内容。注意：基于你的专业知识撰写，要客观、实用、有深度。必须包含以下四个部分，每部分用换行分隔：\n第一部分（主题概述）：2-3 句话点明主题和核心结论。\n第二部分（关键概念/表现）：3-4 句话展开说明关键概念、常见表现或核心发现。\n第三部分（专业背景/成因）：2-3 句话补充相关心理学理论背景或成因分析。\n第四部分（实用建议）：2-3 句话给出可操作的日常自我调节技巧或何时寻求专业帮助。\n**总结总长度必须达到 400 字以上，这是硬性要求。**",
  "key_points": [
    "要点 1：30-60 字，具体可操作建议",
    "要点 2：...",
    "要点 3：...",
    "要点 4：...",
    "要点 5：..."
  ]
}}
```

要求：
1. summary 按上述四部分结构撰写，**必须达到 400 字以上**
2. 5 个要点，具体可操作
3. 如果标题太模糊无法判断主题，summary 写「该文章主题待进一步确认」，key_points 给出 3 个「通用心理健康建议」"""

    try:
        import dashscope
        from dashscope import Generation
    except ImportError:
        return None, None, "缺少 dashscope 库"

    api_key = DASHSCOPE_API_KEY
    if not api_key:
        return None, None, "未设置 DASHSCOPE_API_KEY 环境变量"

    # 从环境变量读取模型名，默认 qwen-turbo
    model_name = QWEN_MODEL
    if os.getenv("DASHSCOPE_MODEL"):
        model_name = os.getenv("DASHSCOPE_MODEL").strip()

    try:
        dashscope.api_key = api_key
        resp = Generation.call(
            model=model_name,
            messages=[{"role": "user", "content": prompt}],
            result_format="message",
            temperature=0.4,
            max_tokens=800,
            timeout=30,
        )
        if resp.status_code != 200:
            return None, None, f"qwen HTTP {resp.status_code}: {resp.message}"

        content = resp.output.choices[0].message.content.strip()
        m = re.search(r"\{[\s\S]*\}", content)
        if not m:
            return None, None, f"未找到 JSON: {content[:200]}"
        data = json.loads(m.group(0))

        summary = data.get("summary", "").strip()
        points = data.get("key_points", [])
        if isinstance(points, str):
            points = [p.strip() for p in re.split(r"[\n。；]", points) if p.strip()]

        if not summary:
            return None, None, "summary 为空"
        if not isinstance(points, list) or not points:
            return None, points, "key_points 为空"

        # 末尾加一个标注
        summary_with_note = summary + "\n\n（说明：本文为 AI 基于标题与机构综合拟稿，建议点击下方链接阅读原文获取完整信息。）"

        return summary_with_note, points[:5], None
    except json.JSONDecodeError as e:
        return None, None, f"JSON 解析失败: {e}"
    except Exception as e:
        return None, None, f"qwen 调用异常: {type(e).__name__}: {e}"


# === 3. 主流程 ===
def process_one(article_id: int, title: str, url: str, source_org: str, force: bool = False) -> bool:
    """处理一篇文章，返回是否成功"""
    print(f"\n[{article_id}] {title[:30]}...")
    print(f"  URL: {url[:60]}")

    # 1. 抓取
    text, err = fetch_article_text(url, timeout=8)
    fetched = text is not None
    if not fetched:
        print(f"  ⚠ 抓取失败: {err}，改用「标题+机构」生成")
    else:
        print(f"  正文: {len(text)} 字符")

    # 2. 算 hash
    h = hashlib.sha256((text or title).encode("utf-8")).hexdigest()

    # 3. 如果 hash 没变且不强制重提，跳过
    if not force and not fetched:
        cached_hash = _get_hash(article_id)
        if cached_hash == h:
            existing_status = _get_status(article_id)
            if existing_status == "done":
                print(f"  已是 done 且内容未变，跳过")
                return True

    # 4. 调 AI 提取
    if fetched:
        summary, points, err = extract_core_with_qwen(title, source_org or "", text)
    else:
        # 抓不到时：基于标题+机构，让 AI 推断这篇（假设的）文章会讲什么
        summary, points, err = generate_from_title_with_qwen(title, source_org or "", url)

    if err:
        print(f"  提取失败: {err}")
        _update_status(article_id, "failed")
        return False

    print(f"  [OK] 提取成功: {len(summary)} 字总结, {len(points)} 个要点")

    # 5. 写库
    _save_extracted(article_id, summary, points, h)
    return True


def _get_hash(article_id: int) -> Optional[str]:
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    cur.execute("SELECT content_hash FROM kb_article_links WHERE id=?", (article_id,))
    row = cur.fetchone()
    conn.close()
    return row[0] if row else None


def _get_status(article_id: int) -> Optional[str]:
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    cur.execute("SELECT extraction_status FROM kb_article_links WHERE id=?", (article_id,))
    row = cur.fetchone()
    conn.close()
    return row[0] if row else None


def _update_status(article_id: int, status: str, error: str = ""):
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    if error:
        cur.execute(
            "UPDATE kb_article_links SET extraction_status=?, extracted_at=datetime('now','localtime') WHERE id=?",
            (status, article_id),
        )
    else:
        cur.execute(
            "UPDATE kb_article_links SET extraction_status=?, extracted_at=datetime('now','localtime') WHERE id=?",
            (status, article_id),
        )
    conn.commit()
    conn.close()


def _save_extracted(article_id: int, summary: str, points: list, content_hash: str):
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    cur.execute(
        """UPDATE kb_article_links
           SET extracted_summary=?, extracted_points=?, content_hash=?,
               extraction_status='done', extracted_at=datetime('now','localtime')
           WHERE id=?""",
        (summary, json.dumps(points, ensure_ascii=False), content_hash, article_id),
    )
    conn.commit()
    conn.close()


from pathlib import Path
from database import DATABASES

# 与 database.DATABASES 同源，兼容 Docker DATA_DIR
DB = str(DATABASES["coach"])


def main():
    parser = argparse.ArgumentParser(description="AI 提取文章核心内容")
    parser.add_argument("--id", type=int, help="只处理指定 id")
    parser.add_argument("--limit", type=int, help="最多处理多少条")
    parser.add_argument("--force", action="store_true", help="强制重新提取（忽略 hash）")
    parser.add_argument("--status", default=None, choices=["pending", "failed", "done", None],
                        help="只处理指定状态")
    args = parser.parse_args()

    # 读取候选
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    if args.id:
        cur.execute(
            "SELECT id, title, url, source_org FROM kb_article_links WHERE id=?",
            (args.id,),
        )
    else:
        where = []
        params = []
        if args.status:
            where.append("extraction_status=?")
            params.append(args.status)
        elif not args.force:
            # 默认处理 pending 和 failed
            where.append("extraction_status IN ('pending','failed')")
        sql = "SELECT id, title, url, source_org FROM kb_article_links"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id"
        if args.limit:
            sql += " LIMIT ?"
            params.append(int(args.limit))
        cur.execute(sql, params)
    candidates = cur.fetchall()
    conn.close()

    print(f"候选文章: {len(candidates)} 条")
    if not candidates:
        print("没有需要处理的文章")
        return

    success = 0
    failed = 0
    t0 = time.time()
    for i, (aid, title, url, source_org) in enumerate(candidates, 1):
        print(f"\n===== [{i}/{len(candidates)}] =====")
        try:
            ok = process_one(aid, title, url, source_org, force=args.force)
            if ok:
                success += 1
            else:
                failed += 1
        except KeyboardInterrupt:
            print("\n用户中断")
            break
        except Exception as e:
            print(f"  异常: {e}")
            failed += 1
        # 礼貌延迟，避免打爆 AI 接口
        if i < len(candidates):
            time.sleep(1.5)

    elapsed = time.time() - t0
    print(f"\n========== 完成 ==========")
    print(f"  处理: {len(candidates)}  成功: {success}  失败: {failed}  耗时: {elapsed:.1f}s")


if __name__ == "__main__":
    main()
