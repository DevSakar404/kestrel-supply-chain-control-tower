# Kestrel Provisions — Supply Chain Control Tower

Operational analytics API, executive Control Tower UI, and plain-English **Ask-Anything** Q&A engine for **Kestrel Provisions Pvt Ltd** (INR ~900 Cr food & grocery distributor across 8 distribution centres, ~700 outlets, and 5 regions).

---

## Quick Start (Cold Start, Single Machine)

### Option A: One-Command Launcher (Recommended)

```bash
./run.sh
```

Then open **<http://localhost:8000>** in your browser.

`./run.sh` automatically:
1. Uses `.venv/bin/python` (or system `python3` if `fastapi`, `uvicorn`, `httpx`, `bs4` are available; otherwise creates `.venv` and installs [requirements.txt](requirements.txt)).
2. Builds `data/analytics.db` from `data/kestrel_ops.db` via `python -m src.etl.analytics_builder` if `data/analytics.db` is missing.
3. Starts the Control Tower API & UI on `http://localhost:8000`.

### Option B: Manual Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn src.api.app:app --port 8000
```

On startup, `src.api.app` automatically builds `data/analytics.db` if it is missing and `data/kestrel_ops.db` is present. You can also rebuild it explicitly at any time (existing `ext_*` tables are preserved):

```bash
.venv/bin/python -m src.etl.analytics_builder
```

---

## Sample Data & Custom Data Setup

On a fresh clone without `data/kestrel_ops.db`, the project automatically falls back to the lightweight sample database at [data/sample/kestrel_ops_sample.db](data/sample/kestrel_ops_sample.db) (`~772 KB`, exact 13-table operational schema) so `./run.sh` and `./run.sh --ingest` work end-to-end out of the box with zero external API keys:

- **Default resolution order** (`src/core/config.py`):
  1. `KESTREL_SOURCE_DB_PATH` (if set in environment or `.env`)
  2. `data/kestrel_ops.db` (if supplied)
  3. `data/sample/kestrel_ops_sample.db` (included lightweight sample dataset)
- **Using your own / full dataset**: Drop `kestrel_ops.db` into `data/kestrel_ops.db` (or set `KESTREL_SOURCE_DB_PATH=/path/to/your.db` in `.env`), remove any existing `data/analytics.db`, and run `./run.sh --ingest`.
- **Environment setup (`.env`)**: Copy [.env.example](.env.example) to `.env` if you want to configure an optional LLM provider (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, or `OLLAMA_MODEL`) or `KESTREL_SOURCE_DB_PATH`. Leave all LLM keys blank to run 100% offline.

---

## Optional: External Feed Ingestion (BazaarPulse & Partner Freight API)

The Control Tower works out of the box from `data/kestrel_ops.db`. To also populate competitor pricing (`BazaarPulse`) and carrier freight invoices (`Partner Freight API`):

### One-Command Ingestion + Launch

```bash
./run.sh --ingest
```

This temporarily starts `bazaarpulse_site` (`:8080`) and `partner_api/server.py` (`:8088`), runs both ingestors, shuts down the mock servers, and launches the Control Tower on `:8000`.

### Manual Ingestion (in separate terminals)

```bash
# Terminal 1: Serve BazaarPulse static competitor price site (:8080)
.venv/bin/python -m http.server 8080 --directory bazaarpulse_site

# Terminal 2: Run Partner Logistics API (:8088)
.venv/bin/python partner_api/server.py

