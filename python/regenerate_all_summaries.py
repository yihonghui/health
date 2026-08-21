"""重新生成所有字数不足的总结（psychology_kb + kb_article_links）"""
import sqlite3
import sys
import os
import json
import re
sys.path.insert(0, os.path.dirname(__file__))

import requests

# 统一配置由 ai_config 模块提供
from ai_config import DASHSCOPE_API_KEY, QWEN_MODEL

DB_PATH = r'd:\qingting\huang\qingtingshiwu\qingting\huang\coach.db'

def call_qwen(prompt, timeout=120):
    api_key = DASHSCOPE_API_KEY
    if not api_key:
        return None, None, "未设置API Key"

    model_name = QWEN_MODEL

    url = "https://dashscope.aliyuncs.com/api/v1/services/aigc/text-generation/generation"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    body = {
        "model": model_name,
        "input": {
            "messages": [{"role": "user", "content": prompt}]
        },
        "parameters": {
            "temperature": 0.4,
            "max_tokens": 800,
            "result_format": "message"
        }
    }
    
    try:
        resp = requests.post(url, headers=headers, json=body, timeout=timeout)
        if resp.status_code != 200:
            return None, None, f"HTTP {resp.status_code}: {resp.text[:200]}"
        result = resp.json()
        choices = result.get("output", {}).get("choices", [])
        if not choices:
            return None, None, f"无choices: {result}"
        content = choices[0].get("message", {}).get("content", "").strip()
        if not content:
            return None, None, "response内容为空"
        
        m = re.search(r"\{[\s\S]*\}", content)
        if not m:
            return None, None, f"未找到JSON: {content[:200]}"
        data = json.loads(m.group(0))
        summary = data.get("summary", "").strip()
        points = data.get("key_points", [])
        if isinstance(points, str):
            points = [p.strip() for p in re.split(r"[\n。；]", points) if p.strip()]
        if not summary:
            return None, None, "summary为空"
        return summary, points, None
    except Exception as e:
        return None, None, f"API异常: {e}"

def generate_kb_summary(title, content):
    """为psychology_kb生成总结"""
    if content and len(content) > 100:
        prompt = f"""你是一名心理学编辑。请阅读下面这篇文章，提取对大学生读者最有价值的内容。

# 文章信息
标题：{title}

# 文章正文
{content}

# 任务
请按以下 JSON 格式输出（仅输出 JSON）：

```json
{{
  "summary": "用 400-500 字详细归纳这篇文章的核心内容。改写而非复制原文，使用客观第三人称。必须包含以下四个部分，每部分用换行分隔：
第一部分（主题概述）：2-3句话点明主题和核心结论。
第二部分（关键概念/表现）：3-4句话展开说明关键概念、常见表现或核心发现。
第三部分（专业背景/成因）：2-3句话补充相关心理学理论背景或成因分析（基于你的专业知识）。
第四部分（实用建议）：2-3句话给出可操作的日常自我调节技巧或何时寻求专业帮助。
如果原文信息量不足，你必须基于心理学专业知识主动补充扩展。总结总长度必须达到 400 字以上。",
  "key_points": [
    "要点1：30-60字，具体可操作建议",
    "要点2：...",
    "要点3：...",
    "要点4：...",
    "要点5：..."
  ]
}}
```

要求：
1. 要点5-8个，按重要性排序
2. 每个要点30-60字，必须具体可操作
3. summary 必须达到 400 字以上"""
    else:
        prompt = f"""你是一名心理健康科普编辑。请基于标题撰写一篇原创的科普内容。

# 标题
{title}

# 任务
请按以下 JSON 格式输出（仅输出 JSON）：

```json
{{
  "summary": "400-500字，详细阐述该主题的核心内容。要客观、实用、有深度。必须包含以下四个部分，每部分用换行分隔：
第一部分（主题概述）：2-3句话点明主题和核心结论。
第二部分（关键概念/表现）：3-4句话展开说明关键概念、常见表现或核心发现。
第三部分（专业背景/成因）：2-3句话补充相关心理学理论背景或成因分析。
第四部分（实用建议）：2-3句话给出可操作的日常自我调节技巧或何时寻求专业帮助。
总结总长度必须达到 400 字以上。",
  "key_points": [
    "要点1：30-60字，具体可操作建议",
    "要点2：...",
    "要点3：...",
    "要点4：...",
    "要点5：..."
  ]
}}
```

要求：
1. summary 必须达到 400 字以上
2. 5个要点，具体可操作"""
    return call_qwen(prompt)

