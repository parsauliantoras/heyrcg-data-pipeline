"""
Integration tests for the staging SQL (sql/20_staging) on the real CSVs.

Fixtures (tests/conftest.py):
    staged_initial:  initial batch landed and staged
    staged_delta:    2024-04-01 delta batch landed and staged

Test Classes and Methods:
    TestStagingBookingsInitial:
        - test_stg_bookings_row_count:                  3200 rows, one per booking_id
        - test_stg_bookings_status_counts:              Status spellings map to 5 statuses
        - test_stg_bookings_checkout_repaired:          122 check-outs repaired from nights
        - test_stg_bookings_raw_discount_applied:       Raw totals lack the discount: revenue = total x (1 - discount)
        - test_stg_bookings_missing_total_without_fx:   71 IDR blanks computed; 38 non-IDR blanks NULL + flagged
        - test_stg_bookings_revenue_zero_for_cancelled: Revenue 0 for cancelled / no-show; booking value kept
        - test_stg_bookings_possible_duplicates_flagged: Known duplicate pairs flagged
    TestStagingBookingsDelta:
        - test_delta_dedup:                             57 rows, 3 deduplicated, BKG-00002 cancelled
        - test_delta_new_bookings_trust_source_total:   New delta bookings already include the discount
"""

from tests import helpers


class TestStagingBookingsInitial:
    def test_stg_bookings_row_count(self, staged_initial):
        # Act
        row = staged_initial.execute("SELECT COUNT(*), COUNT(DISTINCT booking_id) FROM stg.bookings").fetchone()

        # Assert
        assert row == (3200, 3200)

    def test_stg_bookings_status_counts(self, staged_initial):
        # Act
        rows = staged_initial.execute(
            "SELECT booking_status, COUNT(*) FROM stg.bookings GROUP BY booking_status"
        ).fetchall()

        # Assert
        assert dict(rows) == {
            "confirmed": 1536,
            "checked_in": 655,
            "checked_out": 391,
            "cancelled": 505,
            "no_show": 113,
        }

    def test_stg_bookings_checkout_repaired(self, staged_initial):
        # Act
        num_repaired = helpers.fetch_scalar(
            staged_initial, "SELECT COUNT(*) FROM stg.bookings WHERE is_checkout_repaired"
        )
        num_inconsistent = helpers.fetch_scalar(
            staged_initial,
            "SELECT COUNT(*) FROM stg.bookings WHERE check_out_date <> check_in_date + num_nights",
        )

        # Assert
        assert num_repaired == 122
        assert num_inconsistent == 0
        assert _fetch_dq_count(staged_initial, "initial", "checkout_before_checkin") == 122

    def test_stg_bookings_raw_discount_applied(self, staged_initial):
        # Act
        row = staged_initial.execute(
            "SELECT COUNT(*) FILTER (WHERE is_discount_in_source_total), "
            "COUNT(*) FILTER (WHERE booking_value_idr_amount <> ROUND(source_revenue_idr_amount "
            "* (1 - COALESCE(discount_percentage, 0)), 2)), "
            "COUNT(*) FILTER (WHERE booking_value_idr_amount < source_revenue_idr_amount) "
            "FROM stg.bookings WHERE source_revenue_idr_amount IS NOT NULL"
        ).fetchone()

        # Assert
        assert row[0] == 0
        assert row[1] == 0
        assert row[2] > 2400

    def test_stg_bookings_missing_total_without_fx(self, staged_initial):
        # Act
        num_imputed_by_currency = dict(
            staged_initial.execute(
                "SELECT currency_code, COUNT(*) FROM stg.bookings WHERE is_revenue_imputed GROUP BY currency_code"
            ).fetchall()
        )
        num_missing = helpers.fetch_scalar(
            staged_initial,
            "SELECT COUNT(*) FROM meta.dq_issue WHERE batch_id = 'initial' AND rule_code = 'revenue_missing_no_fx'",
        )
        num_invented = helpers.fetch_scalar(
            staged_initial,
            "SELECT COUNT(*) FROM stg.bookings WHERE source_revenue_idr_amount IS NULL "
            "AND (booking_status IN ('cancelled', 'no_show') OR currency_code <> 'IDR') "
            "AND booking_value_idr_amount IS NOT NULL",
        )

        # Assert
        assert num_imputed_by_currency == {"IDR": 71}
        assert num_missing == 38
        assert num_invented == 0

    def test_stg_bookings_revenue_zero_for_cancelled(self, staged_initial):
        # Act
        num_nonzero = helpers.fetch_scalar(
            staged_initial,
            "SELECT COUNT(*) FROM stg.bookings "
            "WHERE booking_status IN ('cancelled', 'no_show') AND revenue_idr_amount <> 0",
        )

        # Assert
        assert num_nonzero == 0

    def test_stg_bookings_possible_duplicates_flagged(self, staged_initial):
        # Act
        rows = staged_initial.execute(
            "SELECT business_key FROM meta.dq_issue WHERE rule_code = 'possible_duplicate_booking'"
        ).fetchall()

        # Assert
        assert {row[0] for row in rows} >= {"BKG-00879", "BKG-03055", "BKG-01747", "BKG-03126"}