# Terminal 3: Run ingestors (cached once populated; FreightIngestor supports --force)
.venv/bin/python -m src.etl.bazaarpulse_ingestor
.venv/bin/python -m src.etl.freight_ingestor --force
```

---

## Optional: LLM-Assisted Q&A (`Ask-Anything`)

The **Ask-Anything** bar (`POST /api/v1/ask`) works **100% offline with zero API keys** using a deterministic NL-to-SQL `IntentRouter` with strict read-only SQL guardrails.

To enable optional LLM-first NL-to-SQL translation (with live SQLite schema/lookup injection via `SchemaContextBuilder`, 1-pass SQL error-feedback retry, local JSONL tracing in `data/qa_traces.jsonl`, and automatic fallback to `IntentRouter`), add a key to `.env` (see `.env.example`) or export one of the following before starting the server:

```bash
export OPENAI_API_KEY="sk-..."        # optional: OPENAI_MODEL (default gpt-4o-mini)
export ANTHROPIC_API_KEY="sk-ant-..." # optional: ANTHROPIC_MODEL
export OLLAMA_MODEL="llama3.1"        # optional: OLLAMA_BASE_URL
./run.sh
```

---

## Verification (`pytest` & Live Evals)

```bash
.venv/bin/pytest -q              # Offline unit & integration suite (60 tests)
.venv/bin/pytest -m eval         # Opt-in live LLM NL-to-SQL evals (requires .env API key)
.venv/bin/python -m src.qa.evals # Scorecard CLI for live NL-to-SQL evals
```

---

## Documentation & Feature Source-of-Truth Map

Every feature has **one** authoritative specification in [specs/](specs/README.md). Other docs link here rather than duplicating schemas or rules.

| Feature / Domain | Single Source of Truth (SSOT) | Implementation |
|---|---|---|
| Architecture, cold-start lifecycle, `Settings`, `DatabaseManager`, FY/city/UOM helpers | [specs/00_architecture_overview.md](specs/00_architecture_overview.md) | [src/core/](src/core/), [run.sh](run.sh), [src/api/app.py](src/api/app.py) |
| Analytical DB (`data/analytics.db`), `AnalyticsBuilder`, `dim_*` / `fact_*`, `dq_summary` | [specs/01_data_layer_spec.md](specs/01_data_layer_spec.md) | [src/etl/base.py](src/etl/base.py), [src/etl/analytics_builder.py](src/etl/analytics_builder.py) |
| Domain KPIs (Overview, Service/OTIF, Cold Chain, Leakage, Pricing, DQ Audit) & `/api/v1/*` | [specs/02_service_api_spec.md](specs/02_service_api_spec.md) | [src/services/](src/services/), [src/api/](src/api/) |
| External feeds (`FreightIngestor`, `BazaarPulseIngestor`, `ext_*` tables, SKU matching) | [specs/03_external_feeds_spec.md](specs/03_external_feeds_spec.md) | [src/etl/freight_ingestor.py](src/etl/freight_ingestor.py), [src/etl/bazaarpulse_ingestor.py](src/etl/bazaarpulse_ingestor.py) |
| Ask-Anything Q&A (`IntentRouter`, `OptionalLLMTranslator`, `SQLSafetyValidator`) & UI | [specs/04_qa_and_ui_spec.md](specs/04_qa_and_ui_spec.md) | [src/qa/](src/qa/), [src/web/](src/web/) |
| Architecture decisions, data-vs-docs discrepancies, trade-offs, & production risks | [DECISIONS.md](DECISIONS.md) | — |

### Directory `README.md` Mapping

| Directory | Purpose | Guide |
|---|---|---|
| `specs/` | Living technical specifications (SSOT per layer) | [specs/README.md](specs/README.md) |
| `src/` | Application packages, key classes, and CLI entrypoints | [src/README.md](src/README.md) |
| `tests/` | Automated phase test suites and test-to-spec mapping | [tests/README.md](tests/README.md) |
| `plans/` | Historical phase-by-phase implementation plans | [plans/README.md](plans/README.md) |
| `docs/` | Original assignment brief, data dictionary, and external source pack | [docs/README_START_HERE.md](docs/README_START_HERE.md) |

---

## Repository Layout

```text
.
├── run.sh                    # Single-command cold-start launcher (--ingest optional)
├── requirements.txt          # Python dependencies (FastAPI, Uvicorn, httpx, BeautifulSoup4, pytest)
├── README.md                 # Cold-start guide and documentation SSOT map
├── AGENT.md                  # AI coding agent guidelines and data gotchas
├── DECISIONS.md              # One-page architecture, data-judgement, and trade-off log
├── specs/                    # Living technical specifications (SSOT per feature/layer)
├── plans/                    # Historical phase implementation plans
├── src/                      # Application source code (core, etl, services, qa, api, web)
├── tests/                    # Automated unit & integration tests (Phases 1–4)
├── data/
│   ├── kestrel_ops.db        # Source operational SQLite database (read-only)
│   ├── analytics.db          # Derived analytical SQLite layer (auto-built on cold start)
│   └── csv/                  # CSV exports of source tables
├── bazaarpulse_site/         # Static competitor price tracker (scrape target)
├── partner_api/              # Mock carrier freight billing API (:8088)
└── docs/                     # Original assignment brief, data dictionary, and external sources
```

---

*All data is synthetic and generated for assessment purposes. Kestrel Provisions, BazaarPulse, and all named individuals are fictional.*
