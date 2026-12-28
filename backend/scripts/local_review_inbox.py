"""Local-only handoff to the existing private /grade/label inbox.

No remote host, application connection string, credential, schema change, user
creation or grade submission. Use an existing, peer-authenticated scratch DB.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from fastapi import HTTPException
from starlette.requests import Request as ASGIRequest

from app.services import private_card_drafts as drafts
from app.utils import unified_labeling as labels


def _request(batch: dict) -> ASGIRequest:
    """Feed an in-memory ASGI body to the inbox parser without an HTTP client."""
    payload = json.dumps(batch, ensure_ascii=False, allow_nan=False).encode()

    async def receive():
        return {"type": "http.request", "body": payload, "more_body": False}

    return ASGIRequest({"type": "http", "method": "POST"}, receive)


async def validate_batch(batch: dict) -> list[dict]:
    """Use the importer's real schema, copy guards and ordering checks."""
    try:
        _, items = await drafts._read_import(_request(batch))
    except HTTPException:
        raise ValueError("invalid_preview_batch") from None
    return items


async def _save_and_reopen(batch: dict, sessions) -> int:
    expected = await validate_batch(batch)
    batch_id = batch["batch_id"]
    async with sessions() as db:
        receipt = await drafts.import_batch(db, _request(batch))
        if receipt != {"batch_id": batch_id, "count": len(expected)}:
            raise ValueError("receipt_mismatch")

    # A fresh read of the owner's list catches a missing or archived batch.
    # Build the same display payload without recording an owner impression.
    async with sessions() as db:
        specs = await drafts.listing(db, drafts._owner(), {})
        spec = next((s for s in specs if s["batch_id"] == batch_id), None)
        if spec is None:
            raise ValueError("batch_not_listed")
        actual = labels.get_mixed_batch_items(batch_id, spec_override=spec)
        if [(r["item_key"], r["card"]) for r in actual] != [
            (r["item_key"], r["card"]) for r in expected
        ]:
            raise ValueError("review_mismatch")
        return len(actual)


async def save_and_verify(batch: dict, directory: Path) -> int:
    import pwd

    import asyncpg
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    socket_dir = directory.resolve(strict=True)
    info = socket_dir.stat()
    if (
        info.st_uid != os.getuid()
        or info.st_mode & 0o077
        or not (socket_dir / ".s.PGSQL.5432").is_socket()
    ):
        raise ValueError("private_local_socket_required")

    async def connect():
        conn = await asyncpg.connect(
            host=str(socket_dir),
            port=5432,
            user=pwd.getpwuid(os.getuid()).pw_name,
            database="bainluck_review",
            password="",  # Do not inherit a password from the environment.
            ssl=False,
            passfile=os.devnull,
            timeout=5,
        )
        isolated = False
        try:
            isolated = await conn.fetchval(
                "SELECT inet_server_addr() IS NULL AND current_database() = 'bainluck_review' "
                "AND current_setting('listen_addresses') = ''"
            )
            if not isolated:
                raise ValueError("isolated_review_database_required")
            return conn
        finally:
            if not isolated:
                await conn.close()

    engine = create_async_engine(
        "postgresql+asyncpg://", async_creator=connect, poolclass=NullPool
    )
    try:
        return await _save_and_reopen(batch, async_sessionmaker(engine))
    finally:
        await engine.dispose()
