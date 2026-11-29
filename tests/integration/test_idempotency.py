"""
Integration tests for idempotency, replay equivalence and `pipeline.rebuild`.

Fixtures (tests/conftest.py):
    initial_warehouse:       writable copy of the warehouse after run_initial
    initial_warehouse_path:  closed warehouse file after run_initial

Test Classes and Methods:
    TestRunTwice:
        - test_run_twice_identical:              All mart tables and dq_issue identical after run 1 and run 2
        - test_run_twice_counts:                 Run 2 inserts, updates, splits and re-keys nothing
        - test_audit_columns_unchanged_on_rerun: Pipeline updated_at untouched by the rerun
    TestReplayEquivalence:
        - test_replay_equivalence:               Same business result for reversed rows and for split batches
    TestRebuild:
        - test_rebuild_matches_incremental:      rebuild() from raw gives the incremental result
        - test_rebuild_from_batch_relands_file:  rebuild --from <batch> picks up a corrected file
        - test_cli_rebuild_exit_zero:            `heyrcg rebuild` returns 0
"""

import csv
import shutil

import duckdb
import pytest

from heyrcg import cli, config, constants, pipeline
from tests import helpers

MART_TABLES = ("dim_date", "dim_hotel", "dim_product", "dim_customer", "fact_bookings", "fact_pos_transactions")


class TestRunTwice:
    def test_run_twice_identical(self, initial_warehouse):
        # Arrange
        pipeline.run_incremental(initial_warehouse, config.PipelineConfig(), "2024-04-01")
        fingerprints_after_run_1 = _compute_all_fingerprints(initial_warehouse)

        # Act
        pipeline.run_incremental(initial_warehouse, config.PipelineConfig(), "2024-04-01")

        # Assert
        assert _compute_all_fingerprints(initial_warehouse) == fingerprints_after_run_1

    def test_run_twice_counts(self, initial_warehouse):
        # Arrange
        pipeline.run_incremental(initial_warehouse, config.PipelineConfig(), "2024-04-01")

        # Act
        summary = pipeline.run_incremental(initial_warehouse, config.PipelineConfig(), "2024-04-01")

        # Assert
        assert summary.counts["bookings_inserted"] == 0
        assert summary.counts["bookings_updated"] == 0
        assert summary.counts["bookings_skipped_stale"] == 1
        assert summary.counts["bookings_skipped_unchanged"] == 56
        assert summary.counts["customers_versions_inserted"] == 0
        assert summary.counts["customers_versions_closed"] == 0
        assert summary.counts["customers_new"] == 0
        assert summary.counts["late_events"] == 0
        assert summary.counts["facts_rekeyed"] == 0

    def test_audit_columns_unchanged_on_rerun(self, initial_warehouse):
        # Arrange
        pipeline.run_incremental(initial_warehouse, config.PipelineConfig(), "2024-04-01")
        audit_after_run_1 = initial_warehouse.execute(
            "SELECT (SELECT max(updated_at) FROM mart.fact_bookings), (SELECT max(updated_at) FROM mart.dim_customer)"
        ).fetchone()

        # Act
        pipeline.run_incremental(initial_warehouse, config.PipelineConfig(), "2024-04-01")

        # Assert
        audit_after_run_2 = initial_warehouse.execute(
            "SELECT (SELECT max(updated_at) FROM mart.fact_bookings), (SELECT max(updated_at) FROM mart.dim_customer)"
        ).fetchone()
        assert audit_after_run_2 == audit_after_run_1


class TestReplayEquivalence:
    @pytest.mark.parametrize("delivery", ["reversed", "two_batches", "two_batches_late_first"])
    def test_replay_equivalence(self, initial_warehouse_path, tmp_path, delivery):
        # Arrange
        reference_dir = tmp_path / "reference"
        reference_dir.mkdir()
        reference_connection = helpers.open_warehouse_copy(initial_warehouse_path, reference_dir)
        pipeline.run_incremental(reference_connection, config.PipelineConfig(), "2024-04-01")
        reference_state = _fetch_business_state(reference_connection)
        reference_connection.close()
        delivery_dir = tmp_path / "delivery"
        delivery_dir.mkdir()
        batch_ids = _plan_delivery(delivery, delivery_dir)
        connection = helpers.open_warehouse_copy(initial_warehouse_path, delivery_dir)

        # Act
        for batch_id in batch_ids:
            pipeline.run_incremental(connection, config.PipelineConfig(), batch_id, delivery_dir)

        # Assert
        delivered_state = _fetch_business_state(connection)
        connection.close()
        assert delivered_state["customers"] == reference_state["customers"]
        assert delivered_state["bookings"] == reference_state["bookings"]
        assert delivered_state["pos"] == reference_state["pos"]


