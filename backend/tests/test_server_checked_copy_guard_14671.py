"""#14671 Group 3 guard: no 'checked' wording in ORPHAN_PARTITION_RULE_TEXT."""

from __future__ import annotations

import re

from app.tasks.precompute_calibration import ORPHAN_PARTITION_RULE_TEXT


def test_orphan_partition_rule_text_replaces_checked_wording():
    assert not re.search(r"\bchecked\b", ORPHAN_PARTITION_RULE_TEXT, re.IGNORECASE)
    assert "verified against the rest of the field" in ORPHAN_PARTITION_RULE_TEXT
