"""Land source CSV files into the raw schema, unchanged, with lineage and checksums."""

import hashlib
import logging
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import duckdb

from heyrcg import constants

LOGGER = logging.getLogger(__name__)


class SourceTable(StrEnum):
    """Raw tables, named after the entity in the source file name."""

    BOOKINGS = "bookings"
    CUSTOMERS = "customers"
    POS_TRANSACTIONS = "pos_transactions"
    MARKETING_PERFORMANCE = "marketing_performance"


@dataclass(frozen=True)
class LandedFile:
    """What one landing call wrote."""

    source_table: SourceTable
    source_file: str
    checksum_sha256: str
    num_rows: int


def land_file(
    connection: duckdb.DuckDBPyConnection,
    batch_id: str,
    source_table: SourceTable,
    csv_path: Path,
) -> LandedFile:
    """Replace the batch's rows in raw.<source_table> with the CSV's rows, matched by header name."""
    checksum_sha256 = compute_file_checksum(csv_path)
    connection.execute(
        "CREATE OR REPLACE TEMP TABLE landing_file AS SELECT * FROM read_csv($path, all_varchar = true, header = true)",
        {"path": str(csv_path)},
    )
    select_list = _build_select_list(connection, source_table)
    raw_columns = _list_raw_source_columns(connection, source_table)
    column_list = ", ".join(raw_columns + list(constants.RAW_LINEAGE_COLUMNS))
    connection.execute(f"DELETE FROM raw.{source_table} WHERE batch_id = $batch_id", {"batch_id": batch_id})
    connection.execute(
        f"INSERT INTO raw.{source_table} ({column_list}) "
        f"SELECT {select_list}, $batch_id, $source_file, "
        "CAST(rowid - (SELECT min(rowid) FROM landing_file) + 1 AS INTEGER), current_localtimestamp() "
        "FROM landing_file ORDER BY rowid",
        {"batch_id": batch_id, "source_file": csv_path.name},
    )
    num_rows = connection.execute("SELECT COUNT(*) FROM landing_file").fetchone()[0]
    connection.execute(
        "INSERT OR REPLACE INTO meta.landed_file "
        "(batch_id, source_table, source_file, checksum_sha256, num_rows, landed_at) "
        "VALUES ($batch_id, $source_table, $source_file, $checksum, $num_rows, current_localtimestamp())",
        {
            "batch_id": batch_id,
            "source_table": str(source_table),
            "source_file": csv_path.name,
            "checksum": checksum_sha256,
            "num_rows": num_rows,
        },
    )
    connection.execute("DROP TABLE landing_file")
    landed_file = LandedFile(
        source_table=source_table,
        source_file=csv_path.name,
        checksum_sha256=checksum_sha256,
        num_rows=num_rows,
    )
    return landed_file


def discover_initial_files(directory: Path) -> dict[SourceTable, Path]:
    """Map each source table to its raw_<entity>.csv file in the directory."""
    candidate_paths = {source_table: directory / f"raw_{source_table}.csv" for source_table in SourceTable}
    initial_files = {source_table: path for source_table, path in candidate_paths.items() if path.exists()}
    return initial_files


def discover_delta_files(directory: Path, batch_id: str) -> dict[SourceTable, Path]:
    """Map each source table to its delta_<entity>_<batch_id>.csv file in the directory."""
    candidate_paths = {source_table: directory / f"delta_{source_table}_{batch_id}.csv" for source_table in SourceTable}
    delta_files = {source_table: path for source_table, path in candidate_paths.items() if path.exists()}
    return delta_files


def compute_file_checksum(csv_path: Path) -> str:
    """Return the SHA-256 hex digest of the file's bytes."""
    file_digest = hashlib.sha256(csv_path.read_bytes()).hexdigest()
    return file_digest


def _list_raw_source_columns(connection: duckdb.DuckDBPyConnection, source_table: SourceTable) -> list[str]:
    """Return the raw table's source columns in table order, without lineage columns."""
    rows = connection.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = 'raw' AND table_name = $table_name ORDER BY ordinal_position",
        {"table_name": str(source_table)},
    ).fetchall()
    source_columns = [row[0] for row in rows if row[0] not in constants.RAW_LINEAGE_COLUMNS]
    return source_columns


def _build_select_list(connection: duckdb.DuckDBPyConnection, source_table: SourceTable) -> str:
    """Select each raw column from the landed file by name, NULL when the file lacks it."""
    file_columns = [row[0] for row in connection.execute("DESCRIBE landing_file").fetchall()]
    file_columns_by_lower_name = {column.lower(): column for column in file_columns}
    raw_columns = _list_raw_source_columns(connection, source_table)
    raw_lower_names = {column.lower() for column in raw_columns}
    extra_columns = [column for column in file_columns if column.lower() not in raw_lower_names]
    if extra_columns:
        LOGGER.warning("ignoring columns not in raw.%s: %s", source_table, ", ".join(extra_columns))
    select_items = [_quote_file_column(file_columns_by_lower_name, column) for column in raw_columns]
    select_list = ", ".join(select_items)
    return select_list


def _quote_file_column(file_columns_by_lower_name: dict[str, str], raw_column: str) -> str:
    """Return the quoted file column matching a raw column by name, or NULL when the file lacks it."""
    file_column = file_columns_by_lower_name.get(raw_column.lower())
    if file_column is None:
        return "NULL"
    quoted_column = f'"{file_column}"'
    return quoted_column
