"""Runtime configuration for the Federal Finance MCP Server."""

from __future__ import annotations

import os
from enum import Enum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class AccessMode(str, Enum):
    """Server-wide permission profile."""

    READ_ONLY = "read_only"
    READ_WRITE = "read_write"


class ConfirmMode(str, Enum):
    """Human confirmation strategy for write operations."""

    AUTO = "auto"
    ELICITATION = "elicitation"
    OOB_TOKEN = "oob_token"


def default_project_root() -> Path:
    """Resolve the repository root relative to this package."""
    return Path(__file__).resolve().parents[2]


class ServerConfig(BaseModel):
    """Validated server configuration loaded from environment variables or CLI flags."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    project_root: Path = Field(default_factory=default_project_root)
    access_mode: AccessMode = Field(default=AccessMode.READ_ONLY)
    confirm_mode: ConfirmMode = Field(default=ConfirmMode.AUTO)
    db_path: Path = Field(default_factory=lambda: default_project_root() / "data" / "federal_finance.db")
    audit_db_path: Path = Field(default_factory=lambda: default_project_root() / "data" / "audit.db")
    audit_log_path: Path = Field(default_factory=lambda: default_project_root() / "logs" / "audit.jsonl")
    export_dir: Path = Field(default_factory=lambda: default_project_root() / "exports")
    approval_secret: str = Field(
        default="dev-local-approval-hmac-key-change-in-prod",
        min_length=16,
    )
    approval_ttl_seconds: int = Field(default=600, ge=30, le=86400)
    max_sql_rows: int = Field(default=100, ge=1, le=500)
    transport: Literal["stdio", "sse", "streamable-http"] = Field(default="stdio")

    @classmethod
    def from_env(
        cls,
        *,
        access_mode: str | None = None,
        confirm_mode: str | None = None,
        db_path: str | Path | None = None,
        audit_db_path: str | Path | None = None,
        audit_log_path: str | Path | None = None,
        export_dir: str | Path | None = None,
        project_root: Path | None = None,
    ) -> ServerConfig:
        """Build a validated ServerConfig from explicit overrides and environment variables."""
        root = (project_root or default_project_root()).resolve()

        def _resolve_path(override: str | Path | None, env_key: str, default_rel: str) -> Path:
            raw = override if override is not None else os.environ.get(env_key, default_rel)
            p = Path(raw)
            return p if p.is_absolute() else (root / p).resolve()

        raw_mode = (access_mode or os.environ.get("MCP_ACCESS_MODE", AccessMode.READ_ONLY.value)).strip().lower()
        raw_mode = raw_mode.replace("-", "_")

        raw_confirm = (confirm_mode or os.environ.get("MCP_CONFIRM_MODE", ConfirmMode.AUTO.value)).strip().lower()
        raw_confirm = raw_confirm.replace("-", "_")

        return cls(
            project_root=root,
            access_mode=AccessMode(raw_mode),
            confirm_mode=ConfirmMode(raw_confirm),
            db_path=_resolve_path(db_path, "MCP_DB_PATH", "data/federal_finance.db"),
            audit_db_path=_resolve_path(audit_db_path, "MCP_AUDIT_DB_PATH", "data/audit.db"),
            audit_log_path=_resolve_path(audit_log_path, "MCP_AUDIT_LOG_PATH", "logs/audit.jsonl"),
            export_dir=_resolve_path(export_dir, "MCP_EXPORT_DIR", "exports"),
            approval_secret=os.environ.get(
                "MCP_APPROVAL_SECRET",
                "dev-local-approval-hmac-key-change-in-prod",
            ),
            approval_ttl_seconds=int(os.environ.get("MCP_APPROVAL_TTL_SECONDS", "600")),
        )

    def ensure_directories(self) -> None:
        """Create parent directories for database, audit logs, and CSV exports."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.audit_db_path.parent.mkdir(parents=True, exist_ok=True)
        self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
        self.export_dir.mkdir(parents=True, exist_ok=True)
