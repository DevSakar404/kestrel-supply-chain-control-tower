"""Ask-Anything Q&A orchestration service (LLM-first NL2SQL + IntentRouter fallback + tracing)."""

from __future__ import annotations

from dataclasses import dataclass
import inspect
import logging
import sqlite3
import time
from typing import Any

from src.core.config import Settings
from src.core.db import DatabaseManager
from src.qa.guardrails import SQLSafetyError, SQLSafetyValidator
from src.qa.intent_router import IntentRouter
from src.qa.llm_translator import OptionalLLMTranslator
from src.qa.schema_context import SchemaContextBuilder
from src.qa.tracing import QATraceLogger, QATraceRecord, new_trace_id, utc_now_iso
from src.services.base import BaseAnalyticsService, BaseRepository, FilterContext

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AskResult:
    """Grounded natural-language Q&A response payload."""

    question: str
    answer_text: str
    columns: list[str]
    rows: list[dict[str, Any]]
    sql_used: str
    mode: str
    caveats: list[str]
    trace_id: str = ""
    latency_ms: float = 0.0


class AskAnythingService(BaseAnalyticsService):
    """Translates plain-English questions into validated read-only SQL and grounded answers."""

    def __init__(
        self,
        repo: BaseRepository,
        settings: Settings | None = None,
        validator: SQLSafetyValidator | None = None,
        router: IntentRouter | None = None,
        llm_translator: OptionalLLMTranslator | None = None,
        trace_logger: QATraceLogger | None = None,
        schema_builder: SchemaContextBuilder | None = None,
    ) -> None:
        """Initialize the Q&A service with repository, guardrails, router, LLM, and tracer."""
        super().__init__(repo)
        self._settings = settings or Settings()
        self._validator = validator or SQLSafetyValidator(max_rows=200)
        self._router = router or IntentRouter(repo)
        self._llm = llm_translator or OptionalLLMTranslator(
            timeout_s=self._settings.http_timeout_s
        )
        self._tracer = trace_logger or QATraceLogger(self._settings.qa_trace_log_path)
        self._schema_builder = schema_builder or SchemaContextBuilder()
        self._ro_db = (
            repo.db
            if repo.db.read_only
            else DatabaseManager(repo.db.db_path, read_only=True)
        )

    def ask(self, question: str, ctx: FilterContext | None = None) -> AskResult:
        """Answer *question* within *ctx*, returning grounded data, SQL, caveats, and trace."""
        t0 = time.perf_counter()
        trace_id = new_trace_id()
        clean_q = question.strip()
        active_ctx = ctx or FilterContext()

        llm_translate_ms = 0.0
        sql_exec_ms = 0.0
        llm_summarize_ms = 0.0
        validator_passed = True
        fallback_reason: str | None = None

        # 1. LLM-first NL-to-SQL when an LLM provider (OpenAI / Anthropic / Ollama) is configured.
        if self._llm.is_configured():
            ctx_hint = (
                "Optional UI defaults (use ONLY if the question refers to 'selected'/'current'/'this' "
                "quarter or region; do NOT restrict trends or all-time questions to these): "
                f"fy_label={active_ctx.fy_label}, fy_quarter={active_ctx.fy_quarter}, "
                f"region_id={active_ctx.region_id}, uom={active_ctx.uom}, "
                f"otif_grace_minutes={active_ctx.otif_grace_minutes}"
            )
            schema_ctx = self._schema_builder.build(self._ro_db)
            t_tr = time.perf_counter()
            if "schema_context" in inspect.signature(self._llm.translate).parameters:
                candidate_sql = self._llm.translate(
                    clean_q, ctx_hint=ctx_hint, schema_context=schema_ctx
                )
            else:
                candidate_sql = self._llm.translate(clean_q, ctx_hint=ctx_hint)
            llm_translate_ms = round((time.perf_counter() - t_tr) * 1000.0, 2)

            if candidate_sql:
                exec_result = self._try_execute_llm_sql(
                    clean_q, candidate_sql, ctx_hint, schema_ctx
                )
                if exec_result is not None:
                    columns, rows, safe_sql, retry_ms, sql_exec_ms = exec_result
                    llm_translate_ms = round(llm_translate_ms + retry_ms, 2)

                    t_sm = time.perf_counter()
                    summary = self._llm.summarize(clean_q, columns, rows, safe_sql)
                    llm_summarize_ms = round((time.perf_counter() - t_sm) * 1000.0, 2)

                    answer_text = summary or (
                        f"Executed generated read-only query and returned {len(rows)} row(s)."
                        if rows
                        else "Query executed successfully but returned no matching rows."
                    )
                    total_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    self._tracer.log(
                        QATraceRecord(
                            trace_id=trace_id,
                            timestamp_utc=utc_now_iso(),
                            question=clean_q,
                            mode="llm",
                            llm_translate_ms=llm_translate_ms,
                            sql_exec_ms=sql_exec_ms,
                            llm_summarize_ms=llm_summarize_ms,
                            total_ms=total_ms,
                            row_count=len(rows),
                            validator_passed=True,
                            fallback_reason=None,
                            sql_used=safe_sql,
                        )
                    )
                    return AskResult(
                        question=clean_q,
                        answer_text=answer_text,
                        columns=columns,
                        rows=rows,
                        sql_used=safe_sql,
                        mode="llm",
                        caveats=[
                            "Generated via LLM NL-to-SQL and enforced by read-only SQLSafetyValidator guardrails."
                        ],
                        trace_id=trace_id,
                        latency_ms=total_ms,
                    )
                validator_passed = False
                fallback_reason = "llm_sql_error_after_retry"
                logger.warning(
                    "LLM NL2SQL failed validation/execution after retry; falling back to IntentRouter."
                )
            else:
                fallback_reason = "llm_empty_sql"

        # 2. Deterministic region-aware parameterized templates (offline-safe & guardrail fallback).
        intent = self._router.match(clean_q, active_ctx)
        if intent is not None:
            t_ex = time.perf_counter()
            columns, rows = self._validator.execute_read_only(
                self._ro_db, intent.sql, intent.params
            )
            sql_exec_ms = round((time.perf_counter() - t_ex) * 1000.0, 2)
            safe_sql = self._validator.validate(intent.sql)
            answer_text = intent.answer_builder(rows, active_ctx)
            total_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            self._tracer.log(
                QATraceRecord(
                    trace_id=trace_id,
                    timestamp_utc=utc_now_iso(),
                    question=clean_q,
                    mode="intent",
                    llm_translate_ms=llm_translate_ms,
                    sql_exec_ms=sql_exec_ms,
                    llm_summarize_ms=llm_summarize_ms,
                    total_ms=total_ms,
                    row_count=len(rows),
                    validator_passed=validator_passed,
                    fallback_reason=fallback_reason,
                    sql_used=safe_sql,
                )
            )
            return AskResult(
                question=clean_q,
                answer_text=answer_text,
                columns=columns,
                rows=rows,
                sql_used=safe_sql,
                mode="intent",
                caveats=list(intent.caveats),
                trace_id=trace_id,
                latency_ms=total_ms,
            )

        # 3. Graceful unmatched offline fallback.
        total_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        self._tracer.log(
            QATraceRecord(
                trace_id=trace_id,
                timestamp_utc=utc_now_iso(),
                question=clean_q,
                mode="fallback",
                llm_translate_ms=llm_translate_ms,
                sql_exec_ms=0.0,
                llm_summarize_ms=0.0,
                total_ms=total_ms,
                row_count=0,
                validator_passed=validator_passed,
                fallback_reason=fallback_reason or "unmatched_intent",
                sql_used="",
            )
        )
        return AskResult(
            question=clean_q,
            answer_text=(
                "Could not match this question to an offline analytical template. "
                "Try asking about fill rate, OTIF by region, returns by category/reason, "
                "chilled temperature excursions, late routes (>2h), top-20 SKU pricing, "
                "freight cost per case, discontinued SKU orders, or near-expiry stock."
            ),
            columns=[],
            rows=[],
            sql_used="",
            mode="fallback",
            caveats=[
                "Set OPENAI_API_KEY, ANTHROPIC_API_KEY, or OLLAMA_MODEL for arbitrary LLM NL-to-SQL translation."
            ],
            trace_id=trace_id,
            latency_ms=total_ms,
        )

    def _try_execute_llm_sql(
        self,
        question: str,
        candidate_sql: str,
        ctx_hint: str,
        schema_ctx: str,
    ) -> tuple[list[str], list[dict[str, Any]], str, float, float] | None:
        """Execute LLM SQL with 1 error-feedback retry if validation/SQLite raises."""
        try:
            t_ex = time.perf_counter()
            columns, rows = self._validator.execute_read_only(
                self._ro_db, candidate_sql
            )
            sql_exec_ms = round((time.perf_counter() - t_ex) * 1000.0, 2)
            safe_sql = self._validator.validate(candidate_sql)
            return columns, rows, safe_sql, 0.0, sql_exec_ms
        except (SQLSafetyError, sqlite3.Error) as first_exc:
            t_retry = time.perf_counter()
            if (
                "schema_context"
                in inspect.signature(self._llm.translate_with_error_feedback).parameters
            ):
                repaired_sql = self._llm.translate_with_error_feedback(
                    question,
                    candidate_sql,
                    str(first_exc),
                    ctx_hint=ctx_hint,
                    schema_context=schema_ctx,
                )
            else:
                repaired_sql = self._llm.translate_with_error_feedback(
                    question,
                    candidate_sql,
                    str(first_exc),
                    ctx_hint=ctx_hint,
                )
            retry_ms = round((time.perf_counter() - t_retry) * 1000.0, 2)
            if not repaired_sql:
                return None
            try:
                t_ex2 = time.perf_counter()
                columns, rows = self._validator.execute_read_only(
                    self._ro_db, repaired_sql
                )
                sql_exec_ms = round((time.perf_counter() - t_ex2) * 1000.0, 2)
                safe_sql = self._validator.validate(repaired_sql)
                return columns, rows, safe_sql, retry_ms, sql_exec_ms
            except (SQLSafetyError, sqlite3.Error):
                return None
