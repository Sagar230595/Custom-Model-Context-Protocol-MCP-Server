"""Generate a clean, publication-grade PDF guide explaining the MCP server architecture and usage."""

from __future__ import annotations

from pathlib import Path

from fpdf import FPDF


class GuidePDF(FPDF):
    """Custom styled PDF report with header, footer, callouts, tables, and code blocks."""

    def header(self) -> None:
        if self.page_no() == 1:
            return
        self.set_font("Helvetica", "B", 8.5)
        self.set_text_color(95, 108, 128)
        self.cell(0, 8, "Custom Model Context Protocol (MCP) Server - Architecture & Usage Guide", align="L")
        self.ln(4)
        self.set_draw_color(210, 218, 228)
        self.line(15, 15, 195, 15)
        self.ln(5)

    def footer(self) -> None:
        self.set_y(-14)
        self.set_font("Helvetica", "", 8.5)
        self.set_text_color(120, 130, 145)
        self.cell(0, 8, f"Page {self.page_no()} of {{nb}}", align="C")

    def section_title(self, number: str, title: str) -> None:
        self.ln(3)
        self.set_font("Helvetica", "B", 13.5)
        self.set_text_color(20, 52, 92)
        self.cell(0, 8, f"{number}. {title}", new_x="LMARGIN", new_y="NEXT")
        self.set_draw_color(37, 99, 235)
        self.set_line_width(0.5)
        y = self.get_y()
        self.line(15, y, 65, y)
        self.set_line_width(0.2)
        self.ln(3)

    def sub_title(self, title: str) -> None:
        self.ln(1.5)
        self.set_font("Helvetica", "B", 11)
        self.set_text_color(30, 41, 59)
        self.cell(0, 6.5, title, new_x="LMARGIN", new_y="NEXT")
        self.ln(1)

    def body_text(self, text: str) -> None:
        self.set_x(self.l_margin)
        self.set_font("Helvetica", "", 10)
        self.set_text_color(45, 55, 72)
        self.multi_cell(0, 5.4, text, new_x="LMARGIN", new_y="NEXT")
        self.ln(2)

    def bullet(self, lead: str, text: str) -> None:
        self.set_x(self.l_margin)
        self.set_font("Helvetica", "B", 10)
        self.set_text_color(30, 41, 59)
        self.write(5.4, f"- {lead}: ")
        self.set_font("Helvetica", "", 10)
        self.set_text_color(45, 55, 72)
        self.write(5.4, text)
        self.ln(6.8)

    def code_block(self, code: str) -> None:
        self.set_x(self.l_margin)
        self.set_fill_color(243, 246, 250)
        self.set_draw_color(210, 218, 228)
        self.set_font("Courier", "", 8.5)
        self.set_text_color(25, 35, 52)
        self.multi_cell(0, 4.6, code.strip(), border=1, fill=True, new_x="LMARGIN", new_y="NEXT")
        self.ln(3)

    def callout(self, title: str, text: str) -> None:
        self.set_x(self.l_margin)
        self.set_fill_color(239, 246, 255)
        self.set_draw_color(59, 130, 246)
        self.set_font("Helvetica", "B", 10)
        self.set_text_color(30, 64, 175)
        self.multi_cell(0, 6, f"  {title}", border="LTR", fill=True, new_x="LMARGIN", new_y="NEXT")
        self.set_x(self.l_margin)
        self.set_font("Helvetica", "", 9.5)
        self.set_text_color(30, 41, 59)
        self.multi_cell(0, 5.2, f"  {text}", border="LBR", fill=True, new_x="LMARGIN", new_y="NEXT")
        self.ln(3)

    def add_table(self, headers: list[str], rows: list[list[str]], col_widths: list[int]) -> None:
        if self.get_y() + 28 > 272:
            self.add_page()
        self.set_fill_color(20, 52, 92)
        self.set_text_color(255, 255, 255)
        self.set_font("Helvetica", "B", 9)
        for header, w in zip(headers, col_widths):
            self.cell(w, 7, f" {header}", border=1, fill=True)
        self.ln()

        self.set_font("Helvetica", "", 8.5)
        self.set_text_color(35, 45, 60)
        for idx, row in enumerate(rows):
            if idx % 2 == 0:
                self.set_fill_color(248, 250, 252)
            else:
                self.set_fill_color(255, 255, 255)

            # Calculate required row height based on wrapped lines
            line_counts = []
            for cell_text, w in zip(row, col_widths):
                lines = self.multi_cell(w - 2, 4.6, cell_text, dry_run=True, output="LINES")
                line_counts.append(max(1, len(lines)))
            row_h = max(line_counts) * 4.8 + 2.5

            if self.get_y() + row_h > 272:
                self.add_page()

            x0 = self.get_x()
            y0 = self.get_y()
            cur_x = x0
            for cell_text, w in zip(row, col_widths):
                self.rect(cur_x, y0, w, row_h, style="DF")
                self.set_xy(cur_x + 1.2, y0 + 1.2)
                self.multi_cell(w - 2.4, 4.6, cell_text)
                cur_x += w
            self.set_xy(x0, y0 + row_h)
        self.ln(3)


