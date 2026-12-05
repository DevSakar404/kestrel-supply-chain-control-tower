"""Optional LLM-backed NL-to-SQL translator and answer summarizer (OpenAI / Anthropic / Ollama)."""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any

import httpx

from src.core.config import load_dotenv_file

logger = logging.getLogger(__name__)

_SCHEMA_PROMPT = """You are a read-only SQLite analytics assistant for Kestrel Provisions (India FMCG).
Return ONLY a single valid SQLite SELECT or WITH query (no markdown, no explanation, no trailing semicolon).

Key tables & columns:
- dim_regions(region_id, region_code, region_name, regional_manager, hq_city, status)
- dim_warehouses(warehouse_id, warehouse_code, warehouse_name, city, region_id, status)
- dim_routes(route_id, route_code, route_name, warehouse_id, region_id, is_reefer, vehicle_type, status)
- dim_products(product_id, sku_code, product_name, brand, category, subcategory, case_pack, mrp_inr, list_price_inr, is_chilled, discontinued_date, status)
- dim_outlets(outlet_id, outlet_code, outlet_name, channel, city, state, region_id, status, is_deleted)
- dim_calendar(date, fy_label, fy_quarter, year_month)
- fact_order_lines(order_line_id, order_id, order_date, fy_label, fy_quarter, year_month, outlet_id, region_id, warehouse_id, route_id, product_id, is_chilled, order_status, ordered_qty, delivered_qty, ordered_cases, delivered_cases, ordered_eaches, delivered_eaches, unit_price_inr, line_discount_pct, line_value_inr, short_reason_code, include_in_fill_rate, is_post_closure_order, is_post_discontinuation)
- fact_deliveries(delivery_id, order_id, outlet_id, region_id, warehouse_id, route_id, is_reefer, delivery_date, fy_label, fy_quarter, year_month, delay_minutes, delivery_status, temperature_excursion_flag, is_chilled_delivery, is_otif, is_late_2h)
- fact_returns(return_id, order_id, outlet_id, region_id, product_id, is_chilled, return_date, fy_label, fy_quarter, year_month, return_cases, return_eaches, return_reason_code, credit_note_value_inr, status, is_realized_leakage)
- fact_inventory_snapshots(snapshot_id, snapshot_date, fy_label, fy_quarter, year_month, warehouse_id, region_id, product_id, is_chilled, available_cases, days_to_expiry)
- ext_bazaarpulse_prices(listing_id, title, category, retailer, city, current_price_inr, mrp_inr, in_stock)
- ext_sku_price_matches(listing_id, product_id, sku_code, match_score)
- ext_freight_invoices(invoice_id, carrier_id, carrier_name, warehouse_id, region_id, fy_label, fy_quarter, year_month, total_cost_inr, status)

Business rules:
- Financial year runs April-March (Q1=Apr-Jun, Q2=Jul-Sep, Q3=Oct-Dec, Q4=Jan-Mar).
- Complete quarters have COUNT(DISTINCT year_month) = 3 (latest complete quarter is FY26-27 Q1; FY26-27 Q2 is incomplete spillover).
- Fill rate uses include_in_fill_rate = 1; exclude CLOSED/deleted/TST% outlets (o.status = 'ACTIVE' AND o.is_deleted = 0 AND o.outlet_code NOT LIKE 'TST%') when ranking outlets.
- OTIF requires delivery_status = 'DELIVERED' AND delay_minutes IS NOT NULL AND delay_minutes <= grace_minutes.
- Realized returns leakage uses is_realized_leakage = 1 (APPROVED credit notes only).
- Near-expiry inventory must filter to MAX(snapshot_date) to avoid 13x weekly snapshot double-counting.
- Freight cost per delivered case joins ext_freight_invoices and fact_order_lines at (warehouse_id, fy_label, fy_quarter) grain (use dim_warehouses.region_id as authoritative).
- Competitor price matches require match_score >= 0.75; use LEFT JOIN from top SKUs so unobserved SKUs are not dropped.
"""

_SUMMARY_PROMPT = (
    "You are a concise supply-chain analyst. Given the user's question and the SQL result rows, "
    "write a direct 1-3 sentence answer citing the exact numbers from the rows. "
    "Do not invent any numbers not present in the rows."
)

_FENCE_RE = re.compile(r"^```(?:sql)?\s*|\s*```$", re.IGNORECASE)


