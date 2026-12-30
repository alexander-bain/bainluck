"""Nightly uncovered-family container proposer task (Decision 386: A, #12221 Item 10).

Reads uncovered open futures markets, runs interest-ranked ``propose_top_containers``,
persists Kit previews by family fingerprint, and separately indexes verified
event hubs only when licensed and opted in. Existing collections keep their
own publication rules.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import importlib
import json
import logging
import time
from typing import Any, Callable, Iterable, Mapping

from sqlalchemy import or_, select, text
from sqlalchemy.orm import selectinload

from app.models.models import FuturesMarket
from app.utils.container_cache_keys import (
    CONTAINER_LIVE_COLLECTIONS_REDIS_KEY,
    CONTAINER_PREVIEWS_DECK_KEY_PREFIX,
    CONTAINER_PREVIEWS_REDIS_KEY,
    CONTAINER_PREVIEWS_TTL_SECONDS,
)

logger = logging.getLogger(__name__)


def _container_proposer_utils() -> Any:
    return importlib.import_module("app.utils.container_proposer")


def _roundup_containers_module() -> Any:
    return importlib.import_module("app.utils.roundup_containers")


def _event_hubs_module() -> Any:
    # Like the other two builders, load this only when the job runs. The
    # renderer uses routes whose preview endpoint needs the Celery registry.
    return importlib.import_module("app.utils.event_hubs")


def compute_deck_id(pages: list[dict[str, Any]], *, snapshot_captured_at: str) -> str:
    """Deterministic immutable deck identifier over frozen page order and fingerprints."""
    fp_pairs = [
        {
            "slug": str(p.get("slug") or ""),
            "page_fingerprint": str(p.get("page_fingerprint") or p.get("family_fingerprint") or ""),
        }
        for p in pages
    ]
    digest = hashlib.sha256(
        json.dumps(
            {"snapshot_captured_at": snapshot_captured_at, "pages": fp_pairs},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()[:12]
    return f"kit-deck-{digest}"


async def load_covered_market_ids(
    session: Any,
    *,
    failed_reads: list[str] | None = None,
) -> set[int]:
    """Load market IDs already covered by persisted containers, Midterms, and round-ups."""
    from app.tasks.grouping_sentinel import _GRAPH_SQL, collection_ids, definition_coverage

    _roundup_containers_module().ensure_optional_roundup_candidates()
    covered: set[int] = set(collection_ids())
    try:
        rows = (await session.execute(text(_GRAPH_SQL))).all()
        for r in rows:
            val = r[0] if not hasattr(r, "child_id") else r.child_id
            if val is not None:
                covered.add(int(val))
    except Exception:
        logger.warning("[container-proposer] graph SQL coverage read failed; continuing with collection/definition IDs", exc_info=True)
        if failed_reads is not None and "graph_sql" not in failed_reads:
            failed_reads.append("graph_sql")
        if hasattr(session, "rollback"):
            try:
                await session.rollback()
            except Exception as rollback_exc:
                logger.debug("[container-proposer] rollback after graph SQL read failed: %s", rollback_exc)
    try:
        def_ids, _stats = await definition_coverage(session)
        covered |= def_ids
    except Exception:
        logger.warning("[container-proposer] definition_coverage read failed; continuing with DB/Midterms IDs", exc_info=True)
        if failed_reads is not None and "definition_coverage" not in failed_reads:
            failed_reads.append("definition_coverage")
        if hasattr(session, "rollback"):
            try:
                await session.rollback()
            except Exception as rollback_exc:
                logger.debug("[container-proposer] rollback after definition_coverage failed: %s", rollback_exc)
    return covered


async def load_covered_public_set_names(
    session: Any,
    *,
    failed_reads: list[str] | None = None,
) -> set[str]:
    """Load slug and name strings of published containers and active public round-ups."""
    rc = _roundup_containers_module()
    rc.ensure_optional_roundup_candidates()
    names: set[str] = set()
    for prod in list(rc.ROUNDUP_PRODUCERS.values()):
        if prod.enabled is not None and not prod.enabled():
            continue
        if getattr(prod, "stage", "public") != "public":
            continue
        if getattr(prod, "slug", None):
            names.add(str(prod.slug))
        if getattr(prod, "name", None):
            names.add(str(prod.name))
    try:
        rows = (await session.execute(text("SELECT slug, name FROM containers"))).all()
        for r in rows:
            slug_val = r[0] if not hasattr(r, "slug") else r.slug
            name_val = r[1] if not hasattr(r, "name") else r.name
            if slug_val:
                names.add(str(slug_val))
            if name_val:
                names.add(str(name_val))
    except Exception:
        logger.warning("[container-proposer] container name lookup failed; continuing with ID coverage only", exc_info=True)
        if failed_reads is not None and "container_names" not in failed_reads:
            failed_reads.append("container_names")
        if hasattr(session, "rollback"):
            try:
                await session.rollback()
            except Exception as rollback_exc:
                logger.debug("[container-proposer] rollback after container name lookup failed: %s", rollback_exc)
    return names


_MAX_STORED_AUDIT_ROWS = 25


def _compact_audit_entry(item: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "rank": item.get("rank"),
        "label": item.get("label"),
        "kicker": item.get("kicker"),
        "family_size": item.get("family_size"),
        "interest_score": item.get("interest_score"),
        "accepted": bool(item.get("accepted")),
        "selected_for_preview": bool(item.get("selected_for_preview")),
        "refusal_reason": item.get("refusal_reason"),
    }
    for extra in ("covered_member_count", "total_member_count", "slug", "headline"):
        if item.get(extra) is not None:
            out[extra] = item.get(extra)
    return out


async def load_answered_machinery_proposal_keys(
    session: Any,
    *,
    failed_reads: list[str] | None = None,
) -> set[str]:
    """Load grouping slugs/ids already answered (keep or kill) in ``ranking_judgments``."""
    from app.models.models import RankingJudgment
    from app.utils.machinery_proposal_feedback import (
        MACHINERY_PROPOSAL_PREFIX,
        MACHINERY_PROPOSAL_SURFACE,
        VALID_PROPOSAL_LABELS,
        _is_non_db_or_mock_session,
    )

    if _is_non_db_or_mock_session(session):
        return set()
    try:
        stmt = select(RankingJudgment.market_name).where(
            RankingJudgment.surface == MACHINERY_PROPOSAL_SURFACE,
            RankingJudgment.label.in_(VALID_PROPOSAL_LABELS),
        )
        rows = (await session.execute(stmt)).all()
    except Exception:
        logger.warning(
            "[container-proposer] answered machinery_proposal read failed; continuing without DB exclusion",
            exc_info=True,
        )
        if failed_reads is not None and "answered_proposals" not in failed_reads:
            failed_reads.append("answered_proposals")
        if hasattr(session, "rollback"):
            try:
                await session.rollback()
            except Exception as rollback_exc:
                logger.debug("[container-proposer] rollback after answered_proposals read failed: %s", rollback_exc)
        return set()

    out: set[str] = set()
    for row in rows:
        raw_name = row[0] if isinstance(row, (tuple, list)) else getattr(row, "market_name", row)
        gid = str(raw_name or "").strip().lower()
        if not gid:
            continue
        out.add(gid)
        if gid.startswith(MACHINERY_PROPOSAL_PREFIX):
            out.add(gid[len(MACHINERY_PROPOSAL_PREFIX):])
    return out


async def load_kept_machinery_proposal_keys(
    session: Any,
    *,
    failed_reads: list[str] | None = None,
) -> set[str]:
    """Load grouping slugs/ids whose latest verdict in ``ranking_judgments`` is ``keep``."""
    from app.models.models import RankingJudgment
    from app.utils.machinery_proposal_feedback import (
        MACHINERY_PROPOSAL_PREFIX,
        MACHINERY_PROPOSAL_SURFACE,
        VALID_PROPOSAL_LABELS,
        _is_non_db_or_mock_session,
    )

    if _is_non_db_or_mock_session(session):
        return set()
    try:
        stmt = (
            select(RankingJudgment.market_name, RankingJudgment.label)
            .where(
                RankingJudgment.surface == MACHINERY_PROPOSAL_SURFACE,
                RankingJudgment.label.in_(VALID_PROPOSAL_LABELS),
            )
            .order_by(RankingJudgment.created_at.asc(), RankingJudgment.id.asc())
        )
        rows = (await session.execute(stmt)).all()
    except Exception:
        logger.warning(
            "[container-proposer] kept machinery_proposal read failed; continuing with empty kept set",
            exc_info=True,
        )
        if failed_reads is not None and "kept_proposals" not in failed_reads:
            failed_reads.append("kept_proposals")
        if hasattr(session, "rollback"):
            try:
                await session.rollback()
            except Exception as rollback_exc:
                logger.debug("[container-proposer] rollback after kept_proposals read failed: %s", rollback_exc)
        return set()

    latest_by_name: dict[str, str] = {}
    for row in rows:
        if isinstance(row, (tuple, list)):
            raw_name = row[0] if len(row) > 0 else ""
            raw_label = row[1] if len(row) > 1 else ""
        else:
            raw_name = getattr(row, "market_name", row)
            raw_label = getattr(row, "label", "")
        gid = str(raw_name or "").strip().lower()
        lbl = str(raw_label or "").strip().lower()
        if gid and lbl in VALID_PROPOSAL_LABELS:
            latest_by_name[gid] = lbl

    out: set[str] = set()
    for gid, lbl in latest_by_name.items():
        if lbl != "keep":
            continue
        out.add(gid)
        if gid.startswith(MACHINERY_PROPOSAL_PREFIX):
            out.add(gid[len(MACHINERY_PROPOSAL_PREFIX):])
    return out


def _is_excluded_preview_page(page: Mapping[str, Any], excluded_set: set[str]) -> bool:
    if not excluded_set:
        return False
    slug = str(page.get("slug") or "").strip().lower()
    fp = str(page.get("family_fingerprint") or "").strip().lower()
    if slug and (slug in excluded_set or f"roundup:machinery-{slug}" in excluded_set):
        return True
    if fp and fp in excluded_set:
        return True
    return False


def merge_preview_store(
    existing: Mapping[str, Any] | None,
    new_pages: list[dict[str, Any]],
    *,
    now: datetime,
    covered_ids_count: int = 0,
    coverage_failed_reads: Iterable[str] = (),
    timings_ms: Mapping[str, float] | None = None,
    ranked_audit: Iterable[Mapping[str, Any]] = (),
    excluded_keys: Iterable[str] = (),
) -> dict[str, Any]:
    """Accumulate unseen preview pages across runs while dropping any already-answered proposals."""
    excluded_set = {str(k).strip().lower() for k in excluded_keys if str(k).strip()}
    prev_pages: list[dict[str, Any]] = []
    prev_fps: set[str] = set()
    if isinstance(existing, Mapping):
        for page in existing.get("pages") or ():
            if not isinstance(page, Mapping):
                continue
            fp = str(page.get("family_fingerprint") or page.get("slug") or "")
            if fp:
                prev_fps.add(fp)
                prev_pages.append({**dict(page), "state": "preview"})

    by_fp: dict[str, dict[str, Any]] = {}
    added = 0
    updated = 0
    for page in new_pages:
        clean_page = {**dict(page), "state": "preview"}
        if _is_excluded_preview_page(clean_page, excluded_set):
            continue
        fp = str(clean_page.get("family_fingerprint") or clean_page.get("slug") or "")
        if not fp or fp in by_fp:
            continue
        if fp in prev_fps:
            updated += 1
        else:
            added += 1
        by_fp[fp] = clean_page

    for prev_page in prev_pages:
        # A generated edition belongs only to the snapshot that proved it.
        # Prior immutable preview decks are left intact.
        if prev_page.get("kind") == "event_hub":
            continue
        if _is_excluded_preview_page(prev_page, excluded_set):
            continue
        fp = str(prev_page.get("family_fingerprint") or prev_page.get("slug") or "")
        if not fp or fp in by_fp:
            continue
        by_fp[fp] = prev_page

    ordered_pages = list(by_fp.values())
    updated_at_iso = now.isoformat()
    deck_id = compute_deck_id(ordered_pages, snapshot_captured_at=updated_at_iso)
    failed_list = list(dict.fromkeys(str(r) for r in coverage_failed_reads if r))
    compact_audit = [
        _compact_audit_entry(item)
        for item in list(ranked_audit)[:_MAX_STORED_AUDIT_ROWS]
        if isinstance(item, Mapping)
    ]
    return {
        "kit_page_version": 1,
        "status": "ready" if ordered_pages else "not_built_yet",
        "deck_id": deck_id,
        "updated_at": updated_at_iso,
        "covered_ids_count": int(covered_ids_count),
        "coverage_partial": bool(failed_list),
        "coverage_failed_reads": failed_list,
        "timings_ms": dict(timings_ms) if timings_ms is not None else None,
        "count": len(ordered_pages),
        "added_last_run": added,
        "updated_last_run": updated,
        "pages": ordered_pages,
        "ranked_audit": compact_audit,
    }


_QUESTION_KIND_SQL_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "release_delays",
        (r"\m(?:delay(?:ed|s)?|postpon(?:ed|e|es|ement)|pushed\s+back)\M",),
    ),
    (
        "casting",
        (r"\m(?:cast\s+(?:as|in|for|to\s+play)|best\s+casting|casting|james\s+bond)\M",),
    ),
    (
        "stat_leaders",
        (
            r"\m(?:(?:stat|points?|yards?|goals?|assists?|rebounds?|touchdowns?|home\s+runs?|"
            r"scoring|rushing|passing|receiving)\s+leader|top\s+(?:goal)?scorer|golden\s+boot|"
            r"most\s+(?:points|goals|assists|rebounds|yards|touchdowns|home\s+runs|strikeouts|"
            r"sacks|steals|blocks))\M",
        ),
    ),
    (
        "league_champions",
        (
            r"\m(?:win|winner|winners|champion|champions)\M",
            r"\m(?:super\s+bowl|world\s+series|stanley\s+cup|champions\s+league|premier\s+league|"
            r"world\s+cup|college\s+football\s+playoff|national\s+championship|la\s+liga|"
            r"serie\s+a|bundesliga|nba|nfl|mlb|nhl|mls|wnba|epl|ncaa|uefa)\M",
        ),
    ),
    (
        "ai_open_math",
        (
            r"\m(?:millennium(?:\s+(?:prize|solutions?))?|riemann|navier[\s-]+stokes|"
            r"yang[\s-]+mills|hodge\s+conjecture|birch\s+and\s+swinnerton[\s-]+dyer|"
            r"collatz|goldbach|twin\s+prime|erd[oő]s|open\s+math(?:ematical)?|"
            r"math(?:ematical)?\s+conjecture|p\s*(?:vs\.?|versus)\s*np)\M",
        ),
    ),
    (
        "engagements",
        (r"\m(?:engaged|engagement|propose(?:\s+marriage)?\s+to)\M",),
    ),
    (
        "award_winners",
        (
            r"\m(?:oscars?|academy\s+awards?|grammys?|emmys?|golden\s+globes?|tony\s+awards?|"
            r"tonys?|baftas?|best\s+(?:motion\s+picture|television\s+series|picture|actor|"
            r"actress|director|supporting\s+actor|supporting\s+actress|animated\s+feature|"
            r"original\s+screenplay|adapted\s+screenplay|original\s+score|original\s+song|"
            r"musical|play|new\s+artist|comedy|drama|limited\s+series|revival)|"
            r"outstanding\s+[a-z0-9]|album\s+of\s+the\s+year|song\s+of\s+the\s+year|"
            r"record\s+of\s+the\s+year)\M",
        ),
    ),
    (
        "ipo_and_launches",
        (r"\m(?:ipo|go\s+public|publicly\s+traded|initial\s+public\s+offering)\M",),
    ),
    (
        "album_releases",
        (r"\malbum\M",),
    ),
    (
        "what_russia_will_do",
        (r"\m(?:russia|russian|kremlin|moscow)\M",),
    ),
    (
        "relegation",
        (r"\mrelegat(?:ed|es|e|ing|ion)\M",),
    ),
    (
        "festival_performers",
        (
            r"\m(?:coachella|glastonbury|lollapalooza|bonnaroo|governors\s+ball|rolling\s+loud|"
            r"tomorrowland|primavera(?:\s+sound)?|austin\s+city\s+limits|stagecoach|"
            r"reading\s+(?:and|&)\s+leeds|electric\s+daisy\s+carnival|music\s+festival|"
            r"festival)\M",
        ),
    ),
    (
        "downgrades",
        (r"\mdowngrad(?:ed|e|es|ing)\M",),
    ),
    (
        "defaults_and_bankruptcies",
        (r"\m(?:bankrupt(?:cy|cies)?|chapter\s+(?:7|11|13)|default)\M",),
    ),
    (
        "presidential_run_announcements",
        (r"\m(?:presidential\s+(?:run|campaign|race|bid)|run\s+for\s+president|candidacy\s+for\s+president)\M",),
    ),
    (
        "time_person_of_the_year",
        (r"\mperson\s+of\s+the\s+year\M",),
    ),
    (
        "acquisitions",
        (r"\m(?:acquir(?:e|ed|es|ing)|acquisition|acquihir(?:e|ed|es|ing))\M",),
    ),
    (
        "podium_chances",
        (
            r"\m(?:(?:1st|first|2nd|second|3rd|third)\s+place|"
            r"finish(?:es|ing)?\s+(?:1st|2nd|3rd)|runner[\s-]+up|"
            r"(?:gold|silver|bronze)\s+medal)\M",
        ),
    ),
)


def _session_dialect_name(session: Any) -> str:
    bind = getattr(session, "bind", None)
    if bind is None and hasattr(session, "get_bind"):
        try:
            bind = session.get_bind()
        except Exception:
            bind = None
    dialect = getattr(bind, "dialect", None)
    return str(getattr(dialect, "name", "") or "").lower()


def _pg_pattern_to_python_regex(pattern: str) -> str:
    return pattern.replace(r"\m", r"\b").replace(r"\M", r"\b")


def _name_word_regex_clause(column: Any, pg_pattern: str, dialect_name: str) -> Any:
    if dialect_name == "sqlite":
        return column.op("REGEXP")(rf"(?i){_pg_pattern_to_python_regex(pg_pattern)}")
    return column.op("~*")(pg_pattern)


_SNAPSHOT_LIMIT = 2500


async def load_open_markets_snapshot(
    session: Any,
    *,
    limit: int = _SNAPSHOT_LIMIT,
) -> list[dict[str, Any]]:
    """Bounded read of top-volume open FuturesMarket rows plus per-kind candidates."""
    stmt = (
        select(FuturesMarket)
        .options(selectinload(FuturesMarket.outcomes))
        .where(
            FuturesMarket.status == "open",
            FuturesMarket.settled_at.is_(None),
        )
        .order_by(FuturesMarket.volume_24h.desc().nullslast(), FuturesMarket.id.desc())
        .limit(limit)
    )
    rows = list((await session.execute(stmt)).scalars().all())
    seen_ids: set[int] = set()
    for r in rows:
        rid = getattr(r, "id", None)
        if rid is not None:
            seen_ids.add(int(rid))

    dialect_name = _session_dialect_name(session)
    per_kind_limit = max(1, min(int(limit), 2500))
    for _kind, patterns in _QUESTION_KIND_SQL_PATTERNS:
        where_clauses: list[Any] = [
            FuturesMarket.status == "open",
            FuturesMarket.settled_at.is_(None),
            FuturesMarket.event_id.is_(None),
            or_(FuturesMarket.category.is_(None), FuturesMarket.category != "game_prop"),
            *(
                _name_word_regex_clause(FuturesMarket.name, pat, dialect_name)
                for pat in patterns
            ),
        ]
        if seen_ids:
            where_clauses.append(~FuturesMarket.id.in_(sorted(seen_ids)))
        kind_stmt = (
            select(FuturesMarket)
            .options(selectinload(FuturesMarket.outcomes))
            .where(*where_clauses)
            .order_by(FuturesMarket.volume_24h.desc().nullslast(), FuturesMarket.id.desc())
            .limit(per_kind_limit)
        )
        kind_rows = (await session.execute(kind_stmt)).scalars().all()
        for r in kind_rows:
            rid = getattr(r, "id", None)
            if rid is not None:
                rid_int = int(rid)
                if rid_int in seen_ids:
                    continue
                seen_ids.add(rid_int)
            rows.append(r)

    normalize_market_record = _container_proposer_utils().normalize_market_record
    return [normalize_market_record(r) for r in rows]


def _stored_live_count(redis_client: Any) -> int | None:
    """How many live collections the store holds, or None when it cannot say."""
    try:
        kept = json.loads(redis_client.get(CONTAINER_LIVE_COLLECTIONS_REDIS_KEY) or "{}")
        return len(kept.get("collections") or [])
    except Exception:
        logger.warning("[container-proposer] stored live collections unreadable", exc_info=True)
        return None


async def run_nightly_container_proposer(
    *,
    session: Any | None = None,
    markets: list[dict[str, Any]] | None = None,
    covered_ids: frozenset[int] | set[int] | None = None,
    covered_public_set_names: Iterable[str] | None = None,
    dismissed_keys: tuple[str, ...] = (),
    answered_keys: Iterable[str] | None = None,
    kept_keys: Iterable[str] | None = None,
    now: datetime | None = None,
    max_proposals: int = 50,
    audit_top_n: int = 15,
    redis_client: Any | None = None,
    session_factory: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Stage proposals and replace the licensed event index from a complete DB pass."""
    event_hubs = _event_hubs_module()

    # Replays with supplied data may stage previews, never publish or withdraw.
    worker_pass = all(value is None for value in (
        markets, covered_ids, covered_public_set_names, answered_keys, kept_keys,
    ))
    hub_markets = None
    hub_feedback = (frozenset(), {}, True, False)
    hub_failures: list[str] = []
    t_total_start = time.perf_counter()
    ref_now = now if now is not None else datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)

    snapshot_load_ms = 0.0
    coverage_load_ms = 0.0
    coverage_failed_reads: list[str] = []
    answer_failed_reads: list[str] = []
    resolved_covered: set[int] | frozenset[int] = covered_ids if covered_ids is not None else set()
    resolved_set_names: set[str] | tuple[str, ...] = tuple(covered_public_set_names) if covered_public_set_names is not None else ()
    resolved_answered: set[str] = (
        {str(k).strip().lower() for k in answered_keys if str(k).strip()}
        if answered_keys is not None
        else set()
    )
    resolved_kept: set[str] = (
        {str(k).strip().lower() for k in kept_keys if str(k).strip()}
        if kept_keys is not None
        else set()
    )

    async def _load_from_session(db_sess: Any) -> tuple[list[dict[str, Any]] | None, set[int] | frozenset[int], set[str] | tuple[str, ...], set[str], set[str]]:
        nonlocal snapshot_load_ms, coverage_load_ms, hub_markets, hub_feedback
        loaded_markets = markets
        loaded_covered = resolved_covered
        loaded_names: set[str] | tuple[str, ...] = resolved_set_names
        loaded_answered = resolved_answered
        loaded_kept = resolved_kept
        if loaded_markets is None:
            t0 = time.perf_counter()
            loaded_markets = await load_open_markets_snapshot(db_sess)
            snapshot_load_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if covered_ids is None:
            t1 = time.perf_counter()
            loaded_covered = await load_covered_market_ids(db_sess, failed_reads=coverage_failed_reads)
            coverage_load_ms = round((time.perf_counter() - t1) * 1000.0, 2)
        if covered_public_set_names is None:
            loaded_names = await load_covered_public_set_names(db_sess, failed_reads=coverage_failed_reads)
        if answered_keys is None:
            loaded_answered = await load_answered_machinery_proposal_keys(db_sess, failed_reads=answer_failed_reads)
        if kept_keys is None:
            loaded_kept = await load_kept_machinery_proposal_keys(db_sess, failed_reads=answer_failed_reads)
        if markets is None:
            # Only the topic-neutral volume scan, never per-kind supplements.
            hub_markets = [dict(m) for m in loaded_markets[:_SNAPSHOT_LIMIT]]
            try:
                await event_hubs.enrich_event_relations(db_sess, hub_markets)
                hub_feedback = await event_hubs._query_killed_machinery_state(db_sess)
                if not all(hub_feedback[2:]):
                    hub_failures.append("event_feedback")
            except Exception:
                logger.warning("Event hub identity read failed", exc_info=True)
                hub_failures.append("event_identity")
                hub_markets = []
        return loaded_markets, loaded_covered, loaded_names, loaded_answered, loaded_kept

    if markets is None or covered_ids is None or answered_keys is None or kept_keys is None:
        if session is not None:
            markets, resolved_covered, resolved_set_names, resolved_answered, resolved_kept = await _load_from_session(session)
        elif session_factory is not None:
            async with session_factory() as db_sess:
                markets, resolved_covered, resolved_set_names, resolved_answered, resolved_kept = await _load_from_session(db_sess)
        elif markets is None:
            from app.tasks.base import get_task_session
            async with get_task_session() as db_sess:
                markets, resolved_covered, resolved_set_names, resolved_answered, resolved_kept = await _load_from_session(db_sess)

    proposer_utils = _container_proposer_utils()
    propose_top_containers = proposer_utils.propose_top_containers
    build_live_kept_collections = proposer_utils.build_live_kept_collections
    t_propose_start = time.perf_counter()
    result = propose_top_containers(
        markets or (),
        covered_ids=resolved_covered,
        covered_public_set_names=resolved_set_names,
        now=ref_now,
        max_proposals=max_proposals,
        audit_top_n=audit_top_n,
        dismissed_keys=dismissed_keys,
        excluded_slugs=resolved_answered,
    )
    propose_ms = round((time.perf_counter() - t_propose_start) * 1000.0, 2)
    unlinked_twins = list(result.get("unlinked_twins") or [])
    for tw in unlinked_twins:
        logger.info(
            "container_proposer.unlinked_twin family=%s kind=%s lead=%s:%s dropped=%s:%s key=%s",
            tw.get("family_key"),
            tw.get("kind"),
            tw.get("lead_source"),
            tw.get("lead_market_id"),
            tw.get("dropped_source"),
            tw.get("dropped_market_id"),
            tw.get("dedupe_key"),
        )
    total_ms = round((time.perf_counter() - t_total_start) * 1000.0, 2)
    timings_ms = {
        "snapshot_load_ms": snapshot_load_ms,
        "coverage_load_ms": coverage_load_ms,
        "propose_ms": propose_ms,
        "total_ms": total_ms,
    }

    failed_list = list(dict.fromkeys(coverage_failed_reads))
    coverage_partial = bool(failed_list)

    live_payload = build_live_kept_collections(
        markets or (),
        kept_keys=resolved_kept,
        now=ref_now,
    )

    already_shown = set(resolved_covered)
    for collection in live_payload["collections"]:
        already_shown.update(collection.get("covered_market_ids", ()))
    try:
        hubs = event_hubs.propose_event_hubs(
            hub_markets if hub_markets is not None else (markets or ()),
            now=ref_now, covered=already_shown, feedback=hub_feedback,
            excluded=(*resolved_set_names, *dismissed_keys, *resolved_answered),
        )[:max(0, max_proposals)]
    except Exception:
        logger.warning("Event hub verification failed", exc_info=True)
        hub_failures.append("event_verification")
        hubs = []
    if hubs:
        result["pages"] = sorted(
            [*hubs, *result["pages"]],
            key=lambda p: -float(p.get("interest_score") or 0),
        )[:max_proposals]
        result["count"] = len(result["pages"])
        hubs = [p for p in result["pages"] if p.get("kind") == "event_hub"]
    timings_ms["total_ms"] = total_ms = round((time.perf_counter() - t_total_start) * 1000, 2)

    hubs_published = 0
    stored_payload: dict[str, Any] | None = None
    live_refresh, live_stored = "no_store", None
    if redis_client is not None:
        raw_prev = redis_client.get(CONTAINER_PREVIEWS_REDIS_KEY)
        prev_obj = json.loads(raw_prev) if raw_prev else None
        stored_payload = merge_preview_store(
            prev_obj,
            result["pages"],
            now=ref_now,
            covered_ids_count=len(resolved_covered),
            coverage_failed_reads=failed_list,
            timings_ms=timings_ms,
            ranked_audit=result.get("ranked_audit") or (),
            excluded_keys=resolved_answered,
        )
        serialized = json.dumps(stored_payload)
        redis_client.set(
            CONTAINER_PREVIEWS_REDIS_KEY,
            serialized,
            ex=CONTAINER_PREVIEWS_TTL_SECONDS,
        )
        deck_id = stored_payload.get("deck_id")
        if deck_id:
            redis_client.set(
                f"{CONTAINER_PREVIEWS_DECK_KEY_PREFIX}{deck_id}",
                serialized,
                ex=CONTAINER_PREVIEWS_TTL_SECONDS,
            )
        kept_read_failed = "kept_proposals" in answer_failed_reads
        snapshot_absent = not markets
        if not kept_read_failed and not snapshot_absent:
            redis_client.set(
                CONTAINER_LIVE_COLLECTIONS_REDIS_KEY,
                json.dumps(live_payload),
                ex=CONTAINER_PREVIEWS_TTL_SECONDS,
            )
            live_refresh, live_stored = "written", live_payload["count"]
        else:
            live_refresh, live_stored = "skipped", _stored_live_count(redis_client)
            logger.warning(
                "[container-proposer] skipped live-collections Redis write (kept_read_failed=%s snapshot_absent=%s)",
                kept_read_failed,
                snapshot_absent,
            )

        if worker_pass:
            hubs_published = event_hubs.write_index(
                redis_client, hubs, now=ref_now,
                complete=bool(markets) and all(hub_feedback[2:])
                and not (coverage_partial or answer_failed_reads or hub_failures),
            )

    logger.info(
        "[container-proposer] uncovered_families=%d proposed=%d audited=%d live_refilled=%d covered_ids=%d coverage_partial=%s failed_reads=%s total_ms=%.2f",
        result["uncovered_family_count"],
        result["count"],
        len(result["ranked_audit"]),
        live_payload["count"],
        len(resolved_covered),
        coverage_partial,
        failed_list,
        total_ms,
    )
    missed_reads = [*failed_list, *dict.fromkeys(answer_failed_reads), *hub_failures]
    return {
        "status": "partial_coverage" if missed_reads else "complete",
        "failed_reads": missed_reads,
        "snapshot_captured_at": result["snapshot_captured_at"],
        "deck_id": stored_payload.get("deck_id") if stored_payload else compute_deck_id(result["pages"], snapshot_captured_at=result["snapshot_captured_at"]),
        "covered_ids_count": len(resolved_covered),
        "coverage_partial": coverage_partial,
        "coverage_failed_reads": failed_list,
        "timings_ms": timings_ms,
        "uncovered_family_count": result["uncovered_family_count"],
        "proposed_count": result["count"],
        "event_hubs_staged": len(hubs),
        "event_hubs_published": hubs_published,
        "pages": result["pages"],
        "ranked_audit": result["ranked_audit"],
        "store": stored_payload,
        "live_collections_count": live_payload["count"],
        # 0 built can mean "nothing is kept" or "I could not look": a skipped refresh leaves
        # the earlier collections in place, and that number is what readers can open.
        "live_collections_refresh": live_refresh,
        "live_collections_stored": live_stored,
        "live_collections": live_payload,
    }


#: The parts of a nightly run that hold whole pages. They live in the preview store; the job
#: record gets the rest, which is counts, so no page or title stands in it (#15445).
_PAGES = ("pages", "ranked_audit", "store", "live_collections")


async def _nightly_counts(max_proposals: int) -> dict[str, Any]:
    from app.tasks.redis_state import get_redis_client

    result = await run_nightly_container_proposer(
        max_proposals=max_proposals,
        redis_client=get_redis_client(),
    )
    return {key: value for key, value in result.items() if key not in _PAGES}


def propose_uncovered_containers(*, max_proposals: int = 50) -> dict[str, Any]:
    """The nightly task: propose, store the pages, and leave the counts in the job record.

    Without the record nobody could read how many collections the machine proposed, how
    many of them readers can open, or whether the job had stopped (#15410, #15445).
    """
    from app.tasks import _tracked_run

    return _tracked_run("propose_uncovered_containers", _nightly_counts(max_proposals))
