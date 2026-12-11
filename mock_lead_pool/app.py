"""Mock site lead pool implementing POST /api/leads/intake.

Run with:
    uvicorn mock_lead_pool.app:app --port 8001

Control endpoints (mock only):
    POST /_mock/fail-next?count=4   make the next N intake calls return 503
    POST /_mock/reset               clear failures, leads and captured requests
    GET  /_mock/requests            captured raw request bodies for assertions
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from .state import state

REQUIRED_FIELDS = ("source", "company_name", "contact_name", "mobile", "ref_no")
ALLOWED_SOURCES = {"website_join", "website_visit"}

app = FastAPI(title="Mock Site Lead Pool", version="1.0.0")


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/leads/intake")
async def intake(request: Request):
    raw_bytes = await request.body()
    raw_text = raw_bytes.decode("utf-8", "replace")
    headers = {
        "idempotency-key": request.headers.get("idempotency-key", ""),
        "content-type": request.headers.get("content-type", ""),
    }

    try:
        body: Any = json.loads(raw_text) if raw_text else {}
    except json.JSONDecodeError:
        with state.lock:
            state.record(
                {},
                raw_text,
                headers,
                outcome="invalid_json",
                status_code=400,
                response={"detail": "body must be JSON"},
            )
        raise HTTPException(status_code=400, detail="body must be JSON")

    with state.lock:
        if state.fail_next > 0:
            state.fail_next -= 1
            state.record(
                body,
                raw_text,
                headers,
                outcome="failed_503",
                status_code=503,
                response={"detail": "lead pool temporarily unavailable"},
            )
            raise HTTPException(status_code=503, detail="lead pool temporarily unavailable")

        missing = [key for key in REQUIRED_FIELDS if not body.get(key)]
        if missing:
            state.record(
                body,
                raw_text,
                headers,
                outcome="invalid_422",
                status_code=422,
                response={"detail": {"missing_fields": missing}},
            )
            raise HTTPException(
                status_code=422, detail={"missing_fields": missing}
            )
        if body.get("source") not in ALLOWED_SOURCES:
            state.record(
                body,
                raw_text,
                headers,
                outcome="invalid_422",
                status_code=422,
                response={"detail": "unknown source"},
            )
            raise HTTPException(status_code=422, detail="unknown source")

        existing = state.find_existing(body)
        if existing is not None:
            state.record(
                body,
                raw_text,
                headers,
                outcome="duplicate",
                status_code=200,
                response={"lead_id": existing, "is_duplicate": True},
            )
            return JSONResponse(
                {"lead_id": existing, "is_duplicate": True}, status_code=200
            )

        lead_id = state.next_lead_id()
        state.remember(body, lead_id)
        state.record(
            body,
            raw_text,
            headers,
            outcome="created",
            status_code=201,
            response={"lead_id": lead_id, "is_duplicate": False},
        )
        return JSONResponse(
            {"lead_id": lead_id, "is_duplicate": False}, status_code=201
        )


@app.post("/_mock/fail-next")
async def fail_next(count: int = 4) -> dict[str, int]:
    with state.lock:
        state.fail_next = max(0, count)
        return {"fail_next": state.fail_next}


@app.post("/_mock/reset")
async def reset() -> dict[str, bool]:
    with state.lock:
        state.reset()
    return {"reset": True}


@app.get("/_mock/requests")
async def captured_requests() -> dict[str, Any]:
    with state.lock:
        return {"count": len(state.requests), "items": list(state.requests)}
