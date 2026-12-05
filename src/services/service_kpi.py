"""Service KPI domain service: Fill Rate, Cancellation Rate, OTIF, and Worst Performers."""

from __future__ import annotations

from src.services.base import (
    BaseAnalyticsService,
    FilterContext,
    ServiceKPIResult,
    WorstPerformerRow,
    WorstPerformersResult,
)


class ServiceKPIService(BaseAnalyticsService):
    """Computes operational fill rate, cancellation rate, OTIF, and entity rankings."""

    def get_summary(self, ctx: FilterContext) -> ServiceKPIResult:
        """Return aggregated service KPIs for the requested FilterContext."""
        self._repo.validate_filter(ctx)
        region_sql, region_params = self._region_clause(ctx)

        order_row = self._repo.fetch_one(
            f"""
            SELECT
                COALESCE(SUM(CASE WHEN include_in_fill_rate = 1 THEN ordered_cases ELSE 0 END), 0.0) AS ordered_cases,
                COALESCE(SUM(CASE WHEN include_in_fill_rate = 1 THEN delivered_cases ELSE 0 END), 0.0) AS delivered_cases,
                COALESCE(SUM(CASE WHEN include_in_fill_rate = 1 THEN ordered_eaches ELSE 0 END), 0.0) AS ordered_eaches,
                COALESCE(SUM(CASE WHEN include_in_fill_rate = 1 THEN delivered_eaches ELSE 0 END), 0.0) AS delivered_eaches,
                COUNT(DISTINCT CASE WHEN is_post_closure_order = 0 THEN order_id END) AS total_orders,
                COUNT(DISTINCT CASE WHEN is_post_closure_order = 0 AND order_status = 'CANCELLED' THEN order_id END) AS cancelled_orders
            FROM fact_order_lines
            WHERE fy_label = ? AND fy_quarter = ?{region_sql}
            """,
            [ctx.fy_label, ctx.fy_quarter, *region_params],
        )

        delivery_row = self._repo.fetch_one(
            f"""
            SELECT
                COUNT(*) AS total_deliveries,
                COALESCE(
                    SUM(
                        CASE
                            WHEN delivery_status = 'DELIVERED'
                             AND delay_minutes IS NOT NULL
                             AND delay_minutes <= ?
                            THEN 1 ELSE 0
                        END
                    ),
                    0
                ) AS otif_deliveries,
                COALESCE(SUM(CASE WHEN is_late_2h = 1 THEN 1 ELSE 0 END), 0) AS late_2h_deliveries
            FROM fact_deliveries
            WHERE fy_label = ? AND fy_quarter = ?{region_sql}
            """,
            [ctx.otif_grace_minutes, ctx.fy_label, ctx.fy_quarter, *region_params],
        )

        ordered_cases = float(order_row["ordered_cases"]) if order_row else 0.0
        delivered_cases = float(order_row["delivered_cases"]) if order_row else 0.0
        ordered_eaches = float(order_row["ordered_eaches"]) if order_row else 0.0
        delivered_eaches = float(order_row["delivered_eaches"]) if order_row else 0.0
        total_orders = int(order_row["total_orders"]) if order_row else 0
        cancelled_orders = int(order_row["cancelled_orders"]) if order_row else 0

        case_fill_rate_pct = self._safe_pct(delivered_cases, ordered_cases)
        each_fill_rate_pct = self._safe_pct(delivered_eaches, ordered_eaches)

        if ctx.uom == "CASE":
            ordered_qty = round(ordered_cases, 2)
            delivered_qty = round(delivered_cases, 2)
            fill_rate_pct = case_fill_rate_pct
        else:
            ordered_qty = round(ordered_eaches, 2)
            delivered_qty = round(delivered_eaches, 2)
            fill_rate_pct = each_fill_rate_pct

        total_deliveries = int(delivery_row["total_deliveries"]) if delivery_row else 0
        otif_deliveries = int(delivery_row["otif_deliveries"]) if delivery_row else 0
        late_2h_deliveries = int(delivery_row["late_2h_deliveries"]) if delivery_row else 0

        return ServiceKPIResult(
            uom=ctx.uom,
            ordered_qty=ordered_qty,
            delivered_qty=delivered_qty,
            fill_rate_pct=fill_rate_pct,
            case_fill_rate_pct=case_fill_rate_pct,
            each_fill_rate_pct=each_fill_rate_pct,
            cancellation_rate_pct=self._safe_pct(cancelled_orders, total_orders),
            total_orders=total_orders,
            cancelled_orders=cancelled_orders,
            otif_pct=self._safe_pct(otif_deliveries, total_deliveries),
            total_deliveries=total_deliveries,
            otif_deliveries=otif_deliveries,
            late_2h_rate_pct=self._safe_pct(late_2h_deliveries, total_deliveries),
        )

    def get_worst_performers(
        self,
        ctx: FilterContext,
        limit: int = 10,
        min_orders: int = 5,
    ) -> WorstPerformersResult:
        """Return worst-performing warehouses, routes, and outlets for the FilterContext."""
        self._repo.validate_filter(ctx)
        if limit < 1:
            raise ValueError("limit must be >= 1.")
        if min_orders < 1:
            raise ValueError("min_orders must be >= 1.")

        warehouses = self._query_worst_entities(
            ctx=ctx,
            entity_col="warehouse_id",
            dim_table="dim_warehouses",
            code_col="warehouse_code",
            name_col="warehouse_name",
            min_orders=1,
            limit=limit,
        )
        routes = self._query_worst_entities(
            ctx=ctx,
            entity_col="route_id",
            dim_table="dim_routes",
            code_col="route_code",
            name_col="route_name",
            min_orders=min_orders,
            limit=limit,
        )
        outlets = self._query_worst_entities(
            ctx=ctx,
            entity_col="outlet_id",
            dim_table="dim_outlets",
            code_col="outlet_code",
            name_col="outlet_name",
            min_orders=min_orders,
            limit=limit,
        )
        return WorstPerformersResult(
            warehouses=warehouses,
            routes=routes,
            outlets=outlets,
        )

    def _query_worst_entities(
        self,
        *,
        ctx: FilterContext,
        entity_col: str,
        dim_table: str,
        code_col: str,
        name_col: str,
        min_orders: int,
        limit: int,
    ) -> list[WorstPerformerRow]:
        """Shared parameterized query ranking entities by worst fill rate and OTIF."""
        ordered_col = "ordered_cases" if ctx.uom == "CASE" else "ordered_eaches"
        delivered_col = "delivered_cases" if ctx.uom == "CASE" else "delivered_eaches"
        region_sql, region_params = self._region_clause(ctx)

        sql = f"""
        WITH ol AS (
            SELECT
                {entity_col} AS entity_id,
                COUNT(DISTINCT order_id) AS orders_count,
                COALESCE(SUM({ordered_col}), 0.0) AS ordered_qty,
                COALESCE(SUM({delivered_col}), 0.0) AS delivered_qty
            FROM fact_order_lines
            WHERE fy_label = ? AND fy_quarter = ?{region_sql}
              AND include_in_fill_rate = 1
              AND {entity_col} IS NOT NULL
            GROUP BY {entity_col}
            HAVING COUNT(DISTINCT order_id) >= ?
        ),
        dl AS (
            SELECT
                {entity_col} AS entity_id,
                COUNT(*) AS deliveries_count,
                COALESCE(
                    SUM(
                        CASE
                            WHEN delivery_status = 'DELIVERED'
                             AND delay_minutes IS NOT NULL
                             AND delay_minutes <= ?
                            THEN 1 ELSE 0
                        END
                    ),
                    0
                ) AS otif_deliveries,
                COALESCE(SUM(CASE WHEN is_late_2h = 1 THEN 1 ELSE 0 END), 0) AS late_2h_deliveries
            FROM fact_deliveries
            WHERE fy_label = ? AND fy_quarter = ?{region_sql}
              AND {entity_col} IS NOT NULL
            GROUP BY {entity_col}
        )
        SELECT
            ol.entity_id AS entity_id,
            COALESCE(d.{code_col}, '') AS code,
            COALESCE(d.{name_col}, '') AS name,
            COALESCE(r.region_name, '') AS region_name,
            ol.orders_count AS orders_count,
            COALESCE(dl.deliveries_count, 0) AS deliveries_count,
            ol.ordered_qty AS ordered_qty,
            ol.delivered_qty AS delivered_qty,
            COALESCE(dl.otif_deliveries, 0) AS otif_deliveries,
            COALESCE(dl.late_2h_deliveries, 0) AS late_2h_deliveries
        FROM ol
        JOIN {dim_table} d ON d.{entity_col} = ol.entity_id
        LEFT JOIN dim_regions r ON r.region_id = d.region_id
        LEFT JOIN dl ON dl.entity_id = ol.entity_id
        ORDER BY
            CASE WHEN ol.ordered_qty > 0 THEN (ol.delivered_qty * 100.0) / ol.ordered_qty ELSE 0.0 END ASC,
            CASE WHEN COALESCE(dl.deliveries_count, 0) > 0 THEN (COALESCE(dl.otif_deliveries, 0) * 100.0) / dl.deliveries_count ELSE 0.0 END ASC,
            ol.orders_count DESC
        LIMIT ?
        """
        params = [
            ctx.fy_label,
            ctx.fy_quarter,
            *region_params,
            min_orders,
            ctx.otif_grace_minutes,
            ctx.fy_label,
            ctx.fy_quarter,
            *region_params,
            limit,
        ]
        rows = self._repo.fetch_all(sql, params)
        return [
            WorstPerformerRow(
                entity_id=int(row["entity_id"]),
                code=str(row["code"]),
                name=str(row["name"]),
                region_name=str(row["region_name"]),
                orders_count=int(row["orders_count"]),
                deliveries_count=int(row["deliveries_count"]),
                fill_rate_pct=self._safe_pct(float(row["delivered_qty"]), float(row["ordered_qty"])),
                otif_pct=self._safe_pct(int(row["otif_deliveries"]), int(row["deliveries_count"])),
                late_2h_pct=self._safe_pct(int(row["late_2h_deliveries"]), int(row["deliveries_count"])),
            )
            for row in rows
        ]
