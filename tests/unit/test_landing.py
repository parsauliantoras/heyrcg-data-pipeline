"""
Unit tests for raw landing in heyrcg.landing.

Fixtures:
    landing_connection:  DuckDB connection with meta and raw tables created

Test Classes and Methods:
    TestLandFile:
        - test_land_file_initial_counts:          Each initial CSV lands with its exact row count
        - test_land_file_delta_counts:            Delta CSVs land with updated_at filled
        - test_land_file_twice_does_not_duplicate: Re-landing a batch replaces its rows
        - test_land_file_quoted_amount_intact:    "IDR 220,000" survives CSV quoting
        - test_land_file_source_row_no_order:     source_row_no follows file order
        - test_land_file_missing_and_extra_columns: Missing columns are NULL, extra ones warned
        - test_land_file_records_landed_file:     meta.landed_file gets checksum and count
    TestDiscovery:
        - test_discover_initial_files:            Finds the four raw_<entity>.csv files
        - test_discover_delta_files:              Finds delta files for one batch id
    TestChecksum:
        - test_compute_file_checksum_stable:      Same file gives the same 64-char hex
"""

import logging

import duckdb
import pytest

from heyrcg import constants, landing, runner


@pytest.fixture
def landing_connection():
    connection = duckdb.connect()
    sql_runner = runner.SqlRunner(connection)
    sql_runner.run_directory(constants.SQL_DIR / "00_meta")
    sql_runner.run_directory(constants.SQL_DIR / "10_raw")
    yield connection
    connection.close()


def _count_rows(connection, table_name, batch_id):
    row = connection.execute(
        f"SELECT COUNT(*) FROM raw.{table_name} WHERE batch_id = ?", [batch_id]
    ).fetchone()
    return row[0]


class TestLandFile:
    @pytest.mark.parametrize(
        ("source_table", "file_name", "expected_rows"),
        [
            (landing.SourceTable.BOOKINGS, "raw_bookings.csv", 3200),
            (landing.SourceTable.CUSTOMERS, "raw_customers.csv", 850),
            (landing.SourceTable.POS_TRANSACTIONS, "raw_pos_transactions.csv", 12059),
            (landing.SourceTable.MARKETING_PERFORMANCE, "raw_marketing_performance.csv", 1600),
        ],
    )
    def test_land_file_initial_counts(self, landing_connection, source_table, file_name, expected_rows):
        # Act
        landed_file = landing.land_file(
            landing_connection, "initial", source_table, constants.DATA_INITIAL_DIR / file_name
        )

        # Assert
        assert landed_file.num_rows == expected_rows
        assert _count_rows(landing_connection, source_table, "initial") == expected_rows

    def test_land_file_delta_counts(self, landing_connection):
        # Act
        landing.land_file(
            landing_connection,
            "2024-04-01",
            landing.SourceTable.BOOKINGS,
            constants.DATA_DELTA_DIR / "delta_bookings_2024-04-01.csv",
        )
        landing.land_file(
            landing_connection,
            "2024-04-01",
            landing.SourceTable.CUSTOMERS,
            constants.DATA_DELTA_DIR / "delta_customers_2024-04-01.csv",
        )

        # Assert
        assert _count_rows(landing_connection, "bookings", "2024-04-01") == 60
        assert _count_rows(landing_connection, "customers", "2024-04-01") == 18
        null_updated_at = landing_connection.execute(
            "SELECT COUNT(*) FROM raw.bookings WHERE batch_id = '2024-04-01' AND updated_at IS NULL"
        ).fetchone()[0]
        assert null_updated_at == 0

    def test_land_file_twice_does_not_duplicate(self, landing_connection):
        # Arrange
        csv_path = constants.DATA_INITIAL_DIR / "raw_bookings.csv"

        # Act
        landing.land_file(landing_connection, "initial", landing.SourceTable.BOOKINGS, csv_path)
        landing.land_file(landing_connection, "initial", landing.SourceTable.BOOKINGS, csv_path)

        # Assert
        assert _count_rows(landing_connection, "bookings", "initial") == 3200

    def test_land_file_quoted_amount_intact(self, landing_connection):
        # Act
        landing.land_file(
            landing_connection,
            "initial",
            landing.SourceTable.POS_TRANSACTIONS,
            constants.DATA_INITIAL_DIR / "raw_pos_transactions.csv",
        )

        # Assert
        total_amount = landing_connection.execute(
            "SELECT total_amount FROM raw.pos_transactions WHERE pos_transaction_id = 'POS-000004'"
        ).fetchone()[0]
        assert total_amount == "IDR 220,000"

    def test_land_file_source_row_no_order(self, landing_connection):
        # Act
        landing.land_file(
            landing_connection,
            "initial",
            landing.SourceTable.BOOKINGS,
            constants.DATA_INITIAL_DIR / "raw_bookings.csv",
        )

        # Assert
        first_rows = landing_connection.execute(
            "SELECT source_row_no, BookingID FROM raw.bookings ORDER BY source_row_no LIMIT 2"
        ).fetchall()
        assert first_rows == [(1, "BKG-00001"), (2, "BKG-00002")]

    def test_land_file_missing_and_extra_columns(self, landing_connection, tmp_path, caplog):
        # Arrange
        csv_path = tmp_path / "odd.csv"
        csv_path.write_text("BookingID,extra_col\nBKG-99999,x\n")

        # Act
        with caplog.at_level(logging.WARNING):
            landing.land_file(landing_connection, "odd", landing.SourceTable.BOOKINGS, csv_path)

        # Assert
        row = landing_connection.execute(
            "SELECT BookingID, hotel_name FROM raw.bookings WHERE batch_id = 'odd'"
        ).fetchone()
        assert row == ("BKG-99999", None)
        assert "extra_col" in caplog.text

    def test_land_file_records_landed_file(self, landing_connection):
        # Act
        landed_file = landing.land_file(
            landing_connection,
            "initial",
            landing.SourceTable.CUSTOMERS,
            constants.DATA_INITIAL_DIR / "raw_customers.csv",
        )

        # Assert
        row = landing_connection.execute(
            "SELECT checksum_sha256, num_rows FROM meta.landed_file "
            "WHERE batch_id = 'initial' AND source_table = 'customers'"
        ).fetchone()
        assert row == (landed_file.checksum_sha256, 850)


class TestDiscovery:
    def test_discover_initial_files(self):
        # Act
        initial_files = landing.discover_initial_files(constants.DATA_INITIAL_DIR)

        # Assert
        assert set(initial_files) == set(landing.SourceTable)

    def test_discover_delta_files(self):
        # Act
        delta_files = landing.discover_delta_files(constants.DATA_DELTA_DIR, "2024-04-01")

        # Assert
        assert set(delta_files) == {landing.SourceTable.BOOKINGS, landing.SourceTable.CUSTOMERS}


class TestChecksum:
    def test_compute_file_checksum_stable(self):
        # Arrange
        csv_path = constants.DATA_INITIAL_DIR / "raw_customers.csv"

        # Act
        first_checksum = landing.compute_file_checksum(csv_path)
        second_checksum = landing.compute_file_checksum(csv_path)

        # Assert
        assert first_checksum == second_checksum
        assert len(first_checksum) == 64
