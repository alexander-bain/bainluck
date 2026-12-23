"""Daily tournament-register drift sentinel (UX-P134, US Open program Day 4).

`/tournaments/us-open` renders a **committed** register: 211 players, 66
matchups and 4 curated props, each pinned to an exact `(source, market_id,
outcome_id)`. That pinning is what makes the page immune to the
`llm_sport_category` contamination — and it is also what makes it go stale
silently. A fuzzy matcher that drifts renders a wrong row; a pinned register
that drifts renders *nothing*, or worse, renders a name against a market that
is no longer that player's. Neither has a symptom the page can show.

So this runs daily, from the day the boards go live, and compares every
registered identity against current source inventory.

**What it does NOT do, deliberately.** The grid sentinel can publish an
auto-versioned register because it writes to a data directory. This one cannot
and must not: the tournament register is a file committed to git, reviewed as
code, and the only correct response to drift during a live tournament is a
human deciding in minutes, not a task rewriting the page's source of truth at
07:45 UTC. So this sentinel **detects and files**. `publish` is computed and
reported, never acted on.

Safety properties, inherited from the grid register sentinel because the
failure modes are identical:

* One poison tournament cannot starve its siblings — each is isolated.
* A malformed candidate set is never read as "no drift found": it raises the
  `CANDIDATES_WRONG_SHAPE` / `POISON_CANDIDATE` findings the core already has,
  which classify `needs_ruling` and go to a human. Note the distinction — the
  register is not invalid, the OBSERVATION is unusable, and the one thing
  neither may do is read as clean (gotcha #53 — an empty answer is a response
  shape, not an absence).
* Identity only. Reads no probabilities and writes no market data (gotcha #21).
* It goes quiet when the tournament is over, never blind (#12429). Every market
  a register pins settles in the last days, so a pinned "live" against a market
  that settled WITH a result is the ordinary end: it closes the old alarm and is
  not repeated. Whatever the core leaves to a human (a market that settled with
  no result above all) keeps the alarm open and names the market; it is said
  once, not every night.
* Enrolled in `ENFORCED_TASKS` with a real terminal from birth (#1884), because
  a sentinel that reports success having compared nothing is the exact
  false-green class it exists to catch.
"""

from __future__ import annotations

import hashlib
import logging
import time as _time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.utils.tournament_register import (
    TournamentRegister,
    classify,
    diff_against_inventory,
    load_register,
    priced_source_blocks,
    us_open_2026_contract,
    validate_register,
)

logger = logging.getLogger(__name__)

#: The tournaments this sentinel watches. One entry per committed register.
#: A tournament is added here the day its page goes live and removed when the
#: page comes down — an unwatched live register is the whole failure class.
WATCHED: tuple[tuple[str, str], ...] = (("us-open", "2026"),)

# The dedup key, in the ONE form `sentinel_filing.declared_fingerprints` parses:
# `<name>-fingerprint:<hex>` followed by `(dedupe key`. An HTML-comment marker
# is invisible to that parser, so dedup and the GREEN close never matched and
# every red night filed a fresh copy (#8195/#8374/#8570/#8806/#9092).
MARKER_KEY = "tournament-register-sentinel-fingerprint"

#: What a finished tournament's markets do anyway: settle, with a result. Any
#: other finding is still somebody's to decide after the last day.
ORDINARY_END_FINDINGS = frozenset({"UNAMBIGUOUS_SETTLEMENT_DRIFT"})

#: The most markets one alarm names; the rest are counted.
NAMED_ROWS_CAP = 40

#: Inner deadline, comfortably under the task's soft limit so the run always
#: reaches its own terminal rather than being SIGKILLed untracked (#966).
DEADLINE_SECONDS = 180.0


def _now() -> datetime:
    return datetime.now(timezone.utc)


