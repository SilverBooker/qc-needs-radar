"""Configuration, constants, and official guardrail limits for qc-needs-radar."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

APP_NAME = "qc-needs-radar"
APP_TITLE = "需求广场助手"
APP_URI = "ui://needs-radar/app.html"
APP_MIME_TYPE = "text/html;profile=mcp-app"

# Official QuantClass needs category mapping verified from `qc bbs needs create --help`
# and live `qc bbs --json needs list` responses.
NEED_CATEGORIES: dict[int, dict[str, str]] = {
    1: {"id": "1", "code": "A", "label": "A（A股 / 通用）"},
    2: {"id": "2", "code": "B", "label": "B（B圈 / 合约现货）"},
    3: {"id": "3", "code": "其他", "label": "其他"},
}

# Forward-compatible Needs Plaza publisher source roles (matching bbs.quantclass.cn/needs filters).
# Highest priority: 邢不行 & big bro official/mentor quests.
NEED_SOURCES: dict[str, dict[str, str | int]] = {
    "xingbuxing": {"id": "xingbuxing", "label": "邢不行", "priority": 4},
    "bigbro": {"id": "bigbro", "label": "big bro", "priority": 3},
    "moderator": {"id": "moderator", "label": "版主", "priority": 2},
    "personal": {"id": "personal", "label": "个人", "priority": 1},
}


def normalize_need_source_role(raw: object) -> str:
    """Normalize publisher source/role without guessing when qc CLI omits the field."""
    if raw is None:
        return ""
    s = str(raw).strip().lower().replace("-", "_").replace(" ", "")
    if not s:
        return ""
    if s in ("邢不行", "xingbuxing", "xing", "xbx", "official", "admin"):
        return "xingbuxing"
    if s in ("bigbro", "big_bro", "大佬", "big"):
        return "bigbro"
    if s in ("版主", "moderator", "mod", "bm"):
        return "moderator"
    if s in ("个人", "personal", "user", "member", "normal"):
        return "personal"
    return ""


def format_source_role_label(role: str | None) -> str:
    if not role:
        return ""
    info = NEED_SOURCES.get(role)
    return str(info["label"]) if info else ""

# Compliance guardrails: bounded pagination window, never crawl full site.
MAX_PAGE_LIMIT = 30
DEFAULT_WINDOW_PAGES = 1
MAX_WINDOW_PAGES = 3  # hard cap: at most 90 recent items per bounded scan
MAX_SEARCH_QUERIES = 4
DEFAULT_SEARCH_LIMIT = 15
QC_SUBPROCESS_TIMEOUT_SEC = 25


def get_data_dir() -> Path:
    """Return user-scoped persistent data directory isolated from any Git repo."""
    env_dir = os.environ.get("QC_NEEDS_RADAR_DATA_DIR")
    if env_dir:
        path = Path(env_dir).expanduser().resolve()
    else:
        path = Path.home() / ".quantclass_mcp" / "needs_radar"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_db_path() -> Path:
    """Return SQLite database path."""
    return get_data_dir() / "needs_radar.db"


def get_static_html_path() -> Path:
    """Return single-file HTML UI path (supports env override for fast UI iteration)."""
    override = os.environ.get("QC_NEEDS_RADAR_APP_HTML")
    if override:
        return Path(override).expanduser().resolve()
    return Path(__file__).resolve().parent / "static" / "app.html"


def get_qc_executable() -> str:
    """Resolve qc CLI path cleanly across macOS/Linux/Windows shells and GUI apps."""
    env_qc = os.environ.get("QC_BIN")
    if env_qc:
        return env_qc
    which_qc = shutil.which("qc")
    if which_qc:
        return which_qc
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        Path.home() / ".local" / "bin" / "qc",
        Path.home() / ".local" / "bin" / "qc.exe",
        Path.home() / ".quantclass" / "bin" / "qc",
        Path.home() / ".quantclass" / "bin" / "qc.exe",
        Path("/opt/homebrew/bin/qc"),
        Path("/usr/local/bin/qc"),
    ]
    if local_app_data:
        candidates.extend([
            Path(local_app_data) / "Programs" / "quantclass" / "qc.exe",
            Path(local_app_data) / "quantclass" / "bin" / "qc.exe",
        ])
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return "qc"


def format_category_label(category: int | str | None) -> str:
    """Format category integer into verified human-readable label."""
    if category is None:
        return "未分类"
    try:
        cat_id = int(category)
    except (TypeError, ValueError):
        return str(category)
    info = NEED_CATEGORIES.get(cat_id)
    return info["label"] if info else f"分类 {cat_id}"
