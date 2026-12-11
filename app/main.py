"""FastAPI application factory for the site lead sync worker."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from .admin_api import router as admin_router
from .config import Settings
from .db import create_database
from .lead_client import LeadPoolClient
from .service import Clock, SyncService


def create_app(
    settings: Settings | None = None,
    *,
    lead_client: LeadPoolClient | None = None,
    clock: Clock | None = None,
    engine: AsyncEngine | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> FastAPI:
    """Build the worker app.

    Tests inject the engine, session factory, lead client and clock; uvicorn
    uses the environment-driven defaults.
    """

    settings = settings or Settings.from_env()
    owns_engine = engine is None
    owns_client = lead_client is None

    if engine is None or session_factory is None:
        engine, session_factory = create_database(settings.database_url)
    client = lead_client or LeadPoolClient(
        settings.lead_pool_url,
        timeout_seconds=settings.lead_pool_timeout_seconds,
    )
    service = SyncService(session_factory, client, clock, settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        if owns_client:
            await client.close()
        if owns_engine:
            await engine.dispose()

    app = FastAPI(
        title="Site Lead Sync Worker",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.lead_client = client
    app.state.sync_service = service

    app.include_router(admin_router)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app
