"""Pipeline commands: initial load, incremental batch, rebuild. Order and reasons: docs/specs §4 and §7."""

import datetime
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

import duckdb

from heyrcg import checks, config, constants, landing, runner

LOGGER = logging.getLogger(__name__)


class InitialLoadMissingError(Exception):
    """Raised when an incremental batch runs before the initial load."""


class BatchConflictError(Exception):
    """Raised when an applied batch arrives again with different file content."""


@dataclass
class RunSummary:
    """What one pipeline command did."""

    batch_id: str
    command: str
    counts: dict[str, int] = field(default_factory=dict)


def run_initial(connection: duckdb.DuckDBPyConnection, pipeline_config: config.PipelineConfig) -> RunSummary:
    """Reset the warehouse and build raw, staging and mart from the initial files in one transaction."""
    started_at = datetime.datetime.now()
    sql_runner = runner.SqlRunner(connection)
    _reset_warehouse(connection, sql_runner)
    try:
        with runner.transaction(connection):
            summary = _build_initial(connection, sql_runner, pipeline_config)
            _write_run_log(connection, summary, "succeeded", started_at)
    except Exception:
        _write_run_log(connection, RunSummary(batch_id=constants.INITIAL_BATCH_ID, command="initial"), "failed", started_at)
        raise
    return summary


def run_incremental(
    connection: duckdb.DuckDBPyConnection,
    pipeline_config: config.PipelineConfig,
    batch_id: str,
    delta_dir: Path = constants.DATA_DELTA_DIR,
) -> RunSummary:
    """Apply one delta batch in one transaction: land, stage, SCD2, MERGE, check, advance watermarks."""
    started_at = datetime.datetime.now()
    _assert_initial_load_exists(connection)
    delta_files = landing.discover_delta_files(delta_dir, batch_id)
    _assert_batch_not_conflicting(connection, batch_id, delta_files)
    sql_runner = runner.SqlRunner(connection)
    try:
        with runner.transaction(connection):
            summary = _apply_batch(connection, sql_runner, pipeline_config, batch_id, delta_files)
            _write_run_log(connection, summary, "succeeded", started_at)
    except Exception:
        _write_run_log(connection, RunSummary(batch_id=batch_id, command="incremental"), "failed", started_at)
        raise
    return summary


def _apply_batch(
    connection: duckdb.DuckDBPyConnection,
    sql_runner: runner.SqlRunner,
    pipeline_config: config.PipelineConfig,
    batch_id: str,
    delta_files: dict[landing.SourceTable, Path],
) -> RunSummary:
    """Run the incremental steps for one batch inside the caller's transaction."""
    for source_table, csv_path in delta_files.items():
        landing.land_file(connection, batch_id, source_table, csv_path)
    _set_batch_variables(sql_runner, pipeline_config, batch_id, batch_id[:10])
    sql_runner.run_directory(constants.SQL_DIR / "20_staging")
    for relative_path in constants.FACT_SOURCE_SQL_FILES + constants.INCREMENTAL_SQL_FILES:
        sql_runner.run_file(constants.SQL_DIR / relative_path)
    sql_runner.set_variables({"snapshot_name": f"after_{batch_id}"})
    sql_runner.run_directory(constants.SQL_DIR / "50_reports")
    checks.assert_checks_pass(connection)
    sql_runner.run_file(constants.SQL_DIR / constants.WATERMARK_SQL_FILE)
    counts = _collect_incremental_counts(connection, batch_id)
    summary = RunSummary(batch_id=batch_id, command="incremental", counts=counts)
    return summary


def _build_initial(
    connection: duckdb.DuckDBPyConnection,
    sql_runner: runner.SqlRunner,
    pipeline_config: config.PipelineConfig,
) -> RunSummary:
    """Land, stage, build the mart, seed watermarks, check and snapshot the initial batch."""
    initial_files = landing.discover_initial_files(constants.DATA_INITIAL_DIR)
    for source_table, csv_path in initial_files.items():
        landing.land_file(connection, constants.INITIAL_BATCH_ID, source_table, csv_path)
    _set_batch_variables(sql_runner, pipeline_config, constants.INITIAL_BATCH_ID, constants.EXTRACT_DATE)
    sql_runner.run_directory(constants.SQL_DIR / "20_staging")
    sql_runner.run_directory(constants.SQL_DIR / "30_mart")
    sql_runner.set_variables({"snapshot_name": "after_initial"})
    sql_runner.run_directory(constants.SQL_DIR / "50_reports")
    checks.assert_checks_pass(connection)
    counts = {
        "fact_bookings_rows": _count_rows(connection, "mart.fact_bookings"),
        "fact_pos_transactions_rows": _count_rows(connection, "mart.fact_pos_transactions"),
        "dim_customer_rows": _count_rows(connection, "mart.dim_customer"),
        "dq_issue_rows": _count_rows(connection, "meta.dq_issue"),
    }
    summary = RunSummary(batch_id=constants.INITIAL_BATCH_ID, command="initial", counts=counts)
    return summary


