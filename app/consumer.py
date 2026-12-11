"""Event consumer entry point.

Usage:
    python -m app.consumer path/to/event.json

The JSON envelope is validated and mapped, then one intake attempt is made.
Later attempts are handled by the retry worker (app.worker).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .config import Settings
from .db import create_database
from .lead_client import LeadPoolClient
from .mapping import MappingError
from .service import SyncService


async def consume_event(event: Mapping[str, Any], service: SyncService) -> dict[str, Any]:
    row = await service.handle_event(event)
    return {
        "ref_no": row.ref_no,
        "source": row.source,
        "status": row.status,
        "lead_id": row.lead_id,
        "attempt_count": row.attempt_count,
    }


async def _run(path: Path) -> dict[str, Any]:
    settings = Settings.from_env()
    engine, session_factory = create_database(settings.database_url)
    client = LeadPoolClient(
        settings.lead_pool_url,
        timeout_seconds=settings.lead_pool_timeout_seconds,
    )
    try:
        event = json.loads(path.read_text(encoding="utf-8"))
        service = SyncService(session_factory, client, settings=settings)
        return await consume_event(event, service)
    finally:
        await client.close()
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Consume one site lead sync event")
    parser.add_argument("event_file", type=Path)
    args = parser.parse_args(argv)
    try:
        result = asyncio.run(_run(args.event_file))
    except (MappingError, json.JSONDecodeError) as exc:
        print(f"invalid event: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
