"""End-to-end demonstration of AC1-AC5 against a real PostgreSQL 16 schema.

The script creates a throw-away schema, applies the Alembic migration, drives
the sync service through each acceptance scenario with an in-process mock lead
pool, prints the observed values as JSON, and finally drops the schema.

Run from the repository root:

    python scripts/demo_ac.py

Connection settings come from the standard libpq environment variables (or
TEST_DATABASE_URL), exactly like the pytest suite.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import httpx  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, func, select, text  # noqa: E402
from sqlalchemy.engine import URL, make_url  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

from app.config import Settings  # noqa: E402
from app.lead_client import LeadPoolClient  # noqa: E402
from app.main import create_app  # noqa: E402
from app.mapping import LEAD_FIELDS, SENSITIVE_FIELDS  # noqa: E402
from app.models import SiteLeadSync, SiteLeadSyncDead  # noqa: E402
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


def base_url() -> URL:
    explicit = os.environ.get("TEST_DATABASE_URL")
    if explicit:
        return make_url(explicit).set(drivername="postgresql+psycopg")
    host = os.environ.get("PGHOST")
    if not host:
        raise SystemExit(
            "Set TEST_DATABASE_URL or PGHOST/PGPORT/PGUSER/PGDATABASE first."
        )
    return URL.create(
        "postgresql+psycopg",
        username=os.environ.get("PGUSER", "postgres"),
        password=os.environ.get("PGPASSWORD") or None,
        host=host,
        port=int(os.environ.get("PGPORT", "5432")),
        database=os.environ.get("PGDATABASE", "clawhunt_test"),
    )


def join_event(ref_no: str, **extra) -> dict:
    data = {
        "application_no": ref_no,
        "company_name": "星河智造（虚构）",
        "industry_code": "C35",
        "contact_name": "林舟",
        "mobile": "13800000001",
        "interest_types": ["研发办公", "共享会议室"],
        "expected_seats": 36,
        "expected_move_in_month": "2027-03",
        "utm": {"utm_source": "baidu", "utm_medium": "cpc"},
        "attachment_ref": "att_0001",
    }
    data.update(extra)
    return {
        "id": str(uuid.uuid4()),
        "type": "membership_application.submitted",
        "occurred_at": "2026-12-11T10:00:00Z",
        "org_id": "6b1c2f9e-1a2b-4c3d-8e4f-000000000001",
        "site_id": "6b1c2f9e-1a2b-4c3d-8e4f-000000000002",
        "data": data,
    }


def emit(title: str, payload: dict) -> None:
    print(f"\n## {title}")
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


async def main() -> int:
    base = base_url()
    schema = "ch3091_demo_" + uuid.uuid4().hex[:10]
    admin_engine = create_engine(
        base.set(query={}), isolation_level="AUTOCOMMIT", poolclass=NullPool
    )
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

    engine = create_async_engine(dsn)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    clock = FakeClock(datetime(2026, 12, 11, 2, 0, tzinfo=timezone.utc))
    admin_token = secrets.token_urlsafe(24)
    settings = Settings(
        database_url=dsn,
        lead_pool_url="http://lead-pool.test",
        site_admin_token=admin_token,
    )
    transport = httpx.ASGITransport(app=mock_app)
    lead_client = LeadPoolClient("http://lead-pool.test", transport=transport)
    service = SyncService(session_factory, lead_client, clock, settings)
    mock_state.reset()

    try:
        async with engine.connect() as conn:
            version = (await conn.execute(text("show server_version"))).scalar_one()
        emit("environment", {
            "server_version": version,
            "schema": schema,
            "retry_delays_seconds": list(settings.retry_delays_seconds),
            "max_attempts": 1 + len(settings.retry_delays_seconds),
        })

        # AC1 -----------------------------------------------------------------
        row = await service.handle_event(join_event("APP-2026-0001"))
        captured = mock_state.requests[0]
        emit("AC1 sync success", {
            "request_body": captured["body"],
            "idempotency_key": captured["idempotency_key"],
            "response_status": captured["status_code"],
            "response": captured["response"],
            "db_status": row.status,
            "db_lead_id": row.lead_id,
            "attempt_count": row.attempt_count,
        })

        # AC2 -----------------------------------------------------------------
        baseline_requests = len(mock_state.requests)
        mock_state.fail_next = 4
        await service.handle_event(join_event("APP-2026-0002"))
        timeline = []
        async with session_factory() as session:
            current = (await session.execute(
                select(SiteLeadSync).where(SiteLeadSync.ref_no == "APP-2026-0002")
            )).scalar_one()
            timeline.append({
                "attempt": current.attempt_count,
                "status": current.status,
                "next_retry_in_seconds": int((current.next_retry_at - clock.now()).total_seconds()),
            })
        for delay in (60, 300, 1800):
            clock.advance(delay)
            processed = await service.run_due()
            async with session_factory() as session:
                current = (await session.execute(
                    select(SiteLeadSync).where(SiteLeadSync.ref_no == "APP-2026-0002")
                )).scalar_one()
                timeline.append({
                    "processed": processed,
                    "attempt": current.attempt_count,
                    "status": current.status,
                    "next_retry_in_seconds": None
                    if current.next_retry_at is None
                    else int((current.next_retry_at - clock.now()).total_seconds()),
                })
        async with session_factory() as session:
            dead = (await session.execute(select(SiteLeadSyncDead))).scalar_one()
            dead_payload = {
                "id": str(dead.id),
                "ref_no": dead.ref_no,
                "payload_hash": dead.payload_hash,
                "last_error": dead.last_error,
                "retry_count": dead.retry_count,
                "last_tried_at": dead.last_tried_at.isoformat(),
                "status": dead.status,
            }
        emit("AC2 four failures to dead letter", {
            "timeline": timeline,
            "mock_request_count": len(mock_state.requests) - baseline_requests,
            "mock_status_codes": [
                item["status_code"] for item in mock_state.requests[baseline_requests:]
            ],
            "dead_letter": dead_payload,
        })

        # AC3 -----------------------------------------------------------------
        mock_state.fail_next = 0
        app = create_app(
            settings,
            lead_client=lead_client,
            clock=clock,
            engine=engine,
            session_factory=session_factory,
        )
        admin_transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            base_url="http://site-admin.test",
            transport=admin_transport,
            headers={"Authorization": "Bearer " + admin_token},
        ) as admin:
            retry = await admin.post(f"/api/site-admin/lead-sync/{dead.id}/retry")
            failures = await admin.get("/api/site-admin/lead-sync/failures")
        async with session_factory() as session:
            synced = (await session.execute(
                select(SiteLeadSync).where(SiteLeadSync.ref_no == "APP-2026-0002")
            )).scalar_one()
            dead_after = (await session.execute(select(SiteLeadSyncDead))).scalar_one()
        emit("AC3 staff retry after recovery", {
            "retry_status_code": retry.status_code,
            "retry_response": retry.json(),
            "db_status": synced.status,
            "db_lead_id": synced.lead_id,
            "dead_status": dead_after.status,
            "dead_resolved_at": dead_after.resolved_at.isoformat(),
            "open_failures_after_retry": failures.json()["total"],
        })

        # AC4 -----------------------------------------------------------------
        mock_state.requests.clear()
        event = join_event("APP-2026-0004")
        first = await service.handle_event(event)
        second = await service.handle_event(event)
        async with session_factory() as session:
            row_count = (await session.execute(
                select(func.count())
                .select_from(SiteLeadSync)
                .where(SiteLeadSync.ref_no == "APP-2026-0004")
            )).scalar_one()
        emit("AC4 duplicate consumption", {
            "first_lead_id": first.lead_id,
            "second_lead_id": second.lead_id,
            "second_attempt_count": second.attempt_count,
            "mock_intake_requests": len(mock_state.requests),
            "site_lead_sync_rows": row_count,
        })

        # AC5 -----------------------------------------------------------------
        mock_state.requests.clear()
        await service.handle_event(
            join_event(
                "APP-2026-0005",
                client_ip="sentinel-client-ip-alpha",
                captcha="graphic-abc",
                sms_code="123456",
                utm={
                    "utm_source": ".".join(("192", "0", "2", "10")),
                    "utm_campaign": "123456",
                },
                interest_types=["研发办公", {"sms_code": "123456"}],
                tracking={"client_ip": "sentinel-client-ip-beta"},
            )
        )
        raw = mock_state.requests[0]["raw"]
        markers = [
            "client_ip",
            "sentinel-client-ip-alpha",
            "captcha",
            "sms_code",
            "123456",
            "sentinel-client-ip-beta",
            ".".join(("192", "0", "2", "10")),
        ]
        emit("AC5 outbound request scan", {
            "raw_request_body": raw,
            "forbidden_markers": markers,
            "markers_found": [marker for marker in markers if marker in raw.lower()],
            "body_keys": list(mock_state.requests[0]["body"].keys()),
            "allow_list": list(LEAD_FIELDS),
            "sensitive_fields": list(SENSITIVE_FIELDS),
            "body_is_allow_list_subset": set(mock_state.requests[0]["body"]).issubset(
                set(LEAD_FIELDS)
            ),
        })
        return 0
    finally:
        await lead_client.close()
        await engine.dispose()
        with admin_engine.connect() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin_engine.dispose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
