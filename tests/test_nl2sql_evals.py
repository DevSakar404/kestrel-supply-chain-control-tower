"""Opt-in live LLM NL-to-SQL accuracy evaluations (`pytest -m eval`)."""

from __future__ import annotations

import pytest

from src.core.config import Settings
from src.core.db import DatabaseManager
from src.qa.engine import AskAnythingService
from src.qa.evals import DEFAULT_EVAL_CASES, EvalCase, NL2SQLEvaluator
from src.qa.llm_translator import OptionalLLMTranslator
from src.services.base import BaseRepository


@pytest.fixture(scope="module")
def evaluator() -> NL2SQLEvaluator:
    """Provide an NL2SQLEvaluator backed by the live LLM and analytics.db."""
    translator = OptionalLLMTranslator()
    if not translator.is_configured():
        pytest.skip("No LLM API key configured in .env or environment.")
    settings = Settings()
    repo = BaseRepository(DatabaseManager(settings.analytics_db_path, read_only=True))
    service = AskAnythingService(repo, settings=settings, llm_translator=translator)
    return NL2SQLEvaluator(service)


@pytest.mark.eval
@pytest.mark.parametrize("case", DEFAULT_EVAL_CASES, ids=lambda c: c.case_id)
def test_nl2sql_live_eval(evaluator: NL2SQLEvaluator, case: EvalCase) -> None:
    """Each benchmark operational question passes live LLM NL-to-SQL accuracy checks."""
    outcome = evaluator.evaluate_case(case)
    assert outcome.passed, (
        f"{case.case_id} failed: {'; '.join(outcome.failures)}\nSQL:\n{outcome.sql_used}"
    )
