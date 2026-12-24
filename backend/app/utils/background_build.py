"""Is this page being built behind its reader? (#12529)

Set where a page is built that nobody waits for. Read where a kept copy may be too old for
a page that is going to be saved. This file imports nothing of the app, so every module can
import it.
"""

from __future__ import annotations

import contextvars

NOBODY_WAITS: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "nobody_waits_for_this_build", default=False
)
