# 01 — Data & ETL Layer Specification

> **Source of Truth** for `src/etl/base.py` (`BaseBuilder`), `src/etl/analytics_builder.py` (`AnalyticsBuilder`), and the `data/analytics.db` schema.

## 1. Design Principles

- **Non-destructive**: `data/kestrel_ops.db` is opened strictly in read-only mode (`DatabaseManager(..., read_only=True)`). All cleaned tables live in `data/analytics.db`.
- **Atomic & Idempotent**: `AnalyticsBuilder` ([src/etl/analytics_builder.py](../src/etl/analytics_builder.py)) builds into a temporary file (`data/analytics.tmp.db`), checkpoints WAL and switches to `DELETE` journal mode, preserves any existing `ext_*` tables/indexes via `_preserve_ext_tables()`, and atomically swaps via `os.replace()`.
- **Template-Method Lifecycle (`BaseBuilder`)** ([src/etl/base.py](../src/etl/base.py)):
  - `extract()` -> `transform()` -> `load()` -> `verify()`, orchestrated by `run()`.
  - CLI entrypoint: `.venv/bin/python -m src.etl.analytics_builder`.

## 2. Target Schema (`data/analytics.db`)

### Dimensions
| Table | Source & Cleaning / Normalization Rules |
|---|---|
| `dim_regions` | Direct copy of `regions` (5 regions: West, South, North, East, Central, with `regional_manager` and `hq_city`). |
| `dim_warehouses` | Direct copy of `warehouses` (8 DCs: `WH01`–`WH08`). |
| `dim_routes` | Direct copy of `routes` (`route_id`, `route_code`, `route_name`, `warehouse_id`, `is_reefer`, `vehicle_type`, `region_id`, `status`, etc.). |
| `dim_products` | Direct copy of `products` (`product_id`, `sku_code`, `product_name`, `brand`, `category`, `case_pack`, `mrp_inr`, `list_price_inr`, `is_chilled`, `discontinued_date`, `status`, etc.). |
| `dim_outlets` | Excludes `outlet_code LIKE 'TST%'` and `is_deleted = 1`. Normalizes `city` via `normalize_city()`. Adds `is_gst_duplicate` (`1` when non-null `gst_number` appears > 1 time among valid outlets). Retains `closed_date` for historical pre-closure orders. |
| `dim_calendar` | All dates from `2025-01-01` (`CALENDAR_START`) to `2026-06-30` (`CALENDAR_END`) plus any additional dates from source facts, mapped via `compute_fy_label_and_quarter()`. |

### Facts
| Table | Key Transformations & Computed Flags |
|---|---|
| `fact_order_lines` | Joins `orders` + `order_lines` + `dim_outlets` + `dim_products` + `dim_calendar`. Computes `ordered_cases`, `delivered_cases`, `ordered_eaches`, `delivered_eaches` via `convert_uom_to_cases_and_eaches()`. Flags `is_post_closure_order` (`order_date > closed_date`), `is_post_discontinuation` (`order_date > discontinued_date`), and `include_in_fill_rate` (`order_status NOT IN ('CANCELLED', 'OPEN') AND is_post_closure_order = 0`). |
| `fact_deliveries` | Joins `deliveries` + `routes` + valid orders + `chilled_orders` + `dim_calendar`. Sets `has_chilled_sku` / `is_chilled_delivery` based on whether the order contains any `is_chilled = 1` SKU (not `routes.is_reefer`). Computes `is_otif` (`delivery_status = 'DELIVERED' AND delay_minutes IS NOT NULL AND delay_minutes <= otif_max_delay_minutes`) and `is_late_2h` (`delay_minutes > late_threshold_minutes`). |
| `fact_returns` | `returns_credit_notes` joined with valid outlets, products, and calendar. Normalizes negative `return_qty` via `ABS(return_qty)` into `return_cases` / `return_eaches`. Sets `is_realized_leakage = 1` when `status = 'APPROVED'`. |
| `fact_inventory_snapshots` | `inventory_snapshots` joined with `dim_products` (`is_chilled`), `dim_warehouses` (`region_id`), and `dim_calendar`. Computes `days_to_expiry` (`expiry_date - snapshot_date` in days). |

> External feed tables (`ext_carriers`, `ext_freight_invoices`, `ext_ingest_checkpoints`, `ext_bazaarpulse_prices`, `ext_sku_price_matches`) also reside in `data/analytics.db` and are documented in [03 — External Feeds Layer](03_external_feeds_spec.md).

## 3. Data Quality Audit (`dq_summary`)

`AnalyticsBuilder` logs the following `anomaly_key` records in `dq_summary`:
- `excluded_test_outlets`: Test outlets (`outlet_code LIKE 'TST%'`) excluded from `dim_outlets`.
- `excluded_deleted_outlets`: Soft-deleted outlets (`is_deleted = 1`) excluded from `dim_outlets`.
- `duplicate_gst_outlets`: Valid outlets sharing a non-null `gst_number` (`is_gst_duplicate = 1`).
- `post_closure_orders`: Orders placed after outlet `closed_date` (notes include spanned order-line count).
- `post_discontinuation_lines`: Order lines placed after product `discontinued_date`.
- `non_reefer_chilled_excursions`: Temperature excursions on chilled deliveries routed on `is_reefer = 0` vehicles.
- `negative_return_qty_rows`: Return credit notes with negative `return_qty` in source (normalized via `ABS()`).
- `rejected_or_pending_returns`: Return credit notes with `status IN ('REJECTED', 'PENDING')` (`is_realized_leakage = 0`).

## 4. Verification Contract

`AnalyticsBuilder.verify()` and [tests/test_phase1_analytics.py](../tests/test_phase1_analytics.py) assert:
- `0` test (`TST%`) or deleted (`is_deleted = 1`) outlets in `dim_outlets`.
- `0` unnormalized `Bangalore` or `New Delhi` city values in `dim_outlets`.
- Exact `cases * case_pack == eaches` parity on `fact_order_lines` and `fact_returns`.
- Non-empty `dq_summary` and valid `dim_calendar` FY/quarter mappings.
