"""Executive overview domain service combining KPIs, YoY deltas, and worst performers."""

from __future__ import annotations

import re

from src.services.base import (
    BaseAnalyticsService,
    BaseRepository,
    FilterContext,
    OverviewResult,
)
from src.services.cold_chain import ColdChainService
from src.services.leakage import LeakageService
from src.services.service_kpi import ServiceKPIService

_FY_PATTERN = re.compile(r"^FY(\d{2})-(\d{2})$")


class OverviewService(BaseAnalyticsService):
    """Composes Service, Cold Chain, and Leakage services for the executive overview."""

    def __init__(
        self,
        service_kpi: ServiceKPIService,
        cold_chain: ColdChainService,
        leakage: LeakageService,
        repo: BaseRepository,
    ) -> None:
        """Initialize with domain services and shared repository."""
        super().__init__(repo)
        self._service_kpi = service_kpi
        self._cold_chain = cold_chain
        self._leakage = leakage

    def get_overview(self, ctx: FilterContext) -> OverviewResult:
        """Return executive KPIs, optional YoY deltas, and top-5 worst performers."""
        self._repo.validate_filter(ctx)

        region_name: str | None = None
        regional_manager: str | None = None
        if ctx.region_id is not None:
            reg_row = self._repo.fetch_one(
                "SELECT region_name, regional_manager FROM dim_regions WHERE region_id = ?",
                (ctx.region_id,),
            )
            if reg_row is not None:
                region_name = str(reg_row["region_name"])
                regional_manager = str(reg_row["regional_manager"])

        kpi = self._service_kpi.get_summary(ctx)
        worst = self._service_kpi.get_worst_performers(ctx, limit=5, min_orders=5)
        cc = self._cold_chain.get_cold_chain(ctx)
        lk = self._leakage.get_leakage(ctx)

        prior_fy_label = self._compute_prior_fy_label(ctx.fy_label)
        prior_fill_rate_pct: float | None = None
        yoy_fill_rate_delta_pp: float | None = None
        prior_otif_pct: float | None = None
        yoy_otif_delta_pp: float | None = None
        prior_excursion_rate_per_100: float | None = None
        yoy_excursion_delta_pp: float | None = None
        prior_returns_pct_of_dispatch: float | None = None
        yoy_returns_delta_pp: float | None = None

        if (
            kpi.total_orders > 0
            and prior_fy_label is not None
            and self._has_period_data(prior_fy_label, ctx.fy_quarter)
        ):
            prior_ctx = FilterContext(
                fy_label=prior_fy_label,
                fy_quarter=ctx.fy_quarter,
                region_id=ctx.region_id,
                uom=ctx.uom,
                otif_grace_minutes=ctx.otif_grace_minutes,
            )
            prior_kpi = self._service_kpi.get_summary(prior_ctx)
            prior_cc = self._cold_chain.get_cold_chain(prior_ctx)
            prior_lk = self._leakage.get_leakage(prior_ctx)

            prior_fill_rate_pct = prior_kpi.fill_rate_pct
            yoy_fill_rate_delta_pp = round(kpi.fill_rate_pct - prior_kpi.fill_rate_pct, 2)
            prior_otif_pct = prior_kpi.otif_pct
            yoy_otif_delta_pp = round(kpi.otif_pct - prior_kpi.otif_pct, 2)
            prior_excursion_rate_per_100 = prior_cc.excursion_rate_per_100
            yoy_excursion_delta_pp = round(
                cc.excursion_rate_per_100 - prior_cc.excursion_rate_per_100, 2
            )
            prior_returns_pct_of_dispatch = prior_lk.returns_pct_of_dispatch
            yoy_returns_delta_pp = round(
                lk.returns_pct_of_dispatch - prior_lk.returns_pct_of_dispatch, 2
            )
        else:
            prior_fy_label = None

        return OverviewResult(
            fy_label=ctx.fy_label,
            fy_quarter=ctx.fy_quarter,
            region_id=ctx.region_id,
            region_name=region_name,
            regional_manager=regional_manager,
            uom=ctx.uom,
            otif_grace_minutes=ctx.otif_grace_minutes,
            fill_rate_pct=kpi.fill_rate_pct,
            case_fill_rate_pct=kpi.case_fill_rate_pct,
            each_fill_rate_pct=kpi.each_fill_rate_pct,
            cancellation_rate_pct=kpi.cancellation_rate_pct,
            otif_pct=kpi.otif_pct,
            excursion_rate_per_100=cc.excursion_rate_per_100,
            near_expiry_cases=cc.near_expiry_cases,
            snapshot_date=cc.snapshot_date,
            dispatch_value_inr=lk.dispatch_value_inr,
            approved_returns_inr=lk.approved_returns_inr,
            returns_pct_of_dispatch=lk.returns_pct_of_dispatch,
            prior_fy_label=prior_fy_label,
            prior_fill_rate_pct=prior_fill_rate_pct,
            yoy_fill_rate_delta_pp=yoy_fill_rate_delta_pp,
            prior_otif_pct=prior_otif_pct,
            yoy_otif_delta_pp=yoy_otif_delta_pp,
            prior_excursion_rate_per_100=prior_excursion_rate_per_100,
            yoy_excursion_delta_pp=yoy_excursion_delta_pp,
            prior_returns_pct_of_dispatch=prior_returns_pct_of_dispatch,
            yoy_returns_delta_pp=yoy_returns_delta_pp,
            worst_warehouses=worst.warehouses,
            worst_routes=worst.routes,
            worst_outlets=worst.outlets,
        )

    @staticmethod
    def _compute_prior_fy_label(fy_label: str) -> str | None:
        """Compute the previous financial year label (e.g., FY26-27 -> FY25-26)."""
        match = _FY_PATTERN.match(fy_label)
        if not match:
            return None
        start_yy = int(match.group(1))
        end_yy = int(match.group(2))
        if start_yy <= 0 or end_yy <= 0:
            return None
        return f"FY{start_yy - 1:02d}-{end_yy - 1:02d}"

    def _has_period_data(self, fy_label: str, fy_quarter: str) -> bool:
        """Return True if the period exists in dim_calendar and has fact_order_lines rows."""
        cal_row = self._repo.fetch_one(
            "SELECT 1 FROM dim_calendar WHERE fy_label = ? AND fy_quarter = ? LIMIT 1",
            (fy_label, fy_quarter),
        )
        if cal_row is None:
            return False
        fact_row = self._repo.fetch_one(
            "SELECT 1 FROM fact_order_lines WHERE fy_label = ? AND fy_quarter = ? LIMIT 1",
            (fy_label, fy_quarter),
        )
        return fact_row is not None
