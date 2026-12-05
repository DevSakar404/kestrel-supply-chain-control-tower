# Technical Specifications (`specs/`)

Living **Single Source of Truth (SSOT)** specifications for every implemented layer of the **Kestrel Provisions Supply Chain Control Tower**.

## Specification Index

| Spec | Authoritative For | Code Modules |
|---|---|---|
| [00_architecture_overview.md](00_architecture_overview.md) | Layered architecture, cold-start lifecycle (`run.sh` & FastAPI `lifespan`), and `src/core/` contracts (`Settings`, `DatabaseManager`, `domain.py`) | [src/core/](../src/core/), [run.sh](../run.sh), [src/api/app.py](../src/api/app.py) |
| [01_data_layer_spec.md](01_data_layer_spec.md) | `BaseBuilder`, `AnalyticsBuilder`, `data/analytics.db` dimensions/facts/indexes, atomic rebuild + `ext_*` preservation, and `dq_summary` | [src/etl/base.py](../src/etl/base.py), [src/etl/analytics_builder.py](../src/etl/analytics_builder.py) |
| [02_service_api_spec.md](02_service_api_spec.md) | `BaseRepository`, `FilterContext`, all 6 domain services, Pydantic schemas, and `/api/v1/*` endpoints | [src/services/](../src/services/), [src/api/](../src/api/) |
| [03_external_feeds_spec.md](03_external_feeds_spec.md) | `BaseIngestor`, `FreightIngestor`, `BazaarPulseIngestor`, `ext_*` schemas, retry/checkpointing, and SKU matching | [src/etl/freight_ingestor.py](../src/etl/freight_ingestor.py), [src/etl/bazaarpulse_ingestor.py](../src/etl/bazaarpulse_ingestor.py) |
| [04_qa_and_ui_spec.md](04_qa_and_ui_spec.md) | Ask-Anything Q&A (`AskAnythingService`, `OptionalLLMTranslator`, `SQLSafetyValidator`, `IntentRouter`) and zero-build Control Tower UI | [src/qa/](../src/qa/), [src/web/](../src/web/) |

## Conventions

- Each feature has **one** SSOT spec above; `README.md` and `src/README.md` link here rather than duplicating rules or schemas.
- Historical phase plans live in [plans/](../plans/README.md); original assignment inputs live in [docs/](../docs/README_START_HERE.md).
