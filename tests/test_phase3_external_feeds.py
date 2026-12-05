"""Phase 3 TDD test suite for Partner Freight API, BazaarPulse, and Pricing/Freight services."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from src.api.app import create_app
from src.core.config import Settings
from src.core.db import DatabaseManager
from src.etl.bazaarpulse_ingestor import BazaarPulseIngestor
from src.etl.freight_ingestor import FreightIngestor
from src.services.base import BaseRepository, FilterContext
from src.services.leakage import LeakageService
from src.services.pricing import PricePositionService


@pytest.fixture()
def isolated_settings(tmp_path: Path) -> Settings:
    """Create an isolated analytics.db seeded with minimal dim/fact tables for offline tests."""
    db_path = tmp_path / "analytics.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE dim_regions (region_id INTEGER PRIMARY KEY, region_code TEXT, region_name TEXT, regional_manager TEXT, hq_city TEXT, active_from TEXT, status TEXT);
        INSERT INTO dim_regions VALUES (1, 'WST', 'West', 'D Raghavan', 'Mumbai', '2024-01-01', 'ACTIVE');
        INSERT INTO dim_regions VALUES (2, 'STH', 'South', 'S Iyer', 'Bengaluru', '2024-01-01', 'ACTIVE');

        CREATE TABLE dim_warehouses (warehouse_id INTEGER PRIMARY KEY, warehouse_code TEXT, warehouse_name TEXT, city TEXT, region_id INTEGER, address_line TEXT, pincode TEXT, capacity_pallets INTEGER, chilled_capacity_pallets INTEGER, dock_count INTEGER, opened_date TEXT, manager_name TEXT, shift_pattern TEXT, temp_monitoring TEXT, wms_version TEXT, status TEXT);
        INSERT INTO dim_warehouses (warehouse_id, warehouse_code, warehouse_name, city, region_id, status) VALUES (1, 'WH01', 'Bhiwandi DC', 'Mumbai', 1, 'ACTIVE');
        INSERT INTO dim_warehouses (warehouse_id, warehouse_code, warehouse_name, city, region_id, status) VALUES (3, 'WH03', 'Hoskote DC', 'Bengaluru', 2, 'ACTIVE');

        CREATE TABLE dim_routes (route_id INTEGER PRIMARY KEY, route_code TEXT, route_name TEXT, warehouse_id INTEGER, planned_stops INTEGER, planned_km REAL, vehicle_type TEXT, is_reefer INTEGER, cost_per_km REAL, shift TEXT, service_frequency TEXT, active_from TEXT, active_to TEXT, status TEXT, region_id INTEGER);
        INSERT INTO dim_routes (route_id, route_code, route_name, warehouse_id, is_reefer, region_id, status) VALUES (1, 'RT0001', 'Mumbai Central', 1, 1, 1, 'ACTIVE');
        INSERT INTO dim_routes (route_id, route_code, route_name, warehouse_id, is_reefer, region_id, status) VALUES (2, 'RT0002', 'BLR East', 3, 0, 2, 'ACTIVE');

        CREATE TABLE dim_products (product_id INTEGER PRIMARY KEY, sku_code TEXT, product_name TEXT, brand TEXT, category TEXT, subcategory TEXT, pack_size_value REAL, pack_size_uom TEXT, case_pack INTEGER, mrp_inr REAL, list_price_inr REAL, gst_rate_pct REAL, hsn_code TEXT, shelf_life_days INTEGER, storage_temp_band TEXT, is_chilled INTEGER, abc_class TEXT, min_order_qty_cases INTEGER, unit_weight_grams REAL, barcode_ean13 TEXT, launch_date TEXT, discontinued_date TEXT, supplier_name TEXT, status TEXT, created_at TEXT, updated_at TEXT);
        INSERT INTO dim_products (product_id, sku_code, product_name, brand, category, pack_size_value, pack_size_uom, case_pack, mrp_inr, is_chilled, status) VALUES
            (1, 'SKU00001', 'Amrit Valley Rice 400ml', 'Amrit Valley', 'Staples', 400.0, 'ML', 12, 288.0, 0, 'ACTIVE'),
            (2, 'SKU00002', 'Kestrel Select Paneer 200g', 'Kestrel', 'Dairy', 200.0, 'G', 20, 110.0, 1, 'ACTIVE'),
            (3, 'SKU00003', 'Hillfare Instant Oats 1kg', 'Hillfare', 'Snacks', 1.0, 'KG', 10, 320.0, 0, 'ACTIVE');

        CREATE TABLE dim_calendar (date TEXT PRIMARY KEY, fy_label TEXT, fy_quarter TEXT, year_month TEXT);
        INSERT INTO dim_calendar VALUES ('2026-04-10', 'FY26-27', 'Q1', '2026-04');

        CREATE TABLE fact_order_lines (
            order_line_id INTEGER PRIMARY KEY, order_id INTEGER, order_number TEXT,
            order_date TEXT, fy_label TEXT, fy_quarter TEXT, year_month TEXT,
            outlet_id INTEGER, region_id INTEGER, warehouse_id INTEGER, route_id INTEGER,
            salesperson_id INTEGER, channel TEXT, product_id INTEGER, is_chilled INTEGER,
            order_status TEXT, source_system TEXT, promo_code TEXT, qty_uom TEXT,
            case_pack_at_order INTEGER, ordered_qty REAL, allocated_qty REAL, delivered_qty REAL,
            ordered_cases REAL, delivered_cases REAL, ordered_eaches REAL, delivered_eaches REAL,
            unit_price_inr REAL, line_discount_pct REAL, line_value_inr REAL, gst_rate_pct REAL,
            short_reason_code TEXT, substitution_flag INTEGER, include_in_fill_rate INTEGER,
            is_post_closure_order INTEGER, is_post_discontinuation INTEGER
        );
        INSERT INTO fact_order_lines VALUES
            (1, 100, 'ORD-100', '2026-04-10', 'FY26-27', 'Q1', '2026-04', 1, 1, 1, 1, 1, 'GT', 1, 0, 'DELIVERED', 'ERP_WEB', NULL, 'CASE', 12, 100, 100, 100, 100.0, 100.0, 1200.0, 1200.0, 200.0, 0.0, 20000.0, 5.0, NULL, 0, 1, 0, 0),
            (2, 101, 'ORD-101', '2026-04-10', 'FY26-27', 'Q1', '2026-04', 2, 2, 3, 2, 2, 'MT', 2, 1, 'DELIVERED', 'SFA_MOBILE', NULL, 'CASE', 20, 50, 50, 50, 50.0, 50.0, 1000.0, 1000.0, 100.0, 0.0, 5000.0, 5.0, NULL, 0, 1, 0, 0);

        CREATE TABLE fact_returns (
            return_id INTEGER PRIMARY KEY, credit_note_number TEXT, order_id INTEGER, order_line_id INTEGER,
            outlet_id INTEGER, region_id INTEGER, product_id INTEGER, is_chilled INTEGER,
            return_date TEXT, fy_label TEXT, fy_quarter TEXT, year_month TEXT,
            return_qty REAL, qty_uom TEXT, return_cases REAL, return_eaches REAL,
            return_reason_code TEXT, credit_note_value_inr REAL, disposition TEXT, status TEXT,
            is_realized_leakage INTEGER, approval_date TEXT
        );
        INSERT INTO fact_returns VALUES
            (1, 'CN-1', 100, 1, 1, 1, 1, 0, '2026-04-10', 'FY26-27', 'Q1', '2026-04', 2.0, 'CASE', 2.0, 24.0, 'RT01_NEAR_EXPIRY', 400.0, 'SCRAP', 'APPROVED', 1, NULL);
        """
    )
    conn.commit()
    conn.close()
    return Settings(project_root=tmp_path, source_db_path=db_path, analytics_db_path=db_path, max_retries=5)


