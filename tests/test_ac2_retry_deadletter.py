"""AC2: four consecutive failures produce a dead letter and sync_failed."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app.models import (
    DEAD_OPEN,
    STATUS_FAILED,
    SiteLeadSync,
    SiteLeadSyncDead,
)
from factories import join_event


async def test_ac2_four_failures_land_in_dead_letter(
    service, session_factory, mock_pool, clock
):
    mock_pool.fail_next = 4
    event = join_event(ref_no="APP-2026-0002")

    row = await service.handle_event(event)
    assert row.status == STATUS_FAILED
    assert row.attempt_count == 1
    assert row.next_retry_at == clock.now() + timedelta(seconds=60)
    assert await service.run_due() == 0  # not due yet

    clock.advance(60)
    assert await service.run_due() == 1  # attempt 2
    assert await service.run_due() == 0

    clock.advance(300)
    assert await service.run_due() == 1  # attempt 3

    clock.advance(1800)
    assert await service.run_due() == 1  # attempt 4 -> dead letter

    assert len(mock_pool.requests) == 4
    assert [call["status_code"] for call in mock_pool.requests] == [503, 503, 503, 503]

    async with session_factory() as session:
        stored = (await session.execute(select(SiteLeadSync))).scalar_one()
        dead_rows = (await session.execute(select(SiteLeadSyncDead))).scalars().all()

    assert stored.status == STATUS_FAILED
    assert stored.attempt_count == 4
    assert stored.next_retry_at is None
    assert "HTTP 503" in (stored.last_error or "")

    assert len(dead_rows) == 1
    dead = dead_rows[0]
    assert dead.ref_no == "APP-2026-0002"
    assert dead.status == DEAD_OPEN
    assert dead.retry_count == 4
    assert dead.payload_hash == stored.payload_hash
    assert "HTTP 503" in dead.last_error
