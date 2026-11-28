"""
Integration tests for `pipeline.run_initial`, the blocking checks and the `heyrcg initial` command.

Fixtures (tests/conftest.py):
    initial_warehouse_path:  closed warehouse after run_initial
    initial_warehouse:       writable copy of it

Test Classes and Methods:
    TestRunInitial:
        - test_run_initial_counts:              Fact rows, watermarks and run_log after the initial load
        - test_run_initial_keeps_file_row_order: source_row_no follows file order inside the transaction
        - test_run_initial_checks_pass:         No blocking check fails on the initial load
        - test_initial_has_no_orphans:          No orphan_customer_id issues and no inferred members
        - test_fact_bookings_customer_asof:     Each fact customer_sk points at the same customer_id
        - test_dq_issue_counts_by_rule:         Key staging rules logged with their exact counts
    TestMartIsStakeholderReady:
        - test_mart_tables_hold_only_business_columns: no lineage or pipeline-control columns in the mart
        - test_every_mart_column_has_a_comment:        DBeaver shows a description for each column
    TestChecks:
        - test_check_detects_violation:         Each check fails on a planted violation
    TestReportViews:
        - test_rpt_monthly_revenue_by_hotel_shape: Jan-Apr x 6 hotels (stays run into April); total = room + F&B
        - test_rpt_fnb_includes_after_extract_by_default: After-extract POS rows kept (hiring team)
        - test_rpt_fnb_per_guest_uses_staying_guests: All F&B revenue / distinct staying customers
        - test_report_views_work_without_session_variables: Views readable from a fresh connection
    TestCli:
        - test_cli_initial_exit_zero:           `heyrcg initial --db <path>` returns 0
"""

import duckdb
import pytest

from heyrcg import checks, cli
from tests import helpers


class TestRunInitial:
    def test_run_initial_counts(self, initial_warehouse):
        # Act
        num_bookings = helpers.fetch_scalar(initial_warehouse, "SELECT COUNT(*) FROM mart.fact_bookings")
        num_pos = helpers.fetch_scalar(initial_warehouse, "SELECT COUNT(*) FROM mart.fact_pos_transactions")
        watermarks = initial_warehouse.execute(
            "SELECT source, CAST(watermark_at AS VARCHAR) FROM meta.watermark ORDER BY source"
        ).fetchall()
        run_log = initial_warehouse.execute("SELECT batch_id, command, status FROM meta.run_log").fetchall()

        # Assert
        assert num_bookings == 3200
        assert num_pos == 11719
        assert watermarks == [
            ("bookings", "2024-03-28 00:00:00"),
            ("customers", "2024-03-28 00:00:00"),
            ("pos_transactions", "2024-03-28 00:00:00"),
        ]
        assert run_log == [("initial", "initial", "succeeded")]

    def test_run_initial_keeps_file_row_order(self, initial_warehouse):
        # Act
        first_rows = initial_warehouse.execute(
            "SELECT source_row_no, BookingID FROM raw.bookings ORDER BY source_row_no LIMIT 2"
        ).fetchall()
        max_row_no = helpers.fetch_scalar(initial_warehouse, "SELECT max(source_row_no) FROM raw.bookings")

        # Assert
        assert first_rows == [(1, "BKG-00001"), (2, "BKG-00002")]
        assert max_row_no == 3200

    def test_run_initial_checks_pass(self, initial_warehouse):
        # Act
        check_failures = checks.find_check_failures(initial_warehouse)

        # Assert
        assert check_failures == []

    def test_initial_has_no_orphans(self, initial_warehouse):
        # Act
        num_orphan_issues = helpers.fetch_scalar(
            initial_warehouse, "SELECT COUNT(*) FROM meta.dq_issue WHERE rule_code = 'orphan_customer_id'"
        )
        num_inferred = helpers.fetch_scalar(
            initial_warehouse, "SELECT COUNT(*) FROM mart.dim_customer WHERE is_inferred"
        )

        # Assert
        assert num_orphan_issues == 0
        assert num_inferred == 0

    def test_fact_bookings_customer_asof(self, initial_warehouse):
        # Act
        num_mismatched = helpers.fetch_scalar(
            initial_warehouse,
            "SELECT COUNT(*) FROM mart.fact_bookings AS FBK "
            "INNER JOIN stg.bookings AS STB ON STB.booking_id = FBK.booking_id "
            "INNER JOIN mart.dim_customer AS DCU ON DCU.customer_sk = FBK.customer_sk "
            "WHERE DCU.customer_id <> STB.customer_id",
        )

        # Assert
        assert num_mismatched == 0

    def test_dq_issue_counts_by_rule(self, initial_warehouse):
        # Act
        rule_counts = dict(
            initial_warehouse.execute(
                "SELECT rule_code, COUNT(*) FROM meta.dq_issue WHERE batch_id = 'initial' GROUP BY rule_code"
            ).fetchall()
        )

        # Assert
        assert rule_counts["checkout_before_checkin"] == 122
        assert rule_counts["customer_deduplicated"] == 50
        assert rule_counts["pos_deduplicated"] == 340


