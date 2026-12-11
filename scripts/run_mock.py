"""Run the mock lead pool as a standalone local service.

Usage:
    python scripts/run_mock.py

Optional environment:
    MOCK_LEAD_POOL_HOST  bind host (default: uvicorn's loopback default)
    MOCK_LEAD_POOL_PORT  bind port (default 8001)
"""

from __future__ import annotations

import os

import uvicorn


def main() -> None:
    port = int(os.environ.get("MOCK_LEAD_POOL_PORT", "8001"))
    kwargs: dict[str, object] = {"port": port}
    host = os.environ.get("MOCK_LEAD_POOL_HOST", "").strip()
    if host:
        kwargs["host"] = host
    uvicorn.run("mock_lead_pool.app:app", log_level="info", **kwargs)


if __name__ == "__main__":
    main()
