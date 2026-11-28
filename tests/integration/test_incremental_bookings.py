"""
Integration tests for `pipeline.run_incremental`: fact_bookings MERGE, watermark, run log and batch guard.

Fixtures (tests/conftest.py):
    initial_warehouse:  writable copy of the warehouse after run_initial

Test Classes and Methods:
    TestIncrementalBookings:
        - test_incremental_booking_counts:        57 staged: 50 inserted, 6 updated, 1 stale, 3 deduplicated
        - test_updated_bookings:                  Exactly the six changed bookings updated; BKG-00010 extended
        - test_stale_booking_not_applied:         BKG-00012 keeps its newer state and is logged stale_update
        - test_bookings_watermark_after_delta:    Bookings watermark 2024-03-31 20:57; POS unchanged
        - test_march_revenue_change:              March room revenue change per hotel matches the causes
        - test_reconciliation_balanced_after_merge: raw = staged + rejected + deduplicated after the MERGE
        - test_run_log_row:                       One succeeded run_log row for the batch with its counts
    TestIncrementalGuards:
        - test_batch_conflict_exit_code:          Same batch id, different file content -> exit 2, no change
        - test_incremental_before_initial:        Empty warehouse -> InitialLoadMissingError, exit 1
        - test_empty_delta_file:                  Header-only delta files -> zero changes, watermark unchanged
        - test_new_hotel_in_delta:                Unseen hotel gets a dim_hotel row, not -1
        - test_rollback_on_check_failure:         A failing check rolls back facts and watermarks
"""

import csv
import shutil
from decimal import Decimal

import duckdb
import pytest

from heyrcg import checks, cli, config, constants, pipeline
from tests import helpers


@pytest.fixture
def incremental_warehouse(initial_warehouse):
    """Initial warehouse copy with the 2024-04-01 delta applied; yields (connection, summary)."""
    summary = pipeline.run_incremental(initial_warehouse, config.PipelineConfig(), "2024-04-01")
    yield initial_warehouse, summary


