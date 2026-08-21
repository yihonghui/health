"""重新生成之前因JSON解析失败的总结（增加max_tokens + 截断长内容）"""
import sqlite3
import sys
import os
import json
import re
sys.path.insert(0, os.path.dirname(__file__))

import requests

from ai_config import DASHSCOPE_API_KEY, QWEN_MODEL

DB_PATH = r'd:\qingting\huang\qingtingshiwu\qingting\huang\coach.db'

def call_qwen(prompt, timeout=180):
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
            "max_tokens": 1500,  # 增加到1500确保能返回完整JSON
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

        # 更宽松的JSON提取：尝试多种模式
        m = re.search(r'\{[\s\S]*\}', content)
        if not m:
            # 尝试找到summary字段
            m2 = re.search(r'"summary"\s*:\s*"([^"]*(?:\\.[^"]*){10,})"', content)
            if m2:
                summary = m2.group(1).replace('\\"', '"').replace('\\n', '\n')
                # 尝试找key_points
                kp_match = re.search(r'"key_points"\s*:\s*\[([^\]]*)\]', content)
                points = []
                if kp_match:
                    raw = kp_match.group(1)
                    points = [p.strip().strip('"').replace('\\"', '"') for p in re.split(r',\s*"', raw) if p.strip()]
                return summary, points, None
            return None, None, f"未找到JSON: {content[:300]}"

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

def generate_kb_summary_v2(title, content):
    """为psychology_kb生成总结 - V2版本：截断长内容"""
    # 如果内容超过800字，截断保留前800字
    if content and len(content) > 800:
        content = content[:800] + "\n...（内容已截断，请基于以上信息生成总结）"

    prompt = f"""你是一名心理学编辑。请阅读下面这篇文章，提取对大学生读者最有价值的内容。

# 文章信息
标题：{title}

# 文章正文
{content or title}

# 任务
请按以下 JSON 格式输出（仅输出 JSON，不要输出其他任何内容）：

{{"summary": "用400-500字详细归纳核心内容。包含：主题概述、关键概念、专业背景、实用建议四部分。","key_points": ["要点1","要点2","要点3","要点4","要点5"]}}

要求：
1. summary必须达到400字以上
2. key_points 5个，每个30-60字"""
    return call_qwen(prompt)

def get_conn():
    return sqlite3.connect(DB_PATH)

def get_failed_kb_items():
    """获取字数不足400字的条目（可能是之前失败的）"""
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

def main():
    kb_items = get_failed_kb_items()
    print(f"=== 找到 {len(kb_items)} 篇需要重新生成的总结 ===", flush=True)

    success_count = 0
    fail_count = 0

    for idx, (item_id, title, content, old_summary) in enumerate(kb_items, 1):
        print(f"\n[{idx}/{len(kb_items)}] KB[{item_id}] {title[:40]}...", flush=True)
        print(f"  原总结: {len(old_summary or '')}字 | 内容: {len(content or '')}字", flush=True)

        summary, points, error = generate_kb_summary_v2(title, content or '')

        if error:
            print(f"  [失败] {error}", flush=True)
            fail_count += 1
            continue

        if not summary or len(summary) < 300:
            print(f"  [警告] 字数仍不足: {len(summary or '')}字", flush=True)
            fail_count += 1
            continue

        points_str = '\n'.join([f"* {p}" for p in (points or [])]) if points else ''
        update_kb_summary(item_id, summary, points_str)
        print(f"  [完成] 已更新，新字数: {len(summary)}字", flush=True)
        success_count += 1

    print(f"\n{'='*50}", flush=True)
    print(f"完成！成功: {success_count}, 失败: {fail_count}", flush=True)

if __name__ == '__main__':
    main()
