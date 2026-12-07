"""SQLite database layer and deterministic public-style federal finance dataset seeder."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS agencies (
    agency_code TEXT PRIMARY KEY,
    agency_name TEXT NOT NULL,
    department TEXT NOT NULL,
    inspector_general_email TEXT NOT NULL,
    total_enacted_budget_usd REAL NOT NULL CHECK (total_enacted_budget_usd >= 0)
);

CREATE TABLE IF NOT EXISTS budget_programs (
    program_id TEXT PRIMARY KEY,
    agency_code TEXT NOT NULL,
    fiscal_year INTEGER NOT NULL CHECK (fiscal_year BETWEEN 2020 AND 2030),
    program_name TEXT NOT NULL,
    category TEXT NOT NULL,
    allocated_usd REAL NOT NULL CHECK (allocated_usd >= 0),
    obligated_usd REAL NOT NULL CHECK (obligated_usd >= 0),
    remaining_usd REAL NOT NULL CHECK (remaining_usd >= 0),
    FOREIGN KEY (agency_code) REFERENCES agencies(agency_code)
);

CREATE TABLE IF NOT EXISTS procurement_contracts (
    contract_id TEXT PRIMARY KEY,
    program_id TEXT NOT NULL,
    agency_code TEXT NOT NULL,
    vendor_name TEXT NOT NULL,
    vendor_uei TEXT NOT NULL,
    award_amount_usd REAL NOT NULL CHECK (award_amount_usd > 0),
    status TEXT NOT NULL CHECK (status IN ('ACTIVE', 'COMPLETED', 'SUSPENDED', 'UNDER_REVIEW', 'CANCELLED')),
    award_date TEXT NOT NULL,
    fiscal_year INTEGER NOT NULL CHECK (fiscal_year BETWEEN 2020 AND 2030),
    description TEXT NOT NULL,
    FOREIGN KEY (program_id) REFERENCES budget_programs(program_id),
    FOREIGN KEY (agency_code) REFERENCES agencies(agency_code)
);

CREATE TABLE IF NOT EXISTS disbursements (
    disbursement_id TEXT PRIMARY KEY,
    contract_id TEXT NOT NULL,
    payment_date TEXT NOT NULL,
    amount_usd REAL NOT NULL CHECK (amount_usd > 0),
    treasury_account_symbol TEXT NOT NULL,
    payment_status TEXT NOT NULL CHECK (payment_status IN ('SETTLED', 'PENDING', 'HELD')),
    FOREIGN KEY (contract_id) REFERENCES procurement_contracts(contract_id)
);

CREATE INDEX IF NOT EXISTS idx_programs_agency_fy ON budget_programs(agency_code, fiscal_year);
CREATE INDEX IF NOT EXISTS idx_contracts_agency_status ON procurement_contracts(agency_code, status);
CREATE INDEX IF NOT EXISTS idx_contracts_vendor ON procurement_contracts(vendor_name);
CREATE INDEX IF NOT EXISTS idx_disbursements_contract ON disbursements(contract_id);
"""

SEED_AGENCIES = [
    ("NASA", "National Aeronautics and Space Administration", "Independent Agency", "oig@nasa.gov", 25_400_000_000.00),
    ("DOE", "Department of Energy", "Cabinet Department", "oig@energy.gov", 50_200_000_000.00),
    ("NSF", "National Science Foundation", "Independent Agency", "oig@nsf.gov", 9_900_000_000.00),
    ("HHS", "Department of Health and Human Services", "Cabinet Department", "oig@hhs.gov", 130_800_000_000.00),
    ("DOT", "Department of Transportation", "Cabinet Department", "oig@dot.gov", 106_500_000_000.00),
    ("EPA", "Environmental Protection Agency", "Independent Agency", "oig@epa.gov", 10_100_000_000.00),
]

