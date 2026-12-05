# 04 — Ask-Anything Q&A & Control Tower UI Specification

> **Source of Truth** for `src/qa/` (Ask-Anything NL-to-SQL engine) and `src/web/` (zero-build Control Tower UI).

## 1. Ask-Anything Q&A Engine (`src/qa/`)

### Execution Flow ([src/qa/engine.py](../src/qa/engine.py))
`AskAnythingService.ask(question, ctx)` accepts a plain-English question and `FilterContext` and returns an `AskResult` (`question`, `answer_text`, `columns`, `rows`, `sql_used`, `mode`, `caveats`, `trace_id`, `latency_ms`):

1. **Optional LLM-first NL-to-SQL (`mode="llm"`)** ([src/qa/llm_translator.py](../src/qa/llm_translator.py), [src/qa/schema_context.py](../src/qa/schema_context.py)):
   - Activated when any of `OPENAI_API_KEY` (optional `OPENAI_MODEL`, default `gpt-4o-mini`), `ANTHROPIC_API_KEY` (optional `ANTHROPIC_MODEL`, default `claude-3-5-haiku-latest`), or `OLLAMA_MODEL` (optional `OLLAMA_BASE_URL`) is set (auto-loaded from `.env`).
   - `SchemaContextBuilder.build(db)` introspects live SQLite tables/columns (`sqlite_master`, `PRAGMA table_info`), exact dimension/enum values (`dim_regions` codes/names such as `EST`/`East`, `dim_warehouses`, `dim_calendar` quarter completeness, date bounds, and status/reason/category/channel/city enums), and CTE pre-aggregation rules (preventing many-to-many fact joins), cached by `(db_path, mtime)`.
   - `OptionalLLMTranslator.translate()` generates a candidate SQLite `SELECT`/`WITH` query; `SQLSafetyValidator` validates and executes it on a read-only connection. On `SQLSafetyError` or `sqlite3.Error`, `AskAnythingService` performs **1 error-feedback retry** (`translate_with_error_feedback()`) before falling back to `IntentRouter`.
   - `OptionalLLMTranslator.summarize()` produces a grounded 1–3 sentence summary from the returned rows.
2. **Deterministic Intent Router (`mode="intent"`)** ([src/qa/intent_router.py](../src/qa/intent_router.py)):
   - Offline-safe, zero-API-key, region-aware parameterized SQL templates covering operational questions (lowest fill-rate outlets, OTIF by region, returns by category/reason, chilled excursions per 100 deliveries, routes `>2h` late `>10%`, top-20 SKU MRP vs. competitor price, freight cost per delivered case by warehouse, discontinued SKU orders, diagnostic fill-rate drop, case vs. each fill rate, near-expiry stock).
3. **Graceful Fallback (`mode="fallback"`)**:
   - Returns guidance on supported offline topics and how to enable an LLM provider.
4. **Structured Tracing** ([src/qa/tracing.py](../src/qa/tracing.py)):
   - `QATraceLogger` appends per-request `QATraceRecord` JSONL lines (`trace_id`, timings, `row_count`, `validator_passed`, `fallback_reason`, `sql_used`) to `data/qa_traces.jsonl`.
5. **Live NL-to-SQL Evals** ([src/qa/evals.py](../src/qa/evals.py), [tests/test_nl2sql_evals.py](../tests/test_nl2sql_evals.py)):
   - `NL2SQLEvaluator` benchmarks the 8 operational questions + East freight check (`DEFAULT_EVAL_CASES`) against ground-truth row counts, tokens, and numeric tolerances (`python -m src.qa.evals` or `pytest -m eval`; excluded from default offline `pytest` via `pyproject.toml`).

### SQL Safety Guardrails ([src/qa/guardrails.py](../src/qa/guardrails.py))
`SQLSafetyValidator(max_rows=200, timeout_seconds=5.0)`:
- Strips SQL comments and masks string literals before inspection.
- Rejects empty queries, multiple statements (`;`), non-`SELECT`/`WITH` statements, DDL/DML/transaction/pragma keywords (`INSERT`, `UPDATE`, `DELETE`, `DROP`, `ALTER`, `CREATE`, `ATTACH`, `DETACH`, `PRAGMA`, `VACUUM`, `REINDEX`, `REPLACE`, `SAVEPOINT`, `RELEASE`, `BEGIN`, `COMMIT`, `ROLLBACK`), and dangerous SQLite functions (`load_extension`, `fts3_tokenizer`, `edit`, `randomblob`, `zeroblob`).
- Enforces `LIMIT <= 200` (appending `LIMIT 200` if missing or capping larger limits).
- Executes strictly against a read-only `DatabaseManager(..., read_only=True)` connection with a SQLite `set_progress_handler` deadline (`5.0s` default).

## 2. Control Tower UI (`src/web/`)

Zero-build frontend ([index.html](../src/web/index.html), [app.js](../src/web/app.js), [styles.css](../src/web/styles.css)) served directly by FastAPI at `http://localhost:8000`:

- **Top Bar**: Brand header, dark/light theme toggle (`kp_theme` in `localStorage`), and live `/api/v1/health` status pill.
- **Global Filter Bar**:
  - **FY Quarter** selector (defaults to `FY26-27 Q1`)
  - **Region** selector (`All Regions (National)` or specific region, surfacing a **Regional Manager** badge)
  - **Unit of Measure** segmented toggle (`CASE` | `EACH`)
  - **OTIF Grace** segmented toggle (`0m` | `30m`)
- **Ask-Anything Panel**: Natural-language input (`maxlength=500`), sample question chips, shimmer skeleton loaders during async fetches, grounded answer card with expandable `SQL & Trace` (`mode`, `trace_id`, `latency_ms`) & caveats, result table, and a **`Filters changed · Re-run`** action when top filters change (keeping global filters and Q&A independent unless explicitly re-run).
- **6 Navigation Tabs**:
  1. `Overview` (KPI cards with YoY deltas + Worst Performers tables)
  2. `Service` (Fill rate, Case vs. Each reconciliation, OTIF, worst warehouses/routes/outlets)
  3. `Cold Chain` (Excursion rate, non-reefer chilled exposure, near-expiry stock, `RT06` returns, monthly trend)
  4. `Money & Leakage` (Dispatch value, realized/pending returns by category & reason, warehouse & carrier freight)
  5. `Price Position` (Competitor MRP gap by city & category, top SKUs)
  6. `Data Quality Audit` (`dq_summary` anomaly log)
