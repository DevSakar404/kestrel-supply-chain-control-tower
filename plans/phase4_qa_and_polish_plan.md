# Phase 4 Plan — Ask-Anything Q&A & Cold-Start Polish

**Spec references:** [specs/04_qa_and_ui_spec.md](../specs/04_qa_and_ui_spec.md), [docs/01_Assignment_Brief.md](../docs/01_Assignment_Brief.md)

## 1. Objective
Deliver the plain-English **Ask-Anything** Q&A engine (`POST /api/v1/ask` + top-bar UI) with strict read-only SQL guardrails, validate all 8 of Divya's illustrative questions against `data/analytics.db`, ensure zero-friction cold-start (`uvicorn` auto-builds `analytics.db` if missing), and finalize `README.md`, `DECISIONS.md`, and `run.sh`.

## 2. Deliverables

### A. Ask-Anything Q&A Engine (`src/qa/`)
- `src/qa/__init__.py`
- `src/qa/guardrails.py` (`SQLSafetyValidator`):
  - Strips `--` and `/*...*/` comments, strips a single trailing `;`, and masks `'...'` string literals before checking for `;` or forbidden keywords (`INSERT`, `UPDATE`, `DELETE`, `DROP`, `ALTER`, `CREATE`, `ATTACH`, `DETACH`, `PRAGMA`, `VACUUM`, `REINDEX`, `REPLACE`, `SAVEPOINT`, `RELEASE`, `BEGIN`, `COMMIT`, `ROLLBACK`) or dangerous SQLite functions (`load_extension`, `fts3_tokenizer`, `edit`).
  - Must start with `SELECT` or `WITH`.
  - Caps any existing `LIMIT <n>` to `<= 200` (or appends `LIMIT 200` if absent).
  - Executes on `DatabaseManager(settings.analytics_db_path, read_only=True)` with a SQLite `set_progress_handler` timeout guard.
- `src/qa/intent_router.py` (`IntentRouter`):
  - Accepts `(question: str, ctx: FilterContext | None = None)` and checks `table_exists(...)` for `ext_*` tables before running external-feed queries.
  - Deterministic, offline-safe NL→SQL templates:
    1. **Q1 (Lowest case fill rate last month)**: Joins `dim_outlets` with `o.status = 'ACTIVE' AND o.is_deleted = 0 AND o.outlet_code NOT LIKE 'TST%'`, `fol.include_in_fill_rate = 1`, `fol.year_month = (SELECT MAX(year_month) FROM fact_order_lines)`, `HAVING SUM(ordered_cases) > 0`.
    2. **Q2 (OTIF by region, last complete quarter)**: Targets latest complete 3-month quarter (`COUNT(DISTINCT year_month) = 3` — `FY26-27 Q1`, avoiding incomplete `FY26-27 Q2`).
    3. **Q3 (Returns by category & leading reason code)**: Realized (`is_realized_leakage = 1`) returns by category and `return_reason_code`.
    4. **Q4 (Chilled temperature excursions per 100 deliveries by month)**: `is_chilled_delivery = 1` grouped by `year_month`.
    5. **Q5 (Routes > 2h late on > 1 in 10 deliveries)**: `is_late_2h` rate `> 0.10` joined with `dim_routes`, ordered by `late_2h_pct DESC`.
    6. **Q6 (Top 20 SKUs by value: MRP vs lowest competitor price in Mumbai/city)**: `WITH top20 AS (... LIMIT 20)` + `LEFT JOIN ext_sku_price_matches` (`match_score >= 0.75`) + `LEFT JOIN ext_bazaarpulse_prices` (`LOWER(bp.city) = LOWER(?)`), preserving all 20 SKUs and noting unobserved SKUs in `caveats`.
    7. **Q7 (Freight cost per delivered case by warehouse, last quarter)**: Matches `LeakageService` (`FY26-27 Q1`, `wh_freight` + `wh_cases` on `warehouse_id`), noting `PAID` vs `DISPUTED`/`PENDING` in `caveats`.
    8. **Q8 (Outlets ordering discontinued SKUs after discontinuation date)**: Aggregates by outlet (`GROUP BY o.outlet_id` ordered by post-discontinuation lines `DESC`, `LIMIT 200`) and reports total distinct outlet count in `answer_text` / `caveats`.
    9. **Diagnostic (Why did fill rate drop in region last week?)**: Computes `last_7_days` vs `prior_7_days` dynamically, states the actual direction/delta (never assuming a drop), and surfaces worst warehouses/categories.
    10. **Case vs. Each reconciliation & Near-expiry cold-chain stock**.
- `src/qa/llm_translator.py` (`OptionalLLMTranslator`):
  - Uses `httpx` (zero new dependencies) when `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` is set; validates output via `SQLSafetyValidator` and falls back to `IntentRouter` if unavailable or invalid.
- `src/qa/engine.py` (`AskAnythingService`):
  - Returns `AskResult(question, answer_text, columns, rows, sql_used, mode, caveats)`; returns a helpful grounded fallback (`mode="fallback"`) rather than 500 when an offline question is unmatched.

### B. Cold-Start Lifespan, API & UI (`src/api/`, `src/web/`)
- `src/api/app.py`: FastAPI `lifespan` startup hook auto-builds `data/analytics.db` via `AnalyticsBuilder(settings).run()` if missing and `source_db_path` exists.
- `src/api/schemas.py`, `src/api/deps.py`, `src/api/routers.py`: Add `AskRequest`, `AskResponse`, and `POST /api/v1/ask`.
- `src/web/index.html`, `src/web/styles.css`, `src/web/app.js`: Top-bar **Ask-Anything** input + clickable sample question chips + escaped result card (answer prose, data table, caveats, collapsible SQL).

### C. Cold-Start Launcher & Docs
- `run.sh`: Executable single-command launcher (`chmod +x run.sh`).
- `README.md`: Cold-start run instructions, optional external feed ingestion, architecture, and test command.
- `DECISIONS.md`: Finalized ≤ 1-page log covering all 4 phases.

### D. TDD Tests (`tests/test_phase4_qa.py`)
- Guardrail bypass tests (trailing `;`, string literal `'a;b'`, `LIMIT 5000` cap, comments, `load_extension`, `PRAGMA`, `DROP`, read-only DB).
- All 8 of Divya's illustrative questions + West diagnostic + Case/Each + unmatched offline question + cold-start `create_app()` auto-build test.
- `POST /api/v1/ask` FastAPI `TestClient` tests (200 valid, 422 blank/too-short).
