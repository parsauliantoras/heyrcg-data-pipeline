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
    try:
        with runner.transaction(connection):
            _reset_warehouse(connection, sql_runner)
            summary = _build_initial(connection, sql_runner, pipeline_config)
            _write_run_log(connection, summary, constants.RunStatus.SUCCEEDED, started_at)
    except Exception:
        failed_summary = RunSummary(batch_id=constants.INITIAL_BATCH_ID, command=constants.Command.INITIAL)
        _write_failed_run_log(connection, failed_summary, started_at)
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
    parse_batch_extract_date(batch_id)
    _assert_initial_load_exists(connection)
    delta_files = landing.discover_delta_files(delta_dir, batch_id)
    if not delta_files:
        raise FileNotFoundError(f"no delta_<entity>_{batch_id}.csv files in {delta_dir}")
    _assert_batch_not_conflicting(connection, batch_id, delta_files)
    sql_runner = runner.SqlRunner(connection)
    try:
        with runner.transaction(connection):
            summary = _apply_batch(connection, sql_runner, pipeline_config, batch_id, delta_files)
            _write_run_log(connection, summary, constants.RunStatus.SUCCEEDED, started_at)
    except Exception:
        failed_summary = RunSummary(batch_id=batch_id, command=constants.Command.INCREMENTAL)
        _write_failed_run_log(connection, failed_summary, started_at)
        raise
    return summary


def rebuild(
    connection: duckdb.DuckDBPyConnection,
    pipeline_config: config.PipelineConfig,
    from_batch_id: str | None = None,
    delta_dir: Path = constants.DATA_DELTA_DIR,
) -> list[RunSummary]:
    """Rebuild staging and mart from raw by replaying every batch; see README §7 for --from."""
    started_at = datetime.datetime.now()
    _assert_initial_load_exists(connection)
    sql_runner = runner.SqlRunner(connection)
    try:
        with runner.transaction(connection):
            summaries = _replay_all_batches(connection, sql_runner, pipeline_config, from_batch_id, delta_dir)
            for summary in summaries:
                rebuild_summary = RunSummary(
                    batch_id=summary.batch_id, command=constants.Command.REBUILD, counts=summary.counts
                )
                _write_run_log(connection, rebuild_summary, constants.RunStatus.SUCCEEDED, started_at)
    except Exception:
        failed_summary = RunSummary(batch_id=from_batch_id or "all", command=constants.Command.REBUILD)
        _write_failed_run_log(connection, failed_summary, started_at)
        raise
    return summaries


def parse_batch_extract_date(batch_id: str) -> str:
    """Return the YYYY-MM-DD extract date a batch id starts with, or raise ValueError."""
    date_text = batch_id[:10]
    try:
        datetime.date.fromisoformat(date_text)
    except ValueError as error:
        raise ValueError(f"batch id {batch_id!r} must start with a date YYYY-MM-DD, e.g. 2024-04-01") from error
    if len(date_text) != 10:
        raise ValueError(f"batch id {batch_id!r} must start with a date YYYY-MM-DD, e.g. 2024-04-01")
    return date_text


def compute_table_fingerprint(
    connection: duckdb.DuckDBPyConnection,
    table_name: str,
    exclude_columns: tuple[str, ...] = (),
) -> str:
    """Return an order-independent md5 over every row of the table, leaving out the given columns."""
    schema_name, bare_table_name = table_name.split(".")
    column_rows = connection.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = $schema_name AND table_name = $table_name ORDER BY ordinal_position",
        {"schema_name": schema_name, "table_name": bare_table_name},
    ).fetchall()
    column_list = ", ".join(f'"{row[0]}"' for row in column_rows if row[0] not in exclude_columns)
    fingerprint = connection.execute(
        f"SELECT md5(COALESCE(string_agg(row_md5, ',' ORDER BY row_md5), '')) "
        f"FROM (SELECT md5(CAST(ROW({column_list}) AS VARCHAR)) AS row_md5 FROM {table_name})"
    ).fetchone()[0]
    return fingerprint


def _apply_batch(
    connection: duckdb.DuckDBPyConnection,
    sql_runner: runner.SqlRunner,
    pipeline_config: config.PipelineConfig,
    batch_id: str,
    delta_files: dict[landing.SourceTable, Path],
) -> RunSummary:
    """Land the batch's files and run the incremental steps inside the caller's transaction."""
    for source_table, csv_path in delta_files.items():
        landing.land_file(connection, batch_id, source_table, csv_path)
    summary = _apply_batch_from_raw(connection, sql_runner, pipeline_config, batch_id)
    return summary


