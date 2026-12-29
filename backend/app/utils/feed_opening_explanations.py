"""Final explanation check for Discover and category pages (#16621).

Title projections intentionally clear venue copy and a read-time roundup can
replace its rows. Check the resulting cards, including cache hits. The first
20 visible cards and the first 20 standalone futures are different windows.
Neither is the ten-seat why-now rule.
"""

from collections import Counter
from collections.abc import Sequence
from datetime import datetime

from app.utils.discover_odd_filter import is_odd_discover_card
from app.utils.discover_opening_forms import (
    OPENING_MIX_MAX_PER_FORM,
    card_visual_form_id,
)
from app.utils.feed_market_quality import (
    has_specific_explanation,
    has_strong_hook,
    is_wholly_silent_card,
)
from app.utils.feed_reasons import (
    BASELINE_DATE_ZONE,
    claims_undated_baseline,
    contains_diagnostic_phrase,
    displayed_field_reason,
    pregame_records_caption,
)
from app.utils.sports_all_order import SPORTS_ALL_LIVE_STATUSES

OPENING_SIZE = 20


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _specific(line: str, title: str) -> bool:
    # A status, a repeated heading or an inventory count is not a caption.
    return bool(
        line
        and line.casefold() not in {"n/a", "none", "unknown"}
        and any(c.isalpha() for c in line)
        and line.casefold().rstrip("?") != title.casefold().rstrip("?")
        and not contains_diagnostic_phrase(line)
        and not claims_undated_baseline(line)
        and has_specific_explanation(hook_description=None, headline=line, reason="")
    )


def _when(value: object) -> str:
    """Use the card's absolute instant. Never infer a zone or a relative time."""
    if not isinstance(value, str):
        return ""
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is None:
            return ""
        local = stamp.astimezone(BASELINE_DATE_ZONE)
    except (ValueError, OverflowError):
        return ""
    hour = local.hour % 12 or 12
    return f"{local:%b} {local.day}, {local.year} at {hour}:{local:%M %p %Z}"


def _price_context(data: dict) -> str:
    # A binary has no field margin. The oldest printed quote (#5809) can
    # date the prices even when there is no basis for a daily move (#4079).
    rows = data.get("top_outcomes")
    if (
        data.get("status") != "open"
        or data.get("outcome_count") != 2
        or not isinstance(rows, list)
        or len(rows) != 2
    ):
        return ""
    for row in rows:
        if not isinstance(row, dict):
            return ""
        probability = row.get("probability")
        if type(probability) not in (float, int) or not 0 < probability < 1:
            return ""
    observed = _when(data.get("price_observed_at"))
    return f"The oldest dated price shown is from {observed}." if observed else ""


def _pregame_context(data: dict, away: str, home: str) -> str:
    if not away or not home:
        return ""

    def record(side: str) -> str:
        team = data.get(f"{side}_team_data")
        nested = _text(team.get("record")) if isinstance(team, dict) else ""
        return nested or _text(data.get(f"{side}_record"))

    records = pregame_records_caption(
        away_label=away,
        away_record=record("away"),
        home_label=home,
        home_record=record("home"),
    )
    if records:
        return records
    # A scheduled game with no record still belongs on the ranked slate
    # (#1927). Never turn a provider's placeholder hour into a real start.
    if data.get("start_is_tbd") is True:
        return "The start time has yet to be confirmed."
    start = _when(data.get("commence_time"))
    return f"Scheduled for {start}." if start else ""


def _from_card(kind: str, data: dict) -> str:
    if kind == "futures":
        return displayed_field_reason(data) or _price_context(data)
    if kind == "event":
        away, home = _text(data.get("away_team")), _text(data.get("home_team"))
        if data.get("status") == "scheduled":
            return _pregame_context(data, away, home)
        a, h = data.get("away_score"), data.get("home_score")
        if (
            away
            and home
            and data.get("status") in ("completed", "final")
            and type(a) is int
            and type(h) is int
            and min(a, h) >= 0
        ):
            return f"{away} {a}, {home} {h}"
    if kind == "bundle":
        question = _text(data.get("shared_question"))
        if question and data.get("items"):
            return question
        roundup = data.get("roundup")
        if isinstance(roundup, dict):
            summary = _text(roundup.get("context_line") or roundup.get("subtitle"))
            if summary:
                return summary
            rows = roundup.get("rows")
            if isinstance(rows, list):
                labels = [
                    _text(r.get("label")) for r in rows[:2] if isinstance(r, dict)
                ]
                if len(set(labels)) == 2 and all(labels):
                    return "Compare " + " and ".join(labels) + "."
    if kind == "collection":
        edition = data.get("edition")
        if isinstance(edition, dict):
            league, week, season = (
                _text(edition.get("league")),
                edition.get("week"),
                edition.get("season"),
            )
            if league and type(week) is int and week > 0 and type(season) is int:
                return f"{league.upper()} · Week {week} of the {season} season"
    if kind == "concept":
        bout = data.get("headline_bout")
        competitors = bout.get("competitors") if isinstance(bout, dict) else None
        if isinstance(competitors, list) and len(competitors) == 2:
            names = [_text(c.get("name")) for c in competitors if isinstance(c, dict)]
            if len(set(names)) == 2 and all(names):
                return " vs. ".join(names)
    if kind == "tournament":
        venue, location = _text(data.get("venue")), _text(data.get("location"))
        if venue and location:
            return f"{venue} · {location}"
    return ""


