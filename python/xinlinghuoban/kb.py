# -*- coding: utf-8 -*-
"""
心灵伙伴 - 知识库相关函数
包含：RAG 检索、向量嵌入、知识库查询、心理流派检测等
"""
import os
import json
import time
import sqlite3
from typing import List

import numpy as np

from database import DATABASES
from ai_config import (
    EMBEDDING_MODEL,
    call_with_failover,
)

# 统一读取教练库路径
_COACH_DB = str(DATABASES["coach"])


# ==================== 心理知识库向量 RAG ====================
def _kb_cosine_similarity(a: List[float], b: List[float]) -> float:
    a, b = np.array(a), np.array(b)
    norm = np.linalg.norm(a) * np.linalg.norm(b)
    if norm == 0:
        return 0.0
    return float(np.dot(a, b) / norm)


# 查询 embedding 调用超时（秒）
EMBED_TIMEOUT = 15.0


def _kb_embed_texts(texts: List[str], model: str = EMBEDDING_MODEL) -> List[List[float]]:
    """调用 DashScope 获取文本向量（带多 Key 故障转移 + 超时降级）"""
    pool = None
    try:
        from dashscope import TextEmbedding
        from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
        pool = ThreadPoolExecutor(max_workers=1)
        future = pool.submit(
            call_with_failover,
            TextEmbedding.call,
            model=model,
            input=texts,
        )
        try:
            resp = future.result(timeout=EMBED_TIMEOUT)
        except FutureTimeoutError:
            print("[KB RAG] embedding 超时，降级为关键词检索")
            return []
        if resp.status_code == 200:
            return [item["embedding"] for item in resp.output["embeddings"]]
        print(f"[KB RAG] embedding 失败: {resp.status_code} {resp.message}")
    except Exception as e:
        print(f"[KB RAG] embedding 异常: {e}")
    finally:
        if pool is not None:
            pool.shutdown(wait=False)
    return []


def _kb_default_source(category: str, title: str) -> str:
    """兜底文献来源"""
    source_map = {
        "焦虑": "Beck, J. S. (2011). 《认知疗法：基础与应用（第二版）》. 中国轻工业出版社.",
        "压力管理": "Kabat-Zinn, J. (2009). 《多舛的生命：正念疗愈帮你抚平压力、疼痛和创伤》. 机械工业出版社.",
        "抑郁": "Burns, D. D. (2010). 《伯恩斯新情绪疗法》. 中国城市出版社.",
        "人际关系": "Rosenberg, M. (2016). 《非暴力沟通》. 华夏出版社.",
        "情绪管理": "Goleman, D. (2010). 《情商：为什么情商比智商更重要》. 中信出版社.",
        "学习": "Oakley, B. (2016). 《学习之道》; Ericsson, A., & Pool, R. (2016). 《刻意练习》.",
        "心理危机": "Gilliland, B. E., & James, R. K. (2017). 《危机干预策略》. 中国轻工业出版社.",
        "时间管理": "Covey, S. R. (2015). 《高效能人士的七个习惯》. 中国青年出版社.",
        "正念": "Kabat-Zinn, J. (2009). 《多舛的生命》. 机械工业出版社.",
        "睡眠": "Littlehales, N. (2018). 《睡眠革命》. 北京联合出版公司.",
        "自信": "Bandura, A. (1997). 《自我效能：控制的实施》. 华东师范大学出版社.",
        "自我成长": "Dweck, C. S. (2017). 《终身成长：重新定义成功的思维模式》. 江西人民出版社.",
    }
    return source_map.get(category, "") or "心理学专业知识库"


# 心理学流派标签定义
SCHOOL_TAGS = {
    "精神分析": ["弗洛伊德", "荣格", "潜意识", "防御机制", "移情", "俄狄浦斯"],
    "认知行为": ["认知重构", "暴露疗法", "行为激活", "贝克", "艾利斯", "ABC理论"],
    "人本主义": ["罗杰斯", "马斯洛", "自我实现", "无条件积极关注", "来访者中心"],
    "家庭系统": ["家庭治疗", "系统式", "Bowen", "Minuchin", "代际传递"],
    "正念/接纳": ["正念", "接纳承诺疗法", "ACT", "DBT", "辩证行为", "卡巴金"],
    "存在主义": ["存在主义", "意义疗法", "弗兰克尔", "存在焦虑", "死亡焦虑"],
    "积极心理学": ["塞利格曼", "心流", "优势", "PERMA", "幸福", "韧性"],
}


