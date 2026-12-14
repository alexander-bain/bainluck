"""Offline drawer, card-mixer, and scorer for the 200-search owner eval (#15675, Call 363).

Zero production Search requests, zero model calls, and zero search text in git:
- Reads a local search-log export + local catalog snapshot on disk.
- Screens out potential PII (`@`, URLs, runs of 7+ digits) before any storage.
- Draws 200 queries deterministically under seed ``15675-first-200``:
  - 20 most-searched (certainty)
  - 40 more repeated hits (10 held-back + 30 non-held-back)
  - 80 single-occurrence hits (20 held-back + 60 non-held-back)
  - 60 zero-result queries: 20 repeated (5 held-back + 15 rest) + 40 single (10 held-back + 30 rest)
  where held-back means ``sha256(key)[0] in "0123"`` (Call 362).
- Builds up to 6 unlabelled candidate cards per search offline from the catalog snapshot
  (mixing first-5 served-style matches + first-5 wide catalog lookup matches).
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

SEARCH_EVAL_SURFACE = "label_search"
SEARCH_EVAL_SLATE_ID = "search-first-200-v1"
SEARCH_EVAL_SEED = "15675-first-200"

_URL_RE = re.compile(
    r"https?://|www\.|\b[a-z0-9-]+\.(?:com|org|net|io|co|gov|edu)\b",
    re.IGNORECASE,
)
_SEVEN_DIGITS_RE = re.compile(r"\d{7,}")
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def normalize_search_key(query: str) -> str:
    """Normalize a search query for deduplication, hashing, and deterministic ordering."""
    return " ".join((query or "").strip().lower().split())


def is_held_back_search(key: str) -> bool:
    """Call 362 holdout: SHA-256 of normalized key starts with hex digit 0..3."""
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return digest[0] in "0123"


def _order_digest(key: str, *, salt: str = SEARCH_EVAL_SEED) -> str:
    return hashlib.sha256(f"{salt}:{key}".encode("utf-8")).hexdigest()


def passes_search_pii_screen(query: str) -> bool:
    """Call 363 Rule 4: skip queries with `@`, a web address, or >= 7 consecutive digits."""
    text = query or ""
    if "@" in text:
        return False
    if _URL_RE.search(text):
        return False
    if _SEVEN_DIGITS_RE.search(text):
        return False
    return True


def count_band(count: int) -> str:
    """Coarse count band for non-sensitive manifests (no raw query text or hashes)."""
    c = max(0, int(count))
    if c <= 1:
        return "1"
    if c <= 4:
        return "2-4"
    if c <= 9:
        return "5-9"
    if c <= 24:
        return "10-24"
    return "25+"


def compute_prefix_share(keys: Iterable[str]) -> tuple[int, int]:
    """Return ``(prefix_count, total_count)`` for strict prefixes (len >= 2) of another key."""
    key_set = {k for k in keys if k}
    if not key_set:
        return 0, 0
    prefixes = 0
    for k in key_set:
        if len(k) >= 2 and any(other != k and other.startswith(k) for other in key_set):
            prefixes += 1
    return prefixes, len(key_set)


def _draw_stratified(
    pool: Sequence[dict[str, Any]],
    *,
    held_target: int,
    rest_target: int,
    group_name: str,
) -> list[dict[str, Any]]:
    held = sorted(
        (r for r in pool if r["holdout"]),
        key=lambda r: _order_digest(r["key"]),
    )
    rest = sorted(
        (r for r in pool if not r["holdout"]),
        key=lambda r: _order_digest(r["key"]),
    )
    picked_held = held[:held_target]
    picked_rest = rest[:rest_target]
    total_target = held_target + rest_target
    picked = picked_held + picked_rest
    if len(picked) < total_target:
        used = {r["key"] for r in picked}
        leftover = sorted(
            (r for r in pool if r["key"] not in used),
            key=lambda r: _order_digest(r["key"]),
        )
        picked.extend(leftover[: total_target - len(picked)])
    out: list[dict[str, Any]] = []
    for r in picked:
        entry = dict(r)
        entry["group"] = group_name
        out.append(entry)
    return out


def draw_first_200_searches(
    rows: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Draw 200 searches under Call 363 Rules 1-5 from aggregated search-log rows.

    Returns ``(drawn_items, stats)`` where ``stats`` contains only aggregate counts
    and ``manifest`` contains only ``draw_index``, ``group``, ``holdout``, ``count_band``.
    """
    screened: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    pii_skipped = 0

    for row in rows:
        raw_query = str(row.get("query") or "")
        key = normalize_search_key(raw_query)
        if not key:
            continue
        if not passes_search_pii_screen(raw_query):
            pii_skipped += 1
            continue
        if key in seen_keys:
            continue
        seen_keys.add(key)
        cnt = max(1, int(row.get("count") or 1))
        returned_any = bool(row.get("returned_anything"))
        screened.append(
            {
                "key": key,
                "query": raw_query.strip(),
                "count": cnt,
                "count_band": count_band(cnt),
                "returned_anything": returned_any,
                "holdout": is_held_back_search(key),
            }
        )

    prefix_count, pool_total = compute_prefix_share(r["key"] for r in screened)

    # Rule 1: 20 most-searched go in with certainty (tie-break by seeded hash)
    by_demand = sorted(
        screened,
        key=lambda r: (-r["count"], _order_digest(r["key"])),
    )
    top_20: list[dict[str, Any]] = []
    top_keys: set[str] = set()
    for r in by_demand[:20]:
        entry = dict(r)
        entry["group"] = "top_20"
        top_20.append(entry)
        top_keys.add(entry["key"])

    remaining = [r for r in screened if r["key"] not in top_keys]
    rep_hits = [r for r in remaining if r["returned_anything"] and r["count"] >= 2]
    single_hits = [r for r in remaining if r["returned_anything"] and r["count"] == 1]
    zero_rep = [r for r in remaining if not r["returned_anything"] and r["count"] >= 2]
    zero_single = [r for r in remaining if not r["returned_anything"] and r["count"] == 1]

    drawn_rep_hits = _draw_stratified(
        rep_hits, held_target=10, rest_target=30, group_name="repeated_hit"
    )
    drawn_single_hits = _draw_stratified(
        single_hits, held_target=20, rest_target=60, group_name="single_hit"
    )
    drawn_zero_rep = _draw_stratified(
        zero_rep, held_target=5, rest_target=15, group_name="zero_result_repeated"
    )
    drawn_zero_single = _draw_stratified(
        zero_single, held_target=10, rest_target=30, group_name="zero_result_single"
    )

    combined = top_20 + drawn_rep_hits + drawn_single_hits + drawn_zero_rep + drawn_zero_single
    # Deterministic presentation order across the 200 items
    combined.sort(key=lambda r: _order_digest(r["key"], salt=f"{SEARCH_EVAL_SEED}:order"))

    drawn_items: list[dict[str, Any]] = []
    manifest: list[dict[str, Any]] = []
    group_counts: dict[str, int] = {}
    holdout_count = 0

    for idx, item in enumerate(combined, 1):
        group_name = item["group"]
        group_counts[group_name] = group_counts.get(group_name, 0) + 1
        if item["holdout"]:
            holdout_count += 1
        drawn_items.append(
            {
                "draw_index": idx,
                "item_key": str(idx),
                "group": group_name,
                "holdout": bool(item["holdout"]),
                "count": int(item["count"]),
                "count_band": item["count_band"],
                "returned_anything": bool(item["returned_anything"]),
                "query": item["query"],
            }
        )
        manifest.append(
            {
                "draw_index": idx,
                "group": group_name,
                "holdout": bool(item["holdout"]),
                "count_band": item["count_band"],
            }
        )

    stats = {
        "seed": SEARCH_EVAL_SEED,
        "pool_total": pool_total,
        "pii_skipped": pii_skipped,
        "prefix_count": prefix_count,
        "prefix_share": round(prefix_count / pool_total, 4) if pool_total else 0.0,
        "drawn_total": len(drawn_items),
        "holdout_count": holdout_count,
        "group_counts": group_counts,
        "manifest": manifest,
    }
    return drawn_items, stats


