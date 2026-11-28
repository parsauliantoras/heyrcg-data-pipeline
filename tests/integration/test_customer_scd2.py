"""
Integration tests for the customer SCD2 split rule and fact re-key (sql/40_incremental/02, 06).

Fixtures:
    delta_applied:        initial warehouse copy with the 2024-04-01 delta applied; yields (connection, summary)
    scenario_batches:     YAML scenarios in tests/mocks/data/scenarios/late_file_fixtures.yaml

Test Classes and Methods:
    TestScd2Delta:
        - test_scd2_counts_delta:                 7 closed, 8 inserted, 6 new, 2 SCD1-only, 1 no-op
        - test_cust00006_three_versions:          Silver -> Gold -> Platinum with exact valid_from
        - test_cust00010_two_versions:            Gold -> Platinum; 03-28 Gold row is a no-op
        - test_cust00001_unknown_to_bronze:       Unknown -> Bronze opens a version
        - test_scd1_only_updates:                 CUST00011 phone and CUST00002 email, one version each
        - test_orphan_booking_on_inferred_member: BKG-10047 on inferred CUST19999; orphan set exactly {BKG-10047}
        - test_new_customer_bookings_not_inferred: BKG-10041..10046 on real CUST10001..10006
        - test_customers_watermark_after_delta:   Customers watermark 2024-03-31 18:10
    TestScd2LateFiles:
        - test_late_file_split:                   Later file first, earlier file second -> split + re-key + newer phone
        - test_late_file_matches_in_order:        Same result as applying the files in order
        - test_late_file_extend_backward:         Late event equal to next tier extends that version
        - test_a_b_a_in_one_version:              Gold -> Silver -> Gold inside one version keeps both splits
        - test_same_timestamp_conflict_quarantined: Two tiers at one timestamp -> no change, dq row
        - test_inferred_member_upgraded:          Real CUST19999 fills the inferred row in place
"""

import csv

import pytest

from heyrcg import config, constants, pipeline
from tests.mocks.mock_data_factory import MockDataFactory

SCENARIO_PATH = constants.PROJECT_DIR / "tests" / "mocks" / "data" / "scenarios" / "late_file_fixtures.yaml"


def _fetch_scalar(connection, sql_text, parameters=None):
    row = connection.execute(sql_text, parameters or []).fetchone()
    return row[0]


def _fetch_versions(connection, customer_id):
    rows = connection.execute(
        "SELECT loyalty_tier, CAST(valid_from AS VARCHAR), is_current FROM mart.dim_customer "
        "WHERE customer_id = ? ORDER BY valid_from",
        [customer_id],
    ).fetchall()
    return rows


def _fetch_booking_tier(connection, booking_created_date, customer_id):
    tier = _fetch_scalar(
        connection,
        "SELECT DCU.loyalty_tier FROM mart.fact_bookings AS FBK "
        "INNER JOIN mart.dim_customer AS DCU ON DCU.customer_sk = FBK.customer_sk "
        "WHERE DCU.customer_id = ? AND CAST(FBK.booking_created_at AS DATE) = CAST(? AS DATE)",
        [customer_id, booking_created_date],
    )
    return tier


def _write_customer_batch(directory, batch_id, customer_rows, booking_rows):
    """Write delta_customers and delta_bookings files for one batch (bookings may be empty)."""
    for entity in ("customers", "bookings"):
        source_path = constants.DATA_DELTA_DIR / f"delta_{entity}_2024-04-01.csv"
        with source_path.open(newline="", encoding="utf-8") as source_file:
            header = next(csv.reader(source_file))
        rows = customer_rows if entity == "customers" else booking_rows
        with (directory / f"delta_{entity}_{batch_id}.csv").open("w", newline="", encoding="utf-8") as target_file:
            writer = csv.DictWriter(target_file, fieldnames=header, restval="")
            writer.writeheader()
            writer.writerows(rows)


def _apply_scenario(connection, directory, batches, batch_order=None):
    batches_by_id = {batch["batch_id"]: batch for batch in batches}
    ordered_ids = batch_order or [batch["batch_id"] for batch in batches]
    summaries = []
    for batch_id in ordered_ids:
        batch = batches_by_id[batch_id]
        _write_customer_batch(directory, batch_id, batch["customers"], batch.get("bookings", []))
        summaries.append(pipeline.run_incremental(connection, config.PipelineConfig(), batch_id, directory))
    return summaries


@pytest.fixture
def delta_applied(initial_warehouse):
    summary = pipeline.run_incremental(initial_warehouse, config.PipelineConfig(), "2024-04-01")
    yield initial_warehouse, summary


