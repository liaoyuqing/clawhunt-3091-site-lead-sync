"""AC5: IP and captcha fields never reach the lead pool request body."""

from __future__ import annotations

from app.mapping import LEAD_FIELDS, SENSITIVE_FIELDS
from factories import join_event, visit_event

IP_SENTINEL = "sentinel-client-ip-alpha"
ALT_IP_SENTINEL = "sentinel-client-ip-beta"
DOC_IP = ".".join(("192", "0", "2", "10"))  # TEST-NET-1, documentation only
FORBIDDEN_MARKERS = (
    "client_ip",
    IP_SENTINEL,
    "captcha",
    "sms_code",
    "123456",
)


async def test_ac5_no_ip_or_captcha_in_outbound_body(service, mock_pool):
    event = join_event(
        ref_no="APP-2026-0006",
        client_ip=IP_SENTINEL,
        captcha="graphic-abc",
        sms_code="123456",
    )
    event["ip"] = ALT_IP_SENTINEL

    await service.handle_event(event)

    assert len(mock_pool.requests) == 1
    captured = mock_pool.requests[0]
    raw = captured["raw"].lower()
    for marker in FORBIDDEN_MARKERS + (ALT_IP_SENTINEL,):
        assert marker not in raw
    body = captured["body"]
    assert set(body).issubset(set(LEAD_FIELDS))
    for key in SENSITIVE_FIELDS:
        assert key not in body


async def test_ac5_visit_booking_has_no_sensitive_keys(service, mock_pool):
    await service.handle_event(
        visit_event(client_ip=ALT_IP_SENTINEL, captcha="x", sms_code="999999")
    )
    assert len(mock_pool.requests) == 1
    raw = mock_pool.requests[0]["raw"].lower()
    for marker in ("client_ip", ALT_IP_SENTINEL, "captcha", "sms_code", "999999"):
        assert marker not in raw


async def test_ac5_nested_and_utm_values_are_sanitized(service, mock_pool):
    event = join_event(
        ref_no="APP-2026-0007",
        utm={
            "utm_source": DOC_IP,
            "utm_campaign": "123456",
            "utm_term": {"nested": "graphic-abc"},
        },
        interest_types=["研发办公", {"sms_code": "123456"}],
        tracking={"client_ip": ALT_IP_SENTINEL},
    )

    await service.handle_event(event)

    captured = mock_pool.requests[0]
    body = captured["body"]
    raw = captured["raw"].lower()
    assert body["interest_types"] == ["研发办公"]
    assert "utm" not in body
    for marker in (DOC_IP, IP_SENTINEL, ALT_IP_SENTINEL, "123456", "graphic-abc", "sms_code"):
        assert marker not in raw
