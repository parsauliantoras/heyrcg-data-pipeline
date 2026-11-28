"""
Regression tests for the findings of the final whole-branch and standards reviews.

Fixtures (tests/conftest.py):
    initial_warehouse:       writable copy of the warehouse after run_initial
    initial_warehouse_path:  closed warehouse file after run_initial

Test Classes and Methods:
    TestBookingMergeHardening:
        - test_late_booking_after_same_content_resend: an older late row never overwrites a newer resend
        - test_row_hash_distinguishes_null_positions:  moving a value between two columns is a change
        - test_newer_rejected_row_does_not_hide_valid_row: a bad newer row does not drop the valid one
        - test_booking_amount_thousands_separator:     "1,000,000" parses like POS amounts do
        - test_booking_outside_dim_date_range:         a 2025 stay does not fail the batch
    TestKeysAndRekey:
        - test_hotel_id_unicode_names_distinct:        non-ASCII hotel names keep separate keys
        - test_rekey_uses_checkin_when_created_missing: same as-of date for lookup and re-key
    TestOperatorErrors:
        - test_incremental_missing_batch_files_raises: no files for a batch id -> error, exit 1
        - test_incremental_non_date_batch_rejected:    batch id must start with YYYY-MM-DD, exit 1
        - test_rebuild_from_missing_files_raises:      rebuild --from with no files -> error
        - test_cli_check_detects_current_mismatch:     `heyrcg check` on a fresh session still fails a bad row
        - test_reconciliation_shows_all_rejected_batch: a batch with every row rejected is still reported
    TestVerifierFindings:
        - test_merge_actions_come_from_returning:      run_log and stg.merge_actions hold what the MERGE did
        - test_dim_customer_text_never_null:           text attributes are 'Unknown', never NULL
        - test_unmapped_payment_method_flagged:        an unknown payment spelling writes a dq_issue
        - test_new_entity_file_in_applied_batch_refused: adding a file to an applied batch is a conflict
    TestDiscountBasis:
        - test_resent_raw_booking_keeps_discount:      an unchanged resend of a raw booking stays discounted
        - test_resent_booking_with_new_discount_trusted: a resend with a new discount is the source's net value
    TestFailureSafety:
        - test_failed_initial_keeps_previous_warehouse: a failed re-run of initial changes nothing
        - test_rebuild_failure_writes_failed_run_log:  rebuild logs a failed run
"""

import csv
import shutil
from decimal import Decimal

import duckdb
import pytest

from heyrcg import checks, cli, config, constants, pipeline
from tests import helpers

BASE_BOOKING = {
    "BookingID": "BKG-40001",
    "hotel_name": "Alaya Ubud",
    "RoomType": "Suite",
    "customer_id": "CUST00017",
    "CheckInDate": "2024-04-20",
    "check_out_date": "2024-04-22",
    "nights": "2",
    "booking_status": "confirmed",
    "channel": "OTA",
    "BookingSource": "Agoda",
    "RatePerNight": "100000",
    "Currency": "IDR",
    "TotalRevenue_IDR": "200000",
    "created_at": "2024-04-01",
    "updated_at": "2024-04-01 10:00:00",
}


