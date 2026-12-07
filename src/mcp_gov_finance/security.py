"""Granular permissioning and explicit human-in-the-loop confirmation gates."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from mcp.server.mcpserver import (
    AcceptedElicitation,
    Context,
)

from .audit import AuditManager
from .config import AccessMode, ConfirmMode, ServerConfig
from .models import HumanWriteConfirmation


@dataclass(frozen=True)
class ConfirmationDecision:
    """Result of evaluating human confirmation for a write tool invocation."""

    approved: bool
    confirmation_status: str
    outcome: str
    message: str
    pending_approval: dict[str, Any] | None = None


def _client_supports_elicitation(ctx: Context[Any, Any, Any] | None) -> bool:
    """Check whether the connected MCP client advertised form elicitation capability."""
    if ctx is None:
        return False
    try:
        caps = ctx.client_capabilities
        return bool(caps and getattr(caps, "elicitation", None) is not None)
    except Exception:
        return False


async def enforce_write_gate(
    *,
    config: ServerConfig,
    audit: AuditManager,
    ctx: Context[Any, Any, Any] | None,
    tool_name: str,
    params: dict[str, Any],
    diff_preview: str,
    approval_id: str | None = None,
) -> ConfirmationDecision:
    """Enforce read-write mode and require explicit human confirmation before executing any mutation."""
    if config.access_mode != AccessMode.READ_WRITE:
        return ConfirmationDecision(
            approved=False,
            confirmation_status="BLOCKED_BY_POLICY",
            outcome="PERMISSION_DENIED",
            message=(
                f"Write tool '{tool_name}' is disabled in '{config.access_mode.value}' mode. "
                "Restart server with --mode read-write (or MCP_ACCESS_MODE=read_write) to allow gated writes."
            ),
        )

    # Path 1: Out-of-band human approval token provided on retry
    if approval_id:
        valid, reason = audit.verify_and_consume_approval(
            approval_id=approval_id,
            tool_name=tool_name,
            params=params,
        )
        if valid:
            return ConfirmationDecision(
                approved=True,
                confirmation_status="OOB_HUMAN_APPROVED",
                outcome="APPROVED",
                message=reason,
            )
        return ConfirmationDecision(
            approved=False,
            confirmation_status="INVALID_APPROVAL_TOKEN",
            outcome="PERMISSION_DENIED",
            message=reason,
        )

    # Path 2: Interactive MCP Elicitation when supported and allowed
    supports_elicit = _client_supports_elicitation(ctx)
    if config.confirm_mode in (ConfirmMode.AUTO, ConfirmMode.ELICITATION) and supports_elicit and ctx is not None:
        prompt_message = (
            f"HUMAN CONFIRMATION REQUIRED for '{tool_name}'.\n\n"
            f"Proposed change:\n{diff_preview}\n\n"
            "Do you authorize committing this mutation to federal_finance.db?"
        )
        try:
            elicit_result = await ctx.elicit(
                message=prompt_message,
                schema=HumanWriteConfirmation,
            )
            if isinstance(elicit_result, AcceptedElicitation) and elicit_result.data.confirm:
                reviewer = elicit_result.data.reviewer_name
                note = elicit_result.data.reviewer_note
                return ConfirmationDecision(
                    approved=True,
                    confirmation_status=f"ELICITATION_APPROVED:{reviewer}",
                    outcome="APPROVED",
                    message=f"Confirmed interactively by {reviewer}" + (f" ({note})" if note else ""),
                )
            return ConfirmationDecision(
                approved=False,
                confirmation_status="ELICITATION_DECLINED",
                outcome="HUMAN_DENIED",
                message="Human reviewer declined or cancelled the write operation.",
            )
        except Exception as exc:
            if config.confirm_mode == ConfirmMode.ELICITATION:
                return ConfirmationDecision(
                    approved=False,
                    confirmation_status="ELICITATION_FAILED",
                    outcome="ERROR",
                    message=f"MCP elicitation failed: {exc}",
                )

    if config.confirm_mode == ConfirmMode.ELICITATION and not supports_elicit:
        return ConfirmationDecision(
            approved=False,
            confirmation_status="ELICITATION_UNSUPPORTED",
            outcome="PERMISSION_DENIED",
            message=(
                "MCP_CONFIRM_MODE=elicitation requires a client with MCP elicitation capability. "
                "Use MCP_CONFIRM_MODE=auto or oob_token for non-elicitation clients."
            ),
        )

    # Path 3: Out-of-band CLI approval queue (works with every MCP client)
    pending = audit.create_pending_approval(
        tool_name=tool_name,
        params=params,
        diff_preview=diff_preview,
    )
    aid = pending["approval_id"]
    return ConfirmationDecision(
        approved=False,
        confirmation_status=f"AWAITING_OOB_CONFIRMATION:{aid}",
        outcome="CONFIRMATION_REQUIRED",
        message=(
            f"Explicit human confirmation required before '{tool_name}' can execute. "
            f"A pending approval request '{aid}' (expires {pending['expires_at_utc']}) has been queued. "
            f"Ask a human operator to review and run:\n"
            f"  python -m mcp_gov_finance.cli approve {aid} --reviewer \"Your Name\"\n"
            f"Then re-invoke '{tool_name}' with the exact same parameters plus approval_id='{aid}'."
        ),
        pending_approval=pending,
    )