class TestScd2Delta:
    def test_scd2_counts_delta(self, delta_applied):
        # Arrange
        _, summary = delta_applied

        # Assert
        assert summary.counts["customers_versions_closed"] == 7
        assert summary.counts["customers_versions_inserted"] == 8
        assert summary.counts["customers_new"] == 6
        assert summary.counts["customers_scd1_updated"] == 2
        assert summary.counts["customers_noop"] == 1
        assert summary.counts["late_events"] == 0

    def test_cust00006_three_versions(self, delta_applied):
        # Arrange
        connection, _ = delta_applied

        # Act
        versions = _fetch_versions(connection, "CUST00006")

        # Assert
        assert versions == [
            ("Silver", "1900-01-01 00:00:00", False),
            ("Gold", "2024-03-30 10:30:00", False),
            ("Platinum", "2024-03-31 18:10:00", True),
        ]

    def test_cust00010_two_versions(self, delta_applied):
        # Arrange
        connection, _ = delta_applied

        # Act
        versions = _fetch_versions(connection, "CUST00010")

        # Assert
        assert versions == [("Gold", "1900-01-01 00:00:00", False), ("Platinum", "2024-03-31 11:30:00", True)]

    def test_cust00001_unknown_to_bronze(self, delta_applied):
        # Arrange
        connection, _ = delta_applied

        # Act
        tiers = [version[0] for version in _fetch_versions(connection, "CUST00001")]

        # Assert
        assert tiers == ["Unknown", "Bronze"]

    def test_scd1_only_updates(self, delta_applied):
        # Arrange
        connection, _ = delta_applied

        # Act
        cust_0011 = connection.execute(
            "SELECT COUNT(*), list(DISTINCT phone) FROM mart.dim_customer WHERE customer_id = 'CUST00011'"
        ).fetchone()
        cust_0002 = connection.execute(
            "SELECT COUNT(*), list(DISTINCT email) FROM mart.dim_customer WHERE customer_id = 'CUST00002'"
        ).fetchone()

        # Assert
        assert cust_0011 == (1, ["08134455667"])
        assert cust_0002 == (1, ["customer.2@hotmail.com"])

    def test_orphan_booking_on_inferred_member(self, delta_applied):
        # Arrange
        connection, _ = delta_applied

        # Act
        orphan_row = connection.execute(
            "SELECT DCU.customer_id, DCU.is_inferred FROM mart.fact_bookings AS FBK "
            "INNER JOIN mart.dim_customer AS DCU ON DCU.customer_sk = FBK.customer_sk WHERE FBK.booking_id = 'BKG-10047'"
        ).fetchone()
        orphan_keys = connection.execute(
            "SELECT list(business_key) FROM meta.dq_issue WHERE rule_code = 'orphan_customer_id' AND batch_id = '2024-04-01'"
        ).fetchone()[0]

        # Assert
        assert orphan_row == ("CUST19999", True)
        assert orphan_keys == ["BKG-10047"]

    def test_new_customer_bookings_not_inferred(self, delta_applied):
        # Arrange
        connection, _ = delta_applied

        # Act
        rows = connection.execute(
            "SELECT FBK.booking_id, DCU.customer_id, DCU.is_inferred FROM mart.fact_bookings AS FBK "
            "INNER JOIN mart.dim_customer AS DCU ON DCU.customer_sk = FBK.customer_sk "
            "WHERE FBK.booking_id BETWEEN 'BKG-10041' AND 'BKG-10046' ORDER BY FBK.booking_id"
        ).fetchall()

        # Assert
        assert [row[1] for row in rows] == [f"CUST1000{number}" for number in range(1, 7)]
        assert not any(row[2] for row in rows)

    def test_customers_watermark_after_delta(self, delta_applied):
        # Arrange
        connection, _ = delta_applied

        # Act
        watermark = _fetch_scalar(
            connection, "SELECT CAST(watermark_at AS VARCHAR) FROM meta.watermark WHERE source = 'customers'"
        )

        # Assert
        assert watermark == "2024-03-31 18:10:00"


