"""GET /api/site-admin/lead-sync/failures requires employee login."""

from __future__ import annotations

from factories import join_event


async def _dead(service, clock, mock_pool, ref_no="APP-2026-0020"):
    mock_pool.fail_next = 4
    await service.handle_event(join_event(ref_no=ref_no))
    for delay in (60, 300, 1800):
        clock.advance(delay)
        await service.run_due()


async def test_list_failures_requires_employee(
    service, clock, mock_pool, admin_client, anonymous_client
):
    await _dead(service, clock, mock_pool)

    unauthorized = await anonymous_client.get("/api/site-admin/lead-sync/failures")
    assert unauthorized.status_code == 401

    response = await admin_client.get("/api/site-admin/lead-sync/failures")
    assert response.status_code == 200, response.text
    page = response.json()
    assert page["total"] == 1
    assert page["limit"] == 20
    assert page["offset"] == 0
    item = page["items"][0]
    assert item["ref_no"] == "APP-2026-0020"
    assert item["source"] == "website_join"
    assert item["retry_count"] == 4
    assert "HTTP 503" in item["last_error"]
    assert item["company_name"] == "星河智造（虚构）"


async def test_failures_page_respects_limit_and_offset(
    service, clock, mock_pool, admin_client
):
    for index in range(3):
        await _dead(service, clock, mock_pool, ref_no=f"APP-2026-003{index}")

    page = (
        await admin_client.get(
            "/api/site-admin/lead-sync/failures", params={"limit": 2, "offset": 1}
        )
    ).json()
    assert page["total"] == 3
    assert len(page["items"]) == 2
