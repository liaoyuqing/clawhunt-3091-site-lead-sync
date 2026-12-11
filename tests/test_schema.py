"""The Alembic migration creates the required columns and constraints."""

from __future__ import annotations

from sqlalchemy import text


async def test_site_lead_sync_schema(engine):
    async with engine.connect() as conn:
        columns = {
            row[0]
            for row in (
                await conn.execute(
                    text(
                        "select column_name from information_schema.columns "
                        "where table_schema = current_schema() "
                        "and table_name = 'site_lead_sync'"
                    )
                )
            ).all()
        }
        unique_constraints = {
            row[0]
            for row in (
                await conn.execute(
                    text(
                        "select conname from pg_constraint "
                        "where conrelid = 'site_lead_sync'::regclass "
                        "and contype = 'u'"
                    )
                )
            ).all()
        }
    assert {
        "id",
        "org_id",
        "site_id",
        "ref_no",
        "source",
        "status",
        "lead_id",
        "payload",
        "payload_hash",
        "attempt_count",
        "next_retry_at",
        "last_error",
        "created_at",
        "updated_at",
        "deleted_at",
    }.issubset(columns)
    assert "uq_site_lead_sync_ref_no" in unique_constraints


async def test_dead_letter_table_schema_and_alembic_version(engine):
    async with engine.connect() as conn:
        columns = {
            row[0]
            for row in (
                await conn.execute(
                    text(
                        "select column_name from information_schema.columns "
                        "where table_schema = current_schema() "
                        "and table_name = 'site_lead_sync_dead'"
                    )
                )
            ).all()
        }
        version = (
            await conn.execute(text("select version_num from alembic_version"))
        ).scalar_one()
    assert {
        "id",
        "ref_no",
        "payload_hash",
        "last_error",
        "retry_count",
        "last_tried_at",
        "payload",
        "status",
        "resolved_at",
    }.issubset(columns)
    assert version == "0001_site_lead_sync"
