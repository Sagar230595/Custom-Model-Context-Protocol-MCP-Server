"""Strict Pydantic v2 schemas and SQL safety validators for MCP tools."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ContractStatus = Literal["ACTIVE", "COMPLETED", "SUSPENDED", "UNDER_REVIEW", "CANCELLED"]
ExportFormat = Literal["csv", "json"]

FORBIDDEN_SQL_KEYWORDS = re.compile(
    r"\b("
    r"INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|TRUNCATE|"
    r"ATTACH|DETACH|PRAGMA|VACUUM|REINDEX|ANALYZE|TRIGGER|GRANT|REVOKE|SAVEPOINT|RELEASE|ROLLBACK|COMMIT|BEGIN"
    r")\b",
    re.IGNORECASE,
)
SQL_COMMENTS = re.compile(r"(--|/\*|\*/)")
ALLOWED_SQL_START = re.compile(r"^(SELECT|WITH)\b", re.IGNORECASE)


class StrictBaseModel(BaseModel):
    """Base schema rejecting unknown extra fields and trimming string whitespace."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ---------------------------------------------------------------------------
# Read-only tool input schemas
# ---------------------------------------------------------------------------


class GetAgencySummaryInput(StrictBaseModel):
    """Input for retrieving enacted budget, obligations, and active contracts by agency."""

    agency_code: str | None = Field(
        default=None,
        pattern=r"^[A-Z]{2,8}$",
        description="Optional agency code (e.g. NASA, DOE, NSF, HHS, DOT, EPA). Omit for all agencies.",
    )
    fiscal_year: int | None = Field(
        default=None,
        ge=2020,
        le=2030,
        description="Optional fiscal year filter (2020-2030).",
    )


class SearchContractsInput(StrictBaseModel):
    """Input for filtered procurement contract lookup."""

    agency_code: str | None = Field(
        default=None,
        pattern=r"^[A-Z]{2,8}$",
        description="Filter by agency code (e.g. NASA, DOE).",
    )
    vendor_query: str | None = Field(
        default=None,
        min_length=2,
        max_length=80,
        description="Case-insensitive substring match against vendor_name.",
    )
    status: ContractStatus | None = Field(
        default=None,
        description="Filter by contract status.",
    )
    min_amount_usd: float | None = Field(
        default=None,
        ge=0,
        description="Minimum contract award amount in USD.",
    )
    max_amount_usd: float | None = Field(
        default=None,
        gt=0,
        description="Maximum contract award amount in USD.",
    )
    fiscal_year: int | None = Field(
        default=None,
        ge=2020,
        le=2030,
        description="Optional fiscal year filter.",
    )
    limit: int = Field(
        default=25,
        ge=1,
        le=100,
        description="Maximum number of contracts to return (1-100).",
    )

    @model_validator(mode="after")
    def validate_amount_bounds(self) -> SearchContractsInput:
        if (
            self.min_amount_usd is not None
            and self.max_amount_usd is not None
            and self.min_amount_usd > self.max_amount_usd
        ):
            raise ValueError("min_amount_usd cannot exceed max_amount_usd.")
        return self


class GetContractDetailsInput(StrictBaseModel):
    """Input for retrieving full details and disbursement history for one contract."""

    contract_id: str = Field(
        pattern=r"^CTR-\d{4}-\d{4}$",
        description="Exact contract identifier (format: CTR-YYYY-NNNN).",
    )


class RunReadOnlySQLInput(StrictBaseModel):
    """Input for guarded read-only SQL analytics against the SQLite dataset."""

    sql: str = Field(
        min_length=10,
        max_length=2000,
        description="Single SELECT or WITH...SELECT query. Comments, multiple statements, and write keywords are blocked.",
    )
    limit: int = Field(
        default=50,
        ge=1,
        le=100,
        description="Hard cap on returned rows (1-100).",
    )

    @field_validator("sql")
    @classmethod
    def validate_safe_select_sql(cls, value: str) -> str:
        cleaned = value.strip()
        if cleaned.endswith(";"):
            cleaned = cleaned[:-1].strip()
        if not cleaned:
            raise ValueError("SQL query cannot be empty.")
        if ";" in cleaned:
            raise ValueError("Multiple SQL statements are prohibited.")
        if SQL_COMMENTS.search(cleaned):
            raise ValueError("SQL comments (-- or /* */) are prohibited.")
        if not ALLOWED_SQL_START.match(cleaned):
            raise ValueError("Only SELECT or WITH (CTE) read-only queries are allowed.")
        forbidden = FORBIDDEN_SQL_KEYWORDS.search(cleaned)
        if forbidden:
            raise ValueError(f"Forbidden SQL keyword detected: {forbidden.group(0).upper()}")
        return cleaned


class ExportFinancialReportInput(StrictBaseModel):
    """Input for generating a spreadsheet-ready CSV or JSON budget & contract report."""

    agency_code: str | None = Field(
        default=None,
        pattern=r"^[A-Z]{2,8}$",
        description="Optional agency filter.",
    )
    fiscal_year: int | None = Field(
        default=None,
        ge=2020,
        le=2030,
        description="Optional fiscal year filter.",
    )
    report_format: ExportFormat = Field(
        default="csv",
        description="Output format: 'csv' or 'json'.",
    )