def load_catalog_snapshot_items(
    catalog_dir: Path,
) -> tuple[list[dict[str, Any]], int]:
    """Load deduplicated market/event records from a local public catalog snapshot dir.

    Returns ``(items, skipped_files)`` where ``skipped_files`` counts any ``*.json``
    snapshot file that could not be read or parsed.
    """
    items_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    skipped_files = 0

    def _add_record(
        kind: str,
        raw_id: Any,
        title: str,
        *,
        subtitle: str = "",
        category: str = "",
        outcomes: Sequence[str] = (),
        volume: float = 0.0,
    ) -> None:
        if raw_id is None or not title:
            return
        key = (kind, str(raw_id))
        if key in items_by_key:
            return
        items_by_key[key] = {
            "kind": kind,
            "id": str(raw_id),
            "title": title.strip(),
            "subtitle": subtitle.strip(),
            "category": category.strip(),
            "outcomes": [str(o).strip() for o in outcomes if str(o).strip()][:6],
            "volume": float(volume or 0.0),
        }

    for path in sorted(catalog_dir.glob("*.json")):
        if path.name.startswith("_") or path.name == "open_volumes.json":
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            skipped_files += 1
            continue
        rows: list[Any] = []
        if isinstance(payload, dict):
            for list_key in ("events", "futures", "markets", "items"):
                val = payload.get(list_key)
                if isinstance(val, list):
                    rows.extend(val)
        elif isinstance(payload, list):
            rows = payload

        for row in rows:
            if not isinstance(row, Mapping):
                continue
            if "home_team" in row or "away_team" in row or row.get("event_id"):
                eid = row.get("event_id") or row.get("id")
                home = str(row.get("home_team") or "").strip()
                away = str(row.get("away_team") or "").strip()
                title = str(row.get("title") or row.get("name") or "").strip()
                if not title and (home or away):
                    title = f"{away} @ {home}" if away and home else (home or away)
                _add_record(
                    "event",
                    eid,
                    title,
                    subtitle=str(row.get("league") or row.get("sport_key") or ""),
                    category=str(row.get("sport_key") or "sports"),
                    outcomes=[x for x in (home, away) if x],
                    volume=float(row.get("volume") or 0.0),
                )
            else:
                mid = row.get("market_id") or row.get("id")
                title = str(row.get("title") or row.get("name") or "").strip()
                raw_outcomes = row.get("outcomes") or []
                outcome_names = []
                for o in raw_outcomes:
                    if isinstance(o, Mapping):
                        outcome_names.append(str(o.get("name") or o.get("outcome_name") or ""))
                    else:
                        outcome_names.append(str(o))
                _add_record(
                    "market",
                    mid,
                    title,
                    subtitle=str(row.get("group_title") or row.get("source") or ""),
                    category=str(row.get("category") or row.get("llm_sport_category") or ""),
                    outcomes=outcome_names,
                    volume=float(row.get("volume") or 0.0),
                )

    return list(items_by_key.values()), skipped_files


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall((text or "").lower())


