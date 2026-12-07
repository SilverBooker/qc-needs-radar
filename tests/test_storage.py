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