def is_over(tournament: str, now: datetime) -> bool:
    """Whether the calendar says this tournament finished, tail days included.

    The same clock that stops a finished hub's price and match upkeep
    (`UPKEEP_TAIL_DAYS`), but only its far end: `in_season` is also False BEFORE
    the window opens, and a register goes live before the first ball. Fails
    towards watching: no calendar row, or unusable dates, is never "over".
    """
    from app.tasks.tournament_price_refresh import RESULT_CALENDAR_SLUGS
    from app.utils.majors_calendar import (
        UPKEEP_TAIL_DAYS,
        calendar_window_state,
        load_calendar,
    )

    slug = RESULT_CALENDAR_SLUGS.get(tournament)
    entry = next((e for e in load_calendar() if slug and e.get("slug") == slug), None)
    state = calendar_window_state(entry, now, post_settlement_hours=24 * UPKEEP_TAIL_DAYS)
    return state == "past"


def register_age_hours(register: dict[str, Any], now: datetime | None = None) -> float | None:
    """Hours since the register's data was observed, or None if unreadable."""
    raw = register.get("generated_at")
    if not isinstance(raw, str):
        return None
    try:
        generated = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if generated.tzinfo is None:
        generated = generated.replace(tzinfo=timezone.utc)
    return ((now or _now()) - generated).total_seconds() / 3600.0


def drift_fingerprint(tournament: str, season: str) -> str:
    """Stable id for "this tournament's register has drift".

    Keyed on the SUBJECT (tournament + season) and deliberately **not** on the
    finding set. Two reasons, and the second is the load-bearing one:

    1. The same drift seen on three consecutive mornings is one problem, and
       three issues about it is how a sentinel teaches people to ignore it.
    2. The fingerprint has to survive the RED->GREEN transition. A fingerprint
       computed from findings changes the moment the findings clear — which is
       exactly when the close is attempted — so the green pass would look for
       an issue id that never existed and silently close nothing. The alert
       would stay open forever while the sentinel reported it resolved.

    The cost is that two unrelated drift shapes on one tournament share an
    issue. That is the right trade: the body is refreshed to the current
    findings on every red pass, so the issue always describes what is wrong
    now, and one open alert per broken tournament is what a human wants.
    """
    payload = f"{tournament}:{season}"
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


async def build_candidates(session, register: dict[str, Any]) -> list[dict[str, Any]]:
    """Observe current source state for exactly the registered identities.

    Deliberately keyed on the register rather than on a query for "US Open
    markets": the register is the question being asked, and asking the database
    what it thinks the tournament contains is the fuzzy matching this whole
    design refuses. An identity the register pins and the source no longer
    carries comes back absent, which is `REGISTERED_IDENTITY_NOT_OBSERVED` —
    the finding that matters most, and one a discovery query would hide.
    """
    from sqlalchemy import select

    from app.models.models import FuturesMarket, FuturesOutcome

    # Players AND reach cells (UX-P139). `priced_source_blocks` is the same
    # walk `diff_against_inventory` and `check_freshness` use, imported rather
    # than repeated: an observer that looks at fewer identities than the
    # comparator checks reports `REGISTERED_IDENTITY_NOT_OBSERVED` for every
    # one it missed — a sentinel crying wolf about its own blind spot. The
    # register pins 336 reach identities and they are the entire bracket grid,
    # so they are exactly the ones that must not be unwatched.
    wanted: set[int] = {
        block["outcome_id"]
        for block in priced_source_blocks(register)
        if block.get("outcome_id") is not None
    }

    if not wanted:
        return []

    rows = (
        await session.execute(
            select(
                FuturesOutcome.id,
                FuturesOutcome.name,
                FuturesOutcome.market_id,
                FuturesOutcome.is_winner,
                FuturesMarket.source,
                FuturesMarket.status,
            )
            .join(FuturesMarket, FuturesMarket.id == FuturesOutcome.market_id)
            .where(FuturesOutcome.id.in_(wanted))
        )
    ).all()

    season = register.get("season")
    candidates: list[dict[str, Any]] = []
    for outcome_id, name, market_id, is_winner, source, status in rows:
        # `status` here is the MARKET's. A settled market with an unresolved
        # winner is `SETTLEMENT_WITHOUT_RESULT` in the core, which is exactly
        # right: gotcha #33 means a Kalshi market can read `open` long after it
        # settled, so "settled" is a claim we only make when there is a result
        # to point at.
        settled = status in ("settled", "closed", "resolved")
        candidates.append({
            "source": source,
            "market_id": market_id,
            "outcome_id": outcome_id,
            "outcome_name": name,
            "status": "settled" if settled else "live",
            # The register's own two words (`TERMINAL_RESULTS`). This said "lost",
            # which the core does not know, so every graded loser read as
            # settled WITHOUT a result and #12429 stayed red from the last day on.
            "terminal_result": (
                ("won" if is_winner else "eliminated") if settled and is_winner is not None else None
            ),
            "season": season,
        })
    return candidates


