"""Run the mock lead pool as a standalone local service.

Usage:
    python scripts/run_mock.py

Environment:
    MOCK_LEAD_POOL_HOST  bind host, default 127.0.0.1
    MOCK_LEAD_POOL_PORT  bind port, default 8001
"""

from __future__ import annotations

import os

import uvicorn


def main() -> None:
    host = os.environ.get("MOCK_LEAD_POOL_HOST", "127.0.0.1")
    port = int(os.environ.get("MOCK_LEAD_POOL_PORT", "8001"))
    uvicorn.run("mock_lead_pool.app:app", host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
