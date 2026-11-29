"""Shared test helpers: small DuckDB queries and warehouse copies."""

import shutil

import duckdb


def fetch_scalar(connection: duckdb.DuckDBPyConnection, sql_text: str, parameters: list | None = None) -> object:
    """Return the first column of the first row of a query."""
    row = connection.execute(sql_text, parameters or []).fetchone()
    scalar_value = row[0]
    return scalar_value


def open_warehouse_copy(source_path, target_dir) -> duckdb.DuckDBPyConnection:
    """Copy a built warehouse file into target_dir and open the copy, so a test can change it freely."""
    copy_path = target_dir / "warehouse_copy.duckdb"
    shutil.copyfile(source_path, copy_path)
    connection = duckdb.connect(str(copy_path))
    return connection
