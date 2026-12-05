# Phase 1 Plan — Clean Analytical Data Layer

**Spec reference:** [specs/01_data_layer_spec.md](../specs/01_data_layer_spec.md)

## 1. Objective
Build the reusable `src/core/` foundation and `src/etl/` analytical database builder so `data/analytics.db` is cleanly generated from `data/kestrel_ops.db` (read-only) and verified with automated tests.

## 2. Deliverables

1. **Repo Hygiene & Dependencies**
   - `.gitignore` (exclude `data/kestrel_ops.db`, `data/csv/`, `data/analytics.db`, `.venv/`, `__pycache__/`, `.DS_Store`)
   - `requirements.txt` (`fastapi`, `uvicorn`, `httpx`, `beautifulsoup4`, `pytest`)
2. **`src/core/` (Shared OOP Foundation — DRY & SRP)**
   - `src/core/config.py`: `Settings` dataclass with paths, FY start month (`4`), SLA thresholds (`OTIF_MAX_DELAY_MINUTES = 0`, `LATE_THRESHOLD_MINUTES = 120`), and city normalization map.
   - `src/core/db.py`: `DatabaseManager` context-managed SQLite connection factory (`read_only` vs `read_write`).
   - `src/core/domain.py`: Shared pure helpers (`compute_fy_label_and_quarter`, `normalize_city`, `convert_uom_to_cases_and_eaches`).
3. **`src/etl/` (Analytical Builder)**
   - `src/etl/base.py`: `BaseBuilder` / `BaseIngestor` abstract base classes (`abc.ABC`).
   - `src/etl/analytics_builder.py`: `AnalyticsBuilder(BaseBuilder)` building `dim_regions`, `dim_warehouses`, `dim_outlets`, `dim_products`, `dim_calendar`, `fact_order_lines`, `fact_deliveries`, `fact_returns`, `fact_inventory_snapshots`, `dq_summary`, plus indexes.
4. **`tests/test_phase1_analytics.py`**
   - Automated `pytest` suite verifying:
     - `dim_outlets` has 0 `TST%` / `is_deleted = 1` rows and 0 unnormalized `Bangalore` / `New Delhi` rows.
     - `fact_order_lines` `cases * case_pack_at_order == eaches` (within floating-point tolerance).
     - `fact_returns` has 0 negative `return_cases` / `return_eaches`, and `is_realized_leakage` matches `status = 'APPROVED'`.
     - `fact_deliveries` `is_chilled_delivery` captures orders with `is_chilled = 1` SKUs (including non-reefer routes).
     - `dq_summary` records all expected anomaly counts.
     - Q1 FY26–27 and Q1 FY25–26 summary metrics compute cleanly.

## 3. Exit Criteria
- `python3 -m src.etl.analytics_builder` builds `data/analytics.db` without errors.
- `pytest tests/test_phase1_analytics.py` passes 100%.
