"""Unit tests for QcBridge compliance, confirmation gates, and JSON parsing."""

from __future__ import annotations

import json
import subprocess
from unittest.mock import patch

from qc_needs_radar.qc_bridge import QcBridge


def _fake_completed(stdout: str, returncode: int = 0, stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=["qc"], returncode=returncode, stdout=stdout, stderr=stderr)


def test_needs_list_bounds_limit_and_passes_offset() -> None:
    bridge = QcBridge(qc_bin="/usr/bin/fake-qc")
    payload = {"ok": True, "data": [{"id": "128", "title": "test", "support_count": 10}], "meta": {"list": {"has_more": False}}}
    with patch("subprocess.run", return_value=_fake_completed(json.dumps(payload))) as mock_run:
        res = bridge.needs_list(limit=999, offset=30)
    assert res.ok is True
    called_cmd = mock_run.call_args[0][0]
    assert "--limit" in called_cmd and called_cmd[called_cmd.index("--limit") + 1] == "30"
    assert "--offset" in called_cmd and called_cmd[called_cmd.index("--offset") + 1] == "30"


def test_write_methods_block_without_confirmation() -> None:
    bridge = QcBridge(qc_bin="/usr/bin/fake-qc")
    with patch("subprocess.run") as mock_run:
        r1 = bridge.needs_support("128", confirmed=False)
        r2 = bridge.needs_unsupport("128", confirmed=False)
        r3 = bridge.needs_create("t", "d", 1, confirmed=False)
        r4 = bridge.needs_edit("128", title="new", confirmed=False)
        r5 = bridge.needs_delete("128", confirmed=False)
    mock_run.assert_not_called()
    for r in (r1, r2, r3, r4, r5):
        assert r.ok is False
        assert r.error_code == "confirmation_required"


def test_needs_create_rejects_unverified_category() -> None:
    bridge = QcBridge(qc_bin="/usr/bin/fake-qc")
    with patch("subprocess.run") as mock_run:
        res = bridge.needs_create("标题", "描述", 9, confirmed=True)
    mock_run.assert_not_called()
    assert res.ok is False
    assert res.error_code == "invalid_category"


def test_needs_create_uses_stdin_and_yes_when_confirmed() -> None:
    bridge = QcBridge(qc_bin="/usr/bin/fake-qc")
    payload = {"ok": True, "data": {"id": "301", "status": "pending"}, "meta": {}}
    with patch("subprocess.run", return_value=_fake_completed(json.dumps(payload))) as mock_run:
        res = bridge.needs_create("新功能标题", "完整需求正文", 2, confirmed=True)
    assert res.ok is True
    cmd = mock_run.call_args[0][0]
    assert "--body-file" in cmd and "-" in cmd and "--yes" in cmd
    assert mock_run.call_args.kwargs["input"] == "完整需求正文"


def test_timeout_marks_outcome_unknown_and_non_retryable() -> None:
    bridge = QcBridge(qc_bin="/usr/bin/fake-qc", timeout_sec=1)
    with patch("subprocess.run", side_effect=subprocess.TimeoutExpired(cmd=["qc"], timeout=1)):
        res = bridge.needs_support("128", confirmed=True)
    assert res.ok is False
    assert res.outcome == "unknown"
    assert res.retryable is False
