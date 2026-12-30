"""Reusable ``awards_category_roundup`` producer kind (#11949 Order 6).

PILLAR: DISCOVER / FORMATTING / TRUTH · SHIP: ``roundup-golden-globes-best-picture``
("Best Picture: who's nominated, who wins") — pairs each nominee's nomination
binary ("Will <film> be nominated for ...?", independent, sums > 100%) with its
winner share in the category's mutually-exclusive winner field ("Best ...
winner", normalized under #11995 decision 6-A), orders by win chance, and emits
the two-bar row contract (`probability` = wins %, `secondary_probability` =
nominated %).

Refuses when:
* No open winner field market exists or it fails #11995 decision 6-A
  (`missing_winner_field` / `winner_field_guard_failed`).
* Fewer than 3 nominees have both a valid winner share and an open nomination
  binary (`too_few_paired_nominees`). Today Golden Globe nomination markets have
  not opened yet, so the producer withholds cleanly until >= 3 nominees are paired.
* A nominee's win probability exceeds its nomination probability by more than
  the 2-percentage-point rounding tolerance (`win_exceeds_nomination:<subject>`),
  since winning requires being nominated.
"""

from __future__ import annotations

import importlib
import json
import math
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

from app.utils.container_member_rendered_percent import yes_percent_on_its_page
from app.utils.container_presentation import MEMBER_MARKET, market_destination
from app.utils.field_band import _iso_utc, _validate_narrative_copy
from app.utils.futures_liveness import leg_is_graded
from app.utils.outcome_display import (
    display_probability_divisor,
    normalize_display_probs,
)
from app.utils.source_mark import no_source_mark, quote_source_mark


def _rc() -> Any:
    return importlib.import_module("app.utils.roundup_containers")


__all__ = [
    "GOLDEN_GLOBES_BEST_PICTURE_DEFINITION",
    "GOLDEN_GLOBES_BEST_PICTURE_DEFINITION_PATH",
    "GOLDEN_GLOBES_BEST_PICTURE_ID",
    "GOLDEN_GLOBES_BEST_PICTURE_PRODUCER",
    "GOLDEN_GLOBES_BEST_PICTURE_SLUG",
    "PRODUCER_KIND_AWARDS_CATEGORY",
    "SPECIALTY_FIELD_MASS_MIN",
    "WIN_EXCEEDS_NOMINATION_TOLERANCE",
    "awards_category_enabled",
    "build_awards_category_producer",
    "golden_globes_best_picture",
    "load_awards_category_definition",
    "produce_awards_category_roundup",
    "select_awards_category_roundup",
]

PRODUCER_KIND_AWARDS_CATEGORY = "awards_category_roundup"
SPECIALTY_FIELD_MASS_MIN = 0.9
WIN_EXCEEDS_NOMINATION_TOLERANCE = 0.02

GOLDEN_GLOBES_BEST_PICTURE_SLUG = "roundup-golden-globes-best-picture"
GOLDEN_GLOBES_BEST_PICTURE_ID = "roundup:golden-globes-best-picture"
GOLDEN_GLOBES_BEST_PICTURE_DEFINITION_PATH = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "containers"
    / f"{GOLDEN_GLOBES_BEST_PICTURE_SLUG}.json"
)

_NOMINATION_BINARY_RE = re.compile(
    r"^\s*Will\s+(?P<subject>.+?)\s+be\s+nominated\s+for\s+(?P<category>.+?)\??\s*$",
    re.IGNORECASE,
)


def awards_category_enabled() -> bool:
    return os.getenv("AWARDS_CATEGORY_ROUNDUP_ENABLED", "true").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def _half_up_percent(prob: float) -> int:
    return int(math.floor(prob * 100.0 + 0.5))


def _no_price(market: Mapping[str, Any]) -> float | None:
    """The stored price of No on a yes-or-no market, if it has one."""
    for outcome in market.get("outcomes") or market.get("top_outcomes") or ():
        if (
            isinstance(outcome, Mapping)
            and str(outcome.get("name") or outcome.get("label") or "").strip().casefold() == "no"
        ):
            return outcome.get("probability", outcome.get("current_probability"))
    return None


def _fold_subject(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip(" \"'“”‘’?.!")).casefold()


_CONFLICTING_AWARD_CATEGORY_TOKENS = (
    "best director",
    "best actor",
    "best actress",
    "best supporting",
    "best screenplay",
    "best original score",
    "best original song",
    "best animated",
    "musical or comedy",
    "television",
    "limited series",
)

_CONFLICTING_CEREMONY_TOKENS = (
    "oscar",
    "academy award",
    "bafta",
    "emmy",
    "grammy",
    "sag award",
    "tony award",
    "cannes",
    "sundance",
)


