"""#15245 Child A — Oddly Fun explicit email opt-in & immediate stop state.

Reuses ``User.email_preferences`` JSONB (no new DB column or migration) to
track explicit ``oddly_fun`` consent, Pacific opt-in day (so the first mail is
tomorrow at the earliest), idempotent stops, and provider suppression mirroring.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Mapping, Optional, Protocol
from zoneinfo import ZoneInfo

ODDLY_FUN_PREF_KEY = "oddly_fun"
ODDLY_FUN_OPT_IN_DAY_KEY = "oddly_fun_opt_in_day_pt"
ODDLY_FUN_UPDATED_AT_KEY = "oddly_fun_updated_at"
ODDLY_FUN_STOPPED_AT_KEY = "oddly_fun_stopped_at"
ODDLY_FUN_SUPPRESSED_KEY = "oddly_fun_suppressed"
ODDLY_FUN_SUPPRESSED_AT_KEY = "oddly_fun_suppressed_at"
ODDLY_FUN_SUPPRESSION_REASON_KEY = "oddly_fun_suppression_reason"

ODDLY_FUN_STOP_CONFIRMATION = "Your Oddly Fun emails are off."

_PACIFIC_TZ = ZoneInfo("America/Los_Angeles")


class OddlyFunListAdapter(Protocol):
    """Contract connecting `oddly_fun` consent with an email service list/suppression."""

    def sync_opt_in(self, *, user_id: int, email: Optional[str], opt_in_day_pt: str) -> None:
        raise NotImplementedError

    def sync_stop(self, *, user_id: int, email: Optional[str]) -> None:
        raise NotImplementedError

    def is_suppressed(self, *, user_id: Optional[int], email: Optional[str]) -> bool:
        raise NotImplementedError


class NullOddlyFunListAdapter:
    """Default no-op adapter while the founder's sending service account is pending."""

    def sync_opt_in(self, *, user_id: int, email: Optional[str], opt_in_day_pt: str) -> None:
        return None

    def sync_stop(self, *, user_id: int, email: Optional[str]) -> None:
        return None

    def is_suppressed(self, *, user_id: Optional[int], email: Optional[str]) -> bool:
        return False


_LIST_ADAPTER: OddlyFunListAdapter = NullOddlyFunListAdapter()


def get_oddly_fun_list_adapter() -> OddlyFunListAdapter:
    """Return the active list/suppression adapter."""
    return _LIST_ADAPTER


def set_oddly_fun_list_adapter(adapter: OddlyFunListAdapter) -> None:
    """Swap the list/suppression adapter (used when wiring provider integration or tests)."""
    global _LIST_ADAPTER
    _LIST_ADAPTER = adapter


def current_pacific_game_day(now: Optional[datetime] = None) -> date:
    """Return the current Pacific calendar date (`America/Los_Angeles`)."""
    ref = _coerce_utc(now) or datetime.now(timezone.utc)
    return ref.astimezone(_PACIFIC_TZ).date()


def is_usable_account_email(email: Optional[str]) -> bool:
    """Return True for a deliverable account email (including Apple Private Relay)."""
    if not isinstance(email, str):
        return False
    cleaned = email.strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return False
    if cleaned.count("@") != 1:
        return False
    local, domain = cleaned.split("@", 1)
    if not local or not domain or "." not in domain:
        return False
    if domain.startswith(".") or domain.endswith("."):
        return False
    return True


def _coerce_utc(raw: Any) -> Optional[datetime]:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.astimezone(timezone.utc) if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return None