def test_freight_ingestor_resilience_normalization_and_checkpoint(isolated_settings: Settings) -> None:
    """FreightIngestor handles 429/503, paise->INR, fuel surcharge, UTC->IST, and 2024-12 dates."""
    calls = {"invoices": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/carriers":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"carrier_id": "CR-101", "name": "Bluewheel Logistics", "mode": "SURFACE", "reefer_capable": True, "sla_hours": 24, "regions": ["West"]}
                    ],
                    "count": 1,
                },
            )
        if request.url.path == "/v1/freight_invoices":
            calls["invoices"] += 1
            if calls["invoices"] == 1:
                return httpx.Response(429, headers={"Retry-After": "0"}, json={"error": "rate_limited"})
            if calls["invoices"] == 2:
                return httpx.Response(503, json={"error": "upstream_unavailable"})
            cursor = request.url.params.get("cursor")
            if not cursor:
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "invoice_id": "FI-0000001",
                                "carrier_id": "CR-101",
                                "carrier_name": "Bluewheel Logistics",
                                "warehouse_code": "WH01",
                                "route_code": "RT0002",  # Mismatched region on purpose: WH01=West wins
                                "invoice_date": "2026-04-10",
                                "service_date": "2026-04-10",
                                "amount": 100_000,  # 1000.00 INR
                                "currency": "INR",
                                "fuel_surcharge_pct": 10.0,
                                "detention_charge": 5_000,  # 50.00 INR
                                "distance_km": 120.5,
                                "weight_kg": 500.0,
                                "temperature_controlled": False,
                                "status": "PAID",
                                "created_at_utc": "2026-04-10T18:30:00Z",  # 2026-04-11T00:00:00+05:30
                            }
                        ],
                        "next_cursor": "cur_1",
                        "page_size": 1,
                        "total_estimate": 2,
                    },
                )
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "invoice_id": "FI-0000002",
                            "carrier_id": "CR-101",
                            "carrier_name": "Bluewheel Logistics",
                            "warehouse_code": "WH03",
                            "route_code": "RT0001",
                            "invoice_date": "2025-01-01",
                            "service_date": "2024-12-29",  # Outside dim_calendar
                            "amount": 50_000,
                            "currency": "INR",
                            "fuel_surcharge_pct": 0.0,
                            "detention_charge": 0,
                            "distance_km": 80.0,
                            "weight_kg": 250.0,
                            "temperature_controlled": True,
                            "status": "DISPUTED",
                            "created_at_utc": "2025-01-01T00:00:00Z",
                        }
                    ],
                    "next_cursor": None,
                    "page_size": 1,
                    "total_estimate": 2,
                },
            )
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url=isolated_settings.partner_api_url)
    ingestor = FreightIngestor(isolated_settings, client=client, sleep_fn=lambda _: None)
    summary = ingestor.run(force=True)
    assert summary["invoices"] == 2
    assert ingestor.is_cached() is True

    with DatabaseManager(isolated_settings.analytics_db_path, read_only=True).connection() as conn:
        row1 = conn.execute("SELECT * FROM ext_freight_invoices WHERE invoice_id='FI-0000001'").fetchone()
        assert row1["region_id"] == 1  # Authoritative from WH01, not RT0002 (South)
        assert row1["base_amount_inr"] == pytest.approx(1000.0)
        assert row1["detention_charge_inr"] == pytest.approx(50.0)
        assert row1["total_cost_inr"] == pytest.approx(1150.0)  # 1000 * 1.10 + 50
        assert "+05:30" in row1["created_at_ist"] or "2026-04-11" in row1["created_at_ist"]

        row2 = conn.execute("SELECT * FROM ext_freight_invoices WHERE invoice_id='FI-0000002'").fetchone()
        assert row2["fy_label"] == "FY24-25"
        assert row2["fy_quarter"] == "Q3"