class TestRebuild:
    def test_rebuild_matches_incremental(self, initial_warehouse):
        # Arrange
        pipeline.run_incremental(initial_warehouse, config.PipelineConfig(), "2024-04-01")
        incremental_state = _fetch_business_state(initial_warehouse)

        # Act
        summaries = pipeline.rebuild(initial_warehouse, config.PipelineConfig())

        # Assert
        assert [summary.batch_id for summary in summaries] == ["initial", "2024-04-01"]
        assert _fetch_business_state(initial_warehouse) == incremental_state

    def test_rebuild_from_batch_relands_file(self, initial_warehouse, tmp_path):
        # Arrange
        pipeline.run_incremental(initial_warehouse, config.PipelineConfig(), "2024-04-01")
        header, booking_rows = _read_delta_rows("bookings")
        customer_header, customer_rows = _read_delta_rows("customers")
        corrected_rows = [row for row in booking_rows if row["BookingID"] != "BKG-10001"]
        _write_batch(
            tmp_path,
            "2024-04-01",
            {"bookings": (header, corrected_rows), "customers": (customer_header, customer_rows)},
        )

        # Act
        pipeline.rebuild(initial_warehouse, config.PipelineConfig(), "2024-04-01", tmp_path)

        # Assert
        num_bkg_10001 = helpers.fetch_scalar(
            initial_warehouse, "SELECT COUNT(*) FROM mart.fact_bookings WHERE booking_id = 'BKG-10001'"
        )
        num_bookings = helpers.fetch_scalar(initial_warehouse, "SELECT COUNT(*) FROM mart.fact_bookings")
        assert num_bkg_10001 == 0
        assert num_bookings == 3249

    def test_cli_rebuild_exit_zero(self, initial_warehouse_path, tmp_path):
        # Arrange
        database_path = tmp_path / "rebuild.duckdb"
        shutil.copyfile(initial_warehouse_path, database_path)
        assert cli.main(["incremental", "--batch", "2024-04-01", "--db", str(database_path)]) == 0

        # Act
        exit_code = cli.main(["rebuild", "--db", str(database_path)])

        # Assert
        connection = duckdb.connect(str(database_path))
        num_bookings = helpers.fetch_scalar(connection, "SELECT COUNT(*) FROM mart.fact_bookings")
        connection.close()
        assert exit_code == 0
        assert num_bookings == 3250


def _compute_all_fingerprints(connection):
    fingerprints = {
        table_name: pipeline.compute_table_fingerprint(connection, f"mart.{table_name}") for table_name in MART_TABLES
    }
    fingerprints["dq_issue"] = pipeline.compute_table_fingerprint(connection, "meta.dq_issue", ("created_at",))
    return fingerprints


def _fetch_business_state(connection):
    """Rows that must match across delivery orders: no surrogate key values, audit times or batch ids."""
    customer_rows = connection.execute(
        "SELECT customer_id, loyalty_tier, CAST(valid_from AS VARCHAR), CAST(valid_to AS VARCHAR), is_current, "
        "version_no, is_inferred, full_name, email, phone, city, nationality, joined_date "
        "FROM mart.dim_customer ORDER BY customer_id, valid_from"
    ).fetchall()
    booking_rows = connection.execute(
        "SELECT FBK.booking_id, DCU.customer_id, CAST(DCU.valid_from AS VARCHAR), DHO.hotel_id, FBK.booking_status, "
        "FBK.num_nights, FBK.booking_value_idr_amount, FBK.revenue_idr_amount, LST.row_hash "
        "FROM mart.fact_bookings AS FBK "
        "INNER JOIN meta.fact_bookings_load_state AS LST ON LST.booking_id = FBK.booking_id "
        "INNER JOIN mart.dim_customer AS DCU ON DCU.customer_sk = FBK.customer_sk "
        "INNER JOIN mart.dim_hotel AS DHO ON DHO.hotel_sk = FBK.hotel_sk ORDER BY FBK.booking_id"
    ).fetchall()
    pos_rows = connection.execute(
        "SELECT FPT.pos_transaction_id, DCU.customer_id, CAST(DCU.valid_from AS VARCHAR), PLS.row_hash "
        "FROM mart.fact_pos_transactions AS FPT "
        "INNER JOIN meta.fact_pos_load_state AS PLS ON PLS.pos_transaction_id = FPT.pos_transaction_id "
        "INNER JOIN mart.dim_customer AS DCU ON DCU.customer_sk = FPT.customer_sk ORDER BY FPT.pos_transaction_id"
    ).fetchall()
    business_state = {"customers": customer_rows, "bookings": booking_rows, "pos": pos_rows}
    return business_state


def _read_delta_rows(entity):
    source_path = constants.DATA_DELTA_DIR / f"delta_{entity}_2024-04-01.csv"
    with source_path.open(newline="", encoding="utf-8") as source_file:
        reader = csv.DictReader(source_file)
        delta_rows = list(reader)
        header = reader.fieldnames
    return header, delta_rows


def _write_batch(directory, batch_id, rows_by_entity):
    for entity, (header, rows) in rows_by_entity.items():
        with (directory / f"delta_{entity}_{batch_id}.csv").open("w", newline="", encoding="utf-8") as target_file:
            writer = csv.DictWriter(target_file, fieldnames=header)
            writer.writeheader()
            writer.writerows(rows)


def _plan_delivery(delivery, directory):
    """Write the 2024-04-01 delta rows as batches for one delivery shape; return batch ids in apply order."""
    split_at = "2024-03-30 00:00:00"
    entities = ("bookings", "customers")
    delta = {entity: _read_delta_rows(entity) for entity in entities}
    if delivery == "reversed":
        _write_batch(
            directory, "2024-04-01", {entity: (header, rows[::-1]) for entity, (header, rows) in delta.items()}
        )
        return ["2024-04-01"]
    early = {
        entity: (header, [row for row in rows if row["updated_at"] < split_at])
        for entity, (header, rows) in delta.items()
    }
    late = {
        entity: (header, [row for row in rows if row["updated_at"] >= split_at])
        for entity, (header, rows) in delta.items()
    }
    _write_batch(directory, "2024-04-01a", early)
    _write_batch(directory, "2024-04-01b", late)
    if delivery == "two_batches_late_first":
        return ["2024-04-01b", "2024-04-01a"]
    return ["2024-04-01a", "2024-04-01b"]