class TestStagingBookingsDelta:
    def test_delta_dedup(self, staged_delta):
        # Act
        num_rows = helpers.fetch_scalar(staged_delta, "SELECT COUNT(*) FROM stg.bookings")
        booking_0002 = staged_delta.execute(
            "SELECT booking_status, source_revenue_idr_amount FROM stg.bookings WHERE booking_id = 'BKG-00002'"
        ).fetchone()

        # Assert
        assert num_rows == 57
        assert _fetch_dq_count(staged_delta, "2024-04-01", "booking_deduplicated") == 3
        assert booking_0002 == ("cancelled", 0)

    def test_delta_new_bookings_trust_source_total(self, staged_delta):
        # Act
        row = staged_delta.execute(
            "SELECT is_discount_in_source_total, source_revenue_idr_amount, booking_value_idr_amount "
            "FROM stg.bookings WHERE booking_id = 'BKG-10015'"
        ).fetchone()

        # Assert
        assert row == (True, 2890000, 2890000)


class TestStagingCustomersInitial:
    def test_stg_customers_dedup(self, staged_initial):
        # Act
        row = staged_initial.execute("SELECT COUNT(*), COUNT(DISTINCT customer_id) FROM stg.customers").fetchone()

        # Assert
        assert row == (800, 800)
        assert _fetch_dq_count(staged_initial, "initial", "customer_deduplicated") == 50

    def test_stg_customers_unknown_tier(self, staged_initial):
        # Act
        tier_counts = dict(
            staged_initial.execute("SELECT loyalty_tier, COUNT(*) FROM stg.customers GROUP BY loyalty_tier").fetchall()
        )

        # Assert
        assert set(tier_counts) <= {"Bronze", "Silver", "Gold", "Platinum", "Unknown"}
        assert tier_counts["Unknown"] > 0

    def test_stg_customers_email_lowered(self, staged_initial):
        # Act
        num_untidy = helpers.fetch_scalar(
            staged_initial,
            "SELECT COUNT(*) FROM stg.customers WHERE email <> lower(trim(email)) AND email <> 'Unknown'",
        )

        # Assert
        assert num_untidy == 0

    def test_initial_customer_events_one_per_customer(self, staged_initial):
        # Act
        row = staged_initial.execute(
            "SELECT COUNT(*), COUNT(DISTINCT customer_id), list(DISTINCT event_at) FROM stg.customer_events"
        ).fetchone()

        # Assert
        assert row[0] == 800
        assert row[1] == 800
        assert [str(event_at) for event_at in row[2]] == ["2024-03-28 00:00:00"]


class TestStagingCustomersDelta:
    def test_customer_events_delta(self, staged_delta):
        # Act
        num_events = helpers.fetch_scalar(staged_delta, "SELECT COUNT(*) FROM stg.customer_events")
        num_customers = helpers.fetch_scalar(staged_delta, "SELECT COUNT(*) FROM stg.customers")
        cust_0010_events = staged_delta.execute(
            "SELECT CAST(event_at AS VARCHAR), loyalty_tier FROM stg.customer_events "
            "WHERE customer_id = 'CUST00010' ORDER BY event_at"
        ).fetchall()

        # Assert
        assert num_events == 17
        assert num_customers == 15
        assert cust_0010_events == [("2024-03-28 08:00:00", "Gold"), ("2024-03-31 11:30:00", "Platinum")]

    def test_customer_events_tier_cleaned(self, staged_delta):
        # Act
        tiers = dict(
            staged_delta.execute(
                "SELECT customer_id, loyalty_tier FROM stg.customer_events "
                "WHERE customer_id IN ('CUST00012', 'CUST00020')"
            ).fetchall()
        )

        # Assert
        assert tiers == {"CUST00012": "Gold", "CUST00020": "Silver"}

    def test_stg_customers_scd1_survivor_latest(self, staged_delta):
        # Act
        row = staged_delta.execute(
            "SELECT loyalty_tier, CAST(source_updated_at AS VARCHAR) FROM stg.customers WHERE customer_id = 'CUST00006'"
        ).fetchone()

        # Assert
        assert row == ("Platinum", "2024-03-31 18:10:00")