def _detect_school_tags(text: str) -> List[str]:
    """检测文本中包含的心理学流派标签"""
    detected = []
    for school, keywords in SCHOOL_TAGS.items():
        if any(kw in text for kw in keywords):
            detected.append(school)
    return detected


# 心理知识库嵌入向量缓存
_kb_embedding_cache = []
_kb_embedding_cache_time = 0.0
KB_CACHE_TTL = 300  # 缓存有效期5分钟


def _load_kb_embeddings():
    """加载并缓存知识库嵌入向量，TTL内复用"""
    global _kb_embedding_cache, _kb_embedding_cache_time
    now = time.time()
    if _kb_embedding_cache and (now - _kb_embedding_cache_time) < KB_CACHE_TTL:
        return _kb_embedding_cache
    coach_path = _COACH_DB
    if not os.path.exists(coach_path):
        _kb_embedding_cache = []
        return []
    try:
        with sqlite3.connect(coach_path) as cc:
            ccur = cc.cursor()
            ccur.execute("""
                SELECT k.id, k.category, k.subcategory, k.title, k.summary, k.content, k.source, e.embedding
                FROM psychology_kb_embedding e
                JOIN psychology_kb k ON e.kb_id = k.id
            """)
            _kb_embedding_cache = ccur.fetchall()
            _kb_embedding_cache_time = now
    except Exception as e:
        print(f"[KB缓存] 加载嵌入向量失败: {e}")
    return _kb_embedding_cache


def retrieve_kb_rag_for_chat(query: str, top_k: int = 4) -> List[dict]:
    """基于向量相似度从 coach.db 心理学知识库检索相关条目

    特性：
    1. 多流派内容保留：检索结果自动标记所属心理学流派
    2. 伦理安全检查：查询内容若匹配重度精神疾病，自动触发就医引导
    """
    from .utils import _check_severe_illness, DASHSCOPE_AVAILABLE

    results = []

    # 伦理安全检查
    if _check_severe_illness(query):
        print("[伦理安全] 查询内容匹配重度精神疾病关键词")
        coach_path = _COACH_DB
        if os.path.exists(coach_path):
            try:
                with sqlite3.connect(coach_path) as cc:
                    ccur = cc.cursor()
                    ccur.execute("SELECT id, category, subcategory, title, summary, content, source FROM psychology_kb WHERE category = '心理危机'")
                    for row in ccur.fetchall():
                        results.append({
                            "id": row[0],
                            "category": row[1],
                            "subcategory": row[2],
                            "title": row[3],
                            "summary": row[4] or "",
                            "content": row[5] or "",
                            "source": row[6] or _kb_default_source(row[1], row[3]),
                            "score": 1.0,
                            "ethical_flag": "SEVERE_ILLNESS_REFERRAL",
                            "school_tags": _detect_school_tags(row[5] or ""),
                        })
                return results[:top_k]
            except Exception as e:
                print(f"[伦理安全] 加载危机知识失败: {e}")
        return results

    if not DASHSCOPE_AVAILABLE:
        return results

    query_vec = _kb_embed_texts([query])
    if not query_vec:
        return results
    query_vec = query_vec[0]

    try:
        rows = _load_kb_embeddings()
        if not rows:
            return results
        scored = []
        for row in rows:
            try:
                kb_vec = json.loads(row[7])
                score = _kb_cosine_similarity(query_vec, kb_vec)
                scored.append((score, row))
            except Exception as e:
                print(f"[KB RAG] 相似度计算异常: {e}")
                continue
        scored.sort(key=lambda x: x[0], reverse=True)

        for score, row in scored[:top_k]:
            kb_id, category, subcategory, title, summary, content, source, _ = row
            results.append({
                "id": kb_id,
                "category": category,
                "subcategory": subcategory,
                "title": title,
                "summary": summary or "",
                "content": content or "",
                "source": source or _kb_default_source(category, title),
                "score": round(score, 4),
                "school_tags": _detect_school_tags(content or ""),
            })
    except Exception as e:
        print(f"[KB RAG] 检索异常: {e}")
    return results