def _snapshot_item_to_orm_row(item: Mapping[str, Any]) -> Any:
    """Build a lightweight ORM-shaped Event or FuturesMarket from a snapshot item."""
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace

    from app.models.models import Event, Sport

    now = datetime.now(timezone.utc)
    if item["kind"] == "event":
        parts = [p.strip() for p in str(item.get("title") or "").split("@", 1)]
        away = parts[0] if len(parts) == 2 else str(item.get("title") or "")
        home = parts[1] if len(parts) == 2 else str(item.get("title") or "")
        sport_key = str(item.get("category") or "sports")
        sport = Sport(
            id=1,
            key=sport_key,
            name=str(item.get("subtitle") or sport_key),
            group="Sports",
            active=True,
        )
        ev = Event(
            id=int(item["id"]) if str(item["id"]).isdigit() else hash(item["id"]) & 0x7FFFFFFF,
            sport_id=1,
            away_team_name=away,
            home_team_name=home,
            commence_time=now + timedelta(days=1),
            status="scheduled",
        )
        ev.sport = sport
        return ev

    mid = int(item["id"]) if str(item["id"]).isdigit() else hash(item["id"]) & 0x7FFFFFFF
    outcomes = [
        SimpleNamespace(
            id=mid * 10 + idx + 1,
            name=o,
            probability=0.5,
            current_probability=0.5,
            opening_probability=0.5,
            is_winner=None,
            price=0.5,
            probability_change_24h=None,
            american_odds=None,
            current_american_odds=None,
            current_yes_ask=None,
            current_yes_bid=None,
            rank=None,
            sort_order=idx + 1,
            external_id=f"leg-{mid}-{idx + 1}",
            last_updated=None,
            calibration_probability=None,
            volume=None,
            price_changed_at=None,
            resolution_source=None,
        )
        for idx, o in enumerate(item.get("outcomes") or ["Yes", "No"])
    ]
    return SimpleNamespace(
        id=mid,
        name=str(item.get("title") or ""),
        external_id=f"snap-{mid}",
        llm_sport_category=str(item.get("category") or "culture"),
        category=str(item.get("category") or "culture"),
        market_tier=5,
        market_type="duel",
        sport=None,
        sport_id=None,
        source=str(item.get("subtitle") or "snapshot"),
        volume=float(item.get("volume") or 0.0),
        status="open",
        resolution_date=(now + timedelta(days=30)).date(),
        updated_at=now,
        canonical_market_key=None,
        image_url=None,
        hook_description=None,
        group_id=None,
        event_id=None,
        mutually_exclusive=True,
        outcomes=outcomes,
    )


