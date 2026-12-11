"""AC4: consuming the same event twice creates exactly one lead."""

from __future__ import annotations

from sqlalchemy import func, select

from app.models import SiteLeadSync
from factories import join_event


async def test_ac4_duplicate_event_makes_one_intake_call(
    service, session_factory, mock_pool
):
    event = join_event(ref_no="APP-2026-0004")

    first = await service.handle_event(event)
    second = await service.handle_event(event)

    assert first.lead_id == "lead_000001"
    assert second.lead_id == "lead_000001"
    assert second.status == "synced_to_lead"
    assert second.attempt_count == 1
    assert len(mock_pool.requests) == 1
    assert mock_pool.requests[0]["body"]["ref_no"] == "APP-2026-0004"

    async with session_factory() as session:
        count = (
            await session.execute(select(func.count()).select_from(SiteLeadSync))
        ).scalar_one()
    assert count == 1


async def test_ac4_same_ref_with_changed_payload_still_skips(
    service, mock_pool
):
    await service.handle_event(join_event(ref_no="APP-2026-0005"))
    await service.handle_event(
        join_event(ref_no="APP-2026-0005", mobile="13700000009")
    )
    assert len(mock_pool.requests) == 1
