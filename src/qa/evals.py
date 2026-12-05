"""Live LLM NL-to-SQL evaluation suite against Kestrel Provisions ground-truth KPIs."""

from __future__ import annotations

from dataclasses import dataclass
import json
import sys
from typing import Any

from src.core.config import Settings
from src.core.db import DatabaseManager
from src.qa.engine import AskAnythingService, AskResult
from src.qa.llm_translator import OptionalLLMTranslator
from src.services.base import BaseRepository, FilterContext


@dataclass(frozen=True)
class EvalCase:
    """Single NL-to-SQL evaluation case with ground-truth expectations."""

    case_id: str
    question: str
    expected_rows: int
    exact_row_count: bool = True
    expected_tokens: tuple[str, ...] = ()
    expected_numeric: tuple[float, float] | None = None  # (expected_value, tolerance)


@dataclass(frozen=True)
class EvalOutcome:
    """Outcome of running one EvalCase through AskAnythingService."""

    case_id: str
    passed: bool
    mode: str
    row_count: int
    latency_ms: float
    trace_id: str
    failures: tuple[str, ...]
    sql_used: str


DEFAULT_EVAL_CASES: tuple[EvalCase, ...] = (
    EvalCase(
        case_id="Q1_worst_outlets_last_month",
        question="Which five outlets had the lowest case fill rate last month, excluding closed and test outlets?",
        expected_rows=5,
        exact_row_count=True,
        expected_tokens=("OUT00127",),
        expected_numeric=(72.36, 0.5),
    ),
    EvalCase(
        case_id="Q2_otif_by_region_last_complete_quarter",
        question="What was OTIF by region for the last complete quarter?",
        expected_rows=5,
        exact_row_count=True,
        expected_tokens=("North", "South", "East", "West", "Central"),
    ),
    EvalCase(
        case_id="Q3_returns_by_category_and_reason",
        question="Which categories drive the largest value of returns, and what is the leading reason code?",
        expected_rows=8,
        exact_row_count=False,
        expected_tokens=("Staples", "RT01_NEAR_EXPIRY"),
    ),
    EvalCase(
        case_id="Q4_chilled_excursions_by_month",
        question="Temperature excursions per hundred chilled deliveries, by month.",
        expected_rows=18,
        exact_row_count=False,
        expected_tokens=("2025-01",),
    ),
    EvalCase(
        case_id="Q5_late_2h_routes",
        question="Which routes are more than two hours late on more than one delivery in ten?",
        expected_rows=100,
        exact_row_count=False,
        expected_tokens=("RT0035",),
    ),
    EvalCase(
        case_id="Q6_top20_skus_mrp_vs_mumbai",
        question="For our top twenty SKUs by value, how does our MRP compare with the lowest observed competitor price in Mumbai?",
        expected_rows=20,
        exact_row_count=True,
        expected_tokens=("SKU00099",),
    ),
    EvalCase(
        case_id="Q7_freight_per_case_by_warehouse",
        question="Freight cost per delivered case, by warehouse, for the last quarter.",
        expected_rows=8,
        exact_row_count=True,
        expected_tokens=("WH07", "Hyderabad DC"),
        expected_numeric=(658.75, 1.0),
    ),
    EvalCase(
        case_id="Q7b_freight_per_case_east_region",
        question="Freight cost per delivered case, by warehouse, for the last quarter for east region",
        expected_rows=1,
        exact_row_count=True,
        expected_tokens=("WH06", "Dankuni DC", "East"),
        expected_numeric=(373.19, 1.0),
    ),
    EvalCase(
        case_id="Q8_discontinued_sku_orders",
        question="Which outlets ordered a discontinued SKU after its discontinuation date?",
        expected_rows=10,
        exact_row_count=False,
        expected_tokens=("OUT00",),
    ),
)


class NL2SQLEvaluator:
    """Runs live LLM NL-to-SQL evaluations against ground-truth expectations."""

    def __init__(self, service: AskAnythingService) -> None:
        self._service = service

    def evaluate_case(self, case: EvalCase) -> EvalOutcome:
        """Evaluate a single *case* and check mode, row count, tokens, and numeric accuracy."""
        res = self._service.ask(case.question, FilterContext())
        failures = self._check_result(case, res)
        return EvalOutcome(
            case_id=case.case_id,
            passed=not failures,
            mode=res.mode,
            row_count=len(res.rows),
            latency_ms=res.latency_ms,
            trace_id=res.trace_id,
            failures=tuple(failures),
            sql_used=res.sql_used,
        )

    def run_all(
        self, cases: tuple[EvalCase, ...] = DEFAULT_EVAL_CASES
    ) -> list[EvalOutcome]:
        """Run all *cases* sequentially and return their EvalOutcomes."""
        return [self.evaluate_case(c) for c in cases]

    @staticmethod
    def _check_result(case: EvalCase, res: AskResult) -> list[str]:
        failures: list[str] = []
        if res.mode != "llm":
            failures.append(f"expected mode='llm', got mode={res.mode!r}")

        n_rows = len(res.rows)
        if case.exact_row_count:
            if n_rows != case.expected_rows:
                failures.append(f"expected {case.expected_rows} rows, got {n_rows}")
        else:
            if n_rows < case.expected_rows:
                failures.append(
                    f"expected >= {case.expected_rows} rows, got {n_rows}"
                )

        serialized = json.dumps(res.rows, default=str) + " " + res.answer_text
        for token in case.expected_tokens:
            if token not in serialized:
                failures.append(f"missing expected token {token!r}")

        if case.expected_numeric is not None and res.rows:
            target, tol = case.expected_numeric
            if not _contains_number_near(res.rows, target, tol):
                failures.append(
                    f"expected numeric value ~{target} (+/-{tol}) not found in rows"
                )
        return failures


def _contains_number_near(
    rows: list[dict[str, Any]], target: float, tol: float
) -> bool:
    for row in rows:
        for val in row.values():
            if isinstance(val, (int, float)) and abs(float(val) - target) <= tol:
                return True
    return False


def main() -> int:
    """CLI entrypoint: `.venv/bin/python -m src.qa.evals`."""
    translator = OptionalLLMTranslator()
    if not translator.is_configured():
        print("ERROR: No LLM API key configured in .env or environment.", file=sys.stderr)
        return 2

    settings = Settings()
    repo = BaseRepository(DatabaseManager(settings.analytics_db_path, read_only=True))
    service = AskAnythingService(repo, settings=settings, llm_translator=translator)
    outcomes = NL2SQLEvaluator(service).run_all()

    passed_count = sum(1 for o in outcomes if o.passed)
    print(f"\nNL-to-SQL Live Eval Scorecard: {passed_count}/{len(outcomes)} passed\n")
    for o in outcomes:
        status = "PASS" if o.passed else "FAIL"
        print(
            f"[{status}] {o.case_id:<40} mode={o.mode:<6} rows={o.row_count:<4} "
            f"{o.latency_ms:>7.1f}ms trace={o.trace_id}"
        )
        for f in o.failures:
            print(f"       -> {f}")
    return 0 if passed_count == len(outcomes) else 1


if __name__ == "__main__":
    raise SystemExit(main())
