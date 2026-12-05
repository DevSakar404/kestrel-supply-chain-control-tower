"""BazaarPulse competitor price position domain service."""

from __future__ import annotations

from typing import Any

from src.services.base import (
    BaseAnalyticsService,
    CityCategoryPriceRow,
    PricingResult,
    SkuPriceComparisonRow,
)


class PricePositionService(BaseAnalyticsService):
    """Compares Kestrel MRP against BazaarPulse competitor shelf prices."""

    def _has_bp_category_col(self) -> bool:
        """Return True if ext_bazaarpulse_prices includes a category column."""
        cols = self._repo.fetch_all("PRAGMA table_info(ext_bazaarpulse_prices)")
        return any(str(row["name"]).lower() == "category" for row in cols)

    def get_pricing(
        self,
        city: str | None = None,
        category: str | None = None,
        min_match_score: float = 0.75,
        limit: int = 20,
    ) -> PricingResult:
        """Return matched/unmatched counts, city x category gaps, and top SKU comparisons."""
        if not (
            self._repo.table_exists("ext_bazaarpulse_prices")
            and self._repo.table_exists("ext_sku_price_matches")
        ):
            return PricingResult(
                matched_listings=0,
                unmatched_listings=0,
                avg_gap_pct=0.0,
                by_city_category=[],
                top_skus=[],
            )

        city_filter = city.strip() if city and city.strip() else None
        cat_filter = category.strip() if category and category.strip() else None
        has_bp_cat = self._has_bp_category_col()
        cat_expr = "COALESCE(p.category, bp.category, 'Unknown')" if has_bp_cat else "COALESCE(p.category, 'Unknown')"

        where_clauses = ["1=1"]
        filter_params: list[Any] = []
        if city_filter:
            where_clauses.append("LOWER(bp.city) = LOWER(?)")
            filter_params.append(city_filter)
        if cat_filter:
            where_clauses.append(f"LOWER({cat_expr}) = LOWER(?)")
            filter_params.append(cat_filter)

        where_sql = " AND ".join(where_clauses)

        counts_row = self._repo.fetch_one(
            f"""
            SELECT
                COALESCE(SUM(CASE WHEN m.product_id IS NOT NULL AND m.match_score >= ? THEN 1 ELSE 0 END), 0) AS matched_listings,
                COALESCE(SUM(CASE WHEN m.product_id IS NULL OR m.match_score < ? THEN 1 ELSE 0 END), 0) AS unmatched_listings
            FROM ext_bazaarpulse_prices bp
            LEFT JOIN ext_sku_price_matches m ON m.listing_id = bp.listing_id
            LEFT JOIN dim_products p ON p.product_id = m.product_id
            WHERE {where_sql}
            """,
            [min_match_score, min_match_score, *filter_params],
        )

        matched_listings = int(counts_row["matched_listings"]) if counts_row else 0
        unmatched_listings = int(counts_row["unmatched_listings"]) if counts_row else 0

        city_cat_rows = self._repo.fetch_all(
            f"""
            WITH sku_city_agg AS (
                SELECT
                    bp.city AS city,
                    {cat_expr} AS category,
                    p.product_id AS product_id,
                    MAX(p.mrp_inr) AS kestrel_mrp,
                    AVG(bp.current_price_inr) AS avg_sku_comp_price
                FROM ext_bazaarpulse_prices bp
                INNER JOIN ext_sku_price_matches m
                    ON m.listing_id = bp.listing_id AND m.match_score >= ?
                INNER JOIN dim_products p ON p.product_id = m.product_id
                WHERE {where_sql}
                  AND bp.current_price_inr IS NOT NULL
                GROUP BY bp.city, {cat_expr}, p.product_id
            )
            SELECT
                city,
                category,
                COUNT(*) AS sku_count,
                COALESCE(AVG(kestrel_mrp), 0.0) AS avg_kestrel_mrp,
                COALESCE(AVG(avg_sku_comp_price), 0.0) AS avg_competitor_price
            FROM sku_city_agg
            GROUP BY city, category
            ORDER BY city ASC, category ASC
            """,
            [min_match_score, *filter_params],
        )

        by_city_category = [
            CityCategoryPriceRow(
                city=str(row["city"]),
                category=str(row["category"]),
                sku_count=int(row["sku_count"]),
                avg_kestrel_mrp=round(float(row["avg_kestrel_mrp"]), 2),
                avg_competitor_price=round(float(row["avg_competitor_price"]), 2),
                avg_gap_pct=self._safe_pct(
                    float(row["avg_kestrel_mrp"]) - float(row["avg_competitor_price"]),
                    float(row["avg_kestrel_mrp"]),
                ),
            )
            for row in city_cat_rows
        ]
        by_city_category.sort(key=lambda r: (-abs(r.avg_gap_pct), r.city, r.category))

        sku_rows = self._repo.fetch_all(
            f"""
            WITH sku_dispatch AS (
                SELECT
                    product_id,
                    COALESCE(
                        SUM(delivered_qty * unit_price_inr * (1.0 - COALESCE(line_discount_pct, 0) / 100.0)),
                        0.0
                    ) AS dispatch_value_inr
                FROM fact_order_lines
                WHERE include_in_fill_rate = 1
                GROUP BY product_id
            ),
            ranked_listings AS (
                SELECT
                    p.product_id,
                    p.sku_code,
                    p.product_name,
                    {cat_expr} AS category,
                    bp.city AS city,
                    COALESCE(p.mrp_inr, 0.0) AS kestrel_mrp,
                    bp.current_price_inr,
                    bp.retailer,
                    ROW_NUMBER() OVER (
                        PARTITION BY p.product_id, bp.city
                        ORDER BY bp.current_price_inr ASC, bp.retailer ASC
                    ) AS rn
                FROM ext_bazaarpulse_prices bp
                INNER JOIN ext_sku_price_matches m
                    ON m.listing_id = bp.listing_id AND m.match_score >= ?
                INNER JOIN dim_products p ON p.product_id = m.product_id
                WHERE {where_sql}
                  AND bp.current_price_inr IS NOT NULL
            )
            SELECT
                rl.product_id,
                rl.sku_code,
                rl.product_name,
                rl.category,
                rl.city,
                rl.kestrel_mrp,
                MIN(rl.current_price_inr) AS min_competitor_price,
                AVG(rl.current_price_inr) AS avg_competitor_price,
                MAX(CASE WHEN rl.rn = 1 THEN rl.retailer END) AS retailer,
                COALESCE(sd.dispatch_value_inr, 0.0) AS dispatch_value_inr
            FROM ranked_listings rl
            LEFT JOIN sku_dispatch sd ON sd.product_id = rl.product_id
            GROUP BY rl.product_id, rl.sku_code, rl.product_name, rl.category, rl.city, rl.kestrel_mrp, sd.dispatch_value_inr
            """,
            [min_match_score, *filter_params],
        )

        all_skus: list[SkuPriceComparisonRow] = []
        for row in sku_rows:
            mrp = round(float(row["kestrel_mrp"]), 2)
            min_comp = round(float(row["min_competitor_price"]), 2)
            avg_comp = round(float(row["avg_competitor_price"]), 2)
            gap_inr = round(mrp - avg_comp, 2)
            gap_pct = self._safe_pct(mrp - avg_comp, mrp)
            all_skus.append(
                SkuPriceComparisonRow(
                    product_id=int(row["product_id"]),
                    sku_code=str(row["sku_code"]),
                    product_name=str(row["product_name"]),
                    category=str(row["category"]),
                    city=str(row["city"]),
                    kestrel_mrp=mrp,
                    min_competitor_price=min_comp,
                    avg_competitor_price=avg_comp,
                    gap_inr=gap_inr,
                    gap_pct=gap_pct,
                    retailer=str(row["retailer"] or ""),
                    dispatch_value_inr=round(float(row["dispatch_value_inr"]), 2),
                )
            )

        all_skus.sort(key=lambda r: (-r.dispatch_value_inr, -abs(r.gap_pct), r.sku_code, r.city))
        avg_gap_pct = (
            round(sum(r.gap_pct for r in all_skus) / len(all_skus), 2) if all_skus else 0.0
        )

        return PricingResult(
            matched_listings=matched_listings,
            unmatched_listings=unmatched_listings,
            avg_gap_pct=avg_gap_pct,
            by_city_category=by_city_category,
            top_skus=all_skus[:limit],
        )