def test_bazaarpulse_ingestor_all_city_formats_robots_and_matching(isolated_settings: Settings) -> None:
    """BazaarPulseIngestor respects robots.txt, parses all 4 city price formats, and matches SKUs."""
    visited: list[str] = []
    pages = {
        "/robots.txt": "User-agent: *\nDisallow: /internal/\nDisallow: /admin/\nAllow: /\n",
        "/index.html": '<html><body><a href="/city/mumbai/page/1.html">Mumbai</a><a href="/internal/margin-sheet.html">Secret</a></body></html>',
        "/sitemap.txt": "/index.html\n/product/1.html\n/product/2.html\n/product/3.html\n/product/4.html\n/product/387.html\n/internal/margin-sheet.html\n",
        "/city/mumbai/page/1.html": '<div class="card"><a href="/product/1.html">Detail</a></div>',
        "/product/1.html": '<html><body><p class="muted">Home / Mumbai / Staples</p><div class="card"><h2>Combo AMRITVALLEY RICE 400ML (New)</h2><p class="muted">Retailer: DailyKart &middot; City: Mumbai &middot; Pack: 400 ml</p><p><strong>Current price:</strong> <span class="price">&#8377;267.74</span></p><p class="muted">MRP &#8377;288 &middot; Out of stock</p><table><tr><th>Observed on</th><th>Price</th></tr><tr><td>2026-06-14</td><td>&#8377;259.74</td></tr></table></div></body></html>',
        "/product/2.html": '<html><body><p class="muted">Home / Bengaluru / Dairy</p><div class="card"><h2>Kestrel Sel. Paneer 200G</h2><p class="muted">Retailer: FreshMart &middot; City: Bengaluru &middot; Pack: 200 g</p><span class="pricing-block" data-price-paise="9850" data-currency="INR">Price on card</span><p class="muted">MRP &#8377;110 &middot; In stock</p></div></body></html>',
        "/product/3.html": '<html><body><p class="muted">Home / Delhi NCR / Snacks</p><div class="card"><h2>Hillfare Inst. Oats 1KG - Family Pack</h2><p class="muted">Retailer: QuickBasket &middot; City: Delhi NCR &middot; Pack: 1 kg</p><div class="amt"><em>Rs.</em> 295.00 <small>incl. taxes</small></div><p class="muted">MRP &#8377;320 &middot; In stock</p></div></body></html>',
        "/product/4.html": '<html><body><p class="muted">Home / Chennai / Beverages</p><div class="card"><h2>Unknown Brand Mystery Drink 500ML</h2><p class="muted">Retailer: SouthShop &middot; City: Chennai &middot; Pack: 500 ml</p><b class="sellingPrice">INR 150.00</b><p class="muted">MRP &#8377;160 &middot; In stock</p></div></body></html>',
    }

    def handler(request: httpx.Request) -> httpx.Response:
        visited.append(request.url.path)
        if request.url.path in pages:
            return httpx.Response(200, text=pages[request.url.path])
        return httpx.Response(404, text="Not Found")

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url=isolated_settings.bazaarpulse_url)
    ingestor = BazaarPulseIngestor(isolated_settings, client=client)
    summary = ingestor.run(force=True)

    assert "/internal/margin-sheet.html" not in visited
    assert summary["listings"] == 4
    assert summary["matched"] >= 3

    with DatabaseManager(isolated_settings.analytics_db_path, read_only=True).connection() as conn:
        p1 = conn.execute("SELECT city, current_price_inr FROM ext_bazaarpulse_prices WHERE listing_id=1").fetchone()
        assert p1["city"] == "Mumbai" and p1["current_price_inr"] == pytest.approx(267.74)

        p2 = conn.execute("SELECT city, current_price_inr FROM ext_bazaarpulse_prices WHERE listing_id=2").fetchone()
        assert p2["city"] == "Bengaluru" and p2["current_price_inr"] == pytest.approx(98.50)

        p3 = conn.execute("SELECT city, current_price_inr FROM ext_bazaarpulse_prices WHERE listing_id=3").fetchone()
        assert p3["city"] == "Delhi" and p3["current_price_inr"] == pytest.approx(295.00)

        m1 = conn.execute("SELECT product_id, match_score FROM ext_sku_price_matches WHERE listing_id=1").fetchone()
        m2 = conn.execute("SELECT product_id, match_score FROM ext_sku_price_matches WHERE listing_id=2").fetchone()
        m3 = conn.execute("SELECT product_id, match_score FROM ext_sku_price_matches WHERE listing_id=3").fetchone()
        assert m1["product_id"] == 1 and m1["match_score"] >= 0.75
        assert m2["product_id"] == 2 and m2["match_score"] >= 0.75
        assert m3["product_id"] == 3 and m3["match_score"] >= 0.75