class TestBookingMergeHardening:
    def test_late_booking_after_same_content_resend(self, initial_warehouse, tmp_path):
        # Arrange
        _apply(initial_warehouse, tmp_path, "2024-04-02", [_booking()])
        _apply(initial_warehouse, tmp_path, "2024-04-03", [_booking(updated_at="2024-04-03 10:00:00")])

        # Act
        _apply(
            initial_warehouse,
            tmp_path,
            "2024-04-04",
            [_booking(RatePerNight="999999", TotalRevenue_IDR="1999998", updated_at="2024-04-02 10:00:00")],
        )

        # Assert
        row = initial_warehouse.execute(
            "SELECT FBK.rate_per_night_amount, CAST(LST.source_updated_at AS VARCHAR) FROM mart.fact_bookings AS FBK "
            "INNER JOIN meta.fact_bookings_load_state AS LST ON LST.booking_id = FBK.booking_id "
            "WHERE FBK.booking_id = 'BKG-40001'"
        ).fetchone()
        assert row == (100000, "2024-04-03 10:00:00")

    def test_row_hash_distinguishes_null_positions(self, initial_warehouse, tmp_path):
        # Arrange
        _apply(initial_warehouse, tmp_path, "2024-04-02", [_booking(channel="", BookingSource="Agoda")])

        # Act
        summary = _apply(
            initial_warehouse,
            tmp_path,
            "2024-04-03",
            [_booking(channel="Agoda", BookingSource="", updated_at="2024-04-03 10:00:00")],
        )

        # Assert
        row = initial_warehouse.execute(
            "SELECT channel, booking_source FROM mart.fact_bookings WHERE booking_id = 'BKG-40001'"
        ).fetchone()
        assert summary.counts["bookings_updated"] == 1
        assert row == ("Agoda", None)

    def test_newer_rejected_row_does_not_hide_valid_row(self, initial_warehouse, tmp_path):
        # Act
        _apply(
            initial_warehouse,
            tmp_path,
            "2024-04-02",
            [_booking(), _booking(CheckInDate="garbage", updated_at="2024-04-02 10:00:00")],
        )

        # Assert
        num_facts = helpers.fetch_scalar(
            initial_warehouse, "SELECT COUNT(*) FROM mart.fact_bookings WHERE booking_id = 'BKG-40001'"
        )
        reconciliation = initial_warehouse.execute(
            "SELECT num_raw, num_staged, num_rejected, num_deduplicated, is_balanced "
            "FROM meta.v_batch_reconciliation WHERE batch_id = '2024-04-02' AND source_table = 'bookings'"
        ).fetchone()
        assert num_facts == 1
        assert reconciliation == (2, 1, 1, 0, True)

    def test_booking_amount_thousands_separator(self, initial_warehouse, tmp_path):
        # Act
        _apply(
            initial_warehouse,
            tmp_path,
            "2024-04-02",
            [_booking(RatePerNight="1,000,000", TotalRevenue_IDR="2,000,000.0")],
        )

        # Assert
        row = initial_warehouse.execute(
            "SELECT rate_per_night_amount, revenue_idr_amount FROM mart.fact_bookings WHERE booking_id = 'BKG-40001'"
        ).fetchone()
        assert row == (1000000, 2000000)

    def test_booking_outside_dim_date_range(self, initial_warehouse, tmp_path):
        # Act
        _apply(
            initial_warehouse,
            tmp_path,
            "2024-04-02",
            [_booking(CheckInDate="2025-06-01", check_out_date="2025-06-03", created_at="2025-01-15")],
        )

        # Assert
        row = initial_warehouse.execute(
            "SELECT check_in_date_key, created_date_key FROM mart.fact_bookings WHERE booking_id = 'BKG-40001'"
        ).fetchone()
        assert row == (20250601, 20250115)


