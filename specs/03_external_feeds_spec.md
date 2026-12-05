# 03 — External Feeds Layer Specification

> **Source of Truth** for `src/etl/freight_ingestor.py` (Partner Logistics API) and `src/etl/bazaarpulse_ingestor.py` (BazaarPulse competitor price site).

## 1. Shared Interface (`BaseIngestor`)

Both ingestors inherit from `BaseIngestor(ABC)` ([src/etl/base.py](../src/etl/base.py)):
- `fetch()`, `normalize(raw_payload)`, `persist(records)`, `is_cached()`, and `run(force=False)`.
- **Local Caching**: Ingested tables are persisted in `data/analytics.db` (`ext_*`) and preserved across `AnalyticsBuilder` rebuilds, so the Control Tower cold-starts without re-crawling on every boot.

## 2. Partner Logistics API ([src/etl/freight_ingestor.py](../src/etl/freight_ingestor.py))

- **Source**: `partner_api/server.py` on `http://localhost:8088` with header `X-API-Key: kp_live_7f3a9c21`.
- **CLI**: `.venv/bin/python -m src.etl.freight_ingestor [--force]` (`--force` resets checkpoint and re-ingests from the start).
- **Resilience**:
  - Cursor-paginated `GET /v1/freight_invoices` (`limit=200`) plus `GET /v1/carriers`.
  - Honors `Retry-After` on HTTP `429`, uses exponential backoff on HTTP `503` / transport errors up to `Settings.max_retries`, and checkpoints `next_cursor` in `ext_ingest_checkpoints` after each page.
- **Normalization**:
  - Converts `amount` and `detention_charge` from **paise -> INR** (`/ 100.0`).
  - Computes `total_cost_inr = base_amount_inr * (1.0 + fuel_surcharge_pct / 100.0) + detention_charge_inr`.
  - Converts `created_at_utc` from **UTC -> `Asia/Kolkata`** (`created_at_ist`).
  - Maps `service_date` to `(fy_label, fy_quarter, year_month)` via `compute_fy_label_and_quarter()`.
  - Uses `dim_warehouses.region_id` as the authoritative `region_id` (since `warehouse_code` and `route_code` are independently randomized in the mock feed).
- **Target Tables**:
  - `ext_carriers` (`carrier_id`, `name`, `mode`, `reefer_capable`, `sla_hours`, `regions_json`)
  - `ext_freight_invoices` (`invoice_id`, `carrier_id`, `carrier_name`, `warehouse_code`, `warehouse_id`, `region_id`, `route_code`, `route_id`, `invoice_date`, `service_date`, `fy_label`, `fy_quarter`, `year_month`, `base_amount_inr`, `currency`, `fuel_surcharge_pct`, `detention_charge_inr`, `total_cost_inr`, `distance_km`, `weight_kg`, `temperature_controlled`, `status`, `created_at_utc`, `created_at_ist`)
  - `ext_ingest_checkpoints` (`source_name`, `next_cursor`, `completed`, `updated_at`)

## 3. BazaarPulse Competitor Pricing ([src/etl/bazaarpulse_ingestor.py](../src/etl/bazaarpulse_ingestor.py))

- **Source**: Static HTML site in `bazaarpulse_site/` served at `http://localhost:8080`.
- **CLI**: `.venv/bin/python -m src.etl.bazaarpulse_ingestor` (skips if `is_cached()` is True).
- **Compliance & Resilience**:
  - Fetches `/robots.txt` and skips disallowed path prefixes (`/internal/`, `/admin/`).
  - Crawls from `/index.html` and `/sitemap.txt`, tolerating uneven city pagination (e.g., Delhi `15` pages vs. `17` for other cities) and missing/unreachable pages without failing.
  - Handles all 4 city price markups (including Bengaluru `data-price-paise / 100`) and normalizes cities via `normalize_city()` (`Delhi NCR` -> `Delhi`).
- **SKU Matching**:
  - Strips promotional wrappers (`Combo`, `Pack of N`, `(New)`, `| Best Before...`, `- Family Pack`), expands abbreviations (`sel.` -> `select`, `inst.` -> `instant`, `frzn.` -> `frozen`, `amritvalley` -> `amrit valley`), and normalizes pack sizes to canonical `G` / `ML` units.
  - Scores listings against `dim_products` and stores matches in `ext_sku_price_matches` (`PricePositionService` filters to `match_score >= 0.75` by default).
- **Target Tables**:
  - `ext_bazaarpulse_prices` (`listing_id`, `title`, `category`, `retailer`, `city`, `pack_text`, `pack_size_value`, `pack_size_uom`, `current_price_inr`, `mrp_inr`, `in_stock`, `price_history_json`, `last_seen_date`, `source_url`, `ingested_at`)
  - `ext_sku_price_matches` (`listing_id`, `product_id`, `sku_code`, `normalized_title`, `match_score`, `matched_at`)
