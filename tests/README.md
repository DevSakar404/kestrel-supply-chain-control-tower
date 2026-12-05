# Test Suite (`tests/`)

Automated unit and integration tests organized by implementation phase.

## Test Map

| Test File | Scope | Linked Spec (SSOT) |
|---|---|---|
| [test_phase1_analytics.py](test_phase1_analytics.py) | `src/core/` helpers, `AnalyticsBuilder` ETL, `dim_*` / `fact_*` invariants, `dq_summary` | [01 — Data Layer](../specs/01_data_layer_spec.md) |
| [test_phase2_services_api.py](test_phase2_services_api.py) | `OverviewService`, `ServiceKPIService`, `ColdChainService`, `LeakageService`, `DataQualityService`, `/api/v1/*` HTTP endpoints | [02 — Service & API](../specs/02_service_api_spec.md) |
| [test_phase3_external_feeds.py](test_phase3_external_feeds.py) | `FreightIngestor` (retry/checkpoint/paise/IST), `BazaarPulseIngestor` (robots/markup/SKU match), `PricePositionService`, `/api/v1/pricing` | [03 — External Feeds](../specs/03_external_feeds_spec.md) |
| [test_phase4_qa.py](test_phase4_qa.py) | `SQLSafetyValidator` guardrails, `IntentRouter`, `OptionalLLMTranslator`, `SchemaContextBuilder`, `AskAnythingService`, `POST /api/v1/ask` | [04 — Q&A & UI](../specs/04_qa_and_ui_spec.md) |
| [test_nl2sql_evals.py](test_nl2sql_evals.py) | Opt-in live LLM NL-to-SQL accuracy evals (`@pytest.mark.eval`, requires `.env` API key) | [04 — Q&A & UI](../specs/04_qa_and_ui_spec.md) |

## Running Tests

```bash
.venv/bin/pytest -q          # Offline unit & integration suite (60 tests)
.venv/bin/pytest -m eval     # Live LLM NL-to-SQL accuracy evals (requires API key in .env)
```
