"""AC3: after the mock recovers, the admin retry endpoint completes the sync."""

from __future__ import annotations

import httpx
from sqlalchemy import select

from app.models import (
    DEAD_RESOLVED,
    STATUS_FAILED,
    STATUS_SYNCED,
    SiteLeadSync,
    SiteLeadSyncDead,
)
from factories import join_event


async def _build_dead_letter(service, clock, mock_pool) -> None:
    mock_pool.fail_next = 4
    await service.handle_event(join_event(ref_no="APP-2026-0003"))
    for delay in (60, 300, 1800):
        clock.advance(delay)
        await service.run_due()


async def test_ac3_retry_endpoint_syncs_after_recovery(
    service, session_factory, mock_pool, clock, admin_client, admin_app
):
    await _build_dead_letter(service, clock, mock_pool)
    mock_pool.fail_next = 0

    async with session_factory() as session:
        dead = (await session.execute(select(SiteLeadSyncDead))).scalar_one()

    response = await admin_client.post(
        f"/api/site-admin/lead-sync/{dead.id}/retry"
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ref_no"] == "APP-2026-0003"
    assert body["status"] == STATUS_SYNCED
    assert body["lead_id"] == "lead_000001"

    async with session_factory() as session:
        stored = (await session.execute(select(SiteLeadSync))).scalar_one()
        dead_after = (await session.execute(select(SiteLeadSyncDead))).scalar_one()
    assert stored.status == STATUS_SYNCED
    assert stored.lead_id == "lead_000001"
    assert dead_after.status == DEAD_RESOLVED
    assert dead_after.resolved_at is not None

    # a resolved failure cannot be retried twice
    again = await admin_client.post(f"/api/site-admin/lead-sync/{dead.id}/retry")
    assert again.status_code == 404

    transport = httpx.ASGITransport(app=admin_app)
    async with httpx.AsyncClient(
        base_url="http://site-admin.test", transport=transport
    ) as anonymous:
        unauthorized = await anonymous.post(
            f"/api/site-admin/lead-sync/{dead.id}/retry"
        )
    assert unauthorized.status_code == 401