def test_leakage_freight_and_pricing_services_and_api(isolated_settings: Settings) -> None:
    """LeakageService computes freight/case and PricePositionService + /api/v1/pricing work cleanly."""
    # Seed ext_* tables directly via ingestors or SQL, then test services & API
    test_freight_ingestor_resilience_normalization_and_checkpoint(isolated_settings)
    test_bazaarpulse_ingestor_all_city_formats_robots_and_matching(isolated_settings)

    repo = BaseRepository(DatabaseManager(isolated_settings.analytics_db_path, read_only=True))
    lk = LeakageService(repo).get_leakage(FilterContext(fy_label="FY26-27", fy_quarter="Q1"))
    assert lk.freight_available is True
    assert lk.freight_total_inr == pytest.approx(1150.0)
    assert lk.freight_paid_inr == pytest.approx(1150.0)
    # National delivered cases = 100 (WH01) + 50 (WH03) = 150 -> 1150 / 150 = 7.67
    assert lk.freight_cost_per_case == pytest.approx(7.67)
    assert len(lk.freight_by_warehouse) == 1
    assert lk.freight_by_warehouse[0].freight_cost_per_case == pytest.approx(11.50)
    assert lk.freight_by_carrier[0].carrier_id == "CR-101"

    west_lk = LeakageService(repo).get_leakage(FilterContext(fy_label="FY26-27", fy_quarter="Q1", region_id=1))
    assert west_lk.freight_cost_per_case == pytest.approx(11.50)

    pricing = PricePositionService(repo).get_pricing(min_match_score=0.75)
    assert pricing.matched_listings >= 3
    assert pricing.unmatched_listings >= 1
    assert len(pricing.by_city_category) >= 3
    assert len(pricing.top_skus) >= 3

    client = TestClient(create_app(isolated_settings))
    res_lk = client.get("/api/v1/leakage?fy_label=FY26-27&fy_quarter=Q1")
    assert res_lk.status_code == 200
    assert res_lk.json()["freight_available"] is True
    assert res_lk.json()["freight_cost_per_case"] == pytest.approx(7.67)

    res_pr = client.get("/api/v1/pricing?city=Mumbai")
    assert res_pr.status_code == 200
    assert len(res_pr.json()["top_skus"]) >= 1


