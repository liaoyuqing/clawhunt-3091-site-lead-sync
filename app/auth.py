"""Employee authentication seam.

The worker ships with a single bearer token per process, read from the
environment.  In the integrated platform this dependency is replaced by the
S2-IAM employee session introspection; the call site does not change.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass

from fastapi import HTTPException, Request, status


@dataclass(frozen=True)
class Employee:
    employee_id: str
    role: str = "staff"


def require_employee(request: Request) -> Employee:
    expected = request.app.state.settings.site_admin_token
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="employee login required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not secrets.compare_digest(token.strip(), expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid employee token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return Employee(employee_id="emp_demo", role="staff")