async def run_served_search_on_snapshot(
    query: str,
    catalog_items: Sequence[Mapping[str, Any]],
    *,
    limit: int = 5,
) -> tuple[list[dict[str, Any]], str | None]:
    """Run ``app.routes.events.search_events`` offline against the catalog snapshot.

    Returns ``(served_cards[:limit], served_first_card_id)``.
    """
    from unittest.mock import AsyncMock, MagicMock, patch

    from app.routes import events as events_route

    q_norm = normalize_search_key(query)
    q_tokens = [t for t in _tokenize(q_norm) if len(t) >= 2]
    if not q_tokens:
        return [], None

    matched_events = []
    matched_futures = []
    items_by_card_id: dict[str, Mapping[str, Any]] = {}
    for item in catalog_items:
        card_id = f"{item['kind']}:{item['id']}"
        items_by_card_id[card_id] = item
        hay = (
            f"{item.get('title') or ''} {item.get('subtitle') or ''} "
            f"{' '.join(str(o) for o in (item.get('outcomes') or []))}"
        ).lower()
        if any(tok in hay for tok in q_tokens):
            orm_row = _snapshot_item_to_orm_row(item)
            if item["kind"] == "event":
                matched_events.append(orm_row)
            else:
                matched_futures.append(orm_row)

    def _make_result(rows=None, scalars=None, grouped=None):
        res = MagicMock()
        vals = list(scalars if scalars is not None else (rows or []))
        res.scalars.return_value.all.return_value = vals
        res.scalars.return_value.unique.return_value.all.return_value = vals
        res.scalars.return_value.first.return_value = None
        res.fetchall.return_value = []
        res.all.return_value = list(grouped or [])
        res.scalar.return_value = len(matched_events)
        res.scalar_one_or_none.return_value = None
        res.first.return_value = None
        res.mappings.return_value.all.return_value = []
        return res

    async def _execute(stmt, *a, **k):
        low = str(stmt).lower()
        if "count(" in low and "futures_markets" not in low:
            if matched_events:
                sp = matched_events[0].sport
                return _make_result(grouped=[(sp.key, sp.name, len(matched_events))])
            return _make_result()
        if "futures_markets" in low and low.lstrip().startswith("select futures_markets.id,"):
            return _make_result(scalars=matched_futures[:200])
        if "futures_markets" in low or "odds_snapshots" in low or "teams" in low or "is_duplicate_of" in low:
            return _make_result()
        if "from events" in low:
            return _make_result(rows=matched_events[:100])
        return _make_result()

    fake_db = AsyncMock()
    fake_db.execute = AsyncMock(side_effect=_execute)
    fake_db.begin_nested = AsyncMock(return_value=AsyncMock())
    fake_db.scalar = AsyncMock(return_value=False)

    rc = MagicMock()
    rc.get.return_value = None

    with (
        patch("app.tasks.redis_state.get_redis_client", return_value=rc),
        patch("app.routes.events._load_gei_percentiles", new=AsyncMock(return_value={})),
        patch("app.routes.events._build_team_lookup", new=AsyncMock(return_value={})),
        patch("app.routes.events.folded_probability_sources_batch", new=AsyncMock(return_value={})),
        patch("app.utils.proven_duplicates.folded_card_numbers_batch", new=AsyncMock(return_value=({}, {}))),
        patch("app.routes.events._record_trending", new=MagicMock()),
    ):
        try:
            payload = await events_route.search_events(
                request=MagicMock(),
                response=MagicMock(),
                q=query,
                sport=None,
                tags=None,
                page=1,
                per_page=25,
                days_back=30,
                include_upcoming=True,
                debug_timing=False,
                db=fake_db,
                current_user=None,
            )
        except Exception:  # noqa: BLE001
            payload = {}

    served_cards: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for ev in (payload.get("results") or [])[:limit]:
        cid = f"event:{ev.get('id')}"
        if cid in items_by_card_id and cid not in seen_ids:
            seen_ids.add(cid)
            served_cards.append(dict(items_by_card_id[cid]))
    for fut in payload.get("futures") or []:
        if len(served_cards) >= limit:
            break
        cid = f"market:{fut.get('id')}"
        if cid in items_by_card_id and cid not in seen_ids:
            seen_ids.add(cid)
            served_cards.append(dict(items_by_card_id[cid]))
    for fam in payload.get("futures_families") or []:
        if len(served_cards) >= limit:
            break
        headline = fam.get("headline")
        if isinstance(headline, Mapping):
            cid = f"market:{headline.get('id')}"
            if cid in items_by_card_id and cid not in seen_ids:
                seen_ids.add(cid)
                served_cards.append(dict(items_by_card_id[cid]))

    first_card_id = (
        f"{served_cards[0]['kind']}:{served_cards[0]['id']}" if served_cards else None
    )
    return served_cards[:limit], first_card_id


