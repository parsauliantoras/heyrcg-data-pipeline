"""Business rules as named settings; defaults are the hiring team's answers of 2026-11-28 (README §9)."""

from dataclasses import dataclass
from enum import StrEnum

from heyrcg import constants


class RevenueBasis(StrEnum):
    """Which booking revenue the mart reports: the source total after discount, or the source total as given."""

    NET = "net"
    AS_GIVEN = "as_given"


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

    revenue_basis: RevenueBasis = RevenueBasis.NET
    revenue_statuses: tuple[str, ...] = ("confirmed", "checked_in", "checked_out")
    revenue_month_basis: MonthBasis = MonthBasis.STAY_NIGHT
    fnb_guest_basis: GuestBasis = GuestBasis.STAYING_GUEST
    include_after_extract_pos: bool = True
    extract_lookback_days: int = 1

    def to_sql_variables(self) -> dict[str, object]:
        """Return the settings and fixed load values as SQL variable values."""
        sql_variables = {
            "revenue_basis": str(self.revenue_basis),
            "revenue_statuses": list(self.revenue_statuses),
            "revenue_month_basis": str(self.revenue_month_basis),
            "fnb_guest_basis": str(self.fnb_guest_basis),
            "include_after_extract_pos": self.include_after_extract_pos,
            "extract_lookback_days": self.extract_lookback_days,
            "extract_date": constants.EXTRACT_DATE,
            "initial_watermark_at": constants.INITIAL_WATERMARK_AT,
            "initial_batch_id": constants.INITIAL_BATCH_ID,
            "first_valid_from": constants.FIRST_VALID_FROM,
            "open_valid_to": constants.OPEN_VALID_TO,
        }
        return sql_variables
