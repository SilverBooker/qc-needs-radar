"""Core business logic shared by both MCP tools and the local Web Workbench fallback."""

from __future__ import annotations

from datetime import datetime, timezone
import math
import re
from typing import Any

from .config import (
    DEFAULT_SEARCH_LIMIT,
    MAX_SEARCH_QUERIES,
    MAX_WINDOW_PAGES,
    NEED_CATEGORIES,
    NEED_SOURCES,
    format_category_label,
)
from .qc_bridge import QcBridge
from .similarity import (
    build_search_queries,
    extract_primary_topic_keyword,
    rank_similar_needs,
)
from .storage import NeedsRadarStorage, _now_iso


def _infer_need_category(idea: str, top_candidate: dict[str, Any] | None = None) -> int:
    """Infer verified official category (1=A, 2=B, 3=其他) from explicit domain cues first."""
    low = idea.lower()
    crypto_cues = ("币", "合约", "永续", "大饼", "btc", "eth", "okx", "币安", "binance", "资金费率", "选币", "u本位", "b圈")
    stock_cues = ("a股", "选股", "涨停", "跌停", "沪深", "开盘", "科创", "创业板", "etf", "分红", "财报")
    if any(c in low for c in crypto_cues):
        return 2
    if any(c in low for c in stock_cues):
        return 1
    if top_candidate and top_candidate.get("category") in (1, 2, 3):
        return int(top_candidate["category"])
    return 3


def _normalize_thread_item(item: dict[str, Any]) -> dict[str, Any]:
    cat = item.get("category") if isinstance(item.get("category"), dict) else {}
    author = item.get("author") if isinstance(item.get("author"), dict) else {}
    return {
        "id": str(item.get("id") or ""),
        "title": str(item.get("title") or ""),
        "url": str(item.get("url") or f"https://bbs.quantclass.cn/thread/{item.get('id', '')}"),
        "category_name": str(cat.get("name") or ""),
        "author_name": str(author.get("username") or ""),
        "is_essence": bool(item.get("is_essence")),
        "vote_count": int(item.get("vote_count") or 0),
        "hulu_count": int(item.get("hulu_count") or 0),
        "post_count": int(item.get("post_count") or 0),
        "created_at": str(item.get("created_at") or ""),
        "snippet": str(item.get("snippet") or "")[:180],
    }


