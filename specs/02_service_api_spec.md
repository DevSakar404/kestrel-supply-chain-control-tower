# 02 — Domain Services & API Layer Specification

> **Source of Truth** for `src/services/` (business logic & repository) and `src/api/` (FastAPI app, dependency injection, schemas, and `/api/v1/*` endpoints).

## 1. OOP & Dependency Injection Structure

### Repository & Base Service ([src/services/base.py](../src/services/base.py))
- **`BaseRepository`**: Wraps a read-only `DatabaseManager`, exposes `fetch_all()`, `fetch_one()`, `table_exists()`, and `validate_filter(ctx)`, and enforces parameterized SQL (`?` placeholders).
- **`FilterContext`** (frozen dataclass): Shared query contract across all analytical services:
  - `fy_label: str = "FY26-27"`
  - `fy_quarter: str = "Q1"` (`"Q1"`–`"Q4"`)
  - `region_id: int | None = None`
  - `uom: Literal["CASE", "EACH"] = "CASE"`
  - `otif_grace_minutes: int = 0` (`0..1440`)
- **`BaseAnalyticsService(ABC)`**: Receives `BaseRepository` via constructor injection and provides shared `_region_clause()` and `_safe_pct()` helpers.

### Domain Services (`src/services/`)
| Service | Module | Responsibilities |
|---|---|---|
| `OverviewService` | [overview.py](../src/services/overview.py) | Composes `ServiceKPIService`, `ColdChainService`, and `LeakageService` for the executive front-page summary with YoY deltas vs. prior FY (when prior-year data exists) and top worst performers. |
| `ServiceKPIService` | [service_kpi.py](../src/services/service_kpi.py) | Operational fill rate (`include_in_fill_rate = 1`), case vs. each fill-rate reconciliation, cancellation rate, OTIF (`delivery_status = 'DELIVERED'` and `delay_minutes <= otif_grace_minutes`), `>2h` late rate, and worst-performing warehouses, routes, and outlets. |
| `ColdChainService` | [cold_chain.py](../src/services/cold_chain.py) | Chilled deliveries (`is_chilled_delivery = 1`), excursion rate per 100 chilled deliveries, non-reefer chilled exposure, near-expiry inventory (strictly filtered to `MAX(snapshot_date)` to avoid weekly double-counting), `RT06` returns, and monthly excursion trend. |
| `LeakageService` | [leakage.py](../src/services/leakage.py) | True dispatch value (`delivered_qty * unit_price_inr * (1 - line_discount_pct / 100)` on delivered/partial lines), realized (`APPROVED`) vs. `PENDING`/`REJECTED` returns by category and reason code, and freight cost per delivered case by warehouse and carrier (when `ext_freight_invoices` is present). |
| `PricePositionService` | [pricing.py](../src/services/pricing.py) | Kestrel MRP vs. BazaarPulse competitor shelf prices by city & category and top-20 SKU comparison (joins `ext_bazaarpulse_prices` + `ext_sku_price_matches` at `match_score >= min_match_score`, default `0.75`). |
| `DataQualityService` | [dq_audit.py](../src/services/dq_audit.py) | Exposes `dq_summary` anomaly rows for operational transparency. |

## 2. FastAPI Application & Error Handling ([src/api/app.py](../src/api/app.py), [src/api/deps.py](../src/api/deps.py))

- `create_app(settings=None)` wires `get_settings`, `get_repository` (read-only `analytics.db`), and service factories via `FastAPI` `Depends()`.
- **Exception handlers**:
  - `LookupError` -> HTTP `404` (`{"detail": ...}`)
  - `ValueError` -> HTTP `422` (`{"detail": ...}`)
- **Response Schemas**: Strict Pydantic v2 models (`from_attributes=True`) in [src/api/schemas.py](../src/api/schemas.py).

## 3. HTTP Endpoints (`/api/v1/*`) ([src/api/routers.py](../src/api/routers.py))

Common `FilterContext` query parameters accepted by `/overview`, `/service/summary`, `/service/worst`, `/cold-chain`, and `/leakage`:
`fy_label` (default `"FY26-27"`), `fy_quarter` (`Q1`–`Q4`, default `"Q1"`), `region_id` (optional `>= 1`), `uom` (`CASE` | `EACH`, default `"CASE"`), `otif_grace_minutes` (`0..1440`, default `0`).

| Method & Path | Response Schema | Purpose & Additional Query Params |
|---|---|---|
| `GET /api/v1/health` | `HealthResponse` | Executes `SELECT 1` against `analytics.db` and returns status + DB path. |
| `GET /api/v1/filters` | `FiltersResponse` | Returns `dim_regions`, chronological `dim_calendar` quarters with order data (excludes empty quarters like `FY26-27 Q2`), and `uoms` (`["CASE", "EACH"]`). |
| `GET /api/v1/overview` | `OverviewResponse` | Executive summary KPIs, YoY deltas vs. prior FY, and worst warehouses/routes/outlets. |
| `GET /api/v1/service/summary` | `ServiceSummaryResponse` | Lightweight fill rate, cancellation rate, OTIF, and `>2h` late rate without YoY or worst-performer lists. |
| `GET /api/v1/service/worst` | `WorstPerformersResponse` | Worst-performing warehouses, routes, and outlets. Extra params: `limit` (`1..50`, default `10`), `min_orders` (`1..100`, default `5`). |
| `GET /api/v1/cold-chain` | `ColdChainResponse` | Excursion rate, non-reefer exposure, near-expiry stock, `RT06` returns, and monthly trend. |
| `GET /api/v1/leakage` | `LeakageResponse` | Dispatch value, realized/pending returns by category & reason, and warehouse/carrier freight metrics. |
| `GET /api/v1/pricing` | `PricingResponse` | Competitor MRP gap by city & category and top SKUs. Params: `city`, `category`, `min_match_score` (`0.0..1.0`, default `0.75`), `limit` (`1..100`, default `20`). |
| `GET /api/v1/dq-audit` | `DQAuditResponse` | All rows from `dq_summary`. |
| `POST /api/v1/ask` | `AskResponse` | Natural-language Q&A (`AskRequest` body). See [04 — Ask-Anything Q&A & Control Tower UI](04_qa_and_ui_spec.md). |
