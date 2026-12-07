"""Custom Model Context Protocol (MCP) server for Federal Financial & Procurement Data."""

from __future__ import annotations

import csv
import io
import sqlite3
import time
import uuid
from dataclasses import dataclass
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field, ValidationError

from .audit import AuditManager
from .config import AccessMode, ServerConfig
from .database import FinanceDatabase
from .models import (
    AdjustProgramBudgetInput,
    ContractStatus,
    ExportFinancialReportInput,
    ExportFormat,
    GetAgencySummaryInput,
    GetAuditLogInput,
    GetContractDetailsInput,
    RecordContractAwardInput,
    RunReadOnlySQLInput,
    SearchContractsInput,
    ToolResponse,
    UpdateContractStatusInput,
)
from .security import enforce_write_gate


@dataclass
class ServerBundle:
    """Container holding the configured MCPServer and its backing services."""

    server: MCPServer
    config: ServerConfig
    db: FinanceDatabase
    audit: AuditManager


def _new_request_id() -> str:
    return f"REQ-{uuid.uuid4().hex[:10].upper()}"


def _format_validation_errors(exc: ValidationError) -> list[dict[str, Any]]:
    """Convert Pydantic ValidationError items into JSON-safe dictionaries."""
    return [
        {
            "loc": [str(part) for part in err.get("loc", ())],
            "msg": str(err.get("msg", "")),
            "type": str(err.get("type", "")),
        }
        for err in exc.errors()
    ]