def _has_conflicting_ceremony(text: str, ceremony: str) -> bool:
    folded = _fold_subject(text)
    ceremony_folded = _fold_subject(ceremony)
    for token in _CONFLICTING_CEREMONY_TOKENS:
        if token in folded and token not in ceremony_folded:
            return True
    return False


def _ceremony_matches(text: str, ceremony: str) -> bool:
    folded = _fold_subject(text)
    if not folded:
        return False
    if _has_conflicting_ceremony(text, ceremony):
        return False
    ceremony_folded = _fold_subject(ceremony)
    if not ceremony_folded:
        return True
    ceremony_stem = ceremony_folded.rstrip("s")
    return bool(ceremony_stem and ceremony_stem in folded)


def _category_matches(
    text: str,
    *,
    ceremony: str,
    category_name: str,
    category_aliases: Sequence[str] = (),
) -> bool:
    folded = _fold_subject(text)
    if not folded:
        return False
    if _has_conflicting_ceremony(text, ceremony):
        return False
    cat_folded = _fold_subject(category_name)
    for token in _CONFLICTING_AWARD_CATEGORY_TOKENS:
        if token in folded and token not in cat_folded:
            return False
    candidates = [cat_folded] + [
        _fold_subject(alias) for alias in category_aliases if _fold_subject(alias)
    ]
    return any(cand and cand in folded for cand in candidates)


def _winner_market_matches_rule(
    name: str,
    *,
    ceremony: str,
    category_name: str,
    category_aliases: Sequence[str] = (),
) -> bool:
    if not _ceremony_matches(name, ceremony):
        return False
    return _category_matches(
        name,
        ceremony=ceremony,
        category_name=category_name,
        category_aliases=category_aliases,
    )


@dataclass(frozen=True)
class _PairedNominee:
    subject: str
    winner_market_id: int
    winner_outcome_id: int
    nomination_market_id: int
    win_probability: float
    win_rendered_percent: int
    nomination_probability: float
    nomination_rendered_percent: int
    observed_at: Optional[str]


