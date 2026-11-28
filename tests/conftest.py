"""Shared fixtures: DuckDB warehouses with schemas created, batches landed and staged."""

import shutil

import duckdb
import pytest

from heyrcg import config, constants, landing, pipeline, runner


def create_warehouse(database_path) -> duckdb.DuckDBPyConnection:
    """Open a DuckDB file and create the meta and raw tables."""
    connection = duckdb.connect(str(database_path))
    sql_runner = runner.SqlRunner(connection)
    sql_runner.run_directory(constants.SQL_DIR / "00_meta")
    sql_runner.run_directory(constants.SQL_DIR / "10_raw")
    return connection


def stage_batch(connection, batch_id, batch_extract_date, csv_paths) -> None:
    """Land the given files for one batch and run the staging SQL on it."""
    for source_table, csv_path in csv_paths.items():
        landing.land_file(connection, batch_id, source_table, csv_path)
    sql_runner = runner.SqlRunner(connection)
    sql_runner.set_variables(config.PipelineConfig().to_sql_variables())
    sql_runner.set_variables(
        {
            "batch_id": batch_id,
            "batch_extract_date": batch_extract_date,
            "seeds_dir": str(constants.SEEDS_DIR),
        }
    )
    sql_runner.run_directory(constants.SQL_DIR / "20_staging")


@pytest.fixture(scope="module")
def staged_initial(tmp_path_factory):
    """Warehouse with the initial batch landed and staged."""
    database_path = tmp_path_factory.mktemp("staged_initial") / "warehouse.duckdb"
    connection = create_warehouse(database_path)
    initial_files = landing.discover_initial_files(constants.DATA_INITIAL_DIR)
    stage_batch(connection, constants.INITIAL_BATCH_ID, constants.EXTRACT_DATE, initial_files)
    yield connection
    connection.close()


@pytest.fixture(scope="module")
def staged_delta(tmp_path_factory):
    """Warehouse with the 2024-04-01 delta batch landed and staged (no initial load)."""
    database_path = tmp_path_factory.mktemp("staged_delta") / "warehouse.duckdb"
    connection = create_warehouse(database_path)
    delta_files = landing.discover_delta_files(constants.DATA_DELTA_DIR, "2024-04-01")
    stage_batch(connection, "2024-04-01", "2024-04-01", delta_files)
    yield connection
    connection.close()


def build_initial_dimensions(connection) -> None:
    """Run the dimension SQL files of the initial mart build."""
    sql_runner = runner.SqlRunner(connection)
    dimension_files = sorted((constants.SQL_DIR / "30_mart").glob("0[1-4]_*.sql"))
    for sql_path in dimension_files:
        sql_runner.run_file(sql_path)


@pytest.fixture(scope="module")
def dimensions_initial(tmp_path_factory):
    """Warehouse with the initial batch staged and the initial dimensions built."""
    database_path = tmp_path_factory.mktemp("dimensions_initial") / "warehouse.duckdb"
    connection = create_warehouse(database_path)
    initial_files = landing.discover_initial_files(constants.DATA_INITIAL_DIR)
    stage_batch(connection, constants.INITIAL_BATCH_ID, constants.EXTRACT_DATE, initial_files)
    build_initial_dimensions(connection)
    yield connection
    connection.close()


def open_warehouse_copy(source_path, tmp_path) -> duckdb.DuckDBPyConnection:
    """Copy a built warehouse file and open the copy, so a test can change it freely."""
    copy_path = tmp_path / "warehouse_copy.duckdb"
    shutil.copyfile(source_path, copy_path)
    connection = duckdb.connect(str(copy_path))
    return connection


@pytest.fixture(scope="session")
def initial_warehouse_path(tmp_path_factory):
    """Path of a closed warehouse file after `run_initial` on the real data."""
    database_path = tmp_path_factory.mktemp("initial_warehouse") / "warehouse.duckdb"
    connection = duckdb.connect(str(database_path))
    pipeline.run_initial(connection, config.PipelineConfig())
    connection.close()
    yield database_path


@pytest.fixture
def initial_warehouse(initial_warehouse_path, tmp_path):
    """Writable copy of the initial warehouse."""
    connection = open_warehouse_copy(initial_warehouse_path, tmp_path)
    yield connection
    connection.close()
