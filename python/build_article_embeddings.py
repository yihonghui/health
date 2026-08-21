"""为所有文章（kb_article_links）生成向量嵌入，存入 article_embeddings 表。
文章文本来自 extracted_summary + extracted_points（AI 提取后的原创内容）。

用法：
    python build_article_embeddings.py          # 为所有无嵌入的文章生成
    python build_article_embeddings.py --force   # 强制重新生成全部
"""
import sqlite3
import json
import os
import sys
import time
from pathlib import Path
from typing import List, Optional

from database import DATABASES

# 与 database.DATABASES 同源，兼容 Docker DATA_DIR
DB = str(DATABASES["coach"])

# 统一配置由 ai_config 模块提供
from ai_config import (
    DASHSCOPE_API_KEY,
    EMBEDDING_MODEL,
    is_dashscope_available,
    print_config_status,
)

DASHSCOPE_AVAILABLE = False

if is_dashscope_available():
    try:
        import dashscope
        dashscope.api_key = DASHSCOPE_API_KEY
        DASHSCOPE_AVAILABLE = True
        print_config_status("Embedding")
    except ImportError:
        print("[Embedding] dashscope 未安装")
else:
    print("[Embedding] 未设置 DASHSCOPE_API_KEY")


def embed_texts(texts: List[str], model: str = EMBEDDING_MODEL) -> List[List[float]]:
    """调 DashScope Embedding API"""
    if not DASHSCOPE_AVAILABLE or not texts:
        return []
    try:
        from dashscope import TextEmbedding
        resp = TextEmbedding.call(model=model, input=texts)
        if resp.status_code == 200:
            return [item["embedding"] for item in resp.output["embeddings"]]
        print(f"[Embedding] API 错误: {resp.message}")
    except Exception as e:
        print(f"[Embedding] 异常: {e}")
    return []


def build_article_embeddings(force: bool = False, batch_size: int = 10):
    conn = sqlite3.connect(DB)
    cur = conn.cursor()

    # 读取所有文章
    cur.execute("""
        SELECT a.id, a.title, a.extracted_summary, a.extracted_points, a.extraction_status,
               a.source_org
        FROM kb_article_links a
        ORDER BY a.id
    """)
    all_articles = cur.fetchall()
    print(f"总文章数: {len(all_articles)}")

    # 已有嵌入的 article_id
    cur.execute("SELECT article_id FROM article_embeddings")
    existing_ids = {row[0] for row in cur.fetchall()}

    # 筛选需要处理的
    pending = []
    for a in all_articles:
        aid, title, summary, points, status, source_org = a
        if not force and aid in existing_ids:
            continue
        if status != "done" or (not summary and not points):
            print(f"  ⚠ [{aid}] {title[:30]}... 尚未提取或内容为空，跳过")
            continue
        pending.append(a)

    if not pending:
        print("没有需要生成嵌入的文章")
        conn.close()
        return

    print(f"需要生成嵌入: {len(pending)} 篇")

    # 逐批生成
    total = len(pending)
    for i in range(0, total, batch_size):
        batch = pending[i:i + batch_size]
        texts = []
        for a in batch:
            aid, title, summary, points, status, source_org = a
            # 构建嵌入文本：AI 提取的核心内容（原创，不涉及版权）
            embed_text = f"【{title}】"
            if summary:
                embed_text += f"\n摘要：{summary}"
            if points:
                try:
                    points_list = json.loads(points) if isinstance(points, str) else points
                    if points_list:
                        embed_text += "\n要点：" + "；".join(points_list[:3])
                except (json.JSONDecodeError, TypeError):
                    pass
            texts.append(embed_text)

        print(f"\n批次 [{i+1}-{min(i+batch_size, total)}/{total}] 正在嵌入...")
        embeddings = embed_texts(texts)
        if not embeddings or len(embeddings) != len(batch):
            print(f"  批次嵌入失败，跳过")
            time.sleep(1)
            continue

        # 写入数据库
        for a, vec, txt in zip(batch, embeddings, texts):
            aid = a[0]
            vec_json = json.dumps(vec)
            cur.execute(
                """INSERT OR REPLACE INTO article_embeddings
                   (article_id, text, embedding, model_name, update_time)
                   VALUES (?, ?, ?, 'text-embedding-v2', datetime('now','localtime'))""",
                (aid, txt, vec_json)
            )
        conn.commit()
        print(f"  批次完成，已写入 {len(batch)} 条")
        time.sleep(0.5)  # 避免 API 限流

    # 统计
    cur.execute("SELECT COUNT(*) FROM article_embeddings")
    total_embeddings = cur.fetchone()[0]
    print(f"\n完成！article_embeddings 总数: {total_embeddings}")

    # 验证
    cur.execute("""
        SELECT a.id, a.title, LENGTH(ae.embedding)
        FROM article_embeddings ae
        JOIN kb_article_links a ON ae.article_id = a.id
        LIMIT 5
    """)
    print("\n验证样本:")
    for row in cur.fetchall():
        print(f"  [{row[0]}] {row[1][:30]}... 嵌入长度: {row[2]}")

    conn.close()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="强制重新生成")
    args = parser.parse_args()
    build_article_embeddings(force=args.force)