def select_awards_category_roundup(
    markets: Mapping[int, Mapping[str, Any]] | Sequence[Mapping[str, Any]],
    *,
    ceremony: str = "Golden Globes",
    category_name: str = "Best Motion Picture - Drama",
    category_aliases: Sequence[str] = (),
    winner_market_ids: Sequence[int] = (),
    nomination_market_ids: Sequence[int] = (),
    min_paired_nominees: int = 3,
    card_rows: int = 3,
    require_guard_11995: bool = True,
    win_exceeds_nomination_tolerance: float = WIN_EXCEEDS_NOMINATION_TOLERANCE,
    section_title: str = "Best Picture",
    footer: str = "Several nominees are nominated; one wins.",
    title: Optional[str] = None,
    kicker: Optional[str] = None,
) -> Any:
    """Pure selector for ``awards_category_roundup`` (#11949 Order 6)."""
    rc = _rc()
    RoundupMembers = rc.RoundupMembers
    RoundupRefusal = rc.RoundupRefusal

    _validate_narrative_copy(footer, title or "", kicker or "", section_title)

    seq = markets.values() if isinstance(markets, Mapping) else markets
    raw_list = [
        m
        for m in seq
        if isinstance(m, Mapping)
        and isinstance(m.get("id"), int)
        and not isinstance(m.get("id"), bool)
        and int(m["id"]) > 0
    ]
    if not raw_list:
        return RoundupRefusal((("awards_category", "empty_pool"),))

    winner_id_set = {
        int(x)
        for x in winner_market_ids
        if isinstance(x, int) and not isinstance(x, bool) and int(x) > 0
    }
    nomination_id_set = {
        int(x)
        for x in nomination_market_ids
        if isinstance(x, int) and not isinstance(x, bool) and int(x) > 0
    }

    winner_markets: list[Mapping[str, Any]] = []
    nomination_by_subject: dict[str, tuple[int, float, Optional[str], Mapping[str, Any]]] = {}

    for m in raw_list:
        mid = int(m["id"])
        if str(m.get("status") or "open").strip().lower() != "open":
            continue
        name = str(m.get("name") or "").strip()
        outcomes = m.get("outcomes") or m.get("top_outcomes") or ()
        if not isinstance(outcomes, Sequence) or isinstance(outcomes, (str, bytes)):
            continue

        # Check if this is a per-film nomination binary ("Will <film> be nominated for ...?")
        m_nom = _NOMINATION_BINARY_RE.match(name)
        is_explicit_nom = mid in nomination_id_set or m.get("awards_role") == "nomination"
        if m_nom is not None or is_explicit_nom:
            if nomination_id_set and mid not in nomination_id_set:
                continue
            ceremony_text = f"{name} {m.get('ceremony') or ''}".strip()
            if _has_conflicting_ceremony(ceremony_text, ceremony):
                continue
            if mid not in nomination_id_set and not _ceremony_matches(
                ceremony_text, ceremony
            ):
                continue
            captured_cat = (
                str(m.get("category_name") or "").strip()
                or (m_nom.group("category").strip() if m_nom is not None else "")
            )
            if not is_explicit_nom and not _category_matches(
                captured_cat,
                ceremony=ceremony,
                category_name=category_name,
                category_aliases=category_aliases,
            ):
                continue
            if is_explicit_nom and captured_cat and not _category_matches(
                captured_cat,
                ceremony=ceremony,
                category_name=category_name,
                category_aliases=category_aliases,
            ):
                continue
            subj = (
                str(m.get("subject") or "").strip()
                or (m_nom.group("subject").strip() if m_nom is not None else "")
            )
            if not subj:
                continue
            yes_prob: Optional[float] = None
            obs_ts = _iso_utc(
                m.get("prices_updated_at")
                or m.get("price_observed_at")
                or m.get("updated_at")
            )
            for o in outcomes:
                if not isinstance(o, Mapping):
                    continue
                if leg_is_graded(o.get("is_winner"), o.get("resolution_source")):
                    yes_prob = None
                    break
                oname = str(o.get("name") or o.get("label") or "").strip().casefold()
                if oname in ("yes", _fold_subject(subj)):
                    p_raw = (
                        o.get("probability")
                        if "probability" in o
                        else o.get("current_probability")
                    )
                    if isinstance(p_raw, (int, float)) and not isinstance(p_raw, bool):
                        p_val = float(p_raw)
                        if math.isfinite(p_val) and 0.0 < p_val < 1.0:
                            yes_prob = p_val
                            obs_ts = (
                                _iso_utc(o.get("observed_at") or o.get("last_updated"))
                                or obs_ts
                            )
                            break
            if yes_prob is not None:
                nomination_by_subject[_fold_subject(subj)] = (mid, yes_prob, obs_ts, m)
            continue

        # Otherwise check if this is the category winner field market
        if len(outcomes) >= 3:
            if winner_id_set:
                if mid not in winner_id_set:
                    continue
            elif m.get("awards_role") != "winner" and not _winner_market_matches_rule(
                name,
                ceremony=ceremony,
                category_name=category_name,
                category_aliases=category_aliases,
            ):
                continue
            winner_markets.append(m)

    if not winner_markets:
        return RoundupRefusal((("awards_category", "missing_winner_field"),))
    if len(winner_markets) > 1:
        return RoundupRefusal((("awards_category", "ambiguous_winner_field"),))

    winner_market = winner_markets[0]
    w_mid = int(winner_market["id"])
    if winner_market.get("mutually_exclusive") is not True:
        return RoundupRefusal(
            (("awards_category", f"winner_field_guard_failed:{w_mid}"),)
        )
    w_outcomes_raw = (
        winner_market.get("outcomes") or winner_market.get("top_outcomes") or ()
    )
    w_outcome_dicts: list[dict[str, Any]] = []
    w_market_obs = _iso_utc(
        winner_market.get("prices_updated_at")
        or winner_market.get("price_observed_at")
        or winner_market.get("updated_at")
    )

    for idx, o in enumerate(w_outcomes_raw):
        if not isinstance(o, Mapping):
            continue
        if leg_is_graded(o.get("is_winner"), o.get("resolution_source")):
            return RoundupRefusal((("awards_category", f"graded_winner_field:{w_mid}"),))
        label = str(o.get("name") or o.get("label") or "").strip()
        if not label:
            return RoundupRefusal(
                (("awards_category", f"empty_winner_outcome_label:{w_mid}"),)
            )
        oid_raw = o.get("id")
        oid = (
            int(oid_raw)
            if isinstance(oid_raw, int) and not isinstance(oid_raw, bool) and oid_raw > 0
            else w_mid * 100 + idx + 1
        )
        p_raw = (
            o.get("probability")
            if "probability" in o
            else o.get("current_probability")
        )
        if not isinstance(p_raw, (int, float)) or isinstance(p_raw, bool):
            return RoundupRefusal((("awards_category", f"unpriced_winner_outcome:{w_mid}"),))
        p_val = float(p_raw)
        if not math.isfinite(p_val) or p_val < 0.0 or p_val > 1.0:
            return RoundupRefusal((("awards_category", f"invalid_winner_probability:{w_mid}"),))
        obs = _iso_utc(o.get("observed_at") or o.get("last_updated")) or w_market_obs
        w_outcome_dicts.append(
            {
                "id": oid,
                "name": label,
                "probability": p_val,
                "observed_at": obs,
            }
        )

    raw_mass = sum(float(od["probability"]) for od in w_outcome_dicts)
    if raw_mass + 1e-9 < SPECIALTY_FIELD_MASS_MIN:
        return RoundupRefusal(
            (("awards_category", f"partial_winner_field:{w_mid}"),)
        )

    if require_guard_11995:
        divisor = display_probability_divisor(
            w_outcome_dicts,
            mutually_exclusive=True,
            field_complete=True,
            question=str(winner_market.get("name") or category_name),
        )
        if divisor is None:
            return RoundupRefusal(
                (("awards_category", f"winner_field_guard_failed:{w_mid}"),)
            )
        normalize_display_probs(
            w_outcome_dicts,
            mutually_exclusive=True,
            field_complete=True,
            question=str(winner_market.get("name") or category_name),
        )

    paired: list[_PairedNominee] = []
    for od in w_outcome_dicts:
        subj = str(od["name"])
        subj_key = _fold_subject(subj)
        nom_entry = nomination_by_subject.get(subj_key)
        if nom_entry is None:
            continue
        nom_mid, nom_prob, nom_obs, nom_market = nom_entry
        win_prob = float(od["probability"])
        win_pct = (
            int(od["rendered_percent"])
            if isinstance(od.get("rendered_percent"), int)
            else _half_up_percent(win_prob)
        )
        nom_pct = yes_percent_on_its_page(nom_prob, _no_price(nom_market))

        # Containment check: winning requires being nominated (allow 2pt rounding tolerance).
        if win_prob > nom_prob + float(win_exceeds_nomination_tolerance) + 1e-9:
            return RoundupRefusal(
                (("awards_category", f"win_exceeds_nomination:{subj_key}"),)
            )

        w_obs = od.get("observed_at")
        oldest_obs = (
            min(w_obs, nom_obs)
            if w_obs and nom_obs
            else (w_obs or nom_obs)
        )
        paired.append(
            _PairedNominee(
                subject=subj,
                winner_market_id=w_mid,
                winner_outcome_id=int(od["id"]),
                nomination_market_id=nom_mid,
                win_probability=win_prob,
                win_rendered_percent=win_pct,
                nomination_probability=nom_prob,
                nomination_rendered_percent=nom_pct,
                observed_at=oldest_obs,
            )
        )

    if len(paired) < min_paired_nominees:
        return RoundupRefusal((("awards_category", "too_few_paired_nominees"),))

    # Order by win chance descending.
    paired.sort(
        key=lambda p: (
            -p.win_probability,
            -p.nomination_probability,
            p.subject.casefold(),
            p.winner_outcome_id,
        )
    )
    shown = paired[:card_rows]

    rows_out: list[dict[str, Any]] = []
    for p in shown:
        rows_out.append(
            {
                "market_id": p.winner_market_id,
                "outcome_id": p.winner_outcome_id,
                "label": p.subject,
                "probability": p.win_probability,
                "rendered_percent": p.win_rendered_percent,
                "secondary_market_id": p.nomination_market_id,
                "secondary_probability": p.nomination_probability,
                "secondary_rendered_percent": p.nomination_rendered_percent,
                "primary_bar_label": "Wins",
                "secondary_bar_label": "Nominated",
                "observed_at": p.observed_at,
            }
        )

    raw_w_src = str(winner_market.get("source") or "").strip().lower()
    w_source: Optional[str] = raw_w_src if raw_w_src else None
    # Container members include the winner field market followed by the paired nomination binaries.
    member_entries: list[dict[str, Any]] = [
        {
            "type": MEMBER_MARKET,
            "id": w_mid,
            "destination": market_destination(w_mid),
            "card": {
                "id": w_mid,
                "name": str(winner_market.get("name") or f"{ceremony}: {category_name} Winner"),
                "category": "entertainment",
                "llm_sport_category": "entertainment",
                "market_tier": 1,
                "market_type": "field",
                "status": "open",
                "source": w_source,
                "sources": [w_source] if w_source else [],
                "source_count": 1 if w_source else 0,
                "mutually_exclusive": True,
                "resolution_date": _iso_utc(winner_market.get("resolution_date")),
                "top_outcomes": [
                    {
                        "id": int(od["id"]),
                        "name": str(od["name"]),
                        "probability": float(od["probability"]),
                        "rendered_percent": (
                            int(od["rendered_percent"])
                            if isinstance(od.get("rendered_percent"), int)
                            else _half_up_percent(float(od["probability"]))
                        ),
                        "american_odds": None,
                        "rank": idx + 1,
                        "movement": None,
                        "is_winner": False,
                        "resolution_source": None,
                    }
                    for idx, od in enumerate(w_outcome_dicts)
                ],
                "outcome_count": len(w_outcome_dicts),
                "updated_at": w_market_obs,
                "prices_updated_at": w_market_obs,
                "price_observed_at": w_market_obs,
            },
            "event_id": None,
        }
    ]
    revision_ids: list[int] = [w_mid]
    for p in paired:
        revision_ids.append(p.nomination_market_id)

    sections_out = [
        {
            "class": "title",
            "title": section_title,
            "layout": "field",
            "count": len(member_entries),
            "members": member_entries,
        }
    ]

    return RoundupMembers(
        member_entries,
        rows_out,
        footer=footer,
        title=title,
        kicker=kicker,
        sections=sections_out,
        revision_ids=revision_ids,
    )