def rows_without_result(register: dict[str, Any], candidates: list[dict[str, Any]]) -> list[str]:
    """The registered markets behind `SETTLEMENT_WITHOUT_RESULT`, one line each.

    The comparison answers with kinds of finding only, and a person cannot settle
    a kind. It is asked again one market at a time here, so the markets named are
    exactly the ones it objects to and there is no second copy of its rule.
    """
    observed: dict[tuple, list[dict[str, Any]]] = {}
    for row in candidates:
        observed.setdefault((row.get("source"), row.get("market_id"), row.get("outcome_id")), []).append(row)

    named: list[str] = []
    for owner in [*(register.get("players") or []), *(register.get("reaches") or [])]:
        for block in priced_source_blocks({"players": [owner]}):
            rows = observed.get((block.get("source"), block.get("market_id"), block.get("outcome_id")), [])
            alone = {"season": register.get("season"), "players": [{"sources": [block]}]}
            if "SETTLEMENT_WITHOUT_RESULT" in diff_against_inventory(alone, rows):
                field = f"{owner.get('draw')}, " + (
                    f"reaches {owner['round']}" if owner.get("round") else "wins the title"
                )
                named.append(
                    f"`{block.get('source')}` {field}: market `{block.get('market_id')}`, "
                    f"outcome `{block.get('outcome_id')}`"
                )
    return named


def drift_title_prefix(tournament: str, season: str) -> str:
    """The title up to the classification, which can change between nights
    (needs_ruling ↔ invalid) while the fingerprint does not. RED dedup falls back
    to it, which is also what folds the pre-#9092 copies (bodies without a
    parseable declaration) onto the oldest one — whose body the refresh then
    re-points at the declaration, so GREEN can close it."""
    return f"Tournament register drift: {tournament} {season} ("


def build_drift_issue_body(result: dict[str, Any]) -> str:
    """The evidence a human needs to answer this in one tap."""
    lines = [
        f"**Tournament register drift — {result['tournament']} {result['season']}**",
        "",
        f"`{MARKER_KEY}:{result.get('fingerprint')}`  (dedupe key — do not remove)",
        "",
        f"- register version: `{result.get('version')}`",
        # The age moves every night; an alarm that is said once must read the same.
        *([] if result.get("over") else [f"- register age: `{result.get('age_hours')}h`"]),
        f"- registered identities compared: `{result.get('registered_count')}`",
        f"- observed in source inventory: `{result.get('candidate_count')}`",
        f"- classification: **{result.get('classification')}**",
        f"- action: `{result.get('action')}`",
        "",
        "**Findings**",
    ]
    for finding in sorted(set(result.get("findings") or [])):
        lines.append(f"- `{finding}`")
    named = result.get("without_result") or []
    if named:
        total = result.get("without_result_count", len(named))
        lines += [
            "",
            f"**Settled with no result: {total} of {result.get('candidate_count')}**",
            *(f"- {row}" for row in named),
        ]
        if total > len(named):
            lines.append(f"- and {total - len(named)} more")
        lines += [
            "",
            (
                "Each one needs a person: record its result, or commit a register version "
                "that marks it settled with one. The outcome number finds its row in "
                f"`backend/data/tournament_registers/{result['tournament']}-{result['season']}.json`."
            ),
        ]
    if result.get("over"):
        lines += [
            "",
            (
                "The tournament is over. Markets that settled with a result need nothing "
                "from anyone. This alarm stays open for the rest and is not repeated "
                "every night; it says so when something changes."
            ),
        ]
    lines += [
        "",
        "This sentinel never republishes the register — it is a committed file, "
        "reviewed as code. The fix is a register regeneration pass reviewed by a "
        "human, not an automated version bump during a live tournament.",
    ]
    return "\n".join(lines)


