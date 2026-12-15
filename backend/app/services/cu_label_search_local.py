"""Single-process, explicitly injected practice catalog. No production registration.

Only the ordinary server's pure title scorer is used. The local session holds
one pending preview per account. Nothing here calls a remote search service.
"""

from __future__ import annotations

import asyncio
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import HTTPException, Request
from pydantic import Field

from app.utils.cu_label_inbox import Strict, fingerprint
from app.services.cu_played_local import History
from app.utils.label_wording import has_label_text
from app.utils.search_match_class import Evidence, rank, tokens


class PreviewBody(Strict):
    batch_id: str = Field(pattern=r"^label-cu-[0-9a-f]{32}$")
    item_key: str = Field(pattern=r"^[0-9a-f]{64}$")
    position: int = Field(ge=1, le=10)
    query: str = Field(min_length=2, max_length=150)


@dataclass(frozen=True)
class Title:
    ref: int
    category: str
    title: str
    # The producer supplies all equivalent ID/subject tags before screening.
    tags: tuple[str, ...] = ()

    def evidence(self) -> set[str]:
        return {f"m{self.ref}", *self.tags}


@dataclass(frozen=True)
class _Pending:
    binding: tuple[str, str, int]
    until: datetime
    receipt: str
    retry_digest: str
    first: Title | None


class LocalCatalog:
    def __init__(
        self,
        rows: tuple[Title, ...],
        *,
        reserved: frozenset[str],
        history: History | None = None,
    ):
        self._history = history
        if (not rows and not history) or len({row.ref for row in rows}) != len(rows):
            raise ValueError("Missing or repeated title")
        if any(
            row.ref < 1
            or not has_label_text(row.title)
            or len(row.title) > 360
            or not row.category
            or reserved.intersection(row.evidence())
            for row in rows
        ):
            raise ValueError("Supply only screened practice titles")
        self._rows = tuple(rows)
        self._version = fingerprint(
            [[r.ref, r.category, r.title, list(r.tags)] for r in rows]
        )
        self._reserved = frozenset(reserved)
        self._pending: dict[int, _Pending] = {}

    def accepts(self, book: dict) -> bool:
        for row in book["active"]["items"]:
            task = row["task"]
            if self._reserved.intersection(task["aliases"]) or any(
                f"m{ref}" in self._reserved for ref in task["refs"]
            ):
                return False
            if task["purpose"] == "played" and (
                not self._history or not self._history.accepts(task)
            ):
                return False
            if task["purpose"] != "lookup":
                continue
            if not any(
                t.ref == task["refs"][0] and t.category == task["category"]
                for t in self._rows
            ):
                return False
            # A copied result would prime the wording before the reviewer types.
            scenario = f"{task['prompt']} {task['panels'][0]['title']}".casefold()
            if any(t.title.casefold() in scenario for t in self._rows):
                return False
        return True

    def reveal(self, uid: int, book: dict, body: PreviewBody, now: datetime) -> dict:
        active = book["active"]
        if (
            active["batch"] != body.batch_id
            or body.position != len(active["done"]) + 1
            or body.position > len(active["items"])
            or not self.accepts(book)
        ):
            raise HTTPException(409, "Refresh this assignment.")
        item = active["items"][body.position - 1]
        if item["key"] != body.item_key or item["task"]["purpose"] != "lookup":
            raise HTTPException(422, "Check the search assignment.")
        binding = (body.batch_id, body.item_key, body.position)
        self._pending = {k: p for k, p in self._pending.items() if p.until > now}
        pending = self._pending.get(uid)
        if pending and pending.binding == binding:
            if pending.retry_digest != fingerprint([pending.receipt, body.query]):
                raise HTTPException(409, "Use the original search or skip.")
        else:
            # Rank assumes SQL has retrieved candidates. On the practice fixture
            # require a shared token first, or an unrelated title always wins.
            category = item["task"]["category"]
            words = set(tokens(body.query))
            candidates = [
                (Evidence(name=r.title), r)
                for r in self._rows
                if r.category == category and words.intersection(tokens(r.title))
            ]
            results = rank(body.query, candidates)
            receipt = secrets.token_hex(32)
            pending = _Pending(
                binding,
                min(
                    now + timedelta(minutes=10),
                    datetime.fromisoformat(active["expires"]),
                ),
                receipt,
                fingerprint([receipt, body.query]),
                results[0] if results else None,
            )
            self._pending[uid] = pending
            asyncio.get_running_loop().call_later(
                (pending.until - now).total_seconds(), self._expire, uid, pending.until
            )
        return dict(
            batch_id=body.batch_id,
            item_key=body.item_key,
            position=body.position,
            receipt=pending.receipt,
            first_title=pending.first.title if pending.first else None,
        )

    def verified(
        self,
        uid: int,
        batch: str,
        key: str,
        position: int,
        token: str | None,
        now: datetime,
    ) -> dict:
        pending = self._pending.get(uid)
        if (
            not pending
            or pending.until <= now
            or pending.binding != (batch, key, position)
            or not token
            or not hmac.compare_digest(pending.receipt, token)
        ):
            raise HTTPException(409, "Check the search again or skip.")
        return dict(
            first_id=pending.first.ref if pending.first else None, catalog=self._version
        )

    def _expire(self, uid: int, until: datetime) -> None:
        pending = self._pending.get(uid)
        if pending and pending.until == until:
            self._pending.pop(uid)

    def finish(self, uid: int, key: str) -> None:
        pending = self._pending.get(uid)
        if pending and pending.binding[1] == key:
            self._pending.pop(uid)


def catalog(request: Request) -> LocalCatalog | None:
    instance = getattr(request.app.state, "local_label_search", None)
    if (
        not isinstance(instance, LocalCatalog)
        or not request.client
        or request.client.host not in {"127.0.0.1", "::1"}
        or request.url.hostname not in {"127.0.0.1", "::1", "localhost"}
        or any(
            k in request.headers
            for k in ("forwarded", "x-forwarded-for", "x-forwarded-host")
        )
    ):
        return None
    return instance


def available(request: Request, book: dict) -> bool:
    if not any(
        r["task"]["purpose"] in ("lookup", "played") for r in book["active"]["items"]
    ):
        return True
    local = catalog(request)
    return local is not None and local.accepts(book)
