"""Fictional event fixtures used by the test suite."""

from __future__ import annotations

import uuid


def join_event(ref_no: str = "APP-2026-0001", **data_overrides):
    data = {
        "application_no": ref_no,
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
        "attachment_ref": "att_0001",
    }
    data.update(data_overrides)
    return {
        "id": str(uuid.uuid4()),
        "type": "membership_application.submitted",
        "occurred_at": "2026-12-11T10:00:00Z",
        "org_id": "6b1c2f9e-1a2b-4c3d-8e4f-000000000001",
        "site_id": "6b1c2f9e-1a2b-4c3d-8e4f-000000000002",
        "data": data,
    }


def visit_event(ref_no: str = "BK-2026-0007", **data_overrides):
    data = {
        "booking_no": ref_no,
        "company_name": "青禾数据（虚构）",
        "industry_code": "I65",
        "contact_name": "周宁",
        "mobile": "13900000002",
        "interest_types": ["路演厅"],
        "expected_seats": 12,
        "expected_move_in_month": "2027-01",
        "utm": "utm_source=wechat&utm_medium=qr&utm_campaign=open-day",
        "floor_plan_ref": "plan_0009",
    }
    data.update(data_overrides)
    return {
        "id": str(uuid.uuid4()),
        "type": "visit_booking.created",
        "occurred_at": "2026-12-11T11:00:00Z",
        "org_id": "6b1c2f9e-1a2b-4c3d-8e4f-000000000001",
        "site_id": "6b1c2f9e-1a2b-4c3d-8e4f-000000000002",
        "data": data,
    }
