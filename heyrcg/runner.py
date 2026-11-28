"""Run SQL files against DuckDB with config values passed as DuckDB variables."""

import logging
from pathlib import Path

import duckdb

LOGGER = logging.getLogger(__name__)


class SqlRunner:
    """Executes SQL files in order on one DuckDB connection."""

    def __init__(self, connection: duckdb.DuckDBPyConnection):
        """Keep the connection every file runs on."""
        self.connection = connection

    def set_variables(self, variables: dict[str, object]) -> None:
        """Set each value as a DuckDB variable readable with getvariable()."""
        for variable_name, value in variables.items():
            self.connection.execute(f"SET VARIABLE {variable_name} = $value", {"value": value})

    def run_file(self, sql_path: Path) -> None:
        """Execute every statement in one SQL file."""
        LOGGER.info("running %s", sql_path.name)
        sql_text = sql_path.read_text(encoding="utf-8")
        self.connection.execute(sql_text)

    def run_directory(self, directory: Path) -> list[Path]:
        """Execute every .sql file in the directory, sorted by name."""
        sql_paths = sorted(directory.glob("*.sql"))
        for sql_path in sql_paths:
            self.run_file(sql_path)
        return sql_paths