def build_kb_prompt_with_refs(query: str, refs: List[dict]) -> tuple:
    """构建心理知识上下文，返回 (system_content, refs_for_frontend)

    树洞模式：知识条目不加数字编号，避免AI模仿输出[1][2]；
    知识仅作参考，不强制使用，用户想倾诉时可以只陪伴。
    """
    if not refs:
        return "", []
    lines = []
    for ref in refs:
        text = ref["content"] or ref["summary"] or ""
        school_info = ""
        if ref.get("school_tags"):
            school_info = f"（{', '.join(ref['school_tags'])}视角）"
        lines.append(f"【{ref['category']}】{ref['title']}{school_info}：{text}")
    prompt = (
        "\n\n以下是与当前话题相关的心理学知识，供你参考：\n"
        "- 觉得合适就自然地融入聊天中，像朋友分享自己知道的东西一样\n"
        "- 如果用户只是想倾诉情绪，不需要硬塞这些知识，专注陪伴和倾听就好\n"
        "- 绝对不要在回复中使用 [1][2][3] 这样的编号标注\n"
        "- 用你自己的话把知识讲出来，不要照搬原文\n\n"
        + "\n\n".join(lines)
    )
    frontend_refs = [
        {
            "index": i,
            "kb_id": r.get("id"),
            "title": r["title"],
            "category": r["category"],
            "subcategory": r.get("subcategory", ""),
            "source": r["source"],
            "summary": r.get("summary", "")[:100] if r.get("summary") else "",
            "content_preview": (r.get("content") or "")[:200],
            "school_tags": r.get("school_tags", []),
            "ethical_flag": r.get("ethical_flag"),
        }
        for i, r in enumerate(refs, 1)
    ]
    return prompt, frontend_refs


def _extract_chinese_keywords(text: str) -> list:
    """从中文文本中提取有意义的短语关键词"""
    import re
    phrases = re.findall(r'[\u4e00-\u9fff]{2,}', text)
    return phrases


def needs_kb_reference(user_text: str, emotion: str = "") -> bool:
    """
    判断当前用户消息是否需要引用心理学知识库。
    只在涉及专业知识、心理术语、明确求助/建议请求时才返回 True，
    避免日常倾诉、闲聊、问候等场景强行带引用。
    """
    text = user_text.lower()
    emotion = (emotion or "").lower()

    # 1. 明显的非专业闲聊直接跳过
    casual_patterns = [
        r"^你[好呀]?$",
        r"^[在吗哈喽嗨早晚上好].*$",
        r"^谢谢[你啊]?$",
        r"^再见?$",
        r"^拜拜$",
        r"^嗯+$",
        r"^好的?$",
    ]
    import re
    for p in casual_patterns:
        if re.match(p, text):
            return False

    # 2. 心理学术语 / 专业概念 / 常见症状描述 / 情绪表达
    psycho_terms = [
        "焦虑", "抑郁", "低落", "正念", "冥想", "cbt", "认知行为", "情绪调节", "情绪管理",
        "情绪低落", "情绪波动", "情绪失控",
        "失眠", "睡不着", "睡眠", "噩梦", "早醒",
        "压力管理", "压力", "心理", "人格", "自卑", "社恐", "强迫症",
        "双相", "创伤", "ptsd", "依恋", "回避型", "讨好型", "内耗", "患得患失",
        "自我效能", "成长型思维", "固定型思维", "认知重构", "暴露疗法", "系统脱敏",
        "积极心理学", "幸福", "感恩", "优势", "心理弹性", " resilience ", "复原力",
        "咨询师", "心理治疗", "心理咨询", "诊断", "症状",
        "心慌", "心跳", "手抖", "出汗", "头晕", "头痛", "胸闷", "呼吸困难",
        "注意力不集中", "走神", "记忆力下降", "食欲", "暴饮暴食", "厌食",
        "想哭", "绝望", "无助", "活着没意思", "不想活", "自伤", "自杀",
        "难过", "伤心", "不开心", "郁闷", "烦躁", "烦", "累", "疲惫",
        "孤独", "寂寞", "没人理解", "被忽视", "被否定", "被批评",
        "害怕", "担心", "紧张", "不安", "恐惧",
        "生气", "愤怒", "委屈", "不公平", "讨厌", "反感",
        "迷茫", "困惑", "不知道怎么办", "不知道怎么",
        "人际关系", "室友", "同学", "朋友", "家人", "父母", "恋爱", "分手",
        "失恋", "吵架", "矛盾", "冲突", "冷战",
        "学习", "考试", "挂科", "成绩", "考研", "考公", "就业", "工作",
        "拖延", " procrastinat", "没动力", "提不起劲",
        "空虚", "无聊", "没意思", "无意义感", "浑浑噩噩", "无所事事",
        "不知道做什么", "不知道干啥", "没事做", "闲得慌",
        "提不起兴趣", "没热情", "丧失感", "缺失感", "不充实",
        "空落落", "心里空", "内心空虚", "精神空虚",
        "无聊透顶", "百无聊赖", "度日如年",
        "活着没劲", "没奔头", "没目标", "没方向", "找不到意义",
        "像行尸走肉", "像个空壳", "机械般",
        "放纵", "摆烂", "躺平", "混日子",
        "焦虑不安", "心烦意乱", "坐立难安",
        "压抑", "憋屈", "透不过气", "喘不过气",
        "崩溃", "撑不住", "受不了", "快疯了",
        "自卑", "不自信", "自我怀疑", "自我否定",
        "嫉妒", "羡慕", "不平衡", "攀比",
        "羞耻", "尴尬", "丢脸", "难为情",
        "后悔", "愧疚", "自责", "内疚",
        "失望", "心寒", "心凉", "伤心欲绝",
        "孤独感", "疏离感", "被排斥", "不合群",
        "依赖", "黏人", "分离焦虑",
    ]
    for term in psycho_terms:
        if term in text:
            return True

    # 3. 明确求助 / 建议 / 解释请求
    advice_patterns = [
        r"[该应]?怎么[办做]",
        r"有什么[方法办法建议技巧]",
        r"如何[应对处理缓解调整解决]",
        r"[给点求给]?(?:建议|方法|意见|帮助)",
        r"(?:能|可以)[否不]?.*[帮教]我",
        r"为什么.*[会总][这样觉得]",
        r"什么是",
        r"(?:解释|介绍|科普).*(?:焦虑|抑郁|正念|心理|情绪|压力|人格|cbt)",
    ]
    for p in advice_patterns:
        if re.search(p, text):
            return True

    return False