def _apply_batch_from_raw(
    connection: duckdb.DuckDBPyConnection,
    sql_runner: runner.SqlRunner,
    pipeline_config: config.PipelineConfig,
    batch_id: str,
) -> RunSummary:
    """Stage an already landed batch and apply it: SCD2, MERGE, reports, checks, watermarks."""
    _set_batch_variables(sql_runner, pipeline_config, batch_id, parse_batch_extract_date(batch_id))
    sql_runner.run_directory(constants.STAGING_SQL_DIR)
    for relative_path in constants.FACT_SOURCE_SQL_FILES + constants.INCREMENTAL_SQL_FILES_BEFORE_MERGE:
        sql_runner.run_file(constants.SQL_DIR / relative_path)
    merge_actions = sql_runner.run_file_returning(constants.SQL_DIR / constants.BOOKINGS_MERGE_SQL_FILE)
    _store_merge_actions(connection, merge_actions)
    for relative_path in constants.INCREMENTAL_SQL_FILES_AFTER_MERGE:
        sql_runner.run_file(constants.SQL_DIR / relative_path)
    sql_runner.set_variables({"snapshot_name": f"after_{batch_id}"})
    sql_runner.run_directory(constants.REPORTS_SQL_DIR)
    checks.assert_checks_pass(connection)
    sql_runner.run_file(constants.SQL_DIR / constants.WATERMARK_SQL_FILE)
    counts = _collect_incremental_counts(connection, batch_id)
    summary = RunSummary(batch_id=batch_id, command=constants.Command.INCREMENTAL, counts=counts)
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
    summary = _build_initial_from_raw(connection, sql_runner, pipeline_config)
    return summary


def _build_initial_from_raw(
    connection: duckdb.DuckDBPyConnection,
    sql_runner: runner.SqlRunner,
    pipeline_config: config.PipelineConfig,
) -> RunSummary:
    """Stage the landed initial batch, build the mart, seed watermarks, check and snapshot."""
    _set_batch_variables(sql_runner, pipeline_config, constants.INITIAL_BATCH_ID, constants.EXTRACT_DATE)
    sql_runner.run_directory(constants.STAGING_SQL_DIR)
    sql_runner.run_directory(constants.MART_SQL_DIR)
    sql_runner.set_variables({"snapshot_name": "after_initial"})
    sql_runner.run_directory(constants.REPORTS_SQL_DIR)
    checks.assert_checks_pass(connection)
    counts = {
        "fact_bookings_rows": _count_rows(connection, "mart.fact_bookings"),
        "fact_pos_transactions_rows": _count_rows(connection, "mart.fact_pos_transactions"),
        "dim_customer_rows": _count_rows(connection, "mart.dim_customer"),
        "dq_issue_rows": _count_rows(connection, "meta.dq_issue"),
    }
    summary = RunSummary(batch_id=constants.INITIAL_BATCH_ID, command=constants.Command.INITIAL, counts=counts)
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
    new_checksums = {
        str(source_table): landing.compute_file_checksum(csv_path) for source_table, csv_path in delta_files.items()
    }
    changed_tables = [
        source_table
        for source_table, checksum in new_checksums.items()
        if landed_checksums and landed_checksums.get(source_table) != checksum
    ]
    if changed_tables:
        raise BatchConflictError(
            f"batch {batch_id} was already applied with different content in {', '.join(changed_tables)}; "
            f"run `heyrcg rebuild --from {batch_id}` instead"
        )


def _store_merge_actions(connection: duckdb.DuckDBPyConnection, merge_actions: list[tuple]) -> None:
    """Keep the MERGE's RETURNING rows (action, booking_id) in stg.merge_actions for check 07 and run_log."""
    connection.execute("CREATE OR REPLACE TABLE stg.merge_actions (merge_action VARCHAR, booking_id VARCHAR)")
    if merge_actions:
        connection.executemany("INSERT INTO stg.merge_actions VALUES (?, ?)", merge_actions)


def _collect_incremental_counts(connection: duckdb.DuckDBPyConnection, batch_id: str) -> dict[str, int]:
    """Gather the batch's merge outcomes, dedup and SCD2 counts."""
    outcome_counts = dict(
        connection.execute("SELECT merge_outcome, COUNT(*) FROM stg.merge_outcome GROUP BY merge_outcome").fetchall()
    )
    action_counts = dict(
        connection.execute("SELECT merge_action, COUNT(*) FROM stg.merge_actions GROUP BY merge_action").fetchall()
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
        "bookings_refreshed": outcome_counts.get("refreshed", 0),
        "bookings_merge_inserts": action_counts.get("INSERT", 0),
        "bookings_merge_updates": action_counts.get("UPDATE", 0),
        "bookings_deduplicated": num_deduplicated,
        **scd2_counts,
        "facts_rekeyed": num_facts_rekeyed,
    }
    return counts


