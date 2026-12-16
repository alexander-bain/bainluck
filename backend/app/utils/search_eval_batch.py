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
        search_text: str = "",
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
            "search_text": search_text.strip(),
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
                league = _sport_display_name(
                    str(row.get("sport_key") or row.get("sport") or ""),
                    str(row.get("sport_name") or row.get("league") or ""),
                )
                status_label = _format_game_status(row.get("status"))
                pt_time = _format_pt_time(row.get("commence_time"))
                sub_parts = [p for p in (pt_time, status_label, league) if p]
                _add_record(
                    "event",
                    eid,
                    title,
                    subtitle=" · ".join(sub_parts),
                    category=league or "Sports",
                    outcomes=[],
                    volume=float(row.get("volume") or 0.0),
                    search_text=f"{away} {home} {league}",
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
                state_label = _format_market_status(row.get("status"))
                group_title = str(row.get("group_title") or "").strip()
                sub_parts = [p for p in (group_title, state_label) if p]
                _add_record(
                    "market",
                    mid,
                    title,
                    subtitle=" · ".join(sub_parts),
                    category=str(row.get("category") or row.get("llm_sport_category") or "").strip(),
                    outcomes=outcome_names,
                    volume=float(row.get("volume") or 0.0),
                    search_text=f"{group_title} {' '.join(outcome_names)}",
                )

    return list(items_by_key.values()), skipped_files


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall((text or "").lower())


DEFAULT_SEARCH_BASE_URL = "https://api.bainluck.com"
DEFAULT_SEARCH_MIN_INTERVAL_SECONDS = 6.0  # <= 10 requests/minute (Call 367 Rule 7)


def is_incomplete_served_response(
    payload: Mapping[str, Any],
    headers: Mapping[str, str] | None = None,
) -> bool:
    """Return True if a /api/events/search response was degraded or stale-fallback."""
    if not isinstance(payload, Mapping) or not payload:
        return True
    if payload.get("degraded"):
        return True
    if headers:
        lower_headers = {str(k).lower(): str(v).lower() for k, v in headers.items()}
        if lower_headers.get("x-search-cache") == "stale-fallback":
            return True
    dt = payload.get("debug_timing")
    if isinstance(dt, Mapping):
        for key in (
            "futures_outcome_arm",
            "futures_split_arm",
            "futures_sunk_slot_arm",
            "super_bowl_arm",
        ):
            val = str(dt.get(key) or "").lower()
            if val in ("shed", "degraded", "timeout", "budget_exceeded", "error"):
                return True
    return False


def _sport_display_name(
    raw_key: str,
    fallback: str = "",
    sports_by_key: Mapping[str, str] | None = None,
) -> str:
    """Map a sport_key to its display name: response ``sports`` map -> fallback -> SPORT_LEAGUE_MAP."""
    from app.utils.sport_keys import SPORT_LEAGUE_MAP

    key = (raw_key or "").strip()
    if sports_by_key and key and sports_by_key.get(key):
        return str(sports_by_key[key]).strip()
    if fallback and fallback.strip() and fallback.strip() != key:
        return fallback.strip()
    if key in SPORT_LEAGUE_MAP:
        val = SPORT_LEAGUE_MAP[key]
        raw_league = str(val[1] if len(val) > 1 else val[0]) if isinstance(val, tuple) else str(val)
        clean = raw_league.replace("_", " ").strip()
        return clean.upper() if len(clean) <= 4 else clean.title()
    if "_" in key:
        tail = key.split("_", 1)[1].replace("_", " ").strip()
        return tail.upper() if len(tail) <= 4 else tail.title()
    return fallback.strip() or key


def _format_game_status(raw_status: Any) -> str:
    s = str(raw_status or "scheduled").strip().lower()
    if s in ("completed", "final", "closed"):
        return "final"
    if s in ("live", "in_progress"):
        return "live"
    if s in ("scheduled", ""):
        return "scheduled"
    return s


def _format_market_status(raw_status: Any) -> str:
    s = str(raw_status or "open").strip().lower()
    if s in ("settled", "closed", "resolved", "final"):
        return "settled"
    if s in ("open", ""):
        return "open"
    return s


def _format_pt_time(raw_dt: Any) -> str:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    if not raw_dt:
        return ""
    try:
        dt = (
            raw_dt
            if isinstance(raw_dt, datetime)
            else datetime.fromisoformat(str(raw_dt).replace("Z", "+00:00"))
        )
        if dt.tzinfo is None:
            from datetime import timezone

            dt = dt.replace(tzinfo=timezone.utc)
        pt = dt.astimezone(ZoneInfo("America/Los_Angeles"))
        return pt.strftime("%b %-d, %-I:%M %p PT")
    except (ValueError, TypeError):
        return ""


def _card_from_served_team(
    team: Mapping[str, Any], *, sports_by_key: Mapping[str, str] | None = None
) -> dict[str, Any] | None:
    tid = team.get("id") or team.get("slug") or team.get("team_key")
    name = str(team.get("name") or team.get("display_name") or "").strip()
    if tid is None or not name:
        return None
    league = _sport_display_name(
        str(team.get("sport_key") or team.get("sport") or ""),
        str(team.get("league") or team.get("sport_name") or ""),
        sports_by_key=sports_by_key,
    )
    return {
        "kind": "team",
        "id": str(tid),
        "title": name,
        "subtitle": league,
        "category": league,
        "outcomes": [],
    }


def _card_from_served_collection(col: Mapping[str, Any]) -> dict[str, Any] | None:
    slug = str(col.get("slug") or "").strip()
    title = str(col.get("title") or col.get("name") or "").strip()
    if not slug or not title:
        return None
    parts = []
    if col.get("game_count") is not None:
        g = int(col["game_count"])
        if g > 0:
            parts.append(f"{g} game{'s' if g != 1 else ''}")
    q_raw = col.get("question_count")
    if q_raw is None:
        q_raw = col.get("market_count")
    if q_raw is not None:
        m = int(q_raw)
        if m > 0:
            parts.append(f"{m} market{'s' if m != 1 else ''}")
    subtitle = " · ".join(parts) if parts else str(col.get("subtitle") or col.get("kicker") or "Collection").strip()
    return {
        "kind": "collection",
        "id": slug,
        "title": title,
        "subtitle": subtitle,
        "category": "Collection",
        "outcomes": [],
    }


def _card_from_served_event_concept(ec: Mapping[str, Any]) -> dict[str, Any] | None:
    key = str(ec.get("key") or ec.get("id") or "").strip()
    name = str(ec.get("name") or "").strip()
    if not key or not name:
        return None
    domain = str(ec.get("domain") or "Event").strip()
    return {
        "kind": "event_concept",
        "id": key,
        "title": name,
        "subtitle": domain,
        "category": domain,
        "outcomes": [],
    }


def _card_from_served_event(
    ev: Mapping[str, Any], *, sports_by_key: Mapping[str, str] | None = None
) -> dict[str, Any] | None:
    eid = ev.get("id")
    if eid is None:
        return None
    away = str(ev.get("away_team") or ev.get("away_team_name") or "").strip()
    home = str(ev.get("home_team") or ev.get("home_team_name") or "").strip()
    title = str(ev.get("title") or "").strip()
    if not title and (away or home):
        title = f"{away} @ {home}" if away and home else (home or away)
    if not title:
        return None
    league = _sport_display_name(
        str(ev.get("sport_key") or ev.get("sport") or ""),
        str(ev.get("sport_name") or ev.get("league") or ""),
        sports_by_key=sports_by_key,
    )
    status_label = _format_game_status(ev.get("status"))
    pt_time = _format_pt_time(ev.get("commence_time"))
    sub_parts = [p for p in (pt_time, status_label, league) if p]
    return {
        "kind": "event",
        "id": str(eid),
        "title": title,
        "subtitle": " · ".join(sub_parts),
        "category": league or "Sports",
        "outcomes": [],
    }


def _card_from_served_future(
    fut: Mapping[str, Any], *, label: str = ""
) -> dict[str, Any] | None:
    mid = fut.get("id") or fut.get("market_id")
    title = str(fut.get("title") or fut.get("name") or "").strip()
    if mid is None or not title:
        return None
    raw_outcomes = fut.get("outcomes") or fut.get("top_outcomes") or []
    outcomes: list[str] = []
    for o in raw_outcomes:
        if isinstance(o, Mapping):
            name = str(o.get("name") or o.get("outcome_name") or "").strip()
        else:
            name = str(o).strip()
        if name:
            outcomes.append(name)
    state_label = _format_market_status(fut.get("status"))
    sub_parts = [p for p in (label.strip(), state_label) if p]
    return {
        "kind": "market",
        "id": str(mid),
        "title": title,
        "subtitle": " · ".join(sub_parts),
        "category": str(fut.get("category") or fut.get("llm_sport_category") or "").strip(),
        "outcomes": outcomes[:4],
    }


def ordered_served_cards(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return served cards in the exact section order of ``frontend/app/search/page.tsx``:

    1. Teams (when ``query_names_team`` is True on any team)
    2. Collections
    3. Events (``event_concepts`` tournament/ceremony pages)
    4. Teams (when ``query_names_team`` is False)
    5. Games (``results``)
    6. Answers (``futures_families`` headlines, as ``kind="market"`` with group label)
    7. Markets (flat ``futures``, excluding market IDs already in family headlines/members)
    """
    cards: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    sports_by_key = {
        str(s.get("key") or "").strip(): str(s.get("name") or "").strip()
        for s in (payload.get("sports") or [])
        if isinstance(s, Mapping) and s.get("key") and s.get("name")
    }

    def _append(card: dict[str, Any] | None) -> None:
        if card is None:
            return
        cid = f"{card['kind']}:{card['id']}"
        if cid not in seen_ids:
            seen_ids.add(cid)
            cards.append(card)

    teams = [t for t in (payload.get("teams") or []) if isinstance(t, Mapping)]
    team_query = any(t.get("query_names_team") is True for t in teams)

    # 1. Teams (when search names a team)
    if team_query:
        for t in teams:
            _append(_card_from_served_team(t, sports_by_key=sports_by_key))

    # 2. Collections
    for col in payload.get("collections") or []:
        if isinstance(col, Mapping):
            _append(_card_from_served_collection(col))

    # 3. Events (tournament/concept pages)
    for ec in payload.get("event_concepts") or []:
        if isinstance(ec, Mapping):
            _append(_card_from_served_event_concept(ec))

    # 4. Teams (when search does not name a team)
    if not team_query:
        for t in teams:
            _append(_card_from_served_team(t, sports_by_key=sports_by_key))

    # 5. Games
    for ev in payload.get("results") or []:
        if isinstance(ev, Mapping):
            _append(_card_from_served_event(ev, sports_by_key=sports_by_key))

    # 6. Answers (composed family headlines; same market:<id> identity per Rule 3)
    family_market_ids: set[str] = set()
    for fam in payload.get("futures_families") or []:
        if not isinstance(fam, Mapping):
            continue
        headline = fam.get("headline")
        if isinstance(headline, Mapping):
            hid = headline.get("id") or headline.get("market_id")
            if hid is not None:
                family_market_ids.add(str(hid))
            _append(
                _card_from_served_future(
                    headline,
                    label=str(fam.get("label") or ""),
                )
            )
        for mem in fam.get("members") or []:
            if isinstance(mem, Mapping):
                mid = mem.get("id") or mem.get("market_id")
                if mid is not None:
                    family_market_ids.add(str(mid))

    # 7. Flat futures / markets
    for fut in payload.get("futures") or []:
        if not isinstance(fut, Mapping):
            continue
        fid = fut.get("id") or fut.get("market_id")
        if fid is not None and str(fid) in family_market_ids:
            continue
        _append(_card_from_served_future(fut))

    return cards


def extract_served_cards(
    payload: Mapping[str, Any],
    *,
    limit: int = 5,
) -> tuple[list[dict[str, Any]], str | None]:
    """Extract up to ``limit`` (5) served cards + ``first_card_id`` in display order."""
    ordered = ordered_served_cards(payload)
    first_card_id = (
        f"{ordered[0]['kind']}:{ordered[0]['id']}" if ordered else None
    )
    return ordered[:limit], first_card_id


def fetch_served_search_for_query(
    query: str,
    *,
    base_url: str = DEFAULT_SEARCH_BASE_URL,
    limit: int = 5,
    timeout: float = 25.0,
    opener: Any | None = None,
) -> tuple[list[dict[str, Any]], str | None, bool]:
    """Call production ``GET /api/events/search`` with ``x-bainluck-origin: eval`` and ``debug_timing=true``."""
    import urllib.error
    import urllib.parse
    import urllib.request

    params = urllib.parse.urlencode({"q": query, "debug_timing": "true", "per_page": "25"})
    url = f"{base_url.rstrip('/')}/api/events/search?{params}"
    req = urllib.request.Request(
        url,
        headers={
            "x-bainluck-origin": "eval",
            "Accept": "application/json",
        },
        method="GET",
    )
    open_fn = opener or urllib.request.urlopen
    try:
        with open_fn(req, timeout=timeout) as resp:
            raw_body = resp.read().decode("utf-8")
            headers = dict(getattr(resp, "headers", {}) or {})
        payload = json.loads(raw_body)
    except (OSError, urllib.error.URLError, ValueError, json.JSONDecodeError):
        return [], None, True

    incomplete = is_incomplete_served_response(payload, headers)
    cards, first_id = extract_served_cards(payload, limit=limit)
    return cards, first_id, incomplete


def fetch_served_search_pass(
    items: Sequence[Mapping[str, Any]],
    *,
    base_url: str = DEFAULT_SEARCH_BASE_URL,
    limit: int = 5,
    min_interval_seconds: float = DEFAULT_SEARCH_MIN_INTERVAL_SECONDS,
    sleep_fn: Any | None = None,
    opener: Any | None = None,
) -> dict[str, dict[str, Any]]:
    """Run one <=10 req/min pass over ``items``, retrying degraded answers once later."""
    import time

    sleeper = sleep_fn or time.sleep
    results_by_key: dict[str, dict[str, Any]] = {}
    retry_keys: list[str] = []

    def _pace(idx: int) -> None:
        if idx > 0 and min_interval_seconds > 0:
            sleeper(min_interval_seconds)

    for idx, item in enumerate(items):
        _pace(idx)
        key = str(item.get("item_key") or item.get("draw_index") or "")
        cards, first_id, incomplete = fetch_served_search_for_query(
            str(item.get("query") or ""),
            base_url=base_url,
            limit=limit,
            opener=opener,
        )
        results_by_key[key] = {
            "cards": cards,
            "served_first_card_id": first_id,
            "served_incomplete": incomplete,
        }
        if incomplete:
            retry_keys.append(key)

    item_by_key = {
        str(it.get("item_key") or it.get("draw_index") or ""): it for it in items
    }
    for r_idx, key in enumerate(retry_keys):
        if min_interval_seconds > 0 and (len(items) > 0 or r_idx > 0):
            sleeper(min_interval_seconds)
        it = item_by_key[key]
        cards, first_id, incomplete = fetch_served_search_for_query(
            str(it.get("query") or ""),
            base_url=base_url,
            limit=limit,
            opener=opener,
        )
        results_by_key[key] = {
            "cards": cards,
            "served_first_card_id": first_id,
            "served_incomplete": incomplete,
        }

    return results_by_key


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
        subtitle_l = str(item.get("search_text") or item.get("subtitle") or "").lower()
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
    served_first_card_id: str | None = None,
    limit: int = 6,
) -> list[dict[str, Any]]:
    """Mix first-5 served + first-5 wide-lookup cards into <= 6 unlabelled cards.

    Call 368 Rule 2: when ``served_first_card_id`` is present, it is ALWAYS kept
    among the six, and the other ``limit - 1`` slots are filled from the rest.
    """
    q_norm = normalize_search_key(query)
    pool_by_key: dict[tuple[str, str], Mapping[str, Any]] = {}
    for item in list(served_cards)[:5]:
        pool_by_key[(str(item["kind"]), str(item["id"]))] = item
    for item in list(wide_cards)[:5]:
        pool_by_key.setdefault((str(item["kind"]), str(item["id"])), item)

    reserved: list[Mapping[str, Any]] = []
    rest: list[Mapping[str, Any]] = []
    for (k, i), item in pool_by_key.items():
        if served_first_card_id and f"{k}:{i}" == served_first_card_id:
            reserved.append(item)
        else:
            rest.append(item)

    rest_sorted = sorted(
        rest,
        key=lambda item: _order_digest(
            f"{item['kind']}:{item['id']}",
            salt=f"{SEARCH_EVAL_SEED}:cards:{q_norm}",
        ),
    )
    selected = reserved + rest_sorted[: max(0, limit - len(reserved))]
    mixed = sorted(
        selected,
        key=lambda item: _order_digest(
            f"{item['kind']}:{item['id']}",
            salt=f"{SEARCH_EVAL_SEED}:display:{q_norm}",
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
    include_held_back: bool = False,
) -> dict[str, Any]:
    """Call 368 Rules 6 & 8: derive verdicts at score time; default excludes held-back."""
    grade_by_key = {str(g.get("item_key")): g for g in grades}
    per_group: dict[str, dict[str, int]] = {}
    weighted = {
        "right_first": 0,
        "wrong_first": 0,
        "nothing_shown_something_fit": 0,
        "nothing_shown_nothing_fit": 0,
        "not_judged": 0,
        "unclear": 0,
        "total_weight": 0,
    }

    for item in items:
        if not include_held_back and item.get("holdout"):
            continue
        if first_card_by_item is None and item.get("served_incomplete"):
            continue
        item_key = str(item.get("item_key") or item.get("draw_index") or "")
        g = grade_by_key.get(item_key)
        if not g:
            continue
        group_name = str(item.get("group") or "unknown")
        bucket = per_group.setdefault(
            group_name,
            {
                "graded": 0,
                "right_first": 0,
                "wrong_first": 0,
                "nothing_shown_something_fit": 0,
                "nothing_shown_nothing_fit": 0,
                "not_judged": 0,
                "unclear": 0,
            },
        )
        answer = str(g.get("answer") or "")
        chosen_card_id = g.get("chosen_card_id")
        first_card_id = (
            first_card_by_item.get(item_key)
            if first_card_by_item is not None
            else item.get("served_first_card_id")
        )
        shown_ids = {
            str(c.get("card_id"))
            for c in (item.get("cards") or [])
            if isinstance(c, Mapping) and c.get("card_id") is not None
        }

        if g.get("pre_call388_empty"):
            continue

        if answer == "unclear":
            verdict = "unclear"
        elif first_card_id is None:
            verdict = (
                "nothing_shown_something_fit"
                if answer in ("pick", "something_should_have_come_up")
                else "nothing_shown_nothing_fit"
            )
        elif first_card_id not in shown_ids:
            verdict = "not_judged"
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


def _search_item_card_keys(item: Mapping[str, Any]) -> set[str]:
    keys: set[str] = set()
    for card_entry in item.get("cards") or ():
        if isinstance(card_entry, Mapping):
            cid = str(card_entry.get("card_id") or "").strip()
            if cid:
                keys.add(f"card:{cid}")
    return keys


def _min_shared_gap(
    seq: Sequence[Mapping[str, Any]],
    *,
    initial_last_pos: Mapping[str, int] | None = None,
) -> int | None:
    last_pos: dict[str, int] = dict(initial_last_pos or {})
    min_gap: int | None = None
    for pos, it in enumerate(seq):
        for k in sorted(_search_item_card_keys(it)):
            if k in last_pos:
                gap = pos - last_pos[k]
                if min_gap is None or gap < min_gap:
                    min_gap = gap
            last_pos[k] = pos
    return min_gap


def _first_close_repeat(
    seq: Sequence[Mapping[str, Any]],
    *,
    min_distance: int,
    initial_last_pos: Mapping[str, int] | None = None,
) -> tuple[int | None, int, int] | None:
    """Return ``(prev_pos, cur_pos, gap)`` for the tightest violation (< min_distance), or None."""
    last_pos: dict[str, int] = dict(initial_last_pos or {})
    best: tuple[int, int | None, int] | None = None
    for pos, it in enumerate(seq):
        for k in sorted(_search_item_card_keys(it)):
            if k in last_pos:
                prev = last_pos[k]
                gap = pos - prev
                if gap < min_distance:
                    if best is None or gap < best[0]:
                        best = (gap, prev if prev >= 0 else None, pos)
            last_pos[k] = pos
    if best is None:
        return None
    return (best[1], best[2], best[0])


def _count_close_repeats(
    seq: Sequence[Mapping[str, Any]],
    *,
    min_distance: int,
    initial_last_pos: Mapping[str, int] | None = None,
) -> int:
    last_pos: dict[str, int] = dict(initial_last_pos or {})
    count = 0
    for pos, it in enumerate(seq):
        for k in sorted(_search_item_card_keys(it)):
            if k in last_pos and (pos - last_pos[k]) < min_distance:
                count += 1
            last_pos[k] = pos
    return count


def _repeat_score(
    seq: Sequence[Mapping[str, Any]],
    *,
    min_distance: int,
    initial_last_pos: Mapping[str, int] | None = None,
) -> tuple[int, int, int, int]:
    """Score ordering: fewer adjacent (gap=1) first, then lower under-min penalty, fewer close repeats, larger min gap."""
    last_pos: dict[str, int] = dict(initial_last_pos or {})
    adjacent = 0
    penalty = 0
    close = 0
    min_gap = min_distance
    saw_pair = False
    for pos, it in enumerate(seq):
        for k in sorted(_search_item_card_keys(it)):
            if k in last_pos:
                gap = pos - last_pos[k]
                saw_pair = True
                if gap < min_gap:
                    min_gap = gap
                if gap <= 1:
                    adjacent += 1
                if gap < min_distance:
                    close += 1
                    penalty += min_distance - gap
            last_pos[k] = pos
    return (-adjacent, -penalty, -close, min_gap if saw_pair else min_distance)


def _collect_close_repeats(
    seq: Sequence[Mapping[str, Any]],
    *,
    min_distance: int,
    initial_last_pos: Mapping[str, int] | None = None,
) -> list[tuple[int | None, int]]:
    """Return all `(prev_idx, cur_idx)` pairs closer than `min_distance`, adjacent (`gap <= 1`) first."""
    last_pos: dict[str, int] = dict(initial_last_pos or {})
    adj: list[tuple[int | None, int]] = []
    other: list[tuple[int | None, int]] = []
    for pos, it in enumerate(seq):
        for k in sorted(_search_item_card_keys(it)):
            if k in last_pos:
                gap = pos - last_pos[k]
                prev = last_pos[k] if last_pos[k] >= 0 else None
                if gap <= 1:
                    adj.append((prev, pos))
                elif gap < min_distance:
                    other.append((prev, pos))
            last_pos[k] = pos
    return adj + other


def _repair_close_repeats(
    seq: list[dict[str, Any]],
    *,
    min_distance: int,
    min_index: int,
    initial_last_pos: Mapping[str, int] | None = None,
    max_candidate_orders: int = 4000,
    _tried_counter: list[int] | None = None,
) -> list[dict[str, Any]]:
    """Move an item from any pair closer than `min_distance` (back-to-back pairs first) to widen the gap."""
    cur = list(seq)
    init_pos = dict(initial_last_pos or {})
    keys_by_obj = {id(it): _search_item_card_keys(it) for it in cur}
    tried = 0
    for _ in range(len(cur)):
        violations = _collect_close_repeats(
            cur,
            min_distance=min_distance,
            initial_last_pos=init_pos,
        )
        if not violations:
            break
        cur_score = _repeat_score(cur, min_distance=min_distance, initial_last_pos=init_pos)
        cur_adj = -cur_score[0]
        if cur_adj == 0 and tried >= max_candidate_orders:
            break
        best_candidate: list[dict[str, Any]] | None = None
        best_score: tuple[int, int, int, int] | None = None
        seen_moves: set[int] = set()
        for prev_idx, cur_idx in violations:
            if cur_adj == 0 and tried >= max_candidate_orders:
                break
            move_indices = [
                idx
                for idx in (cur_idx, prev_idx)
                if idx is not None and idx >= min_index and idx not in seen_moves
            ]
            for move_idx in move_indices:
                if cur_adj == 0 and tried >= max_candidate_orders:
                    break
                seen_moves.add(move_idx)
                item = cur[move_idx]
                keys = keys_by_obj.get(id(item)) or _search_item_card_keys(item)
                prev_k = keys_by_obj.get(id(cur[move_idx - 1])) if move_idx > 0 else set()
                next_k = keys_by_obj.get(id(cur[move_idx + 1])) if move_idx + 1 < len(cur) else set()
                adj_removed = (1 if (prev_k and (keys & prev_k)) else 0) + (1 if (next_k and (keys & next_k)) else 0)
                adj_created = 1 if (prev_k and next_k and (prev_k & next_k)) else 0
                if cur_adj > 0 and adj_created > adj_removed:
                    continue
                rest = cur[:move_idx] + cur[move_idx + 1 :]
                for ins in range(min_index, len(rest) + 1):
                    if cur_adj == 0 and tried >= max_candidate_orders:
                        break
                    if ins == move_idx:
                        continue
                    if ins > 0 and ((keys_by_obj.get(id(rest[ins - 1])) or _search_item_card_keys(rest[ins - 1])) & keys):
                        continue
                    if ins < len(rest) and ((keys_by_obj.get(id(rest[ins])) or _search_item_card_keys(rest[ins])) & keys):
                        continue
                    cand = rest[:ins] + [item] + rest[ins:]
                    tried += 1
                    cand_score = _repeat_score(cand, min_distance=min_distance, initial_last_pos=init_pos)
                    if -cand_score[0] > cur_adj:
                        continue
                    if cand_score <= cur_score:
                        continue
                    if best_score is None or cand_score > best_score:
                        best_score = cand_score
                        best_candidate = cand
                        if cur_adj > 0 and -cand_score[0] < cur_adj:
                            break
                if cur_adj > 0 and best_candidate is not None and -best_score[0] < cur_adj:
                    break
            if best_candidate is not None:
                break
        if best_candidate is None:
            break
        cur = best_candidate
    if _tried_counter is not None:
        _tried_counter.append(tried)
    return cur


def space_search_eval_items(
    items: Sequence[Mapping[str, Any]],
    *,
    min_distance: int = 13,
    keep_first_fixed: bool = True,
    previous_keys: Sequence[str] | set[str] = (),
    previous_history: Sequence[Sequence[str] | set[str]] = (),
) -> list[dict[str, Any]]:
    """Space searches sharing a card by `min_distance`, never dropping any search.

    When two searches cannot be `min_distance` apart, places them as far apart
    as the remaining list allows, avoids repeats closer than `min_distance`
    (including at the end of the set or across reopenings), and never worsens
    the incoming smallest gap.
    """
    pool = [dict(it) for it in items]
    initial_last_pos: dict[str, int] = {}
    if previous_history:
        # index 0 = most recently graded (1 step ago -> pos -1), etc.
        for age, keys in enumerate(previous_history, start=1):
            for k in keys:
                ks = str(k)
                if ks and ks not in initial_last_pos:
                    initial_last_pos[ks] = -age
    elif previous_keys:
        for k in previous_keys:
            ks = str(k)
            if ks:
                initial_last_pos[ks] = -1

    if len(pool) <= 1:
        return pool

    ordered: list[dict[str, Any]] = []
    last_pos: dict[str, int] = dict(initial_last_pos)

    if keep_first_fixed:
        first_idx = 0
        first_keys = _search_item_card_keys(pool[0])
        if first_keys and any(0 - last_pos[k] < min_distance for k in first_keys if k in last_pos):
            best_first_gap = max(
                [-1] + [min((0 - last_pos[k] for k in first_keys if k in last_pos), default=min_distance)]
            )
            for i, cand in enumerate(pool):
                ckeys = _search_item_card_keys(cand)
                cgap = min((0 - last_pos[k] for k in ckeys if k in last_pos), default=min_distance)
                if cgap >= min_distance:
                    first_idx = i
                    break
                if cgap > best_first_gap:
                    best_first_gap = cgap
                    first_idx = i
        first = pool.pop(first_idx)
        ordered.append(first)
        for k in _search_item_card_keys(first):
            last_pos[k] = 0

    while pool:
        pos = len(ordered)
        best_idx: int | None = None
        best_gap = -1
        for i, cand in enumerate(pool):
            keys = _search_item_card_keys(cand)
            if not keys:
                best_idx = i
                break
            seen_gaps = [pos - last_pos[k] for k in keys if k in last_pos]
            gap = min(seen_gaps) if seen_gaps else min_distance
            if gap >= min_distance:
                best_idx = i
                break
            if gap > best_gap:
                best_gap = gap
                best_idx = i
        chosen = pool.pop(best_idx if best_idx is not None else 0)
        ordered.append(chosen)
        for k in _search_item_card_keys(chosen):
            last_pos[k] = pos

    if _first_close_repeat(ordered, min_distance=min_distance, initial_last_pos=initial_last_pos) is not None:
        first_violates = any(
            0 - initial_last_pos[k] < min_distance
            for k in _search_item_card_keys(ordered[0])
            if k in initial_last_pos
        )
        min_idx = 1 if (keep_first_fixed and not first_violates) else 0
        ordered = _repair_close_repeats(
            ordered,
            min_distance=min_distance,
            min_index=min_idx,
            initial_last_pos=initial_last_pos,
        )

    before_gap = _min_shared_gap(items, initial_last_pos=initial_last_pos)
    after_gap = _min_shared_gap(ordered, initial_last_pos=initial_last_pos)
    if (
        before_gap is not None
        and after_gap is not None
        and after_gap < before_gap
    ):
        return [dict(it) for it in items]
    return ordered


def decode_search_eval_grade_row(
    row: Any,
    candidate_by_key: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Decode a SearchEval RankingGrade row and flag pre-Call-388 empty-search grades."""
    answer = "unclear"
    chosen_card_id = None
    empty_search_v2 = False
    note = getattr(row, "note", None)
    if note:
        try:
            note_obj = json.loads(note)
            answer = str(note_obj.get("answer") or "unclear")
            chosen_card_id = note_obj.get("chosen_card_id")
            empty_search_v2 = bool(note_obj.get("empty_search_v2"))
        except ValueError:
            answer = "unclear"
    item_key = str(getattr(row, "item_key", ""))
    item_entry = candidate_by_key.get(item_key) or {}
    has_cards = bool(item_entry.get("cards"))
    pre_call388_empty = (
        not has_cards
        and not empty_search_v2
        and answer != "something_should_have_come_up"
    )
    return {
        "item_key": item_key,
        "answer": answer,
        "chosen_card_id": chosen_card_id,
        "pre_call388_empty": pre_call388_empty,
    }
