"""End-to-end tests for NeedsRadarService, MCPServer SEP-1865 metadata, and LocalWebFallback."""

from __future__ import annotations

import asyncio
import json
import urllib.request
from pathlib import Path
from typing import Any

from qc_needs_radar.config import APP_MIME_TYPE, APP_URI
from qc_needs_radar.qc_bridge import QcBridge, QcResult
from qc_needs_radar.server import create_server
from qc_needs_radar.service import NeedsRadarService
from qc_needs_radar.storage import NeedsRadarStorage


class FakeQcBridge(QcBridge):
    def __init__(self) -> None:
        super().__init__(qc_bin="/fake/qc")
        self.calls: list[tuple[str, Any]] = []

    def check_installed(self) -> dict[str, Any]:
        return {"installed": True, "path": "/fake/qc"}

    def needs_list(self, limit: int = 30, offset: int | None = None) -> QcResult:
        self.calls.append(("needs_list", (limit, offset)))
        return QcResult(
            ok=True,
            data=[
                {
                    "id": "128",
                    "title": "基于大饼先涨的事件策略",
                    "snippet": "大饼拉升后横盘",
                    "category": 2,
                    "support_count": 211,
                    "supported_by_me": False,
                    "url": "https://bbs.quantclass.cn/needs/128",
                },
                {
                    "id": "63",
                    "title": "如何确定最佳持有期？",
                    "snippet": "5D vs 3D",
                    "category": 1,
                    "support_count": 120,
                    "supported_by_me": True,
                    "url": "https://bbs.quantclass.cn/needs/63",
                },
            ],
            meta={"list": {"has_more": False, "next_offset": None}},
        )

    def needs_search(self, query: str, limit: int = 15, offset: int | None = None) -> QcResult:
        self.calls.append(("needs_search", query))
        has_more = query == "选币"
        return QcResult(
            ok=True,
            data=[
                {
                    "id": "46",
                    "title": "低流动性合约挂单进场与滑点控制",
                    "snippet": "挂单降低滑点",
                    "category": 2,
                    "support_count": 35,
                    "supported_by_me": False,
                    "url": "https://bbs.quantclass.cn/needs/46",
                }
            ],
            meta={"search": {"has_more": has_more}},
        )

    def needs_show(self, need_id: str) -> QcResult:
        self.calls.append(("needs_show", need_id))
        return QcResult(
            ok=True,
            data={
                "id": str(need_id),
                "title": "低流动性合约挂单进场与滑点控制",
                "description": "完整描述：实盘 3000u 进场滑点 0.5%，希望研究挂单拆单策略。",
                "category": 2,
                "support_count": 35,
                "supported_by_me": False,
                "url": f"https://bbs.quantclass.cn/needs/{need_id}",
            },
            meta={},
        )

    def needs_support(self, need_id: str, *, confirmed: bool = False) -> QcResult:
        if not confirmed:
            return super().needs_support(need_id, confirmed=False)
        self.calls.append(("needs_support", need_id))
        return QcResult(ok=True, data={"id": need_id, "support_count": 36, "supported_by_me": True}, meta={})

    def needs_create(self, title: str, description: str, category: int, *, confirmed: bool = False) -> QcResult:
        if not confirmed:
            return super().needs_create(title, description, category, confirmed=False)
        self.calls.append(("needs_create", (title, category)))
        return QcResult(ok=True, data={"id": "999", "status": "pending"}, meta={})

    def bbs_search(
        self, query: str, *, essence: bool = False, only: str = "all", order: str = "votes", limit: int = 10
    ) -> QcResult:
        self.calls.append(("bbs_search", (query, essence, only)))
        return QcResult(
            ok=True,
            data=[
                {
                    "id": "51574",
                    "title": "选币收益分析小工具",
                    "url": "https://bbs.quantclass.cn/thread/51574",
                    "category": {"id": 1, "name": "策略分享会"},
                    "author": {"id": 1, "username": "凯凯凯"},
                    "is_essence": essence,
                    "vote_count": 290,
                    "hulu_count": 12,
                    "post_count": 14,
                    "snippet": "单利对比",
                }
            ],
            meta={},
        )


