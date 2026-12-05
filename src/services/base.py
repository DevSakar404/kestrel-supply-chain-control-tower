"""Shared repository, filter context, DTOs, and abstract base service."""

from __future__ import annotations

from abc import ABC
from collections.abc import Sequence
from dataclasses import dataclass, field
import sqlite3
from typing import Any, Literal

from src.core.db import DatabaseManager

VALID_QUARTERS: frozenset[str] = frozenset({"Q1", "Q2", "Q3", "Q4"})
VALID_UOMS: frozenset[str] = frozenset({"CASE", "EACH"})
MAX_OTIF_GRACE_MINUTES: int = 1440


@dataclass(frozen=True)
class FilterContext:
    """Immutable query filter contract shared across all analytical services."""

    fy_label: str = "FY26-27"
    fy_quarter: str = "Q1"
    region_id: int | None = None
    uom: Literal["CASE", "EACH"] = "CASE"
    otif_grace_minutes: int = 0


@dataclass(frozen=True)
class ServiceKPIResult:
    """Aggregated fill rate, cancellation rate, and OTIF service metrics."""

    uom: Literal["CASE", "EACH"]
    ordered_qty: float
    delivered_qty: float
    fill_rate_pct: float
    case_fill_rate_pct: float
    each_fill_rate_pct: float
    cancellation_rate_pct: float
    total_orders: int
    cancelled_orders: int
    otif_pct: float
    total_deliveries: int
    otif_deliveries: int
    late_2h_rate_pct: float


@dataclass(frozen=True)
class WorstPerformerRow:
    """Single warehouse, route, or outlet row ranked by service performance."""

    entity_id: int
    code: str
    name: str
    region_name: str
    orders_count: int
    deliveries_count: int
    fill_rate_pct: float
    otif_pct: float
    late_2h_pct: float


@dataclass(frozen=True)
class WorstPerformersResult:
    """Worst-performing entities across warehouses, routes, and outlets."""

    warehouses: list[WorstPerformerRow]
    routes: list[WorstPerformerRow]
    outlets: list[WorstPerformerRow]


@dataclass(frozen=True)
class ColdChainMonthRow:
    """Monthly chilled delivery excursion breakdown."""

    year_month: str
    chilled_deliveries: int
    excursions: int
    excursion_rate_per_100: float


@dataclass(frozen=True)
class ColdChainResult:
    """Cold-chain excursion exposure, near-expiry inventory, and RT06 returns."""

    chilled_deliveries: int
    excursions: int
    excursion_rate_per_100: float
    non_reefer_chilled_deliveries: int
    non_reefer_excursions: int
    snapshot_date: str | None
    near_expiry_cases: int
    rt06_returns_count: int
    rt06_returns_inr: float
    monthly_trend: list[ColdChainMonthRow]


@dataclass(frozen=True)
class CategoryLeakageRow:
    """Returns leakage vs. dispatch value for a single product category."""

    category: str
    dispatch_value_inr: float
    approved_returns_inr: float
    returns_pct: float


@dataclass(frozen=True)
class ReasonLeakageRow:
    """Returns breakdown by return reason code."""

    return_reason_code: str
    approved_count: int
    approved_returns_inr: float
    pending_rejected_inr: float
    returns_pct: float


@dataclass(frozen=True)
class WarehouseFreightRow:
    """Warehouse-level freight spend and cost per delivered case."""

    warehouse_id: int
    warehouse_code: str
    warehouse_name: str
    region_name: str
    delivered_cases: float
    freight_total_inr: float
    freight_paid_inr: float
    freight_cost_per_case: float


@dataclass(frozen=True)
class CarrierFreightRow:
    """Carrier-level freight spend, invoice counts, and spend share."""

    carrier_id: str
    carrier_name: str
    invoice_count: int
    freight_total_inr: float
    freight_paid_inr: float
    disputed_pending_inr: float
    share_pct: float


@dataclass(frozen=True)
class LeakageResult:
    """Dispatch value, realized/unrealized returns, and freight breakdown."""

    dispatch_value_inr: float
    approved_returns_inr: float
    pending_or_rejected_returns_inr: float
    returns_pct_of_dispatch: float
    freight_available: bool
    by_category: list[CategoryLeakageRow]
    by_reason: list[ReasonLeakageRow]
    freight_total_inr: float = 0.0
    freight_paid_inr: float = 0.0
    freight_disputed_pending_inr: float = 0.0
    freight_cost_per_case: float = 0.0
    freight_by_warehouse: list[WarehouseFreightRow] = field(default_factory=list)
    freight_by_carrier: list[CarrierFreightRow] = field(default_factory=list)


@dataclass(frozen=True)
class CityCategoryPriceRow:
    """City x category price position summary vs. BazaarPulse competitor shelf."""

    city: str
    category: str
    sku_count: int
    avg_kestrel_mrp: float
    avg_competitor_price: float
    avg_gap_pct: float


@dataclass(frozen=True)
class SkuPriceComparisonRow:
    """SKU-level Kestrel MRP vs. BazaarPulse competitor shelf price comparison."""

    product_id: int
    sku_code: str
    product_name: str
    category: str
    city: str
    kestrel_mrp: float
    min_competitor_price: float
    avg_competitor_price: float
    gap_inr: float
    gap_pct: float
    retailer: str
    dispatch_value_inr: float


