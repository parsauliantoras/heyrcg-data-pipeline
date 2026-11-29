"""
Integration tests for the mart SQL (sql/30_mart) built from the initial batch.

Fixtures (tests/conftest.py):
    dimensions_initial:  initial batch staged, dimensions built

Test Classes and Methods:
    TestDimensionsInitial:
        - test_dim_date_range:          2020-01-01..2030-12-31 plus the unknown row
        - test_dim_hotel_six:           Six hotels plus the unknown row
        - test_dim_customer_initial:    800 first versions from 1900-01-01 plus the unknown member
        - test_dim_product_fifteen:     Fifteen products plus the unknown row
"""


class TestDimensionsInitial:
    def test_dim_date_range(self, dimensions_initial):
        # Act
        row = dimensions_initial.execute(
            "SELECT COUNT(*), min(date_key) FILTER (WHERE date_key > 0), max(date_key), "
            "COUNT(*) FILTER (WHERE date_key = -1) FROM mart.dim_date"
        ).fetchone()

        # Assert
        assert row == (4019, 20200101, 20301231, 1)

    def test_dim_hotel_six(self, dimensions_initial):
        # Act
        hotel_names = dimensions_initial.execute(
            "SELECT list(hotel_name ORDER BY hotel_sk) FROM mart.dim_hotel"
        ).fetchone()[0]

        # Assert
        assert len(hotel_names) == 7
        assert hotel_names[0] == "Unknown"
        assert "The Mulia Nusa Dua" in hotel_names

    def test_dim_customer_initial(self, dimensions_initial):
        # Act
        row = dimensions_initial.execute(
            "SELECT COUNT(*), COUNT(DISTINCT customer_id), bool_and(is_current), bool_and(version_no = 1), "
            "list(DISTINCT CAST(valid_from AS VARCHAR)), list(DISTINCT CAST(valid_to AS VARCHAR)) "
            "FROM mart.dim_customer WHERE customer_sk > 0"
        ).fetchone()
        unknown_member = dimensions_initial.execute(
            "SELECT customer_id, loyalty_tier FROM mart.dim_customer WHERE customer_sk = -1"
        ).fetchone()

        # Assert
        assert row == (800, 800, True, True, ["1900-01-01 00:00:00"], ["9999-12-31 00:00:00"])
        assert unknown_member == ("UNKNOWN", "Unknown")

    def test_dim_product_fifteen(self, dimensions_initial):
        # Act
        row = dimensions_initial.execute(
            "SELECT COUNT(*) FILTER (WHERE product_sk > 0), COUNT(*) FILTER (WHERE product_sk = -1) "
            "FROM mart.dim_product"
        ).fetchone()

        # Assert
        assert row == (15, 1)
