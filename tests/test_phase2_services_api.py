"""Phase 2 TDD test suite for Domain Services and FastAPI endpoints."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.api.app import create_app
from src.core.config import Settings
from src.core.db import DatabaseManager
from src.services.base import BaseRepository, FilterContext
from src.services.cold_chain import ColdChainService
from src.services.dq_audit import DataQualityService
from src.services.leakage import LeakageService
from src.services.overview import OverviewService
from src.services.service_kpi import ServiceKPIService


@pytest.fixture(scope="module")
def repo() -> BaseRepository:
    """Provide a read-only BaseRepository connected to data/analytics.db."""
    settings = Settings()
    return BaseRepository(DatabaseManager(settings.analytics_db_path, read_only=True))


@pytest.fixture(scope="module")
def client() -> TestClient:
    """Provide a FastAPI TestClient for the Control Tower app."""
    app = create_app(Settings())
    return TestClient(app)


# ---------------------------------------------------------------------------
# Service-level unit tests
# ---------------------------------------------------------------------------


def test_filter_context_defaults() -> None:
    """FilterContext defaults to Q1 FY26-27, all regions, CASE UOM, 0m grace."""
    ctx = FilterContext()
    assert ctx.fy_label == "FY26-27"
    assert ctx.fy_quarter == "Q1"
    assert ctx.region_id is None
    assert ctx.uom == "CASE"
    assert ctx.otif_grace_minutes == 0


def test_service_kpi_otif_grace_sensitivity(repo: BaseRepository) -> None:
    """OTIF must increase when otif_grace_minutes increases from 0 to 30."""
    svc = ServiceKPIService(repo)
    strict = svc.get_summary(FilterContext(otif_grace_minutes=0))
    relaxed = svc.get_summary(FilterContext(otif_grace_minutes=30))
    assert 0.0 < strict.otif_pct < relaxed.otif_pct <= 100.0
    assert 0.0 < strict.fill_rate_pct < 100.0


def test_service_kpi_case_vs_each_reconciliation(repo: BaseRepository) -> None:
    """Case and Each fill rates are both computable and differ slightly due to mixed packs."""
    svc = ServiceKPIService(repo)
    case_res = svc.get_summary(FilterContext(uom="CASE"))
    each_res = svc.get_summary(FilterContext(uom="EACH"))
    assert case_res.uom == "CASE"
    assert each_res.uom == "EACH"
    assert case_res.ordered_qty != each_res.ordered_qty


def test_cold_chain_latest_snapshot_no_double_count(repo: BaseRepository) -> None:
    """Near-expiry inventory must use only MAX(snapshot_date), not sum all 13 weeks."""
    svc = ColdChainService(repo)
    res = svc.get_cold_chain(FilterContext(fy_label="FY26-27", fy_quarter="Q1"))
    assert res.snapshot_date == "2026-06-29"
    # Latest snapshot has ~87k near-expiry cases; summing 13 weeks would be >1.1M
    assert 0 < res.near_expiry_cases < 200_000
    assert res.excursion_rate_per_100 > 0.0
    assert sum(m.chilled_deliveries for m in res.monthly_trend) == res.chilled_deliveries
    assert sum(m.excursions for m in res.monthly_trend) == res.excursions

    # Region-filtered cold chain & RT06 count matches APPROVED-only count
    west_cc = svc.get_cold_chain(FilterContext(fy_label="FY26-27", fy_quarter="Q1", region_id=1))
    assert 0 < west_cc.chilled_deliveries < res.chilled_deliveries
    approved_rt06 = repo.fetch_one(
        """
        SELECT COUNT(*) AS cnt FROM fact_returns
        WHERE fy_label='FY26-27' AND fy_quarter='Q1'
          AND return_reason_code='RT06_COLD_CHAIN_BREACH' AND is_realized_leakage=1
        """
    )["cnt"]
    assert res.rt06_returns_count == approved_rt06


def test_leakage_dispatch_value_excludes_cancelled(repo: BaseRepository) -> None:
    """Dispatch value must reflect delivered lines only, and realized returns = APPROVED only."""
    svc = LeakageService(repo)
    res = svc.get_leakage(FilterContext(fy_label="FY26-27", fy_quarter="Q1"))
    assert res.dispatch_value_inr > 0.0
    assert res.approved_returns_inr > 0.0
    assert res.pending_or_rejected_returns_inr > 0.0
    assert 0.0 < res.returns_pct_of_dispatch < 20.0
    assert isinstance(res.freight_available, bool)
    assert abs(sum(c.approved_returns_inr for c in res.by_category) - res.approved_returns_inr) < 1.0
    assert len(res.by_reason) > 0
    assert all(r.returns_pct >= 0.0 for r in res.by_reason)

    west_lk = svc.get_leakage(FilterContext(fy_label="FY26-27", fy_quarter="Q1", region_id=1))
    assert 0.0 < west_lk.dispatch_value_inr < res.dispatch_value_inr


def test_overview_optional_yoy(repo: BaseRepository) -> None:
    """FY26-27 Q1 has YoY deltas vs FY25-26 Q1; FY25-26 Q1 has None YoY."""
    svc = OverviewService(
        ServiceKPIService(repo),
        ColdChainService(repo),
        LeakageService(repo),
        repo,
    )
    current_q1 = svc.get_overview(FilterContext(fy_label="FY26-27", fy_quarter="Q1"))
    assert current_q1.prior_fill_rate_pct is not None
    assert current_q1.yoy_fill_rate_delta_pp is not None

    prior_q1 = svc.get_overview(FilterContext(fy_label="FY25-26", fy_quarter="Q1"))
    assert prior_q1.prior_fill_rate_pct is None
    assert prior_q1.yoy_fill_rate_delta_pp is None


def test_dq_audit_service(repo: BaseRepository) -> None:
    """DataQualityService returns all dq_summary rows."""
    svc = DataQualityService(repo)
    rows = svc.list_anomalies()
    assert len(rows) >= 8


# ---------------------------------------------------------------------------
# FastAPI endpoint integration tests
# ---------------------------------------------------------------------------


def test_api_health_and_filters(client: TestClient) -> None:
    """Health and filters endpoints return 200 and expected metadata."""
    h = client.get("/api/v1/health")
    assert h.status_code == 200
    assert h.json()["status"] == "ok"

    f = client.get("/api/v1/filters")
    assert f.status_code == 200
    body = f.json()
    assert len(body["regions"]) == 5
    assert "regional_manager" in body["regions"][0]
    assert any(q["fy_label"] == "FY26-27" and q["fy_quarter"] == "Q1" for q in body["quarters"])
    assert not any(q["fy_label"] == "FY26-27" and q["fy_quarter"] == "Q2" for q in body["quarters"])


def test_api_overview_and_region_filter(client: TestClient) -> None:
    """Overview endpoint supports region filtering, UOM toggle, and returns Q1 YoY."""
    res_all = client.get("/api/v1/overview?fy_label=FY26-27&fy_quarter=Q1&uom=CASE")
    assert res_all.status_code == 200
    data_all = res_all.json()
    assert data_all["yoy_fill_rate_delta_pp"] is not None
    assert data_all["regional_manager"] is None

    res_west = client.get("/api/v1/overview?fy_label=FY26-27&fy_quarter=Q1&region_id=1&uom=EACH")
    assert res_west.status_code == 200
    data_west = res_west.json()
    assert data_west["regional_manager"] == "D Raghavan"
    assert data_west["uom"] == "EACH"


def test_api_worst_cold_chain_leakage_dq(client: TestClient) -> None:
    """Worst performers, cold chain, leakage, and dq-audit endpoints return valid payloads."""
    worst = client.get("/api/v1/service/worst?fy_label=FY26-27&fy_quarter=Q1&limit=5&min_orders=5")
    assert worst.status_code == 200
    wdata = worst.json()
    assert len(wdata["warehouses"]) <= 5
    assert len(wdata["routes"]) <= 5
    assert len(wdata["outlets"]) <= 5
    assert wdata["routes"][0]["code"].startswith("RT")
    assert all(r["orders_count"] >= 5 for r in wdata["routes"])
    assert [r["fill_rate_pct"] for r in wdata["routes"]] == sorted(
        r["fill_rate_pct"] for r in wdata["routes"]
    )

    summary = client.get("/api/v1/service/summary?fy_label=FY26-27&fy_quarter=Q1&region_id=1")
    assert summary.status_code == 200
    assert 0.0 < summary.json()["fill_rate_pct"] < 100.0

    cc = client.get("/api/v1/cold-chain?fy_label=FY26-27&fy_quarter=Q1")
    assert cc.status_code == 200
    assert cc.json()["snapshot_date"] == "2026-06-29"

    lk = client.get("/api/v1/leakage?fy_label=FY26-27&fy_quarter=Q1")
    assert lk.status_code == 200
    assert len(lk.json()["by_category"]) > 0

    dq = client.get("/api/v1/dq-audit")
    assert dq.status_code == 200
    assert len(dq.json()["anomalies"]) >= 8


def test_api_invalid_filters_rejected(client: TestClient) -> None:
    """Invalid grace window, quarter, or region_id returns 422 or 404."""
    assert client.get("/api/v1/overview?otif_grace_minutes=9999").status_code == 422
    assert client.get("/api/v1/overview?fy_quarter=Q9").status_code == 422
    assert client.get("/api/v1/overview?region_id=999").status_code == 404
    assert client.get("/api/v1/overview?fy_label=FY99-00&fy_quarter=Q1").status_code == 404


def test_ui_root_serves_html(client: TestClient) -> None:
    """Root path serves the Control Tower HTML page."""
    res = client.get("/")
    assert res.status_code == 200
    assert "Kestrel Provisions" in res.text