def _replay_all_batches(
    connection: duckdb.DuckDBPyConnection,
    sql_runner: runner.SqlRunner,
    pipeline_config: config.PipelineConfig,
    from_batch_id: str | None,
    delta_dir: Path,
) -> list[RunSummary]:
    """Optionally re-land corrected files, then rebuild the mart from raw batch by batch."""
    if from_batch_id:
        _reland_batches_from(connection, from_batch_id, delta_dir)
    delta_batch_ids = _list_landed_delta_batches(connection)
    _reset_mart(connection, sql_runner)
    initial_summary = _build_initial_from_raw(connection, sql_runner, pipeline_config)
    batch_summaries = [
        _apply_batch_from_raw(connection, sql_runner, pipeline_config, batch_id) for batch_id in delta_batch_ids
    ]
    summaries = [initial_summary, *batch_summaries]
    return summaries


def _reland_batches_from(connection: duckdb.DuckDBPyConnection, from_batch_id: str, delta_dir: Path) -> None:
    """Re-land the files of from_batch_id and every later landed batch found in delta_dir."""
    if not landing.discover_delta_files(delta_dir, from_batch_id):
        raise FileNotFoundError(f"no corrected delta files for batch {from_batch_id} in {delta_dir}")
    landed_batch_ids = _list_landed_delta_batches(connection)
    later_batch_ids = [batch_id for batch_id in landed_batch_ids if batch_id > from_batch_id]
    for batch_id in sorted({from_batch_id, *later_batch_ids}):
        _reland_batch(connection, batch_id, delta_dir)


def _reland_batch(connection: duckdb.DuckDBPyConnection, batch_id: str, delta_dir: Path) -> None:
    """Land every delta file of one batch found in delta_dir."""
    for source_table, csv_path in landing.discover_delta_files(delta_dir, batch_id).items():
        landing.land_file(connection, batch_id, source_table, csv_path)


def _list_landed_delta_batches(connection: duckdb.DuckDBPyConnection) -> list[str]:
    """Return the landed delta batch ids in apply order."""
    rows = connection.execute(
        "SELECT DISTINCT batch_id FROM meta.landed_file WHERE batch_id <> $initial ORDER BY batch_id",
        {"initial": constants.INITIAL_BATCH_ID},
    ).fetchall()
    batch_ids = [row[0] for row in rows]
    return batch_ids


def _reset_mart(connection: duckdb.DuckDBPyConnection, sql_runner: runner.SqlRunner) -> None:
    """Drop staging and mart and clear derived metadata; raw and landed_file stay as the source of truth."""
    for schema_name in constants.DERIVED_SCHEMAS:
        connection.execute(f"DROP SCHEMA IF EXISTS {schema_name} CASCADE")
    for table_name in constants.DERIVED_META_TABLES:
        connection.execute(f"DELETE FROM {table_name}")
    sql_runner.run_file(constants.SCHEMAS_SQL_FILE)


def _reset_warehouse(connection: duckdb.DuckDBPyConnection, sql_runner: runner.SqlRunner) -> None:
    """Drop every pipeline schema and create the meta and raw tables again."""
    for schema_name in constants.ALL_SCHEMAS:
        connection.execute(f"DROP SCHEMA IF EXISTS {schema_name} CASCADE")
    sql_runner.run_directory(constants.META_SQL_DIR)
    sql_runner.run_directory(constants.RAW_SQL_DIR)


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


def _write_failed_run_log(
    connection: duckdb.DuckDBPyConnection,
    summary: RunSummary,
    started_at: datetime.datetime,
) -> None:
    """Log a failed run after rollback, when the run log table exists (a brand-new warehouse has none)."""
    num_run_log_tables = connection.execute(
        "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = 'meta' AND table_name = 'run_log'"
    ).fetchone()[0]
    if num_run_log_tables:
        _write_run_log(connection, summary, constants.RunStatus.FAILED, started_at)


def _write_run_log(
    connection: duckdb.DuckDBPyConnection,
    summary: RunSummary,
    status: constants.RunStatus,
    started_at: datetime.datetime,
) -> None:
    """Append one row to meta.run_log."""
    connection.execute(
        "INSERT INTO meta.run_log (batch_id, command, status, started_at, finished_at, counts) "
        "VALUES ($batch_id, $command, $status, $started_at, current_localtimestamp(), $counts)",
        {
            "batch_id": summary.batch_id,
            "command": str(summary.command),
            "status": str(status),
            "started_at": started_at,
            "counts": json.dumps(summary.counts),
        },
    )