class TestIncrementalBookings:
    def test_incremental_booking_counts(self, incremental_warehouse):
        # Arrange
        _, summary = incremental_warehouse

        # Assert
        assert summary.counts["bookings_staged"] == 57
        assert summary.counts["bookings_inserted"] == 50
        assert summary.counts["bookings_updated"] == 6
        assert summary.counts["bookings_skipped_stale"] == 1
        assert summary.counts["bookings_skipped_unchanged"] == 0
        assert summary.counts["bookings_deduplicated"] == 3

    def test_updated_bookings(self, incremental_warehouse):
        # Arrange
        connection, _ = incremental_warehouse

        # Act
        updated_ids = connection.execute(
            "SELECT list(booking_id ORDER BY booking_id) FROM stg.merge_outcome WHERE merge_outcome = 'updated'"
        ).fetchone()[0]
        booking_0010 = connection.execute(
            "SELECT FBK.num_nights, CAST(DCO.calendar_date AS VARCHAR) FROM mart.fact_bookings AS FBK "
            "INNER JOIN mart.dim_date AS DCO ON DCO.date_key = FBK.check_out_date_key "
            "WHERE FBK.booking_id = 'BKG-00010'"
        ).fetchone()

        # Assert
        assert updated_ids == ["BKG-00002", "BKG-00003", "BKG-00006", "BKG-00010", "BKG-00011", "BKG-00013"]
        assert booking_0010 == (6, "2024-03-24")

    def test_stale_booking_not_applied(self, incremental_warehouse):
        # Arrange
        connection, _ = incremental_warehouse

        # Act
        booking_status = helpers.fetch_scalar(
            connection, "SELECT booking_status FROM mart.fact_bookings WHERE booking_id = 'BKG-00012'"
        )
        stale_keys = connection.execute(
            "SELECT list(business_key) FROM meta.dq_issue WHERE rule_code = 'stale_update'"
        ).fetchone()[0]

        # Assert
        assert booking_status == "checked_in"
        assert stale_keys == ["BKG-00012"]

    def test_bookings_watermark_after_delta(self, incremental_warehouse):
        # Arrange
        connection, _ = incremental_warehouse

        # Act
        watermarks = dict(
            connection.execute("SELECT source, CAST(watermark_at AS VARCHAR) FROM meta.watermark").fetchall()
        )

        # Assert
        assert watermarks["bookings"] == "2024-03-31 20:57:00"
        assert watermarks["pos_transactions"] == "2024-03-28 00:00:00"

    def test_march_revenue_change(self, incremental_warehouse):
        # Arrange
        connection, _ = incremental_warehouse

        # Act
        changes = dict(
            connection.execute(
                "SELECT AFT.hotel_name, AFT.room_revenue_idr_amount - BEF.room_revenue_idr_amount "
                "FROM meta.report_snapshot AS AFT "
                "INNER JOIN meta.report_snapshot AS BEF "
                "  ON BEF.hotel_name = AFT.hotel_name AND BEF.month_start_date = AFT.month_start_date "
                "WHERE AFT.snapshot_name = 'after_2024-04-01' AND BEF.snapshot_name = 'after_initial' "
                "  AND AFT.month_start_date = DATE '2024-03-01'"
            ).fetchall()
        )

        # Assert
        # Expected values computed independently from the CSVs: source totals after discount (no FX), split per night.
        assert changes == {
            "Alaya Ubud": Decimal("7264738.00"),
            "Bisma Eight": Decimal("-18164025.60"),
            "The Mulia Nusa Dua": Decimal("35360000.00"),
            "Katamama Resort": 0,
            "Komaneka Bisma": 0,
            "The Layar Seminyak": 0,
        }

    def test_reconciliation_balanced_after_merge(self, incremental_warehouse):
        # Arrange
        connection, _ = incremental_warehouse

        # Act
        rows = connection.execute(
            "SELECT source_table, num_raw, num_staged, num_rejected, num_deduplicated, is_balanced "
            "FROM meta.v_batch_reconciliation WHERE batch_id = '2024-04-01' ORDER BY source_table"
        ).fetchall()

        # Assert
        assert rows == [("bookings", 60, 57, 0, 3, True), ("customers", 18, 15, 0, 3, True)]

    def test_run_log_row(self, incremental_warehouse):
        # Arrange
        connection, _ = incremental_warehouse

        # Act
        run_log = connection.execute(
            "SELECT command, status, CAST(counts->>'bookings_inserted' AS INTEGER) FROM meta.run_log "
            "WHERE batch_id = '2024-04-01'"
        ).fetchall()

        # Assert
        assert run_log == [("incremental", "succeeded", 50)]


