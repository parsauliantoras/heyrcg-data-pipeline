"""Pipeline commands: initial load, incremental batch, rebuild. Order and reasons: docs/specs §4 and §7."""

import datetime
import json
import logging
from dataclasses import dataclass, field

import duckdb

from heyrcg import checks, config, constants, landing, runner

LOGGER = logging.getLogger(__name__)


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