async def _load_awards_markets_from_db(
    db: Any, rule: Mapping[str, Any]
) -> dict[int, dict[str, Any]]:
    from sqlalchemy import or_, select
    from sqlalchemy.orm import selectinload

    from app.models.models import FuturesMarket

    ceremony = str(rule.get("ceremony") or "Golden Globes").strip()
    raw_winner_ids = rule.get("winner_market_ids") or ()
    raw_nom_ids = rule.get("nomination_market_ids") or ()
    explicit_ids = [
        int(x)
        for x in (*raw_winner_ids, *raw_nom_ids)
        if isinstance(x, int) and not isinstance(x, bool) and int(x) > 0
    ]

    ceremony_stem = ceremony.rstrip("s") or ceremony
    clauses = [
        FuturesMarket.name.ilike(f"%{ceremony_stem}%"),
    ]
    if explicit_ids:
        clauses.append(FuturesMarket.id.in_(explicit_ids))

    stmt = (
        select(FuturesMarket)
        .options(selectinload(FuturesMarket.outcomes))
        .where(
            FuturesMarket.status == "open",
            FuturesMarket.llm_sport_category == "entertainment",
            or_(*clauses),
        )
        .order_by(FuturesMarket.id.desc())
        .limit(200)
    )
    res = await db.execute(stmt)
    if not hasattr(res, "scalars") or not callable(res.scalars):
        return {}
    scalars_obj = res.scalars()
    if not hasattr(scalars_obj, "all") or not callable(scalars_obj.all):
        return {}
    rows = list(scalars_obj.all())
    out: dict[int, dict[str, Any]] = {}
    for fm in rows:
        if isinstance(fm, Mapping):
            raw_id = fm.get("id")
            if isinstance(raw_id, int) and not isinstance(raw_id, bool) and raw_id > 0:
                entry = dict(fm)
                entry["id"] = int(raw_id)
                out[int(raw_id)] = entry
            continue
        raw_mid = getattr(fm, "id", None)
        if not isinstance(raw_mid, int) or isinstance(raw_mid, bool) or raw_mid <= 0:
            continue
        mid = int(raw_mid)
        out[mid] = {
            "id": mid,
            "name": getattr(fm, "name", None),
            "status": getattr(fm, "status", None),
            "source": getattr(fm, "source", None),
            "resolution_date": getattr(fm, "resolution_date", None),
            "updated_at": getattr(fm, "updated_at", None),
            "mutually_exclusive": getattr(fm, "mutually_exclusive", None),
            "outcomes": [
                {
                    "id": getattr(o, "id", None),
                    "name": getattr(o, "name", None),
                    "probability": getattr(o, "current_probability", None),
                    "is_winner": getattr(o, "is_winner", None),
                    "resolution_source": getattr(o, "resolution_source", None),
                    "observed_at": (
                        o.last_updated.isoformat()
                        if hasattr(getattr(o, "last_updated", None), "isoformat")
                        else getattr(o, "last_updated", None)
                    ),
                }
                for o in (getattr(fm, "outcomes", None) or [])
            ],
        }
    return out


