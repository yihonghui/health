"""重新生成字数不足的文章总结"""
import sqlite3
import sys
import os

# 添加当前目录到路径
sys.path.insert(0, os.path.dirname(__file__))

from extract_article_content import generate_from_title_with_qwen

def get_short_articles():
    """获取字数少于 400 的文章"""
    conn = sqlite3.connect(r'd:\qingting\huang\coach.db')
    cur = conn.cursor()
    cur.execute("""
        SELECT id, title, source_org, url, extracted_summary
        FROM kb_article_links
        WHERE extracted_summary IS NULL
           OR extracted_summary = ''
           OR length(extracted_summary) < 400
    """)
    articles = cur.fetchall()
    conn.close()
    return articles

def update_summary(article_id, summary, points):
    """更新文章总结"""
    conn = sqlite3.connect(r'd:\qingting\huang\coach.db')
    cur = conn.cursor()
    cur.execute("""
        UPDATE kb_article_links
        SET extracted_summary = ?, extracted_points = ?, update_time = datetime('now')
        WHERE id = ?
    """, (summary, points, article_id))
    conn.commit()
    conn.close()

def main():
    articles = get_short_articles()
    print(f"找到 {len(articles)} 篇字数不足的文章")

    for idx, (article_id, title, source_org, url, old_summary) in enumerate(articles, 1):
        print(f"\n[{idx}/{len(articles)}] 重新生成: {title[:40]}...")
        print(f"  原文字数: {len(old_summary or '')} 字")

        # 尝试重新生成
        summary, points, error = generate_from_title_with_qwen(
            title, source_org or '', url or ''
        )

        if error:
            print(f"  ❌ 生成失败: {error}")
            continue

        if not summary or len(summary) < 300:
            print(f"  ⚠️  生成字数仍不足: {len(summary or '')} 字")
            continue

        # 更新数据库
        points_str = '\n'.join([f"• {p}" for p in points]) if points else ''
        update_summary(article_id, summary, points_str)
        print(f"  ✅ 已更新，新字数: {len(summary)} 字")

    print("\n✅ 所有文章重新生成完成")

if __name__ == '__main__':
    main()
