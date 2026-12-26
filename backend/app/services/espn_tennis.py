"""ESPN tennis results — the score behind a decided match (UX-P139, Alex's item 9).

    "Decided-match scores come from the ESPN API we already use for other
    scores — wire it; 'no data behind it' is not accepted."

UX-P138 built the seam and shipped it empty, and the report said so: nothing in
this codebase held the result of a tennis match, let alone its score.  That was
true of our own tables and it was the wrong place to have looked.  ESPN's
tennis scoreboard — the same ``site.api.espn.com`` host that already feeds
``sync_espn_live_events`` — carries the US Open in full, and it carries more
than we asked for.

MEASURED 2026-08-26, ``/sports/tennis/atp/scoreboard?dates=20260826``:

    event 189-2026 "US Open"
        grouping mens-singles    Men's Singles      239 competitions
        grouping womens-singles  Women's Singles    239
        grouping mens-doubles    Men's Doubles       63
        grouping womens-doubles  Women's Doubles     63
        grouping mixed-doubles   Mixed Doubles       21

Three things fall out of that shape, and each one answers a different item:

1. **The grouping slugs are the register's own ``draw`` vocabulary**, exactly —
   ``mens-singles`` / ``womens-singles``.  No mapping table, no gender
   inference, and nothing that touches ``llm_gender`` (dead) or
   ``llm_sport_category`` (which files every US Open match under table tennis).
2. **Per-set line scores with a winner flag**, plus ``round.displayName``
   ("Qualifying 1st Round"), so a decided match prints `6-3, 7-6` beside the
   name of whoever won it rather than a bare tick.
3. **Doubles and mixed doubles are already in the feed** (item 12).  No market
   exists for them yet on either source — censused 2026-08-26, zero US Open
   doubles markets platform-wide — but the RESULTS do, which is why
   ``DRAW_SLUGS`` lists all five and the parser does not filter.

THE JOIN, and the one rule it follows.  A result is matched to a register
matchup by the **unordered pair of normalized player names within a draw**, and
by nothing else.  Not by date (ESPN's competition date is the scheduled start
and a rain delay moves it), not by round (our register buckets all qualifying
into one ``qualifying`` while ESPN distinguishes three), and never by one name
alone.  Two players meet at most once in a knockout draw, so the pair is a key;
a single name is not, and a single-name join is how a first-round result lands
on a quarter-final card.

Read-only, and pure apart from the fetch: ``parse_results`` takes the decoded
payload so the whole join is testable without a network.
"""

from __future__ import annotations

import logging
import unicodedata
from typing import Any, Iterable, Optional

logger = logging.getLogger(__name__)

ESPN_TENNIS_BASE = "https://site.api.espn.com/apis/site/v2/sports/tennis"

#: Both tours are fetched because the US Open appears under BOTH, carrying the
#: same event id and the same groupings.  Fetching one would be enough today
#: and would be a silent single point of failure the first time ESPN files a
#: women's draw only under `wta`.
TOURS = ("atp", "wta")

#: ESPN grouping slug -> register draw.  Identity for the two singles draws,
#: which is the point; the three doubles draws are carried so item 12's section
#: has real results the day a market for them appears.
DRAW_SLUGS: dict[str, str] = {
    "mens-singles": "mens-singles",
    "womens-singles": "womens-singles",
    "mens-doubles": "mens-doubles",
    "womens-doubles": "womens-doubles",
    "mixed-doubles": "mixed-doubles",
}

#: The two draws whose competitions name individual athletes.  A doubles
#: competition names a PAIR — see :data:`PAIR_COMPETITOR_TYPE` — so a reader
#: that only knows how to read an athlete gets silence from one, never a
#: half-pair.
SINGLES_SLUGS = ("mens-singles", "womens-singles")

#: The three draws whose competitions name PAIRS. The anchor pass reads them
#: beside the singles draws (#12450) and keeps the two apart, row by row: see
#: :func:`app.utils.espn_tennis_anchor.same_kind_competitions`.
DOUBLES_SLUGS = ("mens-doubles", "womens-doubles", "mixed-doubles")

#: ESPN's own word for a competitor that is a doubles pair rather than a person.
#:
#: ═══ #4124: WHY EVERY DOUBLES READ WAS SILENT ═══
#:
#: Every "who is playing" read in this module went to
#: ``competitor["athlete"]["displayName"]``, and a doubles competitor has no
#: ``athlete`` key at all.  Measured against the live board 2026-09-09, all five
#: draws present, 625 competitions::
#:
#:     order_of_play                       625   (147 of them doubles)
#:     ... naming two identified sides     474   ALL singles, 0 doubles
#:     finished results parsed             468   ALL singles
#:     `unpaired`, i.e. dropped            137   ALL doubles
#:
#: So ``/tournaments/us-open`` had no doubles on it in any form — not a card,
#: not a result, not a row — while the hub one surface over carried 12 live
#: doubles matches.  Nothing was filtering them out by name; they simply never
#: acquired one.
#:
#: What a doubles competitor carries instead::
#:
#:     id      "1013-2319"        the two athlete ids, joined
#:     type    "team"
#:     roster  displayName "Marcelo Melo / John Peers"
#:             athletes[]  two records, each with displayName and a flag
#:
#: That is a complete identity — a stable id and the name both venues print —
#: so the pair is read as ONE side, exactly as ESPN models it.  A doubles match
#: is two sides, not four players, which is also what makes it fit the
#: register's pair-shaped matchup and this page's two-sided card without a
#: second card family (standing notice 35).
PAIR_COMPETITOR_TYPE = "team"

#: Namespace for a doubles pair's entity key, beside ``espn:athlete:<id>`` for a
#: singles player.  Both are minted by :func:`competitor_entity_key` and by
#: nothing else, so the linker's write and the slate's read cannot drift.
PAIR_ENTITY_PREFIX = "espn:pair:"
ATHLETE_ENTITY_PREFIX = "espn:athlete:"

#: Only a FINAL competition yields a result.  An in-progress match has line
#: scores too, and printing them as a result would be the settled-means-settled
#: rule broken in the one direction that matters.
FINAL_STATES = ("post",)

#: HOW a match ended, from ESPN's own status name (UX-P147, Alex's item 5).
#:
#: ═══ WHY THIS EXISTS: "no score" ON THE DIMITROV QUALIFYING FINAL ═══
#:
#: Alex, on the UX-P146 artifact: one row in the finished list printed **no
#: score**, and he asked whether that was an ingest gap or a render fallback.
#: Measured against the live ESPN scoreboard 2026-08-28T00:4xZ, it is NEITHER —
#: the fixture is a **walkover**, and ESPN says so in as many words::
#:
#:     competition 184769  round "Qualifying Final"
#:     status.type.name  = "STATUS_WALKOVER"
#:     notes[0].text     = "Grigor Dimitrov (BUL) bt Otto Virtanen (FIN) w/o"
#:     competitors[*]    — winner flag present, `linescores` ABSENT on both
#:
#: Virtanen withdrew before a ball was struck, so there is no score to have
#: ingested and ``format_score`` correctly returned ``None``.  The defect was
#: entirely in what we then SAID about it: the page printed the words "no
#: score" under a tooltip guessing "usually a retirement", when the source had
#: already told us exactly what happened and we threw it away.
#:
#: ═══ AND THE NEIGHBOUR THE MEASUREMENT FOUND ═══
#:
#: The same census over all 1,250 US Open competitions on that scoreboard::
#:
#:     STATUS_FINAL      434   line scores on both sides
#:     STATUS_RETIRED      8   line scores on both sides, EQUAL LENGTH
#:     STATUS_WALKOVER     2   no line scores at all
#:     STATUS_SCHEDULED  806   (792 unplayed + 14 in progress; `state` filters them)
#:
#: ``format_score``'s docstring claims it returns ``None`` for a retirement
#: because "a partial score printed as a final one is the same class of defect
#: as a stale price printed as live".  It does not, and cannot: its test is
#: *unequal set counts*, and a retirement reports EQUAL ones — the abandoned
#: set is filled in on both sides.  So all eight retirements printed a partial
#: score with nothing marking it, e.g. Lajovic beating Kwon at ``4-6, 7-5,
#: 3-1`` — a scoreline no completed tennis match can have, presented as one.
#:
#: The fix is not to suppress those eight.  ``4-6, 7-5, 3-1`` is TRUE and it is
#: most of what happened; what was missing is the two letters that make it
#: honest.  So the completion travels with the row and the renderer says it.
COMPLETION_BY_STATUS: dict[str, str] = {
    "STATUS_FINAL": "final",
    "STATUS_RETIRED": "retired",
    "STATUS_WALKOVER": "walkover",
    "STATUS_ABANDONED": "abandoned",
    "STATUS_FORFEIT": "walkover",
}

