"""Live SQLite schema and dimension lookup introspector for accurate NL-to-SQL."""

from __future__ import annotations

import logging
import os
import sqlite3
from typing import ClassVar

from src.core.db import DatabaseManager

logger = logging.getLogger(__name__)

_EXCLUDED_TABLES = frozenset({"ext_ingest_checkpoints"})

_BUSINESS_RULES = """Business & Join Rules (CRITICAL — follow strictly):
1. Region matching: NEVER guess codes like 'EAST'. Match dim_regions using exact codes ('WST','STH','NTH','EST','CEN') or case-insensitive name: LOWER(r.region_name) = LOWER('East').
2. NEVER join two fact tables directly (e.g., fact_order_lines x ext_freight_invoices, fact_order_lines x fact_returns, fact_order_lines x fact_deliveries). That causes many-to-many row multiplication! ALWAYS pre-aggregate each fact table in its own CTE at the shared grain before joining.
   Example (freight cost per delivered case by warehouse):
   WITH cases AS (
     SELECT warehouse_id, fy_label, fy_quarter, SUM(delivered_cases) AS delivered_cases
     FROM fact_order_lines WHERE include_in_fill_rate = 1 AND fy_label = 'FY26-27' AND fy_quarter = 'Q1'
     GROUP BY warehouse_id, fy_label, fy_quarter
   ),
   freight AS (
     SELECT warehouse_id, fy_label, fy_quarter, SUM(total_cost_inr) AS freight_total_inr
     FROM ext_freight_invoices WHERE fy_label = 'FY26-27' AND fy_quarter = 'Q1'
     GROUP BY warehouse_id, fy_label, fy_quarter
   )
   SELECT w.warehouse_code, w.warehouse_name, r.region_name, c.delivered_cases, f.freight_total_inr,
          ROUND(f.freight_total_inr / NULLIF(c.delivered_cases, 0), 2) AS freight_cost_per_case
   FROM dim_warehouses w
   JOIN dim_regions r ON r.region_id = w.region_id
   JOIN cases c ON c.warehouse_id = w.warehouse_id
   JOIN freight f ON f.warehouse_id = w.warehouse_id AND f.fy_label = c.fy_label AND f.fy_quarter = c.fy_quarter
3. Authoritative warehouse region: use dim_warehouses.region_id (ext_freight_invoices.region_id is noisy).
4. Financial year is Apr-Mar (Q1=Apr-Jun, Q2=Jul-Sep, Q3=Oct-Dec, Q4=Jan-Mar). "Last quarter" / "last complete quarter" is strictly `fy_label = 'FY26-27' AND fy_quarter = 'Q1'` (the latest quarter with 3 months in dim_calendar; exclude incomplete `FY26-27 Q2`). "Last month" means strictly `year_month = (SELECT MAX(year_month) FROM fact_order_lines)` (`2026-06`). "Last week" means the 7 days ending at MAX(order_date). NEVER use DATE('now'). Do NOT filter by fy_label/fy_quarter on "by month" trends or all-time questions.
5. Fill rate: filter include_in_fill_rate = 1 (excludes post-closure and post-discontinuation orders). Case fill rate = ROUND(100.0 * SUM(delivered_cases) / NULLIF(SUM(ordered_cases), 0), 2). Each fill rate = ROUND(100.0 * SUM(delivered_eaches) / NULLIF(SUM(ordered_eaches), 0), 2). When ranking outlets, filter o.status = 'ACTIVE' AND o.is_deleted = 0 AND o.outlet_code NOT LIKE 'TST%' AND require HAVING SUM(ordered_cases) > 0 (never rank NULL fill rates). Use alias `o` for dim_outlets (never `do`, which can conflict with SQL keywords).
6. Discontinued SKU orders: check ol.is_post_discontinuation = 1 (or ol.order_date > p.discontinued_date) — DO NOT filter include_in_fill_rate = 1 here because post-discontinuation orders have include_in_fill_rate = 0. Group by outlet (o.outlet_id, o.outlet_code, o.outlet_name) and ORDER BY COUNT(*) DESC.
7. True dispatch value (INR): fact_order_lines.line_value_inr is ordered value (includes CANCELLED). True dispatch value = SUM(CASE WHEN include_in_fill_rate = 1 THEN delivered_qty * unit_price_inr * (1.0 - COALESCE(line_discount_pct, 0) / 100.0) ELSE 0 END).
8. OTIF & late routes: OTIF = delivery_status = 'DELIVERED' AND delay_minutes IS NOT NULL AND delay_minutes <= 30 (unless user specifies another grace window). "More than two hours late on more than one delivery in ten" means rate > 10%: 1.0 * SUM(is_late_2h) / COUNT(*) > 0.10 (order by late rate DESC).
9. Cold chain: chilled deliveries = is_chilled_delivery = 1. Do NOT filter is_reefer = 1 (77% of temperature excursions occur on non-reefer routes).
10. Near-expiry inventory: ALWAYS filter snapshot_date = (SELECT MAX(snapshot_date) FROM fact_inventory_snapshots) to avoid 13x weekly snapshot double-counting.
11. Returns leakage: realized leakage uses is_realized_leakage = 1 (status = 'APPROVED' credit notes only).
12. Competitor pricing: compute top SKUs by true dispatch value first (1 row per product_id), then pre-aggregate competitor prices per product_id (`SELECT m.product_id, MIN(bp.current_price_inr) AS lowest_competitor_price FROM ext_sku_price_matches m JOIN ext_bazaarpulse_prices bp ON bp.listing_id = m.listing_id AND bp.city = 'Mumbai' WHERE m.match_score >= 0.75 GROUP BY m.product_id`) and LEFT JOIN it to top_skus so every top SKU appears exactly once (20 rows for top 20).
13. Output columns: ALWAYS include human-readable codes and names (`sku_code, product_name` for products; `outlet_code, outlet_name` for outlets; `route_code, route_name` for routes; `warehouse_code, warehouse_name` for warehouses; `region_name` for regions) rather than bare numeric IDs alone. Return ONLY a single valid SQLite SELECT or WITH query (no markdown fences, no explanation, no trailing semicolon)."""


