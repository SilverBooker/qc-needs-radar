"""Unit tests for NeedsRadarStorage SQLite layer."""

from __future__ import annotations

from pathlib import Path

from qc_needs_radar.storage import NeedsRadarStorage


def test_needs_upsert_filter_and_support_update(tmp_path: Path) -> None:
    store = NeedsRadarStorage(tmp_path / "test.db")
    count = store.upsert_needs(
        [
            {"id": "128", "title": "大饼事件策略", "snippet": "先涨后跟", "category": 2, "support_count": 211, "supported_by_me": True},
            {"id": "63", "title": "最佳持有期", "snippet": "3D vs 5D", "category": 1, "support_count": 120, "supported_by_me": False},
        ],
        source="window",
    )
    assert count == 2

    all_items = store.list_needs()
    assert [i["id"] for i in all_items] == ["128", "63"]
    assert all_items[0]["category_label"].startswith("B")

    cat1 = store.list_needs(category=1)
    assert [i["id"] for i in cat1] == ["63"]

    only_unsup = store.list_needs(only_unsupported=True)
    assert [i["id"] for i in only_unsup] == ["63"]

    store.update_need_support("63", supported_by_me=True, support_count=121)
    updated = store.list_needs(query="持有期")[0]
    assert updated["supported_by_me"] is True
    assert updated["support_count"] == 121


def test_opportunity_and_triage_roundtrip(tmp_path: Path) -> None:
    store = NeedsRadarStorage(tmp_path / "test.db")
    cards = store.save_opportunity_cards(
        "选币",
        [
            {
                "title": "选币滑点评估工具",
                "gap_score": 84.5,
                "demand_summary": "需求高",
                "supply_summary": "精华少",
                "related_needs": [{"id": "46", "title": "滑点"}],
                "related_threads": [],
                "suggested_outline": ["1. 背景"],
            }
        ],
        origin="ai",
    )
    assert len(cards) == 1
    assert cards[0]["gap_score"] == 84.5

    triage = store.save_triage_session(
        {
            "user_idea": "想测实盘滑点",
            "verdict": "support_existing",
            "comparison_notes": "与 #46 高度相似",
            "similar_needs": [{"id": "46", "title": "滑点控制"}],
            "draft_title": "滑点研究",
            "draft_category": 2,
            "draft_description": "正文",
        }
    )
    assert triage["verdict"] == "support_existing"
    assert store.get_latest_triage()["id"] == triage["id"]

    # Live +1 state overlay on triage similar_needs AND non-destructive window refresh
    store.upsert_needs(
        [{"id": "46", "title": "滑点控制", "description": "3000u 挂单拆单完整正文", "category": 2, "support_count": 35, "supported_by_me": False}],
        source="window",
    )
    store.clear_window_needs()
    assert store.list_needs(in_window_only=True) == []
    # Full description must survive clear_window_needs!
    cached_46 = store.list_needs(query="拆单")[0]
    assert cached_46["description"] == "3000u 挂单拆单完整正文"

    store.update_need_support("46", supported_by_me=True, support_count=36)
    reloaded_triage = store.get_latest_triage(session_id=triage["id"])
    assert reloaded_triage is not None
    assert reloaded_triage["similar_needs"][0]["supported_by_me"] is True
    assert reloaded_triage["similar_needs"][0]["support_count"] == 36


def test_forward_compatible_xing_bigbro_hulu_and_result_filters(tmp_path: Path) -> None:
    store = NeedsRadarStorage(tmp_path / "ext.db")
    # 1. Base qc 0.3.0 items without extended fields leave author_role empty and booleans None
    store.upsert_needs(
        [{"id": "10", "title": "普通社区需求", "category": 2, "support_count": 200, "supported_by_me": False}],
        source="window",
    )
    base_item = store.list_needs()[0]
    assert base_item["author_role"] == ""
    assert base_item["has_hulu"] is None
    assert base_item["has_result"] is None

    # 2. Once qc returns source_role / hulu / result fields, filters & vip_first sort light up automatically
    store.upsert_needs(
        [
            {
                "id": "11",
                "title": "邢大钦点：全市场极端插针流动性枯竭保护研究",
                "category": 2,
                "support_count": 45,
                "source_type": "邢不行",
                "has_hulu": True,
                "has_result": False,
                "publish_week": "2026-W49",
            },
            {
                "id": "12",
                "title": "big bro 悬赏：跨所资金费率高频结算套利",
                "category": 2,
                "support_count": 88,
                "author_role": "big bro",
                "hulu_count": 0,
                "outcomes": [{"thread_id": "95001"}],
                "week": "2026-W49",
            },
        ],
        source="window",
    )
    vip_sorted = store.list_needs(sort_by="vip_first")
    assert [i["id"] for i in vip_sorted] == ["11", "12", "10"]
    assert vip_sorted[0]["author_role_label"] == "邢不行"
    assert vip_sorted[1]["author_role_label"] == "big bro"

    assert [i["id"] for i in store.list_needs(author_role="xingbuxing")] == ["11"]
    assert [i["id"] for i in store.list_needs(author_role="vip")] == ["12", "11"]
    assert [i["id"] for i in store.list_needs(has_hulu=True)] == ["11"]
    assert [i["id"] for i in store.list_needs(has_result=False)] == ["11"]
    assert [i["id"] for i in store.list_needs(published_week="2026-W49")] == ["12", "11"]
