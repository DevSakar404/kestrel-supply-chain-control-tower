# 00 — System Architecture Overview

> **Source of Truth** for system layering, cold-start lifecycle, and cross-cutting `src/core/` contracts.

## 1. Purpose

Define the modular, layered architecture for the **Kestrel Provisions Supply Chain Control Tower** so each layer can be understood, tested, and evolved independently.

## 2. Layered Architecture

```text
+-------------------------------------------------------------------+
|  Presentation Layer (src/web/)                                    |
|  Zero-build HTML/CSS/JS UI served by FastAPI on :8000             |
+-------------------------------------------------------------------+
                                  | HTTP / JSON (/api/v1/*)
+-------------------------------------------------------------------+
|  API & Q&A Layer (src/api/, src/qa/)                              |
|  FastAPI App, DI Providers, Pydantic Schemas, Ask-Anything Engine |
+-------------------------------------------------------------------+
                                  | Service Calls (FilterContext)
+-------------------------------------------------------------------+
|  Domain Service Layer (src/services/)                             |
|  Overview, ServiceKPI, ColdChain, Leakage, PricePosition, DQAudit |
+-------------------------------------------------------------------+
                                  | Parameterized Read-Only SQL
+-------------------------------------------------------------------+
|  Data & ETL Layer (src/core/, src/etl/, data/analytics.db)        |
|  Cleaned Dim/Fact Tables, Freight API Ingestor, BazaarPulse       |
+-------------------------------------------------------------------+
          ^                               ^                   ^
  kestrel_ops.db (RO)            Partner API (:8088)   BazaarPulse (:8080)
```

## 3. Cold-Start & Runtime Lifecycle

1. **Launcher ([run.sh](../run.sh))**:
   - Resolves `.venv/bin/python` (or system `python3` if `fastapi`, `uvicorn`, `httpx`, `bs4` are installed; otherwise creates `.venv` and installs [requirements.txt](../requirements.txt)).
   - Builds `data/analytics.db` via `python -m src.etl.analytics_builder` if missing.
   - With `--ingest`: temporarily starts `bazaarpulse_site` (`:8080`) and `partner_api/server.py` (`:8088`), waits for health checks, runs `BazaarPulseIngestor` and `FreightIngestor`, and shuts down the mock servers.
   - Starts `uvicorn src.api.app:app --host 0.0.0.0 --port 8000`.
2. **FastAPI Lifespan ([src/api/app.py](../src/api/app.py))**:
   - On startup, if `analytics_db_path` does not exist and `source_db_path` exists, `create_app()` automatically runs `AnalyticsBuilder(active_settings).run()`.
   - Mounts `/api/v1/*` routers and serves `src/web/` at `/` via `StaticFiles(..., html=True)`.

## 4. Cross-Cutting Contracts (`src/core/`)

### Configuration — `Settings` ([src/core/config.py](../src/core/config.py))
Frozen dataclass holding project paths, external feed endpoints, and operational thresholds:
- `source_db_path`: `data/kestrel_ops.db`
- `analytics_db_path`: `data/analytics.db`
- `fy_start_month`: `4` (April–March financial year)
- `otif_max_delay_minutes`: `0`
- `late_threshold_minutes`: `120`
- `partner_api_url`: `http://localhost:8088`
- `partner_api_key`: `kp_live_7f3a9c21`
- `bazaarpulse_url`: `http://localhost:8080`
- `http_timeout_s`: `15.0`
- `max_retries`: `6`
- `city_normalization_map`: copies `DEFAULT_CITY_MAP`

### Database Connections — `DatabaseManager` ([src/core/db.py](../src/core/db.py))
Context-managed SQLite connection factory (`with db.connection() as conn:`):
- `read_only=True`: connects via `file:<db_path>?mode=ro` URI mode (enforced for `kestrel_ops.db`, API service queries, and Ask-Anything SQL execution).
- `read_only=False`: creates parent dirs if needed, enables `PRAGMA journal_mode = WAL;`, and auto-commits on exit or rolls back on exception.
- Always sets `sqlite3.Row` row factory and `PRAGMA foreign_keys = ON;`.

### Domain Helpers ([src/core/domain.py](../src/core/domain.py))
- `compute_fy_label_and_quarter(date_str, fy_start_month=4)` -> `(fy_label, fy_quarter, year_month)` (e.g. `("FY26-27", "Q1", "2026-04")`).
- `normalize_city(city, mapping=None)` -> canonical city using `DEFAULT_CITY_MAP` (`Bangalore` -> `Bengaluru`, `New Delhi` -> `Delhi`, `Delhi NCR` -> `Delhi`).
- `convert_uom_to_cases_and_eaches(qty, qty_uom, case_pack)` -> `(cases, eaches)` supporting `CASE`/`CASES`/`CS` and `EACH`/`EACHES`/`EA`/`UNIT`/`UNITS`/`PCS`.

## 5. Related Specifications

- [01 — Data & ETL Layer](01_data_layer_spec.md)
- [02 — Domain Services & API Layer](02_service_api_spec.md)
- [03 — External Feeds Layer](03_external_feeds_spec.md)
- [04 — Ask-Anything Q&A & Control Tower UI](04_qa_and_ui_spec.md)