def create_mcp_server(config: ServerConfig | None = None) -> ServerBundle:
    """Create and configure the MCPServer with granular read/write permissioning."""
    cfg = config or ServerConfig.from_env()
    cfg.ensure_directories()

    db = FinanceDatabase(cfg.db_path)
    db.initialize(force_reseed=False)

    audit = AuditManager(
        audit_db_path=cfg.audit_db_path,
        audit_log_path=cfg.audit_log_path,
        approval_secret=cfg.approval_secret,
        approval_ttl_seconds=cfg.approval_ttl_seconds,
    )

    mcp = MCPServer(
        name="gov-finance-mcp",
        title="Federal Finance & Procurement MCP Server",
        version="1.0.0",
        description=(
            "Security-first MCP server for querying federal agency budgets, procurement contracts, "
            "and Treasury disbursements. Read-only by default with full audit logging and "
            "human-in-the-loop confirmation for any write action."
        ),
        instructions=(
            f"Server is running in '{cfg.access_mode.value}' mode. "
            "Every tool invocation is logged to an immutable audit trail. "
            "Write tools are disabled in read_only mode and require explicit human confirmation in read_write mode."
        ),
    )

    def _record_and_respond(
        *,
        start_time: float,
        request_id: str,
        tool_name: str,
        access_tier: str,
        params: dict[str, Any],
        validation_status: str,
        confirmation_status: str,
        status: str,
        summary: str,
        data: Any = None,
    ) -> dict[str, Any]:
        duration_ms = (time.perf_counter() - start_time) * 1000.0
        audit.log_tool_call(
            request_id=request_id,
            tool_name=tool_name,
            access_tier=access_tier,
            permission_mode=cfg.access_mode.value,
            params=params,
            validation_status=validation_status,
            confirmation_status=confirmation_status,
            outcome=status,
            duration_ms=duration_ms,
            summary=summary,
        )
        envelope = ToolResponse(
            status=status,  # type: ignore[arg-type]
            tool_name=tool_name,
            audit_request_id=request_id,
            access_mode=cfg.access_mode.value,
            summary=summary,
            data=data,
        )
        return envelope.model_dump(mode="json")

    # =======================================================================
    # READ-ONLY TOOLS (Always exposed)
    # =======================================================================

    @mcp.tool(
        name="list_agencies_budget_summary",
        description="Get enacted budgets, program allocations, obligations, remaining funds, and contract counts by agency.",
        annotations=ToolAnnotations(title="Agency Budget Summary", readOnlyHint=True),
    )
    def list_agencies_budget_summary(
        agency_code: Annotated[
            str | None,
            Field(default=None, description="Optional agency code (NASA, DOE, NSF, HHS, DOT, EPA)."),
        ] = None,
        fiscal_year: Annotated[
            int | None,
            Field(default=None, description="Optional fiscal year filter (2020-2030)."),
        ] = None,
    ) -> dict[str, Any]:
        start = time.perf_counter()
        req_id = _new_request_id()
        raw_params = {"agency_code": agency_code, "fiscal_year": fiscal_year}
        try:
            validated = GetAgencySummaryInput.model_validate(raw_params)
        except ValidationError as exc:
            return _record_and_respond(
                start_time=start,
                request_id=req_id,
                tool_name="list_agencies_budget_summary",
                access_tier="READ",
                params=raw_params,
                validation_status="FAILED",
                confirmation_status="NOT_REQUIRED",
                status="VALIDATION_ERROR",
                summary="Input validation failed.",
                data={"errors": _format_validation_errors(exc)},
            )

        with db.read_only_connection() as conn:
            fy_join = "AND bp.fiscal_year = ?" if validated.fiscal_year else ""
            ctr_fy = "AND pc.fiscal_year = ?" if validated.fiscal_year else ""
            where_agency = "WHERE a.agency_code = ?" if validated.agency_code else ""

            args: list[Any] = []
            if validated.fiscal_year:
                args.append(validated.fiscal_year)
            if validated.fiscal_year:
                args.append(validated.fiscal_year)
            if validated.agency_code:
                args.append(validated.agency_code)

            rows = conn.execute(
                f"""
                SELECT
                    a.agency_code,
                    a.agency_name,
                    a.department,
                    a.total_enacted_budget_usd,
                    COALESCE(SUM(bp.allocated_usd), 0.0) AS program_allocated_usd,
                    COALESCE(SUM(bp.obligated_usd), 0.0) AS program_obligated_usd,
                    COALESCE(SUM(bp.remaining_usd), 0.0) AS program_remaining_usd,
                    COUNT(DISTINCT bp.program_id) AS program_count,
                    (
                        SELECT COUNT(*)
                        FROM procurement_contracts pc
                        WHERE pc.agency_code = a.agency_code {ctr_fy}
                    ) AS contract_count
                FROM agencies a
                LEFT JOIN budget_programs bp
                    ON bp.agency_code = a.agency_code {fy_join}
                {where_agency}
                GROUP BY a.agency_code
                ORDER BY a.total_enacted_budget_usd DESC
                """,
                args,
            ).fetchall()

        items = [dict(r) for r in rows]
        if validated.agency_code and not items:
            return _record_and_respond(
                start_time=start,
                request_id=req_id,
                tool_name="list_agencies_budget_summary",
                access_tier="READ",
                params=validated.model_dump(),
                validation_status="PASSED",
                confirmation_status="NOT_REQUIRED",
                status="NOT_FOUND",
                summary=f"Agency '{validated.agency_code}' not found.",
                data=[],
            )

        return _record_and_respond(
            start_time=start,
            request_id=req_id,
            tool_name="list_agencies_budget_summary",
            access_tier="READ",
            params=validated.model_dump(),
            validation_status="PASSED",
            confirmation_status="NOT_REQUIRED",
            status="OK",
            summary=f"Returned budget summary for {len(items)} agency record(s).",
            data=items,
        )

    @mcp.tool(
        name="search_contracts",
        description="Search federal procurement contracts with strict filters for agency, vendor, status, award bounds, and fiscal year.",
        annotations=ToolAnnotations(title="Search Procurement Contracts", readOnlyHint=True),
    )
    def search_contracts(
        agency_code: Annotated[str | None, Field(default=None, description="Agency code (e.g. NASA, DOE).")] = None,
        vendor_query: Annotated[str | None, Field(default=None, description="Substring match on vendor name.")] = None,
        status: Annotated[ContractStatus | None, Field(default=None, description="Contract status filter.")] = None,
        min_amount_usd: Annotated[float | None, Field(default=None, description="Minimum award USD.")] = None,
        max_amount_usd: Annotated[float | None, Field(default=None, description="Maximum award USD.")] = None,
        fiscal_year: Annotated[int | None, Field(default=None, description="Fiscal year (2020-2030).")] = None,
        limit: Annotated[int, Field(default=25, ge=1, le=100, description="Max results (1-100).")] = 25,
    ) -> dict[str, Any]:
        start = time.perf_counter()
        req_id = _new_request_id()
        raw_params = {
            "agency_code": agency_code,
            "vendor_query": vendor_query,
            "status": status,
            "min_amount_usd": min_amount_usd,
            "max_amount_usd": max_amount_usd,
            "fiscal_year": fiscal_year,
            "limit": limit,
        }
        try:
            validated = SearchContractsInput.model_validate(raw_params)
        except ValidationError as exc:
            return _record_and_respond(
                start_time=start,
                request_id=req_id,
                tool_name="search_contracts",
                access_tier="READ",
                params=raw_params,
                validation_status="FAILED",
                confirmation_status="NOT_REQUIRED",
                status="VALIDATION_ERROR",
                summary="Input validation failed.",
                data={"errors": _format_validation_errors(exc)},
            )

        clauses: list[str] = []
        args: list[Any] = []
        if validated.agency_code:
            clauses.append("pc.agency_code = ?")
            args.append(validated.agency_code)
        if validated.vendor_query:
            clauses.append("LOWER(pc.vendor_name) LIKE ?")
            args.append(f"%{validated.vendor_query.lower()}%")
        if validated.status:
            clauses.append("pc.status = ?")
            args.append(validated.status)
        if validated.min_amount_usd is not None:
            clauses.append("pc.award_amount_usd >= ?")
            args.append(validated.min_amount_usd)
        if validated.max_amount_usd is not None:
            clauses.append("pc.award_amount_usd <= ?")
            args.append(validated.max_amount_usd)
        if validated.fiscal_year is not None:
            clauses.append("pc.fiscal_year = ?")
            args.append(validated.fiscal_year)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        args.append(validated.limit)

        with db.read_only_connection() as conn:
            rows = conn.execute(
                f"""
                SELECT
                    pc.contract_id, pc.program_id, pc.agency_code, pc.vendor_name,
                    pc.vendor_uei, pc.award_amount_usd, pc.status, pc.award_date,
                    pc.fiscal_year, pc.description, bp.program_name
                FROM procurement_contracts pc
                JOIN budget_programs bp ON bp.program_id = pc.program_id
                {where}
                ORDER BY pc.award_amount_usd DESC
                LIMIT ?
                """,
                args,
            ).fetchall()

        items = [dict(r) for r in rows]
        return _record_and_respond(
            start_time=start,
            request_id=req_id,
            tool_name="search_contracts",
            access_tier="READ",
            params=validated.model_dump(),
            validation_status="PASSED",
            confirmation_status="NOT_REQUIRED",
            status="OK",
            summary=f"Found {len(items)} matching procurement contract(s).",
            data=items,
        )

    @mcp.tool(
        name="get_contract_details",
        description="Retrieve full contract record, parent budget program, agency OIG contact, and disbursement history.",
        annotations=ToolAnnotations(title="Contract Details", readOnlyHint=True),
    )
    def get_contract_details(
        contract_id: Annotated[str, Field(description="Contract identifier (format: CTR-YYYY-NNNN).")],
    ) -> dict[str, Any]:
        start = time.perf_counter()
        req_id = _new_request_id()
        raw_params = {"contract_id": contract_id}
        try:
            validated = GetContractDetailsInput.model_validate(raw_params)
        except ValidationError as exc:
            return _record_and_respond(
                start_time=start,
                request_id=req_id,
                tool_name="get_contract_details",
                access_tier="READ",
                params=raw_params,
                validation_status="FAILED",
                confirmation_status="NOT_REQUIRED",
                status="VALIDATION_ERROR",
                summary="Invalid contract_id format.",
                data={"errors": _format_validation_errors(exc)},
            )

        with db.read_only_connection() as conn:
            contract = conn.execute(
                """
                SELECT pc.*, bp.program_name, bp.allocated_usd, bp.obligated_usd, bp.remaining_usd,
                       a.agency_name, a.inspector_general_email
                FROM procurement_contracts pc
                JOIN budget_programs bp ON bp.program_id = pc.program_id
                JOIN agencies a ON a.agency_code = pc.agency_code
                WHERE pc.contract_id = ?
                """,
                (validated.contract_id,),
            ).fetchone()
            if contract is None:
                return _record_and_respond(
                    start_time=start,
                    request_id=req_id,
                    tool_name="get_contract_details",
                    access_tier="READ",
                    params=validated.model_dump(),
                    validation_status="PASSED",
                    confirmation_status="NOT_REQUIRED",
                    status="NOT_FOUND",
                    summary=f"Contract '{validated.contract_id}' does not exist.",
                    data=None,
                )

            disbursements = conn.execute(
                """
                SELECT disbursement_id, payment_date, amount_usd, treasury_account_symbol, payment_status
                FROM disbursements
                WHERE contract_id = ?
                ORDER BY payment_date ASC
                """,
                (validated.contract_id,),
            ).fetchall()

        disb_list = [dict(d) for d in disbursements]
        total_settled = sum(d["amount_usd"] for d in disb_list if d["payment_status"] == "SETTLED")
        payload = {
            "contract": dict(contract),
            "disbursements": disb_list,
            "total_settled_usd": round(total_settled, 2),
        }
        return _record_and_respond(
            start_time=start,
            request_id=req_id,
            tool_name="get_contract_details",
            access_tier="READ",
            params=validated.model_dump(),
            validation_status="PASSED",
            confirmation_status="NOT_REQUIRED",
            status="OK",
            summary=f"Loaded details and {len(disb_list)} disbursement(s) for {validated.contract_id}.",
            data=payload,
        )

    @mcp.tool(
        name="run_readonly_sql",
        description="Execute a single guarded SELECT/WITH SQL query against the read-only SQLite connection (capped at 100 rows).",
        annotations=ToolAnnotations(title="Guarded Read-Only SQL", readOnlyHint=True),
    )
    def run_readonly_sql(
        sql: Annotated[str, Field(description="Single SELECT or WITH...SELECT query without comments or semicolons.")],
        limit: Annotated[int, Field(default=50, ge=1, le=100, description="Row limit (1-100).")] = 50,
    ) -> dict[str, Any]:
        start = time.perf_counter()
        req_id = _new_request_id()
        raw_params = {"sql": sql, "limit": limit}
        try:
            validated = RunReadOnlySQLInput.model_validate(raw_params)
        except ValidationError as exc:
            return _record_and_respond(
                start_time=start,
                request_id=req_id,
                tool_name="run_readonly_sql",
                access_tier="READ",
                params=raw_params,
                validation_status="FAILED",
                confirmation_status="NOT_REQUIRED",
                status="VALIDATION_ERROR",
                summary="SQL safety validation rejected the query.",
                data={"errors": _format_validation_errors(exc)},
            )

        effective_limit = min(validated.limit, cfg.max_sql_rows)
        try:
            with db.read_only_connection() as conn:
                cursor = conn.execute(validated.sql)
                fetched = cursor.fetchmany(effective_limit + 1)
                truncated = len(fetched) > effective_limit
                rows = [dict(r) for r in fetched[:effective_limit]]
        except sqlite3.Error as exc:
            return _record_and_respond(
                start_time=start,
                request_id=req_id,
                tool_name="run_readonly_sql",
                access_tier="READ",
                params=validated.model_dump(),
                validation_status="PASSED",
                confirmation_status="NOT_REQUIRED",
                status="ERROR",
                summary=f"SQLite execution error: {exc}",
                data={"sqlite_error": str(exc)},
            )

        return _record_and_respond(
            start_time=start,
            request_id=req_id,
            tool_name="run_readonly_sql",
            access_tier="READ",
            params=validated.model_dump(),
            validation_status="PASSED",
            confirmation_status="NOT_REQUIRED",
            status="OK",
            summary=f"Executed read-only SQL query; returned {len(rows)} row(s) (truncated={truncated}).",
            data={"row_count": len(rows), "truncated": truncated, "rows": rows},
        )

    @mcp.tool(
        name="export_financial_report",
        description="Generate a spreadsheet-ready CSV or JSON financial report across programs and procurement contracts.",
        annotations=ToolAnnotations(title="Export Financial Report", readOnlyHint=True),
    )
    def export_financial_report(
        agency_code: Annotated[str | None, Field(default=None, description="Optional agency filter.")] = None,
        fiscal_year: Annotated[int | None, Field(default=None, description="Optional fiscal year filter.")] = None,
        report_format: Annotated[ExportFormat, Field(default="csv", description="Output format: csv or json.")] = "csv",
    ) -> dict[str, Any]:
        start = time.perf_counter()
        req_id = _new_request_id()
        raw_params = {
            "agency_code": agency_code,
            "fiscal_year": fiscal_year,
            "report_format": report_format,
        }
        try:
            validated = ExportFinancialReportInput.model_validate(raw_params)
        except ValidationError as exc:
            return _record_and_respond(
                start_time=start,
                request_id=req_id,
                tool_name="export_financial_report",
                access_tier="READ",
                params=raw_params,
                validation_status="FAILED",
                confirmation_status="NOT_REQUIRED",
                status="VALIDATION_ERROR",
                summary="Report filter validation failed.",
                data={"errors": _format_validation_errors(exc)},
            )

        clauses: list[str] = []
        args: list[Any] = []
        if validated.agency_code:
            clauses.append("bp.agency_code = ?")
            args.append(validated.agency_code)
        if validated.fiscal_year:
            clauses.append("bp.fiscal_year = ?")
            args.append(validated.fiscal_year)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        with db.read_only_connection() as conn:
            rows = conn.execute(
                f"""
                SELECT
                    bp.agency_code,
                    bp.fiscal_year,
                    bp.program_id,
                    bp.program_name,
                    bp.allocated_usd,
                    bp.obligated_usd,
                    bp.remaining_usd,
                    pc.contract_id,
                    pc.vendor_name,
                    pc.award_amount_usd,
                    pc.status AS contract_status
                FROM budget_programs bp
                LEFT JOIN procurement_contracts pc ON pc.program_id = bp.program_id
                {where}
                ORDER BY bp.agency_code, bp.fiscal_year, bp.program_id, pc.contract_id
                """,
                args,
            ).fetchall()

        records = [dict(r) for r in rows]
        if validated.report_format == "csv":
            buf = io.StringIO()
            fieldnames = [
                "agency_code",
                "fiscal_year",
                "program_id",
                "program_name",
                "allocated_usd",
                "obligated_usd",
                "remaining_usd",
                "contract_id",
                "vendor_name",
                "award_amount_usd",
                "contract_status",
            ]
            writer = csv.DictWriter(buf, fieldnames=fieldnames)
            writer.writeheader()
            for rec in records:
                writer.writerow(rec)
            rendered: Any = buf.getvalue()
        else:
            rendered = records

        return _record_and_respond(
            start_time=start,
            request_id=req_id,
            tool_name="export_financial_report",
            access_tier="READ",
            params=validated.model_dump(),
            validation_status="PASSED",
            confirmation_status="NOT_REQUIRED",
            status="OK",
            summary=f"Generated {validated.report_format.upper()} report with {len(records)} row(s).",
            data={"format": validated.report_format, "row_count": len(records), "content": rendered},
        )

    @mcp.tool(
        name="get_audit_log",
        description="Inspect recent immutable audit log entries for all MCP tool calls.",
        annotations=ToolAnnotations(title="Inspect Audit Log", readOnlyHint=True),
    )
    def get_audit_log(
        limit: Annotated[int, Field(default=20, ge=1, le=100, description="Number of entries to retrieve.")] = 20,
        tool_name: Annotated[str | None, Field(default=None, description="Filter by tool name.")] = None,
        outcome: Annotated[str | None, Field(default=None, description="Filter by outcome (e.g. OK, HUMAN_DENIED).")] = None,
    ) -> dict[str, Any]:
        start = time.perf_counter()
        req_id = _new_request_id()
        raw_params = {"limit": limit, "tool_name": tool_name, "outcome": outcome}
        try:
            validated = GetAuditLogInput.model_validate(raw_params)
        except ValidationError as exc:
            return _record_and_respond(
                start_time=start,
                request_id=req_id,
                tool_name="get_audit_log",
                access_tier="SYSTEM",
                params=raw_params,
                validation_status="FAILED",
                confirmation_status="NOT_REQUIRED",
                status="VALIDATION_ERROR",
                summary="Audit filter validation failed.",
                data={"errors": _format_validation_errors(exc)},
            )

        entries = audit.query_audit_logs(
            limit=validated.limit,
            tool_name=validated.tool_name,
            outcome=validated.outcome,
        )
        return _record_and_respond(
            start_time=start,
            request_id=req_id,
            tool_name="get_audit_log",
            access_tier="SYSTEM",
            params=validated.model_dump(),
            validation_status="PASSED",
            confirmation_status="NOT_REQUIRED",
            status="OK",
            summary=f"Retrieved {len(entries)} audit log entry(s).",
            data=entries,
        )

    # =======================================================================
    # WRITE TOOLS (Exposed ONLY in read_write mode; ALWAYS human-confirmed)
    # =======================================================================

    if cfg.access_mode == AccessMode.READ_WRITE:

        @mcp.tool(
            name="record_contract_award",
            description="[WRITE - HUMAN CONFIRMATION REQUIRED] Record a new procurement contract and obligate program funds.",
            annotations=ToolAnnotations(
                title="Record Contract Award",
                readOnlyHint=False,
                destructiveHint=True,
                idempotentHint=False,
            ),
        )
        async def record_contract_award(
            contract_id: Annotated[str, Field(description="Unique contract ID (CTR-YYYY-NNNN).")],
            program_id: Annotated[str, Field(description="Budget program ID (PRG-AGENCY-YYYY-NN).")],
            vendor_name: Annotated[str, Field(description="Vendor legal name.")],
            vendor_uei: Annotated[str, Field(description="Vendor UEI (UEI-XXXXXX).")],
            award_amount_usd: Annotated[float, Field(description="Award amount in USD.")],
            award_date: Annotated[str, Field(description="Award date (YYYY-MM-DD).")],
            description: Annotated[str, Field(description="Contract scope description.")],
            justification: Annotated[str, Field(description="Audit justification for this award.")],
            approval_id: Annotated[
                str | None,
                Field(default=None, description="Out-of-band human approval ID (APR-XXXXXXXX), if applicable."),
            ] = None,
            ctx: Context | None = None,
        ) -> dict[str, Any]:
            start = time.perf_counter()
            req_id = _new_request_id()
            raw_params = {
                "contract_id": contract_id,
                "program_id": program_id,
                "vendor_name": vendor_name,
                "vendor_uei": vendor_uei,
                "award_amount_usd": award_amount_usd,
                "award_date": award_date,
                "description": description,
                "justification": justification,
                "approval_id": approval_id,
            }
            try:
                validated = RecordContractAwardInput.model_validate(raw_params)
            except ValidationError as exc:
                return _record_and_respond(
                    start_time=start,
                    request_id=req_id,
                    tool_name="record_contract_award",
                    access_tier="WRITE",
                    params=raw_params,
                    validation_status="FAILED",
                    confirmation_status="NOT_REACHED",
                    status="VALIDATION_ERROR",
                    summary="Write input validation failed.",
                    data={"errors": _format_validation_errors(exc)},
                )

            # Pre-flight semantic check in read-only mode before bothering a human
            with db.read_only_connection() as conn:
                existing = conn.execute(
                    "SELECT 1 FROM procurement_contracts WHERE contract_id = ?",
                    (validated.contract_id,),
                ).fetchone()
                if existing is not None:
                    return _record_and_respond(
                        start_time=start,
                        request_id=req_id,
                        tool_name="record_contract_award",
                        access_tier="WRITE",
                        params=validated.model_dump(),
                        validation_status="PASSED",
                        confirmation_status="NOT_REACHED",
                        status="CONFLICT",
                        summary=f"Contract '{validated.contract_id}' already exists.",
                        data=None,
                    )
                program = conn.execute(
                    "SELECT * FROM budget_programs WHERE program_id = ?",
                    (validated.program_id,),
                ).fetchone()
                if program is None:
                    return _record_and_respond(
                        start_time=start,
                        request_id=req_id,
                        tool_name="record_contract_award",
                        access_tier="WRITE",
                        params=validated.model_dump(),
                        validation_status="PASSED",
                        confirmation_status="NOT_REACHED",
                        status="NOT_FOUND",
                        summary=f"Program '{validated.program_id}' does not exist.",
                        data=None,
                    )
                if validated.award_amount_usd > program["remaining_usd"]:
                    return _record_and_respond(
                        start_time=start,
                        request_id=req_id,
                        tool_name="record_contract_award",
                        access_tier="WRITE",
                        params=validated.model_dump(),
                        validation_status="PASSED",
                        confirmation_status="NOT_REACHED",
                        status="CONFLICT",
                        summary=(
                            f"Insufficient funds in {validated.program_id}: "
                            f"requested ${validated.award_amount_usd:,.2f}, remaining ${program['remaining_usd']:,.2f}."
                        ),
                        data=None,
                    )

            diff_preview = (
                f"INSERT procurement_contracts ({validated.contract_id}) -> "
                f"vendor='{validated.vendor_name}' ({validated.vendor_uei}), "
                f"program={validated.program_id} ({program['agency_code']} FY{program['fiscal_year']}), "
                f"amount=${validated.award_amount_usd:,.2f}\n"
                f"UPDATE budget_programs ({validated.program_id}) -> "
                f"remaining_usd: ${program['remaining_usd']:,.2f} -> ${program['remaining_usd'] - validated.award_amount_usd:,.2f}\n"
                f"Justification: {validated.justification}"
            )

            decision = await enforce_write_gate(
                config=cfg,
                audit=audit,
                ctx=ctx,
                tool_name="record_contract_award",
                params=validated.model_dump(),
                diff_preview=diff_preview,
                approval_id=validated.approval_id,
            )
            if not decision.approved:
                return _record_and_respond(
                    start_time=start,
                    request_id=req_id,
                    tool_name="record_contract_award",
                    access_tier="WRITE",
                    params=validated.model_dump(),
                    validation_status="PASSED",
                    confirmation_status=decision.confirmation_status,
                    status=decision.outcome,
                    summary=decision.message,
                    data=decision.pending_approval,
                )

            with db.write_transaction() as conn:
                prog_now = conn.execute(
                    "SELECT agency_code, fiscal_year, obligated_usd, remaining_usd FROM budget_programs WHERE program_id = ?",
                    (validated.program_id,),
                ).fetchone()
                if prog_now is None or validated.award_amount_usd > prog_now["remaining_usd"]:
                    raise RuntimeError("Concurrent modification invalidated program balance.")
                conn.execute(
                    """
                    INSERT INTO procurement_contracts (
                        contract_id, program_id, agency_code, vendor_name, vendor_uei,
                        award_amount_usd, status, award_date, fiscal_year, description
                    ) VALUES (?, ?, ?, ?, ?, ?, 'ACTIVE', ?, ?, ?)
                    """,
                    (
                        validated.contract_id,
                        validated.program_id,
                        prog_now["agency_code"],
                        validated.vendor_name,
                        validated.vendor_uei,
                        validated.award_amount_usd,
                        validated.award_date,
                        prog_now["fiscal_year"],
                        validated.description,
                    ),
                )
                conn.execute(
                    """
                    UPDATE budget_programs
                    SET obligated_usd = obligated_usd + ?,
                        remaining_usd = remaining_usd - ?
                    WHERE program_id = ?
                    """,
                    (validated.award_amount_usd, validated.award_amount_usd, validated.program_id),
                )

            return _record_and_respond(
                start_time=start,
                request_id=req_id,
                tool_name="record_contract_award",
                access_tier="WRITE",
                params=validated.model_dump(),
                validation_status="PASSED",
                confirmation_status=decision.confirmation_status,
                status="OK",
                summary=f"Recorded contract {validated.contract_id} (${validated.award_amount_usd:,.2f}). {decision.message}",
                data={"contract_id": validated.contract_id, "program_id": validated.program_id},
            )

        @mcp.tool(
            name="update_contract_status",
            description="[WRITE - HUMAN CONFIRMATION REQUIRED] Update the lifecycle status of an existing procurement contract.",
            annotations=ToolAnnotations(
                title="Update Contract Status",
                readOnlyHint=False,
                destructiveHint=True,
                idempotentHint=True,
            ),
        )
        async def update_contract_status(
            contract_id: Annotated[str, Field(description="Existing contract ID (CTR-YYYY-NNNN).")],
            new_status: Annotated[ContractStatus, Field(description="Target contract status.")],
            reason: Annotated[str, Field(description="Mandatory audit reason for status change.")],
            approval_id: Annotated[
                str | None,
                Field(default=None, description="Out-of-band human approval ID (APR-XXXXXXXX), if applicable."),
            ] = None,
            ctx: Context | None = None,
        ) -> dict[str, Any]:
            start = time.perf_counter()
            req_id = _new_request_id()
            raw_params = {
                "contract_id": contract_id,
                "new_status": new_status,
                "reason": reason,
                "approval_id": approval_id,
            }
            try:
                validated = UpdateContractStatusInput.model_validate(raw_params)
            except ValidationError as exc:
                return _record_and_respond(
                    start_time=start,
                    request_id=req_id,
                    tool_name="update_contract_status",
                    access_tier="WRITE",
                    params=raw_params,
                    validation_status="FAILED",
                    confirmation_status="NOT_REACHED",
                    status="VALIDATION_ERROR",
                    summary="Write input validation failed.",
                    data={"errors": _format_validation_errors(exc)},
                )

            with db.read_only_connection() as conn:
                contract = conn.execute(
                    "SELECT contract_id, vendor_name, agency_code, status, award_amount_usd FROM procurement_contracts WHERE contract_id = ?",
                    (validated.contract_id,),
                ).fetchone()
            if contract is None:
                return _record_and_respond(
                    start_time=start,
                    request_id=req_id,
                    tool_name="update_contract_status",
                    access_tier="WRITE",
                    params=validated.model_dump(),
                    validation_status="PASSED",
                    confirmation_status="NOT_REACHED",
                    status="NOT_FOUND",
                    summary=f"Contract '{validated.contract_id}' not found.",
                    data=None,
                )
            if contract["status"] == validated.new_status:
                return _record_and_respond(
                    start_time=start,
                    request_id=req_id,
                    tool_name="update_contract_status",
                    access_tier="WRITE",
                    params=validated.model_dump(),
                    validation_status="PASSED",
                    confirmation_status="NOT_REACHED",
                    status="CONFLICT",
                    summary=f"Contract '{validated.contract_id}' is already in status '{validated.new_status}'.",
                    data=None,
                )

            diff_preview = (
                f"UPDATE procurement_contracts ({validated.contract_id}, {contract['vendor_name']}, "
                f"{contract['agency_code']}, ${contract['award_amount_usd']:,.2f}):\n"
                f"  status: '{contract['status']}' -> '{validated.new_status}'\n"
                f"  reason: {validated.reason}"
            )

            decision = await enforce_write_gate(
                config=cfg,
                audit=audit,
                ctx=ctx,
                tool_name="update_contract_status",
                params=validated.model_dump(),
                diff_preview=diff_preview,
                approval_id=validated.approval_id,
            )
            if not decision.approved:
                return _record_and_respond(
                    start_time=start,
                    request_id=req_id,
                    tool_name="update_contract_status",
                    access_tier="WRITE",
                    params=validated.model_dump(),
                    validation_status="PASSED",
                    confirmation_status=decision.confirmation_status,
                    status=decision.outcome,
                    summary=decision.message,
                    data=decision.pending_approval,
                )

            with db.write_transaction() as conn:
                conn.execute(
                    "UPDATE procurement_contracts SET status = ? WHERE contract_id = ?",
                    (validated.new_status, validated.contract_id),
                )

            return _record_and_respond(
                start_time=start,
                request_id=req_id,
                tool_name="update_contract_status",
                access_tier="WRITE",
                params=validated.model_dump(),
                validation_status="PASSED",
                confirmation_status=decision.confirmation_status,
                status="OK",
                summary=(
                    f"Updated {validated.contract_id} status from '{contract['status']}' "
                    f"to '{validated.new_status}'. {decision.message}"
                ),
                data={
                    "contract_id": validated.contract_id,
                    "previous_status": contract["status"],
                    "new_status": validated.new_status,
                },
            )

        @mcp.tool(
            name="adjust_program_budget",
            description="[WRITE - HUMAN CONFIRMATION REQUIRED] Increase or rescind a budget program's allocated and remaining funds.",
            annotations=ToolAnnotations(
                title="Adjust Program Budget",
                readOnlyHint=False,
                destructiveHint=True,
                idempotentHint=False,
            ),
        )
        async def adjust_program_budget(
            program_id: Annotated[str, Field(description="Budget program ID (PRG-AGENCY-YYYY-NN).")],
            delta_usd: Annotated[float, Field(description="Non-zero adjustment amount in USD (positive or negative).")],
            reason: Annotated[str, Field(description="Mandatory justification for budget adjustment.")],
            approval_id: Annotated[
                str | None,
                Field(default=None, description="Out-of-band human approval ID (APR-XXXXXXXX), if applicable."),
            ] = None,
            ctx: Context | None = None,
        ) -> dict[str, Any]:
            start = time.perf_counter()
            req_id = _new_request_id()
            raw_params = {
                "program_id": program_id,
                "delta_usd": delta_usd,
                "reason": reason,
                "approval_id": approval_id,
            }
            try:
                validated = AdjustProgramBudgetInput.model_validate(raw_params)
            except ValidationError as exc:
                return _record_and_respond(
                    start_time=start,
                    request_id=req_id,
                    tool_name="adjust_program_budget",
                    access_tier="WRITE",
                    params=raw_params,
                    validation_status="FAILED",
                    confirmation_status="NOT_REACHED",
                    status="VALIDATION_ERROR",
                    summary="Budget adjustment validation failed.",
                    data={"errors": _format_validation_errors(exc)},
                )

            with db.read_only_connection() as conn:
                prog = conn.execute(
                    "SELECT * FROM budget_programs WHERE program_id = ?",
                    (validated.program_id,),
                ).fetchone()
            if prog is None:
                return _record_and_respond(
                    start_time=start,
                    request_id=req_id,
                    tool_name="adjust_program_budget",
                    access_tier="WRITE",
                    params=validated.model_dump(),
                    validation_status="PASSED",
                    confirmation_status="NOT_REACHED",
                    status="NOT_FOUND",
                    summary=f"Program '{validated.program_id}' not found.",
                    data=None,
                )

            new_allocated = prog["allocated_usd"] + validated.delta_usd
            new_remaining = prog["remaining_usd"] + validated.delta_usd
            if new_remaining < 0 or new_allocated < prog["obligated_usd"]:
                return _record_and_respond(
                    start_time=start,
                    request_id=req_id,
                    tool_name="adjust_program_budget",
                    access_tier="WRITE",
                    params=validated.model_dump(),
                    validation_status="PASSED",
                    confirmation_status="NOT_REACHED",
                    status="CONFLICT",
                    summary=(
                        f"Adjustment of ${validated.delta_usd:,.2f} would drive remaining_usd below zero "
                        f"(${new_remaining:,.2f})."
                    ),
                    data=None,
                )

            diff_preview = (
                f"UPDATE budget_programs ({validated.program_id} - {prog['program_name']}):\n"
                f"  allocated_usd: ${prog['allocated_usd']:,.2f} -> ${new_allocated:,.2f}\n"
                f"  remaining_usd: ${prog['remaining_usd']:,.2f} -> ${new_remaining:,.2f}\n"
                f"  reason: {validated.reason}"
            )

            decision = await enforce_write_gate(
                config=cfg,
                audit=audit,
                ctx=ctx,
                tool_name="adjust_program_budget",
                params=validated.model_dump(),
                diff_preview=diff_preview,
                approval_id=validated.approval_id,
            )
            if not decision.approved:
                return _record_and_respond(
                    start_time=start,
                    request_id=req_id,
                    tool_name="adjust_program_budget",
                    access_tier="WRITE",
                    params=validated.model_dump(),
                    validation_status="PASSED",
                    confirmation_status=decision.confirmation_status,
                    status=decision.outcome,
                    summary=decision.message,
                    data=decision.pending_approval,
                )

            with db.write_transaction() as conn:
                conn.execute(
                    """
                    UPDATE budget_programs
                    SET allocated_usd = allocated_usd + ?,
                        remaining_usd = remaining_usd + ?
                    WHERE program_id = ?
                    """,
                    (validated.delta_usd, validated.delta_usd, validated.program_id),
                )

            return _record_and_respond(
                start_time=start,
                request_id=req_id,
                tool_name="adjust_program_budget",
                access_tier="WRITE",
                params=validated.model_dump(),
                validation_status="PASSED",
                confirmation_status=decision.confirmation_status,
                status="OK",
                summary=(
                    f"Adjusted {validated.program_id} by ${validated.delta_usd:+,.2f} "
                    f"(new remaining: ${new_remaining:,.2f}). {decision.message}"
                ),
                data={
                    "program_id": validated.program_id,
                    "new_allocated_usd": new_allocated,
                    "new_remaining_usd": new_remaining,
                },
            )

    # =======================================================================
    # MCP RESOURCES (Read-only context)
    # =======================================================================

    @mcp.resource(
        "finance://schema",
        name="database_schema",
        title="Federal Finance SQLite Schema",
        description="Relational schema for agencies, budget_programs, procurement_contracts, and disbursements.",
        mime_type="text/plain",
    )
    def get_database_schema() -> str:
        with db.read_only_connection() as conn:
            rows = conn.execute(
                "SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        return "\n\n".join(f"-- Table: {r['name']}\n{r['sql']};" for r in rows)

    @mcp.resource(
        "finance://policy",
        name="security_policy",
        title="MCP Server Security & Permission Policy",
        description="Active access mode, confirmation policy, and audit logging configuration.",
        mime_type="application/json",
    )
    def get_security_policy() -> str:
        import json

        return json.dumps(
            {
                "access_mode": cfg.access_mode.value,
                "confirm_mode": cfg.confirm_mode.value,
                "write_tools_exposed": cfg.access_mode == AccessMode.READ_WRITE,
                "read_only_tools": [
                    "list_agencies_budget_summary",
                    "search_contracts",
                    "get_contract_details",
                    "run_readonly_sql",
                    "export_financial_report",
                    "get_audit_log",
                ],
                "write_tools": (
                    ["record_contract_award", "update_contract_status", "adjust_program_budget"]
                    if cfg.access_mode == AccessMode.READ_WRITE
                    else []
                ),
                "audit_log_path": str(cfg.audit_log_path),
                "approval_ttl_seconds": cfg.approval_ttl_seconds,
            },
            indent=2,
        )

    # =======================================================================
    # MCP PROMPT TEMPLATE
    # =======================================================================

    @mcp.prompt(
        name="audit_agency_spending",
        description="Guided compliance review prompt for an agency's budget utilization and flagged contracts.",
    )
    def audit_agency_spending(agency_code: str = "NASA") -> str:
        return (
            f"Perform a fiscal compliance review for federal agency '{agency_code}':\n"
            f"1. Call `list_agencies_budget_summary` with agency_code='{agency_code}'.\n"
            f"2. Call `search_contracts` for agency_code='{agency_code}' and identify any contracts with status "
            "SUSPENDED or UNDER_REVIEW.\n"
            "3. Call `get_contract_details` on each flagged contract to inspect HELD or PENDING disbursements.\n"
            "4. Summarize total enacted budget, remaining obligations, and risk items without proposing unauthorized writes."
        )

    return ServerBundle(server=mcp, config=cfg, db=db, audit=audit)
