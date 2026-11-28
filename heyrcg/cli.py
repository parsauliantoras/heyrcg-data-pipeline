"""Command line entry point `heyrcg`. Run guide: README.md."""

import argparse
import logging
import sys
from pathlib import Path

import duckdb

from heyrcg import checks, config, constants, pipeline, runner

LOGGER = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> int:
    """Parse arguments, run one command and return the process exit code."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    arguments = _build_parser().parse_args(argv)
    database_path = Path(arguments.db)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = duckdb.connect(str(database_path))
    try:
        exit_code = _run_command(connection, arguments)
    finally:
        connection.close()
    return exit_code


def _run_command(connection: duckdb.DuckDBPyConnection, arguments: argparse.Namespace) -> int:
    """Run the chosen command and map known errors to exit codes."""
    try:
        _dispatch(connection, arguments, config.PipelineConfig())
    except pipeline.BatchConflictError as error:
        LOGGER.error("%s", error)
        return constants.ExitCode.BATCH_CONFLICT
    except (checks.CheckFailedError, pipeline.InitialLoadMissingError, FileNotFoundError, ValueError) as error:
        LOGGER.error("%s", error)
        return constants.ExitCode.FAILED
    return constants.ExitCode.OK


def _dispatch(
    connection: duckdb.DuckDBPyConnection,
    arguments: argparse.Namespace,
    pipeline_config: config.PipelineConfig,
) -> None:
    """Call the pipeline function for one command."""
    command = constants.Command(arguments.command)
    if command == constants.Command.INITIAL:
        summary = pipeline.run_initial(connection, pipeline_config)
        LOGGER.info("initial load done: %s", summary.counts)
    if command == constants.Command.INCREMENTAL:
        summary = pipeline.run_incremental(connection, pipeline_config, arguments.batch, Path(arguments.delta_dir))
        LOGGER.info("batch %s applied: %s", arguments.batch, summary.counts)
    if command == constants.Command.REBUILD:
        summaries = pipeline.rebuild(connection, pipeline_config, arguments.from_batch, Path(arguments.delta_dir))
        LOGGER.info("rebuilt batches: %s", [rebuilt_summary.batch_id for rebuilt_summary in summaries])
    if command == constants.Command.CHECK:
        runner.SqlRunner(connection).set_variables(pipeline_config.to_sql_variables())
        checks.assert_checks_pass(connection)
        LOGGER.info("all blocking checks pass")


def _build_parser() -> argparse.ArgumentParser:
    """Define the commands and their options."""
    database_options = argparse.ArgumentParser(add_help=False)
    database_options.add_argument(
        "--db", default=str(constants.WAREHOUSE_PATH), help="DuckDB file (default: warehouse/heyrcg.duckdb)"
    )
    parser = argparse.ArgumentParser(prog="heyrcg", description="HeyRCG take-home pipeline on DuckDB.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser(
        constants.Command.INITIAL, parents=[database_options], help="reset the warehouse and run the initial load"
    )
    incremental_parser = subparsers.add_parser(
        constants.Command.INCREMENTAL,
        parents=[database_options],
        help="apply one delta batch (idempotent for the same files)",
    )
    incremental_parser.add_argument("--batch", required=True, help="batch id starting with YYYY-MM-DD, e.g. 2024-04-01")
    incremental_parser.add_argument(
        "--delta-dir", default=str(constants.DATA_DELTA_DIR), help="folder with delta_<entity>_<batch>.csv files"
    )
    rebuild_parser = subparsers.add_parser(
        constants.Command.REBUILD,
        parents=[database_options],
        help="rebuild staging and mart from raw by replaying every batch",
    )
    rebuild_parser.add_argument("--from", dest="from_batch", help="re-land this batch and later ones first")
    rebuild_parser.add_argument(
        "--delta-dir", default=str(constants.DATA_DELTA_DIR), help="folder with corrected delta files"
    )
    subparsers.add_parser(constants.Command.CHECK, parents=[database_options], help="run the blocking data checks")
    return parser


if __name__ == "__main__":
    sys.exit(main())
