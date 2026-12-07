"""FastMCP / MCPServer entry point for qc-needs-radar (MCP App + Web Fallback)."""

from __future__ import annotations

import json
import sys
from typing import Any, Literal

from mcp import types as mcp_types
from pydantic import BaseModel, ConfigDict, Field

try:
    from mcp.server.mcpserver import MCPServer as _BaseMCPServer
except ImportError:  # pragma: no cover - fallback for mcp 1.x users
    from mcp.server.fastmcp import FastMCP as _BaseMCPServer  # type: ignore[no-redef]

from .config import (
    APP_MIME_TYPE,
    APP_NAME,
    APP_TITLE,
    APP_URI,
    NEED_CATEGORIES,
    get_static_html_path,
)
from .qc_bridge import QcBridge
from .service import NeedsRadarService
from .storage import NeedsRadarStorage
from .web_fallback import LocalWebFallback

SERVER_INSTRUCTIONS = """
量化小论坛「需求广场助手」（qc-needs-radar）官方合规 MCP App。
使用规范：
1. 提需求前先查重：调 `collect_similar_needs` 搜需求广场（别用帖子搜索代替），对比异同后调 `present_need_advisor` 在看板展示对比和草稿。
2. 板块分类只能选已核实的 1=A（A股/通用）、2=B（B圈/合约现货）、3=其他，绝不猜编号。
3. 所有写操作（+1、取消 +1、提交新需求、编辑/删除本人需求）必须先展示完整预览并获得用户明确确认，才传 confirmed=True。
4. 找选题时仅基于近期公开窗口（最多 3 页 90 条）与按需赛道搜索，不推算全站总量。
5. 若当前客户端不支持 MCP Apps 内嵌面板（如 WorkBuddy / Claude Code / Codex），可调 `open_web_workbench` 打开本地网页版。
""".strip()


class SimilarNeedInput(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(description="需求编号，例如 '46'")
    title: str = Field(description="需求标题")
    snippet: str = Field(default="", description="需求摘要或正文节选")
    category: int | None = Field(default=None, description="分类编号：1=A，2=B，3=其他")
    support_count: int = Field(default=0, description="当前 +1 数")
    supported_by_me: bool = Field(default=False, description="当前账号是否已点过 +1")
    url: str = Field(default="", description="需求原网页链接")
    similarity_pct: int | None = Field(default=None, description="可选：0-99 重合度百分比")
    match_level: str | None = Field(default=None, description="可选：high 或 medium")
    matched_terms: list[str] = Field(default_factory=list, description="可选：共同命中的领域词")
    evidence_excerpt: str = Field(default="", description="可选：最相关的原句摘录")
    similarity_note: str = Field(default="", description="和用户想法的相似点")
    difference_note: str = Field(default="", description="和用户想法的差异点")


class RelatedNeedInput(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(description="需求编号")
    title: str = Field(description="需求标题")
    support_count: int = Field(default=0, description="+1 票数")
    category_label: str = Field(default="", description="板块名称")
    url: str = Field(default="", description="需求链接")


class RelatedThreadInput(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(description="帖子编号")
    title: str = Field(description="帖子标题")
    url: str = Field(default="", description="帖子链接")
    is_essence: bool = Field(default=False, description="是否精华帖")
    vote_count: int = Field(default=0, description="投籽数")
    author_name: str = Field(default="", description="作者昵称")


class OpportunityCardInput(BaseModel):
    model_config = ConfigDict(extra="ignore")
    title: str = Field(description="简洁具体的选题标题")
    gap_score: float = Field(ge=0, le=100, description="0-100 缺口参考分，越高说明问的人多、写得少")
    demand_summary: str = Field(description="用人话概括大家在需求广场问什么、票数如何")
    supply_summary: str = Field(description="概括论坛已有精华帖覆盖到了哪一步、缺什么")
    related_needs: list[RelatedNeedInput] = Field(default_factory=list, description="关联的高票需求")
    related_threads: list[RelatedThreadInput] = Field(default_factory=list, description="论坛已有相关帖子")
    suggested_outline: list[str] = Field(default_factory=list, description="3-5 条实在的写作或小工具切入思路")

PANE_META: dict[str, Any] = {
    "ui": {"resourceUri": APP_URI},
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "需求广场助手"},
            {"type": "global", "title": "需求广场助手"},
        ]
    },
}

INLINE_META: dict[str, Any] = {"ui": {"resourceUri": APP_URI}}
APP_ONLY_META: dict[str, Any] = {"ui": {"visibility": ["app"]}}