def get_conn():
    return sqlite3.connect(DB_PATH)

def get_short_kb_items():
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
        SELECT id, title, content, summary
        FROM psychology_kb
        WHERE summary IS NULL OR summary = '' OR length(summary) < 400
    """)
    items = cur.fetchall()
    conn.close()
    return items

def update_kb_summary(kb_id, summary, key_points):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
        UPDATE psychology_kb
        SET summary = ?, key_points = ?, update_time = datetime('now')
        WHERE id = ?
    """, (summary, key_points, kb_id))
    conn.commit()
    conn.close()

def get_short_article_links():
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
        SELECT id, title, source_org, url, extracted_summary
        FROM kb_article_links
        WHERE extracted_summary IS NULL
           OR extracted_summary = ''
           OR length(extracted_summary) < 400
    """)
    items = cur.fetchall()
    conn.close()
    return items

def update_article_summary(link_id, summary, points):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
        UPDATE kb_article_links
        SET extracted_summary = ?, extracted_points = ?, extracted_at = datetime('now')
        WHERE id = ?
    """, (summary, points, link_id))
    conn.commit()
    conn.close()

def main():
    # 1. 处理 psychology_kb 表
    kb_items = get_short_kb_items()
    print(f"=== psychology_kb: 找到 {len(kb_items)} 篇字数不足的总结 ===", flush=True)
    
    for idx, (item_id, title, content, old_summary) in enumerate(kb_items, 1):
        print(f"\n[{idx}/{len(kb_items)}] KB[{item_id}] {title[:30]}...", flush=True)
        print(f"  原总结: {len(old_summary or '')}字 | 内容: {len(content or '')}字", flush=True)
        
        summary, points, error = generate_kb_summary(title, content or '')
        
        if error:
            print(f"  [失败] 生成失败: {error}", flush=True)
            continue
        
        if not summary or len(summary) < 300:
            print(f"  [警告] 字数仍不足: {len(summary or '')}字", flush=True)
            if summary:
                print(f"  summary: {summary[:100]}", flush=True)
            continue
        
        points_str = '\n'.join([f"* {p}" for p in (points or [])]) if points else ''
        update_kb_summary(item_id, summary, points_str)
        print(f"  [完成] 已更新，新字数: {len(summary)}字", flush=True)
    
    # 2. 处理 kb_article_links 表
    link_items = get_short_article_links()
    print(f"\n=== kb_article_links: 找到 {len(link_items)} 篇字数不足的总结 ===", flush=True)
    
    for idx, (link_id, title, source_org, url, old_summary) in enumerate(link_items, 1):
        print(f"\n[{idx}/{len(link_items)}] Link[{link_id}] {title[:30]}...", flush=True)
        print(f"  原总结: {len(old_summary or '')}字", flush=True)
        
        # 基于标题生成
        summary, points, error = generate_kb_summary(title, '')
        
        if error:
            print(f"  [失败] 生成失败: {error}", flush=True)
            continue
        
        if not summary or len(summary) < 300:
            print(f"  [警告] 字数仍不足: {len(summary or '')}字", flush=True)
            continue
        
        points_str = '\n'.join([f"* {p}" for p in (points or [])]) if points else ''
        update_article_summary(link_id, summary, points_str)
        print(f"  [完成] 已更新，新字数: {len(summary)}字", flush=True)
    
    print("\n所有总结重新生成完成！", flush=True)

if __name__ == '__main__':
    main()