SEED_PROGRAMS = [
    ("PRG-NASA-2025-01", "NASA", 2025, "Artemis Lunar Exploration Systems", "Space Exploration", 7_600_000_000.00, 6_150_000_000.00, 1_450_000_000.00),
    ("PRG-NASA-2026-02", "NASA", 2026, "Earth Science Satellite Observations", "Climate & Earth Science", 2_450_000_000.00, 1_620_000_000.00, 830_000_000.00),
    ("PRG-DOE-2025-01", "DOE", 2025, "Grid Modernization & Clean Energy Storage", "Energy Infrastructure", 6_800_000_000.00, 5_100_000_000.00, 1_700_000_000.00),
    ("PRG-DOE-2026-02", "DOE", 2026, "Exascale National Lab Computing", "Scientific Computing", 3_200_000_000.00, 2_450_000_000.00, 750_000_000.00),
    ("PRG-NSF-2025-01", "NSF", 2025, "National AI Research Institutes", "AI & Computing R&D", 1_150_000_000.00, 940_000_000.00, 210_000_000.00),
    ("PRG-NSF-2026-02", "NSF", 2026, "STEM Workforce & Regional Innovation", "Education & Grants", 1_400_000_000.00, 880_000_000.00, 520_000_000.00),
    ("PRG-HHS-2025-01", "HHS", 2025, "Biomedical Genomic Data Infrastructure", "Public Health R&D", 4_900_000_000.00, 4_120_000_000.00, 780_000_000.00),
    ("PRG-HHS-2026-02", "HHS", 2026, "Rural Hospital Cybersecurity Resilience", "Healthcare IT", 1_850_000_000.00, 1_050_000_000.00, 800_000_000.00),
    ("PRG-DOT-2025-01", "DOT", 2025, "Interstate Rail Safety & Electrification", "Transit Infrastructure", 9_400_000_000.00, 7_300_000_000.00, 2_100_000_000.00),
    ("PRG-EPA-2026-01", "EPA", 2026, "Municipal Clean Water Telemetry Grants", "Environmental Protection", 3_600_000_000.00, 2_250_000_000.00, 1_350_000_000.00),
]

SEED_CONTRACTS = [
    ("CTR-2025-0001", "PRG-NASA-2025-01", "NASA", "Orbital Dynamics Corp", "UEI-ORB99120A", 425_000_000.00, "ACTIVE", "2025-02-14", 2025, "Deep-space cryogenic propulsion stage integration"),
    ("CTR-2025-0002", "PRG-NASA-2025-01", "NASA", "Aether Avionics LLC", "UEI-AET44810B", 185_500_000.00, "COMPLETED", "2025-01-20", 2025, "Fault-tolerant flight guidance software suite"),
    ("CTR-2026-0003", "PRG-NASA-2026-02", "NASA", "SpectraSense Earth Inc", "UEI-SPC31092C", 112_000_000.00, "ACTIVE", "2026-03-05", 2026, "Hyperspectral methane monitoring radiometer payload"),
    ("CTR-2025-0004", "PRG-DOE-2025-01", "DOE", "VoltGrid Systems Inc", "UEI-VLT77231D", 310_000_000.00, "ACTIVE", "2025-04-11", 2025, "High-voltage solid-state substation transformer deployment"),
    ("CTR-2026-0005", "PRG-DOE-2026-02", "DOE", "Crayons Compute Labs", "UEI-CRY88214E", 240_000_000.00, "UNDER_REVIEW", "2026-01-18", 2026, "Liquid-cooled interconnect fabric for Aurora-Next cluster"),
    ("CTR-2025-0006", "PRG-NSF-2025-01", "NSF", "CivicAI Research Consortium", "UEI-CIV55019F", 48_000_000.00, "ACTIVE", "2025-06-02", 2025, "Open scientific foundation model safety benchmarks"),
    ("CTR-2026-0007", "PRG-NSF-2026-02", "NSF", "Heartland STEM Alliance", "UEI-HRT66402G", 29_500_000.00, "ACTIVE", "2026-02-22", 2026, "Community college semiconductor technician training"),
    ("CTR-2025-0008", "PRG-HHS-2025-01", "HHS", "BioVault Cloud Services", "UEI-BIO12098H", 164_000_000.00, "ACTIVE", "2025-05-09", 2025, "HIPAA-compliant federated genomics repository"),
    ("CTR-2026-0009", "PRG-HHS-2026-02", "HHS", "MedShield ZeroTrust LLC", "UEI-MED90311J", 74_200_000.00, "SUSPENDED", "2026-04-01", 2026, "Endpoint isolation rollout for critical-access hospitals"),
    ("CTR-2025-0010", "PRG-DOT-2025-01", "DOT", "Keystone Rail Engineering", "UEI-KEY33451K", 520_000_000.00, "ACTIVE", "2025-03-17", 2025, "Positive train control and overhead catenary upgrades"),
    ("CTR-2026-0011", "PRG-EPA-2026-01", "EPA", "AquaMetrics Telemetry", "UEI-AQU21904L", 63_800_000.00, "ACTIVE", "2026-05-12", 2026, "Automated PFAS & lead sensor arrays for municipal water"),
    ("CTR-2026-0012", "PRG-DOE-2025-01", "DOE", "SunPeak Battery Storage", "UEI-SUN44120M", 198_000_000.00, "COMPLETED", "2025-08-29", 2025, "Grid-scale iron-air 100-hour utility storage pilot"),
]

