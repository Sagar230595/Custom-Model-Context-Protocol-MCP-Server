"""Immutable audit logger (JSONL + SQLite) and HMAC-bound out-of-band approval store."""

from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

AUDIT_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp_utc TEXT NOT NULL,
    request_id TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    access_tier TEXT NOT NULL CHECK (access_tier IN ('READ', 'WRITE', 'SYSTEM')),
    permission_mode TEXT NOT NULL,
    params_json TEXT NOT NULL,
    validation_status TEXT NOT NULL,
    confirmation_status TEXT NOT NULL,
    outcome TEXT NOT NULL,
    duration_ms REAL NOT NULL,
    summary TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pending_approvals (
    approval_id TEXT PRIMARY KEY,
    created_at_utc TEXT NOT NULL,
    expires_at_utc TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    params_json TEXT NOT NULL,
    payload_hmac TEXT NOT NULL,
    diff_preview TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('PENDING', 'APPROVED', 'DENIED', 'CONSUMED', 'EXPIRED')),
    reviewer_name TEXT,
    reviewer_note TEXT,
    reviewed_at_utc TEXT
);

CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(timestamp_utc DESC);
CREATE INDEX IF NOT EXISTS idx_audit_tool ON audit_log(tool_name);
CREATE INDEX IF NOT EXISTS idx_pending_status ON pending_approvals(status);
"""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_iso(dt: datetime | None = None) -> str:
    return (dt or utc_now()).isoformat()


class AuditManager:
    """Persists every tool invocation and manages out-of-band human write approvals."""

    def __init__(
        self,
        audit_db_path: Path,
        audit_log_path: Path,
        approval_secret: str,
        approval_ttl_seconds: int = 600,
    ) -> None:
        self.audit_db_path = audit_db_path.resolve()
        self.audit_log_path = audit_log_path.resolve()
        self.approval_secret = approval_secret.encode("utf-8")
        self.approval_ttl_seconds = approval_ttl_seconds
        self.initialize()

    def initialize(self) -> None:
        """Ensure audit database schema and JSONL directory exist."""
        self.audit_db_path.parent.mkdir(parents=True, exist_ok=True)
        self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.audit_db_path, timeout=10.0) as conn:
            conn.executescript(AUDIT_SCHEMA_SQL)
            conn.commit()

    def compute_payload_hmac(self, tool_name: str, params: dict[str, Any]) -> str:
        """Bind tool name and canonicalized parameters (excluding approval_id) to an HMAC-SHA256."""
        sanitized = {k: v for k, v in params.items() if k != "approval_id"}
        canonical = json.dumps(
            {"tool": tool_name, "params": sanitized},
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        return hmac.new(self.approval_secret, canonical.encode("utf-8"), hashlib.sha256).hexdigest()

    def log_tool_call(
        self,
        *,
        request_id: str,
        tool_name: str,
        access_tier: str,
        permission_mode: str,
        params: dict[str, Any],
        validation_status: str,
        confirmation_status: str,
        outcome: str,
        duration_ms: float,
        summary: str,
    ) -> None:
        """Append an immutable audit record to both SQLite and JSON Lines log."""
        ts = utc_iso()
        params_json = json.dumps(params, sort_keys=True, default=str)
        record = {
            "timestamp_utc": ts,
            "request_id": request_id,
            "tool_name": tool_name,
            "access_tier": access_tier,
            "permission_mode": permission_mode,
            "params": params,
            "validation_status": validation_status,
            "confirmation_status": confirmation_status,
            "outcome": outcome,
            "duration_ms": round(duration_ms, 2),
            "summary": summary,
        }

        with self.audit_log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, default=str) + "\n")

        with sqlite3.connect(self.audit_db_path, timeout=10.0) as conn:
            conn.execute(
                """
                INSERT INTO audit_log (
                    timestamp_utc, request_id, tool_name, access_tier, permission_mode,
                    params_json, validation_status, confirmation_status, outcome, duration_ms, summary
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts,
                    request_id,
                    tool_name,
                    access_tier,
                    permission_mode,
                    params_json,
                    validation_status,
                    confirmation_status,
                    outcome,
                    round(duration_ms, 2),
                    summary,
                ),
            )
            conn.commit()

    def query_audit_logs(
        self,
        *,
        limit: int = 20,
        tool_name: str | None = None,
        outcome: str | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieve recent audit records with optional filters."""
        clauses: list[str] = []
        args: list[Any] = []
        if tool_name:
            clauses.append("tool_name = ?")
            args.append(tool_name)
        if outcome:
            clauses.append("outcome = ?")
            args.append(outcome)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        args.append(limit)
        with sqlite3.connect(self.audit_db_path, timeout=10.0) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                f"""
                SELECT id, timestamp_utc, request_id, tool_name, access_tier, permission_mode,
                       params_json, validation_status, confirmation_status, outcome, duration_ms, summary
                FROM audit_log
                {where}
                ORDER BY id DESC
                LIMIT ?
                """,
                args,
            ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["params"] = json.loads(item.pop("params_json"))
            result.append(item)
        return result

    def create_pending_approval(
        self,
        *,
        tool_name: str,
        params: dict[str, Any],
        diff_preview: str,
    ) -> dict[str, Any]:
        """Create an out-of-band human confirmation request bound to exact parameters."""
        now = utc_now()
        expires = now + timedelta(seconds=self.approval_ttl_seconds)
        approval_id = f"APR-{uuid.uuid4().hex[:8].upper()}"
        payload_hmac = self.compute_payload_hmac(tool_name, params)
        sanitized = {k: v for k, v in params.items() if k != "approval_id"}
        params_json = json.dumps(sanitized, sort_keys=True, default=str)

        with sqlite3.connect(self.audit_db_path, timeout=10.0) as conn:
            conn.execute(
                """
                INSERT INTO pending_approvals (
                    approval_id, created_at_utc, expires_at_utc, tool_name,
                    params_json, payload_hmac, diff_preview, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'PENDING')
                """,
                (
                    approval_id,
                    utc_iso(now),
                    utc_iso(expires),
                    tool_name,
                    params_json,
                    payload_hmac,
                    diff_preview,
                ),
            )
            conn.commit()

        return {
            "approval_id": approval_id,
            "expires_at_utc": utc_iso(expires),
            "tool_name": tool_name,
            "diff_preview": diff_preview,
        }

    def list_pending_approvals(self, *, status: str | None = "PENDING") -> list[dict[str, Any]]:
        """List approval queue entries."""
        with sqlite3.connect(self.audit_db_path, timeout=10.0) as conn:
            conn.row_factory = sqlite3.Row
            if status:
                rows = conn.execute(
                    "SELECT * FROM pending_approvals WHERE status = ? ORDER BY created_at_utc DESC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM pending_approvals ORDER BY created_at_utc DESC LIMIT 50"
                ).fetchall()
        return [dict(r) for r in rows]

    def decide_pending_approval(
        self,
        approval_id: str,
        *,
        approve: bool,
        reviewer_name: str,
        reviewer_note: str = "",
    ) -> dict[str, Any]:
        """Human operator approves or denies a pending write request."""
        now = utc_now()
        with sqlite3.connect(self.audit_db_path, timeout=10.0) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM pending_approvals WHERE approval_id = ?",
                (approval_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"Approval request {approval_id} not found.")
            if row["status"] != "PENDING":
                raise ValueError(f"Approval request {approval_id} is already {row['status']}.")

            expires_at = datetime.fromisoformat(row["expires_at_utc"])
            if now > expires_at:
                conn.execute(
                    "UPDATE pending_approvals SET status = 'EXPIRED' WHERE approval_id = ?",
                    (approval_id,),
                )
                conn.commit()
                raise ValueError(f"Approval request {approval_id} has expired.")

            new_status = "APPROVED" if approve else "DENIED"
            conn.execute(
                """
                UPDATE pending_approvals
                SET status = ?, reviewer_name = ?, reviewer_note = ?, reviewed_at_utc = ?
                WHERE approval_id = ?
                """,
                (new_status, reviewer_name, reviewer_note, utc_iso(now), approval_id),
            )
            conn.commit()
            updated = conn.execute(
                "SELECT * FROM pending_approvals WHERE approval_id = ?",
                (approval_id,),
            ).fetchone()
            return dict(updated)

    def verify_and_consume_approval(
        self,
        *,
        approval_id: str,
        tool_name: str,
        params: dict[str, Any],
    ) -> tuple[bool, str]:
        """Verify an out-of-band human approval matches exact payload HMAC and consume it atomically."""
        expected_hmac = self.compute_payload_hmac(tool_name, params)
        now = utc_now()
        with sqlite3.connect(self.audit_db_path, timeout=10.0) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM pending_approvals WHERE approval_id = ?",
                (approval_id,),
            ).fetchone()
            if row is None:
                return False, f"Unknown approval_id '{approval_id}'."
            if row["status"] != "APPROVED":
                return False, f"Approval '{approval_id}' has status '{row['status']}' (expected APPROVED)."
            expires_at = datetime.fromisoformat(row["expires_at_utc"])
            if now > expires_at:
                conn.execute(
                    "UPDATE pending_approvals SET status = 'EXPIRED' WHERE approval_id = ?",
                    (approval_id,),
                )
                conn.commit()
                return False, f"Approval '{approval_id}' has expired."
            if not hmac.compare_digest(row["payload_hmac"], expected_hmac):
                return (
                    False,
                    f"Parameter mismatch: payload does not match what human approved for '{approval_id}'.",
                )
            conn.execute(
                "UPDATE pending_approvals SET status = 'CONSUMED' WHERE approval_id = ?",
                (approval_id,),
            )
            conn.commit()
            reviewer = row["reviewer_name"] or "human-operator"
            return True, f"Approved out-of-band by {reviewer}"