class TestKeysAndRekey:
    def test_hotel_id_unicode_names_distinct(self, initial_warehouse, tmp_path):
        # Act
        _apply(
            initial_warehouse,
            tmp_path,
            "2024-04-02",
            [
                _booking(BookingID="BKG-40011", hotel_name="ホテル東京"),
                _booking(BookingID="BKG-40012", hotel_name="ホテル大阪"),
                _booking(BookingID="BKG-40013", hotel_name="Hôtel Ünïque, Ubud"),
            ],
        )

        # Assert
        rows = initial_warehouse.execute(
            "SELECT FBK.booking_id, DHO.hotel_name FROM mart.fact_bookings AS FBK "
            "INNER JOIN mart.dim_hotel AS DHO ON DHO.hotel_sk = FBK.hotel_sk "
            "WHERE FBK.booking_id IN ('BKG-40011', 'BKG-40012', 'BKG-40013') ORDER BY FBK.booking_id"
        ).fetchall()
        assert rows == [("BKG-40011", "ホテル東京"), ("BKG-40012", "ホテル大阪"), ("BKG-40013", "Hôtel Ünïque, Ubud")]

    def test_rekey_uses_checkin_when_created_missing(self, initial_warehouse, tmp_path):
        # Arrange
        _apply(
            initial_warehouse,
            tmp_path,
            "2024-04-02",
            [_booking(created_at="", CheckInDate="2024-04-16", check_out_date="2024-04-18")],
        )
        customer_row = {
            "customer_id": "CUST00017",
            "full_name": "Customer 17",
            "email": "customer.17@hotmail.com",
            "phone": "08863220368",
            "city": "Sydney",
            "nationality": "Australian",
            "loyalty_tier": "Platinum",
            "joined_date": "2020-11-05",
            "updated_at": "2024-04-10 00:00:00",
        }

        # Act
        _apply(initial_warehouse, tmp_path, "2024-04-11", customer_rows=[customer_row])

        # Assert
        tier = helpers.fetch_scalar(
            initial_warehouse,
            "SELECT DCU.loyalty_tier FROM mart.fact_bookings AS FBK "
            "INNER JOIN mart.dim_customer AS DCU ON DCU.customer_sk = FBK.customer_sk "
            "WHERE FBK.booking_id = 'BKG-40001'",
        )
        assert tier == "Platinum"


class TestOperatorErrors:
    def test_incremental_missing_batch_files_raises(self, initial_warehouse, initial_warehouse_path, tmp_path):
        # Act / Assert
        with pytest.raises(FileNotFoundError, match="2024-04-09"):
            pipeline.run_incremental(initial_warehouse, config.PipelineConfig(), "2024-04-09")
        database_path = tmp_path / "missing.duckdb"
        shutil.copyfile(initial_warehouse_path, database_path)
        assert cli.main(["incremental", "--batch", "2024-04-09", "--db", str(database_path)]) == 1

    def test_incremental_non_date_batch_rejected(self, initial_warehouse, initial_warehouse_path, tmp_path):
        # Act / Assert
        with pytest.raises(ValueError, match="YYYY-MM-DD"):
            pipeline.run_incremental(initial_warehouse, config.PipelineConfig(), "rerun-A")
        database_path = tmp_path / "bad_id.duckdb"
        shutil.copyfile(initial_warehouse_path, database_path)
        assert cli.main(["incremental", "--batch", "2024-0401", "--db", str(database_path)]) == 1

    def test_rebuild_from_missing_files_raises(self, initial_warehouse, tmp_path):
        # Arrange
        pipeline.run_incremental(initial_warehouse, config.PipelineConfig(), "2024-04-01")

        # Act / Assert
        with pytest.raises(FileNotFoundError, match="2024-04-01"):
            pipeline.rebuild(initial_warehouse, config.PipelineConfig(), "2024-04-01", tmp_path)

    def test_cli_check_detects_current_mismatch(self, initial_warehouse_path, tmp_path):
        # Arrange
        database_path = tmp_path / "check.duckdb"
        shutil.copyfile(initial_warehouse_path, database_path)
        connection = duckdb.connect(str(database_path))
        connection.execute(
            "UPDATE mart.dim_customer SET valid_to = TIMESTAMP '2025-01-01' WHERE customer_id = 'CUST00001'"
        )
        connection.close()

        # Act
        exit_code = cli.main(["check", "--db", str(database_path)])

        # Assert
        assert exit_code == 1

    def test_reconciliation_shows_all_rejected_batch(self, initial_warehouse, tmp_path):
        # Act
        _apply(initial_warehouse, tmp_path, "2024-04-02", [_booking(BookingID="")])

        # Assert
        row = initial_warehouse.execute(
            "SELECT num_raw, num_staged, num_rejected, is_balanced FROM meta.v_batch_reconciliation "
            "WHERE batch_id = '2024-04-02' AND source_table = 'bookings'"
        ).fetchone()
        assert row == (1, 0, 1, True)


