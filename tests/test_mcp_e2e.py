"""End-to-end MCP Client <-> Server tests covering read-only default, elicitation, and OOB CLI confirmation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client, ClientSession
from mcp.shared.memory import create_client_server_memory_streams
from mcp.types import ElicitResult

from mcp_gov_finance.config import ServerConfig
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


def test_read_only_mode_hides_write_tools_and_queries_work(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = _isolated_config(tmp_path, access_mode="read_only")
        bundle = create_mcp_server(cfg)
        async with Client(bundle.server) as client:
            tools = (await client.list_tools()).tools
            tool_names = {t.name for t in tools}
            assert "list_agencies_budget_summary" in tool_names
            assert "search_contracts" in tool_names
            assert "run_readonly_sql" in tool_names
            assert "record_contract_award" not in tool_names
            assert "update_contract_status" not in tool_names
            assert "adjust_program_budget" not in tool_names

            res = await client.call_tool("search_contracts", {"agency_code": "NASA", "limit": 5})
            payload = json.loads(res.content[0].text)
            assert payload["status"] == "OK"
            assert len(payload["data"]) >= 3

            csv_res = await client.call_tool(
                "export_financial_report",
                {"agency_code": "DOE", "report_format": "csv"},
            )
            csv_payload = json.loads(csv_res.content[0].text)
            assert csv_payload["status"] == "OK"
            assert "agency_code,fiscal_year,program_id" in csv_payload["data"]["content"]

    anyio.run(_run)


def test_read_write_elicitation_approve_and_decline(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = _isolated_config(tmp_path, access_mode="read_write", confirm_mode="elicitation")
        bundle = create_mcp_server(cfg)
        lowlevel = bundle.server._lowlevel_server

        # 1. Decline path: DB must remain unchanged
        async def decline_cb(ctx: Any, params: Any) -> ElicitResult:
            return ElicitResult(action="decline")

        async with create_client_server_memory_streams() as (c_streams, s_streams):
            c_read, c_write = c_streams
            s_read, s_write = s_streams
            async with anyio.create_task_group() as tg:
                tg.start_soon(lowlevel.run, s_read, s_write, lowlevel.create_initialization_options())
                async with ClientSession(c_read, c_write, elicitation_callback=decline_cb) as sess:
                    await sess.initialize()
                    declined = await sess.call_tool(
                        "update_contract_status",
                        {
                            "contract_id": "CTR-2026-0005",
                            "new_status": "ACTIVE",
                            "reason": "Attempting status change without approval",
                        },
                    )
                    assert json.loads(declined.content[0].text)["status"] == "HUMAN_DENIED"
                    check = await sess.call_tool("get_contract_details", {"contract_id": "CTR-2026-0005"})
                    assert json.loads(check.content[0].text)["data"]["contract"]["status"] == "UNDER_REVIEW"
                    tg.cancel_scope.cancel()

        # 2. Approve path: DB updates atomically and logs human reviewer
        async def approve_cb(ctx: Any, params: Any) -> ElicitResult:
            return ElicitResult(
                action="accept",
                content={
                    "confirm": True,
                    "reviewer_name": "sagar-reviewer",
                    "reviewer_note": "Verified IG clearance",
                },
            )

        async with create_client_server_memory_streams() as (c_streams, s_streams):
            c_read, c_write = c_streams
            s_read, s_write = s_streams
            async with anyio.create_task_group() as tg:
                tg.start_soon(lowlevel.run, s_read, s_write, lowlevel.create_initialization_options())
                async with ClientSession(c_read, c_write, elicitation_callback=approve_cb) as sess:
                    await sess.initialize()
                    approved = await sess.call_tool(
                        "update_contract_status",
                        {
                            "contract_id": "CTR-2026-0005",
                            "new_status": "ACTIVE",
                            "reason": "OIG audit review cleared vendor",
                        },
                    )
                    body = json.loads(approved.content[0].text)
                    assert body["status"] == "OK"
                    assert body["data"]["new_status"] == "ACTIVE"

                    check = await sess.call_tool("get_contract_details", {"contract_id": "CTR-2026-0005"})
                    assert json.loads(check.content[0].text)["data"]["contract"]["status"] == "ACTIVE"
                    tg.cancel_scope.cancel()

    anyio.run(_run)


def test_oob_cli_confirmation_flow_for_record_contract_award(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = _isolated_config(tmp_path, access_mode="read_write", confirm_mode="oob_token")
        bundle = create_mcp_server(cfg)

        award_args = {
            "contract_id": "CTR-2026-8888",
            "program_id": "PRG-NASA-2026-02",
            "vendor_name": "Helios Orbital Systems",
            "vendor_uei": "UEI-HEL99881Z",
            "award_amount_usd": 50_000_000.0,
            "award_date": "2026-07-15",
            "description": "Next-gen solar radiometer calibration unit",
            "justification": "FY2026 climate satellite replenishment award",
        }

        async with Client(bundle.server) as client:
            # First call returns CONFIRMATION_REQUIRED with approval_id
            first = await client.call_tool("record_contract_award", award_args)
            first_json = json.loads(first.content[0].text)
            assert first_json["status"] == "CONFIRMATION_REQUIRED"
            aid = first_json["data"]["approval_id"]

            # Human approves out-of-band via AuditManager (same backend as CLI `approve`)
            bundle.audit.decide_pending_approval(aid, approve=True, reviewer_name="cfo-office")

            # Retry with approval_id executes write and updates remaining program balance
            second = await client.call_tool(
                "record_contract_award",
                {**award_args, "approval_id": aid},
            )
            second_json = json.loads(second.content[0].text)
            assert second_json["status"] == "OK"

            details = await client.call_tool("get_contract_details", {"contract_id": "CTR-2026-8888"})
            details_json = json.loads(details.content[0].text)
            assert details_json["status"] == "OK"
            assert details_json["data"]["contract"]["vendor_name"] == "Helios Orbital Systems"
            # Initial PRG-NASA-2026-02 remaining was 830M -> now 780M
            assert details_json["data"]["contract"]["remaining_usd"] == 780_000_000.0

    anyio.run(_run)


def test_resources_prompts_and_budget_adjustment(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = _isolated_config(tmp_path, access_mode="read_write", confirm_mode="elicitation")
        bundle = create_mcp_server(cfg)
        lowlevel = bundle.server._lowlevel_server

        async def approve_cb(ctx: Any, params: Any) -> ElicitResult:
            return ElicitResult(
                action="accept",
                content={"confirm": True, "reviewer_name": "omb-director", "reviewer_note": "FY26 supplemental"},
            )

        async with create_client_server_memory_streams() as (c_streams, s_streams):
            c_read, c_write = c_streams
            s_read, s_write = s_streams
            async with anyio.create_task_group() as tg:
                tg.start_soon(lowlevel.run, s_read, s_write, lowlevel.create_initialization_options())
                async with ClientSession(c_read, c_write, elicitation_callback=approve_cb) as sess:
                    await sess.initialize()

                    resources = (await sess.list_resources()).resources
                    uris = {str(r.uri) for r in resources}
                    assert "finance://schema" in uris
                    assert "finance://policy" in uris

                    policy_res = await sess.read_resource("finance://policy")
                    policy_json = json.loads(policy_res.contents[0].text)
                    assert policy_json["write_tools_exposed"] is True

                    prompt_res = await sess.get_prompt("audit_agency_spending", {"agency_code": "DOE"})
                    assert "DOE" in prompt_res.messages[0].content.text

                    adj = await sess.call_tool(
                        "adjust_program_budget",
                        {
                            "program_id": "PRG-DOE-2026-02",
                            "delta_usd": 100_000_000.0,
                            "reason": "Congressional supplemental appropriation for exascale cluster",
                        },
                    )
                    adj_json = json.loads(adj.content[0].text)
                    assert adj_json["status"] == "OK"
                    assert adj_json["data"]["new_allocated_usd"] == 3_300_000_000.0
                    assert adj_json["data"]["new_remaining_usd"] == 850_000_000.0

                    audit_res = await sess.call_tool("get_audit_log", {"limit": 5})
                    audit_json = json.loads(audit_res.content[0].text)
                    assert audit_json["status"] == "OK"
                    assert len(audit_json["data"]) >= 1
                    tg.cancel_scope.cancel()

    anyio.run(_run)