class TestIncrementalGuards:
    def test_batch_conflict_exit_code(self, initial_warehouse_path, tmp_path):
        # Arrange
        database_path = tmp_path / "conflict.duckdb"
        shutil.copyfile(initial_warehouse_path, database_path)
        assert cli.main(["incremental", "--batch", "2024-04-01", "--db", str(database_path)]) == 0
        changed_dir = tmp_path / "changed"
        changed_dir.mkdir()
        _write_delta_files(changed_dir, "2024-04-01", booking_rows=_read_delta_bookings()[:-1])
        connection = duckdb.connect(str(database_path))
        num_bookings_before = helpers.fetch_scalar(connection, "SELECT COUNT(*) FROM mart.fact_bookings")
        connection.close()

        # Act
        exit_code = cli.main(
            ["incremental", "--batch", "2024-04-01", "--delta-dir", str(changed_dir), "--db", str(database_path)]
        )

        # Assert
        connection = duckdb.connect(str(database_path))
        num_bookings_after = helpers.fetch_scalar(connection, "SELECT COUNT(*) FROM mart.fact_bookings")
        connection.close()
        assert exit_code == 2
        assert num_bookings_after == num_bookings_before

    def test_incremental_before_initial(self, tmp_path):
        # Arrange
        connection = duckdb.connect(str(tmp_path / "empty.duckdb"))

        # Act / Assert
        with pytest.raises(pipeline.InitialLoadMissingError, match="heyrcg initial"):
            pipeline.run_incremental(connection, config.PipelineConfig(), "2024-04-01")
        connection.close()
        assert cli.main(["incremental", "--batch", "2024-04-01", "--db", str(tmp_path / "empty2.duckdb")]) == 1

    def test_empty_delta_file(self, initial_warehouse, tmp_path):
        # Arrange
        _write_delta_files(tmp_path, "2024-04-02")

        # Act
        summary = pipeline.run_incremental(initial_warehouse, config.PipelineConfig(), "2024-04-02", tmp_path)

        # Assert
        watermarks = dict(
            initial_warehouse.execute("SELECT source, CAST(watermark_at AS VARCHAR) FROM meta.watermark").fetchall()
        )
        assert summary.counts["bookings_staged"] == 0
        assert summary.counts["bookings_inserted"] == 0
        assert watermarks["bookings"] == "2024-03-28 00:00:00"
        assert watermarks["customers"] == "2024-03-28 00:00:00"

    def test_new_hotel_in_delta(self, initial_warehouse, tmp_path):
        # Arrange
        new_booking = dict(_read_delta_bookings()[0])
        new_booking["BookingID"] = "BKG-20001"
        new_booking["hotel_name"] = "Brand New Hotel"
        new_booking["customer_id"] = "CUST00001"
        _write_delta_files(tmp_path, "2024-04-02", booking_rows=[new_booking])

        # Act
        pipeline.run_incremental(initial_warehouse, config.PipelineConfig(), "2024-04-02", tmp_path)

        # Assert
        row = initial_warehouse.execute(
            "SELECT DHO.hotel_id, DHO.hotel_name FROM mart.fact_bookings AS FBK "
            "INNER JOIN mart.dim_hotel AS DHO ON DHO.hotel_sk = FBK.hotel_sk WHERE FBK.booking_id = 'BKG-20001'"
        ).fetchone()
        assert row == ("brand_new_hotel", "Brand New Hotel")

    def test_rollback_on_check_failure(self, initial_warehouse, monkeypatch):
        # Arrange
        monkeypatch.setattr(
            checks,
            "find_check_failures",
            lambda connection: [checks.CheckFailure(check_name="planted", num_violations=1)],
        )

        # Act
        with pytest.raises(checks.CheckFailedError):
            pipeline.run_incremental(initial_warehouse, config.PipelineConfig(), "2024-04-01")

        # Assert
        num_bookings = helpers.fetch_scalar(initial_warehouse, "SELECT COUNT(*) FROM mart.fact_bookings")
        bookings_watermark = helpers.fetch_scalar(
            initial_warehouse, "SELECT CAST(watermark_at AS VARCHAR) FROM meta.watermark WHERE source = 'bookings'"
        )
        failed_runs = helpers.fetch_scalar(
            initial_warehouse, "SELECT COUNT(*) FROM meta.run_log WHERE batch_id = '2024-04-01' AND status = 'failed'"
        )
        assert num_bookings == 3200
        assert bookings_watermark == "2024-03-28 00:00:00"
        assert failed_runs == 1


def _write_delta_files(directory, batch_id, booking_rows=None, customer_rows=None):
    """Write delta CSVs for a batch from row dicts, or header-only files when rows are empty."""
    source_files = {
        "bookings": constants.DATA_DELTA_DIR / "delta_bookings_2024-04-01.csv",
        "customers": constants.DATA_DELTA_DIR / "delta_customers_2024-04-01.csv",
    }
    rows_by_entity = {"bookings": booking_rows or [], "customers": customer_rows or []}
    for entity, source_path in source_files.items():
        with source_path.open(newline="", encoding="utf-8") as source_file:
            header = next(csv.reader(source_file))
        target_path = directory / f"delta_{entity}_{batch_id}.csv"
        with target_path.open("w", newline="", encoding="utf-8") as target_file:
            writer = csv.DictWriter(target_file, fieldnames=header)
            writer.writeheader()
            writer.writerows(rows_by_entity[entity])


def _read_delta_bookings():
    with (constants.DATA_DELTA_DIR / "delta_bookings_2024-04-01.csv").open(newline="", encoding="utf-8") as delta_file:
        delta_rows = list(csv.DictReader(delta_file))
    return delta_rows