async def _produce_registered_paired_award_category(
    db: Any,
    definition: Mapping[str, Any],
    rule: Mapping[str, Any],
) -> Any:
    """Produce an `awards_category_roundup` backed by `paired_metric_register.json` (#12577)."""
    from app.services.paired_metric_register import (
        PAIRED_METRIC_REGISTER_PATH,
        collect_paired_register_market_ids,
        load_live_paired_metric_sets,
        serialize_futures_market_for_pairing,
    )

    rc = _rc()
    RoundupMembers = rc.RoundupMembers
    RoundupRefusal = rc.RoundupRefusal

    register_id = str(rule.get("register") or "").strip()
    loaded = await load_live_paired_metric_sets(db, set_ids=[register_id])
    hydrated = loaded.get(register_id)
    if hydrated is None:
        return RoundupRefusal((("awards_category", f"register_unavailable:{register_id}"),))

    tolerance = float(
        rule.get("win_exceeds_nomination_tolerance", WIN_EXCEEDS_NOMINATION_TOLERANCE)
    )
    min_paired = int(rule.get("min_paired_nominees", 3))
    card_rows = int(rule.get("card_rows", 5))
    stage_1_settled = bool(hydrated.get("stage_1_settled"))
    stage_2_settled = bool(hydrated.get("stage_2_settled"))

    s2_meta = hydrated.get("stage_2_market") if isinstance(hydrated.get("stage_2_market"), Mapping) else {}
    w_mid = int(s2_meta.get("id") or 0)
    if w_mid <= 0:
        return RoundupRefusal((("awards_category", "missing_winner_field"),))

    valid_entries: list[dict[str, Any]] = []
    for e in hydrated.get("entries") or ():
        if not isinstance(e, Mapping):
            continue
        p_win = e.get("stage_2_probability")
        p_nom = e.get("stage_1_probability")
        if not isinstance(p_win, (int, float)) or not math.isfinite(float(p_win)):
            continue
        if not stage_1_settled:
            if not isinstance(p_nom, (int, float)) or not math.isfinite(float(p_nom)):
                continue
            if float(p_win) > float(p_nom) + tolerance + 1e-9:
                return RoundupRefusal(
                    (("awards_category", f"win_exceeds_nomination:{e.get('subject')}"),)
                )
        valid_entries.append(dict(e))

    if len(valid_entries) < min_paired and not stage_2_settled:
        return RoundupRefusal((("awards_category", "too_few_paired_nominees"),))

    valid_entries.sort(
        key=lambda e: (
            -float(e.get("stage_2_probability") or 0.0),
            -float(e.get("stage_1_probability") or 0.0),
            str(e.get("subject") or "").casefold(),
        )
    )
    shown = valid_entries[:card_rows]
    as_of_obs = str(hydrated.get("as_of") or "") or None

    rows_out: list[dict[str, Any]] = []
    for idx, e in enumerate(shown):
        win_p = float(e.get("stage_2_probability") or 0.0)
        win_pct = e.get("stage_2_rendered_percent")
        nom_p = e.get("stage_1_probability")
        raw_oid = e.get("stage_2_outcome_id")
        outcome_id = int(raw_oid) if isinstance(raw_oid, int) and raw_oid > 0 else (w_mid * 100 + idx + 1)
        row_obj: dict[str, Any] = {
            "market_id": w_mid,
            "outcome_id": outcome_id,
            "label": str(e.get("subject") or ""),
            "probability": win_p,
            "source_mark": e["stage_2_source_mark"],
            "rendered_percent": win_pct if win_pct is not None else _half_up_percent(win_p),
            "primary_bar_label": str(hydrated.get("stage_2_label") or "Wins"),
            "secondary_bar_label": str(hydrated.get("stage_1_label") or "Nominated"),
            "observed_at": as_of_obs,
        }
        if isinstance(nom_p, (int, float)) and math.isfinite(float(nom_p)):
            row_obj["secondary_probability"] = float(nom_p)
            row_obj["secondary_source_mark"] = e["stage_1_source_mark"]
            row_obj["secondary_rendered_percent"] = _half_up_percent(float(nom_p))
        rows_out.append(row_obj)

    # Fetch constituent market dicts so Discover folds them and container serves them
    raw_reg = json.loads(PAIRED_METRIC_REGISTER_PATH.read_text(encoding="utf-8"))
    ref_ids = sorted(
        collect_paired_register_market_ids({register_id: (raw_reg.get("sets") or {}).get(register_id, {})})
    )
    markets_by_id: dict[int, Mapping[str, Any]] = {}
    if isinstance(db, Mapping):
        markets_by_id = {int(k): v for k, v in db.items() if isinstance(v, Mapping)}
    elif isinstance(db, (list, tuple)):
        markets_by_id = {
            int(m["id"]): m
            for m in db
            if isinstance(m, Mapping) and isinstance(m.get("id"), int) and not isinstance(m.get("id"), bool)
        }
    elif hasattr(db, "execute") and ref_ids:
        from sqlalchemy import select
        from sqlalchemy.orm import selectinload
        from app.models.models import FuturesMarket

        stmt = (
            select(FuturesMarket)
            .options(selectinload(FuturesMarket.outcomes))
            .where(FuturesMarket.id.in_(ref_ids))
        )
        res = await db.execute(stmt)
        if hasattr(res, "scalars") and callable(res.scalars):
            for fm in res.scalars().all():
                markets_by_id[int(fm.id)] = serialize_futures_market_for_pairing(fm)

    # Put winner market first, followed by nominee markets
    ordered_mids = [w_mid] + [mid for mid in ref_ids if mid != w_mid]
    member_entries: list[dict[str, Any]] = []
    for mid in ordered_mids:
        m = markets_by_id.get(mid)
        if not isinstance(m, Mapping):
            continue
        raw_src = str(m.get("source") or "").strip().lower()
        src_val = raw_src if raw_src else None
        status = str(m.get("status") or "open")
        raw_outs = [
            o
            for o in (m.get("outcomes") or ())
            if isinstance(o, Mapping) and isinstance(o.get("probability"), (int, float))
        ]
        raw_outs.sort(key=lambda o: -float(o["probability"]))
        m_obs = _iso_utc(m.get("prices_updated_at") or m.get("updated_at")) or as_of_obs
        member_entries.append(
            {
                "type": MEMBER_MARKET,
                "id": mid,
                "destination": market_destination(mid),
                "card": {
                    "id": mid,
                    "name": str(m.get("name") or f"Market {mid}"),
                    "category": "entertainment",
                    "llm_sport_category": "entertainment",
                    "market_tier": 1,
                    "market_type": "field",
                    "status": status,
                    "source": src_val,
                    "sources": [src_val] if src_val else [],
                    "source_count": 1 if src_val else 0,
                    "mutually_exclusive": bool(m.get("mutually_exclusive", mid == w_mid)),
                    "resolution_date": _iso_utc(m.get("resolution_date")),
                    "top_outcomes": [
                        {
                            "id": int(o.get("id") or idx + 1),
                            "name": str(o.get("name") or ""),
                            "probability": float(o["probability"]),
                            "source_mark": o.get("source_mark") or (
                                quote_source_mark([{"key": src_val, "probability": o["probability"]}])
                                if status.strip().lower() == "open"
                                else no_source_mark("result_unknown")
                            ),
                            "rendered_percent": _half_up_percent(float(o["probability"])),
                            "american_odds": None,
                            "rank": idx + 1,
                            "movement": None,
                            "is_winner": bool(o.get("is_winner")),
                            "resolution_source": None,
                        }
                        for idx, o in enumerate(raw_outs[:10])
                    ],
                    "outcome_count": len(m.get("outcomes") or ()),
                    "updated_at": m_obs,
                    "prices_updated_at": m_obs,
                    "price_observed_at": m_obs,
                },
                "event_id": None,
            }
        )

    section_title = str(definition.get("section_title") or "Best Picture")
    footer = str(definition.get("footer") or "Several films are nominated; one wins.")
    kicker = str(definition.get("kicker") or "THE OSCARS · BEST PICTURE")
    # Sync hydrated kicker without static year digits if needed, keeping dynamic live title
    hydrated_copy = dict(hydrated)
    sections_out = [
        {
            "class": "title",
            "title": section_title,
            "layout": "field",
            "count": len(member_entries),
            "members": member_entries,
        }
    ]
    return RoundupMembers(
        member_entries,
        rows_out,
        footer=footer,
        title=str(hydrated_copy.get("title") or definition.get("name") or section_title),
        kicker=kicker,
        sections=sections_out,
        revision_ids=ordered_mids,
        parent_slug=str(definition.get("parent_slug") or "") or None,
        parent_name=str(definition.get("parent_name") or "") or None,
        paired_metric_set=hydrated_copy,
    )


