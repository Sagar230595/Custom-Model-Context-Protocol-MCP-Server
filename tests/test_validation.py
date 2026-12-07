"""Unit tests for strict Pydantic v2 validation and SQL read-only safety checks."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from mcp_gov_finance.models import (
    AdjustProgramBudgetInput,
    GetContractDetailsInput,
    RecordContractAwardInput,
    RunReadOnlySQLInput,
    SearchContractsInput,
)


def test_extra_fields_forbidden() -> None:
    with pytest.raises(ValidationError):
        GetContractDetailsInput.model_validate(
            {"contract_id": "CTR-2025-0001", "unexpected": "inject"}
        )


def test_contract_id_pattern_enforced() -> None:
    valid = GetContractDetailsInput.model_validate({"contract_id": "CTR-2025-0001"})
    assert valid.contract_id == "CTR-2025-0001"

    with pytest.raises(ValidationError):
        GetContractDetailsInput.model_validate({"contract_id": "CTR-25-1"})


def test_search_contracts_amount_bounds() -> None:
    with pytest.raises(ValidationError):
        SearchContractsInput.model_validate(
            {"min_amount_usd": 500_000, "max_amount_usd": 100_000}
        )


def test_readonly_sql_allows_select_and_cte() -> None:
    q1 = RunReadOnlySQLInput.model_validate(
        {"sql": "SELECT agency_code, total_enacted_budget_usd FROM agencies;"}
    )
    assert q1.sql == "SELECT agency_code, total_enacted_budget_usd FROM agencies"

    q2 = RunReadOnlySQLInput.model_validate(
        {"sql": "WITH top AS (SELECT * FROM agencies) SELECT * FROM top"}
    )
    assert q2.sql.startswith("WITH top")


@pytest.mark.parametrize(
    "bad_sql",
    [
        "DELETE FROM agencies",
        "INSERT INTO agencies VALUES ('X','X','X','x@x.gov',1)",
        "UPDATE procurement_contracts SET status='ACTIVE'",
        "DROP TABLE agencies",
        "PRAGMA writable_schema = ON",
        "SELECT * FROM agencies; DROP TABLE agencies",
        "SELECT * FROM agencies -- comment injection",
        "SELECT * FROM agencies /* block comment */",
        "ATTACH DATABASE '/tmp/evil.db' AS evil",
    ],
)
def test_readonly_sql_blocks_mutations_and_injections(bad_sql: str) -> None:
    with pytest.raises(ValidationError):
        RunReadOnlySQLInput.model_validate({"sql": bad_sql})


def test_write_input_constraints() -> None:
    with pytest.raises(ValidationError):
        AdjustProgramBudgetInput.model_validate(
            {"program_id": "PRG-NASA-2025-01", "delta_usd": 0, "reason": "Zero delta not allowed"}
        )

    with pytest.raises(ValidationError):
        RecordContractAwardInput.model_validate(
            {
                "contract_id": "CTR-2026-9999",
                "program_id": "PRG-NASA-2026-02",
                "vendor_name": "Test Corp",
                "vendor_uei": "BAD-UEI",
                "award_amount_usd": 1000.0,
                "award_date": "2026-07-01",
                "description": "Valid scope description here",
                "justification": "Valid audit justification here",
            }
        )
