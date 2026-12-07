"""Safe subprocess bridge to the official `qc` CLI (`qc bbs --json ...`).

Strictly honors official QuantClass guardrails:
- Always uses official `qc` executable and local authenticated session (never touches tokens).
- Strictly bounds `limit` to 1..30 and uses server-returned `next_offset` verbatim.
- Never retries when `retryable=False` or `outcome=unknown`.
- All write commands require explicit `confirmed=True` before invoking CLI mutations.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from typing import Any

from .config import MAX_PAGE_LIMIT, QC_SUBPROCESS_TIMEOUT_SEC, get_qc_executable


@dataclass
class QcResult:
    ok: bool
    data: Any
    meta: dict[str, Any]
    error: str | None = None
    error_code: str | None = None
    retryable: bool = False
    outcome: str | None = None
    notice: str | None = None
    exit_code: int = 0
    raw: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "data": self.data,
            "meta": self.meta,
            "error": self.error,
            "error_code": self.error_code,
            "retryable": self.retryable,
            "outcome": self.outcome,
            "notice": self.notice,
            "exit_code": self.exit_code,
        }


class QcBridge:
    """Thin, testable wrapper over `qc bbs --json` subcommands."""

    def __init__(self, qc_bin: str | None = None, timeout_sec: int = QC_SUBPROCESS_TIMEOUT_SEC) -> None:
        self.qc_bin = qc_bin or get_qc_executable()
        self.timeout_sec = timeout_sec

    def check_installed(self) -> dict[str, Any]:
        resolved = self.qc_bin if os.path.isfile(self.qc_bin) else shutil.which(self.qc_bin)
        return {"installed": bool(resolved), "path": resolved or self.qc_bin}

    def _run(self, args: list[str], stdin_text: str | None = None) -> QcResult:
        cmd = [self.qc_bin, *args]
        try:
            proc = subprocess.run(
                cmd,
                input=stdin_text,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout_sec,
                check=False,
            )
        except FileNotFoundError:
            return QcResult(
                ok=False,
                data=None,
                meta={},
                error=f"未找到官方命令行工具 `{self.qc_bin}`。请先按 https://www.quantclass.cn/mcp 安装并登录 qc。",
                error_code="qc_not_found",
                retryable=False,
                exit_code=127,
            )
        except subprocess.TimeoutExpired:
            return QcResult(
                ok=False,
                data=None,
                meta={},
                error=f"调用 `qc` 超时（>{self.timeout_sec}s），请求结果未知，请先查看网页或稍后查询状态，切勿盲目重试写操作。",
                error_code="timeout",
                retryable=False,
                outcome="unknown",
                exit_code=124,
            )

        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()

        parsed: dict[str, Any] | None = None
        if stdout:
            try:
                parsed = json.loads(stdout)
            except json.JSONDecodeError:
                # Try last JSON line if any diagnostic banner preceded JSON output
                for line in reversed(stdout.splitlines()):
                    line = line.strip()
                    if line.startswith("{") and line.endswith("}"):
                        try:
                            parsed = json.loads(line)
                            break
                        except json.JSONDecodeError:
                            continue

        if parsed is None:
            return QcResult(
                ok=False,
                data=None,
                meta={},
                error=stderr or stdout or f"qc 返回非 JSON 输出（exit={proc.returncode}）",
                error_code="invalid_json",
                retryable=False,
                exit_code=proc.returncode,
            )

        ok = bool(parsed.get("ok"))
        meta = parsed.get("meta") if isinstance(parsed.get("meta"), dict) else {}
        err_obj = parsed.get("error")
        err_msg: str | None = None
        err_code: str | None = None
        retryable = bool(parsed.get("retryable", False))
        outcome = parsed.get("outcome")
        notice = parsed.get("notice") or meta.get("notice")

        if isinstance(err_obj, dict):
            err_msg = err_obj.get("message") or err_obj.get("detail") or json.dumps(err_obj, ensure_ascii=False)
            err_code = err_obj.get("code") or err_obj.get("type")
            if "retryable" in err_obj:
                retryable = bool(err_obj["retryable"])
            if "outcome" in err_obj:
                outcome = err_obj["outcome"]
        elif isinstance(err_obj, str):
            err_msg = err_obj

        if not ok and not err_msg:
            err_msg = stderr or f"qc 命令执行失败（exit={proc.returncode}）"

        return QcResult(
            ok=ok,
            data=parsed.get("data"),
            meta=meta,
            error=err_msg,
            error_code=err_code,
            retryable=retryable,
            outcome=outcome,
            notice=notice,
            exit_code=proc.returncode,
            raw=parsed,
        )

    def auth_status(self) -> QcResult:
        """Offline auth status check via `qc auth status --json`."""
        return self._run(["auth", "status", "--json"])

    def needs_list(self, limit: int = 30, offset: int | None = None) -> QcResult:
        """Fetch one bounded page of public needs (limit 1..30)."""
        bounded_limit = max(1, min(MAX_PAGE_LIMIT, int(limit)))
        args = ["bbs", "--json", "needs", "list", "--limit", str(bounded_limit)]
        if offset is not None and offset >= 0:
            args.extend(["--offset", str(int(offset))])
        return self._run(args)

    def needs_search(self, query: str, limit: int = 15, offset: int | None = None) -> QcResult:
        """Search needs by keyword."""
        q = query.strip()[:64]
        if not q:
            return QcResult(ok=False, data=None, meta={}, error="搜索关键词不能为空", error_code="invalid_args")
        bounded_limit = max(1, min(MAX_PAGE_LIMIT, int(limit)))
        args = ["bbs", "--json", "needs", "search", q, "--limit", str(bounded_limit)]
        if offset is not None and offset >= 0:
            args.extend(["--offset", str(int(offset))])
        return self._run(args)

    def needs_show(self, need_id: str) -> QcResult:
        """Fetch full description and support state for one need."""
        nid = str(need_id).strip()
        if not nid:
            return QcResult(ok=False, data=None, meta={}, error="need_id 不能为空", error_code="invalid_args")
        return self._run(["bbs", "--json", "needs", "show", nid])

    def needs_support(self, need_id: str, *, confirmed: bool = False) -> QcResult:
        """Support (+1) a need; requires explicit confirmation."""
        if not confirmed:
            return QcResult(
                ok=False,
                data=None,
                meta={},
                error="写操作已拦截：必须先获得用户明确确认（confirmed=True）才能执行 +1 支持。",
                error_code="confirmation_required",
            )
        return self._run(["bbs", "--json", "needs", "support", str(need_id).strip()])

    def needs_unsupport(self, need_id: str, *, confirmed: bool = False) -> QcResult:
        """Cancel +1 support on a need; requires explicit confirmation."""
        if not confirmed:
            return QcResult(
                ok=False,
                data=None,
                meta={},
                error="写操作已拦截：必须先获得用户明确确认（confirmed=True）才能撤销支持。",
                error_code="confirmation_required",
            )
        return self._run(["bbs", "--json", "needs", "unsupport", str(need_id).strip()])

    def needs_create(
        self,
        title: str,
        description: str,
        category: int,
        *,
        confirmed: bool = False,
    ) -> QcResult:
        """Create a new need via stdin body; requires explicit confirmation."""
        if not confirmed:
            return QcResult(
                ok=False,
                data=None,
                meta={},
                error="写操作已拦截：必须先展示标题、完整正文与已核实分类并获得用户明确确认后才可创建需求。",
                error_code="confirmation_required",
            )
        if category not in (1, 2, 3):
            return QcResult(
                ok=False,
                data=None,
                meta={},
                error="需求分类必须为已核实的 1（A）、2（B）或 3（其他）。",
                error_code="invalid_category",
            )
        args = [
            "bbs",
            "--json",
            "needs",
            "create",
            "--title",
            title.strip(),
            "--category",
            str(int(category)),
            "--body-file",
            "-",
            "--yes",
        ]
        return self._run(args, stdin_text=description.strip())

    def needs_edit(
        self,
        need_id: str,
        *,
        title: str | None = None,
        description: str | None = None,
        category: int | None = None,
        confirmed: bool = False,
    ) -> QcResult:
        """Edit user's own need; requires explicit confirmation."""
        if not confirmed:
            return QcResult(
                ok=False,
                data=None,
                meta={},
                error="写操作已拦截：编辑本人需求前必须确认目标 ID 与变更内容。",
                error_code="confirmation_required",
            )
        args = ["bbs", "--json", "needs", "edit", str(need_id).strip()]
        if title is not None:
            args.extend(["--title", title.strip()])
        if category is not None:
            if category not in (1, 2, 3):
                return QcResult(ok=False, data=None, meta={}, error="分类必须为 1/2/3", error_code="invalid_category")
            args.extend(["--category", str(int(category))])
        stdin_text = None
        if description is not None:
            args.extend(["--body-file", "-"])
            stdin_text = description.strip()
        args.append("--yes")
        return self._run(args, stdin_text=stdin_text)

    def needs_delete(self, need_id: str, *, confirmed: bool = False) -> QcResult:
        """Delete user's own need; requires explicit confirmation."""
        if not confirmed:
            return QcResult(
                ok=False,
                data=None,
                meta={},
                error="写操作已拦截：删除本人需求前必须二次确认。",
                error_code="confirmation_required",
            )
        return self._run(["bbs", "--json", "needs", "delete", str(need_id).strip(), "--yes"])

    def bbs_search(
        self,
        query: str,
        *,
        essence: bool = False,
        only: str = "all",
        order: str = "votes",
        limit: int = 10,
    ) -> QcResult:
        """Search visible BBS threads to measure existing content supply for a topic."""
        q = query.strip()[:64]
        if not q:
            return QcResult(ok=False, data=None, meta={}, error="搜索关键词不能为空", error_code="invalid_args")
        bounded_limit = max(1, min(MAX_PAGE_LIMIT, int(limit)))
        allowed_orders = {"relevance", "latest", "replied", "oldest", "replies", "votes"}
        safe_order = order if order in allowed_orders else "votes"
        safe_only = only if only in {"all", "title", "content"} else "all"
        args = ["bbs", "--json", "search", q, "--order", safe_order, "--only", safe_only, "--limit", str(bounded_limit)]
        if essence:
            args.append("--essence")
        return self._run(args)