#: What an unrecognised final-state status becomes.  A new ESPN status name
#: must degrade to "we know it finished and not how", never to a confident
#: "final" — inventing a completion is the same defect in the other direction.
COMPLETION_UNKNOWN = "unknown"


def completion_of(status: dict[str, Any]) -> str:
    """ESPN ``status.type`` -> one of ``COMPLETION_BY_STATUS``' values.

    Keyed on ``name`` (``STATUS_WALKOVER``), which is ESPN's enum, and not on
    ``description`` (``"Walkover"``), which is display text and can be
    localised or reworded without notice.
    """
    return COMPLETION_BY_STATUS.get(
        str((status or {}).get("name") or ""), COMPLETION_UNKNOWN
    )

#: The register's round vocabulary for a knockout draw, LARGEST FIRST.  Indexed
#: by draw size rather than hard-coded to a 128 field: a 64-slot doubles draw's
#: "Round 1" is `R64`, and reading it as `R128` would file every doubles fixture
#: one round too early for the rest of its life.
_KNOCKOUT_ROUNDS = ("R128", "R64", "R32", "R16", "QF", "SF", "F")

#: ESPN's own names for the rounds that are not "Round N".
_NAMED_ROUNDS: dict[str, str] = {
    "quarterfinal": "QF",
    "quarterfinals": "QF",
    "semifinal": "SF",
    "semifinals": "SF",
    "final": "F",
}

#: A competitor slot ESPN has filled with a placeholder rather than a person.
#: ``Bye`` is the core API's word and ``TBD`` the site API's for the same thing:
#: a main-draw slot reserved for a qualifier who has not qualified yet.  Both
#: also come back with a non-positive athlete id, which is the check that
#: actually runs — the names are here so the reason is legible.
PLACEHOLDER_NAMES = frozenset({"tbd", "bye", "qualifier", "lucky loser", ""})


def round_names_for_size(size: int) -> list[str]:
    """Register round keys for a knockout draw of ``size`` slots, largest first.

    ``256`` and anything not a power of two return ``[]`` rather than a
    best-effort guess: a draw whose size we cannot name is a draw whose rounds
    we cannot name, and filing a fixture under the wrong round is exactly the
    wrong-question defect the register exists to refuse.
    """
    if size < 2 or size & (size - 1):
        return []
    try:
        start = _KNOCKOUT_ROUNDS.index(f"R{size}")
    except ValueError:
        # 8, 4 and 2 are QF / SF / F, which have no `R` name.
        tail = {8: 4, 4: 5, 2: 6}.get(size)
        if tail is None:
            return []
        start = tail
    return list(_KNOCKOUT_ROUNDS[start:])


def espn_round_key(display_name: Any, *, draw_size: int) -> Optional[str]:
    """ESPN's ``round.displayName`` -> a register round key, or ``None``.

    Qualifying collapses to one bucket because the register has one: ESPN
    distinguishes three qualifying rounds and our draw does not, and inventing
    `Q1`/`Q2`/`Q3` keys to preserve a distinction nothing renders would be
    schema churn bought with nothing.
    """
    raw = str(display_name or "").strip().lower()
    if not raw:
        return None
    if raw.startswith("qual"):
        return "qualifying"
    if raw in _NAMED_ROUNDS:
        return _NAMED_ROUNDS[raw]
    if raw.startswith("round "):
        try:
            index = int(raw.split()[1]) - 1
        except (IndexError, ValueError):
            return None
        names = round_names_for_size(draw_size)
        if 0 <= index < len(names):
            return names[index]
    return None


def pair_athlete_ids(competitor: dict[str, Any]) -> list[int]:
    """The two athlete ids behind a doubles competitor, ascending, or ``[]``.

    ESPN's competitor id for a pair is the two athlete ids joined —
    ``"1013-2319"`` for Melo / Peers.  It is sorted here rather than taken as
    published because the published order is the ROSTER's, and the roster is a
    property of one payload while the pair is the thing we key on.  Ascending
    means the same two people produce the same key whichever way round ESPN
    lists them, in this round and in the next one.

    ``[]`` for anything that is not exactly two positive ids: a singles
    competitor (one id), an unfilled slot, a shape we do not recognise.  The
    caller reads that as "no pair identity", never as a partial one.
    """
    parts = str(competitor.get("id") or "").split("-")
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        return []
    ids = sorted(int(p) for p in parts)
    return ids if all(i > 0 for i in ids) else []


def competitor_name(competitor: dict[str, Any]) -> str:
    """What to CALL one side of a competition — a player, or a doubles pair.

    The single answer to a question this module used to answer in four places,
    each of them by reaching for ``athlete.displayName`` and each of them
    therefore blind to half the tournament (see :data:`PAIR_COMPETITOR_TYPE`).

    The athlete wins where there is one.  A doubles competitor has none, and
    its ``roster.displayName`` is the pair as both venues write it —
    ``"Marcelo Melo / John Peers"`` — which is also the string Kalshi's market
    title is built from, so the name that reaches a reader is the name that
    reaches a matcher.
    """
    athlete = competitor.get("athlete") or {}
    roster = competitor.get("roster") or {}
    return str(
        athlete.get("displayName")
        or roster.get("displayName")
        or competitor.get("name")
        or ""
    ).strip()


def competitor_entity_key(view: dict[str, Any]) -> Optional[str]:
    """``espn:athlete:2012`` / ``espn:pair:1013-2319`` — or ``None``.

    Minted HERE and nowhere else.  Two consumers write this key and two read it
    back — ``tournament_matchup_linker`` puts a resolved price under it and
    ``tournament_slate.authority_match_row`` looks the price up by it — and they
    used to format it independently, which is a shared string constant living in
    two files waiting for one of them to learn about doubles first.
    """
    if not isinstance(view, dict) or not view.get("determined"):
        return None
    pair_id = view.get("espn_pair_id")
    if pair_id:
        return f"{PAIR_ENTITY_PREFIX}{pair_id}"
    athlete_id = view.get("espn_athlete_id")
    if athlete_id is None:
        return None
    return f"{ATHLETE_ENTITY_PREFIX}{athlete_id}"