class TestMartIsStakeholderReady:
    @pytest.mark.parametrize(
        ("table_name", "expected_columns"),
        [
            (
                "fact_bookings",
                [
                    "booking_id",
                    "customer_sk",
                    "hotel_sk",
                    "check_in_date_key",
                    "check_out_date_key",
                    "created_date_key",
                    "booking_created_at",
                    "room_type",
                    "channel",
                    "booking_source",
                    "booking_status",
                    "currency_code",
                    "is_loyalty_member",
                    "num_nights",
                    "rate_per_night_amount",
                    "discount_percentage",
                    "booking_value_idr_amount",
                    "revenue_idr_amount",
                    "is_revenue_imputed",
                    "is_checkout_repaired",
                    "created_at",
                    "updated_at",
                ],
            ),
            (
                "fact_pos_transactions",
                [
                    "pos_transaction_id",
                    "customer_sk",
                    "hotel_sk",
                    "transaction_date_key",
                    "product_sk",
                    "outlet_name",
                    "payment_method",
                    "quantity",
                    "unit_price_amount",
                    "total_amount_idr",
                    "is_after_extract",
                    "is_unit_price_imputed",
                    "created_at",
                    "updated_at",
                ],
            ),
            (
                "dim_customer",
                [
                    "customer_sk",
                    "customer_id",
                    "loyalty_tier",
                    "full_name",
                    "email",
                    "is_email_valid",
                    "phone",
                    "city",
                    "nationality",
                    "joined_date",
                    "valid_from",
                    "valid_to",
                    "is_current",
                    "version_no",
                    "is_inferred",
                    "created_at",
                    "updated_at",
                ],
            ),
            ("dim_hotel", ["hotel_sk", "hotel_id", "hotel_name", "created_at", "updated_at"]),
            ("dim_product", ["product_sk", "product_id", "product_name", "category", "created_at", "updated_at"]),
        ],
    )
    def test_mart_tables_hold_only_business_columns(self, initial_warehouse, table_name, expected_columns):
        # Act
        columns = [
            row[0]
            for row in initial_warehouse.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'mart' AND table_name = ? ORDER BY ordinal_position",
                [table_name],
            ).fetchall()
        ]

        # Assert
        assert columns == expected_columns

    def test_every_mart_column_has_a_comment(self, initial_warehouse):
        # Act
        uncommented = initial_warehouse.execute(
            "SELECT table_name, column_name FROM duckdb_columns() "
            "WHERE schema_name = 'mart' AND NOT internal AND table_name NOT LIKE 'rpt_%' "
            "AND (comment IS NULL OR comment = '')"
        ).fetchall()

        # Assert
        assert uncommented == []


class TestChecks:
    @pytest.mark.parametrize(
        ("violation_sql", "expected_check"),
        [
            (
                "INSERT INTO mart.dim_customer (customer_id, loyalty_tier, valid_from, valid_to, is_current, "
                "version_no) "
                "SELECT customer_id, 'Gold', TIMESTAMP '2024-01-01', TIMESTAMP '2024-02-01', FALSE, 2 "
                "FROM mart.dim_customer WHERE customer_id = 'CUST00001'",
                "03_scd2_no_overlap",
            ),
            (
                "UPDATE mart.fact_bookings SET customer_sk = 999999 WHERE booking_id = 'BKG-00001'",
                "02_fact_fk_resolves",
            ),
            (
                "INSERT INTO stg.merge_outcome VALUES ('BKG-PLANTED', 'inserted')",
                "07_merge_count_balance",
            ),
            (
                "INSERT INTO stg.merge_actions VALUES ('UPDATE', 'BKG-00001')",
                "07_merge_count_balance",
            ),
            (
                "UPDATE mart.dim_customer SET loyalty_tier = 'Diamond' WHERE customer_id = 'CUST00001'",
                "05_loyalty_tier_accepted",
            ),
        ],
    )
    def test_check_detects_violation(self, initial_warehouse, violation_sql, expected_check):
        # Arrange
        initial_warehouse.execute(violation_sql)

        # Act
        check_failures = checks.find_check_failures(initial_warehouse)

        # Assert
        assert expected_check in [check_failure.check_name for check_failure in check_failures]


