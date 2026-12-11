"""Retry worker.

Run continuously:

    python -m app.worker

or process the currently due retries once:

    python -m app.worker --once
"""

from __future__ import annotations

import argparse
import asyncio
import json

from .config import Settings
from .db import create_database
from .lead_client import LeadPoolClient
from .service import SyncService


async def _run(once: bool, interval: float) -> int:
    settings = Settings.from_env()
    engine, session_factory = create_database(settings.database_url)
    client = LeadPoolClient(
        settings.lead_pool_url,
        timeout_seconds=settings.lead_pool_timeout_seconds,
    )
    service = SyncService(session_factory, client, settings=settings)
    processed = 0
    try:
        while True:
            processed += await service.run_due()
            if once:
                return processed
            await asyncio.sleep(interval)
    finally:
        await client.close()
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Site lead sync retry worker")
    parser.add_argument("--once", action="store_true", help="process due retries once")
    parser.add_argument("--interval", type=float, default=5.0)
    args = parser.parse_args(argv)
    processed = asyncio.run(_run(args.once, args.interval))
    if args.once:
        print(json.dumps({"processed": processed}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
