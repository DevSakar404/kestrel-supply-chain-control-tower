# Application Source (`src/`)

Modular Python + zero-build web application for the **Kestrel Provisions Supply Chain Control Tower**.

## Package Map & Source of Truth

| Package | Responsibility | Key Files / Symbols | Source of Truth |
|---|---|---|---|
| `src/core/` | Config, SQLite connection manager, shared FY/city/UOM helpers | [config.py](core/config.py) (`Settings`), [db.py](core/db.py) (`DatabaseManager`), [domain.py](core/domain.py) | [00 — Architecture Overview](../specs/00_architecture_overview.md) |
| `src/etl/` | Analytical DB builder and external feed ingestors | [base.py](etl/base.py) (`BaseBuilder`, `BaseIngestor`), [analytics_builder.py](etl/analytics_builder.py) (`AnalyticsBuilder`), [freight_ingestor.py](etl/freight_ingestor.py) (`FreightIngestor`), [bazaarpulse_ingestor.py](etl/bazaarpulse_ingestor.py) (`BazaarPulseIngestor`) | [01 — Data Layer](../specs/01_data_layer_spec.md), [03 — External Feeds](../specs/03_external_feeds_spec.md) |
| `src/services/` | Read-only analytical domain services | [base.py](services/base.py) (`BaseRepository`, `FilterContext`), [overview.py](services/overview.py), [service_kpi.py](services/service_kpi.py), [cold_chain.py](services/cold_chain.py), [leakage.py](services/leakage.py), [pricing.py](services/pricing.py), [dq_audit.py](services/dq_audit.py) | [02 — Service & API](../specs/02_service_api_spec.md) |
| `src/api/` | FastAPI app factory, DI providers, Pydantic schemas, `/api/v1/*` routers | [app.py](api/app.py) (`create_app`), [deps.py](api/deps.py), [schemas.py](api/schemas.py), [routers.py](api/routers.py) | [02 — Service & API](../specs/02_service_api_spec.md) |
| `src/qa/` | Ask-Anything Q&A engine (LLM-first NL2SQL + live schema/lookup context + deterministic templates + SQL guardrails + tracing + evals) | [engine.py](qa/engine.py) (`AskAnythingService`), [schema_context.py](qa/schema_context.py) (`SchemaContextBuilder`), [guardrails.py](qa/guardrails.py) (`SQLSafetyValidator`), [intent_router.py](qa/intent_router.py) (`IntentRouter`), [llm_translator.py](qa/llm_translator.py) (`OptionalLLMTranslator`), [tracing.py](qa/tracing.py) (`QATraceLogger`), [evals.py](qa/evals.py) (`NL2SQLEvaluator`) | [04 — Q&A & UI](../specs/04_qa_and_ui_spec.md) |
| `src/web/` | Zero-build executive Control Tower frontend | [index.html](web/index.html), [app.js](web/app.js), [styles.css](web/styles.css) | [04 — Q&A & UI](../specs/04_qa_and_ui_spec.md) |

## CLI Entrypoints

- Build analytical DB: `.venv/bin/python -m src.etl.analytics_builder`
- Ingest BazaarPulse: `.venv/bin/python -m src.etl.bazaarpulse_ingestor`
- Ingest Partner Freight API: `.venv/bin/python -m src.etl.freight_ingestor [--force]`
- Run API & UI server: `.venv/bin/uvicorn src.api.app:app --port 8000`
- Run live NL-to-SQL evals (requires API key in `.env`): `.venv/bin/python -m src.qa.evals`