async def produce_awards_category_roundup(
    db: Any,
    definition: Mapping[str, Any],
    *,
    now: Optional[datetime] = None,
) -> Any:
    rule = definition.get("rule")
    if not isinstance(rule, Mapping) or rule.get("producer") != PRODUCER_KIND_AWARDS_CATEGORY:
        raise ValueError(
            f"Unsupported producer kind; expected {PRODUCER_KIND_AWARDS_CATEGORY!r}"
        )

    if str(rule.get("register") or "").strip():
        return await _produce_registered_paired_award_category(db, definition, rule)

    if isinstance(db, Mapping):
        by_id = {int(k): v for k, v in db.items() if isinstance(v, Mapping)}
    elif isinstance(db, (list, tuple)):
        by_id = {
            int(m["id"]): m
            for m in db
            if isinstance(m, Mapping)
            and isinstance(m.get("id"), int)
            and not isinstance(m.get("id"), bool)
        }
    elif hasattr(db, "execute"):
        by_id = await _load_awards_markets_from_db(db, rule)
    else:
        by_id = {}

    raw_aliases = rule.get("category_aliases")
    category_aliases = (
        tuple(str(a) for a in raw_aliases if isinstance(a, str) and a.strip())
        if isinstance(raw_aliases, (list, tuple))
        else ()
    )
    raw_winner_ids = rule.get("winner_market_ids")
    winner_market_ids = (
        tuple(
            int(x)
            for x in raw_winner_ids
            if isinstance(x, int) and not isinstance(x, bool) and int(x) > 0
        )
        if isinstance(raw_winner_ids, (list, tuple))
        else ()
    )
    raw_nom_ids = rule.get("nomination_market_ids")
    nomination_market_ids = (
        tuple(
            int(x)
            for x in raw_nom_ids
            if isinstance(x, int) and not isinstance(x, bool) and int(x) > 0
        )
        if isinstance(raw_nom_ids, (list, tuple))
        else ()
    )

    return select_awards_category_roundup(
        by_id,
        ceremony=str(rule.get("ceremony") or "Golden Globes"),
        category_name=str(rule.get("category_name") or "Best Motion Picture - Drama"),
        category_aliases=category_aliases,
        winner_market_ids=winner_market_ids,
        nomination_market_ids=nomination_market_ids,
        min_paired_nominees=int(rule.get("min_paired_nominees", 3)),
        card_rows=int(rule.get("card_rows", 3)),
        require_guard_11995=bool(rule.get("require_guard_11995", True)),
        win_exceeds_nomination_tolerance=float(
            rule.get("win_exceeds_nomination_tolerance", WIN_EXCEEDS_NOMINATION_TOLERANCE)
        ),
        section_title=str(definition.get("section_title") or "Best Picture"),
        footer=str(definition.get("footer") or "Several nominees are nominated; one wins."),
        title=str(definition.get("name") or "") or None,
        kicker=str(definition.get("kicker") or "") or None,
    )


