"""#5105 — a pinned Discover opening expires and recomposes when it stops being
compliant (Alex, 2026-10-08: "expire and recompose").

The browsing edition (#5102, ``feed_editions``) pins ORDER so a reader keeps
their place for ~30 minutes. Opening seating (#5105 Option A,
``discover_opening_seating``) keeps an unexempt ordinary-live card out of the
first ten seats. The two meet when a card that was eligible at mint becomes
ordinary-live inside the pinned opening: holding the pin would serve exactly
the opening the seating ruling forbids, and patching that one card out would be
a splice into a pinned page — the thing the edition contract exists to prevent.
Alex chose: the pin EXPIRES AS A WHOLE and a compliant edition is composed from
the CURRENT full deck.

This module is that composition and nothing else. It reuses
:func:`feed_editions.apply_pinned_edition` for policy → lease → membership (and
the section-aware read opt-in), :func:`discover_opening_seating.seat_opening`
for every lifecycle/exemption/conflict/group judgement, and
:func:`feed_cache.feed_edition_token` for the replacement token. It has no pin
logic, no classifier and no token scheme of its own.

The seam is the FINAL FULL deck — after collection assembly, before slicing.
Like both modules it composes, it is pure: no clock of its own, no I/O, never
mutates a card, never touches a score or probability; output lists hold the
input's own card objects. Nothing calls it yet (see the #5105 return for the
route/cache/client integration it still needs).

The transition contract
-----------------------

``compose_opening_edition(items, manifest, requested_token=..., ...)``:

* No edition requested (``requested_token is None``): the current deck is
  seated → :data:`COMPOSED` with ``edition_status`` ``unpinned``.
* Requested, and ``apply_pinned_edition`` does not pin (wrong policy or legacy
  layout → ``superseded``; missing/out-of-lease/malformed → ``expired``; a
  member gone → ``invalidated``): those statuses are preserved verbatim — no
  new eligibility condition is involved — and the current deck is seated as the
  replacement → :data:`COMPOSED`, ``retire_requested`` and
  ``restart_at_page_one`` set.
* Requested and pinnable: the REQUESTED PINNED ORDER (manifest order, current
  bodies) is judged by ``seat_opening`` at ``now``. It is compliant exactly
  when seating would leave its identity order unchanged AND its continuation
  boundary equals the boundary the manifest recorded (``None`` and ``0`` are
  different boundaries). Compliant → :data:`HELD`: the pinned order, current
  bodies, the recorded boundary and the requested token. A moved current
  ranking or a new card outside the membership never matters here — only the
  pinned membership is judged. Not compliant → the pin is ``expired`` whole
  (``seating_expiry`` names why: ``opening_order`` or ``section_boundary``) and
  the FULL current deck is seated as the replacement — fresh entrants
  included, never a reseat of the old membership.
* ``seat_opening`` refuses (an unexempt lifecycle conflict in the candidate
  opening, a malformed group, an unknown kind, a missing or duplicated
  identity): under Ruling 23-A (#12041), only the card(s) named by the refusal's
  ``refused_positions`` are held back, the opening is filled from the next-best
  eligible cards, and the remaining deck is seated and served (with the held-back
  offender records attached in ``withheld`` and the raw ``OpeningSeatingOutcome``
  refusals in ``refusals``). When a requested pinned order refuses, the held pin
  expires as ``opening_order`` and recomposes from the current deck (restarting
  the reader at page one). Only when holding back leaves no cards at all to show
  (or a refusal names no position) is the outcome :data:`UNSUPPORTED` with
  ``usable`` False and ``items`` the input order unchanged.

The boundary is never inferred from ``OpeningSeatingOutcome.changed``: a thin
deck reports ``sparse_continuation`` (changed) even when its order is already
partitioned. It is compared as a value.

Section-awareness is opt-in on both halves: the requested policy must be a
fingerprint minted with ``opening_seating=True``, and the manifest must carry a
valid ``layout`` (``apply_pinned_edition(sections=True)`` refuses a legacy one
as ``superseded``). A replacement manifest is minted section-aware with
``built_at = now`` under the requested policy; the old manifest is never
touched.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

from app.utils.discover_daily_rotation import (
    DISCOVER_FIRST_PAGE_SIZE,
    MAX_GROUPINGS_IN_FIRST_20,
    is_grouping_card,
)
from app.utils.discover_opening_seating import (
    CONFLICT,
    OPENING_SEATS,
    UNSUPPORTED as SEATING_UNSUPPORTED,
    OpeningSeatingOutcome,
    _is_roundup_bundle,
    seat_opening,
)
from app.utils.feed_cache import feed_edition_member, feed_edition_token
from app.utils.feed_editions import (
    EDITION_LEASE_SECONDS,
    EDITION_STATUS_EXPIRED,
    EDITION_STATUS_PINNED,
    EDITION_STATUS_UNPINNED,
    apply_pinned_edition,
    build_edition_manifest,
    manifest_section_layout,
)

# Composition outcomes.
HELD = "held"
COMPOSED = "composed"
UNSUPPORTED = "unsupported"

# Why a pinnable edition expired under the current seating.
SEATING_EXPIRY_OPENING_ORDER = "opening_order"
SEATING_EXPIRY_SECTION_BOUNDARY = "section_boundary"


@dataclass
class OpeningEditionOutcome:
    """What a future caller needs to serve, retire and restart honestly.

    ``items`` is a NEW list of the input's own card objects: the deck to serve
    when ``usable``, otherwise the input order unchanged (never a deck to
    serve). ``continuation_start`` and ``token`` describe ``items`` only when
    ``usable``.
    """

    status: str
    usable: bool
    items: list
    #: the requested edition's fate in the existing vocabulary — ``unpinned``,
    #: ``pinned``, ``expired``, ``superseded``, ``invalidated`` — or ``None``
    #: when a pin could be judged neither compliant nor expired (refusal)
    edition_status: Optional[str]
    #: ``opening_order`` / ``section_boundary`` when a pinnable edition expired
    #: under the current seating; ``None`` otherwise
    seating_expiry: Optional[str] = None
    #: full-deck position of the ordinary-live continuation in ``items``
    continuation_start: Optional[int] = None
    #: edition token of ``items`` + ``continuation_start`` (the requested token
    #: when HELD; a fresh ``feed_edition_token`` when COMPOSED)
    token: Optional[str] = None
    #: the requested token, echoed whenever it was requested
    requested_token: Optional[str] = None
    #: the requested edition must not be served again; its offsets mean nothing
    retire_requested: bool = False
    #: a fresh edition: the caller serves it from page one. This module never
    #: re-slices an old offset onto it and picks no client retry mechanics.
    restart_at_page_one: bool = False
    #: section-aware manifest for a COMPOSED edition (``None`` otherwise, or if
    #: the deck could not be identified well enough to mint one)
    manifest: Optional[dict] = None
    #: ``seat_opening`` over the requested pinned order (``None`` if no pin was
    #: judged)
    pin_seating: Optional[OpeningSeatingOutcome] = None
    #: ``seat_opening`` over the full current deck (``None`` when HELD)
    deck_seating: Optional[OpeningSeatingOutcome] = None
    #: offender cards held back from ``items`` under Ruling 23-A (#12041)
    withheld: list = field(default_factory=list)
    #: ``OpeningSeatingOutcome`` refusals encountered before ``items`` seated
    refusals: list = field(default_factory=list)
    #: offender cards that refused in ``pinned`` when ``pin_seating`` was
    #: :data:`SEATING_UNSUPPORTED`
    pin_withheld: list = field(default_factory=list)
    detail: str = ""

    def summary(self) -> dict:
        return {
            "status": self.status,
            "usable": self.usable,
            "edition_status": self.edition_status,
            "seating_expiry": self.seating_expiry,
            "continuation_start": self.continuation_start,
            "token": self.token,
            "requested_token": self.requested_token,
            "retire_requested": self.retire_requested,
            "restart_at_page_one": self.restart_at_page_one,
            "total": len(self.items) if self.usable else None,
            "withheld": list(self.withheld),
            "pin_withheld": list(self.pin_withheld),
            "refusals": [r.summary() for r in self.refusals],
            "pin_seating": self.pin_seating.summary() if self.pin_seating else None,
            "deck_seating": self.deck_seating.summary() if self.deck_seating else None,
            "detail": self.detail,
        }


_RULE_EVIDENCE_FIELDS = (
    "status",
    "commence_time",
    "start_date",
    "end_date",
    "schedule_status",
    "champion",
)


def _identities(items: list) -> list[str]:
    return [feed_edition_member(item) for item in items]


def _offender_record(
    card: Any,
    *,
    seat: int,
    working_seat: int,
    seating_card: Any,
    outcome: OpeningSeatingOutcome,
) -> dict:
    ident = (
        seating_card.identity
        if seating_card is not None
        else (feed_edition_member(card) if isinstance(card, dict) else "?")
    )
    kind = (
        seating_card.kind
        if seating_card is not None
        else (card.get("type") if isinstance(card, dict) else None)
    )
    data = (
        card.get("data")
        if isinstance(card, dict) and isinstance(card.get("data"), dict)
        else {}
    )
    evidence = (
        dict(seating_card.lifecycle_evidence)
        if seating_card is not None and seating_card.lifecycle_evidence
        else {}
    )
    fields: dict[str, Any] = {}
    for key in _RULE_EVIDENCE_FIELDS:
        if key in data or key in evidence:
            fields[key] = data.get(key, evidence.get(key))
    for key, val in evidence.items():
        fields.setdefault(key, val)
    return {
        "identity": ident,
        "seat": seat,
        "working_seat": working_seat,
        "kind": kind,
        "refusal_class": outcome.refusal_class or "unsupported",
        "fields": fields,
        "detail": (outcome.detail or "")[:500],
    }


def _extract_seating_offenders(
    items: list, outcome: OpeningSeatingOutcome
) -> list[dict]:
    records: list[dict] = []
    for pos in outcome.refused_positions:
        if isinstance(pos, int) and 0 <= pos < len(items):
            seating_card = outcome.cards[pos] if pos < len(outcome.cards) else None
            records.append(
                _offender_record(
                    items[pos],
                    seat=pos + 1,
                    working_seat=pos + 1,
                    seating_card=seating_card,
                    outcome=outcome,
                )
            )
    return records


def _seat_withholding(
    items: list, *, now: datetime
) -> tuple[OpeningSeatingOutcome, list[dict], list[OpeningSeatingOutcome]]:
    """Seat ``items`` while holding back only the card(s) a refusal names
    (Ruling 23-A, #12041).

    Returns ``(final_seating, withheld_records, refusal_outcomes)``. When every
    card in a non-empty ``items`` is held back (or a refusal names no position),
    ``final_seating`` is the initial :data:`SEATING_UNSUPPORTED` outcome so the
    caller reports ``usable=False``.
    """
    indexed = list(enumerate(items))
    withheld: list[dict] = []
    refusals: list[OpeningSeatingOutcome] = []
    while True:
        working = [card for _, card in indexed]
        outcome = seat_opening(working, now=now)
        if outcome.status != SEATING_UNSUPPORTED:
            return outcome, withheld, refusals
        refusals.append(outcome)
        positions = [
            pos
            for pos in outcome.refused_positions
            if isinstance(pos, int) and 0 <= pos < len(indexed)
        ]
        if not positions:
            return refusals[0], withheld, refusals
        for pos in positions:
            orig_idx, card = indexed[pos]
            seating_card = outcome.cards[pos] if pos < len(outcome.cards) else None
            withheld.append(
                _offender_record(
                    card,
                    seat=orig_idx + 1,
                    working_seat=pos + 1,
                    seating_card=seating_card,
                    outcome=outcome,
                )
            )
        drop_set = set(positions)
        indexed = [pair for idx, pair in enumerate(indexed) if idx not in drop_set]
        if not indexed:
            return refusals[0], withheld, refusals


def _enforce_first_page_grouping_cap_after_seating(
    deck: list,
    *,
    deck_seating: OpeningSeatingOutcome,
    start: Optional[int],
    page_size: int = DISCOVER_FIRST_PAGE_SIZE,
    max_groupings: int = MAX_GROUPINGS_IN_FIRST_20,
) -> list:
    """Enforce the <= ``max_groupings`` first-page cap after opening seating (#15268 O1).

    Opening seating can replace ordinary live cards inside seats 1..10 with deferred
    groups queued just after seat 20, pushing the final opening page over the cap.
    Re-applies the cap within opening-eligibility and sparse-continuation boundaries.
    """
    if not deck or sum(1 for card in deck[:page_size] if is_grouping_card(card)) <= max_groupings:
        return deck

    target = min(page_size, len(deck))
    seating_by_id = {cs.identity: cs for cs in deck_seating.cards}

    def _opening_eligible(item: Any) -> bool:
        identity = feed_edition_member(item)
        cs = seating_by_id.get(identity)
        return (
            cs is not None
            and not cs.restricted
            and not _is_roundup_bundle(item)
            and not (cs.lifecycle == CONFLICT and not cs.exempt_by)
        )

    item_is_grouping = [is_grouping_card(item) for item in deck]
    selected_indices: list[int] = []
    selected_set: set[int] = set()
    groupings_used = 0

    if start is not None:
        # Sparse continuation (`start < OPENING_SEATS`): all opening-eligible cards are in `0..start`.
        for idx in range(start):
            selected_indices.append(idx)
            selected_set.add(idx)
            if item_is_grouping[idx]:
                groupings_used += 1
    else:
        opening_limit = min(OPENING_SEATS, len(deck))
        eligible_mask = [_opening_eligible(item) for item in deck]
        for idx in range(len(deck)):
            if len(selected_indices) >= opening_limit:
                break
            if not eligible_mask[idx]:
                continue
            if item_is_grouping[idx] and groupings_used >= max_groupings:
                continue
            selected_indices.append(idx)
            selected_set.add(idx)
            if item_is_grouping[idx]:
                groupings_used += 1
        # Backfill opening seats only with opening-eligible cards if non-grouping supply ran out.
        for idx in range(len(deck)):
            if len(selected_indices) >= opening_limit:
                break
            if idx in selected_set or not eligible_mask[idx]:
                continue
            selected_indices.append(idx)
            selected_set.add(idx)
            if item_is_grouping[idx]:
                groupings_used += 1

    # Fill the rest of the first page up to `target` without exceeding `max_groupings`.
    for idx in range(len(deck)):
        if len(selected_indices) >= target:
            break
        if idx in selected_set:
            continue
        if item_is_grouping[idx] and groupings_used >= max_groupings:
            continue
        selected_indices.append(idx)
        selected_set.add(idx)
        if item_is_grouping[idx]:
            groupings_used += 1

    # Backfill remaining seats up to `target` when non-grouping inventory is exhausted.
    for idx in range(len(deck)):
        if len(selected_indices) >= target:
            break
        if idx in selected_set:
            continue
        selected_indices.append(idx)
        selected_set.add(idx)

    remainder = [idx for idx in range(len(deck)) if idx not in selected_set]
    return [deck[idx] for idx in selected_indices] + [deck[idx] for idx in remainder]


def compose_opening_edition(
    items: list,
    manifest: Any,
    *,
    requested_token: Optional[str],
    requested_policy: str,
    now: datetime,
    lease_seconds: float = EDITION_LEASE_SECONDS,
    defer_odd_from_first_three: bool = False,
) -> OpeningEditionOutcome:
    """Serve, hold or retire-and-recompose one section-aware Discover edition.

    ``items`` is the FINAL full current deck; ``manifest`` the stored record for
    ``requested_token`` (``None`` when absent). ``requested_policy`` must be an
    ``edition_policy_fingerprint(..., opening_seating=True)``. ``now`` is the
    one timezone-aware clock for both the lease and the lifecycle judgement.
    See the module docstring for the contract.
    """
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError(
            "compose_opening_edition needs an explicit timezone-aware clock"
        )
    if not isinstance(items, list):
        raise ValueError("compose_opening_edition needs the full deck as a list")
    epoch = now.timestamp()

    requested = requested_token is not None
    edition_status = EDITION_STATUS_UNPINNED
    pin_seating: Optional[OpeningSeatingOutcome] = None
    pin_withheld: list[dict] = []
    seating_expiry: Optional[str] = None
    detail = ""

    if requested:
        pinned, edition_status = apply_pinned_edition(
            items,
            manifest,
            requested_policy=requested_policy,
            now=epoch,
            lease_seconds=lease_seconds,
            sections=True,
        )
        if edition_status == EDITION_STATUS_PINNED and pinned is not None:
            _, pinned_start = manifest_section_layout(manifest)
            # The manifest must be the edition it is filed under: its own token,
            # and the token its membership + boundary re-derive. A disagreeing
            # record is malformed, which this vocabulary calls ``expired``.
            if (
                manifest.get("token") != requested_token
                or feed_edition_token(pinned, pinned_start) != requested_token
            ):
                edition_status = EDITION_STATUS_EXPIRED
                detail = "manifest does not re-derive the requested token"
            else:
                pin_seating = seat_opening(pinned, now=now)
                if pin_seating.status == SEATING_UNSUPPORTED:
                    pin_withheld = _extract_seating_offenders(pinned, pin_seating)
                    edition_status = EDITION_STATUS_EXPIRED
                    seating_expiry = SEATING_EXPIRY_OPENING_ORDER
                    detail = (
                        "the requested pinned order cannot be judged: "
                        + pin_seating.detail
                    )
                else:
                    same_order = _identities(pin_seating.items) == _identities(pinned)
                    same_boundary = pin_seating.continuation_start == pinned_start
                    if same_order and same_boundary:
                        return OpeningEditionOutcome(
                            status=HELD,
                            usable=True,
                            items=list(pinned),
                            edition_status=EDITION_STATUS_PINNED,
                            continuation_start=pinned_start,
                            token=requested_token,
                            requested_token=requested_token,
                            pin_seating=pin_seating,
                            detail="the requested pinned order is still seating-compliant",
                        )
                    edition_status = EDITION_STATUS_EXPIRED
                    if not same_order:
                        seating_expiry = SEATING_EXPIRY_OPENING_ORDER
                        detail = (
                            "the pinned opening is no longer compliant: "
                            + pin_seating.detail
                        )
                    else:
                        seating_expiry = SEATING_EXPIRY_SECTION_BOUNDARY
                        detail = (
                            f"the pinned section boundary {pinned_start!r} is now "
                            f"{pin_seating.continuation_start!r}"
                        )

    deck_seating, withheld, refusals = _seat_withholding(items, now=now)
    retire = requested
    if deck_seating.status == SEATING_UNSUPPORTED:
        return OpeningEditionOutcome(
            status=UNSUPPORTED,
            usable=False,
            items=list(items),
            edition_status=edition_status,
            seating_expiry=seating_expiry,
            requested_token=requested_token,
            retire_requested=retire,
            pin_seating=pin_seating,
            deck_seating=deck_seating,
            withheld=withheld,
            refusals=refusals,
            pin_withheld=pin_withheld,
            detail="no usable replacement deck: " + deck_seating.detail,
        )
    deck = deck_seating.items
    start = deck_seating.continuation_start
    deck = _enforce_first_page_grouping_cap_after_seating(
        deck,
        deck_seating=deck_seating,
        start=start,
    )
    if defer_odd_from_first_three and deck:
        from app.utils.discover_odd_filter import (
            NEW_READER_ODD_PROTECTED_SEATS,
            defer_odd_cards_from_first_seats,
            is_odd_discover_card,
        )

        opening_end = min(
            OPENING_SEATS,
            start if start is not None else len(deck),
            len(deck),
        )
        opening_slice = deck[:opening_end]
        tail_seat10 = (
            [opening_slice[-1]]
            if len(opening_slice) == OPENING_SEATS
            and not is_odd_discover_card(opening_slice[-1])
            and sum(1 for c in opening_slice[:-1] if not is_odd_discover_card(c))
            >= NEW_READER_ODD_PROTECTED_SEATS
            else []
        )
        head = opening_slice[:-1] if tail_seat10 else opening_slice
        deferred_head = defer_odd_cards_from_first_seats(
            head,
            protected_seats=min(NEW_READER_ODD_PROTECTED_SEATS, len(head)),
        )
        deck = [*deferred_head, *tail_seat10, *deck[opening_end:]]
    token = feed_edition_token(deck, start)
    replacement = (
        build_edition_manifest(
            deck,
            token=token,
            policy=requested_policy,
            built_at=epoch,
            sections=True,
            continuation_start=start,
        )
        if token is not None
        else None
    )
    composed_note = "composed: " + deck_seating.detail
    if withheld:
        withheld_ids = ", ".join(w["identity"] for w in withheld)
        composed_note = (
            f"withheld {len(withheld)} card(s) ({withheld_ids}); " + composed_note
        )
    return OpeningEditionOutcome(
        status=COMPOSED,
        usable=True,
        items=deck,
        edition_status=edition_status,
        seating_expiry=seating_expiry,
        continuation_start=start,
        token=token,
        requested_token=requested_token,
        retire_requested=retire,
        restart_at_page_one=retire,
        manifest=replacement,
        pin_seating=pin_seating,
        deck_seating=deck_seating,
        withheld=withheld,
        refusals=refusals,
        pin_withheld=pin_withheld,
        detail=(detail + "; " if detail else "") + composed_note,
    )
