# AGENT.md

Guidance for AI coding agents working in the **Kestrel Provisions: Supply Chain Control Tower** repository.

## Project Overview

This repository is a Forward Deployed Engineer (FDE) take-home assignment to build a **Supply Chain Control Tower** for **Kestrel Provisions Pvt Ltd** (a fictional Indian food & grocery distributor moving ambient, chilled, and frozen goods across 8 distribution centres and ~700 retail outlets).

Read [docs/01_Assignment_Brief.md](docs/01_Assignment_Brief.md) before designing or building anything.

## Repository Structure

```text
.
├── AGENT.md                  # Agent instructions, SDLC standards, and project context
├── DECISIONS.md              # Architecture & product trade-offs (1-page max)
├── README.md                 # Project overview, cold-start guide, and SSOT map
├── run.sh                    # Single-command launcher (--ingest optional)
├── requirements.txt          # Python dependencies
├── docs/                     # Reference assignment brief, data dictionary, external source docs
│   ├── 01_Assignment_Brief.docx
│   ├── 01_Assignment_Brief.md
│   ├── 02_Data_Dictionary.md
│   ├── 03_External_Sources.md
│   └── README_START_HERE.md
├── specs/                    # Living SSOT technical specifications (see specs/README.md)
│   ├── README.md
│   ├── 00_architecture_overview.md
│   ├── 01_data_layer_spec.md
│   ├── 02_service_api_spec.md
│   ├── 03_external_feeds_spec.md
│   └── 04_qa_and_ui_spec.md
├── plans/                    # Historical phase-by-phase implementation plans (see plans/README.md)
│   ├── README.md
│   ├── phase1_data_layer_plan.md
│   ├── phase2_services_ui_plan.md
│   ├── phase3_external_feeds_plan.md
│   └── phase4_qa_and_polish_plan.md
├── src/                      # Modular application source code (see src/README.md)
│   ├── README.md
│   ├── core/                 # Config, DB connection manager, shared domain models & helpers
│   ├── etl/                  # OOP ingestors & analytical DB builder
│   ├── services/             # Domain services & repositories (Overview, Service, Cold Chain, Leakage, Pricing, DQ)
│   ├── api/                  # FastAPI app, DI providers, routers, schemas
│   ├── qa/                   # Ask-Anything natural-language-to-SQL engine
│   └── web/                  # Zero-build Control Tower frontend assets
├── tests/                    # Unit and integration tests per phase (see tests/README.md)
│   ├── README.md
│   ├── test_phase1_analytics.py
│   ├── test_phase2_services_api.py
│   ├── test_phase3_external_feeds.py
│   └── test_phase4_qa.py
├── data/                     # Operational database (do not commit kestrel_ops.db or analytics.db)
│   ├── kestrel_ops.db        # Source SQLite 3 (read-only)
│   └── csv/                  # CSV exports
├── bazaarpulse_site/         # Static competitor price tracker (scrape target)
└── partner_api/              # Mock carrier freight billing API (FastAPI on port 8088)
    └── server.py
```

Treat `docs/`, `data/`, `bazaarpulse_site/`, and `partner_api/` as reference inputs/fixtures unless explicitly extending the project.

## Core Stakeholders & Requirements

From [docs/01_Assignment_Brief.md](docs/01_Assignment_Brief.md):

1. **Divya Raghavan (Head of Supply Chain Operations)**
   - **Service**: Fill rate and OTIF by region, warehouse, route, and outlet (measured in **cases**). Surface worst performers immediately.
   - **Cold chain**: Temperature excursions, near-expiry stock, and cold-chain returns (`RT06`).
   - **Money / Leakage**: Freight cost per delivered case, returns & credit notes as % of dispatch value, breakdown by category and carrier.
   - **Price position**: Kestrel MRP vs. competitor shelf prices by city and category.
   - **Ask-anything**: Natural-language Q&A returning grounded numbers (not just charts).
   - **Regional views**: Usable by regional managers.
   - **Zero-friction setup**: Must open and run cleanly from a documented command.

2. **Rakesh Menon (National Sales Manager)**
   - **Eaches vs. Cases**: Modern trade penalizes on **eaches** short, not cases short; reconcile or expose both clearly.
   - **Q1 on front page**: Kestrel's financial year runs **April–March** (so Q1 is Apr–Jun).

