"""Partner Logistics Freight API ingestor with retry, checkpointing, and normalization."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from datetime import datetime, timezone
import json
import sqlite3
import time
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from src.core.config import Settings
from src.core.db import DatabaseManager
from src.core.domain import compute_fy_label_and_quarter
from src.etl.base import BaseIngestor

_IST = ZoneInfo("Asia/Kolkata")
_CHECKPOINT_SOURCE = "freight_invoices"


class FreightIngestor(BaseIngestor):
    """Ingests carriers and cursor-paginated freight invoices from the Partner API."""

    def __init__(
        self,
        settings: Settings | None = None,
        client: httpx.Client | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings = settings or Settings()
        self._db = DatabaseManager(self.settings.analytics_db_path, read_only=False)
        self._client = client
        self._sleep_fn = sleep_fn
        self._ensure_tables()

    # ------------------------------------------------------------------
    # BaseIngestor interface
    # ------------------------------------------------------------------

    def is_cached(self) -> bool:
        """Return True if freight_invoices checkpoint is complete and rows exist."""
        with self._db.connection() as conn:
            cp = conn.execute(
                "SELECT completed FROM ext_ingest_checkpoints WHERE source_name = ?",
                (_CHECKPOINT_SOURCE,),
            ).fetchone()
            if cp is None or int(cp["completed"]) != 1:
                return False
            row = conn.execute("SELECT COUNT(*) AS cnt FROM ext_freight_invoices").fetchone()
            return bool(row is not None and int(row["cnt"]) > 0)

    def fetch(self) -> dict[str, Any]:
        """Fetch carriers and all remaining freight invoice pages from the Partner API."""
        client, owns_client = self._acquire_client()
        try:
            carriers = self._fetch_carriers(client)
            cursor = self._get_resume_cursor()
            invoices: list[dict[str, Any]] = []
            while True:
                page = self._fetch_invoice_page(client, cursor)
                invoices.extend(page.get("data", []))
                next_cursor = page.get("next_cursor")
                if not next_cursor:
                    break
                cursor = next_cursor
            return {"carriers": carriers, "invoices": invoices}
        finally:
            if owns_client:
                client.close()

    def normalize(self, raw_payload: Any) -> list[dict[str, Any]]:
        """Normalize raw freight invoice payloads into analytics-ready records."""
        if isinstance(raw_payload, dict):
            raw_items = raw_payload.get("invoices") or raw_payload.get("data") or []
        else:
            raw_items = list(raw_payload)

        warehouses, routes = self._load_dimension_lookups()
        return [
            self._normalize_invoice(item, warehouses, routes)
            for item in raw_items
        ]

    def persist(self, records: list[dict[str, Any]]) -> int:
        """Persist normalized freight invoice records and return row count written."""
        if not records:
            return 0
        with self._db.connection() as conn:
            self._upsert_invoices(conn, records)
        return len(records)

    def run(self, force: bool = False) -> dict[str, Any]:
        """Execute incremental checkpointed ingestion unless cached (or force=True)."""
        if not force and self.is_cached():
            return {"status": "cached", "carriers": 0, "invoices": 0}

        if force:
            self._reset_checkpoint()

        client, owns_client = self._acquire_client()
        try:
            carriers = self._fetch_carriers(client)
            with self._db.connection() as conn:
                self._upsert_carriers(conn, carriers)

            warehouses, routes = self._load_dimension_lookups()
            cursor = None if force else self._get_resume_cursor()
            total_invoices = 0

            while True:
                page = self._fetch_invoice_page(client, cursor)
                raw_items = page.get("data", [])
                normalized = [
                    self._normalize_invoice(item, warehouses, routes)
                    for item in raw_items
                ]
                next_cursor = page.get("next_cursor")
                completed = 1 if next_cursor is None else 0

                with self._db.connection() as conn:
                    self._upsert_invoices(conn, normalized)
                    self._save_checkpoint(conn, next_cursor, completed)

                total_invoices += len(normalized)
                if next_cursor is None:
                    break
                cursor = next_cursor

            return {
                "status": "ingested",
                "carriers": len(carriers),
                "invoices": total_invoices,
            }
        finally:
            if owns_client:
                client.close()

    # ------------------------------------------------------------------
    # HTTP & retry helpers
    # ------------------------------------------------------------------

    def _acquire_client(self) -> tuple[httpx.Client, bool]:
        if self._client is not None:
            return self._client, False
        client = httpx.Client(
            base_url=self.settings.partner_api_url,
            timeout=self.settings.http_timeout_s,
        )
        return client, True

    def _request_with_retry(
        self,
        client: httpx.Client,
        path: str,
        params: dict[str, Any] | None = None,
    ) -> httpx.Response:
        headers = {"X-API-Key": self.settings.partner_api_key}
        max_retries = self.settings.max_retries

        for attempt in range(max_retries + 1):
            try:
                resp = client.get(path, params=params, headers=headers)
            except httpx.HTTPError:
                if attempt >= max_retries:
                    raise
                self._sleep_fn(min(8.0, 0.5 * (2**attempt)))
                continue

            if resp.status_code == 429:
                if attempt >= max_retries:
                    resp.raise_for_status()
                raw_retry = resp.headers.get("Retry-After", "1")
                try:
                    retry_after = max(0.0, float(raw_retry))
                except ValueError:
                    retry_after = 1.0
                self._sleep_fn(retry_after)
                continue

            if resp.status_code == 503:
                if attempt >= max_retries:
                    resp.raise_for_status()
                self._sleep_fn(min(8.0, 0.5 * (2**attempt)))
                continue

            resp.raise_for_status()
            return resp

        raise RuntimeError(f"Exhausted retries requesting {path}")

    def _fetch_carriers(self, client: httpx.Client) -> list[dict[str, Any]]:
        resp = self._request_with_retry(client, "/v1/carriers")
        return list(resp.json().get("data", []))

    def _fetch_invoice_page(
        self, client: httpx.Client, cursor: str | None
    ) -> dict[str, Any]:
        params = {"cursor": cursor} if cursor is not None else None
        resp = self._request_with_retry(client, "/v1/freight_invoices", params=params)
        return dict(resp.json())

    # ------------------------------------------------------------------
    # Normalization helpers
    # ------------------------------------------------------------------

    def _load_dimension_lookups(
        self,
    ) -> tuple[dict[str, tuple[int, int]], dict[str, int]]:
        warehouses: dict[str, tuple[int, int]] = {}
        routes: dict[str, int] = {}
        with self._db.connection() as conn:
            for row in conn.execute(
                "SELECT warehouse_code, warehouse_id, region_id FROM dim_warehouses"
            ):
                if row["warehouse_code"]:
                    warehouses[str(row["warehouse_code"])] = (
                        int(row["warehouse_id"]),
                        int(row["region_id"]),
                    )
            for row in conn.execute("SELECT route_code, route_id FROM dim_routes"):
                if row["route_code"]:
                    routes[str(row["route_code"])] = int(row["route_id"])
        return warehouses, routes

    def _normalize_invoice(
        self,
        item: dict[str, Any],
        warehouses: dict[str, tuple[int, int]],
        routes: dict[str, int],
    ) -> dict[str, Any]:
        base_amount_inr = float(item["amount"]) / 100.0
        detention_charge_inr = float(item.get("detention_charge", 0)) / 100.0
        fuel_surcharge_pct = float(item.get("fuel_surcharge_pct", 0.0))
        total_cost_inr = round(
            base_amount_inr * (1.0 + fuel_surcharge_pct / 100.0) + detention_charge_inr,
            2,
        )

        created_at_utc = str(item["created_at_utc"])
        created_at_ist = self._utc_to_ist_iso(created_at_utc)

        service_date = str(item["service_date"])
        fy_label, fy_quarter, year_month = compute_fy_label_and_quarter(
            service_date, self.settings.fy_start_month
        )

        warehouse_code = item.get("warehouse_code")
        wh_info = warehouses.get(str(warehouse_code)) if warehouse_code else None
        warehouse_id = wh_info[0] if wh_info else None
        region_id = wh_info[1] if wh_info else None

        route_code = item.get("route_code")
        route_id = routes.get(str(route_code)) if route_code else None

        return {
            "invoice_id": str(item["invoice_id"]),
            "carrier_id": str(item["carrier_id"]),
            "carrier_name": str(item["carrier_name"]),
            "warehouse_code": warehouse_code,
            "warehouse_id": warehouse_id,
            "region_id": region_id,
            "route_code": route_code,
            "route_id": route_id,
            "invoice_date": str(item["invoice_date"]),
            "service_date": service_date,
            "fy_label": fy_label,
            "fy_quarter": fy_quarter,
            "year_month": year_month,
            "base_amount_inr": base_amount_inr,
            "currency": str(item.get("currency", "INR")),
            "fuel_surcharge_pct": fuel_surcharge_pct,
            "detention_charge_inr": detention_charge_inr,
            "total_cost_inr": total_cost_inr,
            "distance_km": float(item.get("distance_km", 0.0)),
            "weight_kg": float(item.get("weight_kg", 0.0)),
            "temperature_controlled": 1 if item.get("temperature_controlled") else 0,
            "status": str(item["status"]),
            "created_at_utc": created_at_utc,
            "created_at_ist": created_at_ist,
        }

    @staticmethod
    def _utc_to_ist_iso(utc_str: str) -> str:
        normalized = utc_str.replace("Z", "+00:00") if utc_str.endswith("Z") else utc_str
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(_IST).isoformat()

    # ------------------------------------------------------------------
    # SQLite schema & persistence helpers
    # ------------------------------------------------------------------

    def _ensure_tables(self) -> None:
        with self._db.connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS ext_carriers (
                    carrier_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    mode TEXT,
                    reefer_capable INTEGER,
                    sla_hours INTEGER,
                    regions_json TEXT
                );

                CREATE TABLE IF NOT EXISTS ext_freight_invoices (
                    invoice_id TEXT PRIMARY KEY,
                    carrier_id TEXT NOT NULL,
                    carrier_name TEXT NOT NULL,
                    warehouse_code TEXT,
                    warehouse_id INTEGER,
                    region_id INTEGER,
                    route_code TEXT,
                    route_id INTEGER,
                    invoice_date TEXT,
                    service_date TEXT,
                    fy_label TEXT,
                    fy_quarter TEXT,
                    year_month TEXT,
                    base_amount_inr REAL NOT NULL,
                    currency TEXT,
                    fuel_surcharge_pct REAL,
                    detention_charge_inr REAL,
                    total_cost_inr REAL NOT NULL,
                    distance_km REAL,
                    weight_kg REAL,
                    temperature_controlled INTEGER,
                    status TEXT NOT NULL,
                    created_at_utc TEXT,
                    created_at_ist TEXT
                );

                CREATE TABLE IF NOT EXISTS ext_ingest_checkpoints (
                    source_name TEXT PRIMARY KEY,
                    next_cursor TEXT,
                    completed INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_ext_fi_fy
                    ON ext_freight_invoices (fy_label, fy_quarter);
                CREATE INDEX IF NOT EXISTS idx_ext_fi_wh
                    ON ext_freight_invoices (warehouse_id);
                CREATE INDEX IF NOT EXISTS idx_ext_fi_reg
                    ON ext_freight_invoices (region_id);
                CREATE INDEX IF NOT EXISTS idx_ext_fi_carrier
                    ON ext_freight_invoices (carrier_id);
                """
            )

    def _get_resume_cursor(self) -> str | None:
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT next_cursor, completed FROM ext_ingest_checkpoints WHERE source_name = ?",
                (_CHECKPOINT_SOURCE,),
            ).fetchone()
            if row is not None and int(row["completed"]) == 0:
                return row["next_cursor"]
        return None

    def _reset_checkpoint(self) -> None:
        with self._db.connection() as conn:
            conn.execute(
                "DELETE FROM ext_ingest_checkpoints WHERE source_name = ?",
                (_CHECKPOINT_SOURCE,),
            )

    @staticmethod
    def _save_checkpoint(
        conn: sqlite3.Connection, next_cursor: str | None, completed: int
    ) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        conn.execute(
            """
            INSERT INTO ext_ingest_checkpoints (source_name, next_cursor, completed, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(source_name) DO UPDATE SET
                next_cursor = excluded.next_cursor,
                completed = excluded.completed,
                updated_at = excluded.updated_at
            """,
            (_CHECKPOINT_SOURCE, next_cursor, completed, now_iso),
        )

    @staticmethod
    def _upsert_carriers(
        conn: sqlite3.Connection, carriers: list[dict[str, Any]]
    ) -> None:
        if not carriers:
            return
        rows = [
            (
                str(c["carrier_id"]),
                str(c["name"]),
                c.get("mode"),
                1 if c.get("reefer_capable") else 0,
                int(c["sla_hours"]) if c.get("sla_hours") is not None else None,
                json.dumps(c.get("regions", [])),
            )
            for c in carriers
        ]
        conn.executemany(
            """
            INSERT INTO ext_carriers (
                carrier_id, name, mode, reefer_capable, sla_hours, regions_json
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(carrier_id) DO UPDATE SET
                name = excluded.name,
                mode = excluded.mode,
                reefer_capable = excluded.reefer_capable,
                sla_hours = excluded.sla_hours,
                regions_json = excluded.regions_json
            """,
            rows,
        )

    @staticmethod
    def _upsert_invoices(
        conn: sqlite3.Connection, records: list[dict[str, Any]]
    ) -> None:
        if not records:
            return
        conn.executemany(
            """
            INSERT OR REPLACE INTO ext_freight_invoices (
                invoice_id, carrier_id, carrier_name,
                warehouse_code, warehouse_id, region_id,
                route_code, route_id,
                invoice_date, service_date, fy_label, fy_quarter, year_month,
                base_amount_inr, currency, fuel_surcharge_pct,
                detention_charge_inr, total_cost_inr,
                distance_km, weight_kg, temperature_controlled, status,
                created_at_utc, created_at_ist
            ) VALUES (
                :invoice_id, :carrier_id, :carrier_name,
                :warehouse_code, :warehouse_id, :region_id,
                :route_code, :route_id,
                :invoice_date, :service_date, :fy_label, :fy_quarter, :year_month,
                :base_amount_inr, :currency, :fuel_surcharge_pct,
                :detention_charge_inr, :total_cost_inr,
                :distance_km, :weight_kg, :temperature_controlled, :status,
                :created_at_utc, :created_at_ist
            )
            """,
            records,
        )


def main() -> None:
    """CLI entrypoint for Partner Freight API ingestion."""
    parser = argparse.ArgumentParser(description="Ingest Partner Freight API data.")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ignore cached completion state and re-ingest from the beginning.",
    )
    args = parser.parse_args()
    summary = FreightIngestor(Settings()).run(force=args.force)
    print("Freight ingest complete:", summary)


if __name__ == "__main__":
    main()
