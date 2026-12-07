"""Operator CLI for running the MCP server, managing human approvals, inspecting audit logs, and running a live demo."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

import anyio
from mcp import Client, ClientSession
from mcp.shared.memory import create_client_server_memory_streams
from mcp.types import ElicitResult

from .audit import AuditManager
from .config import ServerConfig
from .database import FinanceDatabase
from .server import create_mcp_server


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mcp-gov-finance",
        description="Federal Finance Custom MCP Server & Human-in-the-Loop Governance CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # init-db
    p_init = sub.add_parser("init-db", help="Initialize and seed the SQLite dataset and audit DB.")
    p_init.add_argument("--force", action="store_true", help="Drop existing seed data and re-seed.")

    # serve
    p_serve = sub.add_parser("serve", help="Start the MCP server.")
    p_serve.add_argument(
        "--mode",
        choices=["read-only", "read-write"],
        default=None,
        help="Permission mode (defaults to MCP_ACCESS_MODE or 'read-only').",
    )
    p_serve.add_argument(
        "--confirm-mode",
        choices=["auto", "elicitation", "oob-token"],
        default=None,
        help="Write confirmation strategy (defaults to MCP_CONFIRM_MODE or 'auto').",
    )
    p_serve.add_argument(
        "--transport",
        choices=["stdio", "sse", "streamable-http"],
        default="stdio",
        help="MCP transport protocol (default: stdio).",
    )

    # pending
    p_pending = sub.add_parser("pending", help="List pending out-of-band human write approvals.")
    p_pending.add_argument("--all", action="store_true", help="Show approved/denied/consumed requests too.")

    # approve
    p_approve = sub.add_parser("approve", help="Approve a pending write action by APR-... ID.")
    p_approve.add_argument("approval_id", help="Pending approval ID (e.g. APR-1A2B3C4D).")
    p_approve.add_argument("--reviewer", required=True, help="Human reviewer name or email.")
    p_approve.add_argument("--note", default="", help="Optional approval justification note.")

    # deny
    p_deny = sub.add_parser("deny", help="Deny a pending write action by APR-... ID.")
    p_deny.add_argument("approval_id", help="Pending approval ID (e.g. APR-1A2B3C4D).")
    p_deny.add_argument("--reviewer", required=True, help="Human reviewer name or email.")
    p_deny.add_argument("--note", default="Denied by operator", help="Reason for denial.")

    # audit
    p_audit = sub.add_parser("audit", help="Display recent immutable tool audit log entries.")
    p_audit.add_argument("--limit", type=int, default=20, help="Number of entries to display.")
    p_audit.add_argument("--tool", default=None, help="Filter by tool name.")
    p_audit.add_argument("--outcome", default=None, help="Filter by outcome.")

    # demo
    sub.add_parser("demo", help="Run an end-to-end interactive demonstration using the official MCP Client SDK.")
    return parser


async def _run_demo() -> None:
    print("=== Federal Finance MCP Server: End-to-End Security Demo ===\n")

    # 1. Default read-only mode
    ro_cfg = ServerConfig.from_env(access_mode="read_only")
    ro_bundle = create_mcp_server(ro_cfg)
    async with Client(ro_bundle.server) as client:
        tools = (await client.list_tools()).tools
        print(f"[1] Default mode (read_only) exposes {len(tools)} read-only tools:")
        for t in tools:
            print(f"    - {t.name} (read_only_hint={t.annotations.read_only_hint if t.annotations else None})")

        res = await client.call_tool("list_agencies_budget_summary", {"agency_code": "NASA"})
        print("\n[2] Read tool result (NASA summary):")
        print(f"    {res.content[0].text[:240]}...")

        sql_bad = await client.call_tool("run_readonly_sql", {"sql": "DELETE FROM agencies"})
        print("\n[3] Guarded SQL blocked destructive query:")
        print(f"    {sql_bad.content[0].text}")

    # 2. Read-write mode WITH interactive MCP Elicitation human confirmation over bidirectional streams
    rw_cfg = ServerConfig.from_env(access_mode="read_write", confirm_mode="elicitation")
    rw_bundle = create_mcp_server(rw_cfg)

    async def mock_human_decline(context: Any, params: Any) -> ElicitResult:
        print(f"\n[4a] Human Elicitation Prompt Received:\n{params.message}")
        print("     -> Simulating human clicking DECLINE.")
        return ElicitResult(action="decline")

    async with create_client_server_memory_streams() as (c_streams, s_streams):
        c_read, c_write = c_streams
        s_read, s_write = s_streams
        lowlevel = rw_bundle.server._lowlevel_server
        async with anyio.create_task_group() as tg:
            tg.start_soon(lowlevel.run, s_read, s_write, lowlevel.create_initialization_options())
            async with ClientSession(c_read, c_write, elicitation_callback=mock_human_decline) as session:
                await session.initialize()
                rw_tools = (await session.list_tools()).tools
                print(f"\n[4] Read-Write mode exposes {len(rw_tools)} tools (read + gated write).")
                denied = await session.call_tool(
                    "update_contract_status",
                    {
                        "contract_id": "CTR-2026-0005",
                        "new_status": "ACTIVE",
                        "reason": "Testing human decline path in demo",
                    },
                )
                print(f"     -> Server returned: {json.loads(denied.content[0].text)['status']}")
                tg.cancel_scope.cancel()

    # Audit inspection
    recent = rw_bundle.audit.query_audit_logs(limit=5)
    print(f"\n[5] Latest {len(recent)} immutable audit entries in logs/audit.jsonl & data/audit.db:")
    for entry in recent:
        print(
            f"    {entry['timestamp_utc']} | {entry['tool_name']} | "
            f"{entry['access_tier']} | {entry['confirmation_status']} | {entry['outcome']}"
        )


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "init-db":
        cfg = ServerConfig.from_env()
        cfg.ensure_directories()
        db = FinanceDatabase(cfg.db_path)
        seeded = db.initialize(force_reseed=args.force)
        AuditManager(cfg.audit_db_path, cfg.audit_log_path, cfg.approval_secret, cfg.approval_ttl_seconds)
        state = "seeded" if seeded else "already initialized (use --force to reseed)"
        print(f"Database at {cfg.db_path} is {state}.")
        return 0

    if args.command == "serve":
        cfg = ServerConfig.from_env(access_mode=args.mode, confirm_mode=args.confirm_mode)
        bundle = create_mcp_server(cfg)
        # Never print to stdout when using stdio transport!
        print(
            f"[gov-finance-mcp] starting transport={args.transport} access_mode={cfg.access_mode.value} confirm_mode={cfg.confirm_mode.value}",
            file=sys.stderr,
        )
        bundle.server.run(transport=args.transport)
        return 0

    if args.command == "pending":
        cfg = ServerConfig.from_env()
        audit = AuditManager(cfg.audit_db_path, cfg.audit_log_path, cfg.approval_secret, cfg.approval_ttl_seconds)
        rows = audit.list_pending_approvals(status=None if args.all else "PENDING")
        if not rows:
            print("No pending approval requests.")
            return 0
        for row in rows:
            print(
                f"[{row['approval_id']}] status={row['status']} tool={row['tool_name']} "
                f"expires={row['expires_at_utc']}\n  {row['diff_preview']}\n"
            )
        return 0

    if args.command in ("approve", "deny"):
        cfg = ServerConfig.from_env()
        audit = AuditManager(cfg.audit_db_path, cfg.audit_log_path, cfg.approval_secret, cfg.approval_ttl_seconds)
        updated = audit.decide_pending_approval(
            args.approval_id,
            approve=(args.command == "approve"),
            reviewer_name=args.reviewer,
            reviewer_note=args.note,
        )
        print(
            f"Approval {updated['approval_id']} marked {updated['status']} "
            f"by {updated['reviewer_name']} at {updated['reviewed_at_utc']}."
        )
        return 0

    if args.command == "audit":
        cfg = ServerConfig.from_env()
        audit = AuditManager(cfg.audit_db_path, cfg.audit_log_path, cfg.approval_secret, cfg.approval_ttl_seconds)
        entries = audit.query_audit_logs(limit=args.limit, tool_name=args.tool, outcome=args.outcome)
        if not entries:
            print("No audit entries found.")
            return 0
        for e in entries:
            print(
                f"{e['timestamp_utc']} | {e['request_id']} | {e['tool_name']} | "
                f"{e['access_tier']} | {e['outcome']} ({e['duration_ms']}ms) | {e['summary']}"
            )
        return 0

    if args.command == "demo":
        asyncio.run(_run_demo())
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
