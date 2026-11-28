"""Business rules that are still open with the hiring team, as named settings. See docs/specs."""

from dataclasses import dataclass
from enum import StrEnum

from heyrcg import constants


class RevenueBasis(StrEnum):
    """Formula used to fill a missing booking revenue."""

    GROSS = "gross"
    NET = "net"


class MonthBasis(StrEnum):
    """Date that places room revenue in a month."""

    CHECK_IN = "check_in"
    STAY_NIGHT = "stay_night"


class GuestBasis(StrEnum):
    """Denominator for F&B revenue per guest."""

    POS_CUSTOMER = "pos_customer"
    STAYING_GUEST = "staying_guest"


@dataclass(frozen=True)
class PipelineConfig:
    """Settings passed to every SQL file as DuckDB variables."""

    revenue_fill_basis: RevenueBasis = RevenueBasis.GROSS
    revenue_statuses: tuple[str, ...] = ("confirmed", "checked_in", "checked_out")
    revenue_month_basis: MonthBasis = MonthBasis.CHECK_IN
    fnb_guest_basis: GuestBasis = GuestBasis.POS_CUSTOMER
    include_after_extract_pos: bool = False
    extract_lookback_days: int = 1

    def to_sql_variables(self) -> dict[str, object]:
        """Return the settings and fixed load values as SQL variable values."""
        sql_variables = {
            "revenue_fill_basis": str(self.revenue_fill_basis),
            "revenue_statuses": list(self.revenue_statuses),
            "revenue_month_basis": str(self.revenue_month_basis),
            "fnb_guest_basis": str(self.fnb_guest_basis),
            "include_after_extract_pos": self.include_after_extract_pos,
            "extract_lookback_days": self.extract_lookback_days,
            "extract_date": constants.EXTRACT_DATE,
            "initial_watermark_at": constants.INITIAL_WATERMARK_AT,
            "first_valid_from": constants.FIRST_VALID_FROM,
            "open_valid_to": constants.OPEN_VALID_TO,
        }
        return sql_variables