@dataclass(frozen=True)
class PricingResult:
    """Aggregated BazaarPulse price position comparison."""

    matched_listings: int
    unmatched_listings: int
    avg_gap_pct: float
    by_city_category: list[CityCategoryPriceRow]
    top_skus: list[SkuPriceComparisonRow]


@dataclass(frozen=True)
class DQAnomalyRow:
    """Single row from the analytical database data-quality summary."""

    anomaly_key: str
    description: str
    record_count: int
    notes: str | None


@dataclass(frozen=True)
class OverviewResult:
    """Executive Q1/quarter summary with optional YoY deltas and worst performers."""

    fy_label: str
    fy_quarter: str
    region_id: int | None
    region_name: str | None
    regional_manager: str | None
    uom: Literal["CASE", "EACH"]
    otif_grace_minutes: int
    fill_rate_pct: float
    case_fill_rate_pct: float
    each_fill_rate_pct: float
    cancellation_rate_pct: float
    otif_pct: float
    excursion_rate_per_100: float
    near_expiry_cases: int
    snapshot_date: str | None
    dispatch_value_inr: float
    approved_returns_inr: float
    returns_pct_of_dispatch: float
    prior_fy_label: str | None
    prior_fill_rate_pct: float | None
    yoy_fill_rate_delta_pp: float | None
    prior_otif_pct: float | None
    yoy_otif_delta_pp: float | None
    prior_excursion_rate_per_100: float | None
    yoy_excursion_delta_pp: float | None
    prior_returns_pct_of_dispatch: float | None
    yoy_returns_delta_pp: float | None
    worst_warehouses: list[WorstPerformerRow]
    worst_routes: list[WorstPerformerRow]
    worst_outlets: list[WorstPerformerRow]


class BaseRepository:
    """Parameterized SQLite query helper backed by a read-only DatabaseManager."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        """Initialize the repository with a DatabaseManager."""
        self._db = db_manager

    @property
    def db(self) -> DatabaseManager:
        """Expose the underlying DatabaseManager."""
        return self._db

    def fetch_all(self, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
        """Execute a parameterized SELECT query and return all rows."""
        with self._db.connection() as conn:
            return list(conn.execute(sql, tuple(params)).fetchall())

    def fetch_one(self, sql: str, params: Sequence[Any] = ()) -> sqlite3.Row | None:
        """Execute a parameterized SELECT query and return the first row or None."""
        with self._db.connection() as conn:
            return conn.execute(sql, tuple(params)).fetchone()

    def table_exists(self, table_name: str) -> bool:
        """Return True if a table exists in the connected SQLite database."""
        row = self.fetch_one(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        )
        return row is not None

    def validate_filter(self, ctx: FilterContext) -> None:
        """Validate filter syntax and verify calendar/region existence in the database."""
        if ctx.fy_quarter not in VALID_QUARTERS:
            raise ValueError(
                f"Invalid fy_quarter '{ctx.fy_quarter}'; expected one of {sorted(VALID_QUARTERS)}."
            )
        if ctx.uom not in VALID_UOMS:
            raise ValueError(
                f"Invalid uom '{ctx.uom}'; expected one of {sorted(VALID_UOMS)}."
            )
        if not (0 <= ctx.otif_grace_minutes <= MAX_OTIF_GRACE_MINUTES):
            raise ValueError(
                f"Invalid otif_grace_minutes {ctx.otif_grace_minutes}; "
                f"expected 0..{MAX_OTIF_GRACE_MINUTES}."
            )

        cal_row = self.fetch_one(
            "SELECT 1 FROM dim_calendar WHERE fy_label = ? AND fy_quarter = ? LIMIT 1",
            (ctx.fy_label, ctx.fy_quarter),
        )
        if cal_row is None:
            raise LookupError(
                f"Period ({ctx.fy_label}, {ctx.fy_quarter}) not found in dim_calendar."
            )

        if ctx.region_id is not None:
            reg_row = self.fetch_one(
                "SELECT 1 FROM dim_regions WHERE region_id = ? LIMIT 1",
                (ctx.region_id,),
            )
            if reg_row is None:
                raise LookupError(f"region_id {ctx.region_id} not found in dim_regions.")


class BaseAnalyticsService(ABC):
    """Abstract base class for analytical domain services."""

    def __init__(self, repo: BaseRepository) -> None:
        """Store the injected BaseRepository."""
        self._repo = repo

    @staticmethod
    def _region_clause(ctx: FilterContext, alias: str = "") -> tuple[str, list[Any]]:
        """Build an optional SQL AND region_id filter clause and parameter list."""
        if ctx.region_id is None:
            return "", []
        prefix = f"{alias}." if alias else ""
        return f" AND {prefix}region_id = ?", [ctx.region_id]

    @staticmethod
    def _safe_pct(numerator: float, denominator: float, scale: float = 100.0) -> float:
        """Compute rounded percentage/rate safely without division by zero."""
        if denominator <= 0:
            return 0.0
        return round((numerator / denominator) * scale, 2)