class TestVerifierFindings:
    def test_merge_actions_come_from_returning(self, initial_warehouse):
        # Act
        summary = pipeline.run_incremental(initial_warehouse, config.PipelineConfig(), "2024-04-01")

        # Assert
        actions = dict(
            initial_warehouse.execute(
                "SELECT merge_action, COUNT(*) FROM stg.merge_actions GROUP BY merge_action"
            ).fetchall()
        )
        assert actions == {"INSERT": 50, "UPDATE": 6}
        assert summary.counts["bookings_merge_inserts"] == 50
        assert summary.counts["bookings_merge_updates"] == 6

    def test_dim_customer_text_never_null(self, initial_warehouse):
        # Arrange
        pipeline.run_incremental(initial_warehouse, config.PipelineConfig(), "2024-04-01")

        # Act
        row = initial_warehouse.execute(
            "SELECT COUNT(*) FILTER (WHERE full_name IS NULL OR email IS NULL OR phone IS NULL OR city IS NULL "
            "OR nationality IS NULL) FROM mart.dim_customer"
        ).fetchone()
        unknown_member = initial_warehouse.execute(
            "SELECT full_name, city FROM mart.dim_customer WHERE customer_sk = -1"
        ).fetchone()

        # Assert
        assert row == (0,)
        assert unknown_member == ("Unknown", "Unknown")

    def test_unmapped_payment_method_flagged(self, initial_warehouse, tmp_path):
        # Arrange
        _write_batch(tmp_path, "2024-04-02")
        pos_header = (
            "pos_transaction_id,outlet_name,hotel_name,transaction_date,customer_id,item_name,"
            "category,quantity,unit_price,total_amount,payment_method,staff_id"
        )
        (tmp_path / "delta_pos_transactions_2024-04-02.csv").write_text(
            pos_header
            + "\nPOS-900001,Alaya Cafe,Alaya Ubud,2024-04-02,CUST00017,Coffee,Beverage,1,45000,45000,Bitcoin,S1\n",
            encoding="utf-8",
        )

        # Act
        pipeline.run_incremental(initial_warehouse, config.PipelineConfig(), "2024-04-02", tmp_path)

        # Assert
        num_flagged = helpers.fetch_scalar(
            initial_warehouse,
            "SELECT COUNT(*) FROM meta.dq_issue "
            "WHERE rule_code = 'unmapped_payment_method' AND business_key = 'POS-900001'",
        )
        assert num_flagged == 1

    def test_new_entity_file_in_applied_batch_refused(self, initial_warehouse, tmp_path):
        # Arrange
        _apply(initial_warehouse, tmp_path, "2024-04-02", [_booking()])
        pos_header = (
            "pos_transaction_id,outlet_name,hotel_name,transaction_date,customer_id,item_name,"
            "category,quantity,unit_price,total_amount,payment_method,staff_id"
        )
        (tmp_path / "delta_pos_transactions_2024-04-02.csv").write_text(pos_header + "\n", encoding="utf-8")

        # Act / Assert
        with pytest.raises(pipeline.BatchConflictError, match="pos_transactions"):
            pipeline.run_incremental(initial_warehouse, config.PipelineConfig(), "2024-04-02", tmp_path)


