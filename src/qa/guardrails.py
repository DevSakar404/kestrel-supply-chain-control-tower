"""Read-only SQL safety validation and timeout-guarded execution."""

from __future__ import annotations

from collections.abc import Sequence
import re
import sqlite3
import time
from typing import Any

from src.core.db import DatabaseManager

_FORBIDDEN_KEYWORDS_RE = re.compile(
    r"\b("
    r"INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|ATTACH|DETACH|"
    r"PRAGMA|VACUUM|REINDEX|REPLACE|SAVEPOINT|RELEASE|BEGIN|COMMIT|ROLLBACK"
    r")\b",
    re.IGNORECASE,
)

_DANGEROUS_FUNCTIONS_RE = re.compile(
    r"\b(load_extension|fts3_tokenizer|edit|randomblob|zeroblob)\s*\(",
    re.IGNORECASE,
)

_ALLOWED_START_RE = re.compile(r"^(SELECT|WITH)\b", re.IGNORECASE)
_TRAILING_LIMIT_OFFSET_COMMA_RE = re.compile(
    r"\bLIMIT\s+(\d+)\s*,\s*(\d+)\s*$",
    re.IGNORECASE,
)
_TRAILING_LIMIT_RE = re.compile(
    r"\bLIMIT\s+(\d+)(\s+OFFSET\s+\d+)?\s*$",
    re.IGNORECASE,
)


class SQLSafetyError(ValueError):
    """Raised when an SQL statement violates read-only safety guardrails."""


class SQLSafetyValidator:
    """Validates and normalizes read-only SQL queries and executes them safely."""

    def __init__(self, max_rows: int = 200, timeout_seconds: float = 5.0) -> None:
        """Initialize the validator with a row limit cap and execution timeout."""
        if max_rows < 1:
            raise ValueError("max_rows must be >= 1.")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be > 0.")
        self.max_rows = max_rows
        self.timeout_seconds = timeout_seconds

    def validate(self, sql: str) -> str:
        """Validate that *sql* is a single read-only SELECT/WITH query and cap LIMIT."""
        if not isinstance(sql, str):
            raise SQLSafetyError("SQL query must be a string.")

        cleaned, masked = self._strip_comments_and_mask_literals(sql)
        cleaned = cleaned.strip()
        masked = masked.strip()

        if not cleaned:
            raise SQLSafetyError("Empty SQL query.")

        if cleaned.endswith(";"):
            cleaned = cleaned[:-1].rstrip()
            masked = masked[:-1].rstrip()

        if not cleaned:
            raise SQLSafetyError("Empty SQL query.")

        if ";" in masked:
            raise SQLSafetyError("Multiple SQL statements are not allowed.")

        if not _ALLOWED_START_RE.match(masked):
            raise SQLSafetyError("Only SELECT or WITH queries are allowed.")

        kw_match = _FORBIDDEN_KEYWORDS_RE.search(masked)
        if kw_match:
            raise SQLSafetyError(
                f"Forbidden SQL keyword '{kw_match.group(1).upper()}' is not allowed."
            )

        fn_match = _DANGEROUS_FUNCTIONS_RE.search(masked)
        if fn_match:
            raise SQLSafetyError(
                f"Dangerous SQLite function '{fn_match.group(1)}' is not allowed."
            )

        return self._apply_limit(cleaned, masked)

    def execute_read_only(
        self,
        db: DatabaseManager,
        sql: str,
        params: Sequence[Any] = (),
    ) -> tuple[list[str], list[dict[str, Any]]]:
        """Validate *sql* and execute it on a read-only SQLite connection with a timeout."""
        safe_sql = self.validate(sql)
        ro_db = db if db.read_only else DatabaseManager(db.db_path, read_only=True)

        with ro_db.connection() as conn:
            deadline = time.monotonic() + self.timeout_seconds

            def _progress_handler() -> int:
                return 1 if time.monotonic() > deadline else 0

            conn.set_progress_handler(_progress_handler, 10_000)
            try:
                cursor = conn.execute(safe_sql, tuple(params))
                columns = (
                    [desc[0] for desc in cursor.description]
                    if cursor.description
                    else []
                )
                rows = [dict(row) for row in cursor.fetchall()]
                return columns, rows
            except sqlite3.OperationalError as exc:
                if "interrupted" in str(exc).lower():
                    raise SQLSafetyError(
                        f"Query exceeded {self.timeout_seconds:.1f}s execution timeout."
                    ) from exc
                raise
            finally:
                conn.set_progress_handler(None, 0)

    def _apply_limit(self, cleaned: str, masked: str) -> str:
        """Cap an existing trailing LIMIT to max_rows, or append LIMIT max_rows."""
        comma_match = _TRAILING_LIMIT_OFFSET_COMMA_RE.search(masked)
        if comma_match:
            offset = int(comma_match.group(1))
            requested = int(comma_match.group(2))
            capped = min(requested, self.max_rows)
            return _TRAILING_LIMIT_OFFSET_COMMA_RE.sub(
                f"LIMIT {capped} OFFSET {offset}",
                cleaned,
                count=1,
            )

        match = _TRAILING_LIMIT_RE.search(masked)
        if match:
            requested = int(match.group(1))
            capped = min(requested, self.max_rows)
            # Replace only the trailing LIMIT clause in cleaned SQL.
            return _TRAILING_LIMIT_RE.sub(
                lambda m: f"LIMIT {capped}{m.group(2) or ''}",
                cleaned,
                count=1,
            )
        return f"{cleaned} LIMIT {self.max_rows}"

    @staticmethod
    def _strip_comments_and_mask_literals(sql: str) -> tuple[str, str]:
        """Strip SQL comments outside string literals and mask '...' contents."""
        cleaned_chars: list[str] = []
        masked_chars: list[str] = []
        n = len(sql)
        i = 0
        in_string = False

        while i < n:
            ch = sql[i]
            if in_string:
                cleaned_chars.append(ch)
                if ch == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        cleaned_chars.append("'")
                        i += 2
                        continue
                    masked_chars.append("'")
                    in_string = False
                i += 1
                continue

            if ch == "'":
                in_string = True
                cleaned_chars.append("'")
                masked_chars.append("'")
                i += 1
            elif ch == "-" and i + 1 < n and sql[i + 1] == "-":
                i += 2
                while i < n and sql[i] != "\n":
                    i += 1
                cleaned_chars.append(" ")
                masked_chars.append(" ")
            elif ch == "/" and i + 1 < n and sql[i + 1] == "*":
                end_idx = sql.find("*/", i + 2)
                if end_idx == -1:
                    raise SQLSafetyError("Unclosed block comment in SQL.")
                i = end_idx + 2
                cleaned_chars.append(" ")
                masked_chars.append(" ")
            else:
                cleaned_chars.append(ch)
                masked_chars.append(ch)
                i += 1

        if in_string:
            raise SQLSafetyError("Unterminated string literal in SQL.")

        return "".join(cleaned_chars), "".join(masked_chars)