def _tool_result(summary: str, payload: dict[str, Any], *, is_error: bool = False) -> mcp_types.CallToolResult:
    return mcp_types.CallToolResult(
        content=[mcp_types.TextContent(type="text", text=summary)],
        structuredContent=payload,
        isError=is_error,
    )


def _format_dashboard_summary(dashboard: dict[str, Any], heading: str = "需求广场助手") -> str:
    meta = dashboard.get("windowMeta") or {}
    needs = dashboard.get("needs") or []
    opps = dashboard.get("opportunities") or []
    lines = [
        f"## {heading}",
        f"- 已拉取 {meta.get('sampledCount', 0)} 条公开需求（当前显示 {meta.get('filteredCount', 0)} 条），已存选题记录 {len(opps)} 条",
        f"- 说明：{meta.get('scopeNote', '')}",
    ]
    if needs:
        lines.append("\n### 热门需求")
        for n in needs[:8]:
            mark = " [已+1]" if n.get("supported_by_me") else ""
            lines.append(
                f"- **#{n['id']}** [{n.get('category_label', '')}] {n['title']} — **{n['support_count']} 个+1**{mark} ({n['url']})"
            )
    if opps:
        lines.append("\n### 选题对照")
        for o in opps[:5]:
            lines.append(f"- **[{o.get('gap_score', 0)}分] {o['title']}**：{o.get('demand_summary', '')}")
    return "\n".join(lines)