def load_awards_category_definition(
    path: Path = GOLDEN_GLOBES_BEST_PICTURE_DEFINITION_PATH,
) -> dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("kind") != "roundup":
        raise ValueError(f"Invalid awards_category_roundup definition at {path}")
    rule = data.get("rule")
    if not isinstance(rule, Mapping) or rule.get("producer") != PRODUCER_KIND_AWARDS_CATEGORY:
        raise ValueError(
            f"Definition {path} must declare rule.producer={PRODUCER_KIND_AWARDS_CATEGORY!r}"
        )
    _validate_narrative_copy(
        str(data.get("name") or ""),
        str(data.get("footer") or ""),
        str(data.get("kicker") or ""),
        str(data.get("section_title") or ""),
    )
    return data


def build_awards_category_producer(
    definition: Mapping[str, Any],
    *,
    enabled: Optional[Callable[[], bool]] = None,
) -> Any:
    RoundupProducer = _rc().RoundupProducer
    slug = str(definition["slug"])
    story_key = f"roundup:{slug.removeprefix('roundup-')}"

    async def _produce(db: Any) -> Any:
        return await produce_awards_category_roundup(db, definition)

    return RoundupProducer(
        slug=slug,
        name=str(definition["name"]),
        short_name=str(definition.get("short_name") or "").strip() or None,
        kind=str(definition.get("kind") or "roundup"),
        category=str(definition.get("category") or "entertainment"),
        section_title=definition.get("section_title") or "",
        footer=str(definition["footer"]),
        produce=_produce,
        membership=str(definition.get("membership") or "computed-produced"),
        relations=definition.get("relations"),
        level=definition.get("level"),
        rule=definition.get("rule") if isinstance(definition.get("rule"), Mapping) else None,
        tag=str(definition.get("tag") or "ENTERTAINMENT"),
        kicker=str(definition.get("kicker") or "GOLDEN GLOBES"),
        story_key=story_key,
        parent_slug=str(definition.get("parent_slug") or "") or None,
        parent_name=str(definition.get("parent_name") or "") or None,
        enabled=enabled if enabled is not None else awards_category_enabled,
    )


GOLDEN_GLOBES_BEST_PICTURE_DEFINITION: dict[str, Any] = load_awards_category_definition(
    GOLDEN_GLOBES_BEST_PICTURE_DEFINITION_PATH
)


async def golden_globes_best_picture(
    db: Any, *, now: Optional[datetime] = None
) -> Any:
    return await produce_awards_category_roundup(
        db, GOLDEN_GLOBES_BEST_PICTURE_DEFINITION, now=now
    )


GOLDEN_GLOBES_BEST_PICTURE_PRODUCER = build_awards_category_producer(
    GOLDEN_GLOBES_BEST_PICTURE_DEFINITION
)
# Required when awards_category_roundup is imported before roundup_containers completes initialization.
_rc().register_roundup_producer(GOLDEN_GLOBES_BEST_PICTURE_PRODUCER)