def _compute_gap_metrics(
    matched_needs: list[dict[str, Any]],
    title_essence_threads: list[dict[str, Any]],
    broad_threads: list[dict[str, Any]],
    *,
    needs_has_more: bool = False,
    effective_essence_count: int | None = None,
) -> dict[str, Any]:
    """Compute calibrated, explainable 0-100 demand heat, supply scarcity, and composite gap score."""
    if not matched_needs:
        return {
            "gap_score": 0.0,
            "demand_heat": 0.0,
            "supply_scarcity": 100.0 if not title_essence_threads else 40.0,
            "newest_essence_date": None,
            "essence_age_days": None,
        }

    top_needs = sorted(matched_needs, key=lambda x: int(x.get("support_count") or 0), reverse=True)
    top5_sup = sum(int(n.get("support_count") or 0) for n in top_needs[:5])
    max_sup = int(top_needs[0].get("support_count") or 0)
    eff_need_hits = len(matched_needs) + (6 if needs_has_more else 0)

    # 1. Demand heat (0..100): smooth log scale combining top5 support volume + hit count + peak intensity
    demand_heat = min(
        100.0,
        round(math.log1p(top5_sup) * 14.5 + math.log1p(max_sup) * 3.5 + min(18.0, eff_need_hits * 1.2), 1),
    )

    # 2. Supply scarcity (0..100): anchored on dedicated TITLE-matched essence threads + recency + vote saturation
    n_ess = max(len(title_essence_threads), int(effective_essence_count or 0))
    if n_ess == 0:
        base_scarcity = 96.0
    elif n_ess <= 2:
        base_scarcity = 82.0
    elif n_ess <= 5:
        base_scarcity = 64.0
    elif n_ess <= 8:
        base_scarcity = 46.0
    else:
        base_scarcity = 30.0

    # Vote saturation adjustment (e.g. 1900-vote definitive mega-guide vs 100-vote partial note)
    top_vote = max((int(t.get("vote_count") or 0) for t in title_essence_threads), default=0)
    if n_ess > 0:
        if top_vote < 80:
            base_scarcity += 16.0
        elif top_vote < 200:
            base_scarcity += 8.0
        elif top_vote >= 800:
            base_scarcity -= 8.0

    # Recency / freshness bonus (older supply means room for a fresh 2026 solution)
    dates = [str(t.get("created_at") or "")[:10] for t in title_essence_threads if str(t.get("created_at") or "")[:10]]
    newest_date = max(dates) if dates else None
    age_days: int | None = None
    if newest_date:
        try:
            dt = datetime.strptime(newest_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            age_days = max(0, (datetime.now(timezone.utc) - dt).days)
            if age_days >= 240:
                base_scarcity += 20.0
            elif age_days >= 120:
                base_scarcity += 12.0
            elif age_days >= 60:
                base_scarcity += 5.0
        except ValueError:
            age_days = None

    # Mild penalty if general non-essence high-vote threads already abound when title essence is 0
    if n_ess == 0 and len(broad_threads) >= 8:
        base_scarcity -= 8.0

    supply_scarcity = round(max(10.0, min(100.0, base_scarcity)), 1)
    vip_unsolved_bonus = (
        8.0
        if any(
            n.get("author_role") in ("xingbuxing", "bigbro") and n.get("has_result") is False
            for n in matched_needs
        )
        else 0.0
    )
    gap_score = round(max(5.0, min(99.0, 0.45 * demand_heat + 0.55 * supply_scarcity + vip_unsolved_bonus)), 1)

    return {
        "gap_score": gap_score,
        "demand_heat": demand_heat,
        "supply_scarcity": supply_scarcity,
        "newest_essence_date": newest_date,
        "essence_age_days": age_days,
    }


class NeedsRadarService:
    """Orchestrates qc CLI reads/writes, SQLite caching, and structured UI payloads."""

    def __init__(self, bridge: QcBridge | None = None, storage: NeedsRadarStorage | None = None) -> None:
        self.bridge = bridge or QcBridge()
        self.storage = storage or NeedsRadarStorage()

    def build_dashboard_state(
        self,
        *,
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
        slim_snapshot: bool = False,
    ) -> dict[str, Any]:
        qc_info = self.bridge.check_installed()
        cached_needs = self.storage.list_needs(limit=90)
        seed_warning: str | None = None

        if auto_seed and not cached_needs and qc_info["installed"]:
            refresh = self.refresh_pain_points_window(pages=1)
            if not refresh.get("ok"):
                seed_warning = refresh.get("error")

        filtered_needs = self.storage.list_needs(
            category=category,
            query=query,
            only_unsupported=only_unsupported,
            author_role=author_role,
            has_hulu=has_hulu,
            has_result=has_result,
            published_week=published_week,
            in_window_only=not bool(query and query.strip()),
            sort_by=sort_by,
            limit=90,
        )
        window_cached = self.storage.list_needs(in_window_only=True, limit=200)
        all_cached = self.storage.list_needs(limit=300)
        if not window_cached and all_cached:
            window_cached = all_cached
            filtered_needs = self.storage.list_needs(
                category=category,
                query=query,
                only_unsupported=only_unsupported,
                author_role=author_role,
                has_hulu=has_hulu,
                has_result=has_result,
                published_week=published_week,
                sort_by=sort_by,
                limit=90,
            )
        window_meta = self.storage.get_meta("window_meta", {}) or {}

        cat_counts = {1: 0, 2: 0, 3: 0}
        role_counts = {"xingbuxing": 0, "bigbro": 0, "moderator": 0, "personal": 0}
        supported_by_me_count = 0
        for item in window_cached:
            if item.get("category") in cat_counts:
                cat_counts[item["category"]] += 1
            rk = item.get("author_role") or ""
            if rk in role_counts:
                role_counts[rk] += 1
            if item.get("supported_by_me"):
                supported_by_me_count += 1

        field_capabilities = {
            "authorRole": any(bool(n.get("author_role")) for n in all_cached),
            "hulu": any(n.get("has_hulu") is not None for n in all_cached),
            "result": any(n.get("has_result") is not None for n in all_cached),
            "week": any(bool(n.get("published_week")) for n in all_cached),
        }

        needs_truncated = False
        if slim_snapshot:
            slim_list = [{**n, "description": ""} for n in filtered_needs]
            if len(slim_list) > 45:
                returned_needs = slim_list[:45]
                needs_truncated = True
            else:
                returned_needs = slim_list
        else:
            returned_needs = filtered_needs

        return {
            "app": "qc-needs-radar",
            "activeTab": active_tab if active_tab in ("radar", "opportunities", "advisor") else "radar",
            "qcStatus": {
                "installed": qc_info["installed"],
                "path": qc_info["path"],
                "warning": seed_warning,
            },
            "windowMeta": {
                "sampledCount": len(window_cached),
                "totalCachedCount": len(all_cached),
                "filteredCount": len(filtered_needs),
                "needsTruncated": needs_truncated,
                "windowPages": window_meta.get("pages", 0),
                "hasMore": bool(window_meta.get("has_more", False)),
                "lastSyncedAt": window_meta.get("synced_at"),
                "supportedByMeCount": supported_by_me_count,
                "categoryCounts": cat_counts,
                "roleCounts": role_counts,
                "fieldCapabilities": field_capabilities,
                "scopeNote": "仅统计已拉取的公开需求，不代表全站总量",
            },
            "categories": list(NEED_CATEGORIES.values()),
            "sources": list(NEED_SOURCES.values()),
            "needs": returned_needs,
            "opportunities": self.storage.list_opportunity_cards(limit=30),
            "latestTriage": self.storage.get_latest_triage(),
            "triageHistory": self.storage.list_triage_history(limit=8),
        }

    def refresh_pain_points_window(self, *, pages: int = 1, page_size: int = 30) -> dict[str, Any]:
        """Fetch 1..3 bounded pages of public needs strictly via server next_offset."""
        safe_pages = max(1, min(MAX_WINDOW_PAGES, int(pages)))
        safe_limit = max(1, min(30, int(page_size)))
        collected: list[dict[str, Any]] = []
        next_offset: int | None = None
        has_more = False
        notice: str | None = None

        for page_idx in range(safe_pages):
            res = self.bridge.needs_list(limit=safe_limit, offset=next_offset)
            if not res.ok:
                return {
                    "ok": False,
                    "error": res.error or "拉取需求广场列表失败",
                    "error_code": res.error_code,
                    "retryable": res.retryable,
                    "notice": res.notice,
                    "partial_count": len(collected),
                    "dashboard": self.build_dashboard_state(active_tab="radar", auto_seed=False),
                }
            if res.notice:
                notice = res.notice
            batch = res.data if isinstance(res.data, list) else []
            collected.extend(batch)
            list_meta = res.meta.get("list") if isinstance(res.meta.get("list"), dict) else {}
            has_more = bool(list_meta.get("has_more", False))
            raw_next = list_meta.get("next_offset")
            if not has_more or raw_next is None:
                break
            next_offset = int(raw_next)

        self.storage.clear_window_needs()
        saved = self.storage.upsert_needs(collected, source="window")
        self.storage.set_meta(
            "window_meta",
            {
                "pages": safe_pages,
                "sampled_count": saved,
                "has_more": has_more,
                "synced_at": _now_iso(),
            },
        )
        return {
            "ok": True,
            "sampled_count": saved,
            "pages_fetched": safe_pages,
            "has_more": has_more,
            "notice": notice,
            "dashboard": self.build_dashboard_state(active_tab="radar", auto_seed=False),
        }

    def get_need_detail(self, need_id: str) -> dict[str, Any]:
        res = self.bridge.needs_show(need_id)
        if not res.ok or not isinstance(res.data, dict):
            return {
                "ok": False,
                "error": res.error or f"获取需求 #{need_id} 详情失败",
                "error_code": res.error_code,
                "retryable": res.retryable,
                "notice": res.notice,
            }
        item = res.data
        self.storage.upsert_needs([item], source="detail")
        cat = item.get("category")
        return {
            "ok": True,
            "need": {
                "id": str(item.get("id") or need_id),
                "title": str(item.get("title") or ""),
                "description": str(item.get("description") or ""),
                "category": cat,
                "category_label": format_category_label(cat),
                "support_count": int(item.get("support_count") or 0),
                "supported_by_me": bool(item.get("supported_by_me")),
                "url": str(item.get("url") or f"https://bbs.quantclass.cn/needs/{need_id}"),
            },
            "notice": res.notice,
        }

    def search_needs_cloud(self, *, query: str, limit: int = 30) -> dict[str, Any]:
        """Full-site cloud search for Tab 1 (supports #ID direct lookup + synonym probe recall)."""
        raw_q = (query or "").strip()[:64]
        if not raw_q:
            return {"ok": False, "error": "请输入搜索关键词或需求编号"}

        safe_limit = max(1, min(30, int(limit)))
        clean_q = raw_q.lstrip("#").strip() or raw_q
        local_by_id = {str(it["id"]): it for it in self.storage.list_needs(limit=300) if it.get("id")}

        merged: dict[str, dict[str, Any]] = {}
        queries_used: list[str] = []
        has_more = False
        exact_id: str | None = None

        # 1. Direct ID lookup if user entered '#46' or '46'
        if clean_q.isdigit():
            exact_id = clean_q
            id_res = self.bridge.needs_show(clean_q)
            if id_res.ok and isinstance(id_res.data, dict) and id_res.data.get("id"):
                d_item = dict(id_res.data)
                merged[str(d_item["id"])] = d_item
                queries_used.append(f"#{clean_q}")

        # 2. Primary cloud full-site search
        res = self.bridge.needs_search(clean_q, limit=safe_limit)
        if not res.ok and not merged:
            return {
                "ok": False,
                "error": res.error or "云端搜索失败",
                "error_code": res.error_code,
                "retryable": res.retryable,
            }
        if res.ok:
            queries_used.append(clean_q)
            s_meta = res.meta.get("search") if isinstance(res.meta.get("search"), dict) else {}
            has_more = bool(s_meta.get("has_more", False))
            for item in (res.data if isinstance(res.data, list) else []):
                nid = str(item.get("id") or "").strip()
                if nid and nid not in merged:
                    merged[nid] = dict(item)

        # 3. Synonym expansion recall if primary literal query returned few hits (e.g. '比特币' -> '大饼')
        if not clean_q.isdigit() and len(merged) < 5:
            for probe in build_search_queries(clean_q, max_queries=2):
                if probe.lower() == clean_q.lower() or probe in queries_used:
                    continue
                sub_res = self.bridge.needs_search(probe, limit=20)
                if sub_res.ok:
                    queries_used.append(probe)
                    sub_meta = sub_res.meta.get("search") if isinstance(sub_res.meta.get("search"), dict) else {}
                    has_more = has_more or bool(sub_meta.get("has_more", False))
                    for item in (sub_res.data if isinstance(sub_res.data, list) else []):
                        nid = str(item.get("id") or "").strip()
                        if nid and nid not in merged:
                            merged[nid] = dict(item)

        raw_items = list(merged.values())
        if raw_items:
            # Cache into SQLite with source='search' (in_window=0, never pollutes window counts)
            self.storage.upsert_needs(raw_items, source="search")

        normalized: list[dict[str, Any]] = []
        q_low = clean_q.lower()
        for item in raw_items:
            nid = str(item.get("id") or "")
            cached = local_by_id.get(nid, {})
            cat = item.get("category") if item.get("category") is not None else cached.get("category")
            desc = str(item.get("description") or cached.get("description") or "")
            snippet = str(item.get("snippet") or cached.get("snippet") or (desc[:240] if desc else ""))
            normalized.append(
                {
                    "id": nid,
                    "title": str(item.get("title") or ""),
                    "snippet": snippet,
                    "description": desc,
                    "category": cat,
                    "category_label": format_category_label(cat),
                    "support_count": int(item.get("support_count") or 0),
                    "supported_by_me": bool(item.get("supported_by_me")),
                    "url": str(item.get("url") or f"https://bbs.quantclass.cn/needs/{nid}"),
                    "source": "search",
                }
            )

        normalized.sort(
            key=lambda x: (
                1 if (exact_id and x["id"] == exact_id) else 0,
                1 if q_low in x["title"].lower() else 0,
                int(x["support_count"]),
                int(x["id"]) if x["id"].isdigit() else 0,
            ),
            reverse=True,
        )

        return {
            "ok": True,
            "query": raw_q,
            "queries_used": queries_used,
            "count": len(normalized),
            "count_label": f"{len(normalized)}+" if has_more else str(len(normalized)),
            "has_more": has_more,
            "items": normalized,
            "dashboard": self.build_dashboard_state(active_tab="radar", auto_seed=False),
        }

    def collect_similar_needs(
        self,
        *,
        user_idea: str,
        queries: list[str] | None = None,
        limit_per_query: int = 12,
        fetch_top_details: int = 5,
    ) -> dict[str, Any]:
        """Hybrid two-stage similarity retrieval: multi-probe search + local cache union + BM25F/synonym ranking."""
        idea = user_idea.strip()
        if not idea:
            return {"ok": False, "error": "请提供你的需求想法（user_idea）。"}

        auto_probes = build_search_queries(idea, max_queries=MAX_SEARCH_QUERIES)
        q_list: list[str] = []
        for q in [*(queries or []), *auto_probes]:
            cleaned = str(q or "").strip()[:48]
            if cleaned and cleaned not in q_list:
                q_list.append(cleaned)
            if len(q_list) >= MAX_SEARCH_QUERIES:
                break
        if not q_list:
            q_list = [idea[:18]]

        local_corpus = self.storage.list_needs(limit=250)
        local_by_id = {str(it["id"]): it for it in local_corpus if it.get("id")}

        merged: dict[str, dict[str, Any]] = {}
        query_errors: list[dict[str, Any]] = []
        for q in q_list:
            res = self.bridge.needs_search(q, limit=min(15, max(1, int(limit_per_query))))
            if not res.ok:
                query_errors.append({"query": q, "error": res.error, "error_code": res.error_code})
                continue
            for item in (res.data if isinstance(res.data, list) else []):
                nid = str(item.get("id") or "").strip()
                if not nid:
                    continue
                if nid not in merged:
                    item_copy = dict(item)
                    if nid in local_by_id and local_by_id[nid].get("description") and not item_copy.get("description"):
                        item_copy["description"] = local_by_id[nid]["description"]
                    item_copy["matched_queries"] = [q]
                    merged[nid] = item_copy
                else:
                    if q not in merged[nid]["matched_queries"]:
                        merged[nid]["matched_queries"].append(q)

        # Union with local cached needs so synonym-only matches (e.g. 比特币 -> 大饼) never slip through
        union_candidates = list(merged.values())
        for nid, loc_item in local_by_id.items():
            if nid not in merged:
                union_candidates.append({**loc_item, "matched_queries": []})

        # Stage 1: broad recall pre-rank to pick best candidates needing full `needs_show` text
        pre_rank = rank_similar_needs(
            idea,
            union_candidates,
            corpus_extras=local_corpus,
            min_similarity=0.18,
            max_results=12,
        )
        top_pre_ids = [str(c["id"]) for c in pre_rank["ranked"]]
        cand_map = {str(c["id"]): c for c in union_candidates if c.get("id")}

        fetched_details: list[dict[str, Any]] = []
        details_budget = max(0, min(6, int(fetch_top_details)))
        for nid in top_pre_ids:
            if details_budget <= 0:
                break
            target = cand_map.get(nid)
            if not target or target.get("description"):
                continue
            detail = self.bridge.needs_show(nid)
            details_budget -= 1
            if detail.ok and isinstance(detail.data, dict):
                target["description"] = detail.data.get("description") or target.get("snippet") or ""
                target["support_count"] = detail.data.get("support_count", target.get("support_count", 0))
                target["supported_by_me"] = detail.data.get("supported_by_me", target.get("supported_by_me", False))
                target["category"] = detail.data.get("category", target.get("category"))
                fetched_details.append(target)

        # Persist remote hits + newly fetched full descriptions into SQLite without touching window membership
        to_persist = list(merged.values()) + [d for d in fetched_details if str(d.get("id")) not in merged]
        if to_persist:
            self.storage.upsert_needs(to_persist, source="search")

        # Stage 2: final calibrated ranking on full descriptions with strict specificity noise gate
        final_rank = rank_similar_needs(
            idea,
            list(cand_map.values()),
            corpus_extras=local_corpus,
            min_similarity=0.28,
            max_results=8,
        )
        shown_candidates = final_rank["ranked"]
        for c in shown_candidates:
            c["category_label"] = format_category_label(c.get("category"))

        verdict = final_rank["verdict"]
        noise_filtered = int(final_rank.get("filtered_noise_count") or 0)
        inferred_cat = _infer_need_category(idea, shown_candidates[0] if shown_candidates else None)

        if verdict == "support_existing" and shown_candidates:
            top = shown_candidates[0]
            notes = (
                f"检索「{'、'.join(q_list)}」找到 {len(shown_candidates)} 条相近需求，"
                f"最接近的是 #{top['id']}（重合度 {top['similarity_pct']}%）。"
                "如果诉求一致，直接点 +1 更能集中票数；若有不同侧重点可在右侧补充后提交。"
            )
        elif verdict == "needs_review" and shown_candidates:
            top = shown_candidates[0]
            notes = (
                f"检索「{'、'.join(q_list)}」找到 {len(shown_candidates)} 条部分相关的需求（最高重合度 {top['similarity_pct']}%），"
                "切入点不完全相同。可以先核对左侧摘要，确认不重复后再提交右侧草稿。"
            )
        else:
            noise_hint = f"（已自动过滤 {noise_filtered} 条仅泛词沾边的弱相关项）" if noise_filtered > 0 else ""
            notes = f"用「{'、'.join(q_list)}」查了一遍{noise_hint}，暂未发现重复需求，可在右侧补充细节后提交。"

        session = self.storage.save_triage_session(
            {
                "user_idea": idea,
                "verdict": verdict,
                "comparison_notes": notes,
                "similar_needs": [
                    {
                        "id": str(c.get("id")),
                        "title": str(c.get("title") or ""),
                        "snippet": str(c.get("evidence_excerpt") or c.get("description") or c.get("snippet") or "")[:360],
                        "category": c.get("category"),
                        "category_label": c.get("category_label"),
                        "support_count": int(c.get("support_count") or 0),
                        "supported_by_me": bool(c.get("supported_by_me")),
                        "url": str(c.get("url") or f"https://bbs.quantclass.cn/needs/{c.get('id')}"),
                        "matched_queries": c.get("matched_queries") or [],
                        "matched_terms": c.get("matched_terms") or [],
                        "similarity": c.get("similarity"),
                        "similarity_pct": c.get("similarity_pct"),
                        "match_level": c.get("match_level"),
                        "evidence_excerpt": c.get("evidence_excerpt") or "",
                        "similarity_note": c.get("similarity_note") or "",
                    }
                    for c in shown_candidates
                ],
                "draft_title": idea[:40],
                "draft_category": inferred_cat,
                "draft_description": (
                    f"背景：\n{idea}\n\n"
                    "具体想法：\n（说明想实现什么功能，或希望解决什么问题）\n\n"
                    "使用场景：\n（补充大概在什么策略、什么周期下会用到）"
                ),
            }
        )

        return {
            "ok": True,
            "queries_used": q_list,
            "query_errors": query_errors,
            "candidates_count": len(shown_candidates),
            "filtered_noise_count": noise_filtered,
            "candidates": shown_candidates,
            "verified_categories": NEED_CATEGORIES,
            "triage": session,
            "dashboard": self.build_dashboard_state(active_tab="advisor", auto_seed=False),
        }

    def load_triage_session(self, session_id: int) -> dict[str, Any]:
        triage = self.storage.get_latest_triage(session_id=int(session_id))
        if not triage:
            return {"ok": False, "error": f"未找到查重记录 #{session_id}"}
        dash = self.build_dashboard_state(active_tab="advisor", auto_seed=False)
        dash["latestTriage"] = triage
        return {"ok": True, "triage": triage, "dashboard": dash}

    def present_need_advisor(
        self,
        *,
        user_idea: str,
        verdict: str,
        comparison_notes: str,
        similar_needs: list[dict[str, Any]],
        draft_title: str = "",
        draft_category: int | None = None,
        draft_description: str = "",
    ) -> dict[str, Any]:
        """Save AI-synthesized similarity comparison & polished draft and open Advisor tab."""
        safe_verdict = verdict if verdict in ("support_existing", "create_new", "needs_review") else "needs_review"
        safe_cat = draft_category if draft_category in (1, 2, 3) else None

        ranked_lookup: dict[str, dict[str, Any]] = {}
        if user_idea.strip() and similar_needs:
            enrich_res = rank_similar_needs(user_idea, similar_needs, min_similarity=0.05, max_results=10)
            ranked_lookup = {str(r["id"]): r for r in enrich_res["ranked"]}

        normalized_similar = []
        for s in similar_needs[:10]:
            sid = str(s.get("id") or "")
            cat = s.get("category")
            auto_r = ranked_lookup.get(sid, {})
            normalized_similar.append(
                {
                    "id": sid,
                    "title": str(s.get("title") or ""),
                    "snippet": str(s.get("snippet") or s.get("description") or "")[:360],
                    "category": cat,
                    "category_label": format_category_label(cat),
                    "support_count": int(s.get("support_count") or 0),
                    "supported_by_me": bool(s.get("supported_by_me")),
                    "url": str(s.get("url") or f"https://bbs.quantclass.cn/needs/{sid}"),
                    "similarity_pct": s.get("similarity_pct") or auto_r.get("similarity_pct"),
                    "match_level": s.get("match_level") or auto_r.get("match_level"),
                    "matched_terms": s.get("matched_terms") or auto_r.get("matched_terms") or [],
                    "evidence_excerpt": str(s.get("evidence_excerpt") or auto_r.get("evidence_excerpt") or ""),
                    "similarity_note": str(s.get("similarity_note") or auto_r.get("similarity_note") or ""),
                    "difference_note": str(s.get("difference_note") or ""),
                }
            )
        session = self.storage.save_triage_session(
            {
                "user_idea": user_idea,
                "verdict": safe_verdict,
                "comparison_notes": comparison_notes,
                "similar_needs": normalized_similar,
                "draft_title": draft_title,
                "draft_category": safe_cat,
                "draft_description": draft_description,
            }
        )
        return {
            "ok": True,
            "triage": session,
            "dashboard": self.build_dashboard_state(active_tab="advisor", auto_seed=False),
        }

    def scan_topic_gap_raw(
        self,
        *,
        topic: str,
        needs_limit: int = 25,
        threads_limit: int = 15,
        also_refresh_window_pages: int = 0,
    ) -> dict[str, Any]:
        """Cross-reference demand (needs search) vs supply (BBS essence & top-voted threads) for a topic."""
        raw_topic = topic.strip()[:64]
        if not raw_topic:
            return {"ok": False, "error": "请提供方向关键词（例如：选币、ETF、实盘、滑点、因子）。"}
        clean_topic = extract_primary_topic_keyword(raw_topic)

        if also_refresh_window_pages > 0:
            self.refresh_pain_points_window(pages=min(MAX_WINDOW_PAGES, also_refresh_window_pages))

        safe_needs_limit = min(30, max(1, int(needs_limit)))
        safe_threads_limit = min(20, max(1, int(threads_limit)))
        needs_res = self.bridge.needs_search(clean_topic, limit=safe_needs_limit)
        # Use title-focused essence search to measure TRUE dedicated essence supply (not incidental body mentions)
        essence_res = self.bridge.bbs_search(
            clean_topic, essence=True, only="title", order="votes", limit=safe_threads_limit
        )
        top_votes_res = self.bridge.bbs_search(
            clean_topic, essence=False, only="title", order="votes", limit=safe_threads_limit
        )

        needs_meta = needs_res.meta.get("search") if isinstance(needs_res.meta.get("search"), dict) else {}
        needs_has_more = bool(needs_meta.get("has_more", False))

        essence_meta = essence_res.meta.get("search") if isinstance(essence_res.meta.get("search"), dict) else {}
        essence_has_more = bool(essence_meta.get("has_more", False))
        essence_total_raw = essence_meta.get("total")
        essence_total_capped = bool(essence_meta.get("total_capped", False))

        raw_matched_needs = needs_res.data if (needs_res.ok and isinstance(needs_res.data, list)) else []
        # Filter out loose single-character noise (e.g. searching "反T" matching "ETF" on "T") when exact term hits exist
        topic_low = clean_topic.lower()
        exact_matched = [
            n
            for n in raw_matched_needs
            if topic_low in f"{n.get('title') or ''} {n.get('snippet') or ''}".lower()
        ]
        matched_needs = exact_matched if exact_matched else raw_matched_needs
        if matched_needs:
            self.storage.upsert_needs(matched_needs, source="search")

        essence_threads = [_normalize_thread_item(t) for t in (essence_res.data if (essence_res.ok and isinstance(essence_res.data, list)) else [])]
        top_threads = [_normalize_thread_item(t) for t in (top_votes_res.data if (top_votes_res.ok and isinstance(top_votes_res.data, list)) else [])]

        # Deduplicate merged supply threads (dedicated title essence first, then highest-voted title threads)
        seen_tids: set[str] = set()
        merged_threads: list[dict[str, Any]] = []
        for t in essence_threads + top_threads:
            if t["id"] and t["id"] not in seen_tids:
                seen_tids.add(t["id"])
                merged_threads.append(t)

        if isinstance(essence_total_raw, int) and essence_total_raw > len(essence_threads):
            effective_essence_count = essence_total_raw
            essence_count_label = f"{essence_total_raw}+" if essence_total_capped else str(essence_total_raw)
            essence_truncated = True
        elif essence_has_more:
            effective_essence_count = len(essence_threads) + 5
            essence_count_label = f"{len(essence_threads)}+"
            essence_truncated = True
        else:
            effective_essence_count = len(essence_threads)
            essence_count_label = str(len(essence_threads))
            essence_truncated = False

        metrics = _compute_gap_metrics(
            matched_needs,
            essence_threads,
            merged_threads,
            needs_has_more=needs_has_more,
            effective_essence_count=effective_essence_count,
        )
        gap_score = metrics["gap_score"]
        sorted_needs = sorted(matched_needs, key=lambda x: int(x.get("support_count") or 0), reverse=True)
        total_supports = sum(int(n.get("support_count") or 0) for n in sorted_needs)
        needs_count_label = f"{len(sorted_needs)}+" if (needs_has_more and len(sorted_needs) > 0) else str(len(sorted_needs))

        # Build instant algorithmic opportunity cards (zero LLM token cost)
        auto_cards: list[dict[str, Any]] = []
        if sorted_needs:
            top_need = sorted_needs[0]
            newest_hint = (
                f"前排高籽帖最新在 {metrics['newest_essence_date']}（约 {metrics['essence_age_days']} 天前）"
                if metrics["newest_essence_date"]
                else "暂时没搜到标题带这个词的精华帖"
            )
            demand_text = (
                f"云端搜到 {needs_count_label} 条相关需求（前 {len(sorted_needs)} 条合计 {total_supports} 个 +1）；"
                f"票数最高的是 #{top_need.get('id')}（{top_need.get('support_count', 0)} 个 +1）。"
                if needs_has_more
                else f"云端共搜到 {needs_count_label} 条相关需求，合计 {total_supports} 个 +1；"
                f"票数最高的是 #{top_need.get('id')}（{top_need.get('support_count', 0)} 个 +1）。"
            )
            supply_count_clause = (
                f"标题带「{clean_topic}」的精华帖有 {essence_count_label} 篇（取高籽前 {len(essence_threads)} 篇评估，{newest_hint}）。"
                if essence_truncated
                else f"标题带「{clean_topic}」的精华帖共 {essence_count_label} 篇，{newest_hint}。"
            )
            auto_cards.append(
                {
                    "title": f"{clean_topic}：{top_need.get('title', '')[:36]}",
                    "gap_score": gap_score,
                    "demand_summary": demand_text,
                    "supply_summary": (
                        supply_count_clause
                        + ("这块写的人还很少，适合发帖或做个小工具。" if metrics["supply_scarcity"] >= 60 else "已有不少精华帖，想写的话可以挑更细的问题切入。")
                    ),
                    "related_needs": [
                        {
                            "id": str(n.get("id")),
                            "title": str(n.get("title") or ""),
                            "support_count": int(n.get("support_count") or 0),
                            "category_label": format_category_label(n.get("category")),
                            "url": str(n.get("url") or f"https://bbs.quantclass.cn/needs/{n.get('id')}"),
                        }
                        for n in sorted_needs[:5]
                    ],
                    "related_threads": merged_threads[:5],
                    "metrics": {
                        "demand_heat": metrics["demand_heat"],
                        "supply_scarcity": metrics["supply_scarcity"],
                        "needs_count": len(sorted_needs),
                        "needs_has_more": needs_has_more,
                        "needs_count_label": needs_count_label,
                        "essence_count": len(essence_threads),
                        "essence_has_more": essence_truncated,
                        "essence_count_label": essence_count_label,
                        "total_supports": total_supports,
                    },
                    "suggested_outline": [
                        f"1. 从大家都在问的问题入手（比如需求 #{top_need.get('id')}，已有 {top_need.get('support_count', 0)} 个 +1）",
                        f"2. 交代一下论坛现有讨论做到哪一步了（{newest_hint}）",
                        "3. 贴出能直接跑的代码、实测对比表或现成脚本",
                        "4. 把回测周期、手续费滑点、什么行情下不好使说清楚",
                    ],
                }
            )
            self.storage.save_opportunity_cards(clean_topic, auto_cards, origin="auto")

        return {
            "ok": True,
            "topic": clean_topic,
            "gap_score": gap_score,
            "needs_has_more": needs_has_more,
            "needs_count_label": needs_count_label,
            "essence_has_more": essence_truncated,
            "essence_count_label": essence_count_label,
            "metrics": metrics,
            "errors": {
                "needs_search": needs_res.error if not needs_res.ok else None,
                "essence_search": essence_res.error if not essence_res.ok else None,
                "votes_search": top_votes_res.error if not top_votes_res.ok else None,
            },
            "matched_needs": [
                {
                    **n,
                    "category_label": format_category_label(n.get("category")),
                }
                for n in sorted_needs
            ],
            "essence_threads": essence_threads,
            "top_voted_threads": merged_threads[:10],
            "auto_cards": auto_cards,
            "dashboard": self.build_dashboard_state(active_tab="opportunities", auto_seed=False),
        }

    def delete_opportunity_card(self, card_id: int) -> dict[str, Any]:
        deleted = self.storage.delete_opportunity_card(card_id)
        return {
            "ok": deleted,
            "deleted_id": card_id,
            "dashboard": self.build_dashboard_state(active_tab="opportunities", auto_seed=False),
        }

    def save_opportunity_report(self, *, topic: str, cards: list[dict[str, Any]]) -> dict[str, Any]:
        """Persist AI-curated opportunity cards with tailored angles & post outlines."""
        if not cards:
            return {"ok": False, "error": "cards 列表不能为空"}
        saved = self.storage.save_opportunity_cards(topic, cards, origin="ai")
        return {
            "ok": True,
            "saved_count": len(cards),
            "total_cards": len(saved),
            "dashboard": self.build_dashboard_state(active_tab="opportunities", auto_seed=False),
        }

    def confirm_support_need(
        self,
        *,
        need_id: str,
        action: str = "support",
        confirmed: bool = False,
        active_tab: str = "radar",
    ) -> dict[str, Any]:
        nid = str(need_id).strip()
        if not nid:
            return {"ok": False, "error": "need_id 不能为空"}
        is_support = action != "unsupport"
        verb = "+1 支持" if is_support else "撤销 +1 支持"

        if not confirmed:
            detail = self.get_need_detail(nid)
            target = detail.get("need") if detail.get("ok") else {"id": nid, "title": f"需求 #{nid}"}
            return {
                "ok": False,
                "status": "confirmation_required",
                "action": "support" if is_support else "unsupport",
                "message": f"请确认是否对需求 #{nid}（{target.get('title', '')}）执行「{verb}」？（注意：需求广场是 +1 支持，不是给帖子投籽）",
                "preview": target,
            }

        res = self.bridge.needs_support(nid, confirmed=True) if is_support else self.bridge.needs_unsupport(nid, confirmed=True)
        if res.ok:
            new_count = res.data.get("support_count") if isinstance(res.data, dict) else None
            self.storage.update_need_support(nid, supported_by_me=is_support, support_count=new_count)
        return {
            "ok": res.ok,
            "action": "support" if is_support else "unsupport",
            "need_id": nid,
            "data": res.data,
            "error": res.error,
            "error_code": res.error_code,
            "retryable": res.retryable,
            "outcome": res.outcome,
            "notice": res.notice,
            "dashboard": self.build_dashboard_state(active_tab=active_tab, auto_seed=False),
        }

    def confirm_create_need(
        self,
        *,
        title: str,
        description: str,
        category: int,
        confirmed: bool = False,
    ) -> dict[str, Any]:
        clean_title = title.strip()
        clean_desc = description.strip()
        if not clean_title or not clean_desc:
            return {"ok": False, "error": "标题与完整描述均不能为空"}
        if category not in (1, 2, 3):
            return {
                "ok": False,
                "error": "分类必须为已核实的 1（A）、2（B）或 3（其他），禁止猜测未核实分类编号。",
                "verified_categories": NEED_CATEGORIES,
            }

        cat_label = format_category_label(category)
        if not confirmed:
            return {
                "ok": False,
                "status": "confirmation_required",
                "action": "create",
                "message": "请最终确认以下需求标题、已核实分类与完整描述；确认后才会真正提交（提交后进入审核，待审核不等于已公开）。",
                "preview": {
                    "title": clean_title,
                    "category": category,
                    "category_label": cat_label,
                    "description": clean_desc,
                },
            }

        res = self.bridge.needs_create(clean_title, clean_desc, category, confirmed=True)
        return {
            "ok": res.ok,
            "action": "create",
            "data": res.data,
            "error": res.error,
            "error_code": res.error_code,
            "retryable": res.retryable,
            "outcome": res.outcome,
            "notice": res.notice or ("需求已提交进入审核队列，待审核不等于已公开。" if res.ok else None),
            "dashboard": self.build_dashboard_state(active_tab="advisor", auto_seed=False),
        }

    def confirm_edit_need(
        self,
        *,
        need_id: str,
        title: str | None = None,
        description: str | None = None,
        category: int | None = None,
        confirmed: bool = False,
    ) -> dict[str, Any]:
        nid = str(need_id).strip()
        if not nid:
            return {"ok": False, "error": "need_id 不能为空"}
        if not confirmed:
            return {
                "ok": False,
                "status": "confirmation_required",
                "action": "edit",
                "message": f"请确认是否编辑本人需求 #{nid}？（限本人需求，请核对目标与变更内容）",
                "preview": {
                    "need_id": nid,
                    "title": title,
                    "category": category,
                    "category_label": format_category_label(category) if category is not None else None,
                    "description": description,
                },
            }
        res = self.bridge.needs_edit(nid, title=title, description=description, category=category, confirmed=True)
        return {
            "ok": res.ok,
            "action": "edit",
            "need_id": nid,
            "data": res.data,
            "error": res.error,
            "retryable": res.retryable,
            "outcome": res.outcome,
            "notice": res.notice,
            "dashboard": self.build_dashboard_state(active_tab="advisor", auto_seed=False),
        }

    def confirm_delete_need(self, *, need_id: str, confirmed: bool = False) -> dict[str, Any]:
        nid = str(need_id).strip()
        if not nid:
            return {"ok": False, "error": "need_id 不能为空"}
        if not confirmed:
            return {
                "ok": False,
                "status": "confirmation_required",
                "action": "delete",
                "message": f"高风险操作：请确认是否永久删除本人需求 #{nid}？",
                "preview": {"need_id": nid},
            }
        res = self.bridge.needs_delete(nid, confirmed=True)
        return {
            "ok": res.ok,
            "action": "delete",
            "need_id": nid,
            "data": res.data,
            "error": res.error,
            "retryable": res.retryable,
            "outcome": res.outcome,
            "notice": res.notice,
            "dashboard": self.build_dashboard_state(active_tab="radar", auto_seed=False),
        }
