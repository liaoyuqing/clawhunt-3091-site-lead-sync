"""Duplicate decision returned by the lead pool is written back."""

from __future__ import annotations

from app.models import STATUS_SYNCED
from factories import join_event


async def test_duplicate_response_reuses_existing_lead_id(service, mock_pool):
    first = await service.handle_event(
        join_event(ref_no="APP-2026-0010", mobile="13800000010")
    )
    assert first.lead_id == "lead_000001"

    second = await service.handle_event(
        join_event(
            ref_no="APP-2026-0011",
            mobile="13800000010",
        )
    )

    assert second.status == STATUS_SYNCED
    assert second.lead_id == "lead_000001"
    assert len(mock_pool.requests) == 2
    assert mock_pool.requests[1]["outcome"] == "duplicate"
    assert mock_pool.requests[1]["body"]["followup_note"] == "官网再次提交"
    assert mock_pool.requests[1]["body"]["ref_no"] == "APP-2026-0011"