def get_psychology_kb_context(user_text: str, emotion: str) -> str:
    """
    从 coach.db 的 psychology_kb 表中查询相关心理知识
    根据用户消息关键词和情绪标签匹配相关知识条目
    使用 jieba 分词（如有）或正则提取中文短语
    """
    try:
        coach_path = _COACH_DB
        if not os.path.exists(coach_path):
            return ""

        with sqlite3.connect(coach_path) as cc:
            ccur = cc.cursor()

            # 1. 情绪关键词（优先）
            keywords = []
            if emotion:
                keywords.append(emotion)

            emotion_keyword_map = {
                "焦虑": ["焦虑", "紧张", "担心", "害怕", "心慌", "失眠"],
                "低落": ["抑郁", "低落", "悲伤", "难过", "绝望", "无助"],
                "愤怒": ["愤怒", "生气", "烦躁", "不满"],
                "压力": ["压力", "忙", "累", "疲惫"],
            }
            for emo_key, related in emotion_keyword_map.items():
                if emo_key in emotion:
                    keywords.extend(related)
                    break

            # 2. 从用户文本中提取中文关键词
            try:
                import jieba
                jieba_words = [w.strip() for w in jieba.lcut(user_text) if len(w.strip()) >= 2]
                keywords.extend(jieba_words[:5])
            except ImportError:
                chinese_phrases = _extract_chinese_keywords(user_text)
                keywords.extend(chinese_phrases[:5])

            if not keywords:
                return ""

            # 3. 去重后查询知识库
            seen = set()
            query = """
                SELECT category, title, summary, content
                FROM psychology_kb
                WHERE title LIKE ? OR content LIKE ? OR category LIKE ? OR subcategory LIKE ?
                LIMIT 3
            """

            kb_results = []
            for kw in keywords[:5]:
                kw = kw.strip()
                if not kw or kw in seen:
                    continue
                seen.add(kw)
                like_pattern = f"%{kw}%"
                ccur.execute(query, (like_pattern, like_pattern, like_pattern, like_pattern))
                results = ccur.fetchall()
                for row in results:
                    cat, title, summary, content = row
                    result_text = f"【{cat}】{title}：{summary}"
                    if result_text not in kb_results:
                        kb_results.append(result_text)

        if kb_results:
            kb_text = "\n".join(kb_results[:5])
            return f"\n\n【参考心理知识】\n{kb_text}"
        return ""
    except Exception as e:
        print(f"[心理知识查询] 异常: {e}")
        return ""