def wide_lookup_candidates(
    query: str,
    catalog_items: Sequence[Mapping[str, Any]],
    *,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Wide catalog lookup (partial token overlap + prefix hits) for the 6-card mix."""
    q_norm = normalize_search_key(query)
    q_tokens = set(_tokenize(q_norm))
    if not q_tokens:
        return []

    wide_scored: list[tuple[float, Mapping[str, Any]]] = []
    for item in catalog_items:
        title = str(item.get("title") or "")
        title_l = title.lower()
        outcomes_l = " ".join(str(o) for o in (item.get("outcomes") or [])).lower()
        subtitle_l = str(item.get("subtitle") or "").lower()
        all_tokens = set(_tokenize(f"{title_l} {outcomes_l} {subtitle_l}"))

        overlap = len(q_tokens & all_tokens)
        prefix_hits = sum(
            1 for qt in q_tokens if len(qt) >= 3 and any(at.startswith(qt) for at in all_tokens)
        )
        wide_score = overlap * 2.0 + prefix_hits * 1.2
        if q_norm in f"{title_l} {outcomes_l} {subtitle_l}":
            wide_score += 3.0
        if wide_score > 0:
            wide_scored.append((wide_score + min(float(item.get("volume") or 0.0), 1e7) * 1e-8, item))

    wide_scored.sort(key=lambda pair: -pair[0])
    return [dict(item) for _score, item in wide_scored[:limit]]


def mix_served_and_wide_cards(
    query: str,
    served_cards: Sequence[Mapping[str, Any]],
    wide_cards: Sequence[Mapping[str, Any]],
    *,
    limit: int = 6,
) -> list[dict[str, Any]]:
    """Mix first-5 served cards + first-5 wide-lookup cards into up to 6 unlabelled cards."""
    q_norm = normalize_search_key(query)
    pool_by_key: dict[tuple[str, str], Mapping[str, Any]] = {}
    for item in list(served_cards)[:5]:
        pool_by_key[(str(item["kind"]), str(item["id"]))] = item
    for item in list(wide_cards)[:5]:
        pool_by_key[(str(item["kind"]), str(item["id"]))] = item

    mixed = sorted(
        pool_by_key.values(),
        key=lambda item: _order_digest(
            f"{item['kind']}:{item['id']}",
            salt=f"{SEARCH_EVAL_SEED}:cards:{q_norm}",
        ),
    )[:limit]

    return [
        {
            "card_id": f"{item['kind']}:{item['id']}",
            "kind": item["kind"],
            "id": item["id"],
            "title": item["title"],
            "subtitle": item.get("subtitle") or "",
            "category": item.get("category") or "",
            "outcomes": list(item.get("outcomes") or [])[:4],
        }
        for item in mixed
    ]


def score_search_eval_grades(
    items: Sequence[Mapping[str, Any]],
    grades: Sequence[Mapping[str, Any]],
    *,
    first_card_by_item: Mapping[str, str | None] | None = None,
    include_held_back: bool = True,
) -> dict[str, Any]:
    """Call 363 Rules 8 & 10: derive right_first/wrong_first/nothing_shown at score time."""
    grade_by_key = {str(g.get("item_key")): g for g in grades}
    per_group: dict[str, dict[str, int]] = {}
    weighted = {"right_first": 0, "wrong_first": 0, "nothing_shown": 0, "unclear": 0, "total_weight": 0}

    for item in items:
        if not include_held_back and item.get("holdout"):
            continue
        item_key = str(item.get("item_key") or item.get("draw_index") or "")
        g = grade_by_key.get(item_key)
        if not g:
            continue
        group_name = str(item.get("group") or "unknown")
        bucket = per_group.setdefault(
            group_name,
            {"graded": 0, "right_first": 0, "wrong_first": 0, "nothing_shown": 0, "unclear": 0},
        )
        answer = str(g.get("answer") or "")
        chosen_card_id = g.get("chosen_card_id")
        first_card_id = (
            first_card_by_item.get(item_key)
            if first_card_by_item is not None
            else item.get("served_first_card_id")
        )

        if answer == "unclear":
            verdict = "unclear"
        elif first_card_id is None:
            verdict = "nothing_shown"
        elif answer == "pick" and chosen_card_id and first_card_id == chosen_card_id:
            verdict = "right_first"
        else:
            verdict = "wrong_first"

        weight = max(1, int(item.get("count") or 1))
        bucket["graded"] += 1
        bucket[verdict] += 1
        weighted["total_weight"] += weight
        weighted[verdict] += weight

    return {
        "per_group": per_group,
        "weighted_headline": weighted,
    }
