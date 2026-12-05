# Phase 2 Plan — Domain Services, FastAPI API & Core Control Tower UI

**Spec references:** [specs/01_data_layer_spec.md](../specs/01_data_layer_spec.md), [specs/02_service_api_spec.md](../specs/02_service_api_spec.md), [specs/04_qa_and_ui_spec.md](../specs/04_qa_and_ui_spec.md)

## 1. Objective
Expose the cleaned `data/analytics.db` through modular OOP domain services (with typed DTOs), a FastAPI REST API, and a zero-build Control Tower web UI runnable from a single command.

## 2. Pre-Phase 2 Data Layer Backfill (`src/etl/analytics_builder.py`)
- Add `dim_routes` (`route_id`, `route_code`, `route_name`, `warehouse_id`, `vehicle_type`, `is_reefer`, `region_id`, `status`) to `AnalyticsBuilder` and `specs/01_data_layer_spec.md`.
- Add `year_month` index on `fact_deliveries` and `fact_order_lines` for fast monthly trend queries.
- Rebuild `data/analytics.db` and re-run `tests/test_phase1_analytics.py`.

## 3. Deliverables

### A. Domain Services (`src/services/`)
- `src/services/base.py`:
  - `FilterContext` frozen dataclass (`fy_label: str = "FY26-27"`, `fy_quarter: str = "Q1"`, `region_id: int | None = None`, `uom: Literal["CASE", "EACH"] = "CASE"`, `otif_grace_minutes: int = 0`).
  - Typed `@dataclass(frozen=True)` DTOs (e.g., `ServiceKPIResult`, `WorstPerformerRow`, `ColdChainResult`, `LeakageResult`, `OverviewResult`, `DQAnomalyRow`) so services never return raw untyped dicts.
  - `BaseRepository`: injected with `DatabaseManager(read_only=True)`, provides parameterized `fetch_all` / `fetch_one` / `table_exists` helpers.
  - `BaseAnalyticsService(ABC)`: base class receiving `BaseRepository`.
- `src/services/service_kpi.py` (`ServiceKPIService`):
  - **Fill Rate**: `SUM(delivered_cases|eaches) / SUM(ordered_cases|eaches)` where `include_in_fill_rate = 1` (excludes `CANCELLED`, `OPEN`, and `is_post_closure_order = 1`), plus separate **Cancellation Rate**.
  - **OTIF**: Computed dynamically as `delivery_status = 'DELIVERED' AND delay_minutes IS NOT NULL AND delay_minutes <= ?` (using `otif_grace_minutes` so the toggle actually works).
  - **Worst Performers**: Joined to `dim_warehouses`, `dim_routes`, `dim_outlets`; supports `limit` (default `10`) and `min_orders` (default `5` for outlets/routes) so 1-order noise doesn't crowd out systemic issues; includes `>120m` late rate (`is_late_2h`).
- `src/services/cold_chain.py` (`ColdChainService`):
  - Chilled deliveries (`is_chilled_delivery = 1`), temperature excursions per 100 chilled deliveries (overall + monthly trend), and non-reefer chilled exposure.
  - **Near-Expiry Inventory**: Strictly filters `fact_inventory_snapshots` to `snapshot_date = (SELECT MAX(snapshot_date) ...)` within the active `FilterContext` (avoiding 13x weekly double-counting) and exposes `snapshot_date`.
  - **Cold-Chain Returns**: `RT06_COLD_CHAIN_BREACH` count & `APPROVED` value.
- `src/services/leakage.py` (`LeakageService`):
  - **Dispatch Value**: `SUM(delivered_qty * unit_price_inr * (1.0 - COALESCE(line_discount_pct, 0) / 100.0))` on `include_in_fill_rate = 1` (`order_status IN ('DELIVERED', 'PARTIAL')`, `is_post_closure_order = 0`) — never using `line_value_inr` directly since `CANCELLED`/`PARTIAL` rows store ordered value.
  - **Returns Leakage**: `is_realized_leakage = 1` (`APPROVED`) as % of dispatch value by category and `return_reason_code`, with `PENDING` / `REJECTED` broken out separately.
  - **Freight Readiness**: Checks `table_exists("ext_freight_invoices")` and returns `freight_available: false` cleanly until Phase 3.
- `src/services/dq_audit.py` (`DataQualityService`):
  - Exposes `dq_summary` rows.
- `src/services/overview.py` (`OverviewService`):
  - Front-page **Q1 FY26–27** executive summary with **Optional YoY deltas** (`float | None` — populated when prior-year quarter exists, e.g., `FY26-27 Q1` vs `FY25-26 Q1` and `FY25-26 Q4` vs `FY24-25 Q4`; `None` for `FY25-26 Q1–Q3`).
  - Surfaces both **Case** and **Each** fill rates side-by-side (reconciling Divya vs. Rakesh) and `regional_manager` when a region is selected.

### B. FastAPI API (`src/api/`)
- `src/api/schemas.py`: Pydantic response models mirroring the service DTOs (`Optional` YoY fields).
- `src/api/deps.py`: Dependency injection wiring `Settings` -> `DatabaseManager(read_only=True)` -> `BaseRepository` -> Services.
- `src/api/routers.py`:
  - `GET /api/v1/health`
  - `GET /api/v1/filters` (available FY quarters from `dim_calendar`, regions with `regional_manager`, UOMs)
  - `GET /api/v1/overview` (validated `otif_grace_minutes` `0..1440`, `fy_quarter` `Q1..Q4`, `404`/`422` on unknown `region_id` or missing FY+quarter)
  - `GET /api/v1/service/worst` (`limit`, `min_orders`)
  - `GET /api/v1/cold-chain`
  - `GET /api/v1/leakage`
  - `GET /api/v1/dq-audit`
- `src/api/app.py`: FastAPI app factory mounting `/api/v1/*` and serving `src/web/` at `/`.

### C. Core Control Tower UI (`src/web/`)
- `src/web/index.html`, `src/web/styles.css`, `src/web/app.js`:
  - Zero-build vanilla HTML/CSS/JS served by FastAPI (`uvicorn src.api.app:app --port 8000`).
  - Global **FY Quarter**, **Region** (displaying `regional_manager` when filtered), **Cases / Eaches** toggle, and **OTIF Grace (0m / 30m)**.
  - Front-page Q1 FY26–27 KPI cards with YoY vs Q1 FY25–26 (showing `N/A` when no prior-year data) + immediate **Worst Performers** table.
  - Tabbed views for *Service*, *Cold Chain*, *Money & Leakage*, and *Data Quality Audit* (Phase 3/4 *Price Position* & *Ask-Anything* cleanly omitted until Phases 3–4).

### D. Tests (`tests/test_phase2_services_api.py`)
- **Service-level unit tests**: `FilterContext`, `otif_grace_minutes` sensitivity, latest-snapshot inventory check (no 13x double-counting), and dispatch-value exclusion of `CANCELLED` lines.
- **FastAPI `TestClient` integration tests**: all 7 `/api/v1/*` endpoints, `CASE` vs `EACH` UOM switching, `region_id` filtering, Q1 YoY presence vs `None` for `FY25-26 Q1`, and `422`/`404` on invalid filters.

## 4. Exit Criteria
- `uvicorn src.api.app:app --port 8000` starts cleanly and serves both `/` and `/api/v1/*`.
- `pytest tests/test_phase1_analytics.py tests/test_phase2_services_api.py` passes 100%.