def _parse_iso_date(raw: Any) -> Optional[date]:
    if isinstance(raw, date) and not isinstance(raw, datetime):
        return raw
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def apply_explicit_oddly_fun_preference(
    existing: Optional[Mapping[str, Any]],
    *,
    enabled: bool,
    now: Optional[datetime] = None,
    event_at: Optional[datetime] = None,
) -> tuple[dict[str, Any], bool]:
    """Update `oddly_fun` consent explicitly while preserving other mail choices.

    Returns ``(updated_prefs, changed)``. A lagging local opt-in whose
    ``event_at`` is not newer than a recorded stop or service suppression never
    overrides off/suppressed state.
    """
    prefs = dict(existing) if isinstance(existing, Mapping) else {}
    ref_now = _coerce_utc(now) or datetime.now(timezone.utc)
    now_iso = ref_now.isoformat()
    was_enabled = bool(prefs.get(ODDLY_FUN_PREF_KEY, False))

    if enabled:
        suppressed = bool(prefs.get(ODDLY_FUN_SUPPRESSED_KEY, False))
        suppressed_at = _coerce_utc(prefs.get(ODDLY_FUN_SUPPRESSED_AT_KEY))
        stopped_at = _coerce_utc(prefs.get(ODDLY_FUN_STOPPED_AT_KEY))
        ev_utc = _coerce_utc(event_at)
        if ev_utc is not None:
            if (suppressed or not was_enabled) and suppressed_at and ev_utc <= suppressed_at:
                return prefs, False
            if not was_enabled and stopped_at and ev_utc <= stopped_at:
                return prefs, False

        changed = (not was_enabled) or suppressed
        prefs[ODDLY_FUN_PREF_KEY] = True
        if not was_enabled or not _parse_iso_date(prefs.get(ODDLY_FUN_OPT_IN_DAY_KEY)):
            prefs[ODDLY_FUN_OPT_IN_DAY_KEY] = current_pacific_game_day(ref_now).isoformat()
        prefs[ODDLY_FUN_UPDATED_AT_KEY] = now_iso
        prefs.pop(ODDLY_FUN_SUPPRESSED_KEY, None)
        prefs.pop(ODDLY_FUN_SUPPRESSED_AT_KEY, None)
        prefs.pop(ODDLY_FUN_SUPPRESSION_REASON_KEY, None)
        return prefs, changed

    # Explicit stop / disable.
    if not was_enabled:
        prefs[ODDLY_FUN_PREF_KEY] = False
        return prefs, False

    prefs[ODDLY_FUN_PREF_KEY] = False
    prefs[ODDLY_FUN_UPDATED_AT_KEY] = now_iso
    prefs[ODDLY_FUN_STOPPED_AT_KEY] = now_iso
    return prefs, True


def apply_service_suppression_mirror(
    existing: Optional[Mapping[str, Any]],
    *,
    reason: str = "service_stop",
    event_at: Optional[datetime] = None,
) -> tuple[dict[str, Any], bool]:
    """Mirror service stop/bounce/complaint suppression into ``User.email_preferences``."""
    prefs = dict(existing) if isinstance(existing, Mapping) else {}
    ref_at = _coerce_utc(event_at) or datetime.now(timezone.utc)
    was_enabled = bool(prefs.get(ODDLY_FUN_PREF_KEY, False))
    was_suppressed = bool(prefs.get(ODDLY_FUN_SUPPRESSED_KEY, False))

    if not was_enabled and was_suppressed:
        return prefs, False

    prefs[ODDLY_FUN_PREF_KEY] = False
    prefs[ODDLY_FUN_SUPPRESSED_KEY] = True
    prefs[ODDLY_FUN_SUPPRESSED_AT_KEY] = ref_at.isoformat()
    prefs[ODDLY_FUN_SUPPRESSION_REASON_KEY] = str(reason or "service_stop")
    prefs[ODDLY_FUN_UPDATED_AT_KEY] = ref_at.isoformat()
    return prefs, True


def can_send_oddly_fun_reminder(
    email: Optional[str],
    prefs: Optional[Mapping[str, Any]],
    *,
    send_day_pt: date,
    list_adapter: Optional[OddlyFunListAdapter] = None,
    user_id: Optional[int] = None,
) -> tuple[bool, str]:
    """Verify consent, non-suppression, usable address, and tomorrow-earliest day rule."""
    if not is_usable_account_email(email):
        return False, "unusable_email"
    p = prefs if isinstance(prefs, Mapping) else {}
    if not bool(p.get(ODDLY_FUN_PREF_KEY, False)):
        return False, "not_opted_in"
    if bool(p.get(ODDLY_FUN_SUPPRESSED_KEY, False)):
        return False, "suppressed"
    opt_in_day = _parse_iso_date(p.get(ODDLY_FUN_OPT_IN_DAY_KEY))
    if opt_in_day is None or send_day_pt <= opt_in_day:
        return False, "opt_in_same_or_future_day"
    if list_adapter is not None and list_adapter.is_suppressed(user_id=user_id, email=email):
        return False, "service_suppressed"
    return True, "ok"