def build_pdf(output_path: Path) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    pdf = GuidePDF()
    pdf.alias_nb_pages()
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.set_margins(15, 16, 15)

    # ------------------------------------------------------------------
    # Cover / Title Banner
    # ------------------------------------------------------------------
    pdf.add_page()
    pdf.set_fill_color(18, 45, 82)
    pdf.rect(15, 16, 180, 40, style="F")
    pdf.set_xy(22, 23)
    pdf.set_font("Helvetica", "B", 18)
    pdf.set_text_color(255, 255, 255)
    pdf.cell(0, 9, "Custom Model Context Protocol (MCP) Server", new_x="LMARGIN", new_y="NEXT")
    pdf.set_x(22)
    pdf.set_font("Helvetica", "", 11)
    pdf.set_text_color(203, 213, 225)
    pdf.cell(0, 7, "Federal Financial & Procurement Data Gateway | Implementation & User Guide", new_x="LMARGIN", new_y="NEXT")
    pdf.set_x(22)
    pdf.set_font("Helvetica", "I", 9.5)
    pdf.set_text_color(147, 197, 253)
    pdf.cell(0, 6, "Stack: Python MCP SDK (v2.3) | Pydantic v2 | SQLite (RO/RW) | HMAC Human-in-the-Loop", new_x="LMARGIN", new_y="NEXT")

    pdf.set_y(63)
    pdf.callout(
        "Executive Summary",
        "This project solves a core enterprise AI integration challenge: connecting AI assistants to live proprietary "
        "databases without brittle one-off scripts or unsafe database permissions. The server implements strict Pydantic v2 "
        "validation, read-only default tool exposure, OS-enforced read-only SQLite connections, immutable dual-sink audit "
        "logging, and mandatory explicit human confirmation before any write mutation can commit."
    )

    # ------------------------------------------------------------------
    # Section 1: Problem & Architecture
    # ------------------------------------------------------------------
    pdf.section_title("1", "Problem Statement & System Architecture")
    pdf.body_text(
        "Organizations increasingly want LLM assistants (such as Claude Desktop, Cursor, or internal copilots) to inspect "
        "operational databases, generate fiscal reports, and occasionally propose record updates. Exposing raw database "
        "credentials or ad-hoc API wrappers creates severe risks: prompt-injected SQL mutations, malformed inputs, "
        "untracked AI actions, and accidental data loss."
    )
    pdf.body_text(
        "Using the standardized Model Context Protocol (MCP), this server decouples AI clients from database internals "
        "while enforcing four security boundaries across six Python modules inside src/mcp_gov_finance/:"
    )

    pdf.add_table(
        ["Module", "Responsibility", "Key Security Control"],
        [
            ["config.py", "Runtime configuration & paths", "Defaults MCP_ACCESS_MODE to read_only; validates TTL & secrets."],
            ["database.py", "SQLite lifecycle & seed dataset", "Opens read queries via ?mode=ro + PRAGMA query_only=ON; ACID writes."],
            ["models.py", "Pydantic v2 input/output schemas", "ConfigDict(extra='forbid'), regex IDs, SQL SELECT/CTE whitelist."],
            ["audit.py", "Dual audit log & approval store", "Appends JSONL + SQLite logs; binds OOB tokens with HMAC-SHA256."],
            ["security.py", "Permission & confirmation gate", "Enforces read_write mode + MCP Elicitation or CLI approval token."],
            ["server.py / cli.py", "MCP tools, resources & CLI", "Exposes 6 read tools by default; 3 gated write tools in read_write."],
        ],
        [34, 62, 84],
    )

    # ------------------------------------------------------------------
    # Section 2: Dataset & Schema
    # ------------------------------------------------------------------
    pdf.section_title("2", "Structured Dataset: Federal Finance & Procurement")
    pdf.body_text(
        "The live SQLite database (data/federal_finance.db) is deterministically seeded with realistic US federal fiscal "
        "year data (FY2025-FY2026) across 6 agencies (NASA, DOE, NSF, HHS, DOT, EPA), 10 budget programs, "
        "12 procurement contracts, and 12 Treasury disbursements:"
    )
    pdf.bullet("agencies", "Stores agency_code (PK), agency_name, department, inspector_general_email, and total_enacted_budget_usd.")
    pdf.bullet("budget_programs", "Tracks fiscal_year, program_name, category, allocated_usd, obligated_usd, and remaining_usd.")
    pdf.bullet("procurement_contracts", "Tracks contract_id (CTR-YYYY-NNNN), vendor_name, vendor_uei, award_amount_usd, and status (ACTIVE, COMPLETED, SUSPENDED, UNDER_REVIEW, CANCELLED).")
    pdf.bullet("disbursements", "Tracks Treasury account symbols (TAS), payment dates, amounts, and SETTLED/PENDING/HELD statuses.")

    # ------------------------------------------------------------------
    # Section 3: Granular Permissioning & Security Controls
    # ------------------------------------------------------------------
    pdf.section_title("3", "Granular Permissioning & Security Design")

    pdf.sub_title("3.1 Read-Only by Default")
    pdf.body_text(
        "When launched with default settings (or --mode read-only), write tools are NOT registered on the MCPServer "
        "instance at all. An AI client inspecting tools/list sees only the 6 read-only tools (each annotated with "
        "readOnlyHint=True). Furthermore, every read query opens SQLite using the OS-level read-only URI (?mode=ro) "
        "combined with PRAGMA query_only = ON, making database mutations physically impossible at the engine layer."
    )

    pdf.sub_title("3.2 Strict Pydantic v2 Validation & SQL Guard")
    pdf.body_text(
        "Every tool validates incoming arguments through a StrictBaseModel subclass configured with extra='forbid'. "
        "Identifiers are constrained with regex patterns (e.g., ^CTR-\\d{4}-\\d{4}$), numeric bounds prevent negative or "
        "inverted ranges, and run_readonly_sql validates queries before execution: rejecting multi-statements (;), "
        "SQL comments (--, /* */), and any DML/DDL/pragma keywords (INSERT, UPDATE, DELETE, DROP, ATTACH, PRAGMA)."
    )

    pdf.sub_title("3.3 Explicit Human Confirmation (Two-Layer Anti-Self-Approval)")
    pdf.body_text(
        "Even when an administrator starts the server in --mode read-write, no write tool can mutate the database on its "
        "own. The AI cannot pass a self-generated boolean to bypass confirmation. Instead, enforce_write_gate() requires:"
    )
    pdf.bullet("Layer A - MCP Native Elicitation", "When the client advertises MCP elicitation capability, the server sends ctx.elicit() displaying the exact SQL/balance diff and waits for the human reviewer to submit confirm=True + reviewer_name. Declining or cancelling aborts the write and logs HUMAN_DENIED.")
    pdf.bullet("Layer B - Out-of-Band HMAC CLI Approval", "For clients without elicitation (such as Claude Desktop or Cursor), the server creates a time-limited pending request (APR-XXXXXXXX) in data/audit.db bound via HMAC-SHA256 to the exact tool name and parameter payload. A human operator must inspect the diff and run 'cli approve APR-XXXXXXXX --reviewer ...' before the AI can retry with that approval_id. Parameter tampering or token replay is automatically rejected.")

    pdf.sub_title("3.4 Immutable Dual-Sink Audit Logging")
    pdf.body_text(
        "Every single tool invocation (including validation errors, SQL blocks, permission denials, pending requests, "
        "human approvals/declines, and successful queries) writes an immutable record containing UTC timestamp, "
        "request_id, tool_name, access_tier, permission_mode, sanitized params, validation_status, "
        "confirmation_status, outcome, and execution latency (ms) to both logs/audit.jsonl and data/audit.db."
    )

    # ------------------------------------------------------------------
    # Section 4: Complete Tool, Resource & Prompt Reference
    # ------------------------------------------------------------------
    if pdf.get_y() > 230:
        pdf.add_page()
    pdf.section_title("4", "MCP Surface Reference (Tools, Resources & Prompts)")
    pdf.add_table(
        ["Name", "Tier / Mode", "Purpose"],
        [
            ["list_agencies_budget_summary", "READ (Default)", "Aggregates enacted budgets, program obligations, remaining balances, and contract counts."],
            ["search_contracts", "READ (Default)", "Filters procurement contracts by agency, vendor substring, status, amount bounds, and FY."],
            ["get_contract_details", "READ (Default)", "Fetches contract metadata, parent program funds, agency OIG email, and disbursements."],
            ["run_readonly_sql", "READ (Default)", "Executes guarded single SELECT/CTE queries on RO SQLite connection (max 100 rows)."],
            ["export_financial_report", "READ (Default)", "Generates spreadsheet-ready CSV or JSON financial reports by agency and fiscal year."],
            ["get_audit_log", "SYSTEM (Default)", "Queries recent audit log entries filtered by tool_name or outcome."],
            ["record_contract_award", "WRITE (read_write)", "Inserts a contract & atomically obligates program funds after human confirmation."],
            ["update_contract_status", "WRITE (read_write)", "Transitions contract lifecycle status after human confirmation."],
            ["adjust_program_budget", "WRITE (read_write)", "Increases or rescinds program funds (guarding against negative remaining balances)."],
            ["finance://schema & finance://policy", "MCP Resources", "Exposes live SQLite DDL schema and active security/permission policy JSON."],
            ["audit_agency_spending", "MCP Prompt", "Guided compliance review prompt inspecting flagged contracts & held disbursements."],
        ],
        [54, 34, 92],
    )

    # ------------------------------------------------------------------
    # Section 5: Step-by-Step Usage Guide
    # ------------------------------------------------------------------
    pdf.section_title("5", "How to Use This MCP Server (Step-by-Step)")

    pdf.sub_title("Step 1: Install & Seed the Database")
    pdf.code_block(
        'python -m pip install -e ".[dev]"\n'
        "python -m mcp_gov_finance.cli init-db"
    )

    pdf.sub_title("Step 2: Run the Live Security Demonstration")
    pdf.body_text("Verify read-only mode, SQL injection blocking, human elicitation decline, and audit logging in one command:")
    pdf.code_block("python -m mcp_gov_finance.cli demo")

    pdf.sub_title("Step 3: Connect to an AI Client (Claude Desktop / Cursor / IDE)")
    pdf.body_text("Add the server to your client's MCP configuration file (defaults safely to read-only):")
    pdf.code_block(
        '{\n'
        '  "mcpServers": {\n'
        '    "gov-finance-mcp": {\n'
        '      "command": "python",\n'
        '      "args": ["-m", "mcp_gov_finance.cli", "serve", "--mode", "read-only", "--transport", "stdio"],\n'
        '      "cwd": "C:/Users/spadh/OneDrive/Sagar Projects/Custom-Model-Context-Protocol-MCP-Server"\n'
        '    }\n'
        '  }\n'
        '}'
    )

    pdf.sub_title("Step 4: Enabling & Approving Write Operations")
    pdf.body_text(
        "To allow gated mutations, launch with --mode read-write. When a non-elicitation client calls a write tool, "
        "it receives an approval ID (e.g., APR-4F8C12AB). The human operator reviews and approves it in a terminal:"
    )
    pdf.code_block(
        "python -m mcp_gov_finance.cli serve --mode read-write --confirm-mode auto\n"
        "python -m mcp_gov_finance.cli pending\n"
        'python -m mcp_gov_finance.cli approve APR-4F8C12AB --reviewer "sagar@agency.gov" --note "Verified"\n'
        "python -m mcp_gov_finance.cli audit --limit 20"
    )

    pdf.sub_title("Step 5: Running Automated Verification Tests")
    pdf.body_text(
        "The project includes 22 automated unit and end-to-end MCP protocol tests covering Pydantic validation, "
        "SQL injection rejection, OS-level read-only enforcement, HMAC parameter tamper detection, interactive "
        "MCP elicitation, and out-of-band CLI approval:"
    )
    pdf.code_block(
        '$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"\n'
        "python -m pytest -v -p no:cacheprovider"
    )

    pdf.callout(
        "Verification Status",
        "All 22 automated tests in tests/ (test_validation.py, test_permissions_audit.py, test_mcp_e2e.py) passed "
        "with zero failures, and the live MCP client-server demo verified end-to-end tool exposure, SQL guardrails, "
        "elicitation rejection, and dual-sink audit persistence."
    )

    pdf.output(str(output_path))
    return output_path


if __name__ == "__main__":
    dest = Path(__file__).resolve().parents[1] / "docs" / "MCP_Server_Architecture_and_User_Guide.pdf"
    generated = build_pdf(dest)
    print(f"Generated PDF guide: {generated} ({generated.stat().st_size} bytes)")
