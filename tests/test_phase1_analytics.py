"""Phase 1 verification test suite for the clean analytical data layer."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from src.core.config import Settings
from src.core.db import DatabaseManager
from src.core.domain import (
    compute_fy_label_and_quarter,
    convert_uom_to_cases_and_eaches,
    normalize_city,
)
from src.etl.analytics_builder import AnalyticsBuilder


@pytest.fixture(scope="module")
def analytics_db() -> sqlite3.Connection:
    """Provide a connection to data/analytics.db, building it if missing."""
    settings = Settings()
    db_path = Path(settings.analytics_db_path)
    if not db_path.exists():
        AnalyticsBuilder(settings).run()

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def test_core_domain_helpers() -> None:
    """Verify FY/quarter mapping, city normalization, and UOM conversion helpers."""
    assert compute_fy_label_and_quarter("2026-04-01") == ("FY26-27", "Q1", "2026-04")
    assert compute_fy_label_and_quarter("2026-03-31") == ("FY25-26", "Q4", "2026-03")
    assert compute_fy_label_and_quarter("2025-04-15") == ("FY25-26", "Q1", "2025-04")
    assert compute_fy_label_and_quarter("2025-07-01") == ("FY25-26", "Q2", "2025-07")
    assert compute_fy_label_and_quarter("2025-10-15") == ("FY25-26", "Q3", "2025-10")
    assert compute_fy_label_and_quarter("2026-01-10") == ("FY25-26", "Q4", "2026-01")

    assert normalize_city("Bangalore") == "Bengaluru"
    assert normalize_city("New Delhi") == "Delhi"
    assert normalize_city("Bengaluru") == "Bengaluru"
    assert normalize_city("Delhi") == "Delhi"
    assert normalize_city("Mumbai") == "Mumbai"

    cases, eaches = convert_uom_to_cases_and_eaches(2, "CASE", 12)
    assert cases == pytest.approx(2.0)
    assert eaches == pytest.approx(24.0)

    cases, eaches = convert_uom_to_cases_and_eaches(6, "EACH", 12)
    assert cases == pytest.approx(0.5)
    assert eaches == pytest.approx(6.0)


def test_dim_outlets_cleaned(analytics_db: sqlite3.Connection) -> None:
    """Verify test/deleted outlets are excluded and city names are normalized."""
    total_outlets = analytics_db.execute("SELECT COUNT(*) FROM dim_outlets").fetchone()[0]
    assert total_outlets > 0

    test_outlets = analytics_db.execute(
        "SELECT COUNT(*) FROM dim_outlets WHERE outlet_code LIKE 'TST%'"
    ).fetchone()[0]
    assert test_outlets == 0

    deleted_outlets = analytics_db.execute(
        "SELECT COUNT(*) FROM dim_outlets WHERE is_deleted = 1"
    ).fetchone()[0]
    assert deleted_outlets == 0

    unnormalized_cities = analytics_db.execute(
        "SELECT COUNT(*) FROM dim_outlets WHERE city IN ('Bangalore', 'New Delhi')"
    ).fetchone()[0]
    assert unnormalized_cities == 0


def test_fact_order_lines_uom_parity(analytics_db: sqlite3.Connection) -> None:
    """Verify exact cases * case_pack_at_order == eaches parity on fact_order_lines."""
    total_lines = analytics_db.execute("SELECT COUNT(*) FROM fact_order_lines").fetchone()[0]
    assert total_lines > 0

    ordered_mismatches = analytics_db.execute(
        """
        SELECT COUNT(*)
        FROM fact_order_lines
        WHERE ABS(ordered_eaches - ordered_cases * case_pack_at_order) >= 1e-6
        """
    ).fetchone()[0]
    assert ordered_mismatches == 0

    delivered_mismatches = analytics_db.execute(
        """
        SELECT COUNT(*)
        FROM fact_order_lines
        WHERE ABS(delivered_eaches - delivered_cases * case_pack_at_order) >= 1e-6
        """
    ).fetchone()[0]
    assert delivered_mismatches == 0


def test_fact_returns_normalized(analytics_db: sqlite3.Connection) -> None:
    """Verify return quantities are non-negative and realized leakage matches APPROVED."""
    total_returns = analytics_db.execute("SELECT COUNT(*) FROM fact_returns").fetchone()[0]
    assert total_returns > 0

    negative_rows = analytics_db.execute(
        """
        SELECT COUNT(*)
        FROM fact_returns
        WHERE return_cases < 0 OR return_eaches < 0
        """
    ).fetchone()[0]
    assert negative_rows == 0

    leakage_mismatches = analytics_db.execute(
        """
        SELECT COUNT(*)
        FROM fact_returns
        WHERE (status = 'APPROVED' AND is_realized_leakage != 1)
           OR (status != 'APPROVED' AND is_realized_leakage != 0)
        """
    ).fetchone()[0]
    assert leakage_mismatches == 0


def test_fact_deliveries_chilled_and_otif(analytics_db: sqlite3.Connection) -> None:
    """Verify chilled delivery flag includes non-reefer routes and OTIF follows SLA."""
    total_deliveries = analytics_db.execute("SELECT COUNT(*) FROM fact_deliveries").fetchone()[0]
    assert total_deliveries > 0

    non_reefer_chilled = analytics_db.execute(
        """
        SELECT COUNT(*)
        FROM fact_deliveries
        WHERE is_chilled_delivery = 1 AND is_reefer = 0
        """
    ).fetchone()[0]
    assert non_reefer_chilled > 0

    otif_mismatches = analytics_db.execute(
        """
        SELECT COUNT(*)
        FROM fact_deliveries
        WHERE (delivery_status = 'DELIVERED' AND delay_minutes <= 0 AND is_otif != 1)
           OR ((delivery_status != 'DELIVERED' OR delay_minutes > 0 OR delay_minutes IS NULL) AND is_otif != 0)
        """
    ).fetchone()[0]
    assert otif_mismatches == 0


def test_dq_summary_populated(analytics_db: sqlite3.Connection) -> None:
    """Verify dq_summary contains all expected data-quality anomaly records."""
    rows = analytics_db.execute("SELECT * FROM dq_summary").fetchall()
    assert len(rows) > 0

    all_values = {val for row in rows for val in tuple(row)}
    expected_keys = (
        "excluded_test_outlets",
        "post_closure_orders",
        "post_discontinuation_lines",
        "negative_return_qty_rows",
        "non_reefer_chilled_excursions",
    )
    for key in expected_keys:
        assert key in all_values, f"Missing dq_summary entry for {key}"


def test_q1_kpis_computable(analytics_db: sqlite3.Connection) -> None:
    """Verify Q1 FY26-27 and Q1 FY25-26 Fill Rate and OTIF compute cleanly in (0, 1)."""
    quarters = (
        ("2026-04", "2026-05", "2026-06"),
        ("2025-04", "2025-05", "2025-06"),
    )
    for months in quarters:
        placeholders = ",".join("?" for _ in months)

        fill_rate = analytics_db.execute(
            f"""
            SELECT SUM(delivered_cases) * 1.0 / SUM(ordered_cases)
            FROM fact_order_lines
            WHERE include_in_fill_rate = 1
              AND year_month IN ({placeholders})
            """,
            months,
        ).fetchone()[0]
        assert fill_rate is not None
        assert 0.0 < fill_rate < 1.0

        otif = analytics_db.execute(
            f"""
            SELECT AVG(is_otif)
            FROM fact_deliveries
            WHERE year_month IN ({placeholders})
            """,
            months,
        ).fetchone()[0]
        assert otif is not None
        assert 0.0 < otif < 1.0


def test_dim_calendar_and_inventory_and_flags(analytics_db: sqlite3.Connection) -> None:
    """Verify calendar completeness, fill-rate exclusion flags, is_late_2h, and inventory."""
    cal_cnt = analytics_db.execute(
        "SELECT COUNT(*) FROM dim_calendar WHERE date BETWEEN '2025-01-01' AND '2026-06-30'"
    ).fetchone()[0]
    assert cal_cnt == 546

    bad_fill_flags = analytics_db.execute(
        """
        SELECT COUNT(*)
        FROM fact_order_lines
        WHERE (order_status IN ('CANCELLED', 'OPEN') OR is_post_closure_order = 1)
          AND include_in_fill_rate != 0
        """
    ).fetchone()[0]
    assert bad_fill_flags == 0

    bad_late = analytics_db.execute(
        """
        SELECT COUNT(*)
        FROM fact_deliveries
        WHERE (delay_minutes > 120 AND is_late_2h != 1)
           OR ((delay_minutes <= 120 OR delay_minutes IS NULL) AND is_late_2h != 0)
        """
    ).fetchone()[0]
    assert bad_late == 0

    inv_cnt = analytics_db.execute("SELECT COUNT(*) FROM fact_inventory_snapshots").fetchone()[0]
    assert inv_cnt > 0


def test_read_only_and_error_paths_and_idempotency() -> None:
    """Verify read-only DB enforcement, domain helper validation, and builder idempotency."""
    settings = Settings()
    ro_db = DatabaseManager(settings.source_db_path, read_only=True)
    with ro_db.connection() as conn:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("CREATE TABLE should_fail (id INTEGER)")

    with pytest.raises(ValueError):
        compute_fy_label_and_quarter("2026-04-01", fy_start_month=0)
    with pytest.raises(ValueError):
        convert_uom_to_cases_and_eaches(10, "CASE", 0)
    with pytest.raises(ValueError):
        convert_uom_to_cases_and_eaches(10, "BOX", 12)

    builder = AnalyticsBuilder(settings)
    first = builder.run()
    second = builder.run()
    assert first == second


def test_dim_routes_and_year_month_indexes(analytics_db: sqlite3.Connection) -> None:
    """Verify dim_routes table and year_month indexes exist and are populated."""
    route_cnt = analytics_db.execute("SELECT COUNT(*) FROM dim_routes").fetchone()[0]
    assert route_cnt == 140

    sample_route = analytics_db.execute(
        "SELECT route_id, route_code, route_name, vehicle_type, is_reefer FROM dim_routes LIMIT 1"
    ).fetchone()
    assert sample_route["route_code"].startswith("RT")

    indexes = {
        row[0]
        for row in analytics_db.execute(
            "SELECT name FROM sqlite_master WHERE type='index'"
        ).fetchall()
    }
    assert "idx_fd_year_month" in indexes
    assert "idx_fol_year_month" in indexes