def _competitor_view(competitor: dict[str, Any]) -> dict[str, Any]:
    """One side of an ESPN competition, as the draw ingest wants it.

    ``determined`` is the load-bearing field.  A main draw released before
    qualifying finishes carries real placeholder slots — measured 18 of 128 on
    the men's side and 16 on the women's, 2026-08-27 — and a placeholder is a
    FACT about the draw, not a gap in our read of it.  It is carried through
    rather than dropped so the fixture still says "somebody plays Jack Kennedy",
    which is true, instead of vanishing because half of it is unknown.

    A DOUBLES PAIR IS ONE SIDE (#4124).  It is ``determined`` on the same terms
    a player is — a real name and a positive id — with the id being the two
    athlete ids from :func:`pair_athlete_ids`.  Two fields stay ``None`` on it
    deliberately: ``flag_url`` and ``country``, because a pair has two of each
    (Melo is Brazilian, Peers Australian) and printing either one would tell the
    reader something false about the other player.  ``PlayerAvatar``'s initials
    step is the honest render for a pair, and it is already the step every
    unpinned singles slot lands on.
    """
    athlete = competitor.get("athlete") or {}
    name = competitor_name(competitor)
    pair_ids = (
        pair_athlete_ids(competitor)
        if str(competitor.get("type") or "") == PAIR_COMPETITOR_TYPE
        else []
    )
    raw_id = str(competitor.get("id") or "")
    espn_id = int(raw_id) if raw_id.lstrip("-").isdigit() else None
    is_pair = bool(pair_ids)
    determined = (
        (is_pair or (espn_id is not None and espn_id > 0))
        and name.lower() not in PLACEHOLDER_NAMES
    )
    flag = athlete.get("flag") or {}
    view = {
        "name": name,
        "espn_athlete_id": None if is_pair else (espn_id if determined else None),
        "flag_url": None if is_pair else (flag.get("href") if determined else None),
        "country": None if is_pair else (flag.get("alt") if determined else None),
        "determined": determined,
        "order": competitor.get("order"),
    }
    if is_pair and determined:
        # Emitted only for a pair, and only when it means something. This view
        # is published for all 625 competitions into a shared 100MB Redis LRU
        # (see the byte census on `sides` in `parse_results`), so a key that is
        # `None` on 79% of them is 625 nulls bought with nothing.
        view["espn_pair_id"] = "-".join(str(i) for i in pair_ids)
    view["entity_key"] = competitor_entity_key(view)
    return view


def parse_draw(
    payloads: Iterable[dict[str, Any]],
    *,
    event_name: str,
    draws: Iterable[str] = ("mens-singles", "womens-singles"),
) -> dict[str, Any]:
    """Decoded ESPN scoreboards -> the tournament's real fixtures, by draw.

    THE DRAW IS A FIXTURE LIST, NOT A DRAW SHEET, and the distinction is the
    whole reason this function exists instead of a slot writer.

    ESPN publishes **who plays whom** — 64 first-round competitions a side,
    every one of them a fact about today's ceremony.  It does not publish the
    draw-sheet POSITION of those competitions, and the competition ids are
    ingest order, not bracket order (measured 2026-08-27: the men's list opens
    on an unseeded qualifier slot and Alcaraz is 37th, so it is demonstrably not
    the sheet).  Position is what says which first-round winner meets which, so
    writing ``draw_slot`` from this order would fabricate the second round while
    looking exactly like the first.

    So the ingest writes the pairings and leaves ``draw_slot`` null.  A pairing
    is checkable against any published draw; an invented position is not.
    """
    wanted = set(draws)
    by_draw: dict[str, list[dict[str, Any]]] = {}
    seen: set[str] = set()
    stats = {"events": 0, "competitions": 0, "fixtures": 0, "placeholder_slots": 0}

    for payload in payloads:
        for event in (payload or {}).get("events") or []:
            if event_name not in str(event.get("name") or ""):
                continue
            stats["events"] += 1
            for grouping in event.get("groupings") or []:
                slug = ((grouping.get("grouping") or {}).get("slug")) or ""
                draw = DRAW_SLUGS.get(slug)
                if draw is None or draw not in wanted:
                    continue
                competitions = grouping.get("competitions") or []
                # The draw's size, read off its own first round rather than
                # assumed. `Round 1` is `R128` only because there are 64 of it.
                first_round = [
                    c
                    for c in competitions
                    if str(((c.get("round") or {}).get("displayName")) or "").strip().lower()
                    == "round 1"
                ]
                draw_size = 2 * len(first_round)

                for competition in competitions:
                    comp_id = str(competition.get("id") or "")
                    # Both tours carry this event with the same competition ids.
                    if not comp_id or comp_id in seen:
                        continue
                    seen.add(comp_id)
                    stats["competitions"] += 1

                    round_key = espn_round_key(
                        (competition.get("round") or {}).get("displayName"),
                        draw_size=draw_size,
                    )
                    if round_key is None:
                        continue

                    competitors = sorted(
                        (competition.get("competitors") or []),
                        key=lambda c: c.get("order") or 0,
                    )
                    if len(competitors) != 2:
                        continue
                    sides = [_competitor_view(c) for c in competitors]
                    if not any(side["determined"] for side in sides):
                        # Both sides placeholders: a slot pair reserved for two
                        # qualifiers. Nothing to say and nobody to name.
                        continue
                    stats["placeholder_slots"] += sum(
                        1 for side in sides if not side["determined"]
                    )
                    stats["fixtures"] += 1
                    by_draw.setdefault(draw, []).append({
                        "espn_competition_id": comp_id,
                        "round": round_key,
                        "espn_round": (competition.get("round") or {}).get("displayName"),
                        "scheduled_at": competition.get("date"),
                        "state": ((competition.get("status") or {}).get("type") or {}).get("state"),
                        "draw_size": draw_size,
                        "players": sides,
                    })

    return {"draws": by_draw, "stats": stats}


def normalize_name(name: Any) -> str:
    """NFD-fold to a comparison key — the register's own rule, restated.

    Deliberately identical in behaviour to
    ``tournament_register.normalize_player_name`` composed with an NFD pass:
    spaces dropped, not just punctuation, because ESPN writes ``Felix
    Auger-Aliassime`` and Polymarket writes ``Felix Auger Aliassime``.
    """
    if not isinstance(name, str):
        return ""
    folded = unicodedata.normalize("NFD", name)
    return "".join(ch for ch in folded.lower() if ch.isalnum())


def pair_key(names: Iterable[str]) -> str:
    """The unordered normalized pair — the join key, and the only one."""
    return "|".join(sorted(normalize_name(name) for name in names if name))


def format_score(competitors: list[dict[str, Any]]) -> Optional[str]:
    """``6-3, 7-6`` — the winner's games first, set by set.

    Winner-first, always, so the score reads the same way the outcome does.  A
    card that says "Fearnley won" over "3-6, 6-7" is asking the reader to
    reverse it in their head, and half of them will not.

    ``None`` when a competitor carries no line scores at all — a WALKOVER, in
    which no set was played and there is nothing to print — or when the two
    report different numbers of sets, which is a mid-match read.

    ⚠️ IT DOES NOT SUPPRESS A RETIREMENT, and an earlier version of this
    docstring said it did.  A retired match reports EQUAL set counts (the
    abandoned set is filled in on both sides), so the length test never fires
    for one; measured 2026-08-28, all 8 retirements on the US Open scoreboard
    returned a score here.  That score is true and worth printing — what it
    needs is the marker, which travels beside it as ``completion``.  See
    ``COMPLETION_BY_STATUS``.
    """
    scored = [
        (c, [ls.get("value") for ls in (c.get("linescores") or [])])
        for c in competitors
    ]
    if len(scored) != 2:
        return None
    (a, a_sets), (b, b_sets) = scored
    if not a_sets or len(a_sets) != len(b_sets):
        return None
    if any(v is None for v in (*a_sets, *b_sets)):
        return None

    winner_first = scored if a.get("winner") else [scored[1], scored[0]]
    (_w, w_sets), (_l, l_sets) = winner_first
    return ", ".join(
        f"{int(w)}-{int(l)}" for w, l in zip(w_sets, l_sets)
    )


