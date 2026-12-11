"""Event -> lead pool field mapping.

The mapping is an allow-list: only the fields listed in LEAD_FIELDS ever leave
the service.  IP addresses, graphical captchas and SMS verification codes are
therefore dropped even when the source event carries them.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qsl

FOLLOWUP_NOTE_DUPLICATE = "官网再次提交"

EVENT_SOURCES = {
    "membership_application.submitted": "website_join",
    "visit_booking.created": "website_visit",
}

REF_KEYS = {
    "membership_application.submitted": "application_no",
    "visit_booking.created": "booking_no",
}

LEAD_FIELDS = (
    "source",
    "company_name",
    "industry_code",
    "contact_name",
    "mobile",
    "interest_types",
    "expected_seats",
    "expected_move_in_month",
    "utm",
    "ref_no",
    "attachment_ref",
    "followup_note",
)

UTM_KEYS = (
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
)

# Defensive deny-list: these keys must never appear in an outbound payload.
SENSITIVE_FIELDS = frozenset(
    {
        "ip",
        "client_ip",
        "remote_ip",
        "ip_address",
        "captcha",
        "captcha_code",
        "graphic_captcha",
        "image_captcha",
        "sms_code",
        "sms_captcha",
        "sms_verification_code",
        "verification_code",
        "otp",
        "otp_code",
    }
)

_MONTH_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


class MappingError(ValueError):
    """Raised when an event cannot be mapped to a valid intake payload."""


def _text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (Mapping, list, tuple, set)):
        return None
    text = str(value).strip()
    return text or None


def _clean_scalar(value: Any) -> str | None:
    """Return a safe scalar string, or None for nested/IP/SMS-like values.

    The allow-list protects field *names*; this scrubs values that can smuggle
    an IP address or a numeric SMS code through an allowed field such as utm.
    """

    if isinstance(value, bool):
        text = str(value)
    elif isinstance(value, (int, float, str)):
        text = str(value).strip()
    else:
        return None
    if not text or len(text) > 160:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        return None
    try:
        ipaddress.ip_address(text)
    except ValueError:
        pass
    else:
        return None
    digits = text.replace("-", "").replace(" ", "")
    if digits.isdigit() and len(digits) in (4, 5, 6, 7, 8):
        return None
    return text


def _required_text(data: Mapping[str, Any], key: str) -> str:
    value = _text(data.get(key))
    if not value:
        raise MappingError(f"required field {key} is missing")
    return value


def _normalize_interest_types(value: Any) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, str):
        items = [part.strip() for part in value.split(",")]
    elif isinstance(value, (list, tuple, set)):
        items = list(value)
    else:
        raise MappingError("interest_types must be a list or comma separated string")
    cleaned = [
        text for item in items if (text := _clean_scalar(item)) is not None
    ]
    if not cleaned:
        return None
    if len(cleaned) > 20:
        raise MappingError("interest_types exceeds 20 items")
    return cleaned


def _normalize_seats(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise MappingError("expected_seats must be an integer")
    try:
        seats = int(value)
    except (TypeError, ValueError) as exc:
        raise MappingError("expected_seats must be an integer") from exc
    if seats < 0:
        raise MappingError("expected_seats must not be negative")
    return seats


def _normalize_month(value: Any) -> str | None:
    if value is None or value == "":
        return None
    month = str(value).strip()
    if not _MONTH_RE.match(month):
        raise MappingError("expected_move_in_month must look like YYYY-MM")
    return month


def _normalize_utm(value: Any) -> dict[str, str] | None:
    if value is None or value == "":
        return None
    if isinstance(value, str):
        raw: Mapping[str, Any] = dict(parse_qsl(value, keep_blank_values=False))
    elif isinstance(value, Mapping):
        raw = value
    else:
        raise MappingError("utm must be an object or a query string")
    normalized: dict[str, str] = {}
    for key in UTM_KEYS:
        if key not in raw:
            continue
        text = _clean_scalar(raw[key])
        if text is not None:
            normalized[key] = text
    return normalized or None


def _attachment_ref(data: Mapping[str, Any]) -> str | None:
    for key in ("attachment_ref", "floor_plan_ref", "attachment_id"):
        value = _text(data.get(key))
        if value:
            return value
    attachment = data.get("attachment")
    if isinstance(attachment, Mapping):
        return _text(attachment.get("ref")) or _text(attachment.get("id"))
    return None


def _is_resubmission(event: Mapping[str, Any], data: Mapping[str, Any]) -> bool:
    flags = (
        event.get("resubmission"),
        data.get("resubmission"),
        data.get("is_resubmission"),
        data.get("submission_seq") not in (None, 0, 1, "0", "1"),
    )
    return any(bool(flag) for flag in flags)


def map_event(event: Mapping[str, Any]) -> dict[str, Any]:
    """Map an event envelope to the exact lead-pool intake payload."""

    event_type = _text(event.get("type"))
    if event_type not in EVENT_SOURCES:
        raise MappingError(f"unsupported event type: {event_type!r}")

    data = event.get("data")
    if not isinstance(data, Mapping):
        raise MappingError("event.data must be an object")

    source = EVENT_SOURCES[event_type]
    ref_key = REF_KEYS[event_type]
    ref_no = _required_text(data, ref_key)

    payload: dict[str, Any] = {
        "source": source,
        "company_name": _required_text(data, "company_name"),
        "contact_name": _required_text(data, "contact_name"),
        "mobile": _required_text(data, "mobile"),
        "ref_no": ref_no,
    }

    optional_text = {
        "industry_code": _text(data.get("industry_code")),
        "attachment_ref": _attachment_ref(data),
        "expected_move_in_month": _normalize_month(data.get("expected_move_in_month")),
    }
    for key, value in optional_text.items():
        if value is not None:
            payload[key] = value

    interest_types = _normalize_interest_types(data.get("interest_types"))
    if interest_types is not None:
        payload["interest_types"] = interest_types

    seats = _normalize_seats(data.get("expected_seats"))
    if seats is not None:
        payload["expected_seats"] = seats

    utm = _normalize_utm(data.get("utm"))
    if utm is not None:
        payload["utm"] = utm

    if _is_resubmission(event, data):
        payload["followup_note"] = FOLLOWUP_NOTE_DUPLICATE

    for key in payload:
        if key in SENSITIVE_FIELDS:
            raise MappingError(f"sensitive field {key} must not be forwarded")
    return payload


def payload_hash(payload: Mapping[str, Any]) -> str:
    """Stable sha256 of the mapped payload, used by the dead-letter table."""

    canonical = json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
