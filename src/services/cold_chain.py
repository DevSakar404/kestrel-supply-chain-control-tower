"""Cold-chain excursion, near-expiry inventory, and RT06 returns domain service."""

from __future__ import annotations

from src.services.base import (
    BaseAnalyticsService,
    ColdChainMonthRow,
    ColdChainResult,
    FilterContext,
)


class ColdChainService(BaseAnalyticsService):
    """Analyzes chilled-SKU excursion exposure, near-expiry stock, and RT06 returns."""

    def get_cold_chain(self, ctx: FilterContext) -> ColdChainResult:
        """Return cold-chain KPIs and monthly excursion trend for the FilterContext."""
        self._repo.validate_filter(ctx)
        region_sql, region_params = self._region_clause(ctx)

        deliv_row = self._repo.fetch_one(
            f"""
            SELECT
                COUNT(*) AS chilled_deliveries,
                COALESCE(SUM(CASE WHEN temperature_excursion_flag = 1 THEN 1 ELSE 0 END), 0) AS excursions,
                COALESCE(SUM(CASE WHEN is_reefer = 0 THEN 1 ELSE 0 END), 0) AS non_reefer_chilled_deliveries,
                COALESCE(
                    SUM(CASE WHEN is_reefer = 0 AND temperature_excursion_flag = 1 THEN 1 ELSE 0 END),
                    0
                ) AS non_reefer_excursions
            FROM fact_deliveries
            WHERE fy_label = ? AND fy_quarter = ?{region_sql}
              AND is_chilled_delivery = 1
            """,
            [ctx.fy_label, ctx.fy_quarter, *region_params],
        )

        trend_rows = self._repo.fetch_all(
            f"""
            SELECT
                year_month,
                COUNT(*) AS chilled_deliveries,
                COALESCE(SUM(CASE WHEN temperature_excursion_flag = 1 THEN 1 ELSE 0 END), 0) AS excursions
            FROM fact_deliveries
            WHERE fy_label = ? AND fy_quarter = ?{region_sql}
              AND is_chilled_delivery = 1
            GROUP BY year_month
            ORDER BY year_month ASC
            """,
            [ctx.fy_label, ctx.fy_quarter, *region_params],
        )

        inv_row = self._repo.fetch_one(
            f"""
            SELECT
                MAX(snapshot_date) AS snapshot_date,
                COALESCE(
                    SUM(CASE WHEN days_to_expiry <= 30 AND available_cases > 0 THEN available_cases ELSE 0 END),
                    0
                ) AS near_expiry_cases
            FROM fact_inventory_snapshots
            WHERE fy_label = ? AND fy_quarter = ?{region_sql}
              AND snapshot_date = (
                  SELECT MAX(snapshot_date)
                  FROM fact_inventory_snapshots
                  WHERE fy_label = ? AND fy_quarter = ?{region_sql}
              )
            """,
            [ctx.fy_label, ctx.fy_quarter, *region_params, ctx.fy_label, ctx.fy_quarter, *region_params],
        )

        rt06_row = self._repo.fetch_one(
            f"""
            SELECT
                COALESCE(SUM(CASE WHEN is_realized_leakage = 1 THEN 1 ELSE 0 END), 0) AS rt06_returns_count,
                COALESCE(
                    SUM(CASE WHEN is_realized_leakage = 1 THEN credit_note_value_inr ELSE 0 END),
                    0.0
                ) AS rt06_returns_inr
            FROM fact_returns
            WHERE fy_label = ? AND fy_quarter = ?{region_sql}
              AND return_reason_code = 'RT06_COLD_CHAIN_BREACH'
            """,
            [ctx.fy_label, ctx.fy_quarter, *region_params],
        )

        chilled_deliveries = int(deliv_row["chilled_deliveries"]) if deliv_row else 0
        excursions = int(deliv_row["excursions"]) if deliv_row else 0
        non_reefer_chilled = int(deliv_row["non_reefer_chilled_deliveries"]) if deliv_row else 0
        non_reefer_excursions = int(deliv_row["non_reefer_excursions"]) if deliv_row else 0

        monthly_trend = [
            ColdChainMonthRow(
                year_month=str(row["year_month"]),
                chilled_deliveries=int(row["chilled_deliveries"]),
                excursions=int(row["excursions"]),
                excursion_rate_per_100=self._safe_pct(
                    int(row["excursions"]),
                    int(row["chilled_deliveries"]),
                ),
            )
            for row in trend_rows
        ]

        return ColdChainResult(
            chilled_deliveries=chilled_deliveries,
            excursions=excursions,
            excursion_rate_per_100=self._safe_pct(excursions, chilled_deliveries),
            non_reefer_chilled_deliveries=non_reefer_chilled,
            non_reefer_excursions=non_reefer_excursions,
            snapshot_date=str(inv_row["snapshot_date"]) if inv_row and inv_row["snapshot_date"] else None,
            near_expiry_cases=int(inv_row["near_expiry_cases"]) if inv_row else 0,
            rt06_returns_count=int(rt06_row["rt06_returns_count"]) if rt06_row else 0,
            rt06_returns_inr=round(float(rt06_row["rt06_returns_inr"]), 2) if rt06_row else 0.0,
            monthly_trend=monthly_trend,
        )