#: ESPN ``status.type.state`` -> the word the slate uses for it.
#:
#: ``post`` IS HERE ON PURPOSE, and that is the whole of CERT-517's repair.
#:
#: Q463 shipped this map without it, so a decided match was represented in the
#: order of play by its ABSENCE, and the slate dropped anything it could not
#: find.  ``fetch_tournament_results`` deliberately permits a per-tour failure
#: and the partial payload is cached and served — so one flaky tour made every
#: LIVE fixture on it indistinguishable from a finished one, and the card could
#: empty itself all over again under a routine condition.  That is the same
#: absence-as-truth class the queue existed to kill (gotcha #53): an empty 200
#: is a response shape, not an absence.
#:
#: With ``post`` named, absence means only "the scoreboard did not mention this
#: fixture", which is a statement about the scoreboard and never about the
#: match.  Nothing is dropped as decided except on this explicit word.
SLATE_STATE_BY_ESPN_STATE: dict[str, str] = {
    "in": "in_progress",
    "pre": "upcoming",
    "post": "decided",
}

#: The one ``SLATE_STATE_BY_ESPN_STATE`` value that means "this belongs to the
#: results section, not the day's card".  Named so the slate tests the word
#: rather than a membership check that would silently widen.
DECIDED_SLATE_STATE = "decided"

#: The two other ``SLATE_STATE_BY_ESPN_STATE`` values, named for the same reason
#: ``DECIDED_SLATE_STATE`` is: :func:`play_refutes_upcoming` turns one into the
#: other, and a literal on both sides of that rule is a literal that can drift.
UPCOMING_SLATE_STATE = "upcoming"
IN_PROGRESS_SLATE_STATE = "in_progress"

#: ESPN's own words for ``status.period`` in tennis — the set being played.
#: Indexed from 1; a period outside this range yields no label rather than a
#: guess (see :func:`current_set_label`).
SET_ORDINALS = ("1st", "2nd", "3rd", "4th", "5th")

#: ESPN's ``status.type.shortDetail`` for a fixture it has not given a time yet.
#:
#: This is the marker that keeps a placeholder from being printed as a start.
#: Measured over the 530 unplayed US Open competitions on the 2026-08-31T01:29Z
#: scoreboard, it partitions them exactly and three ways at once::
#:
#:     shortDetail "TBD"  ->  detail "M/d - 'TBD'"   date 04:00Z   508
#:     anything else      ->  "Mon, August 31st..."  a real time    22
#:
#: ``04:00Z`` is midnight in Flushing Meadows: ESPN's stand-in for "some time
#: that day", which is also what the register recorded at the draw ceremony and
#: what an elapsed-time rule then read as a start.  ``detail`` on those rows is
#: an UNSUBSTITUTED FORMAT STRING — ``M/d - 'TBD'`` — so it is display text only
#: in the sense that displaying it would be a bug; it is dropped, and the flag
#: is carried instead.
TBD_SHORT_DETAIL = "TBD"


def sets_with_play(competition: dict[str, Any]) -> int:
    """How many sets has ESPN put a game on the board for in this competition?

    The number of the LAST set holding a positive game count for either player,
    which for a match in progress is the set being played and for a finished one
    is the set it ended in.  ``0`` means the scoreboard shows no games at all —
    either the match has not started or ESPN has not published a line for it,
    and those two are the same silence to a reader.

    Deliberately "positive", not "present".  A set at 0-0 is a line ESPN writes
    the instant the previous one ends, so counting presence would call the
    changeover a set; and a competition that has genuinely not begun carries no
    ``linescores`` array at all (measured below), so nothing is lost by asking
    for a game rather than for a slot.
    """
    played = 0
    for competitor in competition.get("competitors") or []:
        for index, line in enumerate(competitor.get("linescores") or [], start=1):
            try:
                games = float((line or {}).get("value"))
            except (TypeError, ValueError):
                continue
            if games > 0:
                played = max(played, index)
    return played


def competition_sides(
    competition: dict[str, Any], *, include_athlete_ids: bool = False,
) -> list[dict[str, Any]]:
    """Each side of a competition as ``{name, sets_won, games, winner}``.

    ═══ ``sets_won`` IS COUNTED OFF ESPN'S OWN PER-SET WINNER FLAG ═══

    Every entry in a competitor's ``linescores`` carries its own ``winner``
    boolean beside its ``value``, and that flag — not a games comparison — is
    what is counted here.  The difference only ever shows up on the fixtures
    that matter::

        184685  STATUS_RETIRED   7-5, 6-7   flags: [True, False] / [False, False]
                                            match winner: the side with NO flags

    A games comparison would read that as ``1-1`` and hand the abandoned set to
    whoever was ahead in it; ESPN declines to award the set, and declining is the
    true statement.  Counting the flag means this function never invents a set
    nobody won — see :func:`espn_tennis_anchor.authority_score`, which refuses
    to write a decided score whose set count contradicts the match winner rather
    than reconciling the two here.

    ``games`` carries the raw per-set line so a caller can print ``6-3, 7-6``
    without re-reading the payload.  ``winner`` is ``None`` — not ``False`` —
    when ESPN states nothing, because a scheduled match has no loser either.

    ``name`` comes from :func:`competitor_name`, so a doubles pair has one. It
    was read off ``athlete`` alone, which a pair does not have, and a side with
    no name can never be told from the other one (#12450).
    """
    sides: list[dict[str, Any]] = []
    for competitor in competition.get("competitors") or []:
        name = competitor_name(competitor)
        games: list[int] = []
        sets_won = 0
        for line in competitor.get("linescores") or []:
            # THE FLAG AND THE VALUE ARE TWO STATEMENTS, COUNTED SEPARATELY. A
            # set whose game count we cannot parse is still a set ESPN says
            # somebody won, and dropping the flag with the value would undercount
            # the winner — the one direction that can invert a result. What is
            # lost is only the ability to PRINT that set (gotcha #42 in
            # miniature: one bad line never costs the others).
            if (line or {}).get("winner"):
                sets_won += 1
            try:
                games.append(int(float((line or {}).get("value"))))
            except (TypeError, ValueError):
                continue
        won = competitor.get("winner")
        side = {
            "name": name,
            "sets_won": sets_won,
            "games": games,
            "winner": None if won is None else bool(won),
        }
        # The match anchor asks for ESPN's athlete ids, to link a singles player
        # to their page (#11556). A pair is two people and has none.
        if (
            include_athlete_ids
            and competitor.get("athlete")
            and competitor.get("type") != PAIR_COMPETITOR_TYPE
        ):
            identity = _competitor_view(competitor).get("espn_athlete_id")
            if identity is not None:
                side["espn_athlete_id"] = identity
        sides.append(side)
    return sides


