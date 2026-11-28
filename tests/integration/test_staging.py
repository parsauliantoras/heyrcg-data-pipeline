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
        - test_stg_bookings_revenue_imputed_never_for_cancelled: No imputed revenue on cancelled/no_show
        - test_stg_bookings_revenue_as_given:           Source revenue kept when present
        - test_stg_bookings_recognised_revenue:         Recognised revenue 0 for non-revenue statuses
        - test_stg_bookings_possible_duplicates_flagged: Known duplicate pairs flagged
    TestStagingBookingsDelta:
        - test_delta_dedup:                             57 rows, 3 deduplicated, BKG-00002 cancelled
        - test_delta_fx_aud_10400:                      Delta AUD uses 10,400; initial AUD 10,200
"""


def _fetch_scalar(connection, sql_text):
    row = connection.execute(sql_text).fetchone()
    return row[0]


def _fetch_dq_count(connection, batch_id, rule_code):
    row = connection.execute(
        "SELECT COUNT(*) FROM meta.dq_issue WHERE batch_id = ? AND rule_code = ?",
        [batch_id, rule_code],
    ).fetchone()
    return row[0]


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
        num_repaired = _fetch_scalar(staged_initial, "SELECT COUNT(*) FROM stg.bookings WHERE is_checkout_repaired")
        num_inconsistent = _fetch_scalar(
            staged_initial,
            "SELECT COUNT(*) FROM stg.bookings WHERE check_out_date <> check_in_date + num_nights",
        )

        # Assert
        assert num_repaired == 122
        assert num_inconsistent == 0
        assert _fetch_dq_count(staged_initial, "initial", "checkout_before_checkin") == 122

    def test_stg_bookings_revenue_imputed_never_for_cancelled(self, staged_initial):
        # Act
        num_bad_imputations = _fetch_scalar(
            staged_initial,
            "SELECT COUNT(*) FROM stg.bookings "
            "WHERE is_revenue_imputed AND booking_status IN ('cancelled', 'no_show')",
        )
        num_imputed_not_gross = _fetch_scalar(
            staged_initial,
            "SELECT COUNT(*) FROM stg.bookings "
            "WHERE is_revenue_imputed AND revenue_idr_amount <> gross_room_revenue_idr_amount",
        )
        num_imputed = _fetch_scalar(staged_initial, "SELECT COUNT(*) FROM stg.bookings WHERE is_revenue_imputed")

        # Assert
        assert num_bad_imputations == 0
        assert num_imputed_not_gross == 0
        assert num_imputed > 0

    def test_stg_bookings_revenue_as_given(self, staged_initial):
        # Act
        num_changed = _fetch_scalar(
            staged_initial,
            "SELECT COUNT(*) FROM stg.bookings "
            "WHERE source_revenue_idr_amount IS NOT NULL AND revenue_idr_amount <> source_revenue_idr_amount",
        )

        # Assert
        assert num_changed == 0

    def test_stg_bookings_recognised_revenue(self, staged_initial):
        # Act
        num_nonzero = _fetch_scalar(
            staged_initial,
            "SELECT COUNT(*) FROM stg.bookings "
            "WHERE booking_status IN ('cancelled', 'no_show') AND recognised_revenue_idr_amount <> 0",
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
        num_rows = _fetch_scalar(staged_delta, "SELECT COUNT(*) FROM stg.bookings")
        booking_0002 = staged_delta.execute(
            "SELECT booking_status, source_revenue_idr_amount FROM stg.bookings WHERE booking_id = 'BKG-00002'"
        ).fetchone()

        # Assert
        assert num_rows == 57
        assert _fetch_dq_count(staged_delta, "2024-04-01", "booking_deduplicated") == 3
        assert booking_0002 == ("cancelled", 0)

    def test_delta_fx_aud_10400(self, staged_delta, staged_initial):
        # Act
        delta_rates = _fetch_scalar(
            staged_delta, "SELECT list(DISTINCT fx_rate) FROM stg.bookings WHERE currency_code = 'AUD'"
        )
        initial_rates = _fetch_scalar(
            staged_initial, "SELECT list(DISTINCT fx_rate) FROM stg.bookings WHERE currency_code = 'AUD'"
        )

        # Assert
        assert delta_rates == [10400]
        assert initial_rates == [10200]
