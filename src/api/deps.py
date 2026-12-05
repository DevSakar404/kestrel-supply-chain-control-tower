"""FastAPI dependency injection providers for repositories and services."""

from __future__ import annotations

from fastapi import Depends

from src.core.config import Settings
from src.core.db import DatabaseManager
from src.qa.engine import AskAnythingService
from src.services.base import BaseRepository
from src.services.cold_chain import ColdChainService
from src.services.dq_audit import DataQualityService
from src.services.leakage import LeakageService
from src.services.overview import OverviewService
from src.services.pricing import PricePositionService
from src.services.service_kpi import ServiceKPIService


def get_settings() -> Settings:
    """Return the active application Settings."""
    return Settings()


def get_repository(settings: Settings = Depends(get_settings)) -> BaseRepository:
    """Provide a read-only BaseRepository backed by analytics.db."""
    db_manager = DatabaseManager(settings.analytics_db_path, read_only=True)
    return BaseRepository(db_manager)


def get_service_kpi_service(
    repo: BaseRepository = Depends(get_repository),
) -> ServiceKPIService:
    """Provide ServiceKPIService."""
    return ServiceKPIService(repo)


def get_cold_chain_service(
    repo: BaseRepository = Depends(get_repository),
) -> ColdChainService:
    """Provide ColdChainService."""
    return ColdChainService(repo)


def get_leakage_service(
    repo: BaseRepository = Depends(get_repository),
) -> LeakageService:
    """Provide LeakageService."""
    return LeakageService(repo)


def get_overview_service(
    service_kpi: ServiceKPIService = Depends(get_service_kpi_service),
    cold_chain: ColdChainService = Depends(get_cold_chain_service),
    leakage: LeakageService = Depends(get_leakage_service),
    repo: BaseRepository = Depends(get_repository),
) -> OverviewService:
    """Provide OverviewService composed with domain services."""
    return OverviewService(service_kpi, cold_chain, leakage, repo)


def get_dq_service(
    repo: BaseRepository = Depends(get_repository),
) -> DataQualityService:
    """Provide DataQualityService."""
    return DataQualityService(repo)


def get_pricing_service(
    repo: BaseRepository = Depends(get_repository),
) -> PricePositionService:
    """Provide PricePositionService."""
    return PricePositionService(repo)


def get_ask_service(
    repo: BaseRepository = Depends(get_repository),
    settings: Settings = Depends(get_settings),
) -> AskAnythingService:
    """Provide AskAnythingService."""
    return AskAnythingService(repo, settings=settings)