3. **Mandatory Submission Artifacts**
   - A working system runnable from a clean checkout via a documented command.
   - `README.md` (cold-start setup and run instructions).
   - `DECISIONS.md` (1 page maximum: what was built, what was deliberately omitted, assumptions on ambiguities, next 2 weeks roadmap, what breaks first in production).

## Critical Data & Source Gotchas

Always verify against the actual SQLite database (`data/kestrel_ops.db`) rather than assuming `docs/02_Data_Dictionary.md` is complete or accurate.

### Operational Database (`data/kestrel_ops.db`)
- **Soft deletes, closed & test outlets (`KP-2377`)**: 724 outlets total — 624 regular `ACTIVE` (`is_deleted=0`), 3 `ACTIVE` test outlets (`TST00001`–`TST00003`, 260 orders), 55 `CLOSED` (6,308 orders: 3,815 pre-`closed_date`, 2,493 post-`closed_date`), 42 `DELETED` (`is_deleted=1`, 4,812 orders). Always exclude `TST%` and `is_deleted=1`; include `CLOSED` outlets for historical orders `<= closed_date` and flag post-closure orders as anomalies.
- **Duplicate outlets (`KP-2211`)**: 70 shared `outlet_name`s (common shop names like `Anand Provision`), but only 2 duplicate `gst_number` pairs. Deduplicate/flag on `gst_number`, never on `outlet_name` alone.
- **Unnormalized text (`KP-2288`)**: `outlets.city` has split spellings (`Bengaluru` 28 vs `Bangalore` 16, `Delhi` 27 vs `New Delhi` 11).
- **Mixed UOMs (`KP-2340`)**: `order_lines.qty_uom` has 398,741 `CASE` and 112,775 `EACH` rows; `case_pack_at_order` has 0 nulls/zeros and 0 mismatches against `products.case_pack`.
- **Header vs. line mismatch (`KP-2301`)**: `docs/02_Data_Dictionary.md` claims a mismatch for one `source_system`, but verification across all 83,671 orders shows **0** mismatches (`ABS(order_value_gross_inr - SUM(line_value_inr)) > 1`).
- **Fill rate & OTIF**: `CANCELLED` (5,066 orders) have `0` delivered_qty; `OPEN` (1,716 orders) are in-flight — exclude both from operational fill rate (report cancellation rate separately). For OTIF, require `delivery_status = 'DELIVERED'` and `delay_minutes <= 0` (23,008 of 65,896 `DELIVERED` rows).
- **Cold chain**: 1,834 of 2,371 temperature excursions (77%) occur on `routes.is_reefer = 0` routes. Define chilled deliveries by **orders containing `products.is_chilled = 1` SKUs**, not `routes.is_reefer = 1`.
- **Returns (`KP-2402`)**: `return_qty` is negative on 900 of 14,000 rows, while `credit_note_value_inr` has 0 negative values. `status` is `6,935` `APPROVED`, `3,509` `PENDING`, `3,556` `REJECTED` — filter realized leakage to `status = 'APPROVED'`. `approval_date` is never populated.
- **Price SCD**: `products.mrp_inr` and `list_price_inr` reflect current prices only; historical prices live in `product_price_history`. There are 341 SKUs (317 `ACTIVE`, 24 `DISCONTINUED`; 14,370 order lines were placed after `discontinued_date`).
- **Timestamps**: `orders.created_at` varies by `source_system` (`ERP_WEB` `DD/MM/YYYY HH:MM`, `PARTNER_API` ISO UTC, `SFA_MOBILE` `YYYY-MM-DD HH:MM:SS`). `deliveries.actual_arrival` varies by `telematics_vendor`, though `delay_minutes` is 100% populated (0 nulls across 76,889 rows).
- **Driver fuel cost**: `deliveries.fuel_cost_inr` is driver-entered and is **not** actual carrier-billed freight.
- **Freight API join grain**: `partner_api` `/v1/freight_invoices` (`PAID` 3/5, `DISPUTED` 1/5, `PENDING` 1/5; `amount` and `detention_charge` in paise) joins to `warehouses` (`warehouse_code` `WH01`–`WH08`) and `routes` (`route_code` `RT0001`–`RT0140`) + `service_date` — it has **no `order_id` or `delivery_id`**.
- **BazaarPulse**: `bazaarpulse_site/product/` has 1,134 HTML files (vs 1,137 in docs), `delhi` has 15 city pages vs 17 for other cities, and `robots.txt` disallows `/internal/` and `/admin/`.

