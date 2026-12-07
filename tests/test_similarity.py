"""Rigorous unit tests for hybrid BM25F + synonym + noise-gate similarity engine."""

from __future__ import annotations

from qc_needs_radar.similarity import (
    build_search_queries,
    extract_primary_topic_keyword,
    rank_similar_needs,
)


SAMPLE_CORPUS = [
    {
        "id": "46",
        "title": "低流动性合约的挂单进场与滑点控制研究",
        "description": "在低成交量合约里如何降低滑点——3000u 的交易就能把 1 分钟 K 线拉起 0.5%，把进场方式改成挂单并拆小单防做市商抬价。",
        "category": 2,
        "support_count": 5,
    },
    {
        "id": "74",
        "title": "估算策略的资金容量",
        "description": "估算B圈各策略的资金容量大概是多少，考虑做市商、盘口挂单变化以及控制滑点下的每分钟承载金额。",
        "category": 2,
        "support_count": 8,
    },
    {
        "id": "128",
        "title": "基于大饼先涨，全市场跟进的事件策略",
        "description": "b圈的上涨一般是大饼先单独拉升一波，然后横盘时其他山寨币跟着上涨，构建事件跟随策略。",
        "category": 2,
        "support_count": 211,
    },
    {
        "id": "63",
        "title": "如何确定最佳持有期？",
        "description": "有的策略从5D改成3D表现会有所提升，深入研究持仓时间与no offset在什么情况下有优势。",
        "category": 1,
        "support_count": 120,
    },
    {
        "id": "227",
        "title": "凌烟阁2.5做反T优化",
        "description": "日内继续下探时择时在低位割肉，拉起来又追涨买回，希望把做反T的天数作为评价指标降低磨损。",
        "category": 1,
        "support_count": 92,
    },
    {
        "id": "187",
        "title": "模拟交易所",
        "description": "股指期货连接CTP交易，希望可以7*24模拟真实的分钟级交易并导入Parquet数据。",
        "category": 1,
        "support_count": 4,
    },
    {
        "id": "86",
        "title": "仅合约域中性策略开发",
        "description": "仅合约域币种数量已经有一定数量，开发有稳定超额收益的多头空头组成中性组合。",
        "category": 2,
        "support_count": 15,
    },
    {
        "id": "246",
        "title": "大饼的币本位合约与u本位的资金费率与大饼的走势是否正相关",
        "description": "大饼持续下跌破位，币本位与u本位资金费率背离是否预示阶段性高低点。",
        "category": 2,
        "support_count": 3,
    },
]


def test_exact_topic_ranks_first_and_filters_generic_contract_noise() -> None:
    res = rank_similar_needs("低流动性合约挂单拆单减少滑点", SAMPLE_CORPUS)
    ids = [r["id"] for r in res["ranked"]]
    assert ids[0] == "46"
    assert res["ranked"][0]["match_level"] == "high"
    assert res["verdict"] == "support_existing"
    # Generic '合约' or '模拟交易' noise MUST be filtered out!
    assert "187" not in ids
    assert "86" not in ids
    assert "246" not in ids
    assert res["filtered_noise_count"] >= 3


def test_synonym_matching_catches_btc_altcoin_and_holding_period() -> None:
    # User says '比特币拉升后小币补涨' (never uses the word '大饼'!), must still expand '大饼' & rank #128 first!
    btc_probes = build_search_queries("比特币拉升后小币补涨跟随策略")
    assert "大饼" in btc_probes
    assert "山寨" in btc_probes
    r1 = rank_similar_needs("比特币拉升后小币补涨跟随策略", SAMPLE_CORPUS)
    assert r1["ranked"][0]["id"] == "128"
    assert "BTC" in r1["ranked"][0]["matched_terms"]

    # User says '换仓周期选3天还是5天' (never uses '持有期'!), must still rank #63 first!
    q_probes = build_search_queries("换仓周期选3天还是5天更好")
    assert "持有期" in q_probes or "换仓周期" in q_probes
    r2 = rank_similar_needs("换仓周期选3天还是5天更好", SAMPLE_CORPUS)
    assert r2["ranked"][0]["id"] == "63"

    # Clicking a long need title extracts clean topic keyword rather than punctuation substring
    assert extract_primary_topic_keyword("基于大饼先涨，全市场跟进的事件策略") in ("事件策略", "大饼")
    assert extract_primary_topic_keyword("如何确定最佳持有期？") == "持有期"


def test_completely_novel_idea_returns_create_new_without_false_alarm() -> None:
    res = rank_similar_needs("希望论坛手机端App支持指纹解锁和夜间定时免打扰推送", SAMPLE_CORPUS)
    assert res["ranked"] == []
    assert res["verdict"] == "create_new"


def test_cross_market_body_subbullet_noise_is_filtered() -> None:
    corpus_with_ctp = [
        *SAMPLE_CORPUS[:2],
        {
            "id": "187",
            "title": "模拟交易所",
            "description": "股指期货连接CTP交易，支持挂单撤单规则、VWAP冰山委托以及根据算法测算滑点。",
            "category": 1,
            "support_count": 4,
        },
    ]
    res = rank_similar_needs("低流动性合约挂单拆单降低滑点", corpus_with_ctp)
    ids = [r["id"] for r in res["ranked"]]
    assert ids[0] == "46"
    assert "187" not in ids