class TestDiscountBasis:
    def test_resent_raw_booking_keeps_discount(self, initial_warehouse, tmp_path):
        # Arrange
        raw_row = _read_raw_booking("BKG-00002")
        revenue_before = helpers.fetch_scalar(
            initial_warehouse, "SELECT booking_value_idr_amount FROM mart.fact_bookings WHERE booking_id = 'BKG-00002'"
        )

        # Act
        _apply(initial_warehouse, tmp_path, "2024-04-02", [{**raw_row, "updated_at": "2024-04-02 10:00:00"}])

        # Assert
        row = initial_warehouse.execute(
            "SELECT FBK.booking_value_idr_amount, LST.is_discount_in_source_total FROM mart.fact_bookings AS FBK "
            "INNER JOIN meta.fact_bookings_load_state AS LST ON LST.booking_id = FBK.booking_id "
            "WHERE FBK.booking_id = 'BKG-00002'"
        ).fetchone()
        assert revenue_before == Decimal("25364025.60")
        assert row == (Decimal("25364025.60"), False)

    def test_resent_booking_with_new_discount_trusted(self, initial_warehouse, tmp_path):
        # Arrange
        raw_row = _read_raw_booking("BKG-00002")
        resent_row = {
            **raw_row,
            "discount_pct": "0.1",
            "TotalRevenue_IDR": "23533632.0",
            "updated_at": "2024-04-02 10:00:00",
        }

        # Act
        _apply(initial_warehouse, tmp_path, "2024-04-02", [resent_row])

        # Assert
        row = initial_warehouse.execute(
            "SELECT FBK.booking_value_idr_amount, LST.is_discount_in_source_total FROM mart.fact_bookings AS FBK "
            "INNER JOIN meta.fact_bookings_load_state AS LST ON LST.booking_id = FBK.booking_id "
            "WHERE FBK.booking_id = 'BKG-00002'"
        ).fetchone()
        assert row == (Decimal("23533632.00"), True)


class TestFailureSafety:
    def test_failed_initial_keeps_previous_warehouse(self, initial_warehouse, monkeypatch):
        # Arrange
        monkeypatch.setattr(
            checks,
            "find_check_failures",
            lambda connection: [checks.CheckFailure(check_name="planted", num_violations=1)],
        )

        # Act
        with pytest.raises(checks.CheckFailedError):
            pipeline.run_initial(initial_warehouse, config.PipelineConfig())

        # Assert
        num_bookings = helpers.fetch_scalar(initial_warehouse, "SELECT COUNT(*) FROM mart.fact_bookings")
        assert num_bookings == 3200

    def test_rebuild_failure_writes_failed_run_log(self, initial_warehouse, monkeypatch):
        # Arrange
        monkeypatch.setattr(
            checks,
            "find_check_failures",
            lambda connection: [checks.CheckFailure(check_name="planted", num_violations=1)],
        )

        # Act
        with pytest.raises(checks.CheckFailedError):
            pipeline.rebuild(initial_warehouse, config.PipelineConfig())

        # Assert
        num_failed = helpers.fetch_scalar(
            initial_warehouse, "SELECT COUNT(*) FROM meta.run_log WHERE command = 'rebuild' AND status = 'failed'"
        )
        assert num_failed == 1


def _write_batch(directory, batch_id, booking_rows=(), customer_rows=()):
    """Write delta files for one batch; an entity with no rows gets a header-only file."""
    rows_by_entity = {"bookings": list(booking_rows), "customers": list(customer_rows)}
    for entity, rows in rows_by_entity.items():
        source_path = constants.DATA_DELTA_DIR / f"delta_{entity}_2024-04-01.csv"
        with source_path.open(newline="", encoding="utf-8") as source_file:
            header = next(csv.reader(source_file))
        with (directory / f"delta_{entity}_{batch_id}.csv").open("w", newline="", encoding="utf-8") as target_file:
            writer = csv.DictWriter(target_file, fieldnames=header, restval="")
            writer.writeheader()
            writer.writerows(rows)


def _apply(connection, directory, batch_id, booking_rows=(), customer_rows=()):
    _write_batch(directory, batch_id, booking_rows, customer_rows)
    summary = pipeline.run_incremental(connection, config.PipelineConfig(), batch_id, directory)
    return summary


def _booking(**overrides):
    booking_row = {**BASE_BOOKING, **overrides}
    return booking_row


def _read_raw_booking(booking_id):
    with (constants.DATA_INITIAL_DIR / "raw_bookings.csv").open(newline="", encoding="utf-8") as raw_file:
        matching_rows = [row for row in csv.DictReader(raw_file) if row["BookingID"] == booking_id]
    raw_row = matching_rows[0]
    return raw_row