### BazaarPulse (`bazaarpulse_site/`)
- Served locally via `python3 -m http.server 8080` from `bazaarpulse_site/`.
- Read `bazaarpulse_site/methodology.html` and `bazaarpulse_site/robots.txt` before scraping.
- Markup and pagination differ between cities (e.g., `/city/{slug}/page/{n}.html` vs `/city/{slug}/index.html`), some pages are unreachable, and titles have no direct Kestrel SKU key.

### Partner Logistics API (`partner_api/server.py`)
- Runs on `http://localhost:8088` (`pip install fastapi uvicorn && python3 partner_api/server.py`).
- Auth header required on `/v1/*`: `X-API-Key: kp_live_7f3a9c21`.
- Expect ~1 in 9 requests to return `429` (with `Retry-After`) and ~1 in 25 to return `503`. First page of cursor walk is intentionally slow.
- `amount` is in **paise** (divide by 100 for INR).
- Timestamps are **UTC** (convert to `Asia/Kolkata` when joining with `data/kestrel_ops.db`).

## SDLC & Engineering Standards

All code written in `src/` and `tests/` must follow these engineering practices:

- **Spec-Driven Development**: Before implementing or modifying any layer, read and update its specification in `specs/` and the active phase plan in `plans/`.
- **Object-Oriented Design (OOP)**:
  - Model core abstractions with explicit interfaces (`abc.ABC` / `typing.Protocol`), e.g. `BaseIngestor`, `BaseRepository`, `BaseAnalyticsService`.
  - Encapsulate configuration (`Settings` dataclass), database connections (`DatabaseManager` context manager), and domain DTOs (`dataclass` / Pydantic models) rather than passing raw dicts or global connections.
  - Favor composition and dependency injection (pass repositories/DB managers into services and API routers).
- **DRY & Single Responsibility (SRP)**:
  - Never duplicate SQL filters, UOM conversions, FY quarter calculations, or city normalization across modules — centralize them in `src/core/` and the analytical layer.
  - Keep modules, classes, and methods focused on one responsibility with shallow nesting and early returns.
- **Test-Driven Development (TDD — Red → Green → Refactor)**:
  - Write failing tests (`tests/`) **before** writing implementation code (`src/`) for every new module or phase.
  - Run `pytest` to confirm the **Red** state, implement the minimal modular code to reach **Green**, then refactor cleanly.
- **Verification & Commit Discipline**:
  - Every layer must have automated tests in `tests/` that run and pass before advancing to the next phase.
  - Commit cleanly per phase/milestone; never commit `data/kestrel_ops.db` or `data/analytics.db`.
- **Mandatory Plan & Implementation Review Gate**:
  - For every phase, invoke a fresh read-only `research` subagent (high-effort review) to audit **both** the phase plan (`plans/`) against `specs/` + `docs/01_Assignment_Brief.md` and the implemented code (`src/`, `tests/`) for data correctness, join grain, edge cases, OOP/DRY/SRP adherence, and test coverage.
  - Fix all Critical and Major findings and re-run `pytest` before advancing to the next phase.
- **Parallel Subagent Execution**:
  - Spawn independent subagents in parallel whenever work can be split cleanly across non-overlapping modules (e.g., Data/ETL, Domain Services, API/UI, Tests) or for parallel independent reviews, specifying exact file ownership and interface contracts in each prompt.
- **Continuous Decisions Log (`DECISIONS.md`)**:
  - Record and maintain all architectural, data-cleaning, and scope decisions in `DECISIONS.md` (kept concise, ≤ 1 page) as each phase is planned and verified.

## Agent Working Conventions

- **Verify before assuming**: Run `sqlite3 data/kestrel_ops.db` queries to inspect actual schemas, distinct values, and anomalies before writing business logic.
- **Do not commit the database**: Keep `data/kestrel_ops.db` untracked in git; reference its path via configuration or environment variables.
- **Keep docs synchronized**: Update `README.md` with exact run commands and `DECISIONS.md` with architectural trade-offs as you build.