class TestScd2LateFiles:
    def test_late_file_split(self, delta_applied, tmp_path):
        # Arrange
        connection, _ = delta_applied
        scenario = MockDataFactory.load_yaml(SCENARIO_PATH, "late_file.happy_case")

        # Act
        summaries = _apply_scenario(connection, tmp_path, scenario["batches"])

        # Assert
        assert _fetch_versions(connection, "CUST00017") == [
            ("Gold", "1900-01-01 00:00:00", False),
            ("Platinum", "2024-04-02 00:00:00", False),
            ("Silver", "2024-04-05 00:00:00", True),
        ]
        assert _fetch_scalar(connection, "SELECT list(DISTINCT phone) FROM mart.dim_customer WHERE customer_id = 'CUST00017'") == ["08111111111"]
        assert _fetch_booking_tier(connection, "2024-04-03", "CUST00017") == "Platinum"
        assert _fetch_booking_tier(connection, "2024-04-06", "CUST00017") == "Silver"
        assert _fetch_booking_tier(connection, "2024-02-13", "CUST00017") == "Gold"
        assert summaries[1].counts["late_events"] == 1
        assert summaries[1].counts["facts_rekeyed"] >= 1

    def test_late_file_matches_in_order(self, delta_applied, initial_warehouse_path, tmp_path):
        # Arrange
        connection, _ = delta_applied
        scenario = MockDataFactory.load_yaml(SCENARIO_PATH, "late_file.happy_case")
        out_of_order_dir = tmp_path / "out_of_order"
        out_of_order_dir.mkdir()
        _apply_scenario(connection, out_of_order_dir, scenario["batches"])
        out_of_order_state = _fetch_customer_state(connection, "CUST00017")
        in_order_connection = _open_delta_applied_copy(initial_warehouse_path, tmp_path)
        in_order_dir = tmp_path / "in_order"
        in_order_dir.mkdir()

        # Act
        _apply_scenario(in_order_connection, in_order_dir, scenario["batches"], scenario["in_order_batches"])

        # Assert
        assert _fetch_customer_state(in_order_connection, "CUST00017") == out_of_order_state
        in_order_connection.close()

    def test_late_file_extend_backward(self, delta_applied, tmp_path):
        # Arrange
        connection, _ = delta_applied
        scenario = MockDataFactory.load_yaml(SCENARIO_PATH, "late_file.edge_case_same_as_next")

        # Act
        summaries = _apply_scenario(connection, tmp_path, scenario["batches"])

        # Assert
        assert _fetch_versions(connection, "CUST00028") == [
            ("Gold", "1900-01-01 00:00:00", False),
            ("Silver", "2024-04-02 00:00:00", True),
        ]
        assert _fetch_booking_tier(connection, "2024-04-03", "CUST00028") == "Silver"
        assert summaries[1].counts["customers_versions_inserted"] == 0

    def test_a_b_a_in_one_version(self, delta_applied, tmp_path):
        # Arrange
        connection, _ = delta_applied
        scenario = MockDataFactory.load_yaml(SCENARIO_PATH, "late_file.edge_case_a_b_a")

        # Act
        _apply_scenario(connection, tmp_path, scenario["batches"])

        # Assert
        assert _fetch_versions(connection, "CUST00072") == [
            ("Gold", "1900-01-01 00:00:00", False),
            ("Silver", "2024-04-02 00:00:00", False),
            ("Gold", "2024-04-05 00:00:00", True),
        ]
        assert _fetch_booking_tier(connection, "2024-04-03", "CUST00072") == "Silver"
        assert _fetch_booking_tier(connection, "2024-04-06", "CUST00072") == "Gold"

    def test_same_timestamp_conflict_quarantined(self, delta_applied, tmp_path):
        # Arrange
        connection, _ = delta_applied
        scenario = MockDataFactory.load_yaml(SCENARIO_PATH, "late_file.worst_case_same_timestamp")

        # Act
        _apply_scenario(connection, tmp_path, scenario["batches"])

        # Assert
        assert _fetch_versions(connection, "CUST00108") == [("Gold", "1900-01-01 00:00:00", True)]
        num_conflicts = _fetch_scalar(
            connection,
            "SELECT COUNT(*) FROM meta.dq_issue WHERE rule_code = 'tier_conflict_same_timestamp' AND business_key = 'CUST00108'",
        )
        assert num_conflicts == 2

    def test_inferred_member_upgraded(self, delta_applied, tmp_path):
        # Arrange
        connection, _ = delta_applied
        scenario = MockDataFactory.load_yaml(SCENARIO_PATH, "late_file.edge_case_inferred_upgrade")
        booking_sk_before = _fetch_scalar(connection, "SELECT customer_sk FROM mart.fact_bookings WHERE booking_id = 'BKG-10047'")

        # Act
        _apply_scenario(connection, tmp_path, scenario["batches"])

        # Assert
        rows = connection.execute(
            "SELECT customer_sk, loyalty_tier, is_inferred, full_name FROM mart.dim_customer WHERE customer_id = 'CUST19999'"
        ).fetchall()
        assert rows == [(booking_sk_before, "Gold", False, "Customer 19999")]


def _fetch_customer_state(connection, customer_id):
    customer_rows = connection.execute(
        "SELECT loyalty_tier, CAST(valid_from AS VARCHAR), CAST(valid_to AS VARCHAR), is_current, version_no, phone "
        "FROM mart.dim_customer WHERE customer_id = ? ORDER BY valid_from",
        [customer_id],
    ).fetchall()
    booking_rows = connection.execute(
        "SELECT FBK.booking_id, DCU.loyalty_tier, CAST(DCU.valid_from AS VARCHAR) FROM mart.fact_bookings AS FBK "
        "INNER JOIN mart.dim_customer AS DCU ON DCU.customer_sk = FBK.customer_sk "
        "WHERE DCU.customer_id = ? ORDER BY FBK.booking_id",
        [customer_id],
    ).fetchall()
    customer_state = (customer_rows, booking_rows)
    return customer_state


def _open_delta_applied_copy(initial_warehouse_path, tmp_path):
    from tests.conftest import open_warehouse_copy

    copy_dir = tmp_path / "second_copy"
    copy_dir.mkdir()
    connection = open_warehouse_copy(initial_warehouse_path, copy_dir)
    pipeline.run_incremental(connection, config.PipelineConfig(), "2024-04-01")
    return connection
