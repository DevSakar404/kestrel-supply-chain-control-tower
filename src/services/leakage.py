"""Returns leakage and dispatch value domain service."""

from __future__ import annotations

from src.services.base import (
    BaseAnalyticsService,
    CarrierFreightRow,
    CategoryLeakageRow,
    FilterContext,
    LeakageResult,
    ReasonLeakageRow,
    WarehouseFreightRow,
)

def _dispatch_value_expr(alias: str = "") -> str:
    """Return SQL expression for true delivered dispatch value."""
    prefix = f"{alias}." if alias else ""
    return (
        f"{prefix}delivered_qty * {prefix}unit_price_inr "
        f"* (1.0 - COALESCE({prefix}line_discount_pct, 0) / 100.0)"
    )


class LeakageService(BaseAnalyticsService):
    """Computes dispatch value, realized/unrealized returns leakage, and category/reason splits."""

    def get_leakage(self, ctx: FilterContext) -> LeakageResult:
        """Return returns leakage and dispatch value metrics for the FilterContext."""
        self._repo.validate_filter(ctx)
        region_sql, region_params = self._region_clause(ctx)
        region_fol_sql, region_fol_params = self._region_clause(ctx, alias="fol")
        region_fr_sql, region_fr_params = self._region_clause(ctx, alias="fr")

        dispatch_row = self._repo.fetch_one(
            f"""
            SELECT COALESCE(SUM({_dispatch_value_expr()}), 0.0) AS dispatch_value_inr
            FROM fact_order_lines
            WHERE fy_label = ? AND fy_quarter = ?{region_sql}
              AND include_in_fill_rate = 1
            """,
            [ctx.fy_label, ctx.fy_quarter, *region_params],
        )

        returns_row = self._repo.fetch_one(
            f"""
            SELECT
                COALESCE(SUM(CASE WHEN is_realized_leakage = 1 THEN credit_note_value_inr ELSE 0 END), 0.0) AS approved_returns_inr,
                COALESCE(SUM(CASE WHEN is_realized_leakage = 0 THEN credit_note_value_inr ELSE 0 END), 0.0) AS pending_or_rejected_returns_inr
            FROM fact_returns
            WHERE fy_label = ? AND fy_quarter = ?{region_sql}
            """,
            [ctx.fy_label, ctx.fy_quarter, *region_params],
        )

        cat_dispatch_rows = self._repo.fetch_all(
            f"""
            SELECT
                COALESCE(p.category, 'Unknown') AS category,
                COALESCE(SUM({_dispatch_value_expr('fol')}), 0.0) AS dispatch_value_inr
            FROM fact_order_lines fol
            LEFT JOIN dim_products p ON p.product_id = fol.product_id
            WHERE fol.fy_label = ? AND fol.fy_quarter = ?{region_fol_sql}
              AND fol.include_in_fill_rate = 1
            GROUP BY COALESCE(p.category, 'Unknown')
            """,
            [ctx.fy_label, ctx.fy_quarter, *region_fol_params],
        )

        cat_return_rows = self._repo.fetch_all(
            f"""
            SELECT
                COALESCE(p.category, 'Unknown') AS category,
                COALESCE(SUM(CASE WHEN fr.is_realized_leakage = 1 THEN fr.credit_note_value_inr ELSE 0 END), 0.0) AS approved_returns_inr
            FROM fact_returns fr
            LEFT JOIN dim_products p ON p.product_id = fr.product_id
            WHERE fr.fy_label = ? AND fr.fy_quarter = ?{region_fr_sql}
            GROUP BY COALESCE(p.category, 'Unknown')
            """,
            [ctx.fy_label, ctx.fy_quarter, *region_fr_params],
        )

        reason_rows = self._repo.fetch_all(
            f"""
            SELECT
                return_reason_code,
                COALESCE(SUM(CASE WHEN is_realized_leakage = 1 THEN 1 ELSE 0 END), 0) AS approved_count,
                COALESCE(SUM(CASE WHEN is_realized_leakage = 1 THEN credit_note_value_inr ELSE 0 END), 0.0) AS approved_returns_inr,
                COALESCE(SUM(CASE WHEN is_realized_leakage = 0 THEN credit_note_value_inr ELSE 0 END), 0.0) AS pending_rejected_inr
            FROM fact_returns
            WHERE fy_label = ? AND fy_quarter = ?{region_sql}
            GROUP BY return_reason_code
            ORDER BY approved_returns_inr DESC, pending_rejected_inr DESC
            """,
            [ctx.fy_label, ctx.fy_quarter, *region_params],
        )

        dispatch_by_cat = {
            str(row["category"]): float(row["dispatch_value_inr"])
            for row in cat_dispatch_rows
        }
        returns_by_cat = {
            str(row["category"]): float(row["approved_returns_inr"])
            for row in cat_return_rows
        }
        all_categories = set(dispatch_by_cat) | set(returns_by_cat)
        by_category = sorted(
            (
                CategoryLeakageRow(
                    category=cat,
                    dispatch_value_inr=round(dispatch_by_cat.get(cat, 0.0), 2),
                    approved_returns_inr=round(returns_by_cat.get(cat, 0.0), 2),
                    returns_pct=self._safe_pct(
                        returns_by_cat.get(cat, 0.0),
                        dispatch_by_cat.get(cat, 0.0),
                    ),
                )
                for cat in all_categories
            ),
            key=lambda row: (-row.approved_returns_inr, -row.dispatch_value_inr, row.category),
        )

        dispatch_value = float(dispatch_row["dispatch_value_inr"]) if dispatch_row else 0.0
        approved_returns = float(returns_row["approved_returns_inr"]) if returns_row else 0.0
        pending_rejected = (
            float(returns_row["pending_or_rejected_returns_inr"]) if returns_row else 0.0
        )

        by_reason = [
            ReasonLeakageRow(
                return_reason_code=str(row["return_reason_code"]),
                approved_count=int(row["approved_count"]),
                approved_returns_inr=round(float(row["approved_returns_inr"]), 2),
                pending_rejected_inr=round(float(row["pending_rejected_inr"]), 2),
                returns_pct=self._safe_pct(
                    float(row["approved_returns_inr"]), dispatch_value
                ),
            )
            for row in reason_rows
        ]

        freight = self._get_freight_metrics(ctx)

        return LeakageResult(
            dispatch_value_inr=round(dispatch_value, 2),
            approved_returns_inr=round(approved_returns, 2),
            pending_or_rejected_returns_inr=round(pending_rejected, 2),
            returns_pct_of_dispatch=self._safe_pct(approved_returns, dispatch_value),
            freight_available=freight["freight_available"],
            by_category=by_category,
            by_reason=by_reason,
            freight_total_inr=freight["freight_total_inr"],
            freight_paid_inr=freight["freight_paid_inr"],
            freight_disputed_pending_inr=freight["freight_disputed_pending_inr"],
            freight_cost_per_case=freight["freight_cost_per_case"],
            freight_by_warehouse=freight["freight_by_warehouse"],
            freight_by_carrier=freight["freight_by_carrier"],
        )

    def _get_freight_metrics(self, ctx: FilterContext) -> dict[str, object]:
        """Compute freight totals, cost per delivered case, and warehouse/carrier breakdowns."""
        empty: dict[str, object] = {
            "freight_available": False,
            "freight_total_inr": 0.0,
            "freight_paid_inr": 0.0,
            "freight_disputed_pending_inr": 0.0,
            "freight_cost_per_case": 0.0,
            "freight_by_warehouse": [],
            "freight_by_carrier": [],
        }
        if not self._repo.table_exists("ext_freight_invoices"):
            return empty
        has_rows = self._repo.fetch_one("SELECT 1 FROM ext_freight_invoices LIMIT 1")
        if has_rows is None:
            return empty

        region_fi_sql, region_fi_params = self._region_clause(ctx, alias="fi")
        region_fol_sql, region_fol_params = self._region_clause(ctx, alias="fol")

        totals_row = self._repo.fetch_one(
            f"""
            SELECT
                COALESCE(SUM(fi.total_cost_inr), 0.0) AS freight_total_inr,
                COALESCE(SUM(CASE WHEN UPPER(fi.status) = 'PAID' THEN fi.total_cost_inr ELSE 0.0 END), 0.0) AS freight_paid_inr,
                COALESCE(SUM(CASE WHEN UPPER(fi.status) IN ('DISPUTED', 'PENDING') THEN fi.total_cost_inr ELSE 0.0 END), 0.0) AS freight_disputed_pending_inr
            FROM ext_freight_invoices fi
            WHERE fi.fy_label = ? AND fi.fy_quarter = ?{region_fi_sql}
            """,
            [ctx.fy_label, ctx.fy_quarter, *region_fi_params],
        )

        freight_total = float(totals_row["freight_total_inr"]) if totals_row else 0.0
        freight_paid = float(totals_row["freight_paid_inr"]) if totals_row else 0.0
        freight_disputed = (
            float(totals_row["freight_disputed_pending_inr"]) if totals_row else 0.0
        )

        wh_rows = self._repo.fetch_all(
            f"""
            WITH wh_freight AS (
                SELECT
                    fi.warehouse_id,
                    COALESCE(SUM(fi.total_cost_inr), 0.0) AS freight_total_inr,
                    COALESCE(SUM(CASE WHEN UPPER(fi.status) = 'PAID' THEN fi.total_cost_inr ELSE 0.0 END), 0.0) AS freight_paid_inr
                FROM ext_freight_invoices fi
                WHERE fi.fy_label = ? AND fi.fy_quarter = ?{region_fi_sql}
                  AND fi.warehouse_id IS NOT NULL
                GROUP BY fi.warehouse_id
            ),
            wh_cases AS (
                SELECT
                    fol.warehouse_id,
                    COALESCE(SUM(fol.delivered_cases), 0.0) AS delivered_cases
                FROM fact_order_lines fol
                WHERE fol.fy_label = ? AND fol.fy_quarter = ?{region_fol_sql}
                  AND fol.include_in_fill_rate = 1
                GROUP BY fol.warehouse_id
            )
            SELECT
                w.warehouse_id,
                w.warehouse_code,
                w.warehouse_name,
                COALESCE(r.region_name, 'Unknown') AS region_name,
                COALESCE(wc.delivered_cases, 0.0) AS delivered_cases,
                wf.freight_total_inr,
                wf.freight_paid_inr
            FROM wh_freight wf
            INNER JOIN dim_warehouses w ON w.warehouse_id = wf.warehouse_id
            LEFT JOIN dim_regions r ON r.region_id = w.region_id
            LEFT JOIN wh_cases wc ON wc.warehouse_id = wf.warehouse_id
            ORDER BY wf.freight_total_inr DESC, w.warehouse_code ASC
            """,
            [
                ctx.fy_label,
                ctx.fy_quarter,
                *region_fi_params,
                ctx.fy_label,
                ctx.fy_quarter,
                *region_fol_params,
            ],
        )

        freight_by_warehouse = [
            WarehouseFreightRow(
                warehouse_id=int(row["warehouse_id"]),
                warehouse_code=str(row["warehouse_code"]),
                warehouse_name=str(row["warehouse_name"]),
                region_name=str(row["region_name"]),
                delivered_cases=round(float(row["delivered_cases"]), 2),
                freight_total_inr=round(float(row["freight_total_inr"]), 2),
                freight_paid_inr=round(float(row["freight_paid_inr"]), 2),
                freight_cost_per_case=self._safe_pct(
                    float(row["freight_total_inr"]),
                    float(row["delivered_cases"]),
                    scale=1.0,
                ),
            )
            for row in wh_rows
        ]

        cases_row = self._repo.fetch_one(
            f"""
            SELECT COALESCE(SUM(fol.delivered_cases), 0.0) AS total_delivered_cases
            FROM fact_order_lines fol
            WHERE fol.fy_label = ? AND fol.fy_quarter = ?{region_fol_sql}
              AND fol.include_in_fill_rate = 1
            """,
            [ctx.fy_label, ctx.fy_quarter, *region_fol_params],
        )
        total_delivered_cases = (
            float(cases_row["total_delivered_cases"]) if cases_row else 0.0
        )
        freight_cost_per_case = self._safe_pct(
            freight_total, total_delivered_cases, scale=1.0
        )

        carrier_rows = self._repo.fetch_all(
            f"""
            SELECT
                fi.carrier_id,
                COALESCE(MAX(fi.carrier_name), fi.carrier_id) AS carrier_name,
                COUNT(*) AS invoice_count,
                COALESCE(SUM(fi.total_cost_inr), 0.0) AS freight_total_inr,
                COALESCE(SUM(CASE WHEN UPPER(fi.status) = 'PAID' THEN fi.total_cost_inr ELSE 0.0 END), 0.0) AS freight_paid_inr,
                COALESCE(SUM(CASE WHEN UPPER(fi.status) IN ('DISPUTED', 'PENDING') THEN fi.total_cost_inr ELSE 0.0 END), 0.0) AS disputed_pending_inr
            FROM ext_freight_invoices fi
            WHERE fi.fy_label = ? AND fi.fy_quarter = ?{region_fi_sql}
            GROUP BY fi.carrier_id
            ORDER BY freight_total_inr DESC, fi.carrier_id ASC
            """,
            [ctx.fy_label, ctx.fy_quarter, *region_fi_params],
        )

        freight_by_carrier = [
            CarrierFreightRow(
                carrier_id=str(row["carrier_id"]),
                carrier_name=str(row["carrier_name"]),
                invoice_count=int(row["invoice_count"]),
                freight_total_inr=round(float(row["freight_total_inr"]), 2),
                freight_paid_inr=round(float(row["freight_paid_inr"]), 2),
                disputed_pending_inr=round(float(row["disputed_pending_inr"]), 2),
                share_pct=self._safe_pct(float(row["freight_total_inr"]), freight_total),
            )
            for row in carrier_rows
        ]

        return {
            "freight_available": True,
            "freight_total_inr": round(freight_total, 2),
            "freight_paid_inr": round(freight_paid, 2),
            "freight_disputed_pending_inr": round(freight_disputed, 2),
            "freight_cost_per_case": freight_cost_per_case,
            "freight_by_warehouse": freight_by_warehouse,
            "freight_by_carrier": freight_by_carrier,
        }
