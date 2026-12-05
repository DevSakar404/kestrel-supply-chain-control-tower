"""FastAPI application factory for the Kestrel Provisions Control Tower."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from src.api.deps import get_settings
from src.api.routers import router as api_v1_router
from src.core.config import Settings, load_dotenv_file
from src.etl.analytics_builder import AnalyticsBuilder

_WEB_DIR = Path(__file__).resolve().parents[1] / "web"


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI Control Tower application."""
    active_settings = settings or Settings()
    load_dotenv_file(active_settings.project_root / ".env")

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if (
            not active_settings.analytics_db_path.exists()
            and active_settings.source_db_path.exists()
        ):
            AnalyticsBuilder(active_settings).run()
        yield

    app = FastAPI(
        title="Kestrel Provisions — Supply Chain Control Tower",
        version="0.2.0",
        description="Executive supply chain analytics API and Control Tower UI.",
        lifespan=lifespan,
    )

    if settings is not None:
        app.dependency_overrides[get_settings] = lambda: settings

    @app.exception_handler(LookupError)
    async def _lookup_error_handler(_request: Request, exc: LookupError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(ValueError)
    async def _value_error_handler(_request: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    app.include_router(api_v1_router)

    if _WEB_DIR.exists():
        app.mount("/", StaticFiles(directory=str(_WEB_DIR), html=True), name="web")

    return app


app = create_app()
