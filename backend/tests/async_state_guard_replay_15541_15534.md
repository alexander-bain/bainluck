# Job 32 · Async state guard replay

I fetched both pinned commits read-only and applied the Job 30 guard from eca3a78ff4 to temporary copies. In paired runs pytest ran the files in the listed order in one process. Python was 3.12.13, pytest 9.0.3 and pytest-asyncio 1.4.0.

| Pinned head | Test file | File alone | File then Kalshi | Did the guard name the file? |
| --- | --- | ---: | ---: | --- |
| #15541 at 10771f651db30c9ac07c3a3ffe0653c4dc12bea0 | test_live_blend_14780591_replay.py | 16 passed, exit 0 | 23 passed, exit 0 | No |
| #15534 at b7b70a0e6327351176f441c3686e1381a5580ed9 | test_bug_report_public_identity_privacy_15399.py | 19 passed, exit 0 | 26 passed, exit 0 | No |

A separate teardown trace confirmed both files left zero open installed loops, zero task engines in app.tasks.base and a factory with no memoization. The paired runs gave the same result under both the default allocator and PYTHONMALLOC=malloc. All seven Kalshi tests passed in each paired run.

The Kalshi assertion compares integers returned by id(). In a separate instrumented invocation of that exact test with PYTHONMALLOC=malloc, the assertion fired on attempt 422. A weak reference confirmed that the first loop was already collected before the second run. The two allocations had the same numeric id. This reproduces the assertion without either kind of leaked state. The cause of the original failure remains unverified. [Kalshi assertion](https://github.com/alexander-bain/bainluck/blob/10771f651db30c9ac07c3a3ffe0653c4dc12bea0/backend/tests/test_kalshi_sweep_session_maker_is_loop_scoped_4699.py#L209)

The clean file boundaries support the guard's current behavior. Master's backend tree at cb0ef892c3 is identical to the tree at 015b940564, where the 101,783-test scan recorded zero guard trips. The new guard's four controls and the five startup tests also passed.
