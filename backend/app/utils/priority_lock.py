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


class PriorityLock:
    """`asyncio.Lock` (``async with lock``, ``locked()``) plus ``urgent()`` and ``reentry()``.

    Priority order: ``_urgent`` (FIFO) -> ``_reentry`` (FIFO) -> ``_waiters`` (FIFO).
    ``reentry()`` resumes an interrupted multi-event batch ahead of newly queued
    ordinary waiters while still yielding to urgent receipt previews.
    """

    def __init__(self) -> None:
        self._locked = False
        self._waiters: collections.deque = collections.deque()
        self._reentry: collections.deque = collections.deque()
        self._urgent: collections.deque = collections.deque()
        self._parked: list = []

    def locked(self) -> bool:
        return self._locked

    def _evict_parked_for(self, pool) -> list:
        """Pop parked entries matching ``pool`` (or all when ``pool`` is None)."""
        if not self._parked:
            return []
        kept = []
        tasks = []
        for token in self._parked:
            parked_pool, release_cb = token
            if pool is None or parked_pool is None or parked_pool is pool:
                task = release_cb()
                if task is not None:
                    tasks.append(task)
            else:
                kept.append(token)
        self._parked = kept
        return tasks

    def urgent_is_independent(self, pool) -> bool:
        """True iff ``pool`` is known and every live urgent waiter uses a different pool."""
        if pool is None:
            return False
        saw_live = False
        for waiter, waiter_pool in self._urgent:
            if waiter.done():
                continue
            saw_live = True
            if waiter_pool is None or waiter_pool is pool:
                return False
        return saw_live

    def register_parked(self, pool, release_cb):
        """Register a parked clean connection while only independent urgents wait.

        Returns an opaque token for ``unregister_parked``, or ``None`` if parking
        is unsafe (unknown pool or a same-pool/uncertain urgent waiter is already
        queued). Returning ``None`` leaves ownership with the caller.
        """
        if not self.urgent_is_independent(pool):
            return None
        token = (pool, release_cb)
        self._parked.append(token)
        return token

    def unregister_parked(self, token) -> None:
        if token is None:
            return
        with contextlib.suppress(ValueError):
            self._parked.remove(token)

    async def acquire(
        self, urgent: bool = False, *, reentry: bool = False, pool=None
    ) -> bool:
        if not self._locked and not self._waiters and not self._reentry and not self._urgent:
            self._locked = True
            if urgent and self._parked:
                release_tasks = self._evict_parked_for(pool)
                if release_tasks:
                    try:
                        await asyncio.gather(
                            *(asyncio.shield(t) for t in release_tasks),
                            return_exceptions=True,
                        )
                    except asyncio.CancelledError:
                        self.release()
                        raise
            return True
        if urgent:
            queue = self._urgent
        elif reentry:
            queue = self._reentry
        else:
            queue = self._waiters
        waiter = asyncio.get_running_loop().create_future()
        entry = (waiter, pool) if urgent else waiter
        queue.append(entry)
        release_tasks = self._evict_parked_for(pool) if urgent else []
        try:
            if release_tasks:
                await asyncio.gather(
                    *(asyncio.shield(t) for t in release_tasks),
                    return_exceptions=True,
                )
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

    def release(self) -> None:
        if not self._locked:
            raise RuntimeError("Lock is not acquired.")
        for queue in (self._urgent, self._reentry, self._waiters):
            while queue:
                item = queue.popleft()
                waiter = item[0] if isinstance(item, tuple) else item
                if not waiter.done():
                    waiter.set_result(True)  # ownership moves; still locked
                    return
        self._locked = False

    def urgent_waiting(self) -> bool:
        return any(not waiter.done() for waiter, _pool in self._urgent)

    async def yield_to_urgent(self) -> bool:
        """Holder only: when an urgent waiter is queued, hand it the lock and
        wait to get it back, first among ordinary waiters. True if it yielded."""
        if not self._locked or not self.urgent_waiting():
            return False
        waiter = asyncio.get_running_loop().create_future()
        self._waiters.appendleft(waiter)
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
    async def urgent(self, pool=None):
        await self.acquire(urgent=True, pool=pool)
        try:
            yield
        finally:
            self.release()

    @contextlib.asynccontextmanager
    async def reentry(self):
        await self.acquire(reentry=True)
        try:
            yield
        finally:
            self.release()
