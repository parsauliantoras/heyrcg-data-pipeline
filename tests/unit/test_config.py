"""
Unit tests for PipelineConfig in heyrcg.config.

Test Classes and Methods:
    TestPipelineConfigDefaults:
        - test_to_sql_variables_defaults:      Default config renders the agreed SQL variables
        - test_to_sql_variables_custom_values:  Custom values override the defaults
"""

from heyrcg import config


class TestPipelineConfigDefaults:
    def test_to_sql_variables_defaults(self):
        # Arrange
        pipeline_config = config.PipelineConfig()

        # Act
        sql_variables = pipeline_config.to_sql_variables()

        # Assert
        assert sql_variables == {
            "revenue_basis": "net",
            "revenue_statuses": ["confirmed", "checked_in", "checked_out"],
            "revenue_month_basis": "stay_night",
            "fnb_guest_basis": "staying_guest",
            "include_after_extract_pos": True,
            "extract_lookback_days": 1,
            "extract_date": "2024-03-28",
            "initial_watermark_at": "2024-03-28 00:00:00",
            "initial_batch_id": "initial",
            "first_valid_from": "1900-01-01 00:00:00",
            "open_valid_to": "9999-12-31 00:00:00",
        }

    def test_to_sql_variables_custom_values(self):
        # Arrange
        pipeline_config = config.PipelineConfig(
            revenue_basis=config.RevenueBasis.AS_GIVEN,
            revenue_month_basis=config.MonthBasis.CHECK_IN,
            include_after_extract_pos=False,
        )

        # Act
        sql_variables = pipeline_config.to_sql_variables()

        # Assert
        assert sql_variables["revenue_basis"] == "as_given"
        assert sql_variables["revenue_month_basis"] == "check_in"
        assert sql_variables["include_after_extract_pos"] is False