def play_refutes_upcoming(slate_state: Optional[str], competition: dict[str, Any]) -> bool:
    """Does a competition's own scoreboard refute the state ESPN gave it?

    ═══ THE BUG THIS CLOSES (lane1/054) ═══

    ESPN flips ``status.type.state`` to ``in`` on a cadence of its own, and for
    tennis that cadence can lag the match by SETS, not seconds.  Measured on the
    live US Open scoreboards at 2026-09-02T18:50Z, deduped across both tours:

        state  has games on the board   period      n
        pre            no                 1       238   <- genuinely upcoming
        pre            YES               1..4       5   <- being played RIGHT NOW
        in             YES               1..4      10
        post           YES               1..5     371
        post            no                 1         2   <- walkovers

    All five of the contradicted rows were matches in progress.  Carlos Taberner
    v Zizou Bergs was 6-3, 3-6, 6-2 and into a fourth set while ESPN still called
    it ``STATUS_SCHEDULED`` for "Wed, September 2nd at 3:30 PM EDT" — so the hub
    printed **"12:30 PM"** over a match two hours old and three sets deep.  That
    is #2550's defect ("a stale start time is worse than no time") arriving
    through the source instead of through the renderer, and the renderer's guard
    cannot see it: ``liveMatchLabel`` only runs on a row already called live.

    ═══ WHY THE LINESCORE AND NOT THE CLOCK ═══

    The tempting rule is "scheduled, but the start time has passed" — and it is
    exactly the elapsed-time reasoning this module refuses everywhere else.  A
    tennis start slips by hours behind a five-setter on the same court, and a
    match on at 3:30 that is called at 3:31 is not late, it is normal.  Elapsed
    time would flip all 238 clean rows the moment their session began.

    A game on the board is not an inference about time.  It is the authority
    reporting play, in the same payload and from the same read as the state that
    contradicts it, which makes this the source disagreeing with ITSELF rather
    than us overruling it — and when a source contradicts itself, the field it
    keeps writing wins over the field it forgot to update.  The 238-row control
    is what makes that safe to say: not one competition without games claims to
    be in progress, so the rule cannot reach a fixture that has not started.

    Narrow on purpose.  Only ``upcoming`` is refutable.  ``decided`` is left
    alone — a finished match has games on the board too, and "post plus a
    linescore" is the ordinary shape of all 371 of them, not a contradiction.
    """
    return slate_state == UPCOMING_SLATE_STATE and sets_with_play(competition) > 0


def current_set_label(period: Any) -> Optional[str]:
    """ESPN's ``status.period`` as the words it uses itself — "4th Set".

    Needed only on a refuted row.  Such a row's ``status.type.detail`` is still
    the scheduled sentence ("Wed, September 2nd at 3:30 PM EDT"), and publishing
    that beside ``in_progress`` would put a date inside a live pill — the exact
    thing ``liveMatchLabel`` refuses on the client.  Refusing is the client's
    safe floor, not the answer; this is the answer.

    ``period`` is trustworthy for this and was checked rather than assumed: over
    every in-progress competition on the two live scoreboards it equalled the
    number of published set lines exactly, 10 for 10, 0 mismatches.

    A period we have no ordinal for returns ``None`` — the caller then falls back
    to ESPN's own detail and the client to its "LIVE" label.  A fifth-set label
    invented for a sixth-set period would be worse than the word LIVE.
    """
    try:
        index = int(period)
    except (TypeError, ValueError):
        return None
    if 1 <= index <= len(SET_ORDINALS):
        return f"{SET_ORDINALS[index - 1]} Set"
    return None


