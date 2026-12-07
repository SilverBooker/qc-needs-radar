"""SQLite persistence layer for qc-needs-radar."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import (
    format_category_label,
    format_source_role_label,
    get_db_path,
    normalize_need_source_role,
)


def _extract_extended_need_fields(item: dict[str, Any]) -> tuple[str, str, int | None, int | None, str]:
    """Extract optional Needs Plaza filter fields when present in qc JSON (never fabricates)."""
    author_obj = item.get("author") if isinstance(item.get("author"), dict) else {}
    author_name = str(
        item.get("author_name")
        or author_obj.get("username")
        or author_obj.get("name")
        or item.get("publisher_name")
        or ""
    ).strip()

    raw_role = (
        item.get("author_role")
        or item.get("source_role")
        or item.get("source_type")
        or item.get("publisher_role")
        or item.get("role")
        or author_obj.get("role")
    )
    if not raw_role and item.get("source") in ("邢不行", "big bro", "bigbro", "版主", "个人", "xingbuxing", "moderator", "personal"):
        raw_role = item.get("source")
    if not raw_role and author_name == "邢不行":
        raw_role = "邢不行"
    author_role = normalize_need_source_role(raw_role)

    has_hulu: int | None = None
    for hk in ("has_hulu", "is_hulu", "rewarded_hulu"):
        if hk in item and item[hk] is not None:
            has_hulu = 1 if bool(item[hk]) else 0
            break
    if has_hulu is None:
        for cnt_k in ("hulu_count", "reward_hulu", "hulu"):
            if cnt_k in item and item[cnt_k] is not None:
                try:
                    has_hulu = 1 if int(item[cnt_k]) > 0 else 0
                except (TypeError, ValueError):
                    has_hulu = 1 if bool(item[cnt_k]) else 0
                break

    has_result: int | None = None
    for rk in ("has_result", "has_outcome", "has_achievement", "is_resolved"):
        if rk in item and item[rk] is not None:
            has_result = 1 if bool(item[rk]) else 0
            break
    if has_result is None:
        for list_k in ("results", "outcomes", "achievements", "result_threads", "result_count", "achievement_count"):
            if list_k in item and item[list_k] is not None:
                val = item[list_k]
                if isinstance(val, (list, tuple, dict)):
                    has_result = 1 if len(val) > 0 else 0
                else:
                    try:
                        has_result = 1 if int(val) > 0 else 0
                    except (TypeError, ValueError):
                        has_result = 1 if bool(val) else 0
                break

    published_week = str(
        item.get("published_week")
        or item.get("publish_week")
        or item.get("week")
        or (str(item.get("created_at") or "")[:10] if item.get("created_at") else "")
    ).strip()

    return author_role, author_name, has_hulu, has_result, published_week


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class NeedsRadarStorage:
    """Thread-safe lightweight SQLite store for cached needs, triage drafts, and opportunity cards."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or get_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS needs_cache (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    snippet TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL DEFAULT '',
                    category INTEGER,
                    category_label TEXT NOT NULL DEFAULT '',
                    support_count INTEGER NOT NULL DEFAULT 0,
                    supported_by_me INTEGER NOT NULL DEFAULT 0,
                    url TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'window',
                    in_window INTEGER NOT NULL DEFAULT 0,
                    author_role TEXT NOT NULL DEFAULT '',
                    author_name TEXT NOT NULL DEFAULT '',
                    has_hulu INTEGER,
                    has_result INTEGER,
                    published_week TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS opportunity_cards (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    topic TEXT NOT NULL,
                    title TEXT NOT NULL,
                    gap_score REAL NOT NULL DEFAULT 0,
                    demand_summary TEXT NOT NULL DEFAULT '',
                    supply_summary TEXT NOT NULL DEFAULT '',
                    related_needs_json TEXT NOT NULL DEFAULT '[]',
                    related_threads_json TEXT NOT NULL DEFAULT '[]',
                    suggested_outline_json TEXT NOT NULL DEFAULT '[]',
                    metrics_json TEXT NOT NULL DEFAULT '{}',
                    origin TEXT NOT NULL DEFAULT 'auto',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS triage_sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_idea TEXT NOT NULL,
                    verdict TEXT NOT NULL DEFAULT 'needs_review',
                    comparison_notes TEXT NOT NULL DEFAULT '',
                    similar_needs_json TEXT NOT NULL DEFAULT '[]',
                    draft_title TEXT NOT NULL DEFAULT '',
                    draft_category INTEGER,
                    draft_description TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS kv_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            # Backward-compatible schema migrations for existing user databases
            need_cols = {r["name"] for r in conn.execute("PRAGMA table_info(needs_cache)").fetchall()}
            if "in_window" not in need_cols:
                conn.execute("ALTER TABLE needs_cache ADD COLUMN in_window INTEGER NOT NULL DEFAULT 0")
                conn.execute("UPDATE needs_cache SET in_window = 1 WHERE source = 'window'")
            if "author_role" not in need_cols:
                conn.execute("ALTER TABLE needs_cache ADD COLUMN author_role TEXT NOT NULL DEFAULT ''")
            if "author_name" not in need_cols:
                conn.execute("ALTER TABLE needs_cache ADD COLUMN author_name TEXT NOT NULL DEFAULT ''")
            if "has_hulu" not in need_cols:
                conn.execute("ALTER TABLE needs_cache ADD COLUMN has_hulu INTEGER")
            if "has_result" not in need_cols:
                conn.execute("ALTER TABLE needs_cache ADD COLUMN has_result INTEGER")
            if "published_week" not in need_cols:
                conn.execute("ALTER TABLE needs_cache ADD COLUMN published_week TEXT NOT NULL DEFAULT ''")

            opp_cols = {r["name"] for r in conn.execute("PRAGMA table_info(opportunity_cards)").fetchall()}
            if "metrics_json" not in opp_cols:
                conn.execute("ALTER TABLE opportunity_cards ADD COLUMN metrics_json TEXT NOT NULL DEFAULT '{}'")

    def set_meta(self, key: str, value: Any) -> None:
        payload = json.dumps(value, ensure_ascii=False)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO kv_meta (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (key, payload, _now_iso()),
            )

    def get_meta(self, key: str, default: Any = None) -> Any:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM kv_meta WHERE key = ?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:
            return default

    def upsert_needs(self, items: list[dict[str, Any]], *, source: str = "window") -> int:
        now = _now_iso()
        in_win = 1 if source == "window" else 0
        count = 0
        with self._connect() as conn:
            for item in items:
                nid = str(item.get("id", "")).strip()
                if not nid:
                    continue
                cat = item.get("category")
                cat_int = int(cat) if isinstance(cat, (int, str)) and str(cat).isdigit() else None
                cat_label = format_category_label(cat_int)
                desc = str(item.get("description") or "")
                snippet = str(item.get("snippet") or (desc[:240] if desc else ""))
                author_role, author_name, has_hulu, has_result, published_week = _extract_extended_need_fields(item)
                conn.execute(
                    """
                    INSERT INTO needs_cache
                        (id, title, snippet, description, category, category_label,
                         support_count, supported_by_me, url, source, in_window,
                         author_role, author_name, has_hulu, has_result, published_week, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        title = excluded.title,
                        snippet = CASE WHEN excluded.snippet != '' THEN excluded.snippet ELSE needs_cache.snippet END,
                        description = CASE WHEN excluded.description != '' THEN excluded.description ELSE needs_cache.description END,
                        category = COALESCE(excluded.category, needs_cache.category),
                        category_label = CASE WHEN excluded.category IS NOT NULL THEN excluded.category_label ELSE needs_cache.category_label END,
                        support_count = excluded.support_count,
                        supported_by_me = excluded.supported_by_me,
                        url = CASE WHEN excluded.url != '' THEN excluded.url ELSE needs_cache.url END,
                        source = CASE WHEN excluded.source = 'window' THEN 'window' ELSE needs_cache.source END,
                        in_window = CASE WHEN excluded.in_window = 1 THEN 1 ELSE needs_cache.in_window END,
                        author_role = CASE WHEN excluded.author_role != '' THEN excluded.author_role ELSE needs_cache.author_role END,
                        author_name = CASE WHEN excluded.author_name != '' THEN excluded.author_name ELSE needs_cache.author_name END,
                        has_hulu = COALESCE(excluded.has_hulu, needs_cache.has_hulu),
                        has_result = COALESCE(excluded.has_result, needs_cache.has_result),
                        published_week = CASE WHEN excluded.published_week != '' THEN excluded.published_week ELSE needs_cache.published_week END,
                        updated_at = excluded.updated_at
                    """,
                    (
                        nid,
                        str(item.get("title") or ""),
                        snippet,
                        desc,
                        cat_int,
                        cat_label,
                        int(item.get("support_count") or 0),
                        1 if item.get("supported_by_me") else 0,
                        str(item.get("url") or f"https://bbs.quantclass.cn/needs/{nid}"),
                        source,
                        in_win,
                        author_role,
                        author_name,
                        has_hulu,
                        has_result,
                        published_week,
                        now,
                    ),
                )
                count += 1
        return count

    def clear_window_needs(self) -> None:
        """Reset current window flag without deleting cached full descriptions or search hits."""
        with self._connect() as conn:
            conn.execute("UPDATE needs_cache SET in_window = 0 WHERE in_window = 1")

    def update_need_support(self, need_id: str, supported_by_me: bool, support_count: int | None = None) -> None:
        with self._connect() as conn:
            if support_count is not None:
                conn.execute(
                    """
                    UPDATE needs_cache
                    SET supported_by_me = ?, support_count = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (1 if supported_by_me else 0, int(support_count), _now_iso(), str(need_id)),
                )
            else:
                delta = 1 if supported_by_me else -1
                conn.execute(
                    """
                    UPDATE needs_cache
                    SET supported_by_me = ?,
                        support_count = MAX(0, support_count + CASE WHEN supported_by_me != ? THEN ? ELSE 0 END),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (1 if supported_by_me else 0, 1 if supported_by_me else 0, delta, _now_iso(), str(need_id)),
                )

    def list_needs(
        self,
        *,
        category: int | None = None,
        query: str | None = None,
        only_unsupported: bool = False,
        author_role: str | None = None,
        has_hulu: bool | None = None,
        has_result: bool | None = None,
        published_week: str | None = None,
        source: str | None = None,
        in_window_only: bool = False,
        sort_by: str = "support_desc",
        limit: int = 90,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if in_window_only:
            clauses.append("in_window = 1")
        elif source:
            clauses.append("source = ?")
            params.append(source)
        if category in (1, 2, 3):
            clauses.append("category = ?")
            params.append(category)
        if only_unsupported:
            clauses.append("supported_by_me = 0")
        if author_role:
            role_clean = author_role.strip().lower()
            if role_clean == "vip":
                clauses.append("author_role IN ('xingbuxing', 'bigbro')")
            else:
                norm_role = normalize_need_source_role(role_clean) or role_clean
                clauses.append("author_role = ?")
                params.append(norm_role)
        if has_hulu is not None:
            clauses.append("has_hulu = ?")
            params.append(1 if has_hulu else 0)
        if has_result is not None:
            clauses.append("has_result = ?")
            params.append(1 if has_result else 0)
        if published_week and published_week.strip():
            clauses.append("published_week LIKE ?")
            params.append(f"{published_week.strip()}%")
        if query and query.strip():
            like = f"%{query.strip()}%"
            clauses.append("(title LIKE ? OR snippet LIKE ? OR description LIKE ?)")
            params.extend([like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        vip_rank_sql = (
            "CASE author_role "
            "WHEN 'xingbuxing' THEN 4 "
            "WHEN 'bigbro' THEN 3 "
            "WHEN 'moderator' THEN 2 "
            "WHEN 'personal' THEN 1 "
            "ELSE 0 END"
        )
        order_sql = {
            "support_desc": "ORDER BY support_count DESC, CAST(id AS INTEGER) DESC",
            "vip_first": f"ORDER BY {vip_rank_sql} DESC, support_count DESC, CAST(id AS INTEGER) DESC",
            "newest": "ORDER BY CAST(id AS INTEGER) DESC",
            "id_asc": "ORDER BY CAST(id AS INTEGER) ASC",
        }.get(sort_by, "ORDER BY support_count DESC, CAST(id AS INTEGER) DESC")

        params.append(max(1, min(300, int(limit))))
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM needs_cache {where_sql} {order_sql} LIMIT ?",
                params,
            ).fetchall()
        return [
            {
                "id": r["id"],
                "title": r["title"],
                "snippet": r["snippet"],
                "description": r["description"],
                "category": r["category"],
                "category_label": r["category_label"] or format_category_label(r["category"]),
                "support_count": r["support_count"],
                "supported_by_me": bool(r["supported_by_me"]),
                "url": r["url"],
                "source": r["source"],
                "in_window": bool(r["in_window"]),
                "author_role": r["author_role"] or "",
                "author_role_label": format_source_role_label(r["author_role"]),
                "author_name": r["author_name"] or "",
                "has_hulu": None if r["has_hulu"] is None else bool(r["has_hulu"]),
                "has_result": None if r["has_result"] is None else bool(r["has_result"]),
                "published_week": r["published_week"] or "",
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def save_opportunity_cards(self, topic: str, cards: list[dict[str, Any]], *, origin: str = "ai") -> list[dict[str, Any]]:
        now = _now_iso()
        clean_topic = topic.strip() or "综合"
        with self._connect() as conn:
            auto_metrics_row = conn.execute(
                "SELECT metrics_json FROM opportunity_cards WHERE topic = ? AND metrics_json != '{}' ORDER BY id DESC LIMIT 1",
                (clean_topic,),
            ).fetchone()
            inherited_metrics = json.loads(auto_metrics_row["metrics_json"]) if auto_metrics_row else {}
            conn.execute("DELETE FROM opportunity_cards WHERE topic = ? AND origin = ?", (clean_topic, origin))
            for card in cards:
                card_metrics = card.get("metrics") or inherited_metrics or {}
                conn.execute(
                    """
                    INSERT INTO opportunity_cards
                        (topic, title, gap_score, demand_summary, supply_summary,
                         related_needs_json, related_threads_json, suggested_outline_json,
                         metrics_json, origin, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        clean_topic,
                        str(card.get("title") or ""),
                        float(card.get("gap_score") or 0),
                        str(card.get("demand_summary") or ""),
                        str(card.get("supply_summary") or ""),
                        json.dumps(card.get("related_needs") or [], ensure_ascii=False),
                        json.dumps(card.get("related_threads") or [], ensure_ascii=False),
                        json.dumps(card.get("suggested_outline") or [], ensure_ascii=False),
                        json.dumps(card_metrics, ensure_ascii=False),
                        origin,
                        now,
                    ),
                )
        return self.list_opportunity_cards()

    def delete_opportunity_card(self, card_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM opportunity_cards WHERE id = ?", (int(card_id),))
            return cur.rowcount > 0

    def list_opportunity_cards(self, topic: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if topic and topic.strip():
                rows = conn.execute(
                    """
                    SELECT * FROM opportunity_cards
                    WHERE topic LIKE ?
                    ORDER BY gap_score DESC, id DESC LIMIT ?
                    """,
                    (f"%{topic.strip()}%", limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM opportunity_cards ORDER BY gap_score DESC, id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        out = []
        for r in rows:
            out.append(
                {
                    "id": r["id"],
                    "topic": r["topic"],
                    "title": r["title"],
                    "gap_score": round(float(r["gap_score"]), 1),
                    "demand_summary": r["demand_summary"],
                    "supply_summary": r["supply_summary"],
                    "related_needs": json.loads(r["related_needs_json"] or "[]"),
                    "related_threads": json.loads(r["related_threads_json"] or "[]"),
                    "suggested_outline": json.loads(r["suggested_outline_json"] or "[]"),
                    "metrics": json.loads(r["metrics_json"] or "{}"),
                    "origin": r["origin"],
                    "created_at": r["created_at"],
                }
            )
        return out

    def save_triage_session(self, session: dict[str, Any]) -> dict[str, Any]:
        now = _now_iso()
        cat = session.get("draft_category")
        cat_int = int(cat) if isinstance(cat, (int, str)) and str(cat).isdigit() else None
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO triage_sessions
                    (user_idea, verdict, comparison_notes, similar_needs_json,
                     draft_title, draft_category, draft_description, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(session.get("user_idea") or ""),
                    str(session.get("verdict") or "needs_review"),
                    str(session.get("comparison_notes") or ""),
                    json.dumps(session.get("similar_needs") or [], ensure_ascii=False),
                    str(session.get("draft_title") or ""),
                    cat_int,
                    str(session.get("draft_description") or ""),
                    now,
                ),
            )
            new_id = cur.lastrowid
        return self.get_latest_triage(session_id=new_id) or {}

    def get_latest_triage(self, session_id: int | None = None) -> dict[str, Any] | None:
        with self._connect() as conn:
            if session_id is not None:
                r = conn.execute("SELECT * FROM triage_sessions WHERE id = ?", (session_id,)).fetchone()
            else:
                r = conn.execute("SELECT * FROM triage_sessions ORDER BY id DESC LIMIT 1").fetchone()
            if not r:
                return None
            similar_needs = json.loads(r["similar_needs_json"] or "[]")
            ids = [str(item.get("id") or "").strip() for item in similar_needs if item.get("id")]
            live_map: dict[str, sqlite3.Row] = {}
            if ids:
                placeholders = ",".join("?" for _ in ids)
                live_rows = conn.execute(
                    f"SELECT id, support_count, supported_by_me FROM needs_cache WHERE id IN ({placeholders})",
                    ids,
                ).fetchall()
                live_map = {str(lr["id"]): lr for lr in live_rows}

        for item in similar_needs:
            nid = str(item.get("id") or "").strip()
            if nid in live_map:
                item["support_count"] = int(live_map[nid]["support_count"])
                item["supported_by_me"] = bool(live_map[nid]["supported_by_me"])

        return {
            "id": r["id"],
            "user_idea": r["user_idea"],
            "verdict": r["verdict"],
            "comparison_notes": r["comparison_notes"],
            "similar_needs": similar_needs,
            "draft_title": r["draft_title"],
            "draft_category": r["draft_category"],
            "draft_category_label": format_category_label(r["draft_category"]),
            "draft_description": r["draft_description"],
            "created_at": r["created_at"],
        }

    def list_triage_history(self, limit: int = 10) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, user_idea, verdict, draft_title, created_at FROM triage_sessions ORDER BY id DESC LIMIT ?",
                (max(10, limit * 4),),
            ).fetchall()
        deduped: list[dict[str, Any]] = []
        seen_ideas: set[str] = set()
        for r in rows:
            key = str(r["user_idea"] or "").strip().lower()
            if not key or key in seen_ideas:
                continue
            seen_ideas.add(key)
            deduped.append(dict(r))
            if len(deduped) >= limit:
                break
        return deduped