def _explained(item: dict) -> dict | None:
    data = item.get("data")
    if not isinstance(data, dict):
        return None
    kind = item.get("type")
    title = _text(data.get("name") or data.get("title"))
    reason, headline = _text(item.get("reason")), _text(item.get("headline"))
    hook = _text(data.get("hook_description")) if kind != "event" else ""
    if not is_wholly_silent_card(item) and (
        _specific(reason, title)
        or _specific(headline, title)
        or (has_strong_hook(hook) and _specific(hook, title))
    ):
        return item

    # Never restore copy from the old board. Use the actual on-card context or
    # derive one fact from the same fields that survived the final projection.
    for line in (_text(item.get("context_summary")), _from_card(kind, data)):
        if not _specific(line, title):
            continue
        repaired = {**item, "reason": line, "context_summary": line}
        if not is_wholly_silent_card(repaired):
            return repaired
    return None


def _has_subject(item: dict) -> bool:
    data = item.get("data") if isinstance(item, dict) else None
    return isinstance(data, dict) and any(
        data.get(k)
        for k in (
            "title",
            "name",
            "representation",
            "home_team",
            "headline_bout",
            "roundup",
            "edition",
        )
    )


def _repair_ranked_page(items: Sequence[dict], offset: int) -> Sequence[dict]:
    """Repair captions without moving any card across a pagination boundary."""
    repaired = None
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        # Visible seats have absolute positions. A slice cannot tell how many
        # standalone futures preceded it, so repair those independently of rank.
        if offset + index >= OPENING_SIZE and item.get("type") != "futures":
            continue
        checked = _explained(item)
        if checked is not None and checked is not item:
            if repaired is None:
                repaired = list(items)
            repaired[index] = checked
    return items if repaired is None else repaired


def order_guest_sports_opening(items: list[dict]) -> list[dict]:
    """Order the full Sports deck before slicing, without editing any card.

    Keep the original objects for venue settlement and the public-field scrub.
    Only the final, projected page can supply the caption we actually print.
    """
    return list(_order_opening(items, offset=0, guest_sports=True))


def explain_feed_opening(
    items: Sequence[dict], *, offset: int = 0, preserve_order: bool = False
) -> Sequence[dict]:
    """Repair captions, deferring unsupported cards only when ranking is allowed."""
    if preserve_order:
        return _repair_ranked_page(items, offset)
    return _order_opening(items, offset=offset, guest_sports=False)


