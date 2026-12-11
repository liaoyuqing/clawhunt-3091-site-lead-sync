"""Idempotent event ingestion, retry scheduling and dead-letter handling."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .config import Settings
from .lead_client import LeadPoolClient, LeadPoolError
from .mapping import FOLLOWUP_NOTE_DUPLICATE, map_event, payload_hash
from .models import (
    DEAD_OPEN,
    DEAD_RESOLVED,
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_SYNCED,
    SiteLeadSync,
    SiteLeadSyncDead,
)

logger = logging.getLogger(__name__)


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class DeadLetterNotFound(LookupError):
    """The requested dead-letter row is missing or already resolved."""


def _uuid_or_none(value: Any) -> uuid.UUID | None:
    if value in (None, ""):
        return None
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


class SyncService:
    """Owns the site_lead_sync state machine.

    Retries are scheduled with an injectable clock so tests advance time
    instead of sleeping for 1/5/30 minutes.
    """

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        lead_client: LeadPoolClient,
        clock: Clock | None = None,
        settings: Settings | None = None,
        retry_delays_seconds: tuple[int, ...] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._lead_client = lead_client
        self._clock = clock or SystemClock()
        if retry_delays_seconds is not None:
            self._retry_delays = tuple(retry_delays_seconds)
        elif settings is not None:
            self._retry_delays = settings.retry_delays_seconds
        else:
            self._retry_delays = (60, 300, 1800)

    @property
    def retry_delays_seconds(self) -> tuple[int, ...]:
        return self._retry_delays

    @property
    def max_attempts(self) -> int:
        return 1 + len(self._retry_delays)

    async def handle_event(self, event: Mapping[str, Any]) -> SiteLeadSync:
        """Consume one event.

        The first intake attempt happens in the caller's request; later
        attempts are picked up by :meth:`run_due`.  Re-consuming the same
        ref_no never creates a second lead.
        """

        payload = map_event(event)
        ref_no = payload["ref_no"]
        digest = payload_hash(payload)
        event_id = str(event.get("id") or "") or None

        async with self._session_factory() as session:
            await session.execute(
                pg_insert(SiteLeadSync)
                .values(
                    id=uuid.uuid4(),
                    org_id=_uuid_or_none(event.get("org_id")),
                    site_id=_uuid_or_none(event.get("site_id")),
                    ref_no=ref_no,
                    source=payload["source"],
                    status=STATUS_PENDING,
                    payload=payload,
                    payload_hash=digest,
                    attempt_count=0,
                    last_event_id=event_id,
                )
                .on_conflict_do_nothing(index_elements=[SiteLeadSync.ref_no])
            )
            row = (
                await session.execute(
                    select(SiteLeadSync)
                    .where(SiteLeadSync.ref_no == ref_no)
                    .with_for_update()
                )
            ).scalar_one()

            if row.attempt_count > 0:
                # The event was already consumed (success, scheduled retry or
                # final failure); a duplicate must not make another outbound
                # request.
                logger.info("event already consumed ref_no=%s", ref_no)
                await session.commit()
                return row

            payload = await self._maybe_mark_resubmission(session, row, payload)
            await self._attempt(session, row, self._clock.now())
            await session.commit()
            return row

    async def run_due(self, limit: int = 50) -> int:
        """Process every retry whose next_retry_at has passed."""

        now = self._clock.now()
        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    select(SiteLeadSync)
                    .where(
                        SiteLeadSync.status == STATUS_FAILED,
                        SiteLeadSync.next_retry_at.is_not(None),
                        SiteLeadSync.next_retry_at <= now,
                    )
                    .order_by(SiteLeadSync.next_retry_at)
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
            ).scalars().all()
            for row in rows:
                await self._attempt(session, row, now)
            await session.commit()
            return len(rows)

    async def retry_dead(self, failure_id: uuid.UUID) -> tuple[SiteLeadSync, SiteLeadSyncDead]:
        """Admin-triggered retry of one dead-letter row."""

        now = self._clock.now()
        async with self._session_factory() as session:
            dead = (
                await session.execute(
                    select(SiteLeadSyncDead)
                    .where(
                        SiteLeadSyncDead.id == failure_id,
                        SiteLeadSyncDead.status == DEAD_OPEN,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if dead is None:
                raise DeadLetterNotFound(str(failure_id))

            dead.retry_count += 1
            dead.last_tried_at = now
            try:
                result = await self._lead_client.intake(dict(dead.payload))
            except LeadPoolError as exc:
                dead.last_error = str(exc)[:500]
                await session.commit()
                raise

            row = (
                await session.execute(
                    select(SiteLeadSync)
                    .where(SiteLeadSync.ref_no == dead.ref_no)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if row is None:
                row = SiteLeadSync(
                    id=uuid.uuid4(),
                    org_id=dead.org_id,
                    site_id=dead.site_id,
                    ref_no=dead.ref_no,
                    source=dead.payload.get("source", "website_join"),
                    status=STATUS_PENDING,
                    payload=dead.payload,
                    payload_hash=dead.payload_hash,
                    attempt_count=0,
                )
                session.add(row)
                await session.flush()

            row.status = STATUS_SYNCED
            row.lead_id = result.lead_id
            row.last_error = None
            row.next_retry_at = None
            row.attempt_count += 1
            row.updated_at = now

            dead.status = DEAD_RESOLVED
            dead.resolved_at = now
            dead.last_error = str(dead.last_error or "")

            await session.commit()
            logger.info("dead letter retried ref_no=%s lead_id=%s", row.ref_no, row.lead_id)
            return row, dead

    async def list_failures(
        self, limit: int = 20, offset: int = 0
    ) -> tuple[list[SiteLeadSyncDead], int]:
        async with self._session_factory() as session:
            total = (
                await session.execute(
                    select(func.count())
                    .select_from(SiteLeadSyncDead)
                    .where(SiteLeadSyncDead.status == DEAD_OPEN)
                )
            ).scalar_one()
            rows = (
                await session.execute(
                    select(SiteLeadSyncDead)
                    .where(SiteLeadSyncDead.status == DEAD_OPEN)
                    .order_by(SiteLeadSyncDead.created_at.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).scalars().all()
            return list(rows), int(total)

    async def _maybe_mark_resubmission(
        self,
        session: AsyncSession,
        row: SiteLeadSync,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Attach the resubmission note when this mobile already has a lead.

        The lead pool is the final judge of duplicates, but checking our own
        synced projection first lets the request itself carry the note
        required by the contract instead of learning about the duplicate only
        from the response.
        """

        if payload.get("followup_note") or not payload.get("mobile"):
            return payload
        statement = select(SiteLeadSync.id).where(
            SiteLeadSync.ref_no != row.ref_no,
            SiteLeadSync.status == STATUS_SYNCED,
            SiteLeadSync.deleted_at.is_(None),
            SiteLeadSync.payload["mobile"].astext == payload["mobile"],
        )
        if row.org_id is not None:
            statement = statement.where(SiteLeadSync.org_id == row.org_id)
        prior = (await session.execute(statement.limit(1))).first()
        if prior is None:
            return payload

        enriched = dict(payload)
        enriched["followup_note"] = FOLLOWUP_NOTE_DUPLICATE
        row.payload = enriched
        row.payload_hash = payload_hash(enriched)
        return enriched

    async def _attempt(
        self, session: AsyncSession, row: SiteLeadSync, now: datetime
    ) -> None:
        row.attempt_count += 1
        row.updated_at = now
        try:
            result = await self._lead_client.intake(dict(row.payload))
        except LeadPoolError as exc:
            row.last_error = str(exc)[:500]
            row.next_retry_at = None
            if row.attempt_count >= self.max_attempts:
                row.status = STATUS_FAILED
                session.add(
                    SiteLeadSyncDead(
                        id=uuid.uuid4(),
                        org_id=row.org_id,
                        site_id=row.site_id,
                        ref_no=row.ref_no,
                        payload_hash=row.payload_hash,
                        payload=row.payload,
                        last_error=row.last_error,
                        retry_count=row.attempt_count,
                        last_tried_at=now,
                        status=DEAD_OPEN,
                    )
                )
                logger.error(
                    "lead intake exhausted ref_no=%s attempts=%s error=%s",
                    row.ref_no,
                    row.attempt_count,
                    row.last_error,
                )
            else:
                # The application is marked failed while the retry is still
                # scheduled, so operators see the failure immediately.
                row.status = STATUS_FAILED
                delay = self._retry_delays[row.attempt_count - 1]
                row.next_retry_at = now + timedelta(seconds=delay)
                logger.warning(
                    "lead intake failed ref_no=%s attempt=%s retry_in=%ss error=%s",
                    row.ref_no,
                    row.attempt_count,
                    delay,
                    row.last_error,
                )
            return

        row.status = STATUS_SYNCED
        row.lead_id = result.lead_id
        row.last_error = None
        row.next_retry_at = None
        logger.info(
            "lead synced ref_no=%s lead_id=%s duplicate=%s",
            row.ref_no,
            result.lead_id,
            result.is_duplicate,
        )