class OptionalLLMTranslator:
    """Translates natural-language questions to SQLite SQL and summarizes grounded results."""

    def __init__(self, timeout_s: float = 15.0) -> None:
        """Initialize translator with HTTP timeout and load .env if present."""
        load_dotenv_file()
        self._timeout_s = timeout_s

    @staticmethod
    def is_configured() -> bool:
        """Return True if OpenAI, Anthropic, or local Ollama is configured."""
        return bool(
            os.environ.get("OPENAI_API_KEY", "").strip()
            or os.environ.get("ANTHROPIC_API_KEY", "").strip()
            or os.environ.get("OLLAMA_MODEL", "").strip()
        )

    def translate(
        self, question: str, ctx_hint: str = "", schema_context: str = ""
    ) -> str | None:
        """Return a candidate SQL query for *question*, or None if unconfigured or on error."""
        user_msg = f"{question}\n\nActive UI context: {ctx_hint}" if ctx_hint else question
        system_prompt = schema_context.strip() or _SCHEMA_PROMPT
        raw = self._complete(system_prompt, user_msg, max_tokens=700)
        return self._clean_sql(raw)

    def translate_with_error_feedback(
        self,
        question: str,
        bad_sql: str,
        error_msg: str,
        ctx_hint: str = "",
        schema_context: str = "",
    ) -> str | None:
        """Retry SQL generation once with the exact SQLite/guardrail error feedback."""
        user_msg = (
            f"Question: {question}\n"
            + (f"Active UI context: {ctx_hint}\n" if ctx_hint else "")
            + f"Previous SQL failed:\n{bad_sql}\n\n"
            f"Error: {error_msg}\n\n"
            "Fix the SQL using only exact table/column names and values from the schema. "
            "Return ONLY a single valid SQLite SELECT or WITH query."
        )
        system_prompt = schema_context.strip() or _SCHEMA_PROMPT
        raw = self._complete(system_prompt, user_msg, max_tokens=700)
        return self._clean_sql(raw)

    def summarize(
        self,
        question: str,
        columns: list[str],
        rows: list[dict[str, Any]],
        sql_used: str,
    ) -> str | None:
        """Summarize grounded SQL result *rows* into a concise plain-English answer."""
        if not rows:
            return None
        preview = rows[:20]
        user_msg = (
            f"Question: {question}\n"
            f"Columns: {columns}\n"
            f"Row count returned: {len(rows)}\n"
            f"Sample rows (JSON): {json.dumps(preview, default=str)}"
        )
        raw = self._complete(_SUMMARY_PROMPT, user_msg, max_tokens=256)
        return raw.strip() if raw and raw.strip() else None

    def _complete(self, system_prompt: str, user_prompt: str, max_tokens: int) -> str | None:
        openai_key = os.environ.get("OPENAI_API_KEY", "").strip()
        if openai_key:
            return self._call_openai(system_prompt, user_prompt, openai_key, max_tokens)

        anthropic_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        if anthropic_key:
            return self._call_anthropic(system_prompt, user_prompt, anthropic_key, max_tokens)

        ollama_model = os.environ.get("OLLAMA_MODEL", "").strip()
        if ollama_model:
            return self._call_ollama(system_prompt, user_prompt, ollama_model)

        return None

    def _call_openai(
        self, system_prompt: str, user_prompt: str, api_key: str, max_tokens: int
    ) -> str | None:
        model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
        try:
            resp = httpx.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": model,
                    "temperature": 0,
                    "max_tokens": max_tokens,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                },
                timeout=self._timeout_s,
            )
            resp.raise_for_status()
            data: dict[str, Any] = resp.json()
            return str(data["choices"][0]["message"]["content"])
        except Exception as exc:
            logger.warning("OpenAI NL2SQL call failed: %s", type(exc).__name__)
            return None

    def _call_anthropic(
        self, system_prompt: str, user_prompt: str, api_key: str, max_tokens: int
    ) -> str | None:
        model = os.environ.get("ANTHROPIC_MODEL", "claude-3-5-haiku-latest")
        try:
            resp = httpx.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                },
                json={
                    "model": model,
                    "max_tokens": max_tokens,
                    "system": system_prompt,
                    "messages": [{"role": "user", "content": user_prompt}],
                },
                timeout=self._timeout_s,
            )
            resp.raise_for_status()
            data: dict[str, Any] = resp.json()
            return str(data["content"][0]["text"])
        except Exception as exc:
            logger.warning("Anthropic NL2SQL call failed: %s", type(exc).__name__)
            return None

    def _call_ollama(
        self, system_prompt: str, user_prompt: str, model: str
    ) -> str | None:
        base_url = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
        try:
            resp = httpx.post(
                f"{base_url}/api/chat",
                json={
                    "model": model,
                    "stream": False,
                    "options": {"temperature": 0},
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                },
                timeout=self._timeout_s,
            )
            resp.raise_for_status()
            data: dict[str, Any] = resp.json()
            return str(data["message"]["content"])
        except Exception as exc:
            logger.warning("Ollama NL2SQL call failed: %s", type(exc).__name__)
            return None

    @staticmethod
    def _clean_sql(raw: str | None) -> str | None:
        if not raw or not isinstance(raw, str):
            return None
        cleaned = _FENCE_RE.sub("", raw.strip()).strip()
        return cleaned or None