SEED_DISBURSEMENTS = [
    ("DISB-2025-1001", "CTR-2025-0001", "2025-03-15", 120_000_000.00, "080-0110-2025", "SETTLED"),
    ("DISB-2025-1002", "CTR-2025-0001", "2025-09-20", 95_000_000.00, "080-0110-2025", "SETTLED"),
    ("DISB-2025-1003", "CTR-2025-0002", "2025-07-01", 185_500_000.00, "080-0110-2025", "SETTLED"),
    ("DISB-2026-1004", "CTR-2026-0003", "2026-04-10", 42_000_000.00, "080-0112-2026", "PENDING"),
    ("DISB-2025-1005", "CTR-2025-0004", "2025-06-18", 145_000_000.00, "089-0228-2025", "SETTLED"),
    ("DISB-2026-1006", "CTR-2026-0005", "2026-02-28", 60_000_000.00, "089-0322-2026", "HELD"),
    ("DISB-2025-1007", "CTR-2025-0006", "2025-08-14", 24_000_000.00, "049-0100-2025", "SETTLED"),
    ("DISB-2025-1008", "CTR-2025-0008", "2025-07-30", 82_000_000.00, "075-0843-2025", "SETTLED"),
    ("DISB-2026-1009", "CTR-2026-0009", "2026-05-03", 18_500_000.00, "075-0512-2026", "HELD"),
    ("DISB-2025-1010", "CTR-2025-0010", "2025-05-25", 210_000_000.00, "069-0719-2025", "SETTLED"),
    ("DISB-2026-1011", "CTR-2026-0011", "2026-06-19", 21_500_000.00, "068-0108-2026", "PENDING"),
    ("DISB-2025-1012", "CTR-2026-0012", "2025-11-10", 198_000_000.00, "089-0228-2025", "SETTLED"),
]


class FinanceDatabase:
    """Manages SQLite connections with strict read-only vs transactional write isolation."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path.resolve()

    def initialize(self, *, force_reseed: bool = False) -> bool:
        """Create tables and seed initial federal finance data if empty or forced."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as conn:
            conn.executescript(SCHEMA_SQL)
            count = conn.execute("SELECT COUNT(*) FROM agencies").fetchone()[0]
            if count > 0 and not force_reseed:
                return False

            if force_reseed:
                conn.execute("DELETE FROM disbursements")
                conn.execute("DELETE FROM procurement_contracts")
                conn.execute("DELETE FROM budget_programs")
                conn.execute("DELETE FROM agencies")

            conn.executemany(
                "INSERT INTO agencies VALUES (?, ?, ?, ?, ?)",
                SEED_AGENCIES,
            )
            conn.executemany(
                "INSERT INTO budget_programs VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                SEED_PROGRAMS,
            )
            conn.executemany(
                "INSERT INTO procurement_contracts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                SEED_CONTRACTS,
            )
            conn.executemany(
                "INSERT INTO disbursements VALUES (?, ?, ?, ?, ?, ?)",
                SEED_DISBURSEMENTS,
            )
            conn.commit()
            return True

    @contextmanager
    def read_only_connection(self) -> Iterator[sqlite3.Connection]:
        """Open SQLite in OS-enforced read-only URI mode with PRAGMA query_only = ON."""
        if not self.db_path.exists():
            raise FileNotFoundError(
                f"Database does not exist at {self.db_path}. Run initialization first."
            )
        uri = f"{self.db_path.as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA query_only = ON;")
            yield conn
        finally:
            conn.close()

    @contextmanager
    def write_transaction(self) -> Iterator[sqlite3.Connection]:
        """Open an explicit ACID write transaction with foreign keys enabled."""
        conn = sqlite3.connect(self.db_path, timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("BEGIN IMMEDIATE;")
            yield conn
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()