async def _run_tournament(session, tournament: str, season: str, *, directory: Path | None) -> dict[str, Any]:
    """Audit one tournament's register. Isolated so one poison cannot spread."""
    result: dict[str, Any] = {"tournament": tournament, "season": season, "status": "ok"}

    register = load_register(tournament, season, directory=directory)
    if register is None:
        # Meaningful and safe: no register means the page has no rows. It is
        # reported, never treated as clean.
        return {"tournament": tournament, "season": season, "status": "no_register"}

    contract = us_open_2026_contract()
    base_findings = validate_register(register, contract)
    view = TournamentRegister(register)
    result.update({
        "version": view.version,
        "age_hours": register_age_hours(register),
        "registered_count": len(register.get("players") or []),
        # Reported separately from the player count so a grid-shaped drift is
        # attributable at a glance (UX-P139).
        "reach_cell_count": len(register.get("reaches") or []),
    })

    if base_findings:
        # A committed register that no longer validates is a hard stop: we do
        # not diff from it, because every finding downstream would be noise
        # about a file that is already wrong.
        result.update({
            "status": "invalid_register",
            "findings": base_findings,
            **classify(base_findings),
        })
        result["fingerprint"] = drift_fingerprint(tournament, season)
        return result

    candidates = await build_candidates(session, register)
    findings = diff_against_inventory(register, candidates)
    result["candidate_count"] = len(candidates)
    result["findings"] = findings
    result.update(classify(findings))

    # `publish` is reported and never acted on — see the module docstring.
    if result.get("publish"):
        result["publish"] = False
        result["publish_suppressed"] = "committed_file_human_reviews"

    if "SETTLEMENT_WITHOUT_RESULT" in findings:
        named = rows_without_result(register, candidates)
        result["without_result_count"] = len(named)
        result["without_result"] = named[:NAMED_ROWS_CAP]

    if findings:
        result["fingerprint"] = drift_fingerprint(tournament, season)
    return result


def alarm_already_saying(open_issues, result: dict[str, Any], body: str) -> int | None:
    """The open alarm that already carries exactly this text, or None.

    A finished tournament's finding does not move by itself, so repeating it
    every night tells nobody anything. An unreadable issue list is None: the
    filing helper has its own answer for that."""
    from app.tasks.sentinel_filing import find_matching_issue

    if not open_issues.ok:
        return None
    number = find_matching_issue(
        open_issues.issues, result.get("fingerprint", ""), MARKER_KEY,
        drift_title_prefix(result["tournament"], result["season"]), accepting_comments=True,
    )
    text = next((i.get("body") or "" for i in open_issues.issues if i.get("number") == number), "")
    return number if number is not None and text.split() == body.split() else None