def test_pricing_multi_retailer_and_sku_weighting(isolated_settings: Settings) -> None:
    """Verify lowest-price retailer attribution and SKU-weighted city/category averages."""
    conn = sqlite3.connect(isolated_settings.analytics_db_path)
    conn.executescript(
        """
        CREATE TABLE ext_bazaarpulse_prices (
            listing_id INTEGER PRIMARY KEY, title TEXT, retailer TEXT, city TEXT,
            category TEXT, pack_text TEXT, current_price_inr REAL, mrp_inr REAL,
            in_stock INTEGER, last_seen_date TEXT, price_history_json TEXT
        );
        CREATE TABLE ext_sku_price_matches (
            listing_id INTEGER PRIMARY KEY, product_id INTEGER, sku_code TEXT,
            match_score REAL, match_method TEXT
        );
        INSERT INTO ext_bazaarpulse_prices VALUES
            (1, 'Amrit Valley Rice 400ml', 'AlphaMart', 'Mumbai', 'Staples', '400 ml', 280.0, 288.0, 1, '2026-06-14', '[]'),
            (2, 'Amrit Valley Rice 400ml', 'ZetaStore', 'Mumbai', 'Staples', '400 ml', 250.0, 288.0, 1, '2026-06-14', '[]'),
            (3, 'Null Price Item', 'AlphaMart', 'Mumbai', 'Staples', '400 ml', NULL, 288.0, 0, '2026-06-14', '[]');
        INSERT INTO ext_sku_price_matches VALUES
            (1, 1, 'SKU00001', 1.0, 'token'),
            (2, 1, 'SKU00001', 1.0, 'token'),
            (3, 1, 'SKU00001', 1.0, 'token');
        """
    )
    conn.commit()
    conn.close()

    repo = BaseRepository(DatabaseManager(isolated_settings.analytics_db_path, read_only=True))
    res = PricePositionService(repo).get_pricing(city="Mumbai", category="Staples", min_match_score=0.75)
    assert len(res.top_skus) == 1
    assert res.top_skus[0].min_competitor_price == pytest.approx(250.0)
    assert res.top_skus[0].retailer == "ZetaStore"  # Not AlphaMart!
    assert res.by_city_category[0].sku_count == 1
    assert res.by_city_category[0].avg_competitor_price == pytest.approx(265.0)


