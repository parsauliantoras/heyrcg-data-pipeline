"""Project-wide constants: paths, schema names and initial load values."""

from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
DATA_INITIAL_DIR = PROJECT_DIR / "data" / "initial"
DATA_DELTA_DIR = PROJECT_DIR / "data" / "delta"
SQL_DIR = PROJECT_DIR / "sql"
SEEDS_DIR = PROJECT_DIR / "seeds"
WAREHOUSE_PATH = PROJECT_DIR / "warehouse" / "heyrcg.duckdb"

INITIAL_BATCH_ID = "initial"
INITIAL_WATERMARK_AT = "2024-03-28 00:00:00"
FIRST_VALID_FROM = "1900-01-01 00:00:00"
OPEN_VALID_TO = "9999-12-31 00:00:00"
EXTRACT_DATE = "2024-03-28"

RAW_LINEAGE_COLUMNS = ("batch_id", "source_file", "source_row_no", "loaded_at")
