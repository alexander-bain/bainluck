"""Privacy classification for bug-report kinds that stay off public issue trackers (#15010)."""

from collections.abc import Mapping

PRIVATE_ONLY_REPORT_KINDS: frozenset[str] = frozenset({"guess_board_name_report"})


def is_private_only_bug_report(app_state: object) -> bool:
    """Return True when ``app_state['kind']`` belongs to a private-only report type.

    Board-name reports carry user-visible game identifiers (day, board, group code,
    entry id) that must remain in the owner's private admin queue and never be
    forwarded to a public GitHub issue or digest (#15010).
    """
    if not isinstance(app_state, Mapping):
        return False
    kind = app_state.get("kind")
    return isinstance(kind, str) and kind.strip() in PRIVATE_ONLY_REPORT_KINDS