def test_freight_checkpoint_resume_and_region_filter(isolated_settings: Settings) -> None:
    """Verify FreightIngestor resumes from an incomplete checkpoint and LeakageService filters by region."""
    test_freight_ingestor_resilience_normalization_and_checkpoint(isolated_settings)

    # Simulate an incomplete checkpoint at cur_1
    conn = sqlite3.connect(isolated_settings.analytics_db_path)
    conn.execute(
        "UPDATE ext_ingest_checkpoints SET next_cursor='cur_1', completed=0 WHERE source_name='freight_invoices'"
    )
    conn.execute("DELETE FROM ext_freight_invoices WHERE invoice_id='FI-0000002'")
    conn.commit()
    conn.close()

    seen_cursors: list[str | None] = []

    def resume_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/carriers":
            return httpx.Response(200, json={"data": [], "count": 0})
        if request.url.path == "/v1/freight_invoices":
            cur = request.url.params.get("cursor")
            seen_cursors.append(cur)
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "invoice_id": "FI-0000002",
                            "carrier_id": "CR-101",
                            "carrier_name": "Bluewheel Logistics",
                            "warehouse_code": "WH03",
                            "route_code": "RT0001",
                            "invoice_date": "2025-01-01",
                            "service_date": "2024-12-29",
                            "amount": 50_000,
                            "currency": "INR",
                            "fuel_surcharge_pct": 0.0,
                            "detention_charge": 0,
                            "distance_km": 80.0,
                            "weight_kg": 250.0,
                            "temperature_controlled": True,
                            "status": "DISPUTED",
                            "created_at_utc": "2025-01-01T00:00:00Z",
                        }
                    ],
                    "next_cursor": None,
                    "page_size": 1,
                    "total_estimate": 2,
                },
            )
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(resume_handler), base_url=isolated_settings.partner_api_url)
    ingestor = FreightIngestor(isolated_settings, client=client, sleep_fn=lambda _: None)
    assert ingestor.is_cached() is False
    ingestor.run(force=False)
    assert seen_cursors == ["cur_1"]
    assert ingestor.is_cached() is True

    repo = BaseRepository(DatabaseManager(isolated_settings.analytics_db_path, read_only=True))
    west_lk = LeakageService(repo).get_leakage(FilterContext(fy_label="FY26-27", fy_quarter="Q1", region_id=1))
    assert west_lk.freight_total_inr == pytest.approx(1150.0)
    south_lk = LeakageService(repo).get_leakage(FilterContext(fy_label="FY26-27", fy_quarter="Q1", region_id=2))
    assert south_lk.freight_total_inr == pytest.approx(0.0)