def test_service_topic_scan_and_triage_and_confirm_gates(tmp_path: Path) -> None:
    bridge = FakeQcBridge()
    store = NeedsRadarStorage(tmp_path / "svc.db")
    svc = NeedsRadarService(bridge=bridge, storage=store)

    dash = svc.build_dashboard_state(auto_seed=True)
    assert dash["windowMeta"]["sampledCount"] == 2

    scan = svc.scan_topic_gap_raw(topic="滑点")
    assert scan["ok"] is True
    assert scan["gap_score"] > 0
    assert scan["needs_count_label"] == "1"
    assert len(scan["auto_cards"]) == 1

    # Topic with server has_more=True must report '1+' rather than misleading exact '1'
    broad_scan = svc.scan_topic_gap_raw(topic="选币")
    assert broad_scan["needs_has_more"] is True
    assert broad_scan["needs_count_label"] == "1+"
    assert "1+ 条相关需求" in broad_scan["auto_cards"][0]["demand_summary"]

    # Tab 1 full-site cloud search (supports #ID lookup + synonym probes without polluting window sampledCount)
    cloud_id = svc.search_needs_cloud(query="#46")
    assert cloud_id["ok"] is True
    assert cloud_id["items"][0]["id"] == "46"
    assert cloud_id["dashboard"]["windowMeta"]["sampledCount"] == 2

    cloud_broad = svc.search_needs_cloud(query="选币")
    assert cloud_broad["has_more"] is True
    assert cloud_broad["count_label"] == "1+"

    triage = svc.collect_similar_needs(user_idea="合约实盘挂单滑点优化")
    assert triage["ok"] is True
    assert triage["candidates_count"] == len(triage["triage"]["similar_needs"]) == 1
    assert triage["triage"]["draft_category"] == 2
    assert triage["triage"]["similar_needs"][0]["similarity_pct"] >= 58
    assert "滑点" in triage["triage"]["similar_needs"][0]["matched_terms"]
    assert "完整描述" in triage["candidates"][0]["description"]

    loaded = svc.load_triage_session(triage["triage"]["id"])
    assert loaded["ok"] is True
    assert loaded["triage"]["id"] == triage["triage"]["id"]

    # Unconfirmed write must preview, never execute
    prev = svc.confirm_support_need(need_id="46", confirmed=False)
    assert prev["status"] == "confirmation_required"
    assert ("needs_support", "46") not in bridge.calls

    # Confirmed write executes and updates cache
    done = svc.confirm_support_need(need_id="46", confirmed=True)
    assert done["ok"] is True
    assert ("needs_support", "46") in bridge.calls

    # Unconfirmed create returns preview; confirmed create executes with audit notice
    c_prev = svc.confirm_create_need(title="新需求", description="详细描述", category=2, confirmed=False)
    assert c_prev["status"] == "confirmation_required"
    c_done = svc.confirm_create_need(title="新需求", description="详细描述", category=2, confirmed=True)
    assert c_done["ok"] is True
    assert "待审核" in (c_done.get("notice") or "")


def test_mcp_server_registers_ui_resource_and_entrypoints(tmp_path: Path) -> None:
    bridge = FakeQcBridge()
    store = NeedsRadarStorage(tmp_path / "mcp.db")
    mcp, _, web = create_server(bridge=bridge, storage=store)

    async def _inspect() -> None:
        tools = await mcp.list_tools()
        tool_map = {t.name: t for t in tools}
        assert "open_needs_radar" in tool_map
        assert "open_web_workbench" in tool_map
        assert "app_get_dashboard" in tool_map
        assert "app_search_needs" in tool_map
        assert "app_load_triage" in tool_map
        assert "app_open_web" in tool_map

        open_dumped = tool_map["open_needs_radar"].model_dump(by_alias=True, exclude_none=True)
        open_meta = open_dumped.get("_meta") or {}
        assert open_meta["ui"]["resourceUri"] == APP_URI
        assert len(open_meta["com.google.antigravity/ui"]["entrypoints"]) == 2
        # Strictly ONE tool may declare sidebar/aux_pane entrypoints (prevents duplicate sidebar entries!)
        entrypoint_tools = [
            t.name
            for t in tools
            if ((t.model_dump(by_alias=True, exclude_none=True).get("_meta") or {}).get("com.google.antigravity/ui") or {}).get("entrypoints")
        ]
        assert entrypoint_tools == ["open_needs_radar"]
        app_meta = tool_map["app_get_dashboard"].model_dump(by_alias=True, exclude_none=True).get("_meta") or {}
        assert app_meta["ui"]["visibility"] == ["app"]

        resources = await mcp.list_resources()
        res_map = {str(r.uri): r for r in resources}
        assert APP_URI in res_map
        res_dumped = res_map[APP_URI].model_dump(by_alias=True, exclude_none=True)
        assert res_dumped["mimeType"] == APP_MIME_TYPE
        assert (res_dumped.get("_meta") or {}).get("ui", {}).get("prefersBorder") is False

        res_call = await mcp.call_tool("open_needs_radar", {})
        assert res_call is not None

    asyncio.run(_inspect())

    # Test localhost web fallback endpoint security + functionality
    url = web.ensure_started()
    try:
        with urllib.request.urlopen(url) as resp:
            html = resp.read().decode("utf-8")
            assert "__QC_WEB_BRIDGE__" in html
            token = json.loads(html.split("window.__QC_WEB_BRIDGE__=")[1].split(";</script>")[0])["token"]

        req = urllib.request.Request(
            f"{url}api/tool/app_get_dashboard",
            data=b'{"active_tab":"radar"}',
            headers={"Content-Type": "application/json", "X-Workbench-Token": token},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            assert body["isError"] is False
            assert body["structuredContent"]["app"] == "qc-needs-radar"
    finally:
        web.shutdown()
