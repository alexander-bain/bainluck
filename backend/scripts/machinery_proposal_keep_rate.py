#!/usr/bin/env python3
"""Print Keep rate by day for proposed machinery groupings (#14353).

Usage:
    # From a saved JSON payload (offline):
    python3 backend/scripts/machinery_proposal_keep_rate.py --input payload.json

    # Against an API server (uses $ADMIN_TOKEN from environment if set):
    python3 backend/scripts/machinery_proposal_keep_rate.py --url https://api.bainluck.com
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.utils.agent_origin import tagged  # noqa: E402
from app.utils.machinery_proposal_feedback import (  # noqa: E402
    compute_keep_rate_by_day,
    format_keep_rate_table,
)


def _fetch_remote(base_url: str) -> dict[str, Any]:
    endpoint = base_url.rstrip("/") + "/api/admin/ranking-judgments/machinery-proposals"
    headers = {"Accept": "application/json"}
    token = (os.getenv("ADMIN_TOKEN") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(endpoint, headers=tagged(endpoint, headers), method="GET")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _summarize_payload(payload: Any) -> dict[str, Any]:
    if isinstance(payload, dict) and "by_day" in payload and "overall" in payload:
        return payload
    if isinstance(payload, dict) and isinstance(payload.get("rows"), list):
        return compute_keep_rate_by_day(payload["rows"])
    if isinstance(payload, list):
        return compute_keep_rate_by_day(payload)
    raise ValueError("Input must contain by_day/overall or rows list")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print #14353 proposed grouping keep rate by day.")
    parser.add_argument("--input", type=Path, default=None, help="Optional offline JSON file.")
    parser.add_argument(
        "--url",
        default="https://api.bainluck.com",
        help="API base URL when reading remotely.",
    )
    parser.add_argument("--json", action="store_true", help="Print JSON summary instead of table.")
    args = parser.parse_args(argv)

    payload = (
        json.loads(args.input.read_text(encoding="utf-8"))
        if args.input is not None
        else _fetch_remote(args.url)
    )
    summary = _summarize_payload(payload)
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(format_keep_rate_table(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
