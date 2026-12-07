# Custom Model Context Protocol (MCP) Server — Federal Finance & Procurement

A security-first **Model Context Protocol (MCP)** server built with the official **Python MCP SDK (`mcp` v2.3+)**, **Pydantic v2**, and **SQLite** that enables AI assistants to safely query and interact with live structured financial and government procurement data.

## Key Differentiators

- **Read-Only by Default (`MCP_ACCESS_MODE=read_only`)**: Write tools are excluded from the MCP tool registry unless explicitly enabled with `--mode read-write`.
- **Defense-in-Depth SQLite Isolation**: Read queries execute against SQLite opened in OS-level read-only URI mode (`?mode=ro`) with `PRAGMA query_only = ON`, plus strict Pydantic AST/keyword guards blocking DML/DDL, SQL comments, and multi-statement queries.
- **Strict Pydantic v2 Input Validation**: `ConfigDict(extra="forbid")`, regex ID validation (`CTR-YYYY-NNNN`, `PRG-AGENCY-YYYY-NN`, `UEI-...`), numeric bounds, and JSON-safe structured error envelopes.
- **Dual-Path Explicit Human Confirmation for Every Write**:
  1. **MCP Native Elicitation (`ctx.elicit`)**: Interactive confirmation form in clients supporting MCP elicitation, displaying the exact SQL/balance diff before committing.
  2. **Out-of-Band HMAC-SHA256 Approval Queue (CLI)**: For clients without elicitation support (e.g., Claude Desktop / Cursor), write requests generate a time-limited `APR-XXXXXXXX` token bound via HMAC-SHA256 to the exact tool name and parameters. A human operator must approve it via the CLI before the AI can retry and commit.
- **Immutable Audit Logging**: Every tool invocation (allowed, validation-failed, denied, pending, approved, declined) is recorded to both `logs/audit.jsonl` and `data/audit.db`.

## Project Structure

```text
├── pyproject.toml
├── .env.example
├── src/mcp_gov_finance/
│   ├── config.py        # ServerConfig, AccessMode, ConfirmMode
│   ├── database.py      # SQLite RO/RW manager + Federal Finance dataset seeder
│   ├── models.py        # Strict Pydantic v2 input/output schemas & SQL validator
│   ├── audit.py         # Dual JSONL + SQLite audit logger & HMAC approval queue
│   ├── security.py      # Granular permissioning & human confirmation gate
│   ├── server.py        # MCPServer tools, resources (finance://), and prompts
│   └── cli.py           # Operator CLI (init-db, serve, pending, approve, deny, audit, demo)
├── tests/               # 22 unit + end-to-end MCP Client/Server tests
├── scripts/
│   └── generate_guide_pdf.py
└── docs/
    └── MCP_Server_Architecture_and_User_Guide.pdf
```

## Quick Start

1. **Install dependencies & package (editable)**:
   ```powershell
   python -m pip install -e ".[dev]"
   ```
   *(If `pyproject.toml` dependencies are already satisfied in your environment: `python -m pip install -e . --no-build-isolation --no-deps`)*

2. **Initialize & seed the database**:
   ```powershell
   python -m mcp_gov_finance.cli init-db
   ```

3. **Run the interactive end-to-end security demo**:
   ```powershell
   python -m mcp_gov_finance.cli demo
   ```

4. **Start the MCP server (Read-Only default)**:
   ```powershell
   python -m mcp_gov_finance.cli serve --mode read-only --transport stdio
   ```

5. **Start with gated write tools enabled**:
   ```powershell
   python -m mcp_gov_finance.cli serve --mode read-write --confirm-mode auto --transport stdio
   ```

6. **Approve or deny an out-of-band pending write request**:
   ```powershell
   python -m mcp_gov_finance.cli pending
   python -m mcp_gov_finance.cli approve APR-1A2B3C4D --reviewer "sagar@agency.gov" --note "Verified"
   ```

7. **Inspect immutable audit logs**:
   ```powershell
   python -m mcp_gov_finance.cli audit --limit 20
   ```

## Connecting to Claude Desktop / Cursor / MCP Clients

Add this to your `claude_desktop_config.json` or MCP client configuration:

```json
{
  "mcpServers": {
    "gov-finance-mcp": {
      "command": "python",
      "args": ["-m", "mcp_gov_finance.cli", "serve", "--mode", "read-only", "--transport", "stdio"],
      "cwd": "C:/Users/spadh/OneDrive/Sagar Projects/Custom-Model-Context-Protocol-MCP-Server"
    }
  }
}
```

## Running Tests

```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
python -m pytest -v -p no:cacheprovider
```
