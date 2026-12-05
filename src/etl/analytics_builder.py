"""Analytical SQLite database builder transforming operational data into analytics.db."""

from __future__ import annotations

import os
import sqlite3
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from src.core.config import Settings
from src.core.db import DatabaseManager
from src.core.domain import (
    compute_fy_label_and_quarter,
    convert_uom_to_cases_and_eaches,
    normalize_city,
)
from src.etl.base import BaseBuilder


def _parse_iso_date(value: str | None) -> str | None:
    """Extract YYYY-MM-DD from an ISO date or datetime string."""
    if not value:
        return None
    return value[:10]


def _generate_date_range(start_iso: str, end_iso: str) -> set[str]:
    """Return all YYYY-MM-DD strings between start_iso and end_iso inclusive."""
    start = date.fromisoformat(start_iso)
    end = date.fromisoformat(end_iso)
    days = (end - start).days
    return {(start + timedelta(days=offset)).isoformat() for offset in range(days + 1)}


class AnalyticsBuilder(BaseBuilder):
    """Builds the clean analytical database (data/analytics.db) from kestrel_ops.db."""

    CALENDAR_START = "2025-01-01"
    CALENDAR_END = "2026-06-30"

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings()
        self._source_db = DatabaseManager(self.settings.source_db_path, read_only=True)
        self._raw: dict[str, list[tuple[Any, ...]]] = {}
        self._col_maps: dict[str, dict[str, int]] = {}
        self._transformed: dict[str, list[tuple[Any, ...]]] = {}
        self._dq_rows: list[tuple[str, str, int, str]] = []

    def extract(self) -> None:
        """Read all required operational tables from kestrel_ops.db in read-only mode."""
        self._raw = {}
        self._col_maps = {}
        table_queries = {
            "regions": "SELECT region_id, region_code, region_name, regional_manager, hq_city, active_from, status FROM regions",
            "warehouses": "SELECT warehouse_id, warehouse_code, warehouse_name, city, region_id, address_line, pincode, capacity_pallets, chilled_capacity_pallets, dock_count, opened_date, manager_name, shift_pattern, temp_monitoring, wms_version, status FROM warehouses",
            "routes": "SELECT route_id, route_code, route_name, warehouse_id, planned_stops, planned_km, vehicle_type, is_reefer, cost_per_km, shift, service_frequency, active_from, active_to, status, region_id FROM routes",
            "outlets": "SELECT outlet_id, outlet_code, outlet_name, legal_name, channel, outlet_format, city, state, region_id, pincode, latitude, longitude, route_id, salesperson_id, onboarded_date, credit_limit_inr, credit_terms_days, gst_number, storage_type, chiller_available, avg_monthly_footfall, contact_name, contact_phone, contact_email, last_audit_date, risk_flag, status, closed_date, is_deleted, created_at, updated_at FROM outlets",
            "products": "SELECT product_id, sku_code, product_name, brand, category, subcategory, pack_size_value, pack_size_uom, case_pack, mrp_inr, list_price_inr, gst_rate_pct, hsn_code, shelf_life_days, storage_temp_band, is_chilled, abc_class, min_order_qty_cases, unit_weight_grams, barcode_ean13, launch_date, discontinued_date, supplier_name, status, created_at, updated_at FROM products",
            "orders": "SELECT * FROM orders",
            "order_lines": "SELECT * FROM order_lines",
            "deliveries": "SELECT * FROM deliveries",
            "returns_credit_notes": "SELECT * FROM returns_credit_notes",
            "inventory_snapshots": "SELECT * FROM inventory_snapshots",
        }
        with self._source_db.connection() as conn:
            cur = conn.cursor()
            for table, query in table_queries.items():
                cur.execute(query)
                self._col_maps[table] = {
                    desc[0]: idx for idx, desc in enumerate(cur.description)
                }
                self._raw[table] = cur.fetchall()

    def transform(self) -> None:
        """Clean dimensions, build calendar, compute fact tables, and record DQ audits."""
        self._transformed = {}
        self._dq_rows = []
        self._transformed["dim_regions"] = list(self._raw["regions"])
        self._transformed["dim_warehouses"] = list(self._raw["warehouses"])
        self._transformed["dim_routes"] = list(self._raw["routes"])
        self._transformed["dim_products"] = list(self._raw["products"])

        outlets_meta = self._transform_outlets()
        products_meta = self._index_products()
        warehouses_meta = self._index_warehouses()
        routes_meta = self._index_routes()

        calendar_lookup = self._transform_calendar()
        orders_meta = self._transform_order_lines(
            outlets_meta, products_meta, calendar_lookup
        )
        chilled_orders = orders_meta["chilled_orders"]
        valid_orders = orders_meta["valid_orders"]

        self._transform_deliveries(
            routes_meta, valid_orders, chilled_orders, calendar_lookup
        )
        self._transform_returns(
            outlets_meta, products_meta, calendar_lookup
        )
        self._transform_inventory_snapshots(
            products_meta, warehouses_meta, calendar_lookup
        )

    def load(self) -> None:
        """Atomically write transformed tables and indexes to analytics.db."""
        target_path = Path(self.settings.analytics_db_path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target_path.with_name(f"{target_path.stem}.tmp{target_path.suffix}")
        self._cleanup_sqlite_files(tmp_path)

        tmp_db = DatabaseManager(tmp_path, read_only=False)
        with tmp_db.connection() as conn:
            self._create_schema(conn)
            self._insert_all(conn)
            self._create_indexes(conn)
            conn.commit()
            self._preserve_ext_tables(conn, target_path)
            conn.commit()
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            conn.execute("PRAGMA journal_mode = DELETE;")

        os.replace(tmp_path, target_path)
        self._cleanup_sqlite_files(tmp_path)

    def verify(self) -> dict[str, Any]:
        """Verify row counts and key data-quality invariants on analytics.db."""
        target_db = DatabaseManager(self.settings.analytics_db_path, read_only=True)
        with target_db.connection() as conn:
            cur = conn.cursor()
            counts = {
                table: cur.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in (
                    "dim_regions",
                    "dim_warehouses",
                    "dim_routes",
                    "dim_outlets",
                    "dim_products",
                    "dim_calendar",
                    "fact_order_lines",
                    "fact_deliveries",
                    "fact_returns",
                    "fact_inventory_snapshots",
                    "dq_summary",
                )
            }
            bad_outlets = cur.execute(
                "SELECT COUNT(*) FROM dim_outlets "
                "WHERE outlet_code LIKE 'TST%' OR is_deleted = 1"
            ).fetchone()[0]
            bad_cities = cur.execute(
                "SELECT COUNT(*) FROM dim_outlets "
                "WHERE city IN ('Bangalore', 'New Delhi')"
            ).fetchone()[0]

        if bad_outlets != 0:
            raise AssertionError(f"Found {bad_outlets} excluded outlets in dim_outlets.")
        if bad_cities != 0:
            raise AssertionError(f"Found {bad_cities} unnormalized cities in dim_outlets.")

        return {"table_counts": counts, "dq_rows": len(self._dq_rows)}

    # ------------------------------------------------------------------
    # Transformation helpers
    # ------------------------------------------------------------------

    def _transform_outlets(self) -> dict[int, dict[str, Any]]:
        c = self._col_maps["outlets"]
        rows = self._raw["outlets"]

        excluded_test = 0
        excluded_deleted = 0
        valid_rows: list[tuple[Any, ...]] = []
        gst_counts: Counter[str] = Counter()

        for row in rows:
            code = row[c["outlet_code"]] or ""
            is_deleted = row[c["is_deleted"]] or 0
            if code.startswith("TST"):
                excluded_test += 1
                continue
            if is_deleted == 1:
                excluded_deleted += 1
                continue
            gst = row[c["gst_number"]]
            if gst:
                gst_counts[gst] += 1
            valid_rows.append(row)

        dim_outlets: list[tuple[Any, ...]] = []
        outlets_meta: dict[int, dict[str, Any]] = {}
        dup_gst_outlets = 0

        for row in valid_rows:
            norm_city = normalize_city(
                row[c["city"]], self.settings.city_normalization_map
            )
            gst = row[c["gst_number"]]
            is_gst_dup = 1 if (gst and gst_counts[gst] > 1) else 0
            if is_gst_dup:
                dup_gst_outlets += 1

            dim_outlets.append((*row[: c["city"]], norm_city, *row[c["city"] + 1 :], is_gst_dup))
            outlets_meta[row[c["outlet_id"]]] = {
                "region_id": row[c["region_id"]],
                "closed_date": row[c["closed_date"]],
            }

        self._transformed["dim_outlets"] = dim_outlets
        self._dq_rows.extend(
            [
                (
                    "excluded_test_outlets",
                    "Test outlets (outlet_code LIKE 'TST%') excluded from dim_outlets",
                    excluded_test,
                    "KP-2377: test/migration outlets removed",
                ),
                (
                    "excluded_deleted_outlets",
                    "Soft-deleted outlets (is_deleted = 1) excluded from dim_outlets",
                    excluded_deleted,
                    "Soft-deleted records filtered out",
                ),
                (
                    "duplicate_gst_outlets",
                    "Active/valid outlets sharing a non-null gst_number (>1 occurrence)",
                    dup_gst_outlets,
                    "KP-2211: flagged via dim_outlets.is_gst_duplicate",
                ),
            ]
        )
        return outlets_meta

    def _index_products(self) -> dict[int, dict[str, Any]]:
        c = self._col_maps["products"]
        return {
            row[c["product_id"]]: {
                "is_chilled": int(row[c["is_chilled"]] or 0),
                "case_pack": int(row[c["case_pack"]] or 1),
                "discontinued_date": row[c["discontinued_date"]],
            }
            for row in self._raw["products"]
        }

    def _index_warehouses(self) -> dict[int, dict[str, Any]]:
        c = self._col_maps["warehouses"]
        return {
            row[c["warehouse_id"]]: {"region_id": row[c["region_id"]]}
            for row in self._raw["warehouses"]
        }

    def _index_routes(self) -> dict[int, dict[str, Any]]:
        c = self._col_maps["routes"]
        return {
            row[c["route_id"]]: {
                "is_reefer": int(row[c["is_reefer"]] or 0),
                "vehicle_type": row[c["vehicle_type"]],
                "region_id": row[c["region_id"]],
            }
            for row in self._raw["routes"]
        }

    def _transform_calendar(self) -> dict[str, tuple[str, str, str]]:
        dates = _generate_date_range(self.CALENDAR_START, self.CALENDAR_END)

        oc = self._col_maps["orders"]
        for row in self._raw["orders"]:
            d = _parse_iso_date(row[oc["order_date"]])
            if d:
                dates.add(d)

        dc = self._col_maps["deliveries"]
        for row in self._raw["deliveries"]:
            d = _parse_iso_date(row[dc["dispatch_datetime"]]) or _parse_iso_date(
                row[dc["planned_arrival"]]
            )
            if d:
                dates.add(d)

        rc = self._col_maps["returns_credit_notes"]
        for row in self._raw["returns_credit_notes"]:
            d = _parse_iso_date(row[rc["return_date"]])
            if d:
                dates.add(d)

        ic = self._col_maps["inventory_snapshots"]
        for row in self._raw["inventory_snapshots"]:
            d = _parse_iso_date(row[ic["snapshot_date"]])
            if d:
                dates.add(d)

        cal_rows: list[tuple[str, str, str, str]] = []
        lookup: dict[str, tuple[str, str, str]] = {}
        for d in sorted(dates):
            fy_label, fy_quarter, year_month = compute_fy_label_and_quarter(
                d, fy_start_month=self.settings.fy_start_month
            )
            cal_rows.append((d, fy_label, fy_quarter, year_month))
            lookup[d] = (fy_label, fy_quarter, year_month)

        self._transformed["dim_calendar"] = cal_rows
        return lookup

    def _transform_order_lines(
        self,
        outlets_meta: dict[int, dict[str, Any]],
        products_meta: dict[int, dict[str, Any]],
        calendar_lookup: dict[str, tuple[str, str, str]],
    ) -> dict[str, Any]:
        oc = self._col_maps["orders"]
        lc = self._col_maps["order_lines"]

        valid_orders: dict[int, tuple[Any, ...]] = {}
        for row in self._raw["orders"]:
            outlet_id = row[oc["outlet_id"]]
            if outlet_id in outlets_meta:
                valid_orders[row[oc["order_id"]]] = row

        fact_rows: list[tuple[Any, ...]] = []
        chilled_orders: set[int] = set()
        post_closure_order_ids: set[int] = set()
        post_closure_lines = 0
        post_disc_lines = 0

        for line in self._raw["order_lines"]:
            order_id = line[lc["order_id"]]
            order = valid_orders.get(order_id)
            if order is None:
                continue

            product_id = line[lc["product_id"]]
            prod = products_meta.get(product_id)
            if prod is None:
                continue

            order_date = _parse_iso_date(order[oc["order_date"]])
            cal = calendar_lookup.get(order_date) if order_date else None
            if cal is None:
                continue
            fy_label, fy_quarter, year_month = cal

            outlet_id = order[oc["outlet_id"]]
            closed_date = outlets_meta[outlet_id]["closed_date"]
            disc_date = prod["discontinued_date"]

            if prod["is_chilled"] == 1:
                chilled_orders.add(order_id)

            case_pack = int(line[lc["case_pack_at_order"]] or prod["case_pack"])
            qty_uom = line[lc["qty_uom"]]
            ordered_qty = float(line[lc["ordered_qty"]] or 0.0)
            delivered_qty = float(line[lc["delivered_qty"]] or 0.0)

            ordered_cases, ordered_eaches = convert_uom_to_cases_and_eaches(
                ordered_qty, qty_uom, case_pack
            )
            delivered_cases, delivered_eaches = convert_uom_to_cases_and_eaches(
                delivered_qty, qty_uom, case_pack
            )

            order_status = order[oc["order_status"]]
            is_post_closure = (
                1 if (closed_date is not None and order_date > closed_date) else 0
            )
            include_in_fill_rate = (
                0 if (order_status in ("CANCELLED", "OPEN") or is_post_closure == 1) else 1
            )
            is_post_disc = (
                1 if (disc_date is not None and order_date > disc_date) else 0
            )

            if is_post_closure:
                post_closure_order_ids.add(order_id)
                post_closure_lines += 1
            if is_post_disc:
                post_disc_lines += 1

            fact_rows.append(
                (
                    line[lc["order_line_id"]],
                    order_id,
                    order[oc["order_number"]],
                    order_date,
                    fy_label,
                    fy_quarter,
                    year_month,
                    outlet_id,
                    order[oc["region_id"]],
                    order[oc["warehouse_id"]],
                    order[oc["route_id"]],
                    order[oc["salesperson_id"]],
                    order[oc["channel"]],
                    product_id,
                    prod["is_chilled"],
                    order_status,
                    order[oc["source_system"]],
                    order[oc["promo_code"]],
                    qty_uom,
                    case_pack,
                    ordered_qty,
                    float(line[lc["allocated_qty"]] or 0.0),
                    delivered_qty,
                    ordered_cases,
                    delivered_cases,
                    ordered_eaches,
                    delivered_eaches,
                    float(line[lc["unit_price_inr"]] or 0.0),
                    float(line[lc["line_discount_pct"]] or 0.0),
                    float(line[lc["line_value_inr"]] or 0.0),
                    float(line[lc["gst_rate_pct"]] or 0.0),
                    line[lc["short_reason_code"]],
                    int(line[lc["substitution_flag"]] or 0),
                    include_in_fill_rate,
                    is_post_closure,
                    is_post_disc,
                )
            )

        self._transformed["fact_order_lines"] = fact_rows
        self._dq_rows.extend(
            [
                (
                    "post_closure_orders",
                    "Orders placed after outlet closed_date",
                    len(post_closure_order_ids),
                    f"Spans {post_closure_lines} order lines",
                ),
                (
                    "post_discontinuation_lines",
                    "Order lines placed after product discontinued_date",
                    post_disc_lines,
                    "Flagged via fact_order_lines.is_post_discontinuation",
                ),
            ]
        )
        return {"valid_orders": valid_orders, "chilled_orders": chilled_orders}

    def _transform_deliveries(
        self,
        routes_meta: dict[int, dict[str, Any]],
        valid_orders: dict[int, tuple[Any, ...]],
        chilled_orders: set[int],
        calendar_lookup: dict[str, tuple[str, str, str]],
    ) -> None:
        dc = self._col_maps["deliveries"]
        oc = self._col_maps["orders"]

        fact_rows: list[tuple[Any, ...]] = []
        non_reefer_chilled_excursions = 0
        non_reefer_chilled_total = 0

        for row in self._raw["deliveries"]:
            order_id = row[dc["order_id"]]
            order = valid_orders.get(order_id)
            if order is None:
                continue

            route_id = row[dc["route_id"]]
            route = routes_meta.get(route_id, {"is_reefer": 0, "vehicle_type": None})

            delivery_date = _parse_iso_date(row[dc["dispatch_datetime"]]) or _parse_iso_date(
                row[dc["planned_arrival"]]
            )
            if not delivery_date or delivery_date not in calendar_lookup:
                continue
            fy_label, fy_quarter, year_month = calendar_lookup[delivery_date]

            has_chilled_sku = 1 if order_id in chilled_orders else 0
            is_reefer = route["is_reefer"]
            temp_excursion = int(row[dc["temperature_excursion_flag"]] or 0)

            if has_chilled_sku == 1 and is_reefer == 0:
                non_reefer_chilled_total += 1
                if temp_excursion == 1:
                    non_reefer_chilled_excursions += 1

            delivery_status = row[dc["delivery_status"]]
            raw_delay = row[dc["delay_minutes"]]
            delay_minutes = int(raw_delay) if raw_delay is not None else None
            is_otif = (
                1
                if (
                    delivery_status == "DELIVERED"
                    and delay_minutes is not None
                    and delay_minutes <= self.settings.otif_max_delay_minutes
                )
                else 0
            )
            is_late_2h = (
                1
                if (delay_minutes is not None and delay_minutes > self.settings.late_threshold_minutes)
                else 0
            )

            fact_rows.append(
                (
                    row[dc["delivery_id"]],
                    order_id,
                    row[dc["delivery_note_number"]],
                    order[oc["outlet_id"]],
                    order[oc["region_id"]],
                    row[dc["warehouse_id"]],
                    route_id,
                    is_reefer,
                    route["vehicle_type"],
                    delivery_date,
                    fy_label,
                    fy_quarter,
                    year_month,
                    row[dc["dispatch_datetime"]],
                    row[dc["planned_arrival"]],
                    row[dc["actual_arrival"]],
                    row[dc["telematics_vendor"]],
                    delay_minutes,
                    float(row[dc["distance_km"]] or 0.0),
                    delivery_status,
                    int(row[dc["pod_captured"]] or 0),
                    temp_excursion,
                    row[dc["max_temp_celsius"]],
                    int(row[dc["returned_cases"]] or 0),
                    row[dc["failure_reason_code"]],
                    float(row[dc["fuel_cost_inr"]] or 0.0),
                    has_chilled_sku,
                    has_chilled_sku,
                    is_otif,
                    is_late_2h,
                )
            )

        self._transformed["fact_deliveries"] = fact_rows
        self._dq_rows.append(
            (
                "non_reefer_chilled_excursions",
                "Chilled-SKU deliveries on non-reefer routes with temperature excursion",
                non_reefer_chilled_excursions,
                f"Total chilled deliveries on non-reefer routes: {non_reefer_chilled_total}",
            )
        )

    def _transform_returns(
        self,
        outlets_meta: dict[int, dict[str, Any]],
        products_meta: dict[int, dict[str, Any]],
        calendar_lookup: dict[str, tuple[str, str, str]],
    ) -> None:
        rc = self._col_maps["returns_credit_notes"]

        fact_rows: list[tuple[Any, ...]] = []
        negative_qty_rows = 0
        rejected_or_pending_rows = 0

        for row in self._raw["returns_credit_notes"]:
            outlet_id = row[rc["outlet_id"]]
            if outlet_id not in outlets_meta:
                continue
            product_id = row[rc["product_id"]]
            prod = products_meta.get(product_id)
            if prod is None:
                continue
            return_date = _parse_iso_date(row[rc["return_date"]])
            if not return_date or return_date not in calendar_lookup:
                continue

            raw_qty = float(row[rc["return_qty"]] or 0.0)
            status = row[rc["status"]]
            if raw_qty < 0:
                negative_qty_rows += 1
            if status in ("REJECTED", "PENDING"):
                rejected_or_pending_rows += 1

            fy_label, fy_quarter, year_month = calendar_lookup[return_date]
            abs_qty = abs(raw_qty)
            qty_uom = row[rc["qty_uom"]]
            case_pack = prod["case_pack"]
            return_cases, return_eaches = convert_uom_to_cases_and_eaches(
                abs_qty, qty_uom, case_pack
            )
            is_realized_leakage = 1 if status == "APPROVED" else 0

            fact_rows.append(
                (
                    row[rc["return_id"]],
                    row[rc["credit_note_number"]],
                    row[rc["order_id"]],
                    row[rc["order_line_id"]],
                    outlet_id,
                    outlets_meta[outlet_id]["region_id"],
                    product_id,
                    prod["is_chilled"],
                    return_date,
                    fy_label,
                    fy_quarter,
                    year_month,
                    raw_qty,
                    qty_uom,
                    case_pack,
                    return_cases,
                    return_eaches,
                    row[rc["return_reason_code"]],
                    float(row[rc["credit_note_value_inr"]] or 0.0),
                    row[rc["disposition"]],
                    status,
                    is_realized_leakage,
                )
            )

        self._transformed["fact_returns"] = fact_rows
        self._dq_rows.extend(
            [
                (
                    "negative_return_qty_rows",
                    "Return credit notes with negative return_qty in source",
                    negative_qty_rows,
                    "KP-2402: normalized via ABS(return_qty)",
                ),
                (
                    "rejected_or_pending_returns",
                    "Return credit notes with status IN ('REJECTED', 'PENDING')",
                    rejected_or_pending_rows,
                    "Excluded from realized leakage (is_realized_leakage = 0)",
                ),
            ]
        )

    def _transform_inventory_snapshots(
        self,
        products_meta: dict[int, dict[str, Any]],
        warehouses_meta: dict[int, dict[str, Any]],
        calendar_lookup: dict[str, tuple[str, str, str]],
    ) -> None:
        ic = self._col_maps["inventory_snapshots"]
        fact_rows: list[tuple[Any, ...]] = []

        for row in self._raw["inventory_snapshots"]:
            snapshot_date = _parse_iso_date(row[ic["snapshot_date"]])
            if not snapshot_date or snapshot_date not in calendar_lookup:
                continue
            product_id = row[ic["product_id"]]
            prod = products_meta.get(product_id)
            warehouse_id = row[ic["warehouse_id"]]
            wh = warehouses_meta.get(warehouse_id)
            if prod is None or wh is None:
                continue

            fy_label, fy_quarter, year_month = calendar_lookup[snapshot_date]
            expiry_date = _parse_iso_date(row[ic["expiry_date"]])
            days_to_expiry: int | None = None
            if expiry_date:
                days_to_expiry = (
                    date.fromisoformat(expiry_date) - date.fromisoformat(snapshot_date)
                ).days

            fact_rows.append(
                (
                    row[ic["snapshot_id"]],
                    snapshot_date,
                    fy_label,
                    fy_quarter,
                    year_month,
                    warehouse_id,
                    wh["region_id"],
                    product_id,
                    prod["is_chilled"],
                    row[ic["batch_id"]],
                    int(row[ic["on_hand_cases"]] or 0),
                    int(row[ic["on_hand_eaches"]] or 0),
                    int(row[ic["allocated_cases"]] or 0),
                    int(row[ic["available_cases"]] or 0),
                    row[ic["days_of_cover"]],
                    expiry_date,
                    days_to_expiry,
                    row[ic["ageing_bucket"]],
                    int(row[ic["damaged_cases"]] or 0),
                    int(row[ic["blocked_cases"]] or 0),
                    row[ic["storage_temp_celsius"]],
                )
            )

        self._transformed["fact_inventory_snapshots"] = fact_rows

    # ------------------------------------------------------------------
    # SQLite schema, loading & cleanup helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _cleanup_sqlite_files(db_path: Path, keep_main: bool = False) -> None:
        suffixes = ["-wal", "-shm"] if keep_main else ["", "-wal", "-shm"]
        for suffix in suffixes:
            candidate = Path(f"{db_path}{suffix}")
            if candidate.exists():
                candidate.unlink()

    @staticmethod
    def _preserve_ext_tables(conn: sqlite3.Connection, target_path: Path) -> None:
        """Copy any existing ext_* tables and their indexes from target_path into conn."""
        if not target_path.exists():
            return
        conn.execute("ATTACH DATABASE ? AS prev_db", (str(target_path),))
        try:
            ext_tables = conn.execute(
                "SELECT name, sql FROM prev_db.sqlite_master "
                "WHERE type = 'table' AND name LIKE 'ext\\_%' ESCAPE '\\' AND sql IS NOT NULL"
            ).fetchall()
            if not ext_tables:
                return
            for row in ext_tables:
                table_name = str(row["name"]).replace('"', '""')
                conn.execute(row["sql"])
                conn.execute(
                    f'INSERT INTO "{table_name}" SELECT * FROM prev_db."{table_name}"'
                )
            ext_indexes = conn.execute(
                "SELECT sql FROM prev_db.sqlite_master "
                "WHERE type = 'index' AND tbl_name LIKE 'ext\\_%' ESCAPE '\\' AND sql IS NOT NULL"
            ).fetchall()
            for row in ext_indexes:
                conn.execute(row["sql"])
            conn.commit()
        finally:
            conn.execute("DETACH DATABASE prev_db")

    def _create_schema(self, conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE dim_regions (
                region_id INTEGER PRIMARY KEY,
                region_code TEXT,
                region_name TEXT,
                regional_manager TEXT,
                hq_city TEXT,
                active_from TEXT,
                status TEXT
            );

            CREATE TABLE dim_warehouses (
                warehouse_id INTEGER PRIMARY KEY,
                warehouse_code TEXT,
                warehouse_name TEXT,
                city TEXT,
                region_id INTEGER,
                address_line TEXT,
                pincode TEXT,
                capacity_pallets INTEGER,
                chilled_capacity_pallets INTEGER,
                dock_count INTEGER,
                opened_date TEXT,
                manager_name TEXT,
                shift_pattern TEXT,
                temp_monitoring TEXT,
                wms_version TEXT,
                status TEXT
            );

            CREATE TABLE dim_routes (
                route_id INTEGER PRIMARY KEY,
                route_code TEXT,
                route_name TEXT,
                warehouse_id INTEGER,
                planned_stops INTEGER,
                planned_km REAL,
                vehicle_type TEXT,
                is_reefer INTEGER,
                cost_per_km REAL,
                shift TEXT,
                service_frequency TEXT,
                active_from TEXT,
                active_to TEXT,
                status TEXT,
                region_id INTEGER
            );

            CREATE TABLE dim_products (
                product_id INTEGER PRIMARY KEY,
                sku_code TEXT,
                product_name TEXT,
                brand TEXT,
                category TEXT,
                subcategory TEXT,
                pack_size_value REAL,
                pack_size_uom TEXT,
                case_pack INTEGER,
                mrp_inr REAL,
                list_price_inr REAL,
                gst_rate_pct REAL,
                hsn_code TEXT,
                shelf_life_days INTEGER,
                storage_temp_band TEXT,
                is_chilled INTEGER,
                abc_class TEXT,
                min_order_qty_cases INTEGER,
                unit_weight_grams REAL,
                barcode_ean13 TEXT,
                launch_date TEXT,
                discontinued_date TEXT,
                supplier_name TEXT,
                status TEXT,
                created_at TEXT,
                updated_at TEXT
            );

            CREATE TABLE dim_outlets (
                outlet_id INTEGER PRIMARY KEY,
                outlet_code TEXT,
                outlet_name TEXT,
                legal_name TEXT,
                channel TEXT,
                outlet_format TEXT,
                city TEXT,
                state TEXT,
                region_id INTEGER,
                pincode TEXT,
                latitude REAL,
                longitude REAL,
                route_id INTEGER,
                salesperson_id INTEGER,
                onboarded_date TEXT,
                credit_limit_inr REAL,
                credit_terms_days INTEGER,
                gst_number TEXT,
                storage_type TEXT,
                chiller_available INTEGER,
                avg_monthly_footfall INTEGER,
                contact_name TEXT,
                contact_phone TEXT,
                contact_email TEXT,
                last_audit_date TEXT,
                risk_flag TEXT,
                status TEXT,
                closed_date TEXT,
                is_deleted INTEGER,
                created_at TEXT,
                updated_at TEXT,
                is_gst_duplicate INTEGER
            );

            CREATE TABLE dim_calendar (
                date TEXT PRIMARY KEY,
                fy_label TEXT NOT NULL,
                fy_quarter TEXT NOT NULL,
                year_month TEXT NOT NULL
            );

            CREATE TABLE fact_order_lines (
                order_line_id INTEGER PRIMARY KEY,
                order_id INTEGER,
                order_number TEXT,
                order_date TEXT,
                fy_label TEXT,
                fy_quarter TEXT,
                year_month TEXT,
                outlet_id INTEGER,
                region_id INTEGER,
                warehouse_id INTEGER,
                route_id INTEGER,
                salesperson_id INTEGER,
                channel TEXT,
                product_id INTEGER,
                is_chilled INTEGER,
                order_status TEXT,
                source_system TEXT,
                promo_code TEXT,
                qty_uom TEXT,
                case_pack_at_order INTEGER,
                ordered_qty REAL,
                allocated_qty REAL,
                delivered_qty REAL,
                ordered_cases REAL,
                delivered_cases REAL,
                ordered_eaches REAL,
                delivered_eaches REAL,
                unit_price_inr REAL,
                line_discount_pct REAL,
                line_value_inr REAL,
                gst_rate_pct REAL,
                short_reason_code TEXT,
                substitution_flag INTEGER,
                include_in_fill_rate INTEGER,
                is_post_closure_order INTEGER,
                is_post_discontinuation INTEGER
            );

            CREATE TABLE fact_deliveries (
                delivery_id INTEGER PRIMARY KEY,
                order_id INTEGER,
                delivery_note_number TEXT,
                outlet_id INTEGER,
                region_id INTEGER,
                warehouse_id INTEGER,
                route_id INTEGER,
                is_reefer INTEGER,
                vehicle_type TEXT,
                delivery_date TEXT,
                fy_label TEXT,
                fy_quarter TEXT,
                year_month TEXT,
                dispatch_datetime TEXT,
                planned_arrival TEXT,
                actual_arrival TEXT,
                telematics_vendor TEXT,
                delay_minutes INTEGER,
                distance_km REAL,
                delivery_status TEXT,
                pod_captured INTEGER,
                temperature_excursion_flag INTEGER,
                max_temp_celsius REAL,
                returned_cases INTEGER,
                failure_reason_code TEXT,
                fuel_cost_inr REAL,
                has_chilled_sku INTEGER,
                is_chilled_delivery INTEGER,
                is_otif INTEGER,
                is_late_2h INTEGER
            );

            CREATE TABLE fact_returns (
                return_id INTEGER PRIMARY KEY,
                credit_note_number TEXT,
                order_id INTEGER,
                order_line_id INTEGER,
                outlet_id INTEGER,
                region_id INTEGER,
                product_id INTEGER,
                is_chilled INTEGER,
                return_date TEXT,
                fy_label TEXT,
                fy_quarter TEXT,
                year_month TEXT,
                return_qty REAL,
                qty_uom TEXT,
                case_pack INTEGER,
                return_cases REAL,
                return_eaches REAL,
                return_reason_code TEXT,
                credit_note_value_inr REAL,
                disposition TEXT,
                status TEXT,
                is_realized_leakage INTEGER
            );

            CREATE TABLE fact_inventory_snapshots (
                snapshot_id INTEGER PRIMARY KEY,
                snapshot_date TEXT,
                fy_label TEXT,
                fy_quarter TEXT,
                year_month TEXT,
                warehouse_id INTEGER,
                region_id INTEGER,
                product_id INTEGER,
                is_chilled INTEGER,
                batch_id TEXT,
                on_hand_cases INTEGER,
                on_hand_eaches INTEGER,
                allocated_cases INTEGER,
                available_cases INTEGER,
                days_of_cover REAL,
                expiry_date TEXT,
                days_to_expiry INTEGER,
                ageing_bucket TEXT,
                damaged_cases INTEGER,
                blocked_cases INTEGER,
                storage_temp_celsius REAL
            );

            CREATE TABLE dq_summary (
                anomaly_key TEXT PRIMARY KEY,
                description TEXT NOT NULL,
                record_count INTEGER NOT NULL,
                notes TEXT
            );
            """
        )

    def _insert_all(self, conn: sqlite3.Connection) -> None:
        insert_specs = (
            ("dim_regions", 7),
            ("dim_warehouses", 16),
            ("dim_routes", 15),
            ("dim_products", 26),
            ("dim_outlets", 32),
            ("dim_calendar", 4),
            ("fact_order_lines", 36),
            ("fact_deliveries", 30),
            ("fact_returns", 22),
            ("fact_inventory_snapshots", 21),
        )
        for table, ncols in insert_specs:
            placeholders = ", ".join("?" for _ in range(ncols))
            conn.executemany(
                f"INSERT INTO {table} VALUES ({placeholders})",
                self._transformed[table],
            )

        conn.executemany(
            "INSERT INTO dq_summary VALUES (?, ?, ?, ?)",
            self._dq_rows,
        )

    def _create_indexes(self, conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE INDEX idx_fol_fy ON fact_order_lines (fy_label, fy_quarter);
            CREATE INDEX idx_fol_year_month ON fact_order_lines (year_month);
            CREATE INDEX idx_fol_region ON fact_order_lines (region_id);
            CREATE INDEX idx_fol_warehouse ON fact_order_lines (warehouse_id);
            CREATE INDEX idx_fol_outlet ON fact_order_lines (outlet_id);
            CREATE INDEX idx_fol_product ON fact_order_lines (product_id);

            CREATE INDEX idx_fd_fy ON fact_deliveries (fy_label, fy_quarter);
            CREATE INDEX idx_fd_year_month ON fact_deliveries (year_month);
            CREATE INDEX idx_fd_region ON fact_deliveries (region_id);
            CREATE INDEX idx_fd_warehouse ON fact_deliveries (warehouse_id);
            CREATE INDEX idx_fd_outlet ON fact_deliveries (outlet_id);

            CREATE INDEX idx_fr_fy ON fact_returns (fy_label, fy_quarter);
            CREATE INDEX idx_fr_region ON fact_returns (region_id);
            CREATE INDEX idx_fr_outlet ON fact_returns (outlet_id);
            CREATE INDEX idx_fr_product ON fact_returns (product_id);

            CREATE INDEX idx_fis_fy ON fact_inventory_snapshots (fy_label, fy_quarter);
            CREATE INDEX idx_fis_region ON fact_inventory_snapshots (region_id);
            CREATE INDEX idx_fis_warehouse ON fact_inventory_snapshots (warehouse_id);
            CREATE INDEX idx_fis_product ON fact_inventory_snapshots (product_id);
            """
        )


if __name__ == "__main__":
    summary = AnalyticsBuilder(Settings()).run()
    print("Analytics build complete:", summary)
