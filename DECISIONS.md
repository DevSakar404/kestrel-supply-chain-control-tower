# DECISIONS.md — Kestrel Provisions Supply Chain Control Tower

> One-page architecture, data-judgement, and trade-off log.

## 1. What We Built

A zero-build, single-command **Supply Chain Control Tower** (`./run.sh` or `uvicorn src.api.app:app --port 8000`) backed by an idempotent analytical SQLite layer (`data/analytics.db`) auto-built on cold start from `data/kestrel_ops.db` (opened strictly read-only):

- **Front-Page Q1 & Case/Each Reconciliation**: Defaults to **Q1 FY26–27 (Apr–Jun 2026)** with **YoY vs. Q1 FY25–26** (`N/A` where prior-year data is absent), a **Region** filter (surfacing `regional_manager`), a **Cases / Eaches** toggle + side-by-side reconciliation, and immediate **Worst Performers** tables.
- **Service & OTIF**: Operational Fill Rate excludes `CANCELLED`, `OPEN`, and post-closure orders (cancellation rate reported separately). OTIF requires `delivery_status = 'DELIVERED'` and `delay_minutes <= grace` (`0m` default, `30m` toggle); `NULL` delays never count as OTIF.
- **Cold Chain**: Chilled deliveries are defined by **orders containing `products.is_chilled = 1` SKUs** (not `routes.is_reefer = 1`, since `77%` of excursions occur on non-reefer routes). Near-expiry inventory filters strictly to `MAX(snapshot_date)` per period/region to avoid 13x weekly snapshot double-counting.
- **Money & Returns Leakage**: True dispatch value is computed from `delivered_qty * net_unit_price` on delivered/partial lines—not `line_value_inr` (which includes `₹1.14B` of `CANCELLED` orders). Realized leakage filters to `status = 'APPROVED'` (`PENDING`/`REJECTED` separated); negative `return_qty` (`900` rows) is `ABS()`-normalized.
- **Data Quality Audit**: `dq_summary` surfaces anomalies (`TST%` outlets, soft deletes, post-closure orders, post-discontinuation orders, non-reefer chilled excursions, negative/rejected returns). Empty/partial `FY26-27 Q2` (0 order lines) is excluded from filter dropdowns.
- **External Feeds**:
  - **Partner Freight API**: `warehouse_code` and `route_code` are independently randomized (`87.6%` warehouse mismatch), so `dim_warehouses.region_id` is authoritative and freight/case is computed at `(warehouse, FY quarter)` grain (`total_cost_inr = base_amount * (1 + fuel_surcharge_pct/100) + detention_charge` in INR, `PAID` vs `DISPUTED`/`PENDING` separated). `133` invoices with `service_date` in `2024-12-29..31` map cleanly via `compute_fy_label_and_quarter()`.
  - **BazaarPulse**: Respects `robots.txt` (`/internal/`, `/admin/`), handles all 4 city price markups (including Bengaluru `data-price-paise / 100`), normalizes `Delhi NCR → Delhi`, and matches SKUs via promo-stripping + abbreviation expansion + pack-size normalization (`587/587` reachable listings matched).
- **Ask-Anything Q&A (`POST /api/v1/ask`)**: **LLM-first NL-to-SQL** (`OPENAI_API_KEY` / `ANTHROPIC_API_KEY` / local `OLLAMA_MODEL` via `httpx`, loaded from `.env`) injected with live SQLite schema, exact dimension/enum lookups (`SchemaContextBuilder`, e.g., `EST`/`East`), CTE pre-aggregation rules, 1-pass SQL error-feedback retry, and plain-English summarization—falling back to region-aware deterministic `IntentRouter` templates when offline or invalid. Every query passes `SQLSafetyValidator` (single `SELECT`/`WITH`, comment/literal sanitization, DDL/DML/`PRAGMA`/`randomblob` blocked, `LIMIT <= 200`, read-only SQLite, progress-handler timeout) and logs local JSONL traces (`data/qa_traces.jsonl`). Global filters stay decoupled from Q&A with an explicit `Filters changed · Re-run` button; verified by `60` offline tests and `8/9` live NL-to-SQL evals (`src/qa/evals.py`).

## 2. Key Data vs. Docs Discrepancies & Assumptions

- **`KP-2301` (Header vs. Line Mismatch)**: Docs claim one source system mismatches; verified **0** mismatches across all `83,671` orders.
- **`KP-2211` (Duplicate Outlets)**: `70` shared `outlet_name`s are common shop names; only `2` `gst_number` duplicates exist (both in `TST%` / `is_deleted=1`). We do not merge outlets on name alone.
- **`CLOSED` Outlets**: `6,308` orders exist on `CLOSED` outlets (`3,815` pre-`closed_date`, `2,493` post-`closed_date`). We retain pre-closure history and exclude post-closure orders from operational fill rate.

## 3. What We Deliberately Did Not Build

- **Public API enrichment (Open-Meteo / Nager.Date)**: Deferred so cold-start stays 100% offline-safe and deterministic.
- **Per-order freight allocation**: Avoided arbitrary freight-to-order split rules where invoices map to `(warehouse, route, date)`.
- **User auth / multi-tenant RBAC**: Out of scope for single-machine control tower; regional managers use the Region filter.

## 4. What Breaks First at 100x Scale, What We'd Do Differently, & Next 2 Weeks

- **Breaks first at 100x scale**: SQLite scans on `order_lines` (~50M rows) and synchronous Partner API cursor walks (~4M invoices). Fix: DuckDB/Postgres with partitioned tables and incremental watermarked ingestion.
- **What we'd do differently**: Back NL-to-SQL with a declarative semantic/metric layer (so KPI definitions live once rather than across Python services and prompt rules) and add LangSmith/OTel export only when team-wide trace sharing is needed.
- **Next 2 weeks**: Add automated SKU-match review UI, schedule incremental ETL for Freight/BazaarPulse, and add Open-Meteo weather/holiday correlation for excursion & delay diagnostics.