def _assert_initial_load_exists(connection: duckdb.DuckDBPyConnection) -> None:
    """Raise InitialLoadMissingError when the warehouse has no watermarks yet."""
    num_watermark_tables = connection.execute(
        "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = 'meta' AND table_name = 'watermark'"
    ).fetchone()[0]
    num_watermarks = 0
    if num_watermark_tables:
        num_watermarks = connection.execute("SELECT COUNT(*) FROM meta.watermark").fetchone()[0]
    if not num_watermarks:
        raise InitialLoadMissingError("no initial load found; run `heyrcg initial` first")


def _assert_batch_not_conflicting(
    connection: duckdb.DuckDBPyConnection,
    batch_id: str,
    delta_files: dict[landing.SourceTable, Path],
) -> None:
    """Raise BatchConflictError when a landed file of this batch had a different checksum."""
    landed_checksums = dict(
        connection.execute(
            "SELECT source_table, checksum_sha256 FROM meta.landed_file WHERE batch_id = $batch_id",
            {"batch_id": batch_id},
        ).fetchall()
    )
    new_checksums = {str(source_table): landing.compute_file_checksum(path) for source_table, path in delta_files.items()}
    changed_tables = [
        source_table
        for source_table, checksum in new_checksums.items()
        if source_table in landed_checksums and landed_checksums[source_table] != checksum
    ]
    if changed_tables:
        raise BatchConflictError(
            f"batch {batch_id} was already applied with different content in {', '.join(changed_tables)}; "
            f"run `heyrcg rebuild --from {batch_id}` instead"
        )


def _collect_incremental_counts(connection: duckdb.DuckDBPyConnection, batch_id: str) -> dict[str, int]:
    """Gather the batch's merge outcomes, dedup and SCD2 counts."""
    outcome_counts = dict(
        connection.execute("SELECT merge_outcome, COUNT(*) FROM stg.merge_outcome GROUP BY merge_outcome").fetchall()
    )
    num_deduplicated = connection.execute(
        "SELECT COUNT(*) FROM meta.dq_issue WHERE batch_id = $batch_id AND rule_code = 'booking_deduplicated'",
        {"batch_id": batch_id},
    ).fetchone()[0]
    scd2_cursor = connection.execute("SELECT * FROM stg.scd2_counts")
    scd2_names = [column[0] for column in scd2_cursor.description]
    scd2_counts = dict(zip(scd2_names, scd2_cursor.fetchone(), strict=True))
    num_facts_rekeyed = connection.execute("SELECT facts_rekeyed FROM stg.rekey_counts").fetchone()[0]
    counts = {
        "bookings_staged": _count_rows(connection, "stg.bookings"),
        "bookings_inserted": outcome_counts.get("inserted", 0),
        "bookings_updated": outcome_counts.get("updated", 0),
        "bookings_skipped_stale": outcome_counts.get("skipped_stale", 0),
        "bookings_skipped_unchanged": outcome_counts.get("skipped_unchanged", 0),
        "bookings_deduplicated": num_deduplicated,
        **scd2_counts,
        "facts_rekeyed": num_facts_rekeyed,
    }
    return counts


def _reset_warehouse(connection: duckdb.DuckDBPyConnection, sql_runner: runner.SqlRunner) -> None:
    """Drop every pipeline schema and create the meta and raw tables again."""
    for schema_name in ("mart", "stg", "raw", "meta"):
        connection.execute(f"DROP SCHEMA IF EXISTS {schema_name} CASCADE")
    sql_runner.run_directory(constants.SQL_DIR / "00_meta")
    sql_runner.run_directory(constants.SQL_DIR / "10_raw")


def _set_batch_variables(
    sql_runner: runner.SqlRunner,
    pipeline_config: config.PipelineConfig,
    batch_id: str,
    batch_extract_date: str,
) -> None:
    """Set the config and batch values the SQL files read with getvariable()."""
    sql_runner.set_variables(pipeline_config.to_sql_variables())
    sql_runner.set_variables(
        {"batch_id": batch_id, "batch_extract_date": batch_extract_date, "seeds_dir": str(constants.SEEDS_DIR)}
    )


def _count_rows(connection: duckdb.DuckDBPyConnection, table_name: str) -> int:
    """Return the row count of one table."""
    num_rows = connection.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0]
    return num_rows


def _write_run_log(
    connection: duckdb.DuckDBPyConnection,
    summary: RunSummary,
    status: str,
    started_at: datetime.datetime,
) -> None:
    """Append one row to meta.run_log."""
    connection.execute(
        "INSERT INTO meta.run_log (batch_id, command, status, started_at, finished_at, counts) "
        "VALUES ($batch_id, $command, $status, $started_at, current_localtimestamp(), $counts)",
        {
            "batch_id": summary.batch_id,
            "command": summary.command,
            "status": status,
            "started_at": started_at,
            "counts": json.dumps(summary.counts),
        },
    )