def parse_results(payloads: Iterable[dict[str, Any]], *, event_name: str) -> dict[str, Any]:
    """Decoded ESPN scoreboards -> ``{draw: {pair_key: result}}`` + the day's card.

    ``event_name`` selects the tournament out of a scoreboard that also carries
    whatever else is on that week ("Winston-Salem Open", "Abierto GNP
    Seguros").  An exact-substring test rather than a fuzzy one: this module is
    on the same page as the register and inherits its posture — a tournament is
    served because somebody named it, never because a scorer picked it.

    ═══ ``order_of_play``: THE OTHER 80% OF THE PAYLOAD (Q463) ═══

    This function threw away every competition that was not ``post``, which is
    806 of the 1,250 on the US Open scoreboard, and among them is the answer to
    "what is on right now".  The slate had no other source for it and said
    **"No matches scheduled" through the whole of opening day** — measured
    2026-08-31T01:29Z with 2 matches in progress, 22 already decided and 73
    still to play.

    So the same pass now also publishes ``order_of_play``: ESPN's competition id
    -> its state and its REAL start time.  Three properties make it the right
    key for the slate to join on:

    - **It is an id, not a name.**  The register pins
      ``matchup.evidence.espn_competition_id`` at the draw ceremony, so the join
      is a dict lookup and this module's no-request-time-name-matching posture
      survives intact.
    - **The start time is ESPN's, not the register's.**  The register recorded
      the ceremony-day placeholder — midnight ET, ``2026-08-30T04:00Z``, on all
      96 main-draw fixtures — because that is what ESPN says before an order of
      play is published.  Once one is, ESPN's ``date`` is the real 15:05Z, and
      the register file cannot be rewritten every morning.
    - **``in`` is carried, not collapsed into ``pre``.**  A match in its second
      set is the single most interesting row on the page, and it is the one row
      an elapsed-time rule cannot keep (a five-setter outlives any window).

    - **``post`` gets an entry too, and that is CERT-517's correction.**  This
      docstring said the opposite for months, and the code below has said
      ``decided`` since ("EVERY COMPETITION THE SCOREBOARD NAMES IS PUBLISHED").
      A decided match still belongs to ``build_results``; what changed is that
      the slate now learns it is decided from ESPN's own word in this map rather
      than inferring it from an absence — see ``DECIDED_SLATE_STATE`` and the
      slate's "this is the ONLY route to DECIDED".  The distinction is the whole
      of #7010: a board that does not mention the tournament produces the same
      empty map as a tournament with nothing left to play, and one of those two
      must not read as the other.
    """
    by_draw: dict[str, dict[str, Any]] = {}
    order_of_play: dict[str, dict[str, Any]] = {}
    seen_competitions: set[str] = set()
    stats = {
        "events": 0,
        "competitions": 0,
        "final": 0,
        "scored": 0,
        "unpaired": 0,
        # UX-P147: counted at the SOURCE, so "22 finished without a score" can
        # be said as "2 walkovers" instead of "retirement or walkover" — the
        # shrug the page printed before anybody measured which it was.
        "walkovers": 0,
        "retirements": 0,
        # Q463: the day's card, counted where it is read. An empty slate is
        # either "nothing is on" or "the overlay joined nothing", and those need
        # different people (gotcha #53).
        #
        # CERT-517 added `decided`: these three are the `order_of_play` map's
        # own census, and their sum is how many competitions the map speaks
        # for. Keyed by the slate word so the counter cannot drift from the
        # thing it counts.
        "in_progress": 0,
        "upcoming": 0,
        "decided": 0,
        # lane1/054: how many of the `in_progress` above ESPN itself still
        # called `pre`. THE NEEDLE for this class — a match is only counted
        # here because the scoreboard contradicted itself, so a number that
        # climbs is ESPN's state field lagging further, and a number that
        # returns to zero means the source caught up rather than that the
        # rule stopped working. Counted separately from `in_progress` so the
        # census of what the map speaks for stays a census.
        "upcoming_refuted_by_play": 0,
        # CERT-526: a competition whose ESPN state we have no word for is left
        # OUT of the map (see `SLATE_STATE_BY_ESPN_STATE`) — which is the right
        # call, but it means the map is silently short. Counted here so
        # `order_of_play_complete` can refuse to call such a payload complete
        # rather than letting a consumer read the hole as "not on the
        # scoreboard".
        "unknown_state": 0,
    }

    for payload in payloads:
        for event in (payload or {}).get("events") or []:
            if event_name not in str(event.get("name") or ""):
                continue
            stats["events"] += 1
            for grouping in event.get("groupings") or []:
                slug = ((grouping.get("grouping") or {}).get("slug")) or ""
                draw = DRAW_SLUGS.get(slug)
                if draw is None:
                    continue
                for competition in grouping.get("competitions") or []:
                    # Both tours return the same competition ids for this
                    # event, so the second tour is a duplicate pass. Counted
                    # once.
                    comp_id = str(competition.get("id"))
                    if comp_id in seen_competitions:
                        continue
                    seen_competitions.add(comp_id)
                    stats["competitions"] += 1

                    status = ((competition.get("status") or {}).get("type") or {})
                    espn_state = str(status.get("state") or "")

                    # WHO IS PLAYING, READ ONCE FOR EVERY STATE (Q503).
                    #
                    # Hoisted above the `post`-only branch below, which is where
                    # this used to be read. That placement is the reason the
                    # `order_of_play` map carried a competition's clock but not
                    # its competitors: the live and upcoming competitions — the
                    # only ones the schedule card renders — `continue` before
                    # ever reaching it.
                    #
                    # The cost of that gap, measured 2026-09-01: the card
                    # rendered ESPN's "3rd Set" onto a Kalshi market's pairing
                    # and showed Casper Ruud, who is not in the tournament,
                    # live against Cerundolo. Nothing downstream could notice,
                    # because nothing downstream was told who ESPN had on court.
                    #
                    # A doubles competition names a PAIR and no athlete, and
                    # until #4124 this read went straight to `athlete` and
                    # yielded `[]` for every one of them — 147 competitions of
                    # silence that read exactly like a quiet day. It goes
                    # through `competitor_name` now, so a doubles side is named
                    # by its roster and the two questions below — who is on, and
                    # who won — can be asked of the whole tournament.
                    competitor_names = [
                        name
                        for name in (
                            competitor_name(c)
                            for c in (competition.get("competitors") or [])
                        )
                        if name
                    ]

                    # AND WHO THEY ARE, NOT ONLY WHAT THEY ARE CALLED (Q505).
                    #
                    # Q503 could withhold a fixture whose pairing the authority
                    # contradicts, but not RENDER the authority's own — a name
                    # is not a person, and a card needs an identity to key on
                    # and a flag to draw. `_competitor_view` is the draw
                    # ingest's existing answer to exactly that question, so
                    # this is the same reader, not a second one.
                    #
                    # Kept BESIDE `competitor_names` rather than replacing it.
                    # `determined` is stricter than "has a display name" — it
                    # also demands a positive athlete id — and the pairing
                    # comparison above must not silently inherit that: a real
                    # player ESPN publishes without an id would drop out of the
                    # list, shorten it to one, and turn a contradiction into
                    # silence. Two questions, two reads, and the stricter one
                    # gates only the thing that needs identity.
                    competitor_views = [
                        _competitor_view(c)
                        for c in (competition.get("competitors") or [])
                    ]

                    # EVERY COMPETITION THE SCOREBOARD NAMES IS PUBLISHED, AND
                    # THAT INCLUDES THE FINISHED ONES (CERT-517).
                    #
                    # Written before the `continue` below, so the map is a
                    # statement about all 1,250 competitions rather than only
                    # the ones still to play. A caller can then read a missing
                    # id as "the scoreboard did not mention it" and nothing
                    # more — see `SLATE_STATE_BY_ESPN_STATE`.
                    #
                    # An ESPN state we have no word for is deliberately NOT
                    # published: an unknown state is not evidence of anything,
                    # and inventing a word for it would be the same mistake in
                    # the other direction. It falls to the caller's fallback.
                    slate_state = SLATE_STATE_BY_ESPN_STATE.get(espn_state)

                    # THE SOURCE DISAGREEING WITH ITSELF (lane1/054). An
                    # `upcoming` competition with games on its own board is a
                    # match being played, and the state is the field ESPN forgot
                    # to update. `set_label` carries the set out of `period`
                    # because the `detail` beside it is still the schedule
                    # sentence — see `play_refutes_upcoming`.
                    set_label: Optional[str] = None
                    if play_refutes_upcoming(slate_state, competition):
                        slate_state = IN_PROGRESS_SLATE_STATE
                        set_label = current_set_label(
                            (competition.get("status") or {}).get("period")
                        )
                        stats["upcoming_refuted_by_play"] += 1

                    if slate_state is not None:
                        tbd = (
                            str(status.get("shortDetail") or "") == TBD_SHORT_DETAIL
                        )
                        order_of_play[comp_id] = {
                            "espn_competition_id": comp_id,
                            "draw": draw,
                            "state": slate_state,
                            # ESPN's own scheduled start — real once an order
                            # of play is published, midnight-local until
                            # then. `start_is_tbd` says which, so a caller
                            # never has to infer it from the hour.
                            "start_at": competition.get("date"),
                            "start_is_tbd": tbd,
                            # Dropped when it is the unsubstituted template
                            # rather than text about this match. See
                            # `TBD_SHORT_DETAIL`. On a refuted row the derived
                            # set wins outright: `detail` there is the schedule
                            # sentence for a match already in its fourth set.
                            "status_detail": (
                                set_label
                                if set_label is not None
                                else (None if tbd else status.get("detail"))
                            ),
                            "espn_round": (
                                (competition.get("round") or {}).get("displayName")
                            ),
                            # THE AUTHORITY ON WHO IS PLAYING (Q503). Empty
                            # means the scoreboard named no athletes for this
                            # competition — read it as silence.
                            "players": competitor_names,
                            # THE SAME TWO PEOPLE, WITH IDENTITY (Q505): id,
                            # flag, country and `determined`. A consumer that
                            # wants to DRAW this pairing rather than compare it
                            # reads this; see `_competitor_view`.
                            "competitors": competitor_views,
                            # THE GAMES, FOR A MATCH THAT IS STILL BEING PLAYED
                            # (live/063, #2746). `status_detail` says WHICH set
                            # is on; this says what happened in all of them, and
                            # without it the hub's live row can only print "1st
                            # Set" over a match that is 6-4, 2-1.
                            #
                            # `competition_sides` and not `_competitor_view`:
                            # the view is the pairing (who, with identity) and
                            # widening it with a score would make every consumer
                            # of a NAME carry a line it never reads. This is the
                            # same read `scoreboard_competitions` publishes
                            # under the same key, so the two maps describe one
                            # board in one vocabulary.
                            #
                            # Raw. Orientation is the CONSUMER's — ours is the
                            # Odds API's home/away and ESPN's order is its own,
                            # so a side list oriented here would be oriented
                            # against nothing. See `espn_tennis_anchor.
                            # orient_sides`, which is where that decision has
                            # the two names to make it with.
                            #
                            # ═══ IN PLAY ONLY, AND IT IS MEASURED ═══
                            #
                            # This map is JSON and goes to Redis (the linker
                            # reads it from `RESULTS_PREFIX`), and Redis here is
                            # ONE shared 100MB LRU. Measured against the live US
                            # Open board 2026-09-05, 625 competitions: publishing
                            # `sides` on all of them grew the map 362,985 ->
                            # 462,920 bytes, and 81,191 of those 99,935 added
                            # bytes were `decided` competitions.
                            #
                            # Not one of which the slate can read. A decided
                            # fixture returns `None, "DECIDED"` from
                            # `build_match_row` and is skipped outright by
                            # `build_slate`'s scoreboard pass — its score belongs
                            # to `build_results`, which parses the payload itself
                            # and prints it winner-first. An `upcoming` one has
                            # no games at all by construction, because a
                            # scoring competition is promoted to `in_progress`
                            # by `play_refutes_upcoming` above before it gets
                            # here.
                            #
                            # So the field means "the games of a match being
                            # played", and 637 bytes says it. IF YOU NEED A
                            # DECIDED MATCH'S LINE, it is in `build_results` and
                            # in `scoreboard_competitions` — widening this is
                            # paying 81KB of a shared cache for a second copy.
                            **(
                                {"sides": competition_sides(competition)}
                                if slate_state == IN_PROGRESS_SLATE_STATE
                                else {}
                            ),
                        }
                        stats[slate_state] += 1
                    else:
                        stats["unknown_state"] += 1

                    if espn_state not in FINAL_STATES:
                        # NOT DECIDED — so it is the day's card, not a result,
                        # and the result parsing below has nothing to read.
                        continue
                    stats["final"] += 1

                    competitors = competition.get("competitors") or []
                    # The same read the `order_of_play` entry above published,
                    # reused rather than repeated — two copies of "who is
                    # playing" in one loop is how the map and the results list
                    # would come to disagree.
                    names = competitor_names
                    if len(names) != 2:
                        # A competition that does not name two sides: an
                        # unfilled later-round slot, or a shape we cannot read.
                        # Counted rather than dropped so a draw's coverage is a
                        # number and not a shrug — it was 137 (every doubles
                        # match at the tournament) until #4124 taught the read
                        # above about pairs.
                        stats["unpaired"] += 1
                        continue

                    winner = next(
                        (
                            competitor_name(c)
                            for c in competitors
                            if c.get("winner")
                        ),
                        None,
                    )
                    by_draw.setdefault(draw, {})[pair_key(names)] = {
                        "score": format_score(competitors),
                        "winner_name": winner,
                        "winner_normalized": normalize_name(winner),
                        "players": names,
                        # THE SIDES' OWN IDS, BESIDE THEIR NAMES (#4124).
                        #
                        # `build_results` joins a result to the register by
                        # NAME, and that is right for a draw the register
                        # carries. A doubles draw is not one — the ceremony
                        # ingest wrote singles only — so its rows are built from
                        # this map alone, and a row still needs an identity per
                        # side to key a renderer on. Same order as `players`,
                        # `None` where the side is an unfilled slot.
                        #
                        # ~30KB on a ~360KB cached payload (605 finished
                        # competitions x 2). Paid for by the alternative, which
                        # is a second read of the scoreboard to recover an id we
                        # had in hand on the first.
                        "entity_keys": [
                            competitor_entity_key(view) for view in competitor_views
                        ],
                        "espn_competition_id": comp_id,
                        "espn_round": (competition.get("round") or {}).get("displayName"),
                        "completed_at": competition.get("date"),
                        "status_detail": status.get("detail"),
                        # HOW it ended (UX-P147). `status_detail` was already
                        # here and is display text; this is the enum a renderer
                        # can branch on without matching on English.
                        "completion": completion_of(status),
                    }
                    if by_draw[draw][pair_key(names)]["score"]:
                        stats["scored"] += 1
                    completion = by_draw[draw][pair_key(names)]["completion"]
                    if completion == "walkover":
                        stats["walkovers"] += 1
                    elif completion == "retired":
                        stats["retirements"] += 1

    return {"draws": by_draw, "order_of_play": order_of_play, "stats": stats}


