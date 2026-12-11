"""AC1: a successful sync stores synced_to_lead and a non-empty lead_id."""

from __future__ import annotations

from sqlalchemy import select

from app.models import STATUS_SYNCED, SiteLeadSync
from factories import join_event


async def test_ac1_join_event_creates_lead_and_updates_application(
    service, session_factory, mock_pool
):
    event = join_event()

    row = await service.handle_event(event)

    assert row.ref_no == "APP-2026-0001"
    assert row.status == STATUS_SYNCED
    assert row.lead_id == "lead_000001"
    assert row.attempt_count == 1
    assert row.last_error is None

    assert len(mock_pool.requests) == 1
    captured = mock_pool.requests[0]
    assert captured["status_code"] == 201
    assert captured["body"] == {
        "source": "website_join",
        "company_name": "星河智造（虚构）",
        "industry_code": "C35",
        "contact_name": "林舟",
        "mobile": "13800000001",
        "interest_types": ["研发办公", "共享会议室"],
        "expected_seats": 36,
        "expected_move_in_month": "2027-03",
        "utm": {
            "utm_source": "baidu",
            "utm_medium": "cpc",
            "utm_campaign": "spring",
        },
        "ref_no": "APP-2026-0001",
        "attachment_ref": "att_0001",
    }
    assert captured["idempotency_key"] == "APP-2026-0001"

    async with session_factory() as session:
        stored = (await session.execute(select(SiteLeadSync))).scalar_one()
    assert stored.status == STATUS_SYNCED
    assert stored.lead_id == "lead_000001"
