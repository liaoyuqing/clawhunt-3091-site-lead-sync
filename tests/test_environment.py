"""AC0: the suite really runs on PostgreSQL 16."""

from __future__ import annotations

from sqlalchemy import text


async def test_postgres_server_is_version_16(engine):
    async with engine.connect() as conn:
        version = (await conn.execute(text("show server_version"))).scalar_one()
        current_schema = (await conn.execute(text("select current_schema()"))).scalar_one()
    print(f"server_version={version} current_schema={current_schema}")
    assert version.startswith("16.")
    assert current_schema.startswith("ch3091_test_")
