# Phase 3 Plan — External Feeds (Partner Freight API & BazaarPulse)

**Spec references:** [specs/03_external_feeds_spec.md](../specs/03_external_feeds_spec.md), [specs/02_service_api_spec.md](../specs/02_service_api_spec.md), [specs/04_qa_and_ui_spec.md](../specs/04_qa_and_ui_spec.md), [docs/03_External_Sources.md](../docs/03_External_Sources.md)

## 1. Objective
Ingest carrier freight invoices from the Partner Logistics API (`:8088`) and competitor shelf prices from BazaarPulse (`:8080` / `bazaarpulse_site/`) into `data/analytics.db` using resilient OOP ingestors, then expose **Freight Cost per Delivered Case** and **Price Position (MRP vs. Competitor Shelf)** in the Control Tower API and UI.

## 2. Pre-Phase 3 Core & ETL Adjustments
- `src/core/domain.py`: Add `"Delhi NCR": "Delhi"` to `DEFAULT_CITY_MAP` so `normalize_city()` handles BazaarPulse's `"Delhi NCR"` cleanly (DRY).
- `src/core/config.py`: Add `Settings` fields (`partner_api_url`, `partner_api_key`, `bazaarpulse_url`, `http_timeout_s`, `max_retries`).
- `src/etl/base.py`: Add concrete `run(force: bool = False)` orchestration on `BaseIngestor`.
- `src/etl/analytics_builder.py`: Preserve existing `ext_*` tables if present when rebuilding `data/analytics.db` (or isolate tests on `tmp_path`).

## 3. Deliverables

### A. Partner Logistics API Ingestor (`src/etl/freight_ingestor.py`)
- `FreightIngestor(BaseIngestor)` (accepting injectable `httpx.Client` / transport for offline unit testing):
  - Fetches `GET /v1/carriers` and cursor-paginated `GET /v1/freight_invoices` with `X-API-Key: kp_live_7f3a9c21`.
  - **Resilience & Checkpointing**: Honors `Retry-After` on `429`, retries `503` / timeouts with exponential backoff, and persists cursor progress in `ext_ingest_checkpoints` so interrupted 208-page walks resume cleanly.
  - **Normalization**:
    - `base_amount_inr = amount / 100.0`, `detention_charge_inr = detention_charge / 100.0`, `fuel_surcharge_pct = float(...)`.
    - `total_cost_inr = round(base_amount_inr * (1.0 + fuel_surcharge_pct / 100.0) + detention_charge_inr, 2)` (explicitly documented in `DECISIONS.md`).
    - Converts `created_at_utc` from **UTC → `Asia/Kolkata`**.
    - Computes `(fy_label, fy_quarter, year_month)` via `compute_fy_label_and_quarter(service_date, settings.fy_start_month)` (handles the 133 `2024-12-29..31` invoices outside `dim_calendar`).
    - Resolves `warehouse_id` and authoritative `region_id` via `dim_warehouses` (`warehouse_code`), plus `route_id` via `dim_routes` (`route_code`). *(Note: `warehouse_code` and `route_code` in `partner_api/server.py` are independently randomized with 87.6% warehouse mismatch, so `dim_warehouses.region_id` is authoritative.)*
  - Persists `ext_carriers` and `ext_freight_invoices` in `data/analytics.db`; `is_cached()` skips re-crawling when complete unless `force=True`.

### B. BazaarPulse Scraper & SKU Matcher (`src/etl/bazaarpulse_ingestor.py`)
- `BazaarPulseIngestor(BaseIngestor)` (accepting injectable `httpx.Client` / transport):
  - Parses `robots.txt` and strictly skips disallowed paths (`/internal/`, `/admin/`).
  - Crawls via `/index.html` and `/sitemap.txt`, handling uneven city pagination (`15` vs `17` pages) and missing product pages (`387`, `458`, `777` of `1..1137`) gracefully.
  - **Multi-Strategy Price Extraction** (all 4 city markup conventions):
    - Mumbai: `.price` (`₹267.74`)
    - Bengaluru: `.pricing-block[data-price-paise]` (`/ 100.0` — paise → INR!)
    - Delhi NCR: `.amt` (`Rs. 88.68`)
    - Chennai: `.sellingPrice` (`INR 296.86`)
  - Normalizes city via `normalize_city()` (`Delhi NCR → Delhi`, `Bangalore → Bengaluru`).
  - **SKU Matcher**: Strips promo wrappers (`Combo `, `Pack of 1 `, `(New)`, `| Best Before 6M`, `- Family Pack`), expands abbreviations (`Sel. → Select`, `Inst. → Instant`, `Frzn → Frozen`, `AmritValley → Amrit Valley`), normalizes pack sizes (`KG → G * 1000`, `L → ML * 1000`), and matches against `dim_products` with confidence score stored in `ext_sku_price_matches`.
  - Persists `ext_bazaarpulse_prices` and `ext_sku_price_matches` in `data/analytics.db`.

### C. Domain Services & API Extensions
- **Update `LeakageService` (`src/services/leakage.py`)**:
  - When `ext_freight_invoices` exists, compute **Freight Cost per Delivered Case** at `(warehouse_id, fy_label, fy_quarter)` grain using `fact_order_lines` (`WHERE include_in_fill_rate = 1`) as the `delivered_cases` denominator, breaking out `PAID` vs `DISPUTED`/`PENDING` invoices, plus carrier spend & share breakdown.
- **Add `PricePositionService` (`src/services/pricing.py`)**:
  - Compares `dim_products.mrp_inr` vs. lowest and average observed BazaarPulse competitor shelf price by `city` and `category`, plus top SKUs by dispatch value (filtering to `match_score >= min_match_score`, default `0.75`, and surfacing unmatched count).
- **API (`src/api/routers.py`, `src/api/schemas.py`)**:
  - Update `LeakageResponse` with `freight_total_inr`, `freight_paid_inr`, `freight_cost_per_case`, `freight_by_warehouse`, `freight_by_carrier`.
  - Add `GET /api/v1/pricing` (`PricingResponse`) with optional `city`, `category`, and `min_match_score` filters.

### D. Control Tower UI (`src/web/`)
- Update *Money & Leakage* tab to display **Freight Cost per Delivered Case** by warehouse and carrier spend/share.
- Add *Price Position* tab displaying Kestrel MRP vs. Competitor Shelf Price gap by city & category and top-SKU comparison table.

### E. TDD Tests (`tests/test_phase3_external_feeds.py`)
- Completely **offline & isolated** (uses `tmp_path` SQLite DBs + `httpx.MockTransport` + sample HTML fixtures — never requires live `:8080`/`:8088` servers and never mutates `data/analytics.db`).
- Tests: `429 Retry-After` & `503` backoff, cursor checkpointing/resume, paise→INR & `fuel_surcharge_pct` math, UTC→IST, `2024-12-29` `service_date` FY mapping, all 4 BazaarPulse city price formats (including Bengaluru `data-price-paise`), `robots.txt` `/internal/` exclusion, SKU abbreviation/pack matching, `LeakageService` freight cost/case, and `PricePositionService` / `GET /api/v1/pricing`.

## 4. Exit Criteria
- `tests/test_phase3_external_feeds.py` written first (Red), then all Phase 3 modules implemented (Green).
- `pytest tests/test_phase1_analytics.py tests/test_phase2_services_api.py tests/test_phase3_external_feeds.py` passes 100%.
- Live ingestors run against local `partner_api/server.py` and `bazaarpulse_site/` to populate `data/analytics.db`.