class SchemaContextBuilder:
    """Introspects live SQLite schema and dimension values for accurate NL-to-SQL."""

    _CACHE: ClassVar[dict[tuple[str, float], str]] = {}

    def build(self, db: DatabaseManager) -> str:
        """Build (or return cached) schema + lookup prompt for *db*."""
        mtime = self._safe_mtime(db.db_path)
        cache_key = (str(db.db_path), mtime)
        cached = self._CACHE.get(cache_key)
        if cached is not None:
            return cached

        with db.connection() as conn:
            tables_section = self._introspect_tables(conn)
            lookups_section = self._introspect_lookups(conn)

        prompt = (
            "You are a read-only SQLite analytics assistant for Kestrel Provisions (India FMCG).\n\n"
            f"Live SQLite Schema:\n{tables_section}\n\n"
            f"Live Dimension & Enum Values:\n{lookups_section}\n\n"
            f"{_BUSINESS_RULES}"
        )
        self._CACHE[cache_key] = prompt
        return prompt

    @staticmethod
    def _safe_mtime(path: os.PathLike[str] | str) -> float:
        try:
            return os.path.getmtime(path)
        except OSError:
            return 0.0

    @staticmethod
    def _introspect_tables(conn: sqlite3.Connection) -> str:
        rows = conn.execute(
            "SELECT name, type FROM sqlite_master "
            "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' "
            "ORDER BY CASE WHEN name LIKE 'dim_%' THEN 1 WHEN name LIKE 'fact_%' THEN 2 ELSE 3 END, name"
        ).fetchall()
        lines: list[str] = []
        for row in rows:
            name = str(row["name"])
            if name in _EXCLUDED_TABLES:
                continue
            cols = conn.execute(f'PRAGMA table_info("{name}")').fetchall()
            col_list = ", ".join(str(c["name"]) for c in cols)
            lines.append(f"- {name}({col_list})")
        return "\n".join(lines)

    @staticmethod
    def _introspect_lookups(conn: sqlite3.Connection) -> str:
        lines: list[str] = []

        def _try_query(label: str, sql: str) -> None:
            try:
                data = conn.execute(sql).fetchall()
                if data:
                    formatted = "; ".join(
                        ", ".join(f"{k}={row[k]}" for k in row.keys())
                        if len(row.keys()) > 1
                        else str(row[0])
                        for row in data
                    )
                    lines.append(f"- {label}: {formatted}")
            except sqlite3.Error as exc:
                logger.debug("Skipping lookup %s: %s", label, exc)

        _try_query(
            "dim_regions",
            "SELECT region_id, region_code, region_name, regional_manager, hq_city "
            "FROM dim_regions ORDER BY region_id",
        )
        _try_query(
            "dim_warehouses",
            "SELECT warehouse_id, warehouse_code, warehouse_name, city, region_id "
            "FROM dim_warehouses ORDER BY warehouse_id",
        )
        _try_query(
            "dim_calendar quarters",
            "SELECT fy_label, fy_quarter, COUNT(DISTINCT year_month) AS months "
            "FROM dim_calendar GROUP BY fy_label, fy_quarter ORDER BY fy_label, fy_quarter",
        )
        _try_query(
            "order_date range",
            "SELECT MIN(order_date) AS min_order_date, MAX(order_date) AS max_order_date "
            "FROM fact_order_lines",
        )
        _try_query(
            "latest snapshot_date",
            "SELECT MAX(snapshot_date) AS max_snapshot_date FROM fact_inventory_snapshots",
        )
        _try_query(
            "fact_order_lines.order_status",
            "SELECT DISTINCT order_status FROM fact_order_lines ORDER BY 1",
        )
        _try_query(
            "fact_order_lines.short_reason_code",
            "SELECT DISTINCT short_reason_code FROM fact_order_lines "
            "WHERE short_reason_code IS NOT NULL ORDER BY 1",
        )
        _try_query(
            "fact_deliveries.delivery_status",
            "SELECT DISTINCT delivery_status FROM fact_deliveries ORDER BY 1",
        )
        _try_query(
            "fact_returns.return_reason_code",
            "SELECT DISTINCT return_reason_code FROM fact_returns ORDER BY 1",
        )
        _try_query(
            "fact_returns.status",
            "SELECT DISTINCT status FROM fact_returns ORDER BY 1",
        )
        _try_query(
            "ext_freight_invoices.status",
            "SELECT DISTINCT status FROM ext_freight_invoices ORDER BY 1",
        )
        _try_query(
            "dim_products.category",
            "SELECT DISTINCT category FROM dim_products ORDER BY 1",
        )
        _try_query(
            "dim_outlets.channel",
            "SELECT DISTINCT channel FROM dim_outlets ORDER BY 1",
        )
        _try_query(
            "ext_bazaarpulse_prices.city",
            "SELECT DISTINCT city FROM ext_bazaarpulse_prices ORDER BY 1",
        )
        return "\n".join(lines)
