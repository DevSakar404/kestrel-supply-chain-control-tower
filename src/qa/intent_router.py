"""Deterministic, offline-safe natural-language to SQL intent router."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import re
from typing import Any

from src.services.base import BaseRepository, FilterContext

_CITIES = ("mumbai", "bengaluru", "bangalore", "chennai", "delhi")
_REGIONS = ("west", "south", "north", "east", "central")


@dataclass(frozen=True)
class IntentMatch:
    """Resolved deterministic SQL query and answer formatter for a user question."""

    intent_name: str
    sql: str
    params: tuple[Any, ...] = ()
    answer_builder: Callable[[list[dict[str, Any]], FilterContext], str] = field(
        default=lambda rows, _ctx: f"Returned {len(rows)} rows."
    )
    caveats: list[str] = field(default_factory=list)


class IntentRouter:
    """Matches common operational questions to verified read-only SQL templates."""

    def __init__(self, repo: BaseRepository) -> None:
        """Initialize the router with a repository for table-existence checks."""
        self._repo = repo

    def match(
        self,
        question: str,
        ctx: FilterContext | None = None,
    ) -> IntentMatch | None:
        """Return an IntentMatch if *question* matches a known analytical pattern."""
        active_ctx = ctx or FilterContext()
        q = " ".join(question.lower().split())

        if self._is_diagnostic_fill_rate(q):
            return self._build_diagnostic_fill_rate(q, active_ctx)
        if self._is_case_vs_each(q):
            return self._build_case_vs_each(active_ctx)
        if self._is_q1_lowest_fill_rate(q):
            return self._build_q1_lowest_fill_rate(q, active_ctx)
        if self._is_q2_otif_by_region(q):
            return self._build_q2_otif_by_region(active_ctx)
        if self._is_q3_returns_category_reason(q):
            return self._build_q3_returns_category_reason(q, active_ctx)
        if self._is_q4_excursions_by_month(q):
            return self._build_q4_excursions_by_month(q, active_ctx)
        if self._is_q5_late_routes(q):
            return self._build_q5_late_routes(q, active_ctx)
        if self._is_q6_top20_pricing(q):
            return self._build_q6_top20_pricing(q)
        if self._is_q7_freight_by_warehouse(q):
            return self._build_q7_freight_by_warehouse(q, active_ctx)
        if self._is_q8_discontinued_outlets(q):
            return self._build_q8_discontinued_outlets(q, active_ctx)
        if self._is_near_expiry_stock(q):
            return self._build_near_expiry_stock()
        return None

    # ------------------------------------------------------------------
    # Intent predicates
    # ------------------------------------------------------------------

    @staticmethod
    def _is_q1_lowest_fill_rate(q: str) -> bool:
        has_rank = any(w in q for w in ("lowest", "worst", "bottom", "poor"))
        has_metric = "fill rate" in q or "fill-rate" in q
        has_entity = any(w in q for w in ("outlet", "store", "customer"))
        return has_rank and has_metric and has_entity

    @staticmethod
    def _is_q2_otif_by_region(q: str) -> bool:
        return "otif" in q and ("region" in q or "quarter" in q)

    @staticmethod
    def _is_q3_returns_category_reason(q: str) -> bool:
        has_ret = any(w in q for w in ("return", "returns", "credit note"))
        has_dim = any(w in q for w in ("categor", "reason"))
        return has_ret and has_dim

    @staticmethod
    def _is_q4_excursions_by_month(q: str) -> bool:
        has_exc = "excursion" in q or ("temperature" in q and "chilled" in q)
        has_time = "month" in q or "chilled" in q
        return has_exc and has_time

    @staticmethod
    def _is_q5_late_routes(q: str) -> bool:
        has_route = "route" in q
        has_late = any(
            w in q
            for w in ("two hour", "2 hour", "2h", "late", "one delivery in ten", "1 in 10", "10%")
        )
        return has_route and has_late

    @staticmethod
    def _is_q6_top20_pricing(q: str) -> bool:
        has_top = any(w in q for w in ("top 20", "top twenty", "20 sku", "twenty sku"))
        has_price = any(w in q for w in ("mrp", "competitor", "bazaarpulse", "price"))
        return (has_top and has_price) or ("mrp" in q and "competitor" in q)

    @staticmethod
    def _is_q7_freight_by_warehouse(q: str) -> bool:
        return (
            "freight" in q
            and "carrier" not in q
            and any(w in q for w in ("warehouse", "case", "quarter", "cost"))
        )

    @staticmethod
    def _is_q8_discontinued_outlets(q: str) -> bool:
        return ("discontinued" in q or "discontinuation" in q) and any(
            w in q for w in ("outlet", "sku", "order")
        )

    @staticmethod
    def _is_diagnostic_fill_rate(q: str) -> bool:
        has_diag = any(w in q for w in ("why", "what caused", "diagnos", "drop", "dropped"))
        has_metric = "fill rate" in q or "fill-rate" in q
        return has_diag and has_metric

    @staticmethod
    def _is_case_vs_each(q: str) -> bool:
        has_both = "case" in q and "each" in q
        has_metric = any(w in q for w in ("fill rate", "fill-rate", "reconcil", "compare", "vs"))
        return has_both and has_metric

    @staticmethod
    def _is_near_expiry_stock(q: str) -> bool:
        has_exp = "expir" in q or "near-expiry" in q or "near expiry" in q
        has_inv = any(w in q for w in ("stock", "inventory", "case", "warehouse", "chilled"))
        return has_exp and has_inv

    # ------------------------------------------------------------------
    # Query builders
    # ------------------------------------------------------------------

    @staticmethod
    def _resolve_region_filter(
        q: str,
        ctx: FilterContext,
        name_col: str = "r.region_name",
        id_col: str = "r.region_id",
    ) -> tuple[str, tuple[Any, ...], str | None]:
        """Return (SQL AND clause, params, scope_label) from question text or FilterContext."""
        region_name = IntentRouter._extract_region(q)
        if region_name:
            return f"AND LOWER({name_col}) = LOWER(?)", (region_name,), region_name.title()
        if ctx.region_id is not None:
            return f"AND {id_col} = ?", (ctx.region_id,), f"region_id={ctx.region_id}"
        return "", (), None

    @staticmethod
    def _build_q1_lowest_fill_rate(q: str, ctx: FilterContext) -> IntentMatch:
        use_each = ("each" in q and "case" not in q) or (ctx.uom == "EACH" and "case" not in q)
        sort_col = "each_fill_rate_pct" if use_each else "case_fill_rate_pct"
        uom_label = "each" if use_each else "case"
        region_sql, region_params, region_label = IntentRouter._resolve_region_filter(q, ctx)
        sql = f"""
        WITH latest_month AS (
            SELECT MAX(year_month) AS year_month FROM fact_order_lines
        )
        SELECT
            o.outlet_code,
            o.outlet_name,
            COALESCE(r.region_name, 'Unknown') AS region_name,
            fol.year_month,
            COUNT(DISTINCT fol.order_id) AS orders_count,
            ROUND(SUM(fol.ordered_cases), 2) AS ordered_cases,
            ROUND(SUM(fol.delivered_cases), 2) AS delivered_cases,
            ROUND(100.0 * SUM(fol.delivered_cases) / NULLIF(SUM(fol.ordered_cases), 0), 2) AS case_fill_rate_pct,
            ROUND(100.0 * SUM(fol.delivered_eaches) / NULLIF(SUM(fol.ordered_eaches), 0), 2) AS each_fill_rate_pct
        FROM fact_order_lines fol
        INNER JOIN latest_month lm ON fol.year_month = lm.year_month
        INNER JOIN dim_outlets o ON o.outlet_id = fol.outlet_id
        LEFT JOIN dim_regions r ON r.region_id = o.region_id
        WHERE o.status = 'ACTIVE'
          AND o.is_deleted = 0
          AND o.outlet_code NOT LIKE 'TST%'
          AND fol.include_in_fill_rate = 1
          {region_sql}
        GROUP BY o.outlet_id, o.outlet_code, o.outlet_name, r.region_name, fol.year_month
        HAVING SUM(fol.ordered_cases) > 0
        ORDER BY {sort_col} ASC, orders_count DESC
        LIMIT 5
        """

        def _answer(rows: list[dict[str, Any]], _ctx: FilterContext) -> str:
            if not rows:
                return "No active non-test outlets had orders in the latest month."
            ym = rows[0]["year_month"]
            scope = f" ({region_label})" if region_label else ""
            parts = [
                f"{r['outlet_name']} ({r['outlet_code']}, {r['region_name']}): {r[sort_col]}%"
                for r in rows
            ]
            return f"Lowest 5 active outlets by {uom_label} fill rate in {ym}{scope}: " + "; ".join(parts) + "."

        return IntentMatch(
            intent_name="q1_lowest_fill_rate_outlets",
            sql=sql,
            params=region_params,
            answer_builder=_answer,
            caveats=[
                "Excluded CLOSED/deleted outlets and TST% test accounts; filtered to include_in_fill_rate = 1."
            ],
        )

    @staticmethod
    def _build_q2_otif_by_region(ctx: FilterContext) -> IntentMatch:
        grace = ctx.otif_grace_minutes
        sql = """
        WITH complete_quarters AS (
            SELECT fy_label, fy_quarter
            FROM fact_deliveries
            GROUP BY fy_label, fy_quarter
            HAVING COUNT(DISTINCT year_month) = 3
            ORDER BY fy_label DESC, fy_quarter DESC
            LIMIT 1
        )
        SELECT
            cq.fy_label,
            cq.fy_quarter,
            r.region_name,
            COUNT(*) AS total_deliveries,
            SUM(
                CASE
                    WHEN fd.delivery_status = 'DELIVERED'
                     AND fd.delay_minutes IS NOT NULL
                     AND fd.delay_minutes <= ?
                    THEN 1 ELSE 0
                END
            ) AS otif_deliveries,
            ROUND(
                100.0 * SUM(
                    CASE
                        WHEN fd.delivery_status = 'DELIVERED'
                         AND fd.delay_minutes IS NOT NULL
                         AND fd.delay_minutes <= ?
                        THEN 1 ELSE 0
                    END
                ) / NULLIF(COUNT(*), 0),
                2
            ) AS otif_pct,
            ROUND(100.0 * SUM(CASE WHEN fd.is_late_2h = 1 THEN 1 ELSE 0 END) / NULLIF(COUNT(*), 0), 2) AS late_2h_pct
        FROM fact_deliveries fd
        INNER JOIN complete_quarters cq
            ON fd.fy_label = cq.fy_label AND fd.fy_quarter = cq.fy_quarter
        INNER JOIN dim_regions r ON r.region_id = fd.region_id
        GROUP BY cq.fy_label, cq.fy_quarter, r.region_id, r.region_name
        ORDER BY otif_pct DESC, r.region_name ASC
        """

        def _answer(rows: list[dict[str, Any]], _ctx: FilterContext) -> str:
            if not rows:
                return "No complete-quarter delivery records found."
            fy, qtr = rows[0]["fy_label"], rows[0]["fy_quarter"]
            parts = [f"{r['region_name']} {r['otif_pct']}% ({r['otif_deliveries']}/{r['total_deliveries']})" for r in rows]
            return f"OTIF by region for the last complete quarter ({fy} {qtr}): " + "; ".join(parts) + "."

        return IntentMatch(
            intent_name="q2_otif_by_region_last_quarter",
            sql=sql,
            params=(grace, grace),
            answer_builder=_answer,
            caveats=[
                f"Targeted latest complete 3-month quarter (COUNT(DISTINCT year_month) = 3), excluding partial quarters; OTIF grace = {grace} min."
            ],
        )

    @staticmethod
    def _build_q3_returns_category_reason(q: str, ctx: FilterContext) -> IntentMatch:
        region_sql, region_params, _ = IntentRouter._resolve_region_filter(
            q, ctx, name_col="r.region_name", id_col="fr.region_id"
        )
        sql = f"""
        WITH cat_reason AS (
            SELECT
                COALESCE(p.category, 'Unknown') AS category,
                COALESCE(fr.return_reason_code, 'UNKNOWN') AS return_reason_code,
                COUNT(*) AS reason_count,
                SUM(fr.credit_note_value_inr) AS reason_inr,
                ROW_NUMBER() OVER (
                    PARTITION BY COALESCE(p.category, 'Unknown')
                    ORDER BY SUM(fr.credit_note_value_inr) DESC, COUNT(*) DESC
                ) AS rn
            FROM fact_returns fr
            LEFT JOIN dim_products p ON p.product_id = fr.product_id
            LEFT JOIN dim_regions r ON r.region_id = fr.region_id
            WHERE fr.is_realized_leakage = 1
              {region_sql}
            GROUP BY COALESCE(p.category, 'Unknown'), COALESCE(fr.return_reason_code, 'UNKNOWN')
        ),
        cat_totals AS (
            SELECT
                category,
                SUM(reason_count) AS approved_returns_count,
                ROUND(SUM(reason_inr), 2) AS approved_returns_inr
            FROM cat_reason
            GROUP BY category
        )
        SELECT
            ct.category,
            ct.approved_returns_count,
            ct.approved_returns_inr,
            cr.return_reason_code AS leading_reason_code,
            ROUND(cr.reason_inr, 2) AS leading_reason_inr
        FROM cat_totals ct
        INNER JOIN cat_reason cr ON cr.category = ct.category AND cr.rn = 1
        ORDER BY ct.approved_returns_inr DESC
        """

        def _answer(rows: list[dict[str, Any]], _ctx: FilterContext) -> str:
            if not rows:
                return "No realized returns found."
            top = rows[:3]
            parts = [
                f"{r['category']} (INR {r['approved_returns_inr']:,.2f}, leading reason {r['leading_reason_code']})"
                for r in top
            ]
            return "Top return categories by realized credit-note value: " + "; ".join(parts) + "."

        return IntentMatch(
            intent_name="q3_returns_by_category_and_reason",
            sql=sql,
            params=region_params,
            answer_builder=_answer,
            caveats=[
                "Only APPROVED credit notes (is_realized_leakage = 1) are included; PENDING and REJECTED claims are excluded."
            ],
        )

    @staticmethod
    def _build_q4_excursions_by_month(q: str, ctx: FilterContext) -> IntentMatch:
        region_sql, region_params, _ = IntentRouter._resolve_region_filter(
            q, ctx, name_col="r.region_name", id_col="fd.region_id"
        )
        sql = f"""
        SELECT
            fd.year_month,
            COUNT(*) AS chilled_deliveries,
            SUM(CASE WHEN fd.temperature_excursion_flag = 1 THEN 1 ELSE 0 END) AS excursions,
            ROUND(
                100.0 * SUM(CASE WHEN fd.temperature_excursion_flag = 1 THEN 1 ELSE 0 END)
                / NULLIF(COUNT(*), 0),
                2
            ) AS excursions_per_100,
            SUM(CASE WHEN fd.is_reefer = 0 THEN 1 ELSE 0 END) AS non_reefer_chilled_deliveries
        FROM fact_deliveries fd
        LEFT JOIN dim_regions r ON r.region_id = fd.region_id
        WHERE fd.is_chilled_delivery = 1
          {region_sql}
        GROUP BY fd.year_month
        ORDER BY fd.year_month ASC
        """

        def _answer(rows: list[dict[str, Any]], _ctx: FilterContext) -> str:
            if not rows:
                return "No chilled deliveries found."
            total_deliv = sum(int(r["chilled_deliveries"]) for r in rows)
            total_exc = sum(int(r["excursions"]) for r in rows)
            overall = round(100.0 * total_exc / total_deliv, 2) if total_deliv else 0.0
            peak = max(rows, key=lambda r: float(r["excursions_per_100"] or 0.0))
            return (
                f"Across {len(rows)} months, chilled deliveries averaged {overall} excursions per 100 "
                f"({total_exc}/{total_deliv}); peak was {peak['year_month']} at {peak['excursions_per_100']} per 100."
            )

        return IntentMatch(
            intent_name="q4_chilled_excursions_by_month",
            sql=sql,
            params=region_params,
            answer_builder=_answer,
            caveats=["Scoped to deliveries carrying chilled SKUs (is_chilled_delivery = 1)."],
        )

    @staticmethod
    def _build_q5_late_routes(q: str, ctx: FilterContext) -> IntentMatch:
        region_sql, region_params, _ = IntentRouter._resolve_region_filter(q, ctx)
        sql = f"""
        SELECT
            rt.route_code,
            rt.route_name,
            COALESCE(r.region_name, 'Unknown') AS region_name,
            COUNT(*) AS total_deliveries,
            SUM(CASE WHEN fd.is_late_2h = 1 THEN 1 ELSE 0 END) AS late_2h_deliveries,
            ROUND(100.0 * SUM(CASE WHEN fd.is_late_2h = 1 THEN 1 ELSE 0 END) / NULLIF(COUNT(*), 0), 2) AS late_2h_pct
        FROM fact_deliveries fd
        INNER JOIN dim_routes rt ON rt.route_id = fd.route_id
        LEFT JOIN dim_regions r ON r.region_id = rt.region_id
        WHERE 1=1
          {region_sql}
        GROUP BY rt.route_id, rt.route_code, rt.route_name, r.region_name
        HAVING (1.0 * SUM(CASE WHEN fd.is_late_2h = 1 THEN 1 ELSE 0 END) / NULLIF(COUNT(*), 0)) > 0.10
        ORDER BY late_2h_pct DESC, late_2h_deliveries DESC
        """

        def _answer(rows: list[dict[str, Any]], _ctx: FilterContext) -> str:
            if not rows:
                return "No routes exceeded 10% deliveries over 2 hours late."
            top = rows[:3]
            parts = [f"{r['route_code']} ({r['region_name']}): {r['late_2h_pct']}%" for r in top]
            return (
                f"{len(rows)} routes are >2 hours late on >1 in 10 deliveries; worst: "
                + "; ".join(parts)
                + "."
            )

        return IntentMatch(
            intent_name="q5_routes_late_2h_over_10pct",
            sql=sql,
            params=region_params,
            answer_builder=_answer,
            caveats=["Threshold is is_late_2h (>120 minutes delay) rate > 10.0% across all recorded deliveries."],
        )

    def _build_q6_top20_pricing(self, q: str) -> IntentMatch:
        city = self._extract_city(q)
        has_bp = self._repo.table_exists("ext_bazaarpulse_prices") and self._repo.table_exists(
            "ext_sku_price_matches"
        )
        if not has_bp:
            sql = """
            SELECT
                p.sku_code,
                p.product_name,
                p.category,
                p.mrp_inr AS kestrel_mrp,
                NULL AS lowest_competitor_price,
                ROUND(SUM(fol.delivered_qty * fol.unit_price_inr * (1.0 - COALESCE(fol.line_discount_pct, 0) / 100.0)), 2) AS dispatch_value_inr
            FROM fact_order_lines fol
            INNER JOIN dim_products p ON p.product_id = fol.product_id
            WHERE fol.include_in_fill_rate = 1
            GROUP BY p.product_id, p.sku_code, p.product_name, p.category, p.mrp_inr
            ORDER BY dispatch_value_inr DESC
            LIMIT 20
            """

            def _fallback_ans(rows: list[dict[str, Any]], _ctx: FilterContext) -> str:
                return (
                    f"Returned top {len(rows)} SKUs by dispatch value; BazaarPulse competitor prices "
                    f"for {city} have not been ingested yet."
                )

            return IntentMatch(
                intent_name="q6_top20_skus_mrp_vs_competitor",
                sql=sql,
                answer_builder=_fallback_ans,
                caveats=[
                    "BazaarPulse competitor prices have not been ingested yet (ext_bazaarpulse_prices missing); showing Kestrel top 20 SKUs only."
                ],
            )

        sql = """
        WITH top20 AS (
            SELECT
                p.product_id,
                p.sku_code,
                p.product_name,
                p.category,
                p.mrp_inr AS kestrel_mrp,
                ROUND(SUM(fol.delivered_qty * fol.unit_price_inr * (1.0 - COALESCE(fol.line_discount_pct, 0) / 100.0)), 2) AS dispatch_value_inr
            FROM fact_order_lines fol
            INNER JOIN dim_products p ON p.product_id = fol.product_id
            WHERE fol.include_in_fill_rate = 1
            GROUP BY p.product_id, p.sku_code, p.product_name, p.category, p.mrp_inr
            ORDER BY dispatch_value_inr DESC
            LIMIT 20
        )
        SELECT
            t.sku_code,
            t.product_name,
            t.category,
            t.dispatch_value_inr,
            t.kestrel_mrp,
            MIN(bp.current_price_inr) AS lowest_competitor_price,
            ROUND(t.kestrel_mrp - MIN(bp.current_price_inr), 2) AS gap_inr,
            ROUND(100.0 * (t.kestrel_mrp - MIN(bp.current_price_inr)) / NULLIF(t.kestrel_mrp, 0), 2) AS gap_pct
        FROM top20 t
        LEFT JOIN ext_sku_price_matches m
            ON m.product_id = t.product_id AND m.match_score >= 0.75
        LEFT JOIN ext_bazaarpulse_prices bp
            ON bp.listing_id = m.listing_id AND LOWER(bp.city) = LOWER(?)
        GROUP BY t.product_id, t.sku_code, t.product_name, t.category, t.dispatch_value_inr, t.kestrel_mrp
        ORDER BY t.dispatch_value_inr DESC
        LIMIT 20
        """

        def _answer(rows: list[dict[str, Any]], _ctx: FilterContext) -> str:
            observed = [r for r in rows if r["lowest_competitor_price"] is not None]
            unobserved = len(rows) - len(observed)
            return (
                f"Top {len(rows)} SKUs by dispatch value vs {city} BazaarPulse lowest competitor price: "
                f"{len(observed)} matched (match_score >= 0.75) and {unobserved} unobserved in {city}."
            )

        return IntentMatch(
            intent_name="q6_top20_skus_mrp_vs_competitor",
            sql=sql,
            params=(city,),
            answer_builder=_answer,
            caveats=[
                f"LEFT JOIN preserves all top 20 SKUs even when unobserved in {city} BazaarPulse; fuzzy matches require match_score >= 0.75."
            ],
        )

    def _build_q7_freight_by_warehouse(self, q: str, ctx: FilterContext) -> IntentMatch:
        region_sql, region_params, region_label = self._resolve_region_filter(q, ctx)
        has_freight = (
            self._repo.table_exists("ext_freight_invoices")
            and self._repo.fetch_one("SELECT 1 FROM ext_freight_invoices LIMIT 1") is not None
        )
        if not has_freight:
            sql = f"""
            WITH latest_qtr AS (
                SELECT fy_label, fy_quarter
                FROM fact_order_lines
                GROUP BY fy_label, fy_quarter
                HAVING COUNT(DISTINCT year_month) = 3
                ORDER BY fy_label DESC, fy_quarter DESC
                LIMIT 1
            )
            SELECT
                w.warehouse_code,
                w.warehouse_name,
                COALESCE(r.region_name, 'Unknown') AS region_name,
                lq.fy_label,
                lq.fy_quarter,
                ROUND(SUM(fol.delivered_cases), 2) AS delivered_cases,
                NULL AS freight_total_inr,
                NULL AS freight_cost_per_case
            FROM fact_order_lines fol
            INNER JOIN latest_qtr lq ON fol.fy_label = lq.fy_label AND fol.fy_quarter = lq.fy_quarter
            INNER JOIN dim_warehouses w ON w.warehouse_id = fol.warehouse_id
            LEFT JOIN dim_regions r ON r.region_id = w.region_id
            WHERE fol.include_in_fill_rate = 1
              {region_sql}
            GROUP BY w.warehouse_id, w.warehouse_code, w.warehouse_name, r.region_name, lq.fy_label, lq.fy_quarter
            ORDER BY delivered_cases DESC
            """

            def _fallback_ans(rows: list[dict[str, Any]], _ctx: FilterContext) -> str:
                return (
                    f"Returned delivered cases for {len(rows)} warehouses; Partner API freight invoices "
                    "have not been ingested yet."
                )

            return IntentMatch(
                intent_name="q7_freight_cost_per_case_by_warehouse",
                sql=sql,
                params=region_params,
                answer_builder=_fallback_ans,
                caveats=[
                    "Partner API freight invoices have not been ingested yet (ext_freight_invoices missing); showing delivered cases by warehouse only."
                ],
            )

        sql = f"""
        WITH latest_qtr AS (
            SELECT fy_label, fy_quarter
            FROM fact_order_lines
            GROUP BY fy_label, fy_quarter
            HAVING COUNT(DISTINCT year_month) = 3
            ORDER BY fy_label DESC, fy_quarter DESC
            LIMIT 1
        ),
        wh_freight AS (
            SELECT
                fi.warehouse_id,
                ROUND(SUM(fi.total_cost_inr), 2) AS freight_total_inr,
                ROUND(SUM(CASE WHEN UPPER(fi.status) = 'PAID' THEN fi.total_cost_inr ELSE 0.0 END), 2) AS freight_paid_inr
            FROM ext_freight_invoices fi
            INNER JOIN latest_qtr lq ON fi.fy_label = lq.fy_label AND fi.fy_quarter = lq.fy_quarter
            WHERE fi.warehouse_id IS NOT NULL
            GROUP BY fi.warehouse_id
        ),
        wh_cases AS (
            SELECT
                fol.warehouse_id,
                ROUND(SUM(fol.delivered_cases), 2) AS delivered_cases
            FROM fact_order_lines fol
            INNER JOIN latest_qtr lq ON fol.fy_label = lq.fy_label AND fol.fy_quarter = lq.fy_quarter
            WHERE fol.include_in_fill_rate = 1
            GROUP BY fol.warehouse_id
        )
        SELECT
            lq.fy_label,
            lq.fy_quarter,
            w.warehouse_code,
            w.warehouse_name,
            COALESCE(r.region_name, 'Unknown') AS region_name,
            COALESCE(wc.delivered_cases, 0.0) AS delivered_cases,
            COALESCE(wf.freight_total_inr, 0.0) AS freight_total_inr,
            COALESCE(wf.freight_paid_inr, 0.0) AS freight_paid_inr,
            ROUND(COALESCE(wf.freight_total_inr, 0.0) / NULLIF(wc.delivered_cases, 0), 2) AS freight_cost_per_case
        FROM latest_qtr lq
        CROSS JOIN dim_warehouses w
        LEFT JOIN dim_regions r ON r.region_id = w.region_id
        LEFT JOIN wh_freight wf ON wf.warehouse_id = w.warehouse_id
        LEFT JOIN wh_cases wc ON wc.warehouse_id = w.warehouse_id
        WHERE (COALESCE(wc.delivered_cases, 0) > 0 OR COALESCE(wf.freight_total_inr, 0) > 0)
          {region_sql}
        ORDER BY freight_cost_per_case DESC, w.warehouse_code ASC
        """

        def _answer(rows: list[dict[str, Any]], _ctx: FilterContext) -> str:
            if not rows:
                return "No warehouse freight or delivered-case data found for the last complete quarter."
            fy, qtr = rows[0]["fy_label"], rows[0]["fy_quarter"]
            top = rows[0]
            scope = f" ({region_label} region)" if region_label else ""
            return (
                f"Freight cost per delivered case by warehouse in {fy} {qtr}{scope} ({len(rows)} warehouse(s)): "
                f"highest is {top['warehouse_name']} ({top['warehouse_code']}) at INR {top['freight_cost_per_case']}/case."
            )

        return IntentMatch(
            intent_name="q7_freight_cost_per_case_by_warehouse",
            sql=sql,
            params=region_params,
            answer_builder=_answer,
            caveats=[
                "Includes all Partner API freight invoices (PAID, DISPUTED, PENDING); freight_paid_inr isolates PAID invoices only."
            ],
        )

    @staticmethod
    def _build_q8_discontinued_outlets(q: str, ctx: FilterContext) -> IntentMatch:
        region_sql, region_params, _ = IntentRouter._resolve_region_filter(q, ctx)
        sql = f"""
        WITH total_count AS (
            SELECT COUNT(DISTINCT fol.outlet_id) AS total_distinct_outlets
            FROM fact_order_lines fol
            INNER JOIN dim_outlets o ON o.outlet_id = fol.outlet_id
            LEFT JOIN dim_regions r ON r.region_id = o.region_id
            WHERE fol.is_post_discontinuation = 1
              {region_sql}
        )
        SELECT
            o.outlet_code,
            o.outlet_name,
            COALESCE(r.region_name, 'Unknown') AS region_name,
            COUNT(*) AS post_discontinuation_lines,
            COUNT(DISTINCT fol.product_id) AS distinct_discontinued_skus,
            MIN(fol.order_date) AS first_order_date,
            MAX(fol.order_date) AS latest_order_date,
            tc.total_distinct_outlets
        FROM fact_order_lines fol
        CROSS JOIN total_count tc
        INNER JOIN dim_outlets o ON o.outlet_id = fol.outlet_id
        LEFT JOIN dim_regions r ON r.region_id = o.region_id
        WHERE fol.is_post_discontinuation = 1
          {region_sql}
        GROUP BY o.outlet_id, o.outlet_code, o.outlet_name, r.region_name, tc.total_distinct_outlets
        ORDER BY post_discontinuation_lines DESC, o.outlet_code ASC
        LIMIT 200
        """

        def _answer(rows: list[dict[str, Any]], _ctx: FilterContext) -> str:
            if not rows:
                return "No outlets ordered a discontinued SKU after its discontinuation date."
            total_distinct = int(rows[0]["total_distinct_outlets"])
            top = rows[0]
            return (
                f"{total_distinct} distinct outlets ordered a discontinued SKU after its discontinuation date "
                f"(showing top {len(rows)} by order lines; highest: {top['outlet_name']} with {top['post_discontinuation_lines']} lines)."
            )

        return IntentMatch(
            intent_name="q8_post_discontinuation_orders",
            sql=sql,
            params=(*region_params, *region_params),
            answer_builder=_answer,
            caveats=[
                "Rows are capped at 200 outlets sorted by post-discontinuation line count; total_distinct_outlets reflects the full count."
            ],
        )

    @staticmethod
    def _build_diagnostic_fill_rate(q: str, ctx: FilterContext) -> IntentMatch:
        region_name = IntentRouter._extract_region(q)
        if region_name:
            region_filter_sql = "AND LOWER(r.region_name) = LOWER(?)"
            params: tuple[Any, ...] = (region_name,)
            scope_label = f"{region_name.title()} region"
        elif ctx.region_id is not None:
            region_filter_sql = "AND fol.region_id = ?"
            params = (ctx.region_id,)
            scope_label = f"region_id={ctx.region_id}"
        else:
            region_filter_sql = ""
            params = ()
            scope_label = "all regions"

        use_each = ("each" in q or ctx.uom == "EACH") and "case" not in q
        uom_label = "each" if use_each else "case"
        ord_col = "ordered_eaches" if use_each else "ordered_cases"
        del_col = "delivered_eaches" if use_each else "delivered_cases"

        sql = f"""
        WITH bounds AS (
            SELECT MAX(order_date) AS max_date FROM fact_order_lines
        ),
        windowed AS (
            SELECT
                CASE
                    WHEN fol.order_date >= date(b.max_date, '-6 days') THEN 'last_7_days'
                    WHEN fol.order_date >= date(b.max_date, '-13 days') THEN 'prior_7_days'
                END AS period_window,
                COALESCE(r.region_name, 'Unknown') AS region_name,
                COALESCE(w.warehouse_name, 'Unknown') AS warehouse_name,
                COALESCE(p.category, 'Unknown') AS category,
                COALESCE(fol.short_reason_code, 'NONE') AS short_reason_code,
                fol.{ord_col} AS ordered_qty,
                fol.{del_col} AS delivered_qty
            FROM fact_order_lines fol
            CROSS JOIN bounds b
            LEFT JOIN dim_regions r ON r.region_id = fol.region_id
            LEFT JOIN dim_warehouses w ON w.warehouse_id = fol.warehouse_id
            LEFT JOIN dim_products p ON p.product_id = fol.product_id
            WHERE fol.include_in_fill_rate = 1
              AND fol.order_date >= date(b.max_date, '-13 days')
              {region_filter_sql}
        ),
        period_agg AS (
            SELECT
                ROUND(100.0 * SUM(CASE WHEN period_window = 'last_7_days' THEN delivered_qty ELSE 0 END)
                    / NULLIF(SUM(CASE WHEN period_window = 'last_7_days' THEN ordered_qty ELSE 0 END), 0), 2) AS last_7_fill_rate_pct,
                ROUND(100.0 * SUM(CASE WHEN period_window = 'prior_7_days' THEN delivered_qty ELSE 0 END)
                    / NULLIF(SUM(CASE WHEN period_window = 'prior_7_days' THEN ordered_qty ELSE 0 END), 0), 2) AS prior_7_fill_rate_pct
            FROM windowed
        )
        SELECT
            w.warehouse_name,
            w.category,
            w.short_reason_code,
            ROUND(SUM(w.ordered_qty), 2) AS last_7_ordered_{uom_label}s,
            ROUND(SUM(w.delivered_qty), 2) AS last_7_delivered_{uom_label}s,
            ROUND(100.0 * SUM(w.delivered_qty) / NULLIF(SUM(w.ordered_qty), 0), 2) AS last_7_fill_rate_pct,
            pa.last_7_fill_rate_pct AS overall_last_7_pct,
            pa.prior_7_fill_rate_pct AS overall_prior_7_pct
        FROM windowed w
        CROSS JOIN period_agg pa
        WHERE w.period_window = 'last_7_days'
        GROUP BY w.warehouse_name, w.category, w.short_reason_code, pa.last_7_fill_rate_pct, pa.prior_7_fill_rate_pct
        HAVING SUM(w.ordered_qty) > 0
        ORDER BY (SUM(w.ordered_qty) - SUM(w.delivered_qty)) DESC, last_7_fill_rate_pct ASC
        LIMIT 15
        """

        def _answer(rows: list[dict[str, Any]], _ctx: FilterContext) -> str:
            if not rows:
                return f"No fill-rate data found in the last 7 days for {scope_label}."
            cur = float(rows[0]["overall_last_7_pct"] or 0.0)
            prev = float(rows[0]["overall_prior_7_pct"] or 0.0)
            delta = round(cur - prev, 2)
            direction = "increased" if delta > 0 else ("dropped" if delta < 0 else "remained flat")
            top = rows[0]
            return (
                f"In {scope_label}, {uom_label} fill rate {direction} by {delta:+.2f} pp in the last 7 days "
                f"({cur}% vs {prev}% in the prior 7 days). Largest gap: {top['warehouse_name']} / "
                f"{top['category']} (short reason: {top['short_reason_code']}, {top['last_7_fill_rate_pct']}%)."
            )

        return IntentMatch(
            intent_name="diagnostic_fill_rate_last_week",
            sql=sql,
            params=params,
            answer_builder=_answer,
            caveats=[
                "Compares the last 7 days ending at MAX(order_date) against the prior 7-day window; reports actual observed direction."
            ],
        )

    @staticmethod
    def _build_case_vs_each(ctx: FilterContext) -> IntentMatch:
        sql = """
        SELECT
            r.region_name,
            fol.fy_label,
            fol.fy_quarter,
            ROUND(SUM(fol.ordered_cases), 2) AS ordered_cases,
            ROUND(SUM(fol.delivered_cases), 2) AS delivered_cases,
            ROUND(100.0 * SUM(fol.delivered_cases) / NULLIF(SUM(fol.ordered_cases), 0), 2) AS case_fill_rate_pct,
            ROUND(SUM(fol.ordered_eaches), 2) AS ordered_eaches,
            ROUND(SUM(fol.delivered_eaches), 2) AS delivered_eaches,
            ROUND(100.0 * SUM(fol.delivered_eaches) / NULLIF(SUM(fol.ordered_eaches), 0), 2) AS each_fill_rate_pct,
            ROUND(
                (100.0 * SUM(fol.delivered_cases) / NULLIF(SUM(fol.ordered_cases), 0))
                - (100.0 * SUM(fol.delivered_eaches) / NULLIF(SUM(fol.ordered_eaches), 0)),
                2
            ) AS case_minus_each_pp
        FROM fact_order_lines fol
        INNER JOIN dim_regions r ON r.region_id = fol.region_id
        WHERE fol.fy_label = ? AND fol.fy_quarter = ? AND fol.include_in_fill_rate = 1
        GROUP BY r.region_id, r.region_name, fol.fy_label, fol.fy_quarter
        ORDER BY r.region_name ASC
        """

        def _answer(rows: list[dict[str, Any]], active_ctx: FilterContext) -> str:
            if not rows:
                return f"No fill-rate records found for {active_ctx.fy_label} {active_ctx.fy_quarter}."
            ord_c = sum(float(r["ordered_cases"]) for r in rows)
            del_c = sum(float(r["delivered_cases"]) for r in rows)
            ord_e = sum(float(r["ordered_eaches"]) for r in rows)
            del_e = sum(float(r["delivered_eaches"]) for r in rows)
            c_pct = round(100.0 * del_c / ord_c, 2) if ord_c else 0.0
            e_pct = round(100.0 * del_e / ord_e, 2) if ord_e else 0.0
            return (
                f"In {active_ctx.fy_label} {active_ctx.fy_quarter}, overall Case Fill Rate is {c_pct}% "
                f"vs Each Fill Rate {e_pct}% ({round(c_pct - e_pct, 2):+.2f} pp difference)."
            )

        return IntentMatch(
            intent_name="reconcile_case_vs_each_fill_rate",
            sql=sql,
            params=(ctx.fy_label, ctx.fy_quarter),
            answer_builder=_answer,
            caveats=["Filtered to include_in_fill_rate = 1; case-to-each conversion uses case_pack_at_order."],
        )

    @staticmethod
    def _build_near_expiry_stock() -> IntentMatch:
        sql = """
        WITH latest_snap AS (
            SELECT MAX(snapshot_date) AS snapshot_date FROM fact_inventory_snapshots
        )
        SELECT
            ls.snapshot_date,
            w.warehouse_code,
            w.warehouse_name,
            COALESCE(r.region_name, 'Unknown') AS region_name,
            SUM(CASE WHEN fis.days_to_expiry <= 30 AND fis.available_cases > 0 THEN fis.available_cases ELSE 0 END) AS near_expiry_cases,
            SUM(fis.available_cases) AS total_available_cases
        FROM fact_inventory_snapshots fis
        INNER JOIN latest_snap ls ON fis.snapshot_date = ls.snapshot_date
        INNER JOIN dim_warehouses w ON w.warehouse_id = fis.warehouse_id
        LEFT JOIN dim_regions r ON r.region_id = w.region_id
        GROUP BY ls.snapshot_date, w.warehouse_id, w.warehouse_code, w.warehouse_name, r.region_name
        HAVING near_expiry_cases > 0
        ORDER BY near_expiry_cases DESC
        """

        def _answer(rows: list[dict[str, Any]], _ctx: FilterContext) -> str:
            if not rows:
                return "No near-expiry inventory (<= 30 days to expiry) found at the latest snapshot."
            total = sum(int(r["near_expiry_cases"]) for r in rows)
            snap = rows[0]["snapshot_date"]
            return f"At snapshot {snap}, {total} available cases are near expiry (<= 30 days) across {len(rows)} warehouses."

        return IntentMatch(
            intent_name="cold_chain_near_expiry_stock",
            sql=sql,
            answer_builder=_answer,
            caveats=["Evaluated at MAX(snapshot_date) for batches with days_to_expiry <= 30 and available_cases > 0."],
        )

    @staticmethod
    def _extract_city(q: str) -> str:
        if "bangalore" in q:
            return "Bengaluru"
        for city in _CITIES:
            if re.search(rf"\b{city}\b", q):
                return city.title()
        return "Mumbai"

    @staticmethod
    def _extract_region(q: str) -> str | None:
        for reg in _REGIONS:
            if re.search(rf"\b{reg}\b", q):
                return reg.title()
        return None
