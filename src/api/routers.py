"""FastAPI v1 routers for the Kestrel Provisions Control Tower."""

from __future__ import annotations

import dataclasses
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query

from src.api.deps import (
    get_ask_service,
    get_cold_chain_service,
    get_dq_service,
    get_leakage_service,
    get_overview_service,
    get_pricing_service,
    get_repository,
    get_service_kpi_service,
    get_settings,
)
from src.api.schemas import (
    AskRequest,
    AskResponse,
    ColdChainResponse,
    DQAnomalyItem,
    DQAuditResponse,
    FiltersResponse,
    HealthResponse,
    LeakageResponse,
    OverviewResponse,
    PricingResponse,
    QuarterFilterItem,
    RegionFilterItem,
    ServiceSummaryResponse,
    WorstPerformersResponse,
)
from src.core.config import Settings
from src.qa.engine import AskAnythingService
from src.services.base import BaseRepository, FilterContext
from src.services.cold_chain import ColdChainService
from src.services.dq_audit import DataQualityService
from src.services.leakage import LeakageService
from src.services.overview import OverviewService
from src.services.pricing import PricePositionService
from src.services.service_kpi import ServiceKPIService

router = APIRouter(prefix="/api/v1", tags=["control-tower"])


def _to_serializable(obj: Any) -> Any:
    """Convert dataclasses (recursively) into plain dicts/lists for Pydantic."""
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return dataclasses.asdict(obj)
    return obj


def get_filter_context(
    fy_label: str = Query("FY26-27", description="Financial year label, e.g. FY26-27"),
    fy_quarter: Literal["Q1", "Q2", "Q3", "Q4"] = Query(
        "Q1", description="Financial year quarter (Q1..Q4)"
    ),
    region_id: int | None = Query(None, ge=1, description="Optional region_id filter"),
    uom: Literal["CASE", "EACH"] = Query("CASE", description="Unit of measure"),
    otif_grace_minutes: int = Query(
        0, ge=0, le=1440, description="OTIF grace window in minutes (0..1440)"
    ),
) -> FilterContext:
    """Parse and validate common Control Tower filter query parameters."""
    return FilterContext(
        fy_label=fy_label,
        fy_quarter=fy_quarter,
        region_id=region_id,
        uom=uom,
        otif_grace_minutes=otif_grace_minutes,
    )


@router.get("/health", response_model=HealthResponse)
def health_check(
    settings: Settings = Depends(get_settings),
    repo: BaseRepository = Depends(get_repository),
) -> HealthResponse:
    """Return service health and analytical database connectivity status."""
    repo.fetch_one("SELECT 1 AS ok")
    return HealthResponse(status="ok", analytics_db=str(settings.analytics_db_path))


@router.get("/filters", response_model=FiltersResponse)
def get_filters(repo: BaseRepository = Depends(get_repository)) -> FiltersResponse:
    """Return available regions, chronological FY quarters, and UOM options."""
    region_rows = repo.fetch_all(
        """
        SELECT region_id, region_code, region_name, regional_manager, hq_city
        FROM dim_regions
        ORDER BY region_id
        """
    )
    quarter_rows = repo.fetch_all(
        """
        SELECT c.fy_label, c.fy_quarter, MIN(c.date) AS start_date
        FROM dim_calendar c
        INNER JOIN (
            SELECT DISTINCT fy_label, fy_quarter
            FROM fact_order_lines
        ) fol
          ON fol.fy_label = c.fy_label AND fol.fy_quarter = c.fy_quarter
        GROUP BY c.fy_label, c.fy_quarter
        ORDER BY start_date
        """
    )
    return FiltersResponse(
        regions=[RegionFilterItem(**dict(row)) for row in region_rows],
        quarters=[
            QuarterFilterItem(
                fy_label=row["fy_label"],
                fy_quarter=row["fy_quarter"],
            )
            for row in quarter_rows
        ],
        uoms=["CASE", "EACH"],
    )