class GetAuditLogInput(StrictBaseModel):
    """Input for inspecting recent tool execution audit entries."""

    limit: int = Field(default=20, ge=1, le=100, description="Number of most recent entries to return.")
    tool_name: str | None = Field(
        default=None,
        pattern=r"^[a-z0-9_]{2,64}$",
        description="Optional filter by MCP tool name.",
    )
    outcome: str | None = Field(
        default=None,
        pattern=r"^[A-Z_]{2,40}$",
        description="Optional filter by outcome status (e.g. SUCCESS, HUMAN_DENIED, VALIDATION_ERROR).",
    )


# ---------------------------------------------------------------------------
# Write tool input schemas (disabled by default; require human confirmation)
# ---------------------------------------------------------------------------


class RecordContractAwardInput(StrictBaseModel):
    """Input for creating a new procurement contract and updating program obligations."""

    contract_id: str = Field(
        pattern=r"^CTR-\d{4}-\d{4}$",
        description="Unique contract identifier (CTR-YYYY-NNNN).",
    )
    program_id: str = Field(
        pattern=r"^PRG-[A-Z]{2,8}-\d{4}-\d{2}$",
        description="Target budget program ID (e.g. PRG-NASA-2026-02).",
    )
    vendor_name: str = Field(min_length=3, max_length=120, description="Legal vendor name.")
    vendor_uei: str = Field(
        pattern=r"^UEI-[A-Z0-9]{6,12}$",
        description="Unique Entity Identifier (e.g. UEI-AB1234CD).",
    )
    award_amount_usd: float = Field(
        gt=0,
        le=10_000_000_000,
        description="Award amount in USD (must not exceed remaining program funds).",
    )
    award_date: str = Field(
        pattern=r"^\d{4}-\d{2}-\d{2}$",
        description="Award date in YYYY-MM-DD format.",
    )
    description: str = Field(min_length=10, max_length=300, description="Scope of contract work.")
    justification: str = Field(
        min_length=10,
        max_length=300,
        description="Audit justification for recording this award.",
    )
    approval_id: str | None = Field(
        default=None,
        pattern=r"^APR-[A-F0-9]{8}$",
        description="Optional human-approved request ID when using out-of-band CLI confirmation.",
    )


class UpdateContractStatusInput(StrictBaseModel):
    """Input for transitioning the status of an existing procurement contract."""

    contract_id: str = Field(
        pattern=r"^CTR-\d{4}-\d{4}$",
        description="Existing contract ID to update.",
    )
    new_status: ContractStatus = Field(description="Target contract lifecycle status.")
    reason: str = Field(
        min_length=10,
        max_length=300,
        description="Mandatory audit reason for status change.",
    )
    approval_id: str | None = Field(
        default=None,
        pattern=r"^APR-[A-F0-9]{8}$",
        description="Optional human-approved request ID when using out-of-band CLI confirmation.",
    )


class AdjustProgramBudgetInput(StrictBaseModel):
    """Input for adjusting a budget program's allocated funds (increase or rescission)."""

    program_id: str = Field(
        pattern=r"^PRG-[A-Z]{2,8}-\d{4}-\d{2}$",
        description="Target budget program ID.",
    )
    delta_usd: float = Field(
        ge=-5_000_000_000,
        le=5_000_000_000,
        description="Positive or negative adjustment in USD.",
    )
    reason: str = Field(
        min_length=10,
        max_length=300,
        description="Mandatory statutory or executive justification.",
    )
    approval_id: str | None = Field(
        default=None,
        pattern=r"^APR-[A-F0-9]{8}$",
        description="Optional human-approved request ID when using out-of-band CLI confirmation.",
    )

    @field_validator("delta_usd")
    @classmethod
    def reject_zero_delta(cls, value: float) -> float:
        if value == 0:
            raise ValueError("delta_usd must be non-zero.")
        return round(value, 2)


# ---------------------------------------------------------------------------
# Human-in-the-loop MCP Elicitation schema
# ---------------------------------------------------------------------------


class HumanWriteConfirmation(BaseModel):
    """Interactive confirmation form presented to the human user via MCP Elicitation."""

    confirm: bool = Field(
        description="Set to true to explicitly authorize committing this database mutation.",
    )
    reviewer_name: str = Field(
        default="human-operator",
        min_length=2,
        max_length=64,
        description="Name or identifier of the person authorizing the change.",
    )
    reviewer_note: str = Field(
        default="",
        max_length=250,
        description="Optional reviewer note recorded in the immutable audit log.",
    )


# ---------------------------------------------------------------------------
# Standardized response envelope
# ---------------------------------------------------------------------------


class ToolResponse(BaseModel):
    """Structured response envelope returned by all MCP tools."""

    status: Literal[
        "OK",
        "VALIDATION_ERROR",
        "PERMISSION_DENIED",
        "CONFIRMATION_REQUIRED",
        "HUMAN_DENIED",
        "NOT_FOUND",
        "CONFLICT",
        "ERROR",
    ]
    tool_name: str
    audit_request_id: str
    access_mode: str
    summary: str
    data: Any = None
