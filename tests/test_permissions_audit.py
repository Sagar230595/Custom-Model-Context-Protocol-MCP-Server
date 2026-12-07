"""Tests for read-only default permissioning, SQLite OS-level RO mode, and HMAC-bound audit approvals."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from mcp_gov_finance.audit import AuditManager
from mcp_gov_finance.config import AccessMode, ServerConfig
from mcp_gov_finance.database import FinanceDatabase
from mcp_gov_finance.server import create_mcp_server


def _isolated_config(tmp_path: Path, *, access_mode: str = "read_only", confirm_mode: str = "auto") -> ServerConfig:
    return ServerConfig.from_env(
        access_mode=access_mode,
        confirm_mode=confirm_mode,
        db_path=tmp_path / "data" / "federal_finance.db",
        audit_db_path=tmp_path / "data" / "audit.db",
        audit_log_path=tmp_path / "logs" / "audit.jsonl",
        export_dir=tmp_path / "exports",
        project_root=tmp_path,
    )


def test_default_config_is_read_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MCP_ACCESS_MODE", raising=False)
    cfg = ServerConfig.from_env(project_root=tmp_path)
    assert cfg.access_mode == AccessMode.READ_ONLY


def test_sqlite_read_only_connection_blocks_writes(tmp_path: Path) -> None:
    db = FinanceDatabase(tmp_path / "finance.db")
    db.initialize(force_reseed=True)
    with db.read_only_connection() as conn:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM agencies")


def test_oob_approval_hmac_tamper_detection(tmp_path: Path) -> None:
    cfg = _isolated_config(tmp_path, access_mode="read_write", confirm_mode="oob_token")
    audit = AuditManager(cfg.audit_db_path, cfg.audit_log_path, cfg.approval_secret)

    orig_params = {
        "contract_id": "CTR-2026-0005",
        "new_status": "ACTIVE",
        "reason": "Approved after audit review",
    }
    pending = audit.create_pending_approval(
        tool_name="update_contract_status",
        params=orig_params,
        diff_preview="status: UNDER_REVIEW -> ACTIVE",
    )
    aid = pending["approval_id"]
    audit.decide_pending_approval(aid, approve=True, reviewer_name="alice@agency.gov")

    # Tampering with even one character of params must be rejected!
    tampered_params = dict(orig_params, new_status="CANCELLED")
    ok, msg = audit.verify_and_consume_approval(
        approval_id=aid,
        tool_name="update_contract_status",
        params=tampered_params,
    )
    assert not ok
    assert "Parameter mismatch" in msg

    # Exact params succeed once and cannot be replayed
    ok2, _ = audit.verify_and_consume_approval(
        approval_id=aid,
        tool_name="update_contract_status",
        params=orig_params,
    )
    assert ok2

    ok3, replay_msg = audit.verify_and_consume_approval(
        approval_id=aid,
        tool_name="update_contract_status",
        params=orig_params,
    )
    assert not ok3
    assert "CONSUMED" in replay_msg


def test_audit_writes_both_jsonl_and_sqlite(tmp_path: Path) -> None:
    cfg = _isolated_config(tmp_path)
    bundle = create_mcp_server(cfg)
    bundle.audit.log_tool_call(
        request_id="REQ-TEST001",
        tool_name="search_contracts",
        access_tier="READ",
        permission_mode="read_only",
        params={"agency_code": "NASA"},
        validation_status="PASSED",
        confirmation_status="NOT_REQUIRED",
        outcome="OK",
        duration_ms=1.25,
        summary="Test log",
    )

    lines = cfg.audit_log_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["request_id"] == "REQ-TEST001"
    rows = bundle.audit.query_audit_logs(limit=5)
    assert len(rows) == 1
    assert rows[0]["request_id"] == "REQ-TEST001"