def _order_opening(
    items: Sequence[dict], *, offset: int, guest_sports: bool
) -> Sequence[dict]:
    # An edition manifest with only position/ID records has no displayed
    # subjects (#4695). Never exempt an individual blank in a real deck.
    if offset >= OPENING_SIZE or not any(map(_has_subject, items)):
        return items
    seats = OPENING_SIZE - offset
    singles = OPENING_SIZE if offset == 0 else 0
    protect_first_three = offset == 0 and not any(
        isinstance(it, dict) and is_odd_discover_card(it) for it in items[:3]
    )
    input_top10_forms = Counter(
        fid
        for it in items[:10]
        if isinstance(it, dict) and (fid := card_visual_form_id(it)) is not None
    )
    protect_top10_forms = offset == 0 and (
        bool(input_top10_forms)
        and max(input_top10_forms.values()) <= OPENING_MIX_MAX_PER_FORM
    )
    kept, deferred, held_odd, held_form = [], [], [], []
    kept_top10_forms: Counter[str] = Counter()
    futures = 0
    changed = False

    def _record_kept(card: dict, *, count_future: bool) -> None:
        nonlocal futures
        pos_before = len(kept)
        kept.append(card)
        if pos_before < 10 and isinstance(card, dict):
            fid = card_visual_form_id(card)
            if fid is not None:
                kept_top10_forms[fid] += 1
        if count_future and isinstance(card, dict) and card.get("type") == "futures":
            futures += 1

    def _flush_held() -> None:
        if len(kept) >= 3 and held_odd:
            for odd_card in held_odd:
                if (
                    protect_top10_forms
                    and len(kept) < 10
                    and (fid := card_visual_form_id(odd_card)) is not None
                    and kept_top10_forms[fid] >= OPENING_MIX_MAX_PER_FORM
                ):
                    held_form.append(odd_card)
                else:
                    _record_kept(odd_card, count_future=True)
            held_odd.clear()
        if len(kept) >= 10 and held_form:
            for form_card in held_form:
                _record_kept(form_card, count_future=True)
            held_form.clear()

    for pos, item in enumerate(items):
        _flush_held()
        if len(kept) >= seats and futures >= singles:
            if not changed:
                return items
            return kept + held_form + deferred + list(items[pos:])
        standalone = isinstance(item, dict) and item.get("type") == "futures"
        if len(kept) >= seats and not standalone:
            _record_kept(item, count_future=False)
            continue
        # Sports All already ranked the live block (#13013, #13887). A
        # missing caption must not send a live game behind scheduled games.
        # Count its seat here and leave any caption repair to the served page.
        if guest_sports and isinstance(item, dict) and item.get("type") == "event":
            data = item.get("data")
            if (
                isinstance(data, dict)
                and _text(data.get("status")).lower() in SPORTS_ALL_LIVE_STATUSES
            ):
                _record_kept(item, count_future=False)
                continue
        checked = _explained(item) if isinstance(item, dict) else None
        if checked is not None and guest_sports:
            checked = item
        if checked is None:
            deferred.append(item)
            changed = True
        elif (
            protect_first_three
            and len(kept) < 3
            and is_odd_discover_card(checked)
        ):
            # Keep seats 1..3 free of Odd cards when the ranked opening already
            # cleared them (#14204); emit right at seat 4+ once 3 non-Odd land.
            held_odd.append(checked)
            changed = True
        elif (
            protect_top10_forms
            and len(kept) < 10
            and (fid := card_visual_form_id(checked)) is not None
            and kept_top10_forms[fid] >= OPENING_MIX_MAX_PER_FORM
        ):
            # Keep seats 1..10 within OPENING_MIX_MAX_PER_FORM when the ranked
            # opening already obeyed the cap (#13510); emit right at seat 11+.
            held_form.append(checked)
            changed = True
        else:
            _record_kept(checked, count_future=standalone)
            changed |= checked is not item
            _flush_held()
    if not changed:
        return items
    # Never drop eligible cards on thin pages or when fewer than 20 standalone
    # futures exist (#16621, #4079, #1927). Deferred cards stay behind explained
    # ones so replacement windows stay full while preserving every row and its
    # honest explanation gap for downstream counters.
    if held_odd or held_form:
        # Fill seats 0..2 with non-Odd deferred cards before emitting held_odd,
        # and fill remaining seats 0..9 with form-eligible deferred cards before
        # emitting held_form so neither #14204 nor #13510 is ever broken on thin decks.
        remaining_def = list(deferred)
        result = list(kept)
        form_counts = Counter(kept_top10_forms)

        def _take_deferred(predicate) -> None:
            idx = 0
            while idx < len(remaining_def) and len(result) < 10:
                cand = remaining_def[idx]
                if predicate(cand):
                    remaining_def.pop(idx)
                    result.append(cand)
                    if isinstance(cand, dict):
                        fid = card_visual_form_id(cand)
                        if fid is not None:
                            form_counts[fid] += 1
                    continue
                idx += 1

        def _fits_form(cand) -> bool:
            if not protect_top10_forms or not isinstance(cand, dict):
                return True
            fid = card_visual_form_id(cand)
            return fid is None or form_counts[fid] < OPENING_MIX_MAX_PER_FORM

        while len(result) < 3 and protect_first_three:
            picked = False
            for idx, cand in enumerate(remaining_def):
                if (
                    not (isinstance(cand, dict) and is_odd_discover_card(cand))
                    and _fits_form(cand)
                ):
                    remaining_def.pop(idx)
                    result.append(cand)
                    if isinstance(cand, dict):
                        fid = card_visual_form_id(cand)
                        if fid is not None:
                            form_counts[fid] += 1
                    picked = True
                    break
            if not picked:
                break

        if len(result) >= 3:
            pending_odd: list[dict] = []
            for odd_card in held_odd:
                if len(result) < 10 and not _fits_form(odd_card):
                    pending_odd.append(odd_card)
                else:
                    result.append(odd_card)
                    if len(result) <= 10:
                        fid = card_visual_form_id(odd_card)
                        if fid is not None:
                            form_counts[fid] += 1
            held_form = pending_odd + held_form
            held_odd = []

        if protect_top10_forms and len(result) < 10:
            _take_deferred(_fits_form)

        return result + held_odd + held_form + remaining_def
    return kept + deferred