async def fetch_tournament_results(
    event_name: str, *, dates: Optional[str] = None
) -> dict[str, Any]:
    """Fetch and parse both tours' scoreboards for one tournament.

    ``dates`` is ESPN's ``YYYYMMDD``, or a ``YYYYMMDD-YYYYMMDD`` range; omitted,
    the scoreboard returns the current day, which is what a live tournament
    wants and is a bug the day after one ends (#7010 — the caller decides, and
    ``tournament_price_refresh`` re-asks under the tournament's own window when
    a clean board names no competition of ours).  A date INSIDE the window
    returns the whole tournament, not that day's slice: measured venue-side
    2026-09-18, ``dates=20260913`` returned the US Open with 625 competitions on
    both tours, five days after its final.

    A tour that fails to fetch contributes nothing and is REPORTED — an empty
    result set from a timed-out request must never read as "no matches have
    finished" (gotcha #53).  That defence covers the FAILED read; the
    succeeded-but-out-of-window one wears the same empty shape and is the
    caller's to tell apart, because only the caller knows which days it meant.
    """
    import httpx

    payloads: list[dict[str, Any]] = []
    errors: list[str] = []
    async with httpx.AsyncClient(timeout=15.0) as client:
        for tour in TOURS:
            url = f"{ESPN_TENNIS_BASE}/{tour}/scoreboard"
            try:
                response = await client.get(
                    url, params={"dates": dates} if dates else None
                )
                response.raise_for_status()
                payloads.append(response.json())
            except Exception as exc:  # noqa: BLE001 — reported, never silent
                errors.append(f"{tour}: {exc}")

    result = parse_results(payloads, event_name=event_name)
    result["errors"] = errors
    result["tours_fetched"] = len(payloads)
    # THE ONE BIT A READER OF THE CACHED PAYLOAD CANNOT DERIVE (CERT-517).
    #
    # `errors` and `tours_fetched` were already written and already cached, and
    # the route already threw both away — so a consumer had no way to tell a
    # whole-scoreboard read from half of one. The reduction is done HERE, at the
    # only place that knows what a complete fetch even is, so no consumer has to
    # re-derive it from `len(TOURS)` and get the rule subtly different.
    #
    # ═══ CERT-526: TWO 200s ARE NOT A COMPLETE ANSWER ═══
    #
    # The first version of this line asked only "did both requests succeed",
    # and that is the same mistake one level up: **a successful HTTP response
    # that does not mention this tournament is an empty answer wearing a 200**
    # (gotcha #53). Two ways the map can be short while every request worked:
    #
    #   * the payload carries no event matching `event_name` at all — a quiet
    #     day, a renamed event, a scoreboard that has rolled over;
    #   * a competition carries an ESPN state we have no word for, so it is
    #     deliberately left out of the map.
    #
    # Either way a pinned fixture goes missing from a map that CLAIMS to be the
    # whole scoreboard, the slate's pinned-id exemption does not fire, and the
    # clock drops it on the `04:00Z` placeholder — recreating the empty card
    # this whole queue exists to prevent. So completeness now requires that we
    # actually saw the tournament and understood every competition on it.
    #
    # ═══ CERT-532: A NAMED SHELL IS NOT A SCOREBOARD ═══
    #
    # `events` counts the tournament being NAMED, and naming it is not saying
    # anything about it. A payload carrying a matching event and a recognised
    # draw slug whose `competitions` list is empty satisfies every clause
    # above — two 200s, a matched event, no unreadable states — and speaks for
    # not one match. Same gotcha #53, one level further in than CERT-526
    # reached: that clause caught a payload that never mentions the tournament,
    # this one catches a payload that mentions it and then falls silent.
    #
    # Counted on COMPETITIONS SEEN rather than on the size of the published
    # map. The two agree today, because every state we have a word for is
    # published and an unknown one already fails the clause above — but the
    # question being asked is "did the scoreboard show us a match", and a
    # future counted-but-unpublished state must not make a whole read look
    # silent.
    stats = result.get("stats") or {}
    result["order_of_play_complete"] = (
        not errors
        and len(payloads) == len(TOURS)
        and bool(stats.get("events"))
        and bool(stats.get("competitions"))
        and not stats.get("unknown_state")
    )
    return result


