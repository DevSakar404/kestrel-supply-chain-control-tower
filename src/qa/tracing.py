"""Lightweight local JSONL tracing for Ask-Anything Q&A requests."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import uuid

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class QATraceRecord:
    """Structured trace record for a single Ask-Anything Q&A execution."""

    trace_id: str
    timestamp_utc: str
    question: str
    mode: str
    llm_translate_ms: float
    sql_exec_ms: float
    llm_summarize_ms: float
    total_ms: float
    row_count: int
    validator_passed: bool
    fallback_reason: str | None
    sql_used: str


def new_trace_id() -> str:
    """Generate a short unique trace identifier."""
    return f"qa-{uuid.uuid4().hex[:10]}"


class QATraceLogger:
    """Appends structured Q&A trace records as JSON lines without failing requests."""

    def __init__(self, trace_path: Path) -> None:
        self._trace_path = trace_path

    def log(self, record: QATraceRecord) -> None:
        """Append *record* to the JSONL trace file."""
        try:
            self._trace_path.parent.mkdir(parents=True, exist_ok=True)
            with self._trace_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(asdict(record), default=str) + "\n")
        except OSError as exc:
            logger.warning("Failed to write Q&A trace record: %s", type(exc).__name__)


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()
