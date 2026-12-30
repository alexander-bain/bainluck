"""#12577 — Server-side paired-metric register & live DB venue probability blending.

Moves equivalent-venue blending for paired-metric sets (such as Kalshi #5165726 +
Polymarket #27988771 for Best Picture Nominee) onto the server via
``blend_with_verdict`` in ``app.utils.futures_source_merge``, and hydrates live
``FuturesMarket`` / ``FuturesOutcome`` rows on reader-facing surfaces (Discover,
Oscars collection, event concept page, and category market pages).

Unbending rules (#12577):
1. Stage 1 (e.g. Nominated / Make Playoffs) and Stage 2 (e.g. Wins / Win Title)
   are distinct propositions and are NEVER blended with each other.
2. Equivalent venue legs for the SAME stage (e.g. Kalshi + Polymarket for Stage 1)
   are blended on the server via ``blend_with_verdict``, serving ``blend_rule``
   and ``divergence`` beside the number.
3. Reader-facing surfaces ALWAYS hydrate live DB ``FuturesMarket`` / ``FuturesOutcome``
   rows (``allow_register_fallback=False``) — static register numbers are never
   served as live prices if a market is missing or withdrawn.
4. A set with ``compares_shows`` (#13772) puts one award at two shows side by side:
   a film's chance at the Golden Globes beside its chance at the Oscars. Neither
   column is a nomination, so nothing in it says "nominated", and losing the first
   show never says "eliminated" at the second. A film is listed only when it has
   both numbers. The set names no film: it takes the films of ``entries_from`` and
   looks each one up in the first show's own markets.
"""

from __future__ import annotations

import copy
import json
import math
import re
import unicodedata
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping, Sequence

from app.utils.futures_source_merge import blend_with_verdict
from app.utils.futures_source_mark import (
    futures_outcome_source_mark,
    verified_futures_source_mark,
)
from app.utils.source_mark import no_source_mark

PAIRED_METRIC_REGISTER_PATH = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "groupings"
    / "paired_metric_register.json"
)

#: What a film brings along when a second set takes it (#13772). Its numbers and the
#: markets of its first column stay behind: they are about being nominated.
_FILM_FIELDS = (
    "subject_key",
    "subject",
    "detail",
    "credit_source",
    "art",
    "stage_2_market_id",
    "stage_2_outcome",
)
#: Where an entry holds a film's name. A venue may list it under its other title.
_FILM_NAME_FIELDS = (
    "subject",
    "stage_2_outcome",
    "stage_1_outcome",
    "stage_1_polymarket_outcome",
)

SERVER_BLEND_AUTHORITY = "server:futures_source_merge.blend_with_verdict"
SINGLE_VENUE_AUTHORITY = "single_venue"
_SETTLED_STATUSES = frozenset({"resolved", "settled", "closed", "finalized", "final"})