class TestReportViews:
    def test_rpt_monthly_revenue_by_hotel_shape(self, initial_warehouse):
        # Act
        row = initial_warehouse.execute(
            "SELECT COUNT(*), COUNT(DISTINCT month_start_date), COUNT(DISTINCT hotel_name), "
            "COUNT(*) FILTER (WHERE total_revenue_idr_amount <> room_revenue_idr_amount + fnb_revenue_idr_amount) "
            "FROM mart.rpt_monthly_revenue_by_hotel"
        ).fetchone()

        column_type = initial_warehouse.execute(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_name = 'rpt_monthly_revenue_by_hotel' AND column_name = 'room_revenue_idr_amount'"
        ).fetchone()[0]

        # Assert
        assert row == (24, 4, 6, 0)
        assert column_type.startswith("DECIMAL")

    def test_rpt_fnb_includes_after_extract_by_default(self, initial_warehouse):
        # Act
        view_march_fnb = helpers.fetch_scalar(
            initial_warehouse,
            "SELECT sum(fnb_revenue_idr_amount) FROM mart.rpt_monthly_revenue_by_hotel "
            "WHERE month_start_date = DATE '2024-03-01'",
        )
        expected_march_fnb = helpers.fetch_scalar(
            initial_warehouse,
            "SELECT sum(total_amount_idr) FROM mart.fact_pos_transactions AS FPT "
            "INNER JOIN mart.dim_date AS DDT ON DDT.date_key = FPT.transaction_date_key "
            "WHERE DDT.month_start_date = DATE '2024-03-01'",
        )

        # Assert
        assert view_march_fnb == expected_march_fnb

    def test_rpt_fnb_per_guest_uses_staying_guests(self, initial_warehouse):
        # Act
        view_row = initial_warehouse.execute(
            "SELECT num_guests, fnb_revenue_per_guest_idr_amount FROM mart.rpt_fnb_revenue_per_guest "
            "WHERE month_start_date = DATE '2024-03-01' AND hotel_name = 'Alaya Ubud'"
        ).fetchone()
        expected_row = initial_warehouse.execute(
            "WITH staying AS ("
            "  SELECT COUNT(DISTINCT DCU.customer_id) AS num_guests FROM mart.fact_bookings AS FBK"
            "  INNER JOIN mart.dim_customer AS DCU ON DCU.customer_sk = FBK.customer_sk"
            "  INNER JOIN mart.dim_hotel AS DHO ON DHO.hotel_sk = FBK.hotel_sk"
            "  INNER JOIN mart.dim_date AS DCI ON DCI.date_key = FBK.check_in_date_key"
            "  INNER JOIN mart.dim_date AS DCO ON DCO.date_key = FBK.check_out_date_key"
            "  WHERE DHO.hotel_name = 'Alaya Ubud'"
            "    AND FBK.booking_status IN ('confirmed', 'checked_in', 'checked_out')"
            "    AND DCI.calendar_date < DATE '2024-04-01' AND DCO.calendar_date > DATE '2024-03-01'"
            "), fnb AS ("
            "  SELECT SUM(FPT.total_amount_idr) AS fnb FROM mart.fact_pos_transactions AS FPT"
            "  INNER JOIN mart.dim_hotel AS DHO ON DHO.hotel_sk = FPT.hotel_sk"
            "  INNER JOIN mart.dim_date AS DDT ON DDT.date_key = FPT.transaction_date_key"
            "  WHERE DHO.hotel_name = 'Alaya Ubud' AND DDT.month_start_date = DATE '2024-03-01'"
            ") SELECT staying.num_guests, ROUND(fnb.fnb / staying.num_guests, 2) FROM staying, fnb"
        ).fetchone()

        # Assert
        assert view_row == expected_row

    def test_report_views_work_without_session_variables(self, initial_warehouse_path, tmp_path):
        # Arrange
        connection = duckdb.connect(str(initial_warehouse_path), read_only=True)

        # Act
        num_rows = helpers.fetch_scalar(connection, "SELECT COUNT(*) FROM mart.rpt_fnb_revenue_per_guest")
        connection.close()

        # Assert
        assert num_rows == 18


class TestCli:
    def test_cli_initial_exit_zero(self, tmp_path):
        # Act
        exit_code = cli.main(["initial", "--db", str(tmp_path / "cli.duckdb")])

        # Assert
        assert exit_code == 0
