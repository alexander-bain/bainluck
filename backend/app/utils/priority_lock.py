"""#10090: an asyncio lock whose URGENT waiters go first.

The preview claim lock (`LedgerRegistry.claim_lock`) serializes every ledger
publication of a venue process: receipt previews, stamp preparations, settles
and plain frames. Production 2026-11-01 21:2xZ (Kalshi): it was held ~17-20 s a
minute, and a receipt preview, the price a reader is waiting for, queued
behind stamp work for up to 259 ms. A receipt publication asks with
``urgent()`` and is handed the lock before any ordinary waiter; it still waits
for the holder in progress, never preempts it. Ordinary waiters keep FIFO
order among themselves, and urgent ones among theirs.

Any order between two waiters was already possible (it was decided by which
asked first), so the ledger's own checks, not the lock order, keep every
publication correct.

``yield_to_urgent()`` (#10090, 11/01 00:20Z: a receipt waited 575 ms behind
one 579 ms settle hold) lets a long holder hand the lock to a queued urgent
waiter between its own units of work and take it back next, ahead of every
ordinary waiter. A holder that never calls it is unchanged.
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import time


class PriorityLock:
    """`asyncio.Lock` (``async with lock``, ``locked()``) plus ``urgent()`` and ``reentry()``."""

    _REENTRY_SAFETY_MARGIN_S = 0.05

    def __init__(self) -> None:
        self._locked = False
        self._waiters: collections.deque = collections.deque()
        self._reentry: collections.deque = collections.deque()
        self._urgent: collections.deque = collections.deque()

    def locked(self) -> bool:
        return self._locked

    async def acquire(
        self,
        urgent: bool = False,
        *,
        reentry: bool = False,
        est_hold_s: float = 0.0,
        waiter_budget_s: float = 1.0,
    ) -> bool:
        if not self._locked and not self._waiters and not self._reentry and not self._urgent:
            self._locked = True
            return True
        waiter = asyncio.get_running_loop().create_future()
        if urgent:
            queue = self._urgent
            entry = waiter
        elif reentry:
            queue = self._reentry
            entry = (waiter, est_hold_s, waiter_budget_s)
        else:
            queue = self._waiters
            entry = (waiter, time.monotonic())
        queue.append(entry)
        try:
            await waiter
        except asyncio.CancelledError:
            if waiter.done() and not waiter.cancelled():
                # Handed the lock as the cancellation arrived: pass it on.
                self.release()
            else:
                with contextlib.suppress(ValueError):
                    queue.remove(entry)
            raise
        return True

    def _prune_front(self, queue: collections.deque, *, tuple_entry: bool) -> None:
        while queue:
            front = queue[0]
            fut = front[0] if tuple_entry else front
            if fut.done():
                queue.popleft()
            else:
                return

    def release(self) -> None:
        if not self._locked:
            raise RuntimeError("Lock is not acquired.")
        self._prune_front(self._urgent, tuple_entry=False)
        if self._urgent:
            self._urgent.popleft().set_result(True)  # ownership moves; still locked
            return
        self._prune_front(self._reentry, tuple_entry=True)
        self._prune_front(self._waiters, tuple_entry=True)
        if self._reentry and self._waiters:
            _, est_hold_s, budget_s = self._reentry[0]
            _, w_enqueued_at = self._waiters[0]
            w_elapsed = time.monotonic() - w_enqueued_at
            if w_elapsed + est_hold_s >= budget_s - self._REENTRY_SAFETY_MARGIN_S:
                self._waiters.popleft()[0].set_result(True)
            else:
                self._reentry.popleft()[0].set_result(True)
            return
        if self._reentry:
            self._reentry.popleft()[0].set_result(True)
            return
        if self._waiters:
            self._waiters.popleft()[0].set_result(True)
            return
        self._locked = False

    def urgent_waiting(self) -> bool:
        return any(not waiter.done() for waiter in self._urgent)

    async def yield_to_urgent(self) -> bool:
        """Holder only: when an urgent waiter is queued, hand it the lock and
        wait to get it back, first among ordinary waiters. True if it yielded."""
        if not self._locked or not self.urgent_waiting():
            return False
        waiter = asyncio.get_running_loop().create_future()
        self._waiters.appendleft((waiter, 0.0))
        self.release()
        try:
            # Shielded: a cancellation must not cancel the hand-back itself.
            await asyncio.shield(waiter)
        except asyncio.CancelledError:
            # The caller's `async with` will release the lock as it unwinds, so
            # it must own it again first: wait (the urgent holder's work is
            # short) without letting a second cancellation strand the wait.
            while not waiter.done():
                with contextlib.suppress(asyncio.CancelledError):
                    await asyncio.shield(waiter)
            raise
        return True

    async def __aenter__(self) -> None:
        await self.acquire()

    async def __aexit__(self, *exc) -> None:
        self.release()

    @contextlib.asynccontextmanager
    async def urgent(self):
        await self.acquire(urgent=True)
        try:
            yield
        finally:
            self.release()

    @contextlib.asynccontextmanager
    async def reentry(self, *, est_hold_s: float = 0.0, waiter_budget_s: float = 1.0):
        await self.acquire(reentry=True, est_hold_s=est_hold_s, waiter_budget_s=waiter_budget_s)
        try:
            yield
        finally:
            self.release()