def _valid_prob(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    fval = float(value)
    if not math.isfinite(fval) or fval < 0.0 or fval > 1.0:
        return None
    return fval


def _iso_stamp(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        dt = val if val.tzinfo is not None else val.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    s = str(val).strip()
    return s or None


def fold_outcome_key(text: str | None) -> str:
    """Normalize outcome names across venues (diacritics, '&' vs 'and', punctuation)."""
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", str(text))
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    lowered = ascii_only.lower().replace("&", " and ")
    cleaned = re.sub(r"[^a-z0-9\s]", " ", lowered)
    return re.sub(r"\s+", " ", cleaned).strip()


def clean_card_face_title(title: str | None) -> str:
    """Strip internal merge notes, venue server notes, and market ID annotations (#5165726) from row titles (#12288)."""
    raw = str(title or "").strip()
    if not raw:
        return ""
    cleaned = re.sub(r"\s*\([^)]*(?:#\d+|averaged\s+across\s+venues|on\s+server)[^)]*\)", "", raw, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*\(#\d+(?:\s*\+\s*#\d+)*\)", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ·")
    return cleaned


def clean_card_face_subtitle(subtitle: str | None) -> str:
    """Strip internal market ID annotations (#5165726) and venue implementation notes."""
    raw = str(subtitle or "").strip()
    if not raw:
        return ""
    cleaned = re.sub(r"\s*·\s*Nominee\s*%.*$", "", raw, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*·\s*Paired by club.*$", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*·\s*Verified [A-Za-z0-9\s]+$", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*\(ordered by [^)]*\)", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*\([^)]*#\d+[^)]*\)", "", cleaned)
    return cleaned.strip(" ·")


def compute_server_venue_blend(
    kalshi_prob: float | None,
    polymarket_prob: float | None,
    *,
    kalshi_updated_at: str | None = None,
    polymarket_updated_at: str | None = None,
    source_rows: list[dict] | None = None,
) -> tuple[float | None, str | None, dict[str, Any] | None, str | None]:
    """Compute the server-side blend for a single stage across Kalshi and Polymarket."""
    _ = (kalshi_updated_at, polymarket_updated_at)
    k_val = _valid_prob(kalshi_prob)
    p_val = _valid_prob(polymarket_prob)

    rows: list[dict[str, Any]] = []
    if k_val is not None:
        rows.append({"source": "kalshi", "probability": k_val})
    if p_val is not None:
        rows.append({"source": "polymarket", "probability": p_val})

    if not rows:
        return None, None, None, None

    blended, divergence, rule_name = blend_with_verdict(rows, source_rows=source_rows)
    div_evidence = divergence.as_evidence() if divergence is not None else None
    authority = (
        SERVER_BLEND_AUTHORITY
        if (k_val is not None and p_val is not None)
        else SINGLE_VENUE_AUTHORITY
    )
    return blended, rule_name, div_evidence, authority


def hydrate_paired_metric_entry(
    raw_entry: Mapping[str, Any],
    *,
    verified_sources: Mapping[str, set[str]] | None = None,
) -> dict[str, Any]:
    """Hydrate a single paired-metric entry with server-blended stage probabilities."""
    entry = copy.deepcopy(dict(raw_entry))

    for stage in ("stage_1", "stage_2"):
        kalshi = _valid_prob(entry.get(f"{stage}_kalshi_probability"))
        polymarket = _valid_prob(entry.get(f"{stage}_polymarket_probability"))
        source_rows: list[dict] = []
        blended, rule, divergence, authority = compute_server_venue_blend(
            kalshi, polymarket, source_rows=source_rows,
        )
        probability_key = f"{stage}_probability"
        if source_rows or _valid_prob(entry.get(probability_key)) is None:
            entry[probability_key] = blended
        else:
            authority = SINGLE_VENUE_AUTHORITY
        entry[f"{stage}_blend_rule"] = rule
        entry[f"{stage}_divergence"] = divergence
        entry[f"{stage}_blend_authority"] = authority

        if entry[probability_key] is None:
            mark = no_source_mark("no_probability")
        elif not source_rows or (
            verified_sources is not None
            and any(row["source"] not in verified_sources[stage] for row in source_rows)
        ):
            mark = no_source_mark("source_evidence_incomplete")
        else:
            mark = verified_futures_source_mark(
                ((row["source"], row["probability"]) for row in source_rows),
                blended,
                rule or "",
            )
        entry[f"{stage}_source_mark"] = mark

    return entry


def hydrate_paired_metric_set(raw_set: Mapping[str, Any]) -> dict[str, Any]:
    """Hydrate a paired-metric set's entries from register fields (for `/grade/groupings`)."""
    hydrated = copy.deepcopy(dict(raw_set))
    entries = [
        hydrate_paired_metric_entry(e)
        for e in (raw_set.get("entries") or [])
        if isinstance(e, Mapping)
    ]
    hydrated["entries"] = entries
    hydrated["blend_authority"] = SERVER_BLEND_AUTHORITY
    return hydrated


def read_paired_metric_register(register_path: Path | None = None) -> dict[str, Any]:
    """The register file, each ``entries_from`` filled with that set's films (#13772)."""
    target = register_path or PAIRED_METRIC_REGISTER_PATH
    raw = json.loads(target.read_text(encoding="utf-8"))
    sets = raw.get("sets") or {}
    for pset in sets.values():
        lender = sets.get(pset.get("entries_from")) if isinstance(pset, dict) else None
        if not isinstance(lender, Mapping):
            continue
        pset["entries"] = [
            {
                **{key: film[key] for key in _FILM_FIELDS if key in film},
                "names": [film[key] for key in _FILM_NAME_FIELDS if film.get(key)],
            }
            for film in lender.get("entries") or ()
            if isinstance(film, Mapping)
        ]
    return raw


def load_paired_metric_register(
    register_path: Path | None = None,
) -> dict[str, Any]:
    """Load `paired_metric_register.json` and hydrate every set on the server."""
    raw = read_paired_metric_register(register_path)
    out = copy.deepcopy(raw)
    out.setdefault("rules", {})["blend_authority"] = SERVER_BLEND_AUTHORITY
    raw_sets = raw.get("sets") or {}
    out["sets"] = {
        set_id: hydrate_paired_metric_set(set_data)
        for set_id, set_data in raw_sets.items()
        if isinstance(set_data, Mapping)
    }
    return out


def collect_paired_register_market_ids(
    raw_sets: Mapping[str, Mapping[str, Any]],
) -> set[int]:
    """Return every `FuturesMarket.id` referenced across `raw_sets`."""
    ids: set[int] = set()
    for s in raw_sets.values():
        if not isinstance(s, Mapping):
            continue
        for mkey in ("stage_1_market", "stage_2_market"):
            m = s.get(mkey)
            if isinstance(m, Mapping):
                mid = m.get("id")
                if isinstance(mid, int) and not isinstance(mid, bool) and mid > 0:
                    ids.add(mid)
                comp = m.get("companion_polymarket_id")
                if isinstance(comp, int) and not isinstance(comp, bool) and comp > 0:
                    ids.add(comp)
        ids.update(link["id"] for link in s.get("market_links") or ())
        for e in s.get("entries") or ():
            if not isinstance(e, Mapping):
                continue
            for ekey in (
                "stage_1_market_id",
                "stage_1_polymarket_market_id",
                "stage_2_market_id",
            ):
                eid = e.get(ekey)
                if isinstance(eid, int) and not isinstance(eid, bool) and eid > 0:
                    ids.add(eid)
    return ids


def find_paired_set_id_for_market(
    market_id: int,
    register_path: Path | None = None,
) -> str | None:
    """Return the `set_id` whose `stage_1` or `stage_2` market matches `market_id`, if any."""
    if not isinstance(market_id, int) or isinstance(market_id, bool) or market_id <= 0:
        return None
    raw = read_paired_metric_register(register_path)
    for set_id, s in (raw.get("sets") or {}).items():
        if not isinstance(s, Mapping):
            continue
        if market_id in collect_paired_register_market_ids({set_id: s}):
            return str(set_id)
    return None


def _match_outcome_in_market(
    market: Mapping[str, Any] | None,
    *candidate_names: str | None,
) -> Mapping[str, Any] | None:
    if not isinstance(market, Mapping):
        return None
    outcomes = market.get("outcomes") or market.get("top_outcomes") or ()
    if not isinstance(outcomes, Sequence) or isinstance(outcomes, (str, bytes)):
        return None
    folded_targets = [fold_outcome_key(c) for c in candidate_names if fold_outcome_key(c)]
    if not folded_targets:
        return None
    by_folded: dict[str, Mapping[str, Any]] = {}
    for out in outcomes:
        if isinstance(out, Mapping):
            key = fold_outcome_key(out.get("name") or out.get("label"))
            if key and key not in by_folded:
                by_folded[key] = out
    for target in folded_targets:
        if target in by_folded:
            return by_folded[target]
    return None


def _category_short_label_from_kicker(kicker: str, fallback: str) -> str:
    if "·" in kicker:
        tail = kicker.split("·", 1)[1].strip()
        if tail:
            return tail.title() if tail.isupper() else tail
    return fallback


def _has_result(market: Mapping[str, Any] | None) -> bool:
    """The market is over and says who won."""
    status = str((market or {}).get("status") or "open").strip().lower()
    return status in _SETTLED_STATUSES and any(
        isinstance(o, Mapping) and o.get("is_winner") is True
        for o in (market or {}).get("outcomes") or ()
    )


def _first_show_races(raw_set: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The first show's markets, id and label: one race, two at the Golden Globes."""
    second = (raw_set.get("stage_2_market") or {}).get("id")
    return [link for link in raw_set.get("market_links") or () if link["id"] != second]


def _answers_with_a_title(market: Mapping[str, Any] | None, *names: str | None) -> int:
    """How many answers of one market wear one of these titles."""
    wanted = {key for name in names if (key := fold_outcome_key(name))}
    return sum(
        fold_outcome_key(out.get("name") or out.get("label")) in wanted
        for out in (market or {}).get("outcomes") or ()
        if isinstance(out, Mapping)
    )


def _films_at_the_first_show(
    raw_set: Mapping[str, Any],
    markets_by_id: Mapping[int, Mapping[str, Any]],
    *,
    settled: bool,
) -> list[dict[str, Any]]:
    """Each film of the set with the one race of the first show that it is in.

    Being listed is not being in the race: a venue keeps a film that was not
    nominated at 0, and lists some films in both Golden Globes races. So its race is
    the one that gives it a chance. With a chance in two, nobody can say which is
    meant, and the film is left out. So is a title that stands twice in one market,
    at either show: those are two films. Once the show is over a film without a win is
    at 0 everywhere, and being listed is enough to say that it did not win.
    """
    races = _first_show_races(raw_set)
    shows = [race["id"] for race in races]
    shows.append((raw_set.get("stage_2_market") or {}).get("id"))
    films: list[dict[str, Any]] = []
    for film in raw_set.get("entries") or ():
        entry = dict(film)
        names = entry.pop("names", ())
        if any(_answers_with_a_title(markets_by_id.get(mid), *names) > 1 for mid in shows):
            continue
        listed = [
            (race, leg)
            for race in races
            if (leg := _match_outcome_in_market(markets_by_id.get(race["id"]), *names))
            is not None
        ]
        running = [
            (race, leg)
            for race, leg in listed
            if _valid_prob(leg.get("probability")) or (settled and leg.get("is_winner") is True)
        ]
        if len(running) > 1 or not (running or (settled and listed)):
            continue
        race, leg = (running or listed)[0]
        entry["stage_1_market_id"] = race["id"]
        entry["stage_1_outcome"] = leg.get("name") or leg.get("label")
        if running and len(races) > 1:
            entry["detail"] = race["label"]
        films.append(entry)
    return films


def _sole_leader(
    market: Mapping[str, Any] | None,
    entries: Sequence[Mapping[str, Any]],
    stage: str,
) -> str | None:
    """The listed film that alone leads its WHOLE market in printed percents.

    ``None`` on a tie, and when the leader is a film this set does not list.
    """
    priced = [
        (math.floor(prob * 100 + 0.5), out)
        for out in (market or {}).get("outcomes") or ()
        if isinstance(out, Mapping) and (prob := _valid_prob(out.get("probability"))) is not None
    ]
    best = max((pct for pct, _ in priced), default=0)
    leaders = [out for pct, out in priced if pct == best]
    if best <= 0 or len(leaders) != 1:
        return None
    for entry in entries:
        if _match_outcome_in_market(
            market, entry.get(f"{stage}_outcome"), entry.get("subject")
        ) is leaders[0]:
            return str(entry.get("subject") or "") or None
    return None


def _compose_two_show_title(
    raw_set: Mapping[str, Any],
    entries: Sequence[Mapping[str, Any]],
    markets: tuple[Mapping[str, Any] | None, Mapping[str, Any] | None],
    *,
    stage_1_settled: bool,
    stage_2_winner: str | None,
) -> str:
    """Who leads at each show, or the set's own title when that has no one answer."""
    title = str(raw_set.get("title") or "")
    second = str(raw_set.get("stage_2_show") or raw_set.get("stage_2_label") or "")
    if stage_2_winner:
        return f"{stage_2_winner} wins {raw_set.get('award')} at {second}"
    # The Golden Globes give the award twice, so nobody leads "at the Golden Globes",
    # also when the films listed today are all from one of the two races.
    if stage_1_settled or len(_first_show_races(raw_set)) != 1:
        return title
    first = str(raw_set.get("stage_1_show") or raw_set.get("stage_1_label") or "")
    leader_1 = _sole_leader(markets[0], entries, "stage_1")
    leader_2 = _sole_leader(markets[1], entries, "stage_2")
    if not leader_1 or not leader_2:
        return title
    if leader_1 == leader_2:
        return f"{leader_1} leads at both {first} and {second}"
    return f"{leader_1} leads at {first}, {leader_2} at {second}"


def _compose_live_paired_title(
    raw_set: Mapping[str, Any],
    entries: Sequence[Mapping[str, Any]],
    *,
    stage_1_settled: bool,
    stage_2_winner: str | None,
) -> str:
    kicker = str(raw_set.get("kicker") or "")
    cat_label = _category_short_label_from_kicker(kicker, "this category")
    if stage_2_winner:
        return f"{stage_2_winner} wins {cat_label}"

    ranked = sorted(
        entries,
        key=lambda e: (
            -(e.get("stage_2_probability") if isinstance(e.get("stage_2_probability"), (int, float)) else -1.0),
            -(e.get("stage_1_probability") if isinstance(e.get("stage_1_probability"), (int, float)) else -1.0),
            str(e.get("subject") or ""),
        ),
    )
    if not ranked:
        return str(raw_set.get("title") or cat_label)

    leader = str(ranked[0].get("subject") or "").strip()
    if stage_1_settled:
        nom_count = sum(1 for e in entries if e.get("stage_1_settled_state") == "yes")
        if nom_count >= 2:
            return f"{leader} leads the {nom_count} {cat_label} nominees"
        return f"{leader} leads {cat_label}"

    is_person_set = any(
        str(e.get("subject_key") or "").startswith("person:") for e in entries
    )
    is_team_set = any(
        str(e.get("subject_key") or "").startswith("team:") for e in entries
    )
    unit = "contenders" if is_person_set else "teams" if is_team_set else "films"
    s1_verb = (
        "to make the playoffs"
        if "playoff" in str(raw_set.get("stage_1_label") or "").lower()
        else "to be nominated"
    )
    high_s1 = sum(
        1
        for e in entries
        if isinstance(e.get("stage_1_probability"), (int, float))
        and float(e["stage_1_probability"]) >= 0.75
    )
    if high_s1 >= 2:
        return f"{leader} leads {cat_label}, with {high_s1} {unit} at 75% or better {s1_verb}"
    if len(ranked) >= 2:
        runner_up = str(ranked[1].get("subject") or "").strip()
        if runner_up:
            return f"{leader} leads {cat_label} ahead of {runner_up}"
    return f"{leader} leads {cat_label}"


def _stage_1_is_known(entry: Mapping[str, Any]) -> bool:
    """A chance, or a result: a tick, a cross, or the words that name a loss."""
    return (
        entry.get("stage_1_probability") is not None
        or entry.get("stage_1_settled_state") in {"yes", "no"}
        or bool(entry.get("missing_stage_1_reason"))
    )


def hydrate_paired_metric_set_from_markets(
    raw_set: Mapping[str, Any],
    markets_by_id: Mapping[int, Mapping[str, Any]],
    *,
    min_paired_entries: int = 3,
    allow_register_fallback: bool = False,
) -> dict[str, Any] | None:
    """Hydrate `raw_set` strictly from live `markets_by_id` rows (never stale snapshot numbers)."""
    compares_shows = raw_set.get("compares_shows") is True
    min_paired_entries = int(raw_set.get("min_paired_entries") or min_paired_entries)
    s1_meta = raw_set.get("stage_1_market") if isinstance(raw_set.get("stage_1_market"), Mapping) else {}
    s2_meta = raw_set.get("stage_2_market") if isinstance(raw_set.get("stage_2_market"), Mapping) else {}
    s1_id = int(s1_meta.get("id") or 0)
    s1_poly_id = int(s1_meta.get("companion_polymarket_id") or 0)
    s2_id = int(s2_meta.get("id") or 0)

    m_s1 = markets_by_id.get(s1_id) if s1_id > 0 else None
    m_s1_poly = markets_by_id.get(s1_poly_id) if s1_poly_id > 0 else None
    m_s2 = markets_by_id.get(s2_id) if s2_id > 0 else None

    if m_s2 is None and m_s1 is None and m_s1_poly is None:
        if allow_register_fallback:
            return hydrate_paired_metric_set(raw_set)
        return None

    if m_s2 is None or str(m_s2.get("status") or "open").strip().lower() == "withdrawn":
        return None
    if (
        (m_s1 is None or str(m_s1.get("status") or "open").strip().lower() == "withdrawn")
        and (m_s1_poly is None or str(m_s1_poly.get("status") or "open").strip().lower() == "withdrawn")
    ):
        return None

    stage_1_settled = _has_result(m_s1 or m_s1_poly) or bool(raw_set.get("stage_1_settled"))
    raw_entries: Sequence[Any] = raw_set.get("entries") or ()
    if compares_shows:
        # The show is over when each of its races is.
        stage_1_settled = all(
            _has_result(markets_by_id.get(race["id"])) for race in _first_show_races(raw_set)
        )
        raw_entries = _films_at_the_first_show(
            raw_set, markets_by_id, settled=stage_1_settled
        )

    s2_status = str(m_s2.get("status") or "open").strip().lower()
    s2_outs_all = m_s2.get("outcomes") or ()
    stage_2_winner_out = next(
        (o for o in s2_outs_all if isinstance(o, Mapping) and o.get("is_winner") is True),
        None,
    )
    stage_2_settled = s2_status in _SETTLED_STATUSES and stage_2_winner_out is not None

    hydrated_entries: list[dict[str, Any]] = []
    observed_stamps: list[str] = []
    stage_2_winner_subject: str | None = None

    for raw_entry in raw_entries:
        if not isinstance(raw_entry, Mapping):
            continue
        entry = copy.deepcopy(dict(raw_entry))
        # Clear static snapshot probabilities so every served figure comes strictly from `markets_by_id`
        for k in (
            "stage_1_probability",
            "stage_1_kalshi_probability",
            "stage_1_polymarket_probability",
            "stage_2_probability",
            "stage_2_kalshi_probability",
            "stage_2_polymarket_probability",
        ):
            entry.pop(k, None)

        e_s1_market = markets_by_id.get(int(entry.get("stage_1_market_id") or s1_id)) or m_s1
        e_s1_poly_market = (
            markets_by_id.get(int(entry.get("stage_1_polymarket_market_id") or s1_poly_id))
            or m_s1_poly
        )
        e_s2_market = markets_by_id.get(int(entry.get("stage_2_market_id") or s2_id)) or m_s2

        out_s1_k = _match_outcome_in_market(
            e_s1_market, entry.get("stage_1_outcome"), entry.get("subject")
        )
        out_s1_p = _match_outcome_in_market(
            e_s1_poly_market,
            entry.get("stage_1_polymarket_outcome"),
            entry.get("stage_1_outcome"),
            entry.get("subject"),
        )
        out_s2 = _match_outcome_in_market(
            e_s2_market, entry.get("stage_2_outcome"), entry.get("subject")
        )
        verified_sources: dict[str, set[str]] = {"stage_1": set(), "stage_2": set()}

        # Populate per-venue Stage 1 probabilities based on venue source
        if out_s1_k is not None:
            src_1 = str((e_s1_market or {}).get("source") or "").strip().lower()
            p1 = _valid_prob(out_s1_k.get("probability"))
            obs1 = _iso_stamp(out_s1_k.get("observed_at") or out_s1_k.get("last_updated"))
            if obs1:
                observed_stamps.append(obs1)
            venue = "polymarket" if "poly" in src_1 and out_s1_p is None else "kalshi"
            entry[f"stage_1_{venue}_probability"] = p1
            if src_1 == venue:
                verified_sources["stage_1"].add(venue)
            if stage_1_settled:
                if out_s1_k.get("is_winner") is True:
                    entry["stage_1_settled_state"] = "yes"
                elif out_s1_k.get("is_winner") is False and compares_shows:
                    # Every client reads "no" as out of the second race too.
                    entry[f"stage_1_{venue}_probability"] = None
                    entry["missing_stage_1_reason"] = str(
                        raw_set.get("stage_1_settled_no_label") or "Did not win"
                    )
                elif out_s1_k.get("is_winner") is False:
                    entry["stage_1_settled_state"] = "no"

        if out_s1_p is not None and e_s1_poly_market is not e_s1_market:
            p1_poly = _valid_prob(out_s1_p.get("probability"))
            obs1p = _iso_stamp(out_s1_p.get("observed_at") or out_s1_p.get("last_updated"))
            if obs1p:
                observed_stamps.append(obs1p)
            entry["stage_1_polymarket_probability"] = p1_poly
            if str((e_s1_poly_market or {}).get("source") or "").strip().lower() == "polymarket":
                verified_sources["stage_1"].add("polymarket")

        if out_s2 is not None:
            src_2 = str((e_s2_market or {}).get("source") or "").strip().lower()
            p2 = _valid_prob(out_s2.get("probability"))
            obs2 = _iso_stamp(out_s2.get("observed_at") or out_s2.get("last_updated"))
            if obs2:
                observed_stamps.append(obs2)
            venue = "polymarket" if "poly" in src_2 else "kalshi"
            entry[f"stage_2_{venue}_probability"] = p2
            if src_2 == venue:
                verified_sources["stage_2"].add(venue)
            entry["stage_2_outcome_id"] = out_s2.get("id")
            if stage_2_settled and out_s2.get("is_winner") is True:
                stage_2_winner_subject = str(entry.get("subject") or "")

        hydrated_entry = hydrate_paired_metric_entry(entry, verified_sources=verified_sources)
        if out_s2 is not None and (display := out_s2.get("detail_display")) is not None:
            hydrated_entry["stage_2_probability"] = display.get("probability")
            hydrated_entry["stage_2_rendered_percent"] = display.get("rendered_percent")
            hydrated_entry["stage_2_source_mark"] = (
                display.get("source_mark") or no_source_mark("no_probability")
            )
        if (
            compares_shows
            and hydrated_entry.get("stage_1_probability") is not None
            and (display := (out_s1_k or {}).get("detail_display"))
        ):
            # Column one is a winner market as well: print what its own page prints.
            hydrated_entry["stage_1_probability"] = display.get("probability")
            hydrated_entry["stage_1_rendered_percent"] = display.get("rendered_percent")
            hydrated_entry["stage_1_source_mark"] = (
                display.get("source_mark") or no_source_mark("no_probability")
            )
        for stage, settled, outcome in (
            ("stage_1", stage_1_settled, out_s1_k),
            ("stage_2", stage_2_settled, out_s2),
        ):
            if settled:
                mark = (outcome or {}).get("source_mark") or {}
                hydrated_entry[f"{stage}_source_mark"] = (
                    mark if mark.get("state") == "settled" else no_source_mark("result_unknown")
                )
        has_s1 = _stage_1_is_known(hydrated_entry)
        if compares_shows and hydrated_entry.get("stage_2_probability") is None:
            continue  # one number is no comparison
        if has_s1:
            hydrated_entries.append(hydrated_entry)

    both_priced_count = sum(
        1
        for e in hydrated_entries
        if _stage_1_is_known(e) and e.get("stage_2_probability") is not None
    )
    if both_priced_count < min_paired_entries and not stage_2_settled:
        return None

    hydrated = copy.deepcopy(dict(raw_set))
    hydrated["entries"] = hydrated_entries
    hydrated["stage_1_settled"] = stage_1_settled
    hydrated["stage_2_settled"] = stage_2_settled
    hydrated["stage_2_winner_subject"] = stage_2_winner_subject
    hydrated["blend_authority"] = SERVER_BLEND_AUTHORITY
    hydrated["title"] = (
        _compose_two_show_title(
            raw_set,
            hydrated_entries,
            (m_s1, m_s2),
            stage_1_settled=stage_1_settled,
            stage_2_winner=stage_2_winner_subject,
        )
        if compares_shows
        else _compose_live_paired_title(
            raw_set,
            hydrated_entries,
            stage_1_settled=stage_1_settled,
            stage_2_winner=stage_2_winner_subject,
        )
    )
    cleaned_sub = clean_card_face_subtitle(str(raw_set.get("subtitle") or ""))
    hydrated["subtitle"] = (
        cleaned_sub
        or f"{raw_set.get('stage_1_label', 'Nominated')} % and {raw_set.get('stage_2_label', 'Wins')} % side by side"
    )
    for mkey in ("stage_1_market", "stage_2_market"):
        m_obj = hydrated.get(mkey)
        if isinstance(m_obj, dict) and m_obj.get("name"):
            m_obj["name"] = clean_card_face_title(str(m_obj["name"]))
    if observed_stamps:
        # #7785 floor rule: oldest observed timestamp across rendered contenders
        hydrated["as_of"] = min(observed_stamps)
    return hydrated


def serialize_futures_market_for_pairing(fm: Any) -> dict[str, Any]:
    """Convert an ORM `FuturesMarket` (with `.outcomes` loaded) into a plain dict."""
    mkt_obs = _iso_stamp(getattr(fm, "prices_updated_at", None) or getattr(fm, "updated_at", None))
    outs_list: list[dict[str, Any]] = []
    for o in getattr(fm, "outcomes", None) or []:
        raw_p = getattr(o, "current_probability", None)
        if raw_p is None:
            raw_p = getattr(o, "probability", None)
        probability = _valid_prob(raw_p)
        outs_list.append(
            {
                "id": int(o.id),
                "name": str(getattr(o, "name", "") or ""),
                "probability": probability,
                "source_mark": futures_outcome_source_mark(fm, o, {"probability": probability}),
                "is_winner": getattr(o, "is_winner", None),
                "observed_at": _iso_stamp(getattr(o, "last_updated", None)) or mkt_obs,
            }
        )
    return {
        "id": int(fm.id),
        "name": str(getattr(fm, "name", "") or ""),
        "status": str(getattr(fm, "status", "open") or "open"),
        "source": str(getattr(fm, "source", "") or ""),
        "category": str(getattr(fm, "llm_sport_category", None) or getattr(fm, "category", None) or "entertainment"),
        "mutually_exclusive": getattr(fm, "mutually_exclusive", None),
        "resolution_date": _iso_stamp(getattr(fm, "resolution_date", None)),
        "prices_updated_at": mkt_obs,
        "updated_at": mkt_obs,
        "outcomes": outs_list,
    }


async def load_live_paired_metric_sets(
    db: Any,
    *,
    set_ids: Sequence[str] | None = None,
    prefix: str | None = None,
    register_path: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Hydrate the paired sets, taking each winner column from its full market field."""
    from app.models.models import FuturesMarket

    raw_sets = read_paired_metric_register(register_path).get("sets") or {}

    selected_raw: dict[str, Mapping[str, Any]] = {}
    wanted = set(set_ids) if set_ids is not None else None
    for sid, sdata in raw_sets.items():
        if not isinstance(sdata, Mapping):
            continue
        if wanted is not None and sid not in wanted:
            continue
        if prefix is not None and not str(sid).startswith(prefix):
            continue
        selected_raw[str(sid)] = sdata

    if not selected_raw:
        return {}

    market_ids = collect_paired_register_market_ids(selected_raw)
    if not market_ids:
        return {}

    markets_by_id: dict[int, Mapping[str, Any]] = {}
    if isinstance(db, Mapping):
        markets_by_id = {int(k): v for k, v in db.items() if isinstance(v, Mapping)}
    elif isinstance(db, (list, tuple)):
        markets_by_id = {
            int(m["id"]): m
            for m in db
            if isinstance(m, Mapping)
            and isinstance(m.get("id"), int)
            and not isinstance(m.get("id"), bool)
        }
    elif hasattr(db, "execute"):
        from app.routes.futures import (
            _apply_verified_title_to_detail,
            _fleet_newest_observation,
            _format_market_detail,
            _resolve_verified_title,
            _verified_title_market_stmt,
            out_legs_by_market,
            withheld_price_outcome_ids_for_markets,
        )
        from app.utils.futures_dated_trades import marked_trade_outcome_ids
        from app.utils.futures_price_screen import project_dated_trade_market

        stmt = _verified_title_market_stmt().where(FuturesMarket.id.in_(sorted(market_ids)))
        rows = (await db.execute(stmt)).unique().scalars().all()
        winner_ids = {
            (sdata.get("stage_2_market") or {}).get("id") for sdata in selected_raw.values()
        }
        winner_ids.update(
            entry.get("stage_2_market_id")
            for sdata in selected_raw.values()
            for entry in sdata.get("entries") or ()
            if isinstance(entry, Mapping)
        )
        # Both columns of a comparison of two shows are winner markets (#13772).
        winner_ids.update(
            race["id"] for sdata in selected_raw.values() for race in _first_show_races(sdata)
        )
        winner_markets = [
            fm for fm in rows
            if not isinstance(fm, Mapping)
            and fm.id in winner_ids
            and fm.status in {"open", "active"}
            and fm.mutually_exclusive is True
        ]
        displayed_fields = {}
        to_screen = {fm.id: fm for fm in winner_markets}
        to_screen.update({
            fm.id: fm for fm in rows
            if not isinstance(fm, Mapping) and marked_trade_outcome_ids(fm)
        })
        withheld = (
            await withheld_price_outcome_ids_for_markets(db, list(to_screen.values()))
            if to_screen else {}
        )
        if winner_markets:
            fleet = await _fleet_newest_observation(db, *winner_markets)
            out_divisions = await out_legs_by_market(winner_markets)
            for fm in winner_markets:
                detail = _format_market_detail(
                    fm, None, withheld.get(fm.id, set()),
                    fleet_newest_observation=fleet,
                    out_division_labels=out_divisions.get(fm.id),
                    normalize_numbers=False,
                )
                _apply_verified_title_to_detail(detail, await _resolve_verified_title(db, fm), fm)
                displayed_fields[fm.id] = {row["id"]: row for row in detail["outcomes"]}
        for fm in rows:
            if isinstance(fm, Mapping):
                mid = fm.get("id")
                if isinstance(mid, int) and not isinstance(mid, bool) and mid in market_ids:
                    markets_by_id[int(mid)] = fm
            elif getattr(fm, "id", None) is not None:
                mid = int(fm.id)
                if mid in market_ids:
                    serialized = serialize_futures_market_for_pairing(
                        project_dated_trade_market(fm, withheld.get(mid))
                    )
                    if (displayed := displayed_fields.get(mid)) is not None:
                        for row in serialized["outcomes"]:
                            row["detail_display"] = displayed.get(row["id"], {})
                    markets_by_id[mid] = serialized

    hydrated_sets: dict[str, dict[str, Any]] = {}
    for sid, sdata in selected_raw.items():
        hydrated = hydrate_paired_metric_set_from_markets(
            sdata, markets_by_id, allow_register_fallback=False
        )
        if hydrated is not None:
            hydrated_sets[sid] = hydrated
    return hydrated_sets