def create_server(
    *,
    service: NeedsRadarService | None = None,
    bridge: QcBridge | None = None,
    storage: NeedsRadarStorage | None = None,
) -> tuple[_BaseMCPServer, NeedsRadarService, LocalWebFallback]:
    svc = service or NeedsRadarService(bridge=bridge, storage=storage)

    # Allowlisted app-callable handlers shared with the localhost web fallback bridge
    web_handlers = {
        "app_get_dashboard": lambda a: svc.build_dashboard_state(
            active_tab=str(a.get("active_tab") or "radar"),
            auto_seed=bool(a.get("auto_seed", True)),
            category=a.get("category"),
            query=a.get("query"),
            only_unsupported=bool(a.get("only_unsupported", False)),
            author_role=a.get("author_role"),
            has_hulu=a.get("has_hulu"),
            has_result=a.get("has_result"),
            published_week=a.get("published_week"),
            sort_by=str(a.get("sort_by") or "support_desc"),
        ),
        "app_refresh_window": lambda a: svc.refresh_pain_points_window(
            pages=int(a.get("pages") or 1),
        ),
        "app_need_detail": lambda a: svc.get_need_detail(str(a.get("need_id") or "")),
        "app_search_needs": lambda a: svc.search_needs_cloud(
            query=str(a.get("query") or ""),
            limit=int(a.get("limit") or 30),
        ),
        "app_quick_topic_scan": lambda a: svc.scan_topic_gap_raw(
            topic=str(a.get("topic") or ""),
            needs_limit=int(a.get("needs_limit") or 25),
            threads_limit=int(a.get("threads_limit") or 15),
        ),
        "app_quick_triage": lambda a: svc.collect_similar_needs(
            user_idea=str(a.get("user_idea") or ""),
            queries=a.get("queries"),
        ),
        "app_load_triage": lambda a: svc.load_triage_session(int(a.get("session_id") or 0)),
        "app_delete_opportunity": lambda a: svc.delete_opportunity_card(int(a.get("card_id") or 0)),
        "confirm_support_need": lambda a: svc.confirm_support_need(
            need_id=str(a.get("need_id") or ""),
            action=str(a.get("action") or "support"),
            confirmed=bool(a.get("confirmed", False)),
            active_tab=str(a.get("active_tab") or "radar"),
        ),
        "confirm_create_need": lambda a: svc.confirm_create_need(
            title=str(a.get("title") or ""),
            description=str(a.get("description") or ""),
            category=int(a.get("category") or 0),
            confirmed=bool(a.get("confirmed", False)),
        ),
    }
    web_fallback = LocalWebFallback(web_handlers)
    web_handlers["app_open_web"] = lambda a: web_fallback.open_in_browser(
        launch_browser=bool(a.get("launch_browser", True))
    )

    mcp = _BaseMCPServer(
        name=APP_NAME,
        title=APP_TITLE,
        instructions=SERVER_INSTRUCTIONS,
    )

    @mcp.resource(
        APP_URI,
        name="QC Needs Radar Workbench",
        title=APP_TITLE,
        mime_type=APP_MIME_TYPE,
        meta={"ui": {"prefersBorder": False}},
    )
    def app_html() -> str:
        html_path = get_static_html_path()
        if not html_path.is_file():
            return "<!doctype html><html><body><p>UI bundle missing. Please rebuild static/app.html.</p></body></html>"
        return html_path.read_text(encoding="utf-8")

    # ---------------- Model + UI Entrypoint Tools ----------------

    @mcp.tool(
        name="open_needs_radar",
        title="打开需求广场助手",
        description="打开「需求广场助手」面板（支持内嵌、Antigravity 侧边栏与全页视图）。首次打开自动拉取前 30 条近期公开需求。",
        meta=PANE_META,
    )
    def open_needs_radar(
        active_tab: str = "radar",
        refresh_pages: int = 0,
        category: int | None = None,
        query: str | None = None,
    ) -> mcp_types.CallToolResult:
        if refresh_pages > 0:
            res = svc.refresh_pain_points_window(pages=refresh_pages)
            dash = svc.build_dashboard_state(active_tab=active_tab, auto_seed=False, slim_snapshot=True)
            if not res.get("ok"):
                return _tool_result(f"刷新需求窗口失败：{res.get('error')}", dash, is_error=False)
        else:
            dash = svc.build_dashboard_state(
                active_tab=active_tab,
                auto_seed=True,
                category=category,
                query=query,
                slim_snapshot=True,
            )
        return _tool_result(_format_dashboard_summary(dash), dash)

    @mcp.tool(
        name="open_web_workbench",
        title="在浏览器打开网页版",
        description="启动本机 127.0.0.1 同款网页版并在浏览器打开（适合 WorkBuddy / Claude Code / Codex 或需要宽屏操作时使用）。",
    )
    def open_web_workbench(launch_browser: bool = True) -> mcp_types.CallToolResult:
        # Ensure initial seed exists so browser opens populated immediately
        svc.build_dashboard_state(active_tab="radar", auto_seed=True)
        info = web_fallback.open_in_browser(launch_browser=launch_browser)
        url = info["url"]
        text = (
            f"需求广场助手网页版已启动：{url}\n"
            f"- 浏览器自动打开：{'成功' if info['browser_opened'] else '未自动打开，请点击上方链接'}\n"
            "- 仅监听本机 `127.0.0.1` 并做口令校验，与 MCP 面板共用同一份本地数据和 `qc` 登录态。"
        )
        return _tool_result(text, info)

    @mcp.tool(
        name="collect_similar_needs",
        title="检索相似需求",
        description="根据用户的需求想法提取领域同义词与特征词，在需求广场与本地缓存中检索重排相似需求并拉取高相关项全文，不执行 +1 或创建。",
        meta=INLINE_META,
    )
    def collect_similar_needs(
        user_idea: str,
        queries: list[str] | None = None,
        limit_per_query: int = 10,
    ) -> mcp_types.CallToolResult:
        res = svc.collect_similar_needs(
            user_idea=user_idea,
            queries=queries,
            limit_per_query=limit_per_query,
        )
        if not res.get("ok"):
            return _tool_result(f"查重失败：{res.get('error')}", res, is_error=True)
        cands = res.get("candidates") or []
        lines = [
            f"## 需求查重结果（检索词：{', '.join(res.get('queries_used') or [])}）",
            f"共命中 **{len(cands)}** 条去重候选需求（已核实分类：1=A，2=B，3=其他）：",
        ]
        for c in cands[:8]:
            lines.append(
                f"- **#{c['id']}** [{c.get('category_label')}] {c['title']} — {c.get('support_count', 0)} 个+1 ({c.get('url')})\n"
                f"  摘要：{str(c.get('description') or c.get('snippet') or '')[:180]}"
            )
        if not cands:
            lines.append("- 暂未命中直接相似需求（注意：搜索无结果不等于绝对不存在，可换关键词复查后再润色提交）。")
        lines.append("\n下一步：请对比候选与用户需求的异同点，然后调用 `present_need_advisor` 在工作台展示对比结论与润色草稿。")
        return _tool_result("\n".join(lines), svc.build_dashboard_state(active_tab="advisor", auto_seed=False, slim_snapshot=True))

    @mcp.tool(
        name="present_need_advisor",
        title="展示需求查重对比与草稿",
        description="把整理好的相似需求对比结论和新需求草稿写进面板并切到「提需求」页，供用户核对后自己决定 +1 或提交。",
        meta=INLINE_META,
    )
    def present_need_advisor(
        user_idea: str,
        verdict: Literal["support_existing", "create_new", "needs_review"],
        comparison_notes: str,
        similar_needs: list[SimilarNeedInput],
        draft_title: str = "",
        draft_category: int | None = None,
        draft_description: str = "",
    ) -> mcp_types.CallToolResult:
        res = svc.present_need_advisor(
            user_idea=user_idea,
            verdict=verdict,
            comparison_notes=comparison_notes,
            similar_needs=[s.model_dump() for s in similar_needs],
            draft_title=draft_title,
            draft_category=draft_category,
            draft_description=draft_description,
        )
        triage = res.get("triage") or {}
        cat_text = triage.get("draft_category_label", "待确认")
        text = (
            f"## 查重与草稿整理（{triage.get('verdict')}）\n"
            f"- 对比说明：{triage.get('comparison_notes')}\n"
            f"- 草稿标题：{triage.get('draft_title') or '（无）'}\n"
            f"- 板块：{cat_text}\n"
            "请在面板里确认要给哪条需求 `+1`，或核对草稿后再提交。"
        )
        return _tool_result(text, svc.build_dashboard_state(active_tab="advisor", auto_seed=False, slim_snapshot=True))

    @mcp.tool(
        name="scan_topic_gap_raw",
        title="对照方向需求与精华帖",
        description="按方向关键词（如选币、ETF、实盘、滑点、反T、因子）交叉检索需求广场与论坛标题精华帖，评估选题缺口并更新「找选题」面板。",
        meta=INLINE_META,
    )
    def scan_topic_gap_raw(
        topic: str,
        needs_limit: int = 25,
        threads_limit: int = 15,
        also_refresh_window_pages: int = 0,
    ) -> mcp_types.CallToolResult:
        res = svc.scan_topic_gap_raw(
            topic=topic,
            needs_limit=needs_limit,
            threads_limit=threads_limit,
            also_refresh_window_pages=also_refresh_window_pages,
        )
        if not res.get("ok"):
            return _tool_result(f"赛道扫描失败：{res.get('error')}", res, is_error=True)
        matched_needs = res.get("matched_needs") or []
        essence = res.get("essence_threads") or []
        needs_label = res.get("needs_count_label") or str(len(matched_needs))
        essence_label = res.get("essence_count_label") or str(len(essence))
        lines = [
            f"## 「{res['topic']}」需求与精华帖对照（缺口分：{res['gap_score']} / 100）",
            f"- 需求广场：云端搜到 **{needs_label}** 条相关需求",
            f"- 论坛帖子：标题带该词的精华帖 **{essence_label}** 篇，高籽参考帖 **{len(res.get('top_voted_threads') or [])}** 篇",
        ]
        if matched_needs:
            lines.append("\n### 相关高票需求")
            for n in matched_needs[:5]:
                lines.append(f"- **#{n['id']}** [{n.get('category_label')}] {n['title']}（{n.get('support_count', 0)} 个+1）")
        if essence:
            lines.append("\n### 论坛已有精华帖")
            for t in essence[:5]:
                lines.append(f"- [精华] **{t['title']}**（{t['vote_count']} 籽，作者：{t['author_name']}）{t['url']}")
        lines.append("\n可进一步调 `save_opportunity_report` 把整理好的选题思路存进面板。")
        # Keep structuredContent under 64 KB so hosts with 64 KB inline snapshot caps (e.g. ZCode) render at 0ms
        payload = svc.build_dashboard_state(active_tab="opportunities", auto_seed=False, slim_snapshot=True)
        payload["lastTopicScan"] = {
            "topic": res["topic"],
            "gap_score": res["gap_score"],
            "matched_needs_count": len(matched_needs),
            "essence_threads_count": len(essence),
        }
        return _tool_result("\n".join(lines), payload)

    @mcp.tool(
        name="save_opportunity_report",
        title="保存整理好的选题记录",
        description="把整理好的选题对照记录（含大家在问什么、已有精华短板、关联链接与写作思路）存进本地并更新「找选题」面板。",
        meta=INLINE_META,
    )
    def save_opportunity_report(topic: str, cards: list[OpportunityCardInput]) -> mcp_types.CallToolResult:
        res = svc.save_opportunity_report(topic=topic, cards=[c.model_dump() for c in cards])
        if not res.get("ok"):
            return _tool_result(f"保存失败：{res.get('error')}", res, is_error=True)
        dash = svc.build_dashboard_state(active_tab="opportunities", auto_seed=False, slim_snapshot=True)
        return _tool_result(
            f"已把「{topic}」的 {res['saved_count']} 条选题思路存进看板（共 {res['total_cards']} 条）。",
            dash,
        )

    # ---------------- Confirmed Write Operations (Model + App) ----------------

    @mcp.tool(
        name="confirm_support_need",
        title="需求 +1 支持 / 取消（需确认）",
        description="给指定需求点 +1 或取消 +1（注意：不是给帖子投籽）。默认 confirmed=False 仅返回确认预览，必须经用户明确确认后才传 confirmed=True。",
    )
    def confirm_support_need(
        need_id: str,
        action: str = "support",
        confirmed: bool = False,
        active_tab: str = "radar",
    ) -> mcp_types.CallToolResult:
        res = svc.confirm_support_need(need_id=need_id, action=action, confirmed=confirmed, active_tab=active_tab)
        if res.get("status") == "confirmation_required":
            return _tool_result(res.get("message", "请先确认后再执行。"), res)
        if not res.get("ok"):
            return _tool_result(
                f"执行失败：{res.get('error')}（retryable={res.get('retryable')}, outcome={res.get('outcome')}）",
                res,
                is_error=True,
            )
        verb = "+1 支持" if res.get("action") == "support" else "撤销支持"
        msg = f"已对需求 #{need_id} 完成「{verb}」。"
        if res.get("notice"):
            msg += f"\n提示：{res['notice']}"
        return _tool_result(msg, res)

    @mcp.tool(
        name="confirm_create_need",
        title="提交新需求（需预览与二次确认）",
        description="提交一条新需求到需求广场。分类仅限已核实的 1=A、2=B、3=其他。默认 confirmed=False 仅返回最终稿预览，必须经用户明确确认才传 confirmed=True。",
    )
    def confirm_create_need(
        title: str,
        description: str,
        category: int,
        confirmed: bool = False,
    ) -> mcp_types.CallToolResult:
        res = svc.confirm_create_need(title=title, description=description, category=category, confirmed=confirmed)
        if res.get("status") == "confirmation_required":
            prev = res.get("preview") or {}
            text = (
                "### 待确认新需求预览\n"
                f"- **标题**：{prev.get('title')}\n"
                f"- **已核实分类**：{prev.get('category')} — {prev.get('category_label')}\n"
                f"- **完整描述**：\n{prev.get('description')}\n\n"
                f"> {res.get('message')}"
            )
            return _tool_result(text, res)
        if not res.get("ok"):
            return _tool_result(
                f"提交新需求失败：{res.get('error')}（retryable={res.get('retryable')}, outcome={res.get('outcome')}）",
                res,
                is_error=True,
            )
        text = f"新需求已提交！{res.get('notice') or '请前往需求广场查看审核进度。'}"
        if isinstance(res.get("data"), dict):
            text += f"\n返回详情：{json.dumps(res['data'], ensure_ascii=False)}"
        return _tool_result(text, res)

    @mcp.tool(
        name="confirm_edit_need",
        title="编辑本人需求（需确认）",
        description="仅限编辑本人已提交的需求。默认 confirmed=False 仅展示变更预览，用户确认后再传 confirmed=True。",
    )
    def confirm_edit_need(
        need_id: str,
        title: str | None = None,
        description: str | None = None,
        category: int | None = None,
        confirmed: bool = False,
    ) -> mcp_types.CallToolResult:
        res = svc.confirm_edit_need(
            need_id=need_id, title=title, description=description, category=category, confirmed=confirmed
        )
        if res.get("status") == "confirmation_required":
            return _tool_result(res.get("message", "请确认编辑变更。"), res)
        return _tool_result(
            f"需求 #{need_id} 编辑{'成功' if res.get('ok') else '失败：' + str(res.get('error'))}",
            res,
            is_error=not res.get("ok"),
        )

    @mcp.tool(
        name="confirm_delete_need",
        title="删除本人需求（需二次确认）",
        description="仅限删除本人需求。默认 confirmed=False 仅展示风险确认，用户确认后再传 confirmed=True。",
    )
    def confirm_delete_need(need_id: str, confirmed: bool = False) -> mcp_types.CallToolResult:
        res = svc.confirm_delete_need(need_id=need_id, confirmed=confirmed)
        if res.get("status") == "confirmation_required":
            return _tool_result(res.get("message", "请确认是否删除。"), res)
        return _tool_result(
            f"需求 #{need_id} 删除{'成功' if res.get('ok') else '失败：' + str(res.get('error'))}",
            res,
            is_error=not res.get("ok"),
        )

    # ---------------- App-Only Zero-Token Tools ----------------

    @mcp.tool(name="app_get_dashboard", meta=APP_ONLY_META)
    def app_get_dashboard(
        active_tab: str = "radar",
        auto_seed: bool = True,
        category: int | None = None,
        query: str | None = None,
        only_unsupported: bool = False,
        author_role: str | None = None,
        has_hulu: bool | None = None,
        has_result: bool | None = None,
        published_week: str | None = None,
        sort_by: str = "support_desc",
    ) -> mcp_types.CallToolResult:
        dash = svc.build_dashboard_state(
            active_tab=active_tab,
            auto_seed=auto_seed,
            category=category,
            query=query,
            only_unsupported=only_unsupported,
            author_role=author_role,
            has_hulu=has_hulu,
            has_result=has_result,
            published_week=published_week,
            sort_by=sort_by,
        )
        return _tool_result("ok", dash)

    @mcp.tool(name="app_refresh_window", meta=APP_ONLY_META)
    def app_refresh_window(pages: int = 1) -> mcp_types.CallToolResult:
        res = svc.refresh_pain_points_window(pages=pages)
        return _tool_result("ok" if res.get("ok") else str(res.get("error")), res, is_error=not res.get("ok"))

    @mcp.tool(name="app_need_detail", meta=APP_ONLY_META)
    def app_need_detail(need_id: str) -> mcp_types.CallToolResult:
        res = svc.get_need_detail(need_id)
        return _tool_result("ok" if res.get("ok") else str(res.get("error")), res, is_error=not res.get("ok"))

    @mcp.tool(name="app_search_needs", meta=APP_ONLY_META)
    def app_search_needs(query: str, limit: int = 30) -> mcp_types.CallToolResult:
        res = svc.search_needs_cloud(query=query, limit=limit)
        return _tool_result("ok" if res.get("ok") else str(res.get("error")), res, is_error=not res.get("ok"))

    @mcp.tool(name="app_quick_topic_scan", meta=APP_ONLY_META)
    def app_quick_topic_scan(topic: str, needs_limit: int = 25, threads_limit: int = 15) -> mcp_types.CallToolResult:
        res = svc.scan_topic_gap_raw(topic=topic, needs_limit=needs_limit, threads_limit=threads_limit)
        return _tool_result("ok" if res.get("ok") else str(res.get("error")), res, is_error=not res.get("ok"))

    @mcp.tool(name="app_quick_triage", meta=APP_ONLY_META)
    def app_quick_triage(user_idea: str, queries: list[str] | None = None) -> mcp_types.CallToolResult:
        res = svc.collect_similar_needs(user_idea=user_idea, queries=queries)
        return _tool_result("ok" if res.get("ok") else str(res.get("error")), res, is_error=not res.get("ok"))

    @mcp.tool(name="app_load_triage", meta=APP_ONLY_META)
    def app_load_triage(session_id: int) -> mcp_types.CallToolResult:
        res = svc.load_triage_session(session_id=session_id)
        return _tool_result("ok" if res.get("ok") else str(res.get("error")), res, is_error=not res.get("ok"))

    @mcp.tool(name="app_open_web", meta=APP_ONLY_META)
    def app_open_web(launch_browser: bool = True) -> mcp_types.CallToolResult:
        info = web_fallback.open_in_browser(launch_browser=launch_browser)
        return _tool_result(info["url"], info)

    @mcp.tool(name="app_delete_opportunity", meta=APP_ONLY_META)
    def app_delete_opportunity(card_id: int) -> mcp_types.CallToolResult:
        res = svc.delete_opportunity_card(card_id)
        return _tool_result("ok", res)

    return mcp, svc, web_fallback


def main() -> None:
    if "--web-only" in sys.argv:
        # Convenience mode for standalone manual preview
        _, svc, web = create_server()
        svc.build_dashboard_state(active_tab="radar", auto_seed=True)
        info = web.open_in_browser(launch_browser=True)
        print(f"QC Needs Radar Web Workbench running at: {info['url']} (Ctrl+C to exit)")
        try:
            import time

            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            web.shutdown()
        return

    mcp, _, _ = create_server()
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
