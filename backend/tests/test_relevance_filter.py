# -*- coding: utf-8 -*-
"""知识库逐条相关度筛选测试：按绝对相似度动态引用 0~3 条，不再固定引用三条。"""
import main


def _src(score, text="内容"):
    return {"text": text, "source": "测试.txt", "abs_score": score, "score": score}


def test_filter_keeps_only_relevant_items():
    """只有绝对相似度达标的片段才被保留，按相关度降序。"""
    contexts = ["高相关片段", "低相关片段", "中等相关片段", "无关片段"]
    sources = [_src(0.85, "高相关片段"), _src(0.31, "低相关片段"),
               _src(0.83, "中等相关片段"), _src(0.44, "无关片段")]
    ctx, src = main._filter_kb_relevant("测试问题", contexts, sources)
    assert len(src) == 2
    assert src[0]["text"] == "高相关片段" and src[1]["text"] == "中等相关片段"
    # 对外展示的 score 为绝对相关度
    assert 0.6 < src[0]["score"] <= 1.0


def test_filter_caps_at_three():
    """即使四条都达标，最多也只引用三条。"""
    contexts = [f"片段{i}" for i in range(4)]
    sources = [_src(0.9 - i * 0.01, f"片段{i}") for i in range(4)]
    ctx, src = main._filter_kb_relevant("测试", contexts, sources)
    assert len(src) == 3
    assert src[0]["score"] > src[1]["score"] > src[2]["score"]


def test_filter_returns_empty_for_irrelevant():
    """全部低于阈值时返回空，交由调用方走'知识库暂无相关内容 + AI'路径。"""
    contexts = ["无关一", "无关二", "无关三"]
    sources = [_src(0.35), _src(0.42), _src(0.48)]
    ctx, src = main._filter_kb_relevant("完全不相干的问题", contexts, sources)
    assert ctx == [] and src == []


def test_relative_margin_drops_borderline_hits():
    """问时间管理时，含'时间'二字的擦边段落（0.52/0.49）不得与真正相关段落（0.58）一起引用。"""
    contexts = ["时间管理四象限法则", "急救含时间字样", "睡眠含时间字样"]
    sources = [_src(0.583, "时间管理四象限法则"),
               _src(0.519, "急救含时间字样"),
               _src(0.489, "睡眠含时间字样")]
    ctx, src = main._filter_kb_relevant("时间管理法有哪些", contexts, sources)
    assert len(src) == 1 and src[0]["text"] == "时间管理四象限法则"


def test_relative_margin_keeps_multiple_truly_relevant():
    """当多条都真正相关且分差很小，仍应全部保留，不误砍。"""
    contexts = ["心肺复苏按压要点", "心肺复苏人工呼吸"]
    sources = [_src(0.57, "心肺复苏按压要点"), _src(0.55, "心肺复苏人工呼吸")]
    ctx, src = main._filter_kb_relevant("心肺复苏怎么做", contexts, sources)
    assert len(src) == 2


def test_query_returns_absolute_score_fields():
    """query 返回的每条来源需带 abs_score / rel_score，供逐条筛选使用。"""
    import database as db

    uid = "u_e48c630a80c59dcb"
    if not db.get_user_by_username("小林"):
        return  # 无该测试数据时跳过，不依赖真实库
    col = main.kb_manager._collection("日常", uid)
    cached = main.kb_manager._get_chunks("日常", col, uid)
    if not cached["documents"]:
        return
    contexts, sources = main.kb_manager.query("日常", "心肺复苏怎么做", top_k=5, user_id=uid)
    assert sources
    for s in sources:
        assert "abs_score" in s and "rel_score" in s
        assert 0 <= s["abs_score"] <= 1