def fetch_scoreboards(dates: Optional[str] = None) -> tuple[list[dict[str, Any]], list[str]]:
    """Both tours' scoreboards, synchronously — for the offline ingest scripts.

    ``fetch_tournament_results`` is the async path the Celery task uses.  The
    draw ingest is a one-shot command run by an agent on ceremony day, and an
    event loop bought nothing there but a way to get the error handling subtly
    different.  Returns ``(payloads, errors)`` so a caller can tell "no
    tournament today" from "both requests failed" — gotcha #53.
    """
    import httpx

    payloads: list[dict[str, Any]] = []
    errors: list[str] = []
    for tour in TOURS:
        url = f"{ESPN_TENNIS_BASE}/{tour}/scoreboard"
        try:
            response = httpx.get(
                url, params={"dates": dates} if dates else None, timeout=30.0
            )
            response.raise_for_status()
            payloads.append(response.json())
        except Exception as exc:  # noqa: BLE001 — reported, never silent
            errors.append(f"{tour}: {exc}")
    return payloads, errors


def scoreboard_competitions(
    payloads: Iterable[dict[str, Any]],
    *,
    slugs: Iterable[str] = SINGLES_SLUGS,
) -> list[dict[str, Any]]:
    """EVERY competition on the board, deduped by id — the anchor's whole view.

    ``parse_results`` answers "what is the state of the tournament I already
    named" and is scoped two ways to do it: an ``event_name`` substring, and the
    five ``DRAW_SLUGS``.  The ANCHOR asks the other question — "which ESPN
    competition IS this event of ours" — and both scopings are wrong for it:

    * The tournament name is what we are trying to establish.  Our ``events``
      rows carry a sport key (``tennis_atp_us_open``) and player names, not
      ESPN's event string, so filtering on a name we would have to guess is how
      a whole tournament silently anchors nothing.
    * ``parse_results`` publishes only the competitions whose ESPN state it has
      a word for (CERT-526), and identity does not depend on state — the
      contradictions this rail exists to kill are rows we call ``live`` that
      ESPN finished hours ago, and it must be able to anchor one whose state we
      cannot read at all.

    So this is a flat, unfiltered read: one dict per competition, carrying the
    tournament it belongs to rather than being selected by it.  ``slugs``
    defaults to the two singles draws — see :data:`SINGLES_SLUGS`.

    ``state`` is the slate word, with lane1/054's :func:`play_refutes_upcoming`
    already applied, so an anchor consumer and the hub card cannot disagree
    about whether a match is being played.  A competition whose ESPN state we
    have no word for is carried with ``state=None`` rather than dropped: the
    anchor still wants to LINK it (identity does not depend on state), and the
    authority write must be able to tell "ESPN says nothing I understand" from
    "ESPN did not mention this match" — gotcha #53, the same distinction
    ``order_of_play_complete`` is held to.

    Both tours return the same competition ids for a shared event, so the second
    tour is a duplicate pass; the first read of an id wins.
    """
    wanted = set(slugs)
    seen: set[str] = set()
    competitions: list[dict[str, Any]] = []

    for payload in payloads:
        for event in (payload or {}).get("events") or []:
            event_name = str(event.get("name") or "")
            for grouping in event.get("groupings") or []:
                slug = ((grouping.get("grouping") or {}).get("slug")) or ""
                if slug not in wanted:
                    continue
                for competition in grouping.get("competitions") or []:
                    comp_id = str(competition.get("id") or "")
                    if not comp_id or comp_id in seen:
                        continue
                    seen.add(comp_id)

                    status = ((competition.get("status") or {}).get("type") or {})
                    state = SLATE_STATE_BY_ESPN_STATE.get(str(status.get("state") or ""))
                    if play_refutes_upcoming(state, competition):
                        state = IN_PROGRESS_SLATE_STATE

                    names = [
                        name
                        for name in (
                            competitor_name(c)
                            for c in (competition.get("competitors") or [])
                        )
                        if name
                    ]

                    competitions.append({
                        "espn_competition_id": comp_id,
                        "event_name": event_name,
                        "draw": DRAW_SLUGS.get(slug, slug),
                        "state": state,
                        # ESPN's own clock for this competition. For a `post`
                        # row this is when it was PLAYED, which is the closest
                        # thing the scoreboard has to an end time; for a `pre`
                        # row it is the scheduled start, real or the midnight-ET
                        # placeholder (`start_is_tbd` says which).
                        "date": competition.get("date"),
                        "start_is_tbd": (
                            str(status.get("shortDetail") or "") == TBD_SHORT_DETAIL
                        ),
                        "players": names,
                        "pair_key": pair_key(names) if len(names) == 2 else None,
                        "sets_with_play": sets_with_play(competition),
                        # ═══ HOW THE MATCH ENDED, AND OVER WHAT DISTANCE ═══
                        #
                        # `state` folds ESPN's four post words into one
                        # `decided`, which is right for "is this match over"
                        # and wrong for "could a completed match have ended
                        # here".  A straight-sets FINAL and a RETIRED at the
                        # same set count are the same `decided` and the
                        # opposite statement; the board tells them apart by
                        # name (measured 2026-09-13: 612 STATUS_FINAL, 8
                        # STATUS_RETIRED, 4 STATUS_WALKOVER), so the name
                        # travels rather than being re-derived downstream.
                        #
                        # The round rides with it because the DISTANCE is not a
                        # property of the draw: `mens-singles` at a Slam holds
                        # both a best-of-five main draw and a best-of-three
                        # qualifying, and on that same board the split is
                        # exact — 124 of 124 main-draw finals were won in three
                        # sets, 107 of 107 qualifying finals in two.  See
                        # `espn_tennis_anchor.sets_to_win`.
                        "status_name": str(status.get("name") or "") or None,
                        "espn_round": (
                            (competition.get("round") or {}).get("displayName")
                        ),
                        # THE RESULT, CARRIED WITH THE LINK (lane1/064). The
                        # anchor consumer writes `events.home_score` through
                        # this, and it has to come off the SAME read as the
                        # state: a score fetched separately could describe a
                        # different moment of the same match than the status
                        # that authorises writing it.
                        "sides": competition_sides(competition, include_athlete_ids=True),
                    })

    return competitions


#: :data:`PLACEHOLDER_NAMES` through the same fold the join key uses, so the
#: test is against what the comparison actually sees.
_PLACEHOLDER_KEYS = frozenset(normalize_name(name) for name in PLACEHOLDER_NAMES)


def is_placeholder_pairing(names: Iterable[str]) -> bool:
    """Does this competition name a slot rather than two people?

    ``TBD``/``Bye``/``Qualifier``/``Lucky Loser`` are the draw's unfilled
    positions, and 56 of the US Open's 478 singles competitions carried
    ``TBD vs TBD`` on 2026-09-02.  They collide with each other under
    :func:`pair_key` — the ONLY key collision on the board — so an anchor that
    did not refuse them would have 56 events fighting over one slot.
    """
    return any(normalize_name(name) in _PLACEHOLDER_KEYS for name in names)

