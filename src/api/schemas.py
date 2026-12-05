"""Pydantic v2 response schemas for the Control Tower API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class _StrictModel(BaseModel):
    """Base schema mapping dataclass DTOs cleanly with strict field validation."""

    model_config = ConfigDict(from_attributes=True)


class HealthResponse(_StrictModel):
    """Response payload for GET /api/v1/health."""

    status: str
    analytics_db: str


class RegionFilterItem(_StrictModel):
    """Region metadata item for filter dropdowns."""

    region_id: int
    region_code: str
    region_name: str
    regional_manager: str
    hq_city: str | None = None


class QuarterFilterItem(_StrictModel):
    """Financial year quarter item for filter dropdowns."""

    fy_label: str
    fy_quarter: str


class FiltersResponse(_StrictModel):
    """Response payload for GET /api/v1/filters."""

    regions: list[RegionFilterItem]
    quarters: list[QuarterFilterItem]
    uoms: list[Literal["CASE", "EACH"]]


class ServiceSummaryResponse(_StrictModel):
    """Response payload for GET /api/v1/service/summary."""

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


class WorstPerformerItem(_StrictModel):
    """Single worst-performing warehouse, route, or outlet row."""

    entity_id: int
    code: str
    name: str
    region_name: str
    orders_count: int
    deliveries_count: int
    fill_rate_pct: float
    otif_pct: float
    late_2h_pct: float


class WorstPerformersResponse(_StrictModel):
    """Response payload for GET /api/v1/service/worst."""

    warehouses: list[WorstPerformerItem]
    routes: list[WorstPerformerItem]
    outlets: list[WorstPerformerItem]


class OverviewResponse(_StrictModel):
    """Response payload for GET /api/v1/overview."""

    fy_label: str
    fy_quarter: str
    region_id: int | None = None
    region_name: str | None = None
    regional_manager: str | None = None
    uom: Literal["CASE", "EACH"]
    otif_grace_minutes: int = 0
    fill_rate_pct: float
    case_fill_rate_pct: float
    each_fill_rate_pct: float
    cancellation_rate_pct: float
    otif_pct: float
    excursion_rate_per_100: float
    near_expiry_cases: int
    snapshot_date: str | None = None
    dispatch_value_inr: float
    approved_returns_inr: float
    returns_pct_of_dispatch: float
    prior_fy_label: str | None = None
    prior_fill_rate_pct: float | None = None
    yoy_fill_rate_delta_pp: float | None = None
    prior_otif_pct: float | None = None
    yoy_otif_delta_pp: float | None = None
    prior_excursion_rate_per_100: float | None = None
    yoy_excursion_delta_pp: float | None = None
    prior_returns_pct_of_dispatch: float | None = None
    yoy_returns_delta_pp: float | None = None
    worst_warehouses: list[WorstPerformerItem]
    worst_routes: list[WorstPerformerItem]
    worst_outlets: list[WorstPerformerItem]


class ColdChainMonthItem(_StrictModel):
    """Monthly chilled excursion trend row."""

    year_month: str
    chilled_deliveries: int
    excursions: int
    excursion_rate_per_100: float


class ColdChainResponse(_StrictModel):
    """Response payload for GET /api/v1/cold-chain."""

    chilled_deliveries: int
    excursions: int
    excursion_rate_per_100: float
    non_reefer_chilled_deliveries: int
    non_reefer_excursions: int
    snapshot_date: str | None = None
    near_expiry_cases: int
    rt06_returns_count: int
    rt06_returns_inr: float
    monthly_trend: list[ColdChainMonthItem]


class CategoryLeakageItem(_StrictModel):
    """Category-level dispatch value and realized returns row."""

    category: str
    dispatch_value_inr: float
    approved_returns_inr: float
    returns_pct: float


class ReasonLeakageItem(_StrictModel):
    """Reason-code-level returns breakdown row."""

    return_reason_code: str
    approved_count: int
    approved_returns_inr: float
    pending_rejected_inr: float
    returns_pct: float


class WarehouseFreightItem(_StrictModel):
    """Warehouse-level freight spend and cost per delivered case."""

    warehouse_id: int
    warehouse_code: str
    warehouse_name: str
    region_name: str
    delivered_cases: float
    freight_total_inr: float
    freight_paid_inr: float
    freight_cost_per_case: float


class CarrierFreightItem(_StrictModel):
    """Carrier-level freight spend, invoice counts, and spend share."""

    carrier_id: str
    carrier_name: str
    invoice_count: int
    freight_total_inr: float
    freight_paid_inr: float
    disputed_pending_inr: float
    share_pct: float


class LeakageResponse(_StrictModel):
    """Response payload for GET /api/v1/leakage."""

    dispatch_value_inr: float
    approved_returns_inr: float
    pending_or_rejected_returns_inr: float
    returns_pct_of_dispatch: float
    freight_available: bool
    by_category: list[CategoryLeakageItem]
    by_reason: list[ReasonLeakageItem]
    freight_total_inr: float = 0.0
    freight_paid_inr: float = 0.0
    freight_disputed_pending_inr: float = 0.0
    freight_cost_per_case: float = 0.0
    freight_by_warehouse: list[WarehouseFreightItem] = Field(default_factory=list)
    freight_by_carrier: list[CarrierFreightItem] = Field(default_factory=list)


class CityCategoryPriceItem(_StrictModel):
    """City x category price position summary vs. BazaarPulse competitor shelf."""

    city: str
    category: str
    sku_count: int
    avg_kestrel_mrp: float
    avg_competitor_price: float
    avg_gap_pct: float


class SkuPriceComparisonItem(_StrictModel):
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


class PricingResponse(_StrictModel):
    """Response payload for GET /api/v1/pricing."""

    matched_listings: int
    unmatched_listings: int
    avg_gap_pct: float
    by_city_category: list[CityCategoryPriceItem]
    top_skus: list[SkuPriceComparisonItem]


class DQAnomalyItem(_StrictModel):
    """Single data quality anomaly entry from dq_summary."""

    anomaly_key: str
    description: str
    record_count: int
    notes: str | None = None


class DQAuditResponse(_StrictModel):
    """Response payload for GET /api/v1/dq-audit."""

    anomalies: list[DQAnomalyItem]


class AskRequest(_StrictModel):
    """Request payload for POST /api/v1/ask."""

    question: str = Field(..., min_length=3, max_length=500)
    fy_label: str = "FY26-27"
    fy_quarter: Literal["Q1", "Q2", "Q3", "Q4"] = "Q1"
    region_id: int | None = Field(None, ge=1)
    uom: Literal["CASE", "EACH"] = "CASE"
    otif_grace_minutes: int = Field(0, ge=0, le=1440)

    @field_validator("question", mode="before")
    @classmethod
    def _strip_question(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value


class AskResponse(_StrictModel):
    """Response payload for POST /api/v1/ask."""

    question: str
    answer_text: str
    columns: list[str]
    rows: list[dict[str, Any]]
    sql_used: str
    mode: str
    caveats: list[str]
    trace_id: str = ""
    latency_ms: float = 0.0
