"""HTTP client for the site lead pool intake contract."""

from __future__ import annotations

import httpx


class LeadPoolError(RuntimeError):
    """A lead pool call failed; the message is safe to persist as last_error."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class IntakeResult:
    def __init__(self, lead_id: str, is_duplicate: bool, status_code: int) -> None:
        self.lead_id = lead_id
        self.is_duplicate = is_duplicate
        self.status_code = status_code

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        return (
            f"IntakeResult(lead_id={self.lead_id!r}, "
            f"is_duplicate={self.is_duplicate!r}, status_code={self.status_code})"
        )


class LeadPoolClient:
    """Thin async wrapper around POST /api/leads/intake."""

    def __init__(
        self,
        base_url: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_seconds: float = 5.0,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            transport=transport,
            timeout=timeout_seconds,
        )

    async def intake(self, payload: dict) -> IntakeResult:
        headers = {
            "Content-Type": "application/json",
            "Idempotency-Key": str(payload.get("ref_no", "")),
        }
        try:
            response = await self._client.post(
                "/api/leads/intake", json=payload, headers=headers
            )
        except httpx.HTTPError as exc:  # network, timeout, protocol
            raise LeadPoolError(
                f"lead pool transport failure: {exc.__class__.__name__}"
            ) from exc

        if response.status_code >= 500:
            raise LeadPoolError(
                f"lead pool HTTP {response.status_code}", response.status_code
            )
        if response.status_code >= 400:
            raise LeadPoolError(
                f"lead pool rejected payload with HTTP {response.status_code}",
                response.status_code,
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise LeadPoolError("lead pool returned a non-JSON body") from exc

        lead_id = str(body.get("lead_id") or "").strip()
        if not lead_id:
            raise LeadPoolError("lead pool response did not contain lead_id")
        return IntakeResult(
            lead_id=lead_id,
            is_duplicate=bool(body.get("is_duplicate")),
            status_code=response.status_code,
        )

    async def close(self) -> None:
        await self._client.aclose()