class TestStagingPosInitial:
    def test_stg_pos_row_count(self, staged_initial):
        # Act
        row = staged_initial.execute(
            "SELECT COUNT(*), COUNT(DISTINCT pos_transaction_id) FROM stg.pos_transactions"
        ).fetchone()

        # Assert
        assert row == (11719, 11719)
        assert _fetch_dq_count(staged_initial, "initial", "pos_deduplicated") == 340
        assert _fetch_dq_count(staged_initial, "initial", "pos_unparsable_date") == 0

    def test_stg_pos_date_range(self, staged_initial):
        # Act
        row = staged_initial.execute(
            "SELECT CAST(min(transaction_date) AS VARCHAR), CAST(max(transaction_date) AS VARCHAR) "
            "FROM stg.pos_transactions"
        ).fetchone()

        # Assert
        assert row == ("2024-01-01", "2024-03-31")

    def test_stg_pos_month_first_dash(self, staged_initial):
        # Act
        transaction_date = helpers.fetch_scalar(
            staged_initial,
            "SELECT CAST(transaction_date AS VARCHAR) FROM stg.pos_transactions "
            "WHERE pos_transaction_id = 'POS-001498'",
        )

        # Assert
        assert transaction_date == "2024-01-13"

    def test_stg_pos_amount_clean(self, staged_initial):
        # Act
        total_amount = helpers.fetch_scalar(
            staged_initial,
            "SELECT total_amount_idr FROM stg.pos_transactions WHERE pos_transaction_id = 'POS-000004'",
        )
        num_null_totals = helpers.fetch_scalar(
            staged_initial, "SELECT COUNT(*) FROM stg.pos_transactions WHERE total_amount_idr IS NULL"
        )

        # Assert
        assert total_amount == 220000
        assert num_null_totals == 0

    def test_stg_pos_hotel_filled(self, staged_initial):
        # Act
        num_missing_hotel = helpers.fetch_scalar(
            staged_initial, "SELECT COUNT(*) FROM stg.pos_transactions WHERE hotel_id IS NULL"
        )

        # Assert
        assert num_missing_hotel == 0

    def test_stg_pos_products_mapped(self, staged_initial):
        # Act
        num_products = helpers.fetch_scalar(
            staged_initial, "SELECT COUNT(DISTINCT product_id) FROM stg.pos_transactions"
        )

        # Assert
        assert num_products == 15
        assert _fetch_dq_count(staged_initial, "initial", "unmapped_product") == 0

    def test_stg_pos_unit_price_filled(self, staged_initial):
        # Act
        num_mismatch = helpers.fetch_scalar(
            staged_initial,
            "SELECT COUNT(*) FROM stg.pos_transactions WHERE unit_price_amount * quantity <> total_amount_idr",
        )

        # Assert
        assert num_mismatch == 0

    def test_stg_pos_payment_methods(self, staged_initial):
        # Act
        payment_methods = helpers.fetch_scalar(
            staged_initial, "SELECT list(DISTINCT payment_method ORDER BY payment_method) FROM stg.pos_transactions"
        )

        # Assert
        assert payment_methods == ["Cash", "Credit Card", "Dana", "GoPay", "OVO"]

    def test_stg_pos_after_extract_count(self, staged_initial):
        # Act
        num_after_extract = helpers.fetch_scalar(
            staged_initial, "SELECT COUNT(*) FROM stg.pos_transactions WHERE is_after_extract"
        )
        num_dated_after_28 = helpers.fetch_scalar(
            staged_initial,
            "SELECT COUNT(*) FROM stg.pos_transactions WHERE transaction_date > DATE '2024-03-28'",
        )

        # Assert
        assert num_dated_after_28 == 424
        assert num_after_extract == 579


class TestReconciliation:
    def test_reconciliation_balanced_initial(self, staged_initial):
        # Act
        rows = staged_initial.execute(
            "SELECT source_table, num_raw, is_balanced FROM meta.v_batch_reconciliation WHERE batch_id = 'initial'"
        ).fetchall()

        # Assert
        assert {row[0] for row in rows} == {"bookings", "customers", "pos_transactions"}
        assert all(row[1] > 0 and row[2] for row in rows)

    def test_reconciliation_balanced_delta(self, staged_delta):
        # Act
        rows = staged_delta.execute(
            "SELECT source_table, num_raw, is_balanced FROM meta.v_batch_reconciliation WHERE batch_id = '2024-04-01'"
        ).fetchall()

        # Assert
        assert {row[0] for row in rows} == {"bookings", "customers"}
        assert all(row[1] > 0 and row[2] for row in rows)


def _fetch_dq_count(connection, batch_id, rule_code):
    row = connection.execute(
        "SELECT COUNT(*) FROM meta.dq_issue WHERE batch_id = ? AND rule_code = ?",
        [batch_id, rule_code],
    ).fetchone()
    return row[0]
