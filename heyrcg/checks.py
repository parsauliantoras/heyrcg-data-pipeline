"""Blocking data checks: each SQL file in sql/90_checks returns the rows that violate one invariant."""

from dataclasses import dataclass

import duckdb

from heyrcg import constants


@dataclass(frozen=True)
class CheckFailure:
    """One check that returned violating rows."""

    check_name: str
    num_violations: int


class CheckFailedError(Exception):
    """Raised when at least one blocking check fails; the batch transaction rolls back."""


def find_check_failures(connection: duckdb.DuckDBPyConnection) -> list[CheckFailure]:
    """Run every check file and return the ones with violations."""
    check_paths = sorted(constants.CHECKS_SQL_DIR.glob("*.sql"))
    violation_counts = {
        check_path.stem: _count_violations(connection, check_path.read_text(encoding="utf-8"))
        for check_path in check_paths
    }
    check_failures = [
        CheckFailure(check_name=check_name, num_violations=num_violations)
        for check_name, num_violations in violation_counts.items()
        if num_violations > 0
    ]
    return check_failures


def assert_checks_pass(connection: duckdb.DuckDBPyConnection) -> None:
    """Raise CheckFailedError naming every failing check."""
    check_failures = find_check_failures(connection)
    if check_failures:
        failure_summary = ", ".join(f"{failure.check_name} ({failure.num_violations})" for failure in check_failures)
        raise CheckFailedError(f"blocking checks failed: {failure_summary}")


def _count_violations(connection: duckdb.DuckDBPyConnection, check_sql: str) -> int:
    """Count the rows a check query returns."""
    check_query = check_sql.strip().rstrip(";")
    num_violations = connection.execute(f"SELECT COUNT(*) FROM ({check_query})").fetchone()[0]
    return num_violations
