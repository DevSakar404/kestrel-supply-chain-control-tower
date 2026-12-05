"""Phase 4 TDD test suite for Ask-Anything Q&A, SQL guardrails, and cold-start."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.api.app import create_app
from src.core.config import Settings
from src.core.db import DatabaseManager
from src.qa.engine import AskAnythingService
from src.qa.guardrails import SQLSafetyError, SQLSafetyValidator
from src.services.base import BaseRepository, FilterContext


@pytest.fixture(scope="module")
def qa_service() -> AskAnythingService:
    """Provide AskAnythingService backed by data/analytics.db."""
    settings = Settings()
    repo = BaseRepository(DatabaseManager(settings.analytics_db_path, read_only=True))
    return AskAnythingService(repo, settings=settings)


@pytest.fixture(scope="module")
def client() -> TestClient:
    """Provide FastAPI TestClient for Phase 4 endpoints."""
    return TestClient(create_app(Settings()))


# ---------------------------------------------------------------------------
# SQLSafetyValidator guardrail tests
# ---------------------------------------------------------------------------


def test_sql_guardrails_allow_safe_select_and_cap_limit() -> None:
    """Safe SELECT/WITH queries pass, trailing semicolons strip, and LIMIT caps at 200."""
    v = SQLSafetyValidator(max_rows=200)
    assert v.validate("SELECT 1;").endswith("LIMIT 200")
    assert "LIMIT 200" in v.validate("SELECT * FROM dim_regions LIMIT 5000")
    assert "LIMIT 5" in v.validate("WITH r AS (SELECT * FROM dim_regions) SELECT * FROM r LIMIT 5")
    # Semicolon inside string literal must be allowed
    safe = v.validate("SELECT 'a;b' AS txt FROM dim_regions")
    assert "'a;b'" in safe
    comma_limit = v.validate("SELECT * FROM dim_regions LIMIT 0, 50000")
    assert comma_limit == "SELECT * FROM dim_regions LIMIT 200 OFFSET 0"


@pytest.mark.parametrize(
    "bad_sql",
    [
        "DROP TABLE dim_regions",
        "DELETE FROM fact_order_lines WHERE 1=1",
        "UPDATE dim_outlets SET status='ACTIVE'",
        "INSERT INTO dim_regions VALUES (99,'X','X','X','X','2025-01-01','ACTIVE')",
        "PRAGMA table_info(dim_outlets)",
        "ATTACH DATABASE '/tmp/x.db' AS x",
        "SELECT 1; DROP TABLE dim_regions",
        "SELECT /* comment */ load_extension('/tmp/evil.so')",
        "SELECT randomblob(100000000)",
        "SELECT * FROM dim_regions -- trailing\n; DELETE FROM dim_regions",
    ],
)
def test_sql_guardrails_block_unsafe_queries(bad_sql: str) -> None:
    """Dangerous DDL/DML, PRAGMA, multi-statement, and extension calls are rejected."""
    v = SQLSafetyValidator(max_rows=200)
    with pytest.raises(SQLSafetyError):
        v.validate(bad_sql)


# ---------------------------------------------------------------------------
# Divya's 8 illustrative questions + diagnostic & reconciliation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "Which five outlets had the lowest case fill rate last month, excluding closed and test outlets?",
        "What was OTIF by region for the last complete quarter?",
        "Which categories drive the largest value of returns, and what is the leading reason code?",
        "Temperature excursions per hundred chilled deliveries, by month.",
        "Which routes are more than two hours late on more than one delivery in ten?",
        "For our top twenty SKUs by value, how does our MRP compare with the lowest observed competitor price in Mumbai?",
        "Freight cost per delivered case, by warehouse, for the last quarter.",
        "Which outlets ordered a discontinued SKU after its discontinuation date?",
        "Why did fill rate drop in the West last week?",
        "Compare case fill rate vs each fill rate for Q1",
    ],
)
def test_divya_questions_return_grounded_answers(
    qa_service: AskAnythingService, question: str
) -> None:
    """All illustrative operational questions return grounded answers, rows, and valid SQL."""
    res = qa_service.ask(question, FilterContext())
    assert res.answer_text
    assert len(res.rows) > 0
    assert len(res.columns) > 0
    assert res.sql_used.upper().lstrip().startswith(("SELECT", "WITH"))


def test_q6_top20_preserves_all_20_skus(qa_service: AskAnythingService) -> None:
    """Q6 uses LEFT JOIN so all 20 top SKUs appear even if unobserved in Mumbai BazaarPulse."""
    res = qa_service.ask(
        "For our top twenty SKUs by value, how does our MRP compare with the lowest observed competitor price in Mumbai?",
        FilterContext(),
    )
    assert len(res.rows) == 20


def test_q2_uses_last_complete_quarter_not_incomplete_q2(qa_service: AskAnythingService) -> None:
    """Q2 targets FY26-27 Q1 (complete quarter), not incomplete FY26-27 Q2."""
    res = qa_service.ask("What was OTIF by region for the last complete quarter?", FilterContext())
    assert "FY26-27" in res.answer_text and "Q1" in res.answer_text
    assert len(res.rows) == 5


def test_unmatched_offline_question_returns_helpful_fallback(qa_service: AskAnythingService) -> None:
    """Unmatched questions return a graceful fallback instead of raising."""
    res = qa_service.ask("What is the weather on Mars tomorrow?", FilterContext())
    assert res.mode == "fallback"
    assert res.answer_text


def test_diagnostic_respects_filter_context_region_and_uom(qa_service: AskAnythingService) -> None:
    """Diagnostic query inherits FilterContext.region_id and FilterContext.uom when omitted in text."""
    res = qa_service.ask(
        "Why did fill rate drop last week?",
        FilterContext(region_id=1, uom="EACH"),
    )
    assert "each fill rate" in res.answer_text
    assert "region_id=1" in res.answer_text
    assert "last_7_ordered_eachs" in res.columns or "last_7_ordered_eaches" in res.columns


def test_q7_freight_respects_east_region_in_question(qa_service: AskAnythingService) -> None:
    """Asking for East region freight returns only East warehouses (not South/West/North)."""
    res = qa_service.ask(
        "Freight cost per delivered case, by warehouse, for the last quarter for East region",
        FilterContext(),
    )
    assert len(res.rows) == 1
    assert res.rows[0]["region_name"] == "East"
    assert res.rows[0]["warehouse_code"] == "WH06"


def test_llm_first_nl2sql_with_guardrail_fallback() -> None:
    """When LLM is configured, AskAnythingService tries LLM first and enforces SQLSafetyValidator."""
    from src.qa.llm_translator import OptionalLLMTranslator

    settings = Settings()
    repo = BaseRepository(DatabaseManager(settings.analytics_db_path, read_only=True))

    class _FakeLLM(OptionalLLMTranslator):
        def __init__(self, sql_to_return: str, summary_to_return: str = "East freight is INR 373.19/case."):
            super().__init__()
            self._sql = sql_to_return
            self._summary = summary_to_return

        def is_configured(self) -> bool:
            return True

        def translate(self, question: str, ctx_hint: str = "") -> str | None:
            return self._sql

        def summarize(self, question: str, columns: list[str], rows: list[dict], sql_used: str) -> str | None:
            return self._summary

    # 1. Valid LLM SQL runs first and returns mode="llm"
    svc_ok = AskAnythingService(
        repo,
        settings=settings,
        llm_translator=_FakeLLM("SELECT region_id, region_name FROM dim_regions WHERE region_name = 'East'"),
    )
    res_ok = svc_ok.ask("Show me East region details", FilterContext())
    assert res_ok.mode == "llm"
    assert res_ok.rows == [{"region_id": 4, "region_name": "East"}]
    assert "373.19" in res_ok.answer_text

    # 2. Unsafe LLM SQL is blocked by SQLSafetyValidator and falls back safely to IntentRouter
    svc_bad = AskAnythingService(
        repo,
        settings=settings,
        llm_translator=_FakeLLM("DROP TABLE dim_regions"),
    )
    res_fallback = svc_bad.ask("What was OTIF by region for the last complete quarter?", FilterContext())
    assert res_fallback.mode == "intent"
    assert len(res_fallback.rows) == 5


def test_qa_trace_jsonl_written_and_api_returns_trace_id(tmp_path: Path) -> None:
    """AskAnythingService writes structured JSONL traces and API exposes trace_id + latency_ms."""
    import json

    trace_path = tmp_path / "qa_traces.jsonl"
    settings = Settings(qa_trace_log_path=trace_path)
    repo = BaseRepository(DatabaseManager(settings.analytics_db_path, read_only=True))
    svc = AskAnythingService(repo, settings=settings)

    res = svc.ask("What was OTIF by region for the last complete quarter?", FilterContext())
    assert res.trace_id.startswith("qa-")
    assert res.latency_ms >= 0.0
    assert trace_path.is_file()
    records = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines() if line]
    assert len(records) == 1
    assert records[0]["trace_id"] == res.trace_id
    assert records[0]["mode"] == "intent"
    assert records[0]["row_count"] == 5

    api_res = TestClient(create_app(settings)).post(
        "/api/v1/ask",
        json={"question": "What was OTIF by region for the last complete quarter?"},
    )
    assert api_res.status_code == 200
    assert api_res.json()["trace_id"].startswith("qa-")


# ---------------------------------------------------------------------------
# API & Cold-Start tests
# ---------------------------------------------------------------------------


def test_api_ask_endpoint(client: TestClient) -> None:
    """POST /api/v1/ask returns 200 on valid questions and 422 on invalid input."""
    ok = client.post(
        "/api/v1/ask",
        json={"question": "What was OTIF by region for the last complete quarter?"},
    )
    assert ok.status_code == 200
    body = ok.json()
    assert len(body["rows"]) == 5
    assert body["sql_used"]

    bad = client.post("/api/v1/ask", json={"question": "hi"})
    assert bad.status_code == 422


def test_cold_start_auto_builds_missing_analytics_db(tmp_path: Path) -> None:
    """create_app() lifespan auto-builds analytics.db if missing when source_db exists."""
    src_copy = tmp_path / "kestrel_ops.db"
    shutil.copy2(Settings().source_db_path, src_copy)
    missing_analytics = tmp_path / "analytics.db"
    assert not missing_analytics.exists()

    cold_settings = Settings(
        project_root=tmp_path,
        source_db_path=src_copy,
        analytics_db_path=missing_analytics,
    )
    with TestClient(create_app(cold_settings)) as cold_client:
        assert missing_analytics.exists()
        h = cold_client.get("/api/v1/health")
        assert h.status_code == 200
        # Q6 without ext_* tables returns graceful caveat instead of 500
        q6 = cold_client.post(
            "/api/v1/ask",
            json={"question": "Top 20 SKUs MRP vs competitor price in Mumbai"},
        )
        assert q6.status_code == 200
        assert len(q6.json()["caveats"]) > 0


def test_schema_context_builder_includes_live_tables_and_enum_values() -> None:
    """SchemaContextBuilder introspects live SQLite tables and exact dimension lookup values."""
    from src.qa.schema_context import SchemaContextBuilder

    db = DatabaseManager(Settings().analytics_db_path, read_only=True)
    ctx = SchemaContextBuilder().build(db)

    assert "dim_regions(" in ctx
    assert "EST" in ctx and "East" in ctx
    assert "WH06" in ctx and "Dankuni DC" in ctx
    assert "fy_label=FY26-27, fy_quarter=Q1, months=3" in ctx
    assert "RT06_COLD_CHAIN_BREACH" in ctx
    assert "ext_freight_invoices" in ctx
    assert "CTE" in ctx


def test_llm_receives_live_schema_context_in_translate(tmp_path: Path) -> None:
    """AskAnythingService passes live schema context with exact region codes to translator."""
    from src.qa.llm_translator import OptionalLLMTranslator

    captured_contexts: list[str] = []

    class _CaptureLLM(OptionalLLMTranslator):
        @staticmethod
        def is_configured() -> bool:
            return True

        def translate(
            self, question: str, ctx_hint: str = "", schema_context: str = ""
        ) -> str | None:
            captured_contexts.append(schema_context)
            return "SELECT region_code, region_name FROM dim_regions WHERE region_code = 'EST'"

        def summarize(self, question, columns, rows, sql_used) -> str | None:
            return "East region is EST."

    settings = Settings(qa_trace_log_path=tmp_path / "traces.jsonl")
    repo = BaseRepository(DatabaseManager(settings.analytics_db_path, read_only=True))
    svc = AskAnythingService(repo, settings=settings, llm_translator=_CaptureLLM())

    res = svc.ask("Show East region")
    assert res.mode == "llm"
    assert res.rows == [{"region_code": "EST", "region_name": "East"}]
    assert captured_contexts and "EST" in captured_contexts[0]
    assert "dim_warehouses" in captured_contexts[0]


def test_llm_retry_on_sql_error_recovers_before_fallback(tmp_path: Path) -> None:
    """AskAnythingService retries once with SQL error feedback before falling back."""
    from src.qa.llm_translator import OptionalLLMTranslator

    class _RetryLLM(OptionalLLMTranslator):
        def __init__(self) -> None:
            super().__init__()
            self.retried = False

        @staticmethod
        def is_configured() -> bool:
            return True

        def translate(
            self, question: str, ctx_hint: str = "", schema_context: str = ""
        ) -> str | None:
            return "SELECT nonexistent_col FROM dim_regions"

        def translate_with_error_feedback(
            self,
            question: str,
            bad_sql: str,
            error_msg: str,
            ctx_hint: str = "",
            schema_context: str = "",
        ) -> str | None:
            self.retried = True
            return "SELECT region_code, region_name FROM dim_regions WHERE region_code = 'EST'"

        def summarize(self, question, columns, rows, sql_used) -> str | None:
            return "East region recovered on retry."

    llm = _RetryLLM()
    settings = Settings(qa_trace_log_path=tmp_path / "traces.jsonl")
    repo = BaseRepository(DatabaseManager(settings.analytics_db_path, read_only=True))
    svc = AskAnythingService(repo, settings=settings, llm_translator=llm)

    res = svc.ask("Show East region")
    assert llm.retried is True
    assert res.mode == "llm"
    assert res.rows == [{"region_code": "EST", "region_name": "East"}]
