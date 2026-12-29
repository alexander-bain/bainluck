#!/usr/bin/env python3
"""Read-only export and SHA-256 verification script for ``research_trial_manifests`` (#16355).

Strictly read-only: opens its session with ``SET TRANSACTION READ ONLY``, never
writes to Postgres, and defaults to unsealed metadata only.

Examples:
    DATABASE_URL=... python3 scripts/evals/export_trial_manifest.py --batch-id wave-12
    DATABASE_URL=... python3 scripts/evals/export_trial_manifest.py --trial-key wave-12-a --verify-only
    DATABASE_URL=... python3 scripts/evals/export_trial_manifest.py --trial-key wave-12-a --include-sealed
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.database import DATABASE_URL, build_connect_args  # noqa: E402
from app.services.trial_manifests import (  # noqa: E402
    export_trial_manifest,
    list_unsealed_trial_manifests,
)
from app.utils.trial_manifest_contract import (  # noqa: E402
    ManifestIntegrityError,
    ManifestNotFoundError,
)


async def _run(args: argparse.Namespace) -> int:
    db_url = args.database_url or DATABASE_URL
    engine = create_async_engine(
        db_url,
        connect_args=build_connect_args(db_url),
        pool_pre_ping=True,
    )
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with maker() as session:
            await session.execute(text("SET TRANSACTION READ ONLY"))
            if args.trial_key:
                # Always verify the digest in --verify-only mode without printing sealed payload.
                full = await export_trial_manifest(
                    session,
                    args.trial_key,
                    include_sealed=bool(args.include_sealed or args.verify_only),
                )
                if args.verify_only:
                    payload = {
                        "trial_key": full["trial_key"],
                        "manifest_sha256": full["manifest_sha256"],
                        "digest_verified": full["digest_verified"],
                        "is_historical_backfill": full["is_historical_backfill"],
                    }
                else:
                    payload = full
            else:
                rows = await list_unsealed_trial_manifests(
                    session, batch_id=args.batch_id, limit=args.limit
                )
                payload = {"count": len(rows), "manifests": rows}
        print(json.dumps(payload, sort_keys=True, indent=2))
        return 0
    except ManifestNotFoundError as exc:
        print(json.dumps({"error": "not_found", "detail": str(exc)}), file=sys.stderr)
        return 2
    except ManifestIntegrityError as exc:
        print(
            json.dumps({"error": "integrity_failed", "detail": str(exc)}),
            file=sys.stderr,
        )
        return 3
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only export/verify for research_trial_manifests (#16355)."
    )
    parser.add_argument("--trial-key", default=None, help="Single trial_key to export.")
    parser.add_argument("--batch-id", default=None, help="Optional batch_id filter for listing.")
    parser.add_argument("--limit", type=int, default=100, help="Max rows when listing (1..500).")
    parser.add_argument(
        "--include-sealed",
        action="store_true",
        help="Include sealed_payload (only valid with --trial-key; verifies SHA-256).",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Verify stored SHA-256 and print digest status without sealed_payload.",
    )
    parser.add_argument(
        "--database-url",
        default=None,
        help="Override DATABASE_URL (defaults to app environment).",
    )
    args = parser.parse_args(argv)
    if args.include_sealed and not args.trial_key:
        parser.error("--include-sealed requires --trial-key")
    if args.verify_only and not args.trial_key:
        parser.error("--verify-only requires --trial-key")
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
