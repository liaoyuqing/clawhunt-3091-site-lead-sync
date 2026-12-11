"""Site admin endpoints for dead-letter inspection and manual retry."""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict

from .auth import Employee, require_employee
from .lead_client import LeadPoolError
from .service import DeadLetterNotFound, SyncService

router = APIRouter(prefix="/api/site-admin/lead-sync", tags=["site-admin"])


class FailureItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ref_no: str
    source: str
    company_name: str | None
    last_error: str
    retry_count: int
    last_tried_at: datetime
    created_at: datetime


class FailurePage(BaseModel):
    items: list[FailureItem]
    total: int
    limit: int
    offset: int


class RetryResponse(BaseModel):
    failure_id: uuid.UUID
    ref_no: str
    lead_id: str
    status: str
    resolved_at: datetime | None


def _service(request: Request) -> SyncService:
    return request.app.state.sync_service


@router.get("/failures", response_model=FailurePage)
async def list_failures(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _employee: Employee = Depends(require_employee),
) -> FailurePage:
    rows, total = await _service(request).list_failures(limit=limit, offset=offset)
    items = [
        FailureItem(
            id=row.id,
            ref_no=row.ref_no,
            source=str((row.payload or {}).get("source", "")),
            company_name=(row.payload or {}).get("company_name"),
            last_error=row.last_error,
            retry_count=row.retry_count,
            last_tried_at=row.last_tried_at,
            created_at=row.created_at,
        )
        for row in rows
    ]
    return FailurePage(items=items, total=total, limit=limit, offset=offset)


@router.post("/{failure_id}/retry", response_model=RetryResponse)
async def retry_failure(
    failure_id: uuid.UUID,
    request: Request,
    _employee: Employee = Depends(require_employee),
) -> RetryResponse:
    try:
        row, dead = await _service(request).retry_dead(failure_id)
    except DeadLetterNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="dead-letter entry not found or already resolved",
        )
    except LeadPoolError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"lead pool retry failed: {exc}",
        ) from exc
    return RetryResponse(
        failure_id=dead.id,
        ref_no=row.ref_no,
        lead_id=str(row.lead_id),
        status=row.status,
        resolved_at=dead.resolved_at,
    )
