"""Project-wide constants: paths, SQL folders, schema names, closed value sets and initial load values."""

from enum import IntEnum, StrEnum
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
DATA_INITIAL_DIR = PROJECT_DIR / "data" / "initial"
DATA_DELTA_DIR = PROJECT_DIR / "data" / "delta"
SQL_DIR = PROJECT_DIR / "sql"
SEEDS_DIR = PROJECT_DIR / "seeds"
WAREHOUSE_PATH = PROJECT_DIR / "warehouse" / "heyrcg.duckdb"

META_SQL_DIR = SQL_DIR / "00_meta"
RAW_SQL_DIR = SQL_DIR / "10_raw"
STAGING_SQL_DIR = SQL_DIR / "20_staging"
MART_SQL_DIR = SQL_DIR / "30_mart"
REPORTS_SQL_DIR = SQL_DIR / "50_reports"
CHECKS_SQL_DIR = SQL_DIR / "90_checks"
SCHEMAS_SQL_FILE = META_SQL_DIR / "01_schemas.sql"

ALL_SCHEMAS = ("mart", "stg", "raw", "meta")
DERIVED_SCHEMAS = ("mart", "stg")
DERIVED_META_TABLES = (
    "meta.watermark",
    "meta.dq_issue",
    "meta.report_snapshot",
    "meta.batch_reconciliation",
    "meta.fact_bookings_load_state",
    "meta.fact_pos_load_state",
    "meta.customer_load_state",
)

INITIAL_BATCH_ID = "initial"
INITIAL_WATERMARK_AT = "2024-03-28 00:00:00"
FIRST_VALID_FROM = "1900-01-01 00:00:00"
OPEN_VALID_TO = "9999-12-31 00:00:00"
EXTRACT_DATE = "2024-03-28"

RAW_LINEAGE_COLUMNS = ("batch_id", "source_file", "source_row_no", "loaded_at")

INCREMENTAL_SQL_FILES_BEFORE_MERGE = (
    "40_incremental/01_dim_hotel_upsert.sql",
    "40_incremental/02_customer_scd2.sql",
    "30_mart/05_inferred_members.sql",
)
BOOKINGS_MERGE_SQL_FILE = "40_incremental/04_fact_bookings_merge.sql"
INCREMENTAL_SQL_FILES_AFTER_MERGE = (
    "40_incremental/04b_fact_bookings_load_state.sql",
    "40_incremental/05_fact_pos_merge.sql",
    "40_incremental/06_fact_rekey.sql",
)
WATERMARK_SQL_FILE = "40_incremental/07_watermark_advance.sql"
FACT_SOURCE_SQL_FILES = ("30_mart/06_fact_bookings_source.sql", "30_mart/08_fact_pos_source.sql")


class Command(StrEnum):
    """Pipeline commands, as written in meta.run_log and on the command line."""

    INITIAL = "initial"
    INCREMENTAL = "incremental"
    REBUILD = "rebuild"
    CHECK = "check"


class RunStatus(StrEnum):
    """Final status of a pipeline run in meta.run_log."""

    SUCCEEDED = "succeeded"
    FAILED = "failed"


class ExitCode(IntEnum):
    """Process exit codes of the `heyrcg` command."""

    OK = 0
    FAILED = 1
    BATCH_CONFLICT = 2