@router.get("/overview", response_model=OverviewResponse)
def get_overview(
    ctx: FilterContext = Depends(get_filter_context),
    svc: OverviewService = Depends(get_overview_service),
) -> OverviewResponse:
    """Return executive overview KPIs with optional YoY deltas."""
    return OverviewResponse.model_validate(_to_serializable(svc.get_overview(ctx)))


@router.get("/service/summary", response_model=ServiceSummaryResponse)
def get_service_summary(
    ctx: FilterContext = Depends(get_filter_context),
    svc: ServiceKPIService = Depends(get_service_kpi_service),
) -> ServiceSummaryResponse:
    """Return lightweight service KPI summary without YoY or worst-performer lists."""
    return ServiceSummaryResponse.model_validate(_to_serializable(svc.get_summary(ctx)))


@router.get("/service/worst", response_model=WorstPerformersResponse)
def get_worst_performers(
    ctx: FilterContext = Depends(get_filter_context),
    limit: int = Query(10, ge=1, le=50),
    min_orders: int = Query(5, ge=1, le=100),
    svc: ServiceKPIService = Depends(get_service_kpi_service),
) -> WorstPerformersResponse:
    """Return worst-performing warehouses, routes, and outlets."""
    return WorstPerformersResponse.model_validate(
        _to_serializable(svc.get_worst_performers(ctx, limit=limit, min_orders=min_orders))
    )


@router.get("/cold-chain", response_model=ColdChainResponse)
def get_cold_chain(
    ctx: FilterContext = Depends(get_filter_context),
    svc: ColdChainService = Depends(get_cold_chain_service),
) -> ColdChainResponse:
    """Return cold chain excursions, non-reefer exposure, and near-expiry stock."""
    return ColdChainResponse.model_validate(_to_serializable(svc.get_cold_chain(ctx)))


@router.get("/leakage", response_model=LeakageResponse)
def get_leakage(
    ctx: FilterContext = Depends(get_filter_context),
    svc: LeakageService = Depends(get_leakage_service),
) -> LeakageResponse:
    """Return dispatch value, realized/pending returns leakage, and freight status."""
    return LeakageResponse.model_validate(_to_serializable(svc.get_leakage(ctx)))


@router.get("/pricing", response_model=PricingResponse)
def get_pricing(
    city: str | None = Query(None, description="Optional normalized city filter"),
    category: str | None = Query(None, description="Optional product category filter"),
    min_match_score: float = Query(0.75, ge=0.0, le=1.0, description="Minimum SKU match confidence"),
    limit: int = Query(20, ge=1, le=100, description="Maximum top SKUs to return"),
    svc: PricePositionService = Depends(get_pricing_service),
) -> PricingResponse:
    """Return BazaarPulse competitor MRP vs. shelf price position."""
    return PricingResponse.model_validate(
        _to_serializable(
            svc.get_pricing(
                city=city,
                category=category,
                min_match_score=min_match_score,
                limit=limit,
            )
        )
    )


@router.get("/dq-audit", response_model=DQAuditResponse)
def get_dq_audit(
    svc: DataQualityService = Depends(get_dq_service),
) -> DQAuditResponse:
    """Return data quality anomalies logged during analytical ETL."""
    rows = svc.list_anomalies()
    return DQAuditResponse(
        anomalies=[DQAnomalyItem.model_validate(_to_serializable(r)) for r in rows]
    )


@router.post("/ask", response_model=AskResponse)
def ask_anything(
    payload: AskRequest,
    svc: AskAnythingService = Depends(get_ask_service),
) -> AskResponse:
    """Answer a plain-English supply chain question grounded in analytics.db."""
    ctx = FilterContext(
        fy_label=payload.fy_label,
        fy_quarter=payload.fy_quarter,
        region_id=payload.region_id,
        uom=payload.uom,
        otif_grace_minutes=payload.otif_grace_minutes,
    )
    result = svc.ask(payload.question, ctx)
    return AskResponse.model_validate(_to_serializable(result))