async def _run_tournament_register_sentinel(
    *,
    file_issues: bool = True,
    deadline_seconds: float = DEADLINE_SECONDS,
    directory: Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Run the drift sentinel across every watched tournament."""
    from app.services.database import async_session_maker

    start = _time.monotonic()
    now = now or _now()
    results: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    finished = [(t, s) for t, s in WATCHED if is_over(t, now)]

    async with async_session_maker() as session:
        for tournament, season in WATCHED:
            if _time.monotonic() - start > deadline_seconds:
                errors.append({"tournament": tournament, "error": "deadline_exceeded"})
                continue
            try:
                result = await _run_tournament(session, tournament, season, directory=directory)
                results.append({**result, "over": (tournament, season) in finished})
            except Exception as exc:  # one poison tournament cannot spread
                logger.exception("tournament register sentinel failed for %s", tournament)
                errors.append({"tournament": tournament, "error": str(exc)[:300]})

    needs_ruling = [r for r in results if r.get("action") == "file_p2_needs_triage"]
    invalid = [r for r in results if r.get("classification") == "invalid"]

    filed: list[dict[str, Any]] = []
    if file_issues and results:
        try:
            from app.tasks.sentinel_filing import fetch_open_alert_issues, reconcile_issue

            # ONE read of the open-issue set for the whole run. Re-reading per
            # tournament would let two calls disagree about what is already
            # filed, which is how a "deduped" sentinel files twice. The TYPED
            # read, so a failed or truncated list no-ops instead of reading as
            # "nothing filed" and filing blind.
            open_issues = fetch_open_alert_issues()

            red_results = needs_ruling + invalid
            for result in red_results:
                body = build_drift_issue_body(result)
                said = alarm_already_saying(open_issues, result, body) if result["over"] else None
                if said is not None:
                    filed.append({"action": "left_open_unchanged", "issue": said})
                    continue
                filed.append(reconcile_issue(
                    red=True,
                    marker_key=MARKER_KEY,
                    fingerprint=result.get("fingerprint", ""),
                    title=(
                        f"{drift_title_prefix(result['tournament'], result['season'])}"
                        f"{result.get('classification')})"
                    ),
                    body=body,
                    red_body=body,
                    labels=["needs-triage", "area:data-quality", "priority:p2"],
                    title_prefix=drift_title_prefix(result["tournament"], result["season"]),
                    open_issues=open_issues,
                ))

            # GREEN: a tournament that came back clean resolves its own prior
            # drift issue. Without this the sentinel only ever accumulates —
            # and an alert lane that never closes anything gets muted, which
            # costs more than the alert was ever worth.
            for result in results:
                if result in red_results or result.get("classification") != "clean":
                    continue
                filed.append(reconcile_issue(
                    red=False,
                    marker_key=MARKER_KEY,
                    fingerprint=drift_fingerprint(result["tournament"], result["season"]),
                    green_comment=(
                        f"Tournament register drift cleared: {result['tournament']} "
                        f"{result['season']} v{result.get('version')} compared "
                        f"{result.get('registered_count')} registered identities "
                        f"against {result.get('candidate_count')} observed, no findings."
                    ),
                    open_issues=open_issues,
                ))

            # OVER: every market settled with a result, so nothing is left for
            # anyone. Only then does an alarm from the last days end here.
            for result in results:
                if not result["over"] or not result.get("findings"):
                    continue
                if not set(result["findings"]) <= ORDINARY_END_FINDINGS:
                    continue
                filed.append(reconcile_issue(
                    red=False,
                    marker_key=MARKER_KEY,
                    fingerprint=drift_fingerprint(result["tournament"], result["season"]),
                    green_comment=(
                        f"{result['tournament']} {result['season']} is over and every market "
                        "on its list that settled has a result, so nothing is left for anyone "
                        "to decide. Its committed list is kept as it was."
                    ),
                    open_issues=open_issues,
                ))
        except Exception as exc:
            logger.exception("tournament register sentinel filing failed")
            errors.append({"tournament": "filing", "error": str(exc)[:300]})

    stats: dict[str, Any] = {
        "tournaments": len(results),
        "clean": sum(1 for r in results if r.get("classification") == "clean"),
        "needs_ruling": len(needs_ruling),
        "invalid": len(invalid),
        "no_register": sum(1 for r in results if r.get("status") == "no_register"),
        "finished": [f"{t} {s}" for t, s in finished],
        "errors": errors,
        "filed": filed,
        "results": results,
        "duration_s": round(_time.monotonic() - start, 2),
    }
    stats["terminal"] = _terminal(stats)
    return stats


def _terminal(stats: dict[str, Any]) -> str:
    """The honest terminal (#1884: enrolled from birth, so this is the contract).

    A run that compared NO tournaments is `no_work`, never `complete`. A run
    where every watched tournament errored is `failed`, not a success with a
    long error list — "it returned" is not "it worked" (gotcha #53). Finding
    drift is a `complete` run: the sentinel's job is to notice, and noticing
    successfully is success.
    """
    if stats["tournaments"] == 0 and not stats["errors"]:
        return "no_work"
    if stats["tournaments"] == 0:
        return "failed"
    if stats["errors"]:
        return "partial"
    return "complete"
