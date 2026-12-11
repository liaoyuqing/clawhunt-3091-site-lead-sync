"""Unit tests for the allow-list field mapping."""

from __future__ import annotations

import pytest

from app.mapping import MappingError, map_event, payload_hash


def test_visit_booking_mapping():
    event = {
        "type": "visit_booking.created",
        "data": {
            "booking_no": "BK-9",
            "company_name": "青禾数据（虚构）",
            "contact_name": "周宁",
            "mobile": "13900000002",
            "expected_seats": "8",
            "utm": "utm_source=wechat&utm_medium=qr",
            "attachment": {"ref": "att_9"},
        },
    }
    payload = map_event(event)
    assert payload["source"] == "website_visit"
    assert payload["ref_no"] == "BK-9"
    assert payload["expected_seats"] == 8
    assert payload["utm"] == {"utm_source": "wechat", "utm_medium": "qr"}
    assert payload["attachment_ref"] == "att_9"


def test_unknown_event_type_is_rejected():
    with pytest.raises(MappingError):
        map_event({"type": "crm.contact.created", "data": {}})


def test_missing_ref_number_is_rejected():
    with pytest.raises(MappingError):
        map_event(
            {
                "type": "membership_application.submitted",
                "data": {
                    "company_name": "星河智造（虚构）",
                    "contact_name": "林舟",
                    "mobile": "13800000001",
                },
            }
        )


def test_resubmission_adds_followup_note():
    payload = map_event(
        {
            "type": "membership_application.submitted",
            "resubmission": True,
            "data": {
                "application_no": "APP-9",
                "company_name": "星河智造（虚构）",
                "contact_name": "林舟",
                "mobile": "13800000001",
            },
        }
    )
    assert payload["followup_note"] == "官网再次提交"


def test_payload_hash_is_stable():
    payload = {"ref_no": "A", "mobile": "1", "nested": {"b": 2, "a": 1}}
    assert payload_hash(payload) == payload_hash({"nested": {"a": 1, "b": 2}, "mobile": "1", "ref_no": "A"})
