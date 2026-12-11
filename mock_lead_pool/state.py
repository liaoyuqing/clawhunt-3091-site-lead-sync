"""In-memory state for the mock lead pool.

The mock is deliberately a separate process/app so the HTTP contract and the
exact request bodies can be observed, exactly like the real lead pool.
"""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Any


class MockLeadPoolState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        self.fail_next = 0
        self.requests: list[dict[str, Any]] = []
        self.leads_by_ref: dict[str, str] = {}
        self.leads_by_mobile: dict[str, str] = {}
        self._seq = 0

    def next_lead_id(self) -> str:
        self._seq += 1
        return f"lead_{self._seq:06d}"

    def find_existing(self, body: dict[str, Any]) -> str | None:
        ref_no = body.get("ref_no")
        mobile = body.get("mobile")
        if ref_no and ref_no in self.leads_by_ref:
            return self.leads_by_ref[ref_no]
        if mobile and mobile in self.leads_by_mobile:
            return self.leads_by_mobile[mobile]
        return None

    def remember(self, body: dict[str, Any], lead_id: str) -> None:
        if body.get("ref_no"):
            self.leads_by_ref[str(body["ref_no"])] = lead_id
        if body.get("mobile"):
            self.leads_by_mobile[str(body["mobile"])] = lead_id

    def record(
        self,
        body: Any,
        raw: str,
        headers: dict[str, str],
        *,
        outcome: str,
        status_code: int,
        response: Any = None,
    ) -> dict[str, Any]:
        entry = {
            "body": body,
            "raw": raw,
            "idempotency_key": headers.get("idempotency-key"),
            "outcome": outcome,
            "status_code": status_code,
            "response": response,
            "received_at": datetime.now(timezone.utc).isoformat(),
        }
        self.requests.append(entry)
        return entry


state = MockLeadPoolState()
