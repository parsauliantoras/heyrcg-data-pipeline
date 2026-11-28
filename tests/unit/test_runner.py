"""
Unit tests for SqlRunner in heyrcg.runner.

Fixtures:
    duckdb_connection_happy:  In-memory DuckDB connection

Test Classes and Methods:
    TestSqlRunner:
        - test_run_file_reads_variables:          A SQL file reads a variable set by set_variables
        - test_run_directory_runs_in_name_order:   Files run sorted by name; run order returned
        - test_set_variables_list_value:           A list variable works with UNNEST
        - test_set_variables_quotes_strings:       A string with a single quote is stored intact
"""

import duckdb
import pytest

from heyrcg import runner


@pytest.fixture
def duckdb_connection_happy():
    connection = duckdb.connect()
    yield connection
    connection.close()


class TestSqlRunner:
    def test_run_file_reads_variables(self, duckdb_connection_happy, tmp_path):
        # Arrange
        sql_path = tmp_path / "create.sql"
        sql_path.write_text("CREATE TABLE t AS SELECT getvariable('batch_id') AS batch_id;")
        sql_runner = runner.SqlRunner(duckdb_connection_happy)
        sql_runner.set_variables({"batch_id": "initial"})

        # Act
        sql_runner.run_file(sql_path)

        # Assert
        rows = duckdb_connection_happy.execute("SELECT batch_id FROM t").fetchall()
        assert rows == [("initial",)]

    def test_run_directory_runs_in_name_order(self, duckdb_connection_happy, tmp_path):
        # Arrange
        (tmp_path / "02_b.sql").write_text("INSERT INTO t VALUES (2);")
        (tmp_path / "01_a.sql").write_text("CREATE TABLE t (n INTEGER); INSERT INTO t VALUES (1);")
        sql_runner = runner.SqlRunner(duckdb_connection_happy)

        # Act
        files_run = sql_runner.run_directory(tmp_path)

        # Assert
        rows = duckdb_connection_happy.execute("SELECT n FROM t ORDER BY rowid").fetchall()
        assert rows == [(1,), (2,)]
        assert [path.name for path in files_run] == ["01_a.sql", "02_b.sql"]

    def test_set_variables_list_value(self, duckdb_connection_happy):
        # Arrange
        sql_runner = runner.SqlRunner(duckdb_connection_happy)

        # Act
        sql_runner.set_variables({"statuses": ["confirmed", "checked_in"]})

        # Assert
        rows = duckdb_connection_happy.execute(
            "SELECT UNNEST(getvariable('statuses')) ORDER BY 1"
        ).fetchall()
        assert rows == [("checked_in",), ("confirmed",)]

    def test_set_variables_quotes_strings(self, duckdb_connection_happy):
        # Arrange
        sql_runner = runner.SqlRunner(duckdb_connection_happy)

        # Act
        sql_runner.set_variables({"hotel": "O'Neil's", "is_on": True, "days": 1})

        # Assert
        row = duckdb_connection_happy.execute(
            "SELECT getvariable('hotel'), getvariable('is_on'), getvariable('days')"
        ).fetchone()
        assert row == ("O'Neil's", True, 1)
