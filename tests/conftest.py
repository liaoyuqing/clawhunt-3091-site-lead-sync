"""Test fixtures.

The suite runs against a real PostgreSQL 16 server.  The connection is taken
from the standard libpq environment variables (PGHOST/PGPORT/PGUSER/
PGPASSWORD/PGDATABASE) or from TEST_DATABASE_URL; every run creates its own
schema and drops it afterwards, so parallel jobs never share tables.
"""

from __future__ import annotations

import asyncio
import os
import secrets
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if sys.platform == "win32":
    # psycopg's async connections refuse to run on the Proactor event loop.
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from app.config import Settings  # noqa: E402
from app.lead_client import LeadPoolClient  # noqa: E402
from app.main import create_app  # noqa: E402
from app.service import SyncService  # noqa: E402
from mock_lead_pool.app import app as mock_app  # noqa: E402
from mock_lead_pool.state import state as mock_state  # noqa: E402


class FakeClock:
    def __init__(self, moment: datetime) -> None:
        self._now = moment

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: int) -> None:
        self._now += timedelta(seconds=seconds)


def _base_url() -> URL:
    explicit = os.environ.get("TEST_DATABASE_URL")
    if explicit:
        return make_url(explicit).set(drivername="postgresql+psycopg")
    host = os.environ.get("PGHOST")
    if not host:
        raise pytest.UsageError(
            "A PostgreSQL 16 test database is required: set TEST_DATABASE_URL "
            "or PGHOST/PGPORT/PGUSER/PGDATABASE (see README section 'Tests')."
        )
    return URL.create(
        "postgresql+psycopg",
        username=os.environ.get("PGUSER", "postgres"),
        password=os.environ.get("PGPASSWORD") or None,
        host=host,
        port=int(os.environ.get("PGPORT", "5432")),
        database=os.environ.get("PGDATABASE", "clawhunt_test"),
    )


@pytest.fixture(scope="session")
def database_url() -> str:
    base = _base_url()
    admin_url = base.set(query={})
    schema = "ch3091_test_" + uuid.uuid4().hex[:10]
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT", poolclass=NullPool)
    with admin_engine.connect() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))

    test_url = base.set(query={**base.query, "options": f"-csearch_path={schema}"})
    dsn = test_url.render_as_string(hide_password=False)

    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = dsn
    try:
        config = Config(str(ROOT / "alembic.ini"))
        config.set_main_option("script_location", str(ROOT / "alembic"))
        command.upgrade(config, "head")
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous

    yield dsn

    with admin_engine.connect() as conn:
        conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    admin_engine.dispose()


@pytest_asyncio.fixture
async def engine(database_url: str):
    test_engine = create_async_engine(database_url, pool_pre_ping=True)
    yield test_engine
    await test_engine.dispose()


@pytest_asyncio.fixture
async def session_factory(engine):
    yield async_sessionmaker(engine, expire_on_commit=False)


@pytest_asyncio.fixture(autouse=True)
async def clean_tables(engine):
    async with engine.begin() as conn:
        await conn.execute(
            text("TRUNCATE site_lead_sync, site_lead_sync_dead CASCADE")
        )
    yield


@pytest.fixture
def mock_pool():
    mock_state.reset()
    yield mock_state
    mock_state.reset()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(datetime(2026, 12, 11, 2, 0, 0, tzinfo=timezone.utc))


@pytest.fixture
def admin_token() -> str:
    return secrets.token_urlsafe(24)


@pytest.fixture
def settings(admin_token: str) -> Settings:
    return Settings(
        database_url="postgresql+psycopg://",
        lead_pool_url="http://lead-pool.test",
        site_admin_token=admin_token,
    )


@pytest_asyncio.fixture
async def lead_client():
    transport = httpx.ASGITransport(app=mock_app)
    client = LeadPoolClient(
        "http://lead-pool.test", transport=transport, timeout_seconds=5.0
    )
    yield client
    await client.close()


@pytest_asyncio.fixture
async def service(session_factory, lead_client, clock, settings):
    return SyncService(session_factory, lead_client, clock, settings)


@pytest_asyncio.fixture
async def admin_app(settings, lead_client, clock, engine, session_factory):
    return create_app(
        settings,
        lead_client=lead_client,
        clock=clock,
        engine=engine,
        session_factory=session_factory,
    )


@pytest_asyncio.fixture
async def admin_client(admin_app, settings):
    transport = httpx.ASGITransport(app=admin_app)
    async with httpx.AsyncClient(
        base_url="http://site-admin.test",
        transport=transport,
        headers={"Authorization": "Bearer " + settings.site_admin_token},
    ) as client:
        yield client


@pytest_asyncio.fixture
async def anonymous_client(admin_app):
    transport = httpx.ASGITransport(app=admin_app)
    async with httpx.AsyncClient(
        base_url="http://site-admin.test", transport=transport
    ) as client:
        yield client
