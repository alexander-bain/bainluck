"""#1494 — the search RECALL contract, executed against a real Postgres.

Why this file exists
--------------------
LAT-P002 sped up ``/api/events/search`` and was reverted (``f98d8104``) after
3 of 8 sampled production queries came back with ZERO futures. Its own
acceptance criterion 3 — the frozen gold set, no regression from 21/25 — was
listed as **OWED and never run**.

It was never run because nothing in this repo could run it:

* ``tests/integration/test_route_search.py`` uses a mock EMPTY db session, so
  the WHERE clause never executes against data — it pins response *shape*.
* the other ``*_seeded.py`` suites hand ``MagicMock`` rows back through a mocked
  session; again, no SQL runs.
* ``scripts/evals/search_gold_eval.py`` is a *scorer* — it grades results you
  give it. It does not fetch them.

So a whole class of defect — "the predicate silently stopped matching real
rows" — had no guard anywhere, on the p1 search surface. This file is that
guard: real Postgres, real tables, real ``pg_trgm``, real SQL, seeded rows that
MUST come back.

Following the precedent of ``tests/test_calibration_canonical_pg.py``: opt-in on
an env var so it skips where no Postgres exists, and wired into a dedicated CI
job (``search-recall`` in ``.github/workflows/ci.yml``) that provides one. CI is
the environment that runs this — not a dev sandbox.

    SEARCH_TEST_DATABASE_URL=postgresql+asyncpg://postgres@localhost/bl_searchtest \
        python3 -m pytest tests/integration/test_search_recall_contract.py -v

What each case guards
---------------------
The three queries that actually broke in production, plus the recall arms the
re-land changes:

===========================  ==========================================
case                         arm it exercises
===========================  ==========================================
masters winner               multi-term AND over ``FuturesMarket.name``
us recession 2026            name arm with a numeric term
nba champion                 name arm under a LEAGUE token present
nfl mvp                      ``_build_league_ticker_match`` (#993 L2-43)
outcome-only                 ``_outcome_id_match`` subquery
nba (league only)            bare-league arm (``league_only_explicit``)
us recession (both arms)     the LAT-P006 ``UNION`` returns EVERY arm
us recession (control row)   a sub-3-char term still FILTERS
wimbledon                    concept provenance, POSITIVE — LAT-P053
swiatek                      concept provenance, NEGATIVE — LAT-P053
===========================  ==========================================

The last two are not recall cases and are labelled so deliberately. They are the
**behavioural** half of concept provenance (#1846, ruling 041), which lived only
as an ``inspect.getsource`` assertion until LAT-P053 seeded the corpus that lets
the market-derived concept loop produce a row. See ``_CONCEPT_FUTURES_SEEDS``.

``nfl mvp`` and the outcome-only case are the subtle ones: in both, the market
NAME does not contain the whole query, so a predicate change that looks
harmless on name matching alone silently drops them.

NOTE for the re-land (#1494): commit ``2c9f961f`` claims 1c drops the FTS arm
from the WHERE with "IDENTICAL recall on the frozen benchmark". **That claim has
never been tested.** These cases are what test it. (Result: it held — the
re-land preserved recall on 7 of 8 production queries where LAT-P002 lost 3.)

SCOPE LIMIT — read this before quoting a green run
--------------------------------------------------
**This gate proves PREDICATE recall, not production recall.** It seeds a handful
of rows, so every query here is fast and nothing ever hits the request budget.

That is not hypothetical. On the LAT-P005 re-land this gate reported
``SEARCH RECALL 5/5`` and CI went green, while production STILL returned zero
futures for ``us recession 2026`` — that query costs ~23.6s against the real
table and gets dropped at the 20s deadline. **Both results were correct.** The
predicate matches; the query is too slow to finish.

So a green n/n here rules out exactly one failure mode: "the WHERE clause stopped
matching rows it should match". It says nothing about:

* timeout-induced loss, which is a function of real data volume and load;
* ranking or ordering;
* anything about a table larger than the seed.

Catching the timeout class needs a cost bound on the query itself, not a recall
assertion. LAT-P006 delivered that bound as a SQL-SHAPE guard —
``TestFuturesRecallArmsAreUnionedNotOred`` in
``tests/test_search_latency_contract.py`` — rather than as a plan or wall-clock
assertion, precisely because neither is meaningful on a small seed. Do not let a
green run HERE stand in for that; they guard different failure modes.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.skipif(
        not DB_URL,
        reason=(
            "set SEARCH_TEST_DATABASE_URL to run the real-Postgres search recall "
            "contract (CI job `search-recall` provides one)"
        ),
    ),
    pytest.mark.asyncio,
]


#: Every seeded OUTCOME carries a price, and that is load-bearing (#6327).
#:
#: This file's subject is the recall ARMS — name AND-match, numeric term, league
#: ticker, the outcome-id subquery, trigram — and none of them reads a price, so
#: the seeds originally left `current_probability` NULL the same way they leave
#: `volume` and `image_url` NULL: not the subject. #6327 then made the search page
#: WITHDRAW a market whose every outcome is unpriced (it was drawing a ranked
#: ladder of dashes), and an unpriced corpus is not a model of the markets this
#: gate names — "Masters Tournament Winner 2026", "NBA Champion 2026", "Ballon
#: d'Or Winner 2026" are among the most heavily traded questions on the venue.
#: Without this the whole corpus is correctly suppressed and all 21 recall cases
#: report RECALL REGRESSION against a route that is behaving exactly as ruled.
#:
#: So: an artefact of the fixture's focus, corrected — NOT the gate relaxed. The
#: withdrawal rule itself is asserted at the route in
#: `tests/integration/test_route_search_withdraws_unpriced_card_6327.py`, both
#: directions, and at the predicate in
#: `tests/test_search_withdraws_wholly_unpriced_card_6327.py`.
#:
#: One value for every leg on purpose: the rerank sorts on VOLUME (#993's
#: real-interest signal), so a uniform price cannot buy any market an ordering it
#: had not already earned, and every ordering assertion below reads the same as it
#: did when the column was NULL.
_SEED_PRICE = 0.25


# --------------------------------------------------------------------------
# Schema + seed
# --------------------------------------------------------------------------
# `Base.metadata.create_all` rather than `alembic upgrade head`: this gate is
# about the PREDICATE's recall, and the migration chain has its own guard
# (`tests/test_alembic.py`). create_all is derived from the same models the
# route queries, so the columns are identical, and it keeps the CI job fast and
# free of Heroku-release-specific migration behaviour.
#
# `pg_trgm` IS required — the fuzzy fallback uses `similarity()`/`%`, which do
# not exist without the extension. Index presence deliberately is NOT required:
# an index changes plan and speed, never the result set, so recall is
# index-independent by construction.

_FUTURES_SEEDS = [
    # (external_id, name, [outcome names])
    ("kalshi-masters-2026", "Masters Tournament Winner 2026", ["Scottie Scheffler"]),
    ("kalshi-recession-2026", "US Recession in 2026?", ["Yes", "No"]),
    ("kalshi-nbachamp-2026", "NBA Champion 2026", ["Boston Celtics"]),
    # League-ticker recall: "nfl" appears ONLY in the ticker, never in the name.
    ("KXNFLMVP-26", "MVP Winner?", ["Patrick Mahomes"]),
    # Outcome-only recall: the market name contains neither query term.
    ("kalshi-outcome-only", "Award Winner 2026", ["Caitlin Clark"]),
    # LAT-P006: `us recession` must return BOTH arms' rows. This one is reachable
    # ONLY via the outcome arm (the NAME contains neither "us" nor "recession"),
    # while "US Recession in 2026?" above is reachable only via the name arm. One
    # query, two arms, two different markets — so a change that collapses the
    # UNION to a single arm, or to an intersection, fails loudly instead of
    # quietly halving recall.
    ("kalshi-us-gdp", "Q4 GDP print above 3%?", ["US recession averted"]),
    # LAT-P006 control: matches `%recession%` but NOT `%us%`, in name or outcome.
    # It must stay OUT of the `us recession` result. This is what makes the
    # 2-character term's ENFORCEMENT observable — LAT-P006 staged "drop sub-3-char
    # terms from the outcome arm" as a candidate fix, and that candidate would let
    # this row in. The chosen UNION fix does not, and this pins the difference.
    ("kalshi-euro-gdp", "Euro area growth 2026?", ["Recession likely"]),
    # LAT-P013: the apostrophe case. `d'or` is FOUR characters, so LAT-P010's
    # `len(term) < 3` gate admitted it, but pg_trgm splits the pattern on the
    # apostrophe and can extract no trigram from `d` or `or` — so `%d'or%`
    # seq-scanned 3 GB of `futures_outcomes`. Measured 19,171ms / 13,677ms against
    # a 615ms `dora` control of the SAME LENGTH.
    #
    # Reachable via the market NAME, which is the arm the gate KEEPS. This is the
    # row that proves the fix did not buy speed with recall.
    ("kalshi-ballondor-2026", "Ballon d'Or Winner 2026", ["Lamine Yamal"]),
    # LAT-P013: the stated cost. Its NAME contains no apostrophe form at all, so
    # it is reachable ONLY through the outcome arm — the arm the gate drops for a
    # single no-trigram term. Pinned below as a DELIBERATE trade, not an accident.
    # Two outcomes on purpose: the multi-term outcome arm requires EACH term to
    # match SOME outcome of the market, so `award d'or` needs one outcome carrying
    # "award" and one carrying "d'Or". With a single outcome the multi-term case
    # would fail for a reason that has nothing to do with what it is testing.
    ("kalshi-france-award", "France Football Award 2026",
     ["Winner of the d'Or", "Award vacated"]),
    # ---- #4572: an interior substring must not outrank a real prefix. --------
    #
    # `yank` reaches BOTH of these rows and reaches them the SAME way, which is
    # the whole point: neither passes the word test, because `Yankees` stems to
    # `yanke` and the query's lexeme is `yank`. So both are tier 2 with
    # `ts_rank_cd` 0.0 and — before the fix — the page is decided by
    # `market_tier`, `volume`, `updated_at` and finally `id`.
    #
    # 🔴 SEED ORDER IS LOAD-BEARING AND MUST NOT BE "TIDIED". The ITF row is
    # listed FIRST so it takes the LOWER id, and the pre-fix ORDER BY's last key
    # is `FuturesMarket.id ASC`. That is what makes the guard RED without the
    # ranking change instead of passing on a coin-flip: with these two rows the
    # wrong answer is the DETERMINISTIC one. Swap them and the test goes green
    # against a broken ranker.
    #
    # Volume is left unset on both on purpose. `_rerank_search_futures` classes
    # both as name-matches (its `_name_match` is a plain Python substring test,
    # so "Ma*yank*" counts) and sorts that bucket by volume — a stable sort, so
    # with equal volumes the SQL order is what survives to the payload. Give one
    # of them a volume and this stops testing the ORDER BY at all.
    #
    # Transcribed from the production reading in #4572 (2026-09-10 01:35Z), where
    # the ITF row held slot 0 and the Yankees' own game held slot 3.
    ("kalshi-itf-hurghada-m15", "M15 Hurghada: Mayank Sharma vs Luis Klaus",
     ["Mayank Sharma", "Luis Klaus"]),
    ("kalshi-rockies-yankees-f5", "Colorado Rockies vs. New York Yankees - First 5 Innings Winner",
     ["New York Yankees", "Colorado Rockies"]),
    # ---- #8689: a fragment term matches at the START of a word. -------------
    #
    # `us open` reaches all three through the name arm's substring ILIKE: the
    # real US Open, "Ven*us*" and "*Aus*tralian". `us` has no trigram, so it never
    # word-votes (LAT-P037), and it is a stopword, so `ts_rank_cd` ties every
    # name carrying "Open". Transcribed from production 2026-09-25 19:12Z, where
    # the Chengdu row held slot 2 and the Australian Open slot 3 of `us open`.
    # Outcomes carry neither "open" nor both terms, so only the NAME arm can
    # admit these rows — the arm the fix changes.
    ("kalshi-usopen-mens-2027", "2027 US Open Men's Singles Winner", ["Carlos Alcaraz"]),
    ("polymarket-chengdu-dbl-8689", "Chengdu Open (Doubles): Peers/Venus vs Johnson/Zielinski",
     ["Peers/Venus", "Johnson/Zielinski"]),
    ("kalshi-ausopen-mens-8689", "Australian Open Men's Singles Winner", ["Jannik Sinner"]),
    # ---- #9646: a short term counts only beside a long one, in ONE outcome. ---
    #
    # Transcribed from production 2026-09-29, `cy young`: the halftime board was
    # reached by `cy` in Miley Cyrus and `young` in Young Thug. Its name carries
    # neither term, so only the OUTCOME arm can admit it — the arm the fix changes.
    ("kalshi-halftime-9646", "NFL Championship Halftime Show: Performers",
     ["Miley Cyrus", "Young Thug"]),
    # The control that must survive: both terms in ONE outcome, name holds neither.
    ("kalshi-ohtani-awards-9646", "Shohei Ohtani season honors",
     ["Wins Cy Young", "Wins MVP"]),
    # Two LONG terms in two outcomes keep reaching the board that holds both.
    ("kalshi-first-visit-9646", "Who visits the White House first?",
     ["Volodymyr Zelenskyy", "Vladimir Putin"]),
    # `award d'or` in ONE outcome: the multi-term no-trigram arm still serves it.
    ("kalshi-golden-ball-9646", "Golden Ball 2026", ["Award of the d'Or"]),
    # ---- #10163: two LONG terms split across outcomes must be whole words. -----
    #
    # Transcribed from production 2026-10-02, `wild card`: the college board was
    # reached by `wild` in Kentucky Wildcats and `card` in Louisville Cardinals.
    # Its name carries neither term, so only the OUTCOME arm can admit it.
    ("kalshi-ncaab-title-10163", "NCAAB Men's Basketball Title 2027",
     ["Kentucky Wildcats", "Louisville Cardinals"]),
    # The control that must survive: both terms inside ONE outcome, by substring.
    ("polymarket-r6-major-10163", "Rainbow Six Major: Grand Final",
     ["Wildcard Gaming", "M80"]),
    # ---- #10175: a phrase that names a market does not split across outcomes. --
    #
    # Transcribed from production 2026-10-02, `world series`: the Netflix board
    # was reached by `world` and `series`, each a WHOLE word in its own outcome,
    # so #10163's rule passed it. The MLB board's NAME holds the phrase, and that
    # is what turns the split reading off.
    ("polymarket-netflix-top-10175", "What will be the top US Netflix show this week?",
     ["A Different World: Season 1", "East of Eden: Limited Series"]),
    ("kalshi-mlb-ws-10175", "MLB World Series Champion 2026", ["Los Angeles Dodgers"]),
]

# LAT-P053 Item 5 — the seeded futures corpus, carried FIVE times and ruled into
# CI by Alex on 2026-08-14: *"a corpus carried five times is either an instrument
# or clutter, and it just got called an instrument."*
#
# What it unlocks that `_FUTURES_SEEDS` cannot: the market-derived **event-concept
# loop** (`events.py:3483`). That loop only mints a row when the market's
# `llm_sport_category` is in `_EVENT_CONCEPT_DOMAINS` AND its name is a
# winner-field, and no row above satisfies either condition — so every assertion
# about concept provenance has, until now, been a source assertion.
#
# `TestEveryConceptCallSiteIsRouted` in `tests/test_search_scorer_wiring.py` says
# so in its own docstring: *"The behavioural version needs the market-derived
# concept loop to produce a row, which needs a seeded futures corpus with outcomes
# and sports; that belongs to the real-Postgres contract suite and is recorded as
# owed."* This is that corpus. The source guard stays — it catches a fourth
# unrouted call site, which behaviour cannot — but it is no longer the only
# instrument.
#
# One market is enough, because the property under test is a per-ROW decision and
# the two directions are two QUERIES against the same row:
#
#   "wimbledon" — the query names the concept  -> not derived -> ranks -> present
#   "swiatek"   — reaches the same market by its OUTCOME only, so the query does
#                 NOT name the concept -> derived -> UNRANKABLE -> absent, while
#                 the market itself still comes back
#
# Verified against the real predicates before being encoded (not assumed):
# `is_winner_market("2026 Wimbledon Winner")` is True, `clean_slug` gives
# `2026-wimbledon-winner`, the label strips to "2026 Wimbledon", and
# `_query_names_concept` returns True for "wimbledon" / False for "swiatek".
# Tennis deliberately, not awards: no `_detect_query_*` resolver fires on
# "wimbledon", so the upsert path cannot clear `_derived` behind the loop's back
# and make the positive case pass for the wrong reason. ("us open" would have —
# it is also a golf major.)
_CONCEPT_FUTURES_SEEDS = [
    # (external_id, name, llm_sport_category, [outcome names])
    ("kalshi-wimbledon-2026", "2026 Wimbledon Winner", "tennis", ["Iga Swiatek"]),
]


# --------------------------------------------------------------------------
# #4723 — the /typeahead POOL, which is a different thing from /search's page
# --------------------------------------------------------------------------
#
# These rows exist to make the POOL CUT decide the answer, because that is the
# only state in which the defect is reachable. `_TYPEAHEAD_FUTURES_POOL` is 20
# and `_rerank_search_futures` runs AFTER it, so with a handful of candidates
# the reranker decides everything and the ORDER BY under test is invisible. A
# seed of five markets would go green against the very code that shipped the
# defect. So the collision classes are seeded 22 deep, on purpose.
#
# Production, `GET /api/events/typeahead?q=nfl`, 2026-09-10 08:45Z: 18 of the 20
# pool slots were i-**nfl**-ation markets and the dropdown offered four of them,
# while 181 genuine NFL futures sat below the cut (open markets whose NAME
# whole-lexeme-matches `nfl`, counted on production the same morning).
#
# THE THREE CLASSES, and each one is load-bearing:
#
#   name                       word   prefix   tier  volume   what it proves
#   -----------------------------------------------------------------------
#   NFL Playoff Qualifiers…    yes    yes        5      900   the answer
#   NFLX closing value…        no     yes        1    100..   prefix ALONE is
#                                                             not enough
#   How high will inflation…   no     no         1  10000..   the filed defect
#
# The tier/volume shape is what makes the test DISCRIMINATE rather than merely
# pass. The answer is the WORST row by both priors — tier 5, and out-traded 11x
# — so it can only reach the pool on a query-relevance key:
#
#   tier, volume (live before #4723)  -> 20 inflation rows.       answer absent
#   prefix, tier, volume (#4723 as    -> 20 NFLX rows (tier 1).   answer absent
#     filed: one key)
#   word, prefix, tier, volume        -> answer at slot 0.        PASSES
#
# The middle line is the measurement that changed the fix. On production `fed`
# (73 log hits) the one-key form is WORSE THAN LIVE — `fed:*` prefixes `feder`,
# so slots 0-3 become "Next German federal election winner?" / "Brazil Federal
# District Governor winner?", the Con-fed-eration class `_expanded_tsquery`
# documents. NFLX is that class made reproducible: a genuine prefix that is not
# the answer.
#
# Names are checked against every other query this file asserts on, so the rows
# join no other candidate set: none contains `re`, `us`, `nba`, `mvp`, `fed`,
# `sun`, `yank`, `laker`, `celtic`, `masters`, `clark` or `d'or`.
_TYPEAHEAD_POOL_DEPTH = 22
_TYPEAHEAD_POOL_ANSWER = "NFL Playoff Qualifiers 2027"


def _typeahead_pool_seeds():
    """(external_id, name, market_tier, volume) for the #4723 pool cases."""
    rows = [
        ("kalshi-nfl-playoff-qual-2027", _TYPEAHEAD_POOL_ANSWER, 5, 900),
        # The RECALL control, copied from the production dropdown rather than
        # invented: `pats` reaches this row by interior substring only — no
        # whole-word arm and no prefix arm touches it — so it is exactly the
        # row that vanishes if the #4723 keys ever become a filter.
        ("kalshi-korpatsch-doubles", "Doubles: Huergo/Korpatsch vs Chan/Joint", 5, 3),
    ]
    for i in range(_TYPEAHEAD_POOL_DEPTH):
        rows.append(
            (f"kalshi-nflx-{i}", f"NFLX closing value above ${i}00?", 1, 100 + i)
        )
        rows.append(
            (
                f"kalshi-inflation-{i}",
                f"How high will inflation go by month {i}?",
                1,
                10000 + i,
            )
        )
    return rows


# #4728 — (external_id, name, llm_sport_category) for the team-nickname arm.
#
# Copied from production 2026-09-10, not invented. The pair is the whole point:
# both names carry the word "Patriots", and ONLY the sport category tells the New
# England Patriots apart from the Caribbean Premier League side. Of 53 open
# `%patriot%` markets that morning, 31 were New England's and 15 of the rest were
# St. Kitts and Nevis — so the cricket row is not a hypothetical, it is the
# majority of what an unscoped alias would serve a Patriots fan.
_NICKNAME_SEEDS = [
    ("kalshi-nickname-nfl-pats", "Jets vs. Patriots", "football"),
    (
        "kalshi-nickname-cpl-pats",
        "Caribbean Premier League: Barbados Tridents vs "
        "St. Kitts and Nevis Patriots",
        "cricket",
    ),
    ("kalshi-nickname-mls-revs", "Chicago Fire FC vs. New England Revolution", "soccer"),
]

#: Outcome names for the nickname seeds, chosen so the outcome arm stays mute.
#:
#: Every other seed in this file is priced (#6327); these were the last name-only
#: rows a /search test asserts on, and #3412's withdrawal made that shortcut fatal
#: to them. They cannot simply be named "Patriots"/"Revolution" — the outcome-name
#: arm would then answer `pats` and `revs`, the nickname arm under test would stop
#: being the only thing that can reach these rows, and
#: `test_the_nickname_arm_does_not_fan_out_across_sports` would be satisfied by a
#: route that had lost the alias entirely.
#:
#: "Home" and "Away" contain none of `pat`, `patriot`, `rev`, `nba champion`, nor
#: any token in the file-wide exclusion list. They are also the two words a real
#: two-sided fixture market actually uses, so the corpus got more realistic, not
#: less. One price for both legs, for the reason stated at `_SEED_PRICE`.
_NICKNAME_OUTCOMES = ("Home", "Away")


async def _seed(session):
    from app.models.models import Event, FuturesMarket, FuturesOutcome, Sport, Team

    nba = Sport(key="basketball_nba", name="NBA")
    golf = Sport(key="golf_pga", name="PGA")
    session.add_all([nba, golf])
    await session.flush()

    # One NBA event so the league-only query has something to find.
    session.add(
        Event(
            sport_id=nba.id,
            home_team_name="Boston Celtics",
            away_team_name="Los Angeles Lakers",
            commence_time=datetime.now(timezone.utc) + timedelta(days=2),
            status="scheduled",
        )
    )

    # LAT-P034/#1732: the events bucket's word-boundary rule is a RECALL change
    # decided entirely by Postgres text semantics — `to_tsvector` tokenisation and
    # English stemming. Neither can be mocked, and until now this gate had exactly
    # ONE event assertion in the file (the bare-league query), so an event-recall
    # regression had nowhere to fail. These four rows are the smallest seed that
    # separates the classes the rule must tell apart:
    #
    #   Federico Coria  — the query `fed` is a word PREFIX. Must NOT match.
    #   Boston Celtics  — `celtics` is the whole word. Must match.
    #   LA Lakers       — `laker` matches only because English stemming folds
    #                     Lakers -> laker. If the config ever stops being
    #                     'english', the singular/plural class silently dies and
    #                     this is the only test that would notice.
    #   Sunrisers Leeds — `sun` is a prefix of Sunrisers. Must NOT match, and it
    #                     must not take Connecticut Sun down with it.
    # The did-you-mean fallback resolves its correction against `teams`, and this
    # file seeded no team at all — so the fallback could never fire here and the
    # POSITIVE direction of LAT-P034's guard ("a query that genuinely matches
    # nothing still gets its correction") had nothing to assert against.
    #
    # `similarity('Boston Celtics', 'celtcs')` = **0.294**, measured on production
    # rather than guessed, against the 0.25 threshold the route pins with
    # `SET LOCAL pg_trgm.similarity_threshold`. The margin is real but thin: if
    # this team's NAME changes, re-measure instead of assuming the test still
    # exercises the path. #12290 now handles `celtcs` directly; the generic
    # fallback controls use the uncurated `celticcs` spelling instead.
    session.add(Team(sport_id=nba.id, name="Boston Celtics", abbreviation="BOS"))

    # LAT-P046 — the POOL specimen, transcribed from production 2026-08-13.
    #
    # `bruins` matches 9 team rows there, and the three that sort FIRST
    # alphabetically are three sport-variants of one school (Belmont), so the
    # `ORDER BY Team.name LIMIT 3` pool never fetched Boston Bruins and the
    # name-dedup then collapsed those three rows into ONE candidate. The scorer
    # cannot promote a row the query did not return, which is why this is a
    # recall test and not a ranking one — and why it lives in the only file that
    # runs the SQL.
    #
    # Four rows is the smallest seed that reproduces it: three non-prominent
    # duplicates that sort before the wanted row, and the wanted row.
    nhl = Sport(key="icehockey_nhl", name="NHL")
    ncaab = Sport(key="basketball_ncaab", name="NCAAB")
    wncaab = Sport(key="basketball_wncaab", name="WNCAAB")
    ncaa_bb = Sport(key="baseball_ncaa", name="NCAA Baseball")
    session.add_all([nhl, ncaab, wncaab, ncaa_bb])
    await session.flush()
    for _sport in (ncaab, wncaab, ncaa_bb):
        session.add(Team(sport_id=_sport.id, name="Belmont Bruins", abbreviation="BEL"))
    session.add(Team(sport_id=nhl.id, name="Boston Bruins", abbreviation="BOS"))

    for home, away in [
        ("Federico Coria", "Vitaliy Sachko"),
        ("Connecticut Sun", "Sunrisers Leeds"),
    ]:
        session.add(
            Event(
                sport_id=golf.id,
                home_team_name=home,
                away_team_name=away,
                commence_time=datetime.now(timezone.utc) + timedelta(days=2),
                status="scheduled",
            )
        )

    # #4809 — the GAME-CARD half of the nickname alias. Transcribed from
    # production 2026-09-10, the morning after #4728 went live, when `?q=pats`
    # answered with the right TEAM and the right MARKETS and **zero games**.
    #
    # Three rows, and each one is load-bearing:
    #
    #   New England Patriots  the recall target. `pats` must reach it.
    #   St Kitts & Nevis      a real Caribbean Premier League cricket side and a
    #     Patriots            genuine WHOLE-WORD match on the token `Patriots`.
    #                         `pats` must NOT reach it; the literal query
    #                         `patriots` still must, or the alias has become a
    #                         filter. On the EVENT rail this fan-out is sharper
    #                         than on the futures rail: event team names are the
    #                         same words the venue prints.
    #   UTEP Miners           the `niners` specimen. NO 49ers event is seeded on
    #                         purpose, so the nickname arm finds nothing and the
    #                         query falls to the trigram "did you mean" — which
    #                         in production corrected `niners` to `UTEP Miners`
    #                         and served two college football games inside a
    #                         response whose markets were all correctly the 49ers.
    nfl = Sport(key="americanfootball_nfl", name="NFL")
    cricket = Sport(key="cricket_cpl", name="Caribbean Premier League")
    ncaaf = Sport(key="americanfootball_ncaaf", name="NCAA Football")
    session.add_all([nfl, cricket, ncaaf])
    await session.flush()

    for sport_row, home, away in [
        (nfl, "New England Patriots", "New York Jets"),
        (cricket, "Barbados Tridents", "St Kitts & Nevis Patriots"),
        (ncaaf, "UTEP Miners", "Texas Southern Tigers"),
    ]:
        session.add(
            Event(
                sport_id=sport_row.id,
                home_team_name=home,
                away_team_name=away,
                commence_time=datetime.now(timezone.utc) + timedelta(days=2),
                status="scheduled",
            )
        )

    # The fallback resolves its correction against `teams`, so the Miners need a
    # team row for the `niners` path to be reachable at all — without it the
    # suppression test would pass vacuously. The fallback is proven ALIVE in this
    # fixture by the uncurated `celticcs` -> Boston Celtics correction below.
    session.add(Team(sport_id=ncaaf.id, name="UTEP Miners", abbreviation="UTEP"))

    # #8250 — the reported pair, verbatim names. For `red socks`, plain
    # `similarity` puts Red Star first (0.357 vs 0.316) and `word_similarity` puts
    # Boston Red Sox first (0.600 vs 0.500) — measured on local Postgres, same
    # numbers #8155 measured on production. Without both rows the twin-agreement
    # guard below cannot tell the two orderings apart.
    mlb = Sport(key="baseball_mlb", name="MLB")
    serbia = Sport(key="soccer_serbia_superliga", name="Serbian SuperLiga")
    session.add_all([mlb, serbia])
    await session.flush()
    session.add(Team(sport_id=mlb.id, name="Boston Red Sox", abbreviation="BOS"))
    session.add(Team(sport_id=serbia.id, name="Red Star", abbreviation="CZV"))

    for external_id, name, outcomes in _FUTURES_SEEDS:
        market = FuturesMarket(
            source="kalshi",
            external_id=external_id,
            name=name,
            status="open",
            # Must be in the future: the route filters
            # `resolution_date IS NULL OR resolution_date >= now()`.
            resolution_date=datetime.now(timezone.utc) + timedelta(days=90),
        )
        session.add(market)
        await session.flush()
        for outcome_name in outcomes:
            session.add(
                FuturesOutcome(
                    market_id=market.id,
                    external_id=f"{external_id}:{outcome_name}",
                    name=outcome_name,
                    current_probability=_SEED_PRICE,
                )
            )

    # LAT-P053 Item 5: the concept corpus. Same shape, plus the one column the
    # concept loop reads and the loop above never sets.
    for external_id, name, category, outcomes in _CONCEPT_FUTURES_SEEDS:
        market = FuturesMarket(
            source="kalshi",
            external_id=external_id,
            name=name,
            status="open",
            llm_sport_category=category,
            resolution_date=datetime.now(timezone.utc) + timedelta(days=90),
        )
        session.add(market)
        await session.flush()
        for outcome_name in outcomes:
            session.add(
                FuturesOutcome(
                    market_id=market.id,
                    external_id=f"{external_id}:{outcome_name}",
                    name=outcome_name,
                    current_probability=_SEED_PRICE,
                )
            )

    # #4723: the pool-cut corpus. No outcomes — these rows are reached by NAME,
    # and an outcome would put them in a second arm and blur what is being read.
    for external_id, name, market_tier, volume in _typeahead_pool_seeds():
        session.add(
            FuturesMarket(
                source="kalshi",
                external_id=external_id,
                name=name,
                status="open",
                market_tier=market_tier,
                volume=volume,
                resolution_date=datetime.now(timezone.utc) + timedelta(days=90),
            )
        )

    # #4728: the nickname corpus. PRICED, with deliberately inert outcome names
    # — the same correction #6327 made to the main corpus above, for the same
    # reason and with the confound answered rather than dodged (#3412).
    #
    # These rows were name-only because "an outcome would let a second arm
    # answer", which is a real hazard and is NOT what omitting the price
    # protected against: the hazard is the outcome NAME joining the candidate
    # set, not the price column existing. #3412 made /search withdraw a market
    # holding no outcome rows at all, so a name-only seed is no longer a model
    # of the markets this gate names — "Jets vs. Patriots" is an ordinary NFL
    # fixture, and without this every nickname case reports a RECALL REGRESSION
    # against a route behaving exactly as ruled.
    #
    # `_NICKNAME_OUTCOMES` is the confound's actual answer: two names that
    # appear in NO query this file asserts on (checked against `pats`,
    # `patriots`, `revs`, `nba champion` and the file-wide list at
    # `_typeahead_pool_seeds` — `re`, `us`, `nba`, `mvp`, `fed`, `sun`, `yank`,
    # `laker`, `celtic`, `masters`, `clark`, `d'or`). So the outcome-name arm
    # still cannot answer any of them and the nickname arm remains the only
    # thing that can reach these rows — which is the whole subject.
    #
    # The POOL seeds above stay name-only and unpriced: #3412 deliberately does
    # not filter the typeahead, so nothing suppresses them. See the note at
    # `typeahead_search`'s futures pool.
    for external_id, name, category in _NICKNAME_SEEDS:
        market = FuturesMarket(
            source="kalshi",
            external_id=external_id,
            name=name,
            status="open",
            llm_sport_category=category,
            resolution_date=datetime.now(timezone.utc) + timedelta(days=90),
        )
        session.add(market)
        await session.flush()
        for outcome_name in _NICKNAME_OUTCOMES:
            session.add(
                FuturesOutcome(
                    market_id=market.id,
                    external_id=f"{external_id}:{outcome_name}",
                    name=outcome_name,
                    current_probability=_SEED_PRICE,
                )
            )

    await session.commit()


@pytest.fixture
async def seeded_db():
    """A real Postgres with the real schema and the seed rows above.

    Function-scoped deliberately. ``pytest.ini`` leaves
    ``asyncio_default_fixture_loop_scope`` unset, so a module-scoped async
    fixture would outlive the function-scoped event loop that created its
    engine and fail on a closed loop. Re-seeding five markets per test is
    cheap, and it buys full isolation between cases.
    """
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models.models  # noqa: F401  — registers every table on Base
    from app.services.database import Base

    engine = create_async_engine(DB_URL)
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        await _seed(session)

    yield engine, maker

    await engine.dispose()


@pytest.fixture
async def search(seeded_db):
    """Call the REAL route through the app, against the REAL database."""
    from httpx import ASGITransport, AsyncClient

    from app.dependencies.auth import get_optional_user
    from app.main import app
    from app.services.database import get_db, get_db_rw

    _engine, maker = seeded_db

    async def _override():
        async with maker() as session:
            yield session

    app.dependency_overrides[get_db] = _override
    app.dependency_overrides[get_db_rw] = _override
    app.dependency_overrides[get_optional_user] = lambda: None

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:

        async def _do(q: str, **params) -> dict:
            resp = await client.get("/api/events/search", params={"q": q, **params})
            assert resp.status_code == 200, f"{q!r} -> HTTP {resp.status_code}"
            return resp.json()

        yield _do

    app.dependency_overrides.clear()


@pytest.fixture
async def typeahead(seeded_db):
    """LAT-P007: the same real-Postgres treatment for `/typeahead`.

    Nothing in this repo exercised typeahead recall against real rows, so its
    predicate could be changed freely and silently. It is the surface that fires
    on every keystroke, so it deserves the guard more than `/search` does, not
    less.

    Redis is patched out: `typeahead_search` reads a cache before touching the
    database, and a hit would make every assertion here test Redis instead of the
    predicate.
    """
    from unittest.mock import patch

    from httpx import ASGITransport, AsyncClient

    from app.main import app
    from app.services.database import get_db, get_db_rw

    _engine, maker = seeded_db

    async def _override():
        async with maker() as session:
            yield session

    app.dependency_overrides[get_db] = _override
    app.dependency_overrides[get_db_rw] = _override

    with patch("app.tasks.redis_state.get_redis_client", side_effect=RuntimeError("no redis")):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:

            async def _do(q: str) -> dict:
                resp = await client.get("/api/events/typeahead", params={"q": q})
                assert resp.status_code == 200, f"{q!r} -> HTTP {resp.status_code}"
                return resp.json()

            yield _do

    app.dependency_overrides.clear()


def _typeahead_texts(payload) -> list[str]:
    items = payload.get("suggestions", payload) if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        return []
    return [str(i.get("text") or i.get("name") or "") for i in items if isinstance(i, dict)]


@pytest.fixture
async def team_first_rows(seeded_db):
    """#12290 resolves curated names with no alternate-name backfill."""
    from sqlalchemy import select

    from app.models.models import Sport, Team

    _engine, maker = seeded_db
    async with maker() as session:
        nfl = (await session.execute(
            select(Sport).where(Sport.key == "americanfootball_nfl")
        )).scalar_one()
        cricket = (await session.execute(
            select(Sport).where(Sport.key == "cricket_cpl")
        )).scalar_one()
        mlb = (await session.execute(
            select(Sport).where(Sport.key == "baseball_mlb")
        )).scalar_one()
        nhl = (await session.execute(
            select(Sport).where(Sport.key == "icehockey_nhl")
        )).scalar_one()
        session.add_all([
            Team(sport_id=nfl.id, name="Kansas City Chiefs", abbreviation="KC"),
            Team(sport_id=nfl.id, name="New England Patriots", abbreviation="NE"),
            Team(sport_id=nfl.id, name="San Francisco 49ers", abbreviation="SF"),
            Team(sport_id=cricket.id, name="St Kitts and Nevis Patriots", abbreviation="SKN"),
            Team(sport_id=mlb.id, name="New York Yankees", abbreviation="NYY"),
            Team(sport_id=nhl.id, name="Toronto Maple Leafs", abbreviation="TOR"),
        ])
        await session.commit()


@pytest.mark.parametrize("surface", ["search", "typeahead"])
@pytest.mark.parametrize("query,expected", [
    ("chiefs", "Kansas City Chiefs"),
    ("patroits", "New England Patriots"),
    ("niners", "San Francisco 49ers"),
    ("celtcs", "Boston Celtics"),
    ("pinstripes", "New York Yankees"),
    ("maple laefs", "Toronto Maple Leafs"),
])
async def test_team_name_query_carries_its_owned_name_to_the_reader(
    team_first_rows, search, typeahead, surface, query, expected
):
    payload = await (search if surface == "search" else typeahead)(query)
    teams = payload["teams"] if surface == "search" else [
        row for row in payload["suggestions"] if row.get("type") == "team"
    ]
    assert teams, payload
    name_key = "name" if surface == "search" else "text"
    assert teams[0][name_key] == expected
    assert teams[0]["query_names_team"] is True
    assert all("_aliases" not in row for row in teams)
    assert payload.get("did_you_mean") is None
    assert not any(row[name_key] == "St Kitts and Nevis Patriots" for row in teams)
    if query == "patroits" and surface == "search":
        pairings = _event_pairings(payload)
        assert any("New England Patriots" in pairing for pairing in pairings)
        assert not any("St Kitts" in pairing for pairing in pairings)


def _futures_names(payload: dict) -> list[str]:
    return [f.get("name") or f.get("market_name") for f in payload.get("futures", [])]


# --------------------------------------------------------------------------
# The contract
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "query,must_find",
    [
        # The three that actually returned ZERO futures in production.
        ("masters winner", "Masters Tournament Winner 2026"),
        ("us recession 2026", "US Recession in 2026?"),
        ("nba champion", "NBA Champion 2026"),
        # Name contains no "nfl" — reachable ONLY via the ticker prefix arm.
        ("nfl mvp", "MVP Winner?"),
        # LAT-P013: the multi-term apostrophe query, untouched by this queue's
        # gate (which is single-term only) and therefore a pure regression guard.
        ("ballon d'or", "Ballon d'Or Winner 2026"),
        # LAT-P013: the SINGLE-term no-trigram query — the one that measured
        # 19,171ms. The gate drops only its OUTCOME arm; the NAME arm must still
        # answer, or the fix has traded a slow answer for no answer.
        ("d'or", "Ballon d'Or Winner 2026"),
    ],
)
async def test_query_returns_its_market(search, query, must_find):
    names = _futures_names(await search(query))
    assert must_find in names, (
        f"RECALL REGRESSION: {query!r} returned {names!r}, missing {must_find!r}. "
        "A query that returns HTTP 200 with the right answer absent is worse "
        "than a slow one — this is the exact shape that reverted LAT-P002."
    )


async def test_outcome_only_recall(search):
    """The market NAME contains neither term; only an OUTCOME name matches.

    Guards `_outcome_id_match`. A predicate change that keeps name matching
    working drops this silently.
    """
    names = _futures_names(await search("caitlin clark"))
    assert "Award Winner 2026" in names, (
        f"outcome-only recall lost: got {names!r}"
    )


async def test_union_returns_rows_from_every_recall_arm(search):
    """LAT-P006: the recall arms are UNIONed, so one query returns BOTH arms.

    `us recession` reaches "US Recession in 2026?" only through the NAME arm and
    "Q4 GDP print above 3%?" only through the OUTCOME arm. Both must come back.

    This is the guard for the shape LAT-P006 shipped. Combining the arms with a
    top-level `OR` timed out in production (>10s; the live request measured
    23.57s and returned zero futures for a market that exists), so they are now
    combined with `UNION` — set-identical, 437ms. The failure mode a UNION
    introduces that an OR cannot is collapsing to ONE arm, or to an INTERSECT.
    Either halves recall while every single-arm test in this file still passes.
    """
    names = _futures_names(await search("us recession"))
    assert "US Recession in 2026?" in names, (
        f"NAME-arm row lost from the union: got {names!r}"
    )
    assert "Q4 GDP print above 3%?" in names, (
        f"OUTCOME-arm row lost from the union: got {names!r}. The arms are being "
        "intersected or one arm was dropped — a UNION must return both."
    )


async def test_short_term_is_still_enforced_in_the_outcome_arm(search):
    """A sub-3-character term still FILTERS; it was not dropped to buy speed.

    `%us%` is a 2-char infix pattern, unservable by a pg_trgm GIN, and it seq-scans
    3 GB of `futures_outcomes` in production (6,865ms for 64,200 rows — where the
    3-char control `%ing%` returns MORE rows in 1,171ms). The tempting fix is to
    drop such terms from the outcome arm. LAT-P006 measured that the term is not
    the driver — the top-level OR is — and fixed the OR instead, so the term keeps
    its meaning.

    "Euro area growth 2026?" matches `%recession%` (outcome "Recession likely")
    but nothing matches `%us%`. If it starts appearing for `us recession`, a short
    term has been silently dropped and the query now means something else.
    """
    names = _futures_names(await search("us recession"))
    assert "Euro area growth 2026?" not in names, (
        f"the 2-char term `us` stopped filtering: got {names!r}. Dropping "
        "sub-3-char terms widens the query — that is a precision regression, not "
        "an optimisation."
    )


async def test_the_outcome_arm_trade_for_a_no_trigram_single_term_is_deliberate(search):
    """LAT-P013's stated cost, pinned so it is a decision and not an accident.

    For a SINGLE term that yields no pg_trgm trigram (`d'or`, `u.s.`, `a.i.`), the
    outcome arm is dropped and only the market NAME arm runs. "France Football
    Award 2026" is reachable only through its outcome ("Winner of the d'Or"), so
    it does not come back for `d'or`.

    Why that is the right trade, in production numbers rather than in principle:
    the arm being dropped is what made this query cost 13.7-19.2s, and at that
    cost it does not reliably return anything at all. Of two production samples on
    2026-08-09, one came back `degraded: [futures, teams]` — HTTP 200 with ZERO
    futures, gotcha #53's shape. So the real before/after is not "outcome recall
    vs none", it is "an intermittently empty answer in 19s" vs "the name matches,
    every time, in well under a second".

    NOTE this is a WEAKER justification than LAT-P010 had for `re`/`la`, and it is
    recorded as weaker rather than borrowed. There, 0 of 10 visible futures came
    from the outcome arm because thousands of name matches outranked it. Here name
    matches are few, so an outcome-only row COULD have reached the page. If this
    trade ever needs undoing, the fix is a servable outcome predicate for
    punctuation-split terms, not widening the gate back.
    """
    names = _futures_names(await search("d'or"))
    assert "France Football Award 2026" not in names, (
        f"got {names!r} — the outcome arm is running for a no-trigram single "
        "term again, which is the 19s seq scan LAT-P013 removed"
    )


async def test_a_multi_term_query_keeps_its_no_trigram_outcome_arm(search):
    """The gate is single-term ONLY, and that scoping is measured, not assumed.

    `ballon or` — an explicit 2-char token inside a multi-term AND — measured 85ms
    in production against a 36ms control, because the ANDed arms let the selective
    term drive. The multi-term path has no defect to fix, and LAT-P006 pins that a
    short term must still FILTER there.

    So "Golden Ball 2026", unreachable for the single term `d'or`, IS reachable
    for `award d'or`, where `award` seeds and `d'or` filters.

    #9646 moved the row this pins. "France Football Award 2026" carries `Award`
    and `d'Or` in DIFFERENT outcomes, the `cy young` scatter shape, and a short
    term now counts only in the same outcome as a long one; see
    `test_a_short_term_in_another_outcome_no_longer_attests`.
    """
    names = _futures_names(await search("award d'or"))
    assert "Golden Ball 2026" in names, (
        f"got {names!r} — the single-term gate has leaked into the multi-term "
        "branch and is dropping outcome recall it must not touch"
    )


async def test_a_short_term_in_another_outcome_no_longer_attests(search):
    """#9646: `cy young` served the halftime show through Miley Cyrus + Young Thug.

    Neither name carries both words, so the board is refused, while "Shohei Ohtani
    season honors" (one outcome, "Wins Cy Young") is kept. The named cost rides
    the same rule: `award d'or` no longer reaches "France Football Award 2026",
    whose `d'Or` sits in a different outcome from its `Award`.
    """
    names = _futures_names(await search("cy young"))
    assert "NFL Championship Halftime Show: Performers" not in names, (
        f"got {names!r} — `cy` and `young` matched two different outcomes again"
    )
    assert "Shohei Ohtani season honors" in names, (
        f"got {names!r} — the same-outcome control was dropped with the scatter"
    )
    assert "France Football Award 2026" not in _futures_names(
        await search("award d'or")
    )


async def test_two_long_terms_still_reach_a_board_across_its_outcomes(search):
    """#9646 binds only the SHORT term. A board holding both names the reader
    typed, each in its own outcome, keeps its outcome recall."""
    names = _futures_names(await search("zelenskyy putin"))
    assert "Who visits the White House first?" in names, (
        f"got {names!r} — the #9646 anchor leaked onto long terms"
    )


async def test_two_long_terms_inside_two_longer_words_no_longer_attest(search):
    """#10163: `wild card` served the NCAAB board through Wild·cats + Card·inals.

    Split across outcomes, each term must be a WHOLE word in its outcome
    (`zelenskyy putin` above still passes). One outcome holding every term keeps
    the substring match, so "Wildcard Gaming" still reaches its board.
    """
    names = _futures_names(await search("wild card"))
    assert "NCAAB Men's Basketball Title 2027" not in names, (
        f"got {names!r} — `wild` and `card` matched inside two different outcomes again"
    )
    assert "Rainbow Six Major: Grand Final" in names, (
        f"got {names!r} — the one-outcome substring control was dropped with the scatter"
    )


async def test_a_phrase_that_names_a_market_does_not_split_across_outcomes(search):
    """#10175: `world series` served a Netflix board through "A Different World"
    + "Limited Series", two whole words in two outcomes. A market NAME holds the
    phrase, so the split reading is off and the board is refused, while the board
    that names it stays. `zelenskyy putin` (no name holds it) still splits; see
    `test_two_long_terms_still_reach_a_board_across_its_outcomes`.
    """
    names = _futures_names(await search("world series"))
    assert "What will be the top US Netflix show this week?" not in names, (
        f"got {names!r} — `world` and `series` split across two outcomes while a "
        "market name holds the phrase"
    )
    assert "MLB World Series Champion 2026" in names, (
        f"got {names!r} — the market that names the phrase was dropped"
    )


async def test_an_all_short_token_query_falls_back_rather_than_returning_nothing(search):
    """The edge case LAT-P013 required be decided explicitly rather than left open.

    A query whose every token is unservable has no term that can seed cheaply.
    THE CHOICE MADE: change nothing. Multi-term queries keep the existing
    behaviour, and a single unservable term keeps its NAME arm. Nothing silently
    returns empty — which was the stated unacceptable outcome.

    `d'or a.i.` is two tokens, neither yielding a trigram. It must still answer
    with the same shape any other query does, not a hard-coded empty.
    """
    payload = await search("d'or a.i.")
    assert isinstance(payload.get("futures"), list), (
        "an all-unservable query stopped returning a well-formed futures list"
    )
    assert "degraded" not in payload or "futures" not in (payload.get("degraded") or []), (
        f"an all-unservable query is shedding its futures stage: {payload.get('degraded')!r}"
    )


async def test_league_only_query_still_broad(search):
    """`league_only_explicit`: a bare league token keeps the wide arm.

    The re-land's 1b narrows the league arm by AND-ing the remaining terms.
    A league-ONLY query has no remaining terms and must not be narrowed to
    nothing.
    """
    payload = await search("nba")
    found = payload.get("results") or []
    assert found or _futures_names(payload), (
        "a bare league query returned nothing at all — 1b over-narrowed"
    )


async def test_recall_summary(search, capsys):
    """Emit the found-count the way criterion 3 asks for it.

    Printed so the CI job log carries the numbers, satisfying #1494's
    'RUN, with output quoted' — a gate whose result nobody can read is the
    same as a gate nobody ran.
    """
    cases = [
        ("masters winner", "Masters Tournament Winner 2026"),
        ("us recession 2026", "US Recession in 2026?"),
        ("nba champion", "NBA Champion 2026"),
        ("nfl mvp", "MVP Winner?"),
        ("caitlin clark", "Award Winner 2026"),
        # LAT-P013: the no-trigram cases. `d'or` is the single-term one that
        # measured 19,171ms; it must still answer off the NAME arm.
        ("ballon d'or", "Ballon d'Or Winner 2026"),
        ("d'or", "Ballon d'Or Winner 2026"),
    ]
    found, missing = 0, []
    for query, expected in cases:
        if expected in _futures_names(await search(query)):
            found += 1
        else:
            missing.append(query)

    with capsys.disabled():
        print(f"\nSEARCH RECALL: {found}/{len(cases)} found", flush=True)
        if missing:
            print(f"SEARCH RECALL MISSING: {missing}", flush=True)
        # Printed EVERY run, next to the number, because the number is the thing
        # people will quote. See SCOPE LIMIT in the module docstring: this gate
        # went 5/5 green on the LAT-P005 re-land while production still returned
        # zero futures for `us recession 2026`. Both were correct.
        print(
            "SEARCH RECALL SCOPE: predicate recall only, on a small seeded DB. "
            "This gate CANNOT detect timeout-induced recall loss (#1494) — a green "
            "n/n here does not mean production recall is intact.",
            flush=True,
        )

    assert found == len(cases), f"recall {found}/{len(cases)}, missing {missing}"


# --------------------------------------------------------------------------
# LAT-P007 — /typeahead recall, against real Postgres
# --------------------------------------------------------------------------
async def test_typeahead_still_finds_its_market(typeahead):
    """The 3-char+ path keeps working after the UNION + non-correlated rewrite.

    `/typeahead` measured 9,682ms -> 2,414ms on the same 990 production rows.
    Both changes are set-identical, so recall must be untouched.
    """
    texts = _typeahead_texts(await typeahead("recession"))
    assert any("Recession" in t for t in texts), (
        f"typeahead lost its market: got {texts!r}"
    )


async def test_typeahead_outcome_recall_survives_above_the_threshold(typeahead):
    """The outcome arm still runs at 3+ characters.

    "Award Winner 2026" is reachable ONLY through an outcome name
    ("Caitlin Clark"). The sub-3-char skip must not have disabled the arm
    outright — it is scoped to short queries, nothing else.
    """
    texts = _typeahead_texts(await typeahead("caitlin"))
    assert any("Award Winner" in t for t in texts), (
        f"typeahead outcome-name recall lost above the threshold: got {texts!r}"
    )


async def test_typeahead_team_pool_reaches_past_alphabetical_duplicates(typeahead):
    """LAT-P046 — the wanted team must be FETCHED, not merely rankable.

    Three "Belmont Bruins" rows sort before "Boston Bruins" alphabetically. With
    the pool query ordered by `Team.name` and capped at 3, all three slots went
    to Belmont, the name-dedup collapsed them to one, and Boston was never a
    candidate at any point in the request. Ordering the FETCH by sport
    prominence — the same signal `search_match_class.rank_key` uses to separate
    two equally-classed teams — puts it in the pool.

    This asserts recall, not order: Boston has to be REACHABLE. If a later
    change reorders the suggestions but keeps Boston in them, this still passes,
    which is correct — ranking is the scorer's job and it has its own tests.
    """
    texts = _typeahead_texts(await typeahead("bruins"))
    assert any("Boston Bruins" in t for t in texts), (
        "the pool never fetched the prominent team — alphabetical duplicates "
        f"took every slot again: got {texts!r}"
    )
    # And it did not win by evicting the others: recall is widened, not swapped.
    assert any("Belmont Bruins" in t for t in texts), (
        f"the duplicate school fell out of the pool entirely: got {texts!r}"
    )


async def test_typeahead_short_query_answers_without_the_outcome_scan(typeahead):
    """A 2-char query must still answer, and must not 500.

    At two characters the outcome arm is skipped: it measured 8,633ms against
    3 GB of `futures_outcomes` and returned 17 of 20 visible rows as substring
    accidents (Lamprecht, Baltimore, Guterres). The endpoint still has to
    RESPOND — `min_length=2`, so this is a legal query and the most common one
    a user fires.
    """
    payload = await typeahead("re")
    assert isinstance(_typeahead_texts(payload), list)


# --------------------------------------------------------------------------
# LAT-P010 — /search's single sub-3-char term (#1494 GAP 1)
# --------------------------------------------------------------------------
async def test_short_single_term_search_still_answers(search):
    """A 2-char query must still return its NAME matches.

    The outcome arm is dropped at 2 characters (it seq-scans 3 GB and, measured
    in production, contributed 0 of 10 visible rows because ts_rank_cd sorts
    outcome-only matches below every name match). The NAME arm must survive —
    "US Recession in 2026?" contains "re".
    """
    names = _futures_names(await search("re"))
    assert any("Recession" in (n or "") for n in names), (
        f"a 2-char query lost its name matches too: got {names!r}. Only the "
        "OUTCOME arm should be dropped below 3 characters."
    )


async def test_multi_term_short_token_still_filters_after_lat_p010(search):
    """LAT-P010 must not have leaked into the multi-term path.

    This is LAT-P006's guard restated at the boundary LAT-P010 introduced: in
    `us recession`, the 2-char `us` still FILTERS, so a market matching only
    `%recession%` stays out. If LAT-P010's gate were applied per-term instead of
    to the single-term path, this row would be admitted.
    """
    names = _futures_names(await search("us recession"))
    assert "Euro area growth 2026?" not in names, (
        f"the sub-3-char gate leaked into the multi-term AND: got {names!r}"
    )
    assert "US Recession in 2026?" in names, (
        f"multi-term recall broke: got {names!r}"
    )


async def test_a_fragment_term_matches_a_word_start_not_an_infix(search):
    """#8689: `us open` must answer with the US Open, not with "Venus" and "Aus".

    A no-trigram term keeps its substring ILIKE (LAT-P037: it cannot word-vote)
    but must now also start a word. `re` -> "Recession" above is the prefix case
    this has to keep; this is the infix case it exists to drop.
    """
    names = _futures_names(await search("us open"))
    assert "2027 US Open Men's Singles Winner" in names, (
        f"the fragment rule took the real US Open with the noise: got {names!r}"
    )
    for infix in (
        "Chengdu Open (Doubles): Peers/Venus vs Johnson/Zielinski",
        "Australian Open Men's Singles Winner",
    ):
        assert infix not in names, (
            f"`us` matched inside a word again ({infix!r}): got {names!r}"
        )


# --------------------------------------------------------------------------
# LAT-P034 / #1732 (events half) — word about-ness, on a REAL Postgres
# --------------------------------------------------------------------------
#
# Every other test in this file guards FUTURES recall. The events bucket had one
# assertion (the bare-league query) and no coverage at all of the predicate that
# decides which events a query returns — so LAT-P034 changed event recall with
# nothing in CI able to fail. These tests close that, and they belong HERE rather
# than in the mocked unit suite for a specific reason: the rule is `to_tsvector`
# tokenisation plus English stemming, which is Postgres behaviour. A mocked
# session compiles the SQL and never runs it, so it can prove the SHAPE is right
# and cannot prove the ANSWER is.


def _event_pairings(payload: dict) -> list[str]:
    return [
        f"{e.get('home_team')} vs {e.get('away_team')}"
        for e in (payload.get("results") or [])
    ]


async def test_a_word_prefix_is_not_a_match(search):
    """The payoff, stated as a test: `fed` must not return Federico Coria.

    This is #1732's events half. In production on 2026-08-11 the query returned
    25 rows and every one was a person whose name merely starts with those
    letters, tied at ts_rank_cd 0.0 and ordered by kickoff time.
    """
    payload = await search("fed")
    assert _event_pairings(payload) == [], (
        f"`fed` still returns events: {_event_pairings(payload)!r}. A word PREFIX "
        "is not what the query is about."
    )
    assert payload["pagination"]["total_results"] == 0, (
        "the rows are filtered out of the page but still counted, so the header "
        "advertises results the user cannot see"
    )


async def test_a_whole_word_still_matches(search):
    """The other direction, which is the half that makes the rule safe to ship.

    A cap that only ever removes rows is indistinguishable from a broken filter
    until someone searches for something real.
    """
    assert "Boston Celtics vs Los Angeles Lakers" in _event_pairings(
        await search("celtics")
    ), "whole-word event recall is gone — the rule is filtering everything"


async def test_english_stemming_keeps_the_singular_plural_class(search):
    """`laker` -> `Lakers` survives ONLY because the FTS config is 'english'.

    This is the load-bearing assumption behind accepting the rule's known
    truncation loss: the truncations people actually type are plurals, and the
    stemmer folds them for free. Switch the config to 'simple' and this dies
    silently while every shape assertion still passes.
    """
    assert "Boston Celtics vs Los Angeles Lakers" in _event_pairings(
        await search("laker")
    ), (
        "singular/plural recall is gone. If the FTS config is no longer "
        "'english', the word rule is far more destructive than it was measured "
        "to be and must be reconsidered, not patched."
    )


async def test_the_rule_does_not_take_the_real_team_with_the_noise(search):
    """`sun`: Sunrisers Leeds is a prefix collision, Connecticut Sun is the team.

    They are seeded on the SAME event on purpose. A rule that dropped the row
    would look correct on a noise-only fixture and would be wrong.
    """
    pairings = _event_pairings(await search("sun"))
    assert "Connecticut Sun vs Sunrisers Leeds" in pairings, (
        f"the whole-word team was dropped along with the prefix noise: {pairings!r}"
    )


_YANK_REAL = "Colorado Rockies vs. New York Yankees - First 5 Innings Winner"
_YANK_NOISE = "M15 Hurghada: Mayank Sharma vs Luis Klaus"


async def test_an_interior_substring_does_not_outrank_a_real_prefix(search):
    """#4572: `yank` must lead with the Yankees, not with "Ma*yank*".

    Measured on production 2026-09-10 01:35Z: slot 0 was a $15k ITF qualifier
    whose only connection to the query was four letters sitting in the MIDDLE of
    the first name "Mayank"; the Yankees' own game was slot 3.

    The cause is not the recall arm the issue first blamed. It is that the word
    test rejects the REAL answer too — `Yankees` stems to `yanke`, the query's
    lexeme is `yank` — so both rows land in tier 2 with `ts_rank_cd` **0.0** and
    the page falls through to `market_tier`/`volume`/`updated_at`/`id`, none of
    which is about the query. This is the pathology LAT-P111 named: when the
    relevance signal is structurally dead, whatever sorts next decides the page.

    The fix adds a prefix test as an ORDER BY key directly below the rank, and a
    prefix is a strictly stronger claim than the substring that admitted the row:

        to_tsvector('…New York Yankees…') @@ to_tsquery('yank:*')  ->  true
        to_tsvector('…Mayank Sharma…')    @@ to_tsquery('yank:*')  ->  false

    This test can only run here. `ts_rank_cd`, English stemming and the ORDER BY
    are Postgres semantics — a unit test that mocked them would be green on a
    ranker that shipped the ITF row first, which is exactly the state production
    was in when this was filed.
    """
    names = _futures_names(await search("yank"))
    assert _YANK_REAL in names, (
        f"the Yankees market is not even in the bucket: {names!r}. This is a "
        "RECALL failure, which the ranking fix was never supposed to cause — "
        "check the outcome arm before touching the ORDER BY."
    )
    assert names.index(_YANK_REAL) < names.index(_YANK_NOISE), (
        f"an interior substring still outranks a real prefix: {names!r}. "
        f"{_YANK_NOISE!r} matches `yank` only in the MIDDLE of 'Mayank'."
    )


async def test_the_prefix_key_did_not_buy_its_ordering_with_recall(search):
    """The other direction, and the reason #4572's fix is ORDERING-ONLY.

    The refusal in `_futures_name_match_term` (LAT-P037) is about RECALL: a
    prefix arm in the WHERE fetches rows that are not answers (`fed:*` ->
    `federico`, the 25 rows LAT-P033/LAT-P034 closed). #4572 adds its prefix
    score to the ORDER BY and nowhere else, so the candidate set must be
    IDENTICAL — including the noise row, which is still a legitimate substring
    match and is still reachable, just no longer first.

    A "fix" that filtered the ITF row out would satisfy the test above and would
    be a recall change wearing a ranking change's clothes. This is the control
    that tells them apart.
    """
    names = _futures_names(await search("yank"))
    assert _YANK_NOISE in names, (
        f"the substring match was REMOVED from the bucket, not just demoted: "
        f"{names!r}. #4572 is a ranking fix — recall must not move."
    )


# --------------------------------------------------------------------------
# #4723 — the same defect one surface over, where the POOL CUT is the mechanism
# --------------------------------------------------------------------------
async def test_the_typeahead_pool_is_chosen_by_the_query_not_by_volume(typeahead):
    """🔴 #4723: the dropdown must offer the NFL market, not i-**nfl**-ation.

    Measured on production 2026-09-10 08:45Z, `q=nfl` offered five futures and
    FOUR were inflation markets. The cause is not the reranker — it runs on the
    20 rows SQL already chose, and 18 of those 20 were imposters. Until #4723
    the typeahead futures ORDER BY was `market_tier, volume`: a market-QUALITY
    prior and a popularity prior, neither of which is about what was typed.

    The seed makes the answer the WORST row by both of those priors (tier 5,
    out-traded 11x by the collisions), so it can reach the pool only on a
    query-relevance key. See `_typeahead_pool_seeds` for the three classes and
    the three orderings they separate.

    This test can only run here: which 20 rows a LIMIT returns under an ORDER BY
    over `to_tsvector`/`to_tsquery` is Postgres semantics end to end.
    """
    texts = _typeahead_texts(await typeahead("nfl"))
    assert _TYPEAHEAD_POOL_ANSWER in texts, (
        f"the dropdown still cannot see the NFL market: {texts!r}. It is tier 5 "
        "and out-traded, so it reaches the 20-row pool only if the ORDER BY "
        "leads with a query-relevance key — check that the #4723 keys are still "
        "ahead of `market_tier`/`volume` in the typeahead futures query."
    )


async def test_a_genuine_prefix_that_is_not_the_answer_does_not_take_the_pool(
    typeahead,
):
    """🔴 WHY THE WORD KEY SITS ABOVE THE PREFIX KEY, and #4723's own proposal
    would have failed this.

    The issue proposed a single key: the #4572 prefix test. Measured on
    production it is not enough and on one real query it is worse than live —
    `fed:*` prefixes `feder`, handing `fed` (73 log hits) to "Next German
    federal election winner?" and "Brazil Federal District Governor winner?".

    `NFLX` is that class, reproducible: 22 rows that genuinely DO prefix-match
    `nfl`, sit at tier 1, and would fill all 20 pool slots under a prefix-only
    ordering — pushing the whole-word answer out exactly as inflation does
    today. A fix that ships the one key passes the test above only if it also
    fails this one.

    PRESENCE is the discriminator here, and deliberately so. Under a
    prefix-only ordering the 22 tier-1 NFLX rows fill all twenty pool slots and
    the answer never reaches `_rerank_search_futures` at all — verified against
    a real Postgres over these exact rows (`answer_in_pool`: tier/volume False,
    prefix/tier/volume False, word/prefix/tier/volume True). Asserting a
    POSITION instead would couple this to the suggestion scorer that runs after
    the reranker, which #4723 does not touch and must not be pinned by it.
    """
    texts = _typeahead_texts(await typeahead("nfl"))
    assert _TYPEAHEAD_POOL_ANSWER in texts, (
        f"the whole-word NFL market lost the pool to rows that merely PREFIX "
        f"the query: {texts!r}. A prefix key alone reproduces the defect with a "
        "better-looking cast — see the `fed` table in "
        "`tests/test_typeahead_futures_pool_ordering_4723.py`."
    )
    assert any(t.startswith("NFLX ") for t in texts), (
        f"the prefix-matching rows were REMOVED rather than outranked: "
        f"{texts!r}. They are legitimate substring recall; #4723 reorders."
    )


async def test_the_typeahead_pool_keys_did_not_buy_their_ordering_with_recall(
    typeahead,
):
    """🔴 THE CONTROL, and it is the important one.

    #4723 is ORDERING-ONLY: `ta_futures_where`, the UNION arms and
    `_ta_candidate_filter` are byte-identical, so a row that reached the
    dropdown before must still reach it. A change that filtered the collisions
    out would satisfy both tests above and would be the LAT-P002 revert shape —
    a recall change wearing a ranking change's clothes — against the refusal
    LAT-P037 states in capitals.

    `pats` is the case, and it is REAL rather than constructed: on production
    the dropdown offers five Huergo/Kor**patsch** doubles rows for a query that
    means the Patriots. #4723 cannot fix that, and this test does not pretend it
    can — measured 2026-09-10, 53 open Patriots futures exist and ZERO contain
    the substring `pats`, while `websearch_to_tsquery('pats')` is the lexeme
    `pat` and "Patriots" stems to `patriot`, so no whole-word arm reaches them
    either. They are not in the candidate set at all, which makes it a RECALL
    gap (its own issue) and not something an ORDER BY can reach.

    What this asserts is the half #4723 owns: the interior match is still
    SERVED. If it disappears, the keys became a filter.
    """
    texts = _typeahead_texts(await typeahead("pats"))
    assert any("Korpatsch" in t for t in texts), (
        f"the interior substring match was REMOVED, not merely reordered: "
        f"{texts!r}. #4723 adds ORDER BY keys and nothing else — recall must "
        "not move."
    )


async def test_a_filtered_bucket_does_not_trigger_a_did_you_mean(search):
    """A correction is for "matched nothing", not "matched things we filtered".

    Measured on production 2026-08-11, the corrections the newly-empty queries
    would draw: ipo -> IPK, yank -> Petr Yan, pats -> Paterno, sox -> Sora.
    Substituting one of those is worse than an empty bucket, because it is
    asserted to the user as the answer.
    """
    payload = await search("fed")
    assert not payload.get("did_you_mean"), (
        f"`fed` matched rows we filtered and then offered "
        f"{payload.get('did_you_mean')!r} as a correction anyway"
    )


async def test_a_genuinely_unmatched_query_still_gets_its_correction(search):
    """The guard must not disable did-you-mean wholesale.

    `celticcs` is not a curated spelling and matches no event by substring, so
    the fallback SHOULD run. The observed `celtcs` now has a direct search alias.
    Asserting only the suppression direction would let a change that kills
    the fallback entirely pass.
    """
    payload = await search("celticcs")
    assert payload.get("did_you_mean") == "Boston Celtics", (
        f"expected a correction to 'Boston Celtics', got "
        f"{payload.get('did_you_mean')!r}. `%celticcs%` matches no event by "
        "substring, so the guard must let the fallback run — otherwise "
        "did-you-mean is dead for every query, not just the filtered ones."
    )


async def test_a_two_word_misspelling_gets_the_same_rescue_as_a_one_word_one(search):
    """#8155 — `Red socks` returned a blank page while `Yankes` returned 38 results.

    Both are misspellings of a currently-playing MLB club; the only difference was
    `len(terms) == 1` on the correction gate. A TestFlight tester reported the
    two-word one in an in-app shake: *"Red socks is actually a legit team and it
    says no results"*.

    Seeded analogue, so this runs on the contract fixture rather than production:
    `boston celtcs` remains an uncurated two-word correction, unlike bare `celtcs`.
    Measured `word_similarity('boston celtcs', 'Boston Celtics')` = **0.786**,
    against **0.500** for the nearest decoy `Boston Bruins` — so this asserts the
    right club, not merely that something came back.
    """
    payload = await search("boston celtcs")
    assert payload.get("did_you_mean") == "Boston Celtics", (
        f"expected the two-word misspelling to be corrected to 'Boston Celtics', "
        f"got {payload.get('did_you_mean')!r} — the multi-term arm of the "
        "did-you-mean gate has regressed to single-term only (#8155)"
    )


async def test_the_multi_term_correction_refuses_a_near_miss_that_clears_the_prefilter(
    search,
):
    """The floor is load-bearing, and this fails if it is removed.

    NOT a vacuous negative. `celtics roster` **reaches** the correction: plain
    `similarity('Boston Celtics', 'celtics roster')` = **0.429**, comfortably over
    the 0.25 prefilter this path pins, so with the `word_similarity` floor deleted
    it WOULD be answered "did you mean Boston Celtics". It is refused only because
    `word_similarity` = **0.533** is below the 0.59 floor.

    That is the distinction the floor exists to draw, measured on the real
    population in #8155: a genuine misspelling of a club scores >= 0.600
    (`red socks` -> Boston Red Sox), while a real club name plus an ordinary extra
    word scores <= 0.583 (`france d'or` -> France, `queens club` -> Queens (NC)).
    Correcting the second class asserts a wrong answer to the reader, which the
    sibling `fed` guard above already rules is worse than an empty bucket.
    """
    payload = await search("celtics roster")
    assert not payload.get("did_you_mean"), (
        f"`celtics roster` drew the correction "
        f"{payload.get('did_you_mean')!r}. It clears the 0.25 similarity "
        "prefilter, so the only thing that may refuse it is the multi-term "
        "word_similarity floor — this is what a deleted or lowered floor looks "
        "like (#8155)."
    )


#: #8250 — the multi-term population both twins must answer identically. The
#: first two are the reported class, the third is #8155's own seeded analogue,
#: the fourth is a real club plus an ordinary word (the floor must refuse it),
#: and uncurated `celticcs` pins that the single-term arm still works.
_TWIN_CORRECTION_CASES = (
    ("red socks", "Boston Red Sox"),
    ("boston red socks", "Boston Red Sox"),
    ("boston celtcs", "Boston Celtics"),
    ("celtics roster", None),
    ("celticcs", "Boston Celtics"),
)


@pytest.mark.parametrize(("q", "expected"), _TWIN_CORRECTION_CASES)
async def test_both_fuzzy_twins_give_the_same_correction(search, typeahead, q, expected):
    """#8250 — `/typeahead` and `/search` are twin "did you mean" fallbacks.

    #8155 moved `/search`'s multi-term arm onto `word_similarity` and left the
    dropdown on plain `similarity`, so for `red socks` the dropdown said "Showing
    results for Red Star" while the search page said Boston Red Sox. Asserted as
    AGREEMENT on each case and against the expected answer, so neither twin can
    drift alone and both cannot drift together.
    """
    search_dym = (await search(q)).get("did_you_mean")
    typeahead_dym = (await typeahead(q)).get("did_you_mean")
    assert (search_dym, typeahead_dym) == (expected, expected), (
        f"{q!r}: /search corrects to {search_dym!r}, /typeahead to "
        f"{typeahead_dym!r}, expected {expected!r} from both (#8250)"
    )


async def test_the_floor_withholds_the_correction_not_the_row(typeahead):
    """#8250 — the floor gates what the dropdown ASSERTS, not what it offers.

    `celtics roster` has no correction (word_similarity 0.533 < 0.59, as on
    `/search`), but the dropdown is a list of candidates: the Celtics row stays.
    Removing the row would be a recall loss nobody asked for.
    """
    payload = await typeahead("celtics roster")
    assert "Boston Celtics" in _typeahead_texts(payload), (
        f"`celtics roster` lost the Boston Celtics row: "
        f"{_typeahead_texts(payload)!r} — the #8250 floor must gate only "
        "did_you_mean, never the fuzzy team rows"
    )


# --------------------------------------------------------------------------
# LAT-P053 Item 5 — concept provenance, BEHAVIOURALLY (#1846, ruling 041)
# --------------------------------------------------------------------------
# The fifth carry, ruled into CI rather than restaged: Alex, 2026-08-14 —
# *"a corpus carried five times is either an instrument or clutter, and it just
# got called an instrument."*
#
# `TestEveryConceptCallSiteIsRouted` asserts these properties over
# `inspect.getsource(search_events)`. That guard is honest about being the weaker
# kind and names its own blind spot: *"What it CANNOT catch: a routed call site
# that passes the wrong concept."* These three cases run the SQL and read the
# wire, so they catch exactly that.
#
# Both directions, deliberately, per the standing rule that a cap's guard tests
# must assert the flood stays capped AND the adjacent surface stays populated
# (gotcha #43). A strip that deleted every concept row would pass a
# strip-only test.


def _concept_keys(payload: dict) -> list[str]:
    return [
        str(c.get("key") or "") for c in (payload.get("event_concepts") or [])
    ]


async def test_private_ranking_evidence_never_reaches_the_wire(search):
    """The behavioural twin of the `.pop("_derived", None)` source assertion.

    `_derived` and `_aliases` are ranking INPUTS. Typeahead learned this by
    nearly shipping 40 outcome strings per keystroke; on `/search` it is two
    keys, and the discipline is the same. A source assertion proves the `.pop`
    is written; this proves it runs on a row that actually exists.
    """
    payload = await search("wimbledon")
    concepts = payload.get("event_concepts") or []
    assert concepts, (
        "the concept corpus did not reach the loop — this test proves nothing "
        "about the strip if there is no row to strip. Check that "
        "`_CONCEPT_FUTURES_SEEDS` still sets `llm_sport_category='tennis'` and "
        "that the name is still a winner-field."
    )
    for row in concepts:
        assert "_derived" not in row, f"private ranking evidence on the wire: {row!r}"
        assert "_aliases" not in row, f"private ranking evidence on the wire: {row!r}"
    for row in payload.get("teams") or []:
        assert "_aliases" not in row, f"private ranking evidence on the wire: {row!r}"


async def test_a_concept_the_query_names_survives_the_scorer(search):
    """#1846's positive direction, on `/search`.

    Ruling 041 makes derived-only evidence UNRANKABLE — dropped, not demoted —
    so blanket-flagging every market-derived concept deletes concepts whose own
    name IS the query. That is the bug typeahead shipped and `/search` did not,
    and this is the assertion that keeps the divergence from being 'fixed' in
    the wrong direction by a later consistency edit.
    """
    keys = _concept_keys(await search("wimbledon"))
    assert any("wimbledon" in k.lower() for k in keys), (
        f"`wimbledon` names the concept its own market minted, so the concept "
        f"OWNS that evidence and must rank. Got {keys!r}. A blanket "
        "`_derived = True` on the market-derived loop is what this catches."
    )


async def test_a_concept_the_query_does_not_name_is_dropped(search):
    """The negative direction — and the one that makes the pair meaningful.

    `swiatek` reaches the SAME market through the outcome arm, so the loop mints
    the same concept. But the query names an outcome, not the ceremony, so the
    concept holds only derived evidence and ruling 041 drops it.

    The market itself must still come back. If both vanish, recall broke and the
    provenance rule is not what this test measured.
    """
    payload = await search("swiatek")
    assert "2026 Wimbledon Winner" in _futures_names(payload), (
        "the outcome arm stopped reaching the market — this case tests "
        "provenance, and it cannot do that if recall is what failed"
    )
    keys = _concept_keys(payload)
    assert not any("wimbledon" in k.lower() for k in keys), (
        f"`swiatek` does not name the Wimbledon concept, so that concept holds "
        f"derived-only evidence and is UNRANKABLE under ruling 041. Got {keys!r}."
    )


# --------------------------------------------------------------------------
# #4728 — the RECALL half: a fan types their team's nickname
# --------------------------------------------------------------------------
async def test_a_team_nickname_reaches_its_teams_markets(search):
    """🔴 #4728: `pats` must reach the Patriots' markets.

    Measured on production 2026-09-10: `?q=pats` returned ZERO of the 31 open
    New England Patriots markets, `?q=revs` zero of 15, `?q=niners` zero of 36,
    `?q=bucs` zero of 41. The nickname appears in no market name — venues write
    "Jets vs. Patriots" — and it stems to a different lexeme than the full name
    (`pats` -> `pat`, `patriots` -> `patriot`), so neither the substring arm nor
    the whole-word arm can reach the row. Only an alias can.

    The team ROW already resolves (`teams.alternate_names` carries these), which
    is exactly what made the gap easy to miss: the page shows the right team and
    none of its markets.
    """
    names = _futures_names(await search("pats"))
    assert "Jets vs. Patriots" in names, (
        f"`pats` did not reach the Patriots' own market: {names!r}. This is the "
        "#4728 recall hole — a fan typing the nickname their team is known by "
        "gets none of that team's markets."
    )


async def test_the_nickname_arm_does_not_fan_out_across_sports(search):
    """The guard that makes the alias safe to ship, and to extend.

    "Patriots" is not unique: 22 of the 53 open `%patriot%` markets on
    2026-09-10 were NOT New England's, and 15 of those were the Caribbean
    Premier League's St. Kitts and Nevis Patriots — a genuine whole-word match
    on a cricket side. An alias that expanded `pats` to `patriots` and stopped
    there would serve those 15 to a Patriots fan, which is the cross-league
    fan-out `CURATED_TEAM_ALIASES`'s (sport_key, name) key exists to prevent.

    This is the mutation-killing half of the pair: delete the
    `llm_sport_category` term from `_team_nickname_futures_arms` and the test
    above still passes while this one goes red.
    """
    names = _futures_names(await search("pats"))
    assert not any("St. Kitts" in (n or "") for n in names), (
        f"the nickname arm fanned out of the franchise's sport: {names!r}. "
        "`pats` is the NFL New England Patriots; Caribbean Premier League "
        "cricket is a different team that happens to share a word."
    )


async def test_the_literal_query_still_reaches_every_sport(search):
    """The ADDITIVE contract, and the control that makes the pair above honest.

    The sport scope belongs to the ALIAS arm, never to the futures query. A
    "fix" that scoped the whole query to the nickname's sport would satisfy both
    tests above and would be a filter wearing an alias's clothes — so the
    literal query has to keep reaching the sports the alias deliberately skips.

    `patriots` is not an alias, produces no nickname arm at all, and must return
    the Caribbean Premier League side exactly as it does today. That row is a
    legitimate whole-word answer to what the user literally typed; it is only
    wrong as an answer to `pats`.
    """
    names = _futures_names(await search("patriots"))
    assert any("St. Kitts" in (n or "") for n in names), (
        f"the literal query LOST the cricket side: {names!r}. #4728 adds a "
        "UNION arm — it must not narrow what `patriots` itself reaches."
    )
    assert "Jets vs. Patriots" in names, (
        f"the literal query lost the NFL row too: {names!r}"
    )


async def test_a_second_nickname_in_a_second_sport_also_resolves(search):
    """One green nickname could be a coincidence; the mechanism is the claim.

    `revs` -> "Revolution" scoped to soccer exercises a different row of
    `CURATED_TEAM_ALIASES`, a different sport category, and a different derived
    token — so it fails if the derivation is hard-coded to the football case.
    """
    names = _futures_names(await search("revs"))
    assert "Chicago Fire FC vs. New England Revolution" in names, (
        f"`revs` did not reach the Revolution's market: {names!r}"
    )


async def test_a_query_with_no_nickname_is_untouched(search):
    """The no-cost path: the overwhelming majority of queries.

    `_team_nickname_futures_arms` must return [] for them, so the SQL is
    byte-identical and no query pays for a feature it does not use. Asserted
    here on behaviour, and directly on the helper in
    `tests/test_search_team_nickname_aliases_4728.py`.
    """
    names = _futures_names(await search("nba champion"))
    assert "NBA Champion 2026" in names, (
        f"a query with no nickname in it changed: {names!r}"
    )


# --------------------------------------------------------------------------
# #4809 — the GAME-CARD half: a fan's nickname must reach their team's games
# --------------------------------------------------------------------------
async def test_a_team_nickname_reaches_its_teams_game_cards(search):
    """🔴 #4809: `pats` must reach the Patriots' GAMES, not just their markets.

    Measured on production 2026-09-10, with #4728 already live: `?q=pats`
    returned the right team row and 10 correct markets and **0 game cards**;
    `revs` 0; `niners` 2, both of them UTEP Miners.

    The cause is that the two rails match different columns. #4728's alias lives
    on `teams.alternate_names`, which the futures arm reaches through the team
    row — but the game rail matches the DENORMALISED `Event.home_team_name` /
    `away_team_name` text and never joins `teams`, so the alias is invisible to
    it. Only an event-side arm can close it.
    """
    pairings = _event_pairings(await search("pats"))
    assert any("New England Patriots" in p for p in pairings), (
        f"`pats` did not reach the Patriots' own game: {pairings!r}. This is the "
        "#4809 hole — the nickname reaches the team row and the markets, and the "
        "reader still sees no games."
    )


async def test_the_nickname_game_arm_does_not_fan_out_across_sports(search):
    """The guard that makes the event arm safe, and safe to extend.

    On the EVENT rail this matters MORE than on the futures rail: event team
    names are the same words the venue prints, so the bare token `Patriots`
    reaches `St Kitts & Nevis Patriots` — a Caribbean Premier League cricket
    side, a genuine whole-word match, and a wrong answer to `pats`.

    This is the mutation-killing half of the pair below: delete
    `Sport.key == sport_key` from `_team_nickname_event_arms` and the test above
    still passes while this one goes red.
    """
    pairings = _event_pairings(await search("pats"))
    assert not any("St Kitts" in p for p in pairings), (
        f"the nickname game arm fanned out of the franchise's sport: {pairings!r}. "
        "`pats` is the NFL New England Patriots; Caribbean Premier League cricket "
        "is a different team that happens to share a word."
    )


async def test_the_literal_query_still_reaches_every_sports_games(search):
    """The ADDITIVE contract for the game rail, and the honesty control.

    The sport scope belongs to the ALIAS arm, never to the event query. A "fix"
    that scoped the whole query to the nickname's sport would satisfy both tests
    above and be a filter wearing an alias's clothes — so the literal query has
    to keep reaching the sport the alias deliberately skips.

    `patriots` is not an alias, produces no nickname arm at all, and must return
    the Caribbean Premier League side exactly as it does today. That row is a
    legitimate whole-word answer to what the user literally typed; it is only
    wrong as an answer to `pats`.
    """
    pairings = _event_pairings(await search("patriots"))
    assert any("St Kitts" in p for p in pairings), (
        f"the literal query lost the cricket side: {pairings!r}. The alias arm is "
        "UNION-shaped and may only ADD rows; it must never narrow what the user "
        "actually typed."
    )
    assert any("New England Patriots" in p for p in pairings), (
        f"the literal query lost the NFL side: {pairings!r}"
    )


async def test_a_resolved_nickname_is_never_corrected_to_a_spelling_neighbour(search):
    """🔴 The `niners` -> UTEP Miners half, which recall alone does NOT fix.

    No 49ers event is seeded here on purpose, so the nickname arm finds nothing
    and `total_count` is 0 — exactly the state that sends a query to the trigram
    "did you mean" fallback. In production that fallback corrected `niners` to
    the nearest team NAME, `UTEP Miners`, and served two college football games
    inside a response whose 10 markets were all correctly San Francisco 49ers.

    With 49ers games in the window the recall arm alone would hide this, because
    the count is no longer 0 and the fallback never runs. That is why the seed
    withholds them: a bye week, an off-season or a narrow `days_back` reproduces
    this state in production at any time.

    We KNOW what `niners` names — the map is curated, franchise-anchored and
    sport-keyed — so an honest empty rail beats a guess, and the team and market
    rails still answer. The fallback itself is proven ALIVE in this fixture by
    the uncurated `celticcs` -> Boston Celtics correction, so
    this assertion is not passing vacuously.
    """
    pairings = _event_pairings(await search("niners"))
    assert not any("UTEP" in p for p in pairings), (
        f"`niners` was 'corrected' to a spelling neighbour: {pairings!r}. A query "
        "that resolved a curated franchise nickname must never be answered with a "
        "different team that merely looks like it."
    )


@pytest.fixture
async def search_with_a_49ers_game(seeded_db, search):
    """`search`, plus the ONE row `_seed` deliberately withholds.

    The seed has no 49ers event ON PURPOSE — it is what keeps
    `test_a_resolved_nickname_is_never_corrected_to_a_spelling_neighbour` from
    passing vacuously, because with 49ers games in the window `total_count` is
    never 0 and the "did you mean" fallback never runs.

    The `9ers` test below needs the opposite state, so it gets its own row here
    rather than in `_seed`, where it would silently disarm that suppression test.
    `seeded_db` is function-scoped, so this row exists for this one test only.

    Seattle is the opponent because it shares no word with any other seeded row —
    a `Seahawks` collision would make a `9ers` hit ambiguous about which side of
    the fixture matched.
    """
    from app.models.models import Event, Sport
    from sqlalchemy import select

    _engine, maker = seeded_db
    async with maker() as session:
        nfl = (
            await session.execute(
                select(Sport).where(Sport.key == "americanfootball_nfl")
            )
        ).scalar_one()
        session.add(
            Event(
                sport_id=nfl.id,
                home_team_name="San Francisco 49ers",
                away_team_name="Seattle Seahawks",
                commence_time=datetime.now(timezone.utc) + timedelta(days=2),
                status="scheduled",
            )
        )
        await session.commit()

    return search


async def test_substring_nickname_9ers_reaches_49ers_game_cards(
    search_with_a_49ers_game,
):
    """🔴 CERT-2527's required repair, on a real Postgres.

    `9ers` is the one curated alias that is SPELLED INSIDE its own token, and the
    first cut of #4809 skipped it on the futures rail's reasoning: a substring
    needs no arm, because ILIKE will find it. True of `FuturesMarket.name`; false
    here, because the event matcher AND-s an FTS whole-word test onto the ILIKE::

        ILIKE '%9ers%'  vs 'San Francisco 49ers'  -> TRUE
        to_tsvector('San Francisco 49ers')        -> 'san' 'francisco' '49ers'
        plainto_tsquery('9ers')                   -> '9ers'                -> FALSE

    AND-ed that is FALSE, so the skip removed the only mechanism that could have
    matched and `?q=9ers` returned the team row, 10 correct 49ers markets and zero
    game cards — #4809's own symptom surviving inside #4809's fix.

    This runs against a real Postgres and not the unit suite deliberately: the
    defect lives in the disagreement between `ILIKE` and `to_tsvector`, and only
    the engine that owns both can be asked whether they agree. A mocked matcher
    would have reported this fix working while production returned nothing.
    """
    pairings = _event_pairings(await search_with_a_49ers_game("9ers"))
    assert any("San Francisco 49ers" in p for p in pairings), (
        f"`9ers` did not reach the 49ers' own game: {pairings!r}. The ILIKE arm "
        "matches the substring but the AND-ed FTS arm cannot word-match `9ers` "
        "against the lexeme `49ers`, so without an expansion arm the reader sees "
        "no games."
    )


async def test_the_9ers_arm_does_not_fan_out_across_sports(search_with_a_49ers_game):
    """The repair inherits the sport scope; it does not bypass it.

    The cheap version of this fix — dropping the substring skip AND the
    `Sport.key` guard together — would satisfy the test above. `9ers` expands to
    the bare token `49ers`, and nothing about that token is intrinsically NFL.
    """
    pairings = _event_pairings(await search_with_a_49ers_game("9ers"))
    assert not any("UTEP" in p or "St Kitts" in p for p in pairings), (
        f"the `9ers` arm reached outside the NFL: {pairings!r}"
    )


# --------------------------------------------------------------------------
# #7381 — /typeahead's TEAM arm matches a word START, not a substring
# --------------------------------------------------------------------------
# These belong in this file and nowhere else. The rule is one Postgres regex
# AND-ed onto an ILIKE, so the only instrument that can grade it is the engine
# that owns both operators — a mocked session returns whatever rows the fake was
# told to hold and would report this fix working while `?q=nba` still offered
# Tornado Pekanbaru. That is the same reasoning `test_substring_nickname_9ers…`
# gives for living here, and it is the reason this file exists at all.


@pytest.fixture
async def typeahead_with_infix_teams(seeded_db, typeahead):
    """`typeahead`, plus the four team rows #7381 was measured on.

    Three of these are transcribed from production 2026-09-19 rather than
    invented: `GET /api/events/typeahead?q=nba` offered "Tornado Pekanbaru"
    (soccer) and "Trinbago Knight Riders" (cricket) and nothing else in the team
    slots, because `nba` is spelled inside Peka(nba)ru and Tri(nba)go.

    They are NOT seeded alone. A rule that only ever removes rows looks perfect
    on a noise-only fixture and is indistinguishable from a broken predicate, so
    each noise row is paired with a row of the SAME shape that must survive:

        Tornado Pekanbaru        `nba` is an infix        -> must be dropped
        Trinbago Knight Riders   `nba` is an infix        -> must be dropped
        Charlotte Hornets        `nets` is an infix       -> must be dropped
        Brooklyn Nets            `nets` starts a word     -> must SURVIVE
        San Francisco 49ers      `9ers` is an infix of
                                 its own token, RESCUED
                                 by its alias row        -> must SURVIVE

    The 49ers row is the important one and it is transcribed, aliases and all,
    from production: ``alternate_names = ["9ers", "49ers", "niners"]``. It is the
    escape hatch this whole rule depends on. `9ers` is spelled INSIDE the token
    "49ers", so the boundary rule cannot match the name — and does not need to,
    because inside the JSON text the alias is preceded by a quote, which is a
    word start. Take the aliases away and `9ers` stops reaching the 49ers, which
    is #4809 / CERT-2527's defect returning through a different door.

    Soccer and cricket are deliberate: `_is_individual_sport` strips tennis, MMA,
    golf and boxing "teams" out of the pool before the predicate is ever graded,
    so a tennis specimen (Korpatsch, the production example in the sibling arm
    #5082) would pass this test for the wrong reason.

    `_TEAM_POOL_SIZE` is 3. The seed is kept small and spread across distinct
    query terms so that a positive assertion can never fail because the pool
    filled up — a crowded fixture turns a recall assertion into a ranking one.
    """
    from app.models.models import Sport, Team
    from sqlalchemy import select

    _engine, maker = seeded_db
    async with maker() as session:
        nba = (
            await session.execute(
                select(Sport).where(Sport.key == "basketball_nba")
            )
        ).scalar_one()
        nfl = (
            await session.execute(
                select(Sport).where(Sport.key == "americanfootball_nfl")
            )
        ).scalar_one()
        soccer = Sport(key="soccer_indonesia_liga_1", name="Liga 1")
        cricket = Sport(key="cricket_caribbean_premier_league", name="CPL")
        session.add_all([soccer, cricket])
        await session.flush()

        session.add_all([
            Team(sport_id=soccer.id, name="Tornado Pekanbaru", abbreviation="TPK"),
            Team(
                sport_id=cricket.id,
                name="Trinbago Knight Riders",
                abbreviation="TKR",
            ),
            Team(sport_id=nba.id, name="Charlotte Hornets", abbreviation="CHA"),
            Team(
                sport_id=nba.id,
                name="Brooklyn Nets",
                abbreviation="BKN",
                alternate_names=["Nets", "Brooklyn"],
            ),
            Team(
                sport_id=nfl.id,
                name="San Francisco 49ers",
                abbreviation="SF",
                alternate_names=["9ers", "49ers", "niners"],
            ),
        ])
        await session.commit()

    return typeahead


async def test_an_infix_inside_a_word_is_not_a_team_match(typeahead_with_infix_teams):
    """🔴 #7381's symptom, exactly as a reader met it on production.

    `nba` is the third most-searched query in `search_query_logs` and the two
    team rows it offered were an Indonesian soccer club and a Caribbean cricket
    franchise. Neither name contains the word "NBA"; both contain the letters.
    """
    texts = _typeahead_texts(await typeahead_with_infix_teams("nba"))
    offenders = [t for t in texts if "Pekanbaru" in t or "Trinbago" in t]
    assert offenders == [], (
        f"`nba` still offers a team matched on an interior substring: {offenders!r}. "
        "Peka(nba)ru and Tri(nba)go are spelling coincidences inside one word, "
        "not teams the reader asked for."
    )


async def test_the_word_start_rule_does_not_take_the_real_team_with_the_noise(
    typeahead_with_infix_teams,
):
    """The other direction, and the one that makes the rule safe to ship.

    `nets` is the production case where the noise and the answer sit in the same
    sport: Charlotte Ho(rnets) is an infix, Brooklyn **Nets** is the team. A
    filter that dropped both would satisfy the test above and be wrong.
    """
    texts = _typeahead_texts(await typeahead_with_infix_teams("nets"))
    assert any("Brooklyn Nets" in t for t in texts), (
        f"the real team went out with the noise: {texts!r}. The rule is a word "
        "BOUNDARY test, not a whole-word one — dropping Brooklyn Nets means the "
        "predicate is filtering everything, which no recall census would survive."
    )
    assert not any("Hornets" in t for t in texts), (
        f"`nets` still offers Charlotte Ho(rnets): {texts!r}"
    )


async def test_progressive_typing_still_matches_a_partial_word(
    typeahead_with_infix_teams,
):
    """The reason `/typeahead` was left on a substring ILIKE in the first place.

    `_event_name_match` records that `/search`'s whole-word (`to_tsvector`) rule
    cannot serve the dropdown, because `celt` is not a word of "Celtics" — and it
    is right. This test is the proof that #7381 took the weaker rule and not that
    one: every prefix a reader types on the way to a team still matches, at the
    start of the name AND at the start of a later word.

    If this goes red the fix has been "simplified" into `/search`'s rule and the
    dropdown has stopped answering keystrokes, which is a far larger regression
    than the one #7381 repairs.
    """
    for prefix, wanted in [
        ("brook", "Brooklyn Nets"),   # start of the name
        ("charl", "Charlotte Hornets"),  # start of the name, the noise row's own turn
        ("knight", "Trinbago Knight Riders"),  # start of the SECOND word
        ("riders", "Trinbago Knight Riders"),  # start of the THIRD word
    ]:
        texts = _typeahead_texts(await typeahead_with_infix_teams(prefix))
        assert any(wanted in t for t in texts), (
            f"`{prefix}` no longer reaches {wanted!r}: {texts!r}. A word-boundary "
            "rule must keep every partial word a reader can type."
        )


async def test_an_alternate_name_is_matched_on_its_own_word_start(
    typeahead_with_infix_teams,
):
    """The third column, which is a JSONB array cast to text.

    `alternate_names` reaches the predicate as `["Nets", "Brooklyn"]`, so every
    alias is preceded by `"` or `, ` — non-alphanumeric, hence a word start. The
    column is easy to forget precisely because it does not look like prose, and
    a fix applied to `name` and `abbreviation` alone would leave the widest of
    the three arms matching anywhere.
    """
    texts = _typeahead_texts(await typeahead_with_infix_teams("nets"))
    assert any("Brooklyn Nets" in t for t in texts), (
        f"the alias arm stopped matching at a word start inside the JSON text: "
        f"{texts!r}"
    )


async def test_a_nickname_spelled_inside_its_own_token_survives_on_its_alias(
    typeahead_with_infix_teams,
):
    """🔴 The rule's one real cost, and the mechanism that pays it.

    `9ers` is spelled INSIDE the token "49ers", so the boundary rule cannot match
    it against the NAME — by construction, and there is no lexical rule that
    could: "9ers" in "49ers" and "nets" in "Hornets" are the same shape, and one
    of them is the defect. `_event_name_match` reached the same wall on `/search`
    and named the answer: "separating them needs the team registry … the
    alias/identity layer, not a WHERE clause here."

    On production the 49ers row carries `["9ers", "49ers", "niners"]`, and inside
    the JSON text every alias is preceded by a quote — a word start. So the alias
    arm matches and the reader still gets their team. This test is that
    dependency, made explicit: it is the only thing standing between #7381 and a
    regression of #4809 / CERT-2527.

    MEASURED over the 250 most-searched verbatim queries of the last 90 days:
    exactly four team NAMES are lost to this class, and every one of them is a
    row with no aliases at all — Saskatchewan Roughriders (`riders`), Creighton
    Bluejays (`blue jays`), Purdue Boilermakers (`oil`), Charlotte 49ers
    (`9ers`). Each is reachable by its own name, and the repair for all four is
    an alias row, not a looser predicate. Filed as the follow-up in #7381.
    """
    texts = _typeahead_texts(await typeahead_with_infix_teams("9ers"))
    assert any("San Francisco 49ers" in t for t in texts), (
        f"`9ers` no longer reaches the 49ers: {texts!r}. The boundary rule cannot "
        "match `9ers` against the token '49ers', so this row survives ONLY on its "
        "alias arm — if that arm stopped being searched, or stopped being tested "
        "at a word start inside the JSON text, #4809's defect is back."
    )


async def test_the_multi_word_branch_carries_the_same_rule(
    typeahead_with_infix_teams,
):
    """`is_multi_word` is a SECOND copy of the team filter, and it is the one
    `nba champion` — a head query — actually lands in.

    This file's own history is the argument for asserting both: the route's
    comments record `/search` and `/typeahead` drifting for three cycles by
    keeping two copies of one rule. Fixing the single-word branch alone would go
    green on every other test here.
    """
    matched = _typeahead_texts(await typeahead_with_infix_teams("knight nba"))
    assert not any("Trinbago" in t for t in matched), (
        f"the multi-word branch still matches `nba` inside Tri(nba)go: {matched!r}. "
        "`knight` word-starts and `nba` does not, so the AND must fail."
    )
    # ...and the same two-term query with both terms at word starts still lands.
    kept = _typeahead_texts(await typeahead_with_infix_teams("knight riders"))
    assert any("Trinbago Knight Riders" in t for t in kept), (
        f"the multi-word branch stopped matching a genuine two-word query: {kept!r}"
    )


async def test_the_seeded_teams_that_never_collided_are_untouched(
    typeahead_with_infix_teams,
):
    """The census said 40 of 47 head terms are identical row for row. This is
    that claim, on the rows this file already had before #7381 existed.

    `bruins` and `celtics` are the file's own pre-existing team specimens, and
    neither is an infix of anything seeded. If the boundary rule reaches them,
    the escape or the anchor is wrong — for instance an unescaped term, or an
    anchor that requires the match to start the WHOLE string rather than a word.
    """
    assert any(
        "Boston Bruins" in t
        for t in _typeahead_texts(await typeahead_with_infix_teams("bruins"))
    ), "the pool specimen from LAT-P046 stopped matching"
    assert any(
        "Boston Celtics" in t
        for t in _typeahead_texts(await typeahead_with_infix_teams("celtics"))
    ), "a plain whole-word team match stopped matching"


# --------------------------------------------------------------------------
# #5773 — the outcome arm speaks for the club the registry resolved
# --------------------------------------------------------------------------
# Here because the rule is ILIKE and POSIX `~*` word boundaries over real
# outcome text, and the resolution that switches it on is the teams query the
# route runs first; neither half means anything against a mocked session.

_YANK_OUTCOME_JUNK = (
    "Who will become Prime Minister of India after next general election?",
    "WBC Flyweight Title on January 1, 2027",
    "Latin Grammy Awards: Best Urban Song",
)
_PHIL_WHOLE_WORD = "Colorado Governor winner?"
_PHIL_PREFIX_ONLY = "2027 FIFA Women's World Cup Champion"
_LEBRO_CONTROL = "Will LeBron James retire before next NBA season? (5773 control)"


@pytest.fixture
async def search_with_resolved_clubs(seeded_db, search):
    """`search`, plus the rows #5773's futures half was reported on.

    `?q=yank` on production 2026-09-25 04:5xZ resolved New York Yankees on the
    teams rail and still listed three markets reached only through an outcome
    spelling the four letters: `Priyanka Gandhi Vadra`, `Yankiel Rivera`,
    `Daddy Yankee`. `phil` carries the whole-word case (`Phil Weiser`, which must
    survive) beside a prefix-only one (`Philippines`, which the rule drops while
    `phil` resolves the Phillies). The LeBron row is the control: `lebro`
    resolves no club, so its arm must be the bare substring it always was.

    Its own fixture, not `_seed`: adding the Yankees to the shared seed would make
    `yank` resolve a club for every test in this file, and
    `test_an_interior_substring_does_not_outrank_a_real_prefix` asserts the
    Mayank row is still IN the bucket.
    """
    from sqlalchemy import select

    from app.models.models import FuturesMarket, FuturesOutcome, Sport, Team

    _engine, maker = seeded_db
    async with maker() as session:
        mlb = (
            await session.execute(select(Sport).where(Sport.key == "baseball_mlb"))
        ).scalar_one()
        session.add_all(
            [
                Team(sport_id=mlb.id, name="New York Yankees", abbreviation="NYY"),
                Team(sport_id=mlb.id, name="Philadelphia Phillies", abbreviation="PHI"),
            ]
        )
        for external_id, name, outcomes in (
            ("KXINDIAPM-5773", _YANK_OUTCOME_JUNK[0], ["Priyanka Gandhi Vadra", "Rahul Gandhi"]),
            ("KXWBCFLY-5773", _YANK_OUTCOME_JUNK[1], ["Yankiel Rivera", "Kenshiro Teraji"]),
            ("KXLATINGRAMMY-5773", _YANK_OUTCOME_JUNK[2],
             ["Daddy Yankee: Bzrp Music Sessions, Vol. 0/66", "Karol G: Si Antes Te Hubiera Conocido"]),
            ("KXCOGOV-5773", _PHIL_WHOLE_WORD, ["Phil Weiser", "Michael Bennet"]),
            ("KXWWC-5773", _PHIL_PREFIX_ONLY, ["Philippines", "Spain"]),
            ("KXLEBRON-5773", _LEBRO_CONTROL, ["Yes", "No", "LeBron James"]),
        ):
            market = FuturesMarket(
                source="kalshi",
                external_id=external_id,
                name=name,
                status="open",
                resolution_date=datetime.now(timezone.utc) + timedelta(days=90),
            )
            session.add(market)
            await session.flush()
            for outcome_name in outcomes:
                session.add(
                    FuturesOutcome(
                        market_id=market.id,
                        external_id=f"{external_id}:{outcome_name}",
                        name=outcome_name,
                        current_probability=_SEED_PRICE,
                    )
                )
        await session.commit()

    return search


async def test_a_resolved_club_keeps_its_own_market_and_sheds_the_spelling_junk(
    search_with_resolved_clubs,
):
    """#5773's specimen. The Yankees market is reached through its outcome
    `New York Yankees` and stays; every market reached only by `yank` sitting
    inside another name goes — including `Mayank`, the #4572 row the ranking fix
    could only sink."""
    payload = await search_with_resolved_clubs("yank")
    assert "New York Yankees" in [t.get("name") for t in payload.get("teams", [])], (
        "the fixture is dead: `yank` did not resolve the Yankees, so the rule under "
        "test never switched on"
    )
    names = _futures_names(payload)
    assert _YANK_REAL in names, f"the club's own market was lost: {names!r}"
    leaked = [n for n in (*_YANK_OUTCOME_JUNK, _YANK_NOISE) if n in names]
    assert not leaked, (
        f"`yank` resolved the Yankees and still served {leaked!r} through an "
        "outcome that only spells the four letters (#5773)"
    )


async def test_a_whole_word_outcome_survives_the_club_rule(search_with_resolved_clubs):
    """`phil` resolves the Phillies, and `Phil Weiser` is still a Phil. The rule
    narrows partial-word matches only; a whole word is what the reader typed."""
    names = _futures_names(await search_with_resolved_clubs("phil"))
    assert _PHIL_WHOLE_WORD in names, f"a whole-word outcome was lost: {names!r}"
    assert _PHIL_PREFIX_ONLY not in names, (
        f"`Philippines` survived while `phil` resolved a club: {names!r}. That is "
        "the named cost of the rule; if it is back, the rule did not switch on"
    )


async def test_a_query_that_resolves_no_club_keeps_the_bare_substring(
    search_with_resolved_clubs,
):
    """The control, and the reason the earlier word test was descoped: `lebro`
    is four letters into a PERSON, no registry row answers for it, and the arm
    must still reach every market that lists him."""
    payload = await search_with_resolved_clubs("lebro")
    assert not payload.get("teams"), f"`lebro` resolved a team: {payload.get('teams')!r}"
    names = _futures_names(payload)
    assert _LEBRO_CONTROL in names, (
        f"`lebro` lost the market that lists LeBron James: {names!r}. A query that "
        "resolves no club must compile the outcome arm exactly as before"
    )


# --------------------------------------------------------------------------
# #8523 — a rostered player's full name reaches his club
# --------------------------------------------------------------------------
# Here and not in a unit suite for the reason the #7381 block gives: the lookup
# is Postgres JSON (`jsonb_array_elements`, `->>`, `#>>`) over the roster column,
# and only the engine that owns those operators can say what they match.


@pytest.fixture
async def search_with_a_rostered_player(seeded_db, search):
    """`search`, plus the rows #8523 was reported on (production 2026-09-25).

    `?q=patrick mahomes` served teams 0, games 0 and futures led by novelty
    markets listing him as an outcome (Madden cover, SNL host), with his award
    markets below them. Transcribed shape, trimmed to one of each class:

        Kansas City Chiefs   NFL, roster holds him (object form) and Travis
                             Kelce (the older bare-string form — 992 of the
                             10,268 production roster entries are strings)
        Chiefs at Dolphins   scheduled, in the window
        Offensive Player of  `football`, market_tier 3 — the one that belongs
        the Year Winner?     first
        Who will host SNL    `entertainment`, market_tier 2 — why it led: tier
        Season 51?           2 sorts above tier 3 and nothing about the query
                             separates two outcome-only matches

    Its own fixture, not `_seed`, so no roster exists for any other test in this
    file to trip over.
    """
    from sqlalchemy import select

    from app.models.models import Event, FuturesMarket, FuturesOutcome, Sport, Team

    _engine, maker = seeded_db
    async with maker() as session:
        nfl = (
            await session.execute(
                select(Sport).where(Sport.key == "americanfootball_nfl")
            )
        ).scalar_one()
        session.add(
            Team(
                sport_id=nfl.id,
                name="Kansas City Chiefs",
                abbreviation="KC",
                roster_players=[
                    {"name": "Patrick Mahomes", "espn_id": "3139477"},
                    "Travis Kelce",
                ],
            )
        )
        session.add(
            Event(
                sport_id=nfl.id,
                home_team_name="Miami Dolphins",
                away_team_name="Kansas City Chiefs",
                commence_time=datetime.now(timezone.utc) + timedelta(days=3),
                status="scheduled",
            )
        )
        for external_id, name, category, tier, volume in (
            ("KXNFLOPOY-8523", "Offensive Player of the Year Winner?",
             "football", 3, 1_409_544),
            ("KXSNLHOST-8523", "Who will host Saturday Night Live Season 51?",
             "entertainment", 2, 1_641_127),
        ):
            market = FuturesMarket(
                source="kalshi",
                external_id=external_id,
                name=name,
                status="open",
                llm_sport_category=category,
                market_tier=tier,
                volume=volume,
                resolution_date=datetime.now(timezone.utc) + timedelta(days=90),
            )
            session.add(market)
            await session.flush()
            for outcome_name in ("Patrick Mahomes", "Travis Kelce"):
                session.add(
                    FuturesOutcome(
                        market_id=market.id,
                        external_id=f"{external_id}:{outcome_name}",
                        name=outcome_name,
                        current_probability=_SEED_PRICE,
                    )
                )
        await session.commit()

    return search


def _team_names(payload: dict) -> list[str]:
    return [t.get("name") for t in payload.get("teams") or []]


@pytest.mark.parametrize(
    "q", ["patrick mahomes", "Patrick Mahomes", "  patrick   MAHOMES "]
)
async def test_a_rostered_players_name_reaches_his_team_and_its_game(
    search_with_a_rostered_player, q
):
    """#8523 — the reported query, in the cases a reader types it."""
    payload = await search_with_a_rostered_player(q)
    assert "Kansas City Chiefs" in _team_names(payload), (
        f"{q!r} served teams {_team_names(payload)!r} — the roster says he is a "
        "Kansas City Chief and the page did not ask it (#8523)"
    )
    pairings = _event_pairings(payload)
    assert "Miami Dolphins vs Kansas City Chiefs" in pairings, (
        f"{q!r} served games {pairings!r} — his team resolved but its next game "
        "is missing (#8523)"
    )
    assert payload.get("did_you_mean") is None, (
        f"{q!r} was 'corrected' to {payload.get('did_you_mean')!r} — a resolved "
        "player is never a spelling to guess at"
    )


async def test_his_award_market_ranks_above_the_novelty_that_lists_him(
    search_with_a_rostered_player,
):
    """#8523 — the ranking half, and it is not a separate mechanism.

    The Chiefs' games make the sport facet NFL, and `_demote_wrong_sport` (#7259)
    sinks the `entertainment` row beneath the `football` one. Before the roster
    arm there were no games, no facet, no resolved sport, and market_tier 2 put
    SNL first.
    """
    names = _futures_names(await search_with_a_rostered_player("patrick mahomes"))
    opoy = "Offensive Player of the Year Winner?"
    snl = "Who will host Saturday Night Live Season 51?"
    assert opoy in names and snl in names, f"recall moved: {names!r}"
    assert names.index(opoy) < names.index(snl), (
        f"futures order {names!r}: the novelty still leads his award market (#8523)"
    )


async def test_the_older_bare_string_roster_form_is_read_too(
    search_with_a_rostered_player,
):
    """992 production roster entries are plain strings, not `{name: ...}`."""
    payload = await search_with_a_rostered_player("travis kelce")
    assert "Kansas City Chiefs" in _team_names(payload), (
        f"`travis kelce` served teams {_team_names(payload)!r} — a string-form "
        "roster entry was not read"
    )


@pytest.mark.parametrize(
    "q",
    [
        # A surname is not the full name (and one word is never looked up).
        "mahomes",
        # A prefix of the name is not the name.
        "patrick maho",
        # Two words that are no rostered player's name.
        "patrick kelce",
    ],
)
async def test_only_a_complete_rostered_name_resolves_a_team(
    search_with_a_rostered_player, q
):
    """#8523's controls. Each still reaches the markets through their outcome
    text, so the fixture is live — only the team must not appear."""
    payload = await search_with_a_rostered_player(q)
    assert _futures_names(payload), f"{q!r} reached no markets — the control is dead"
    assert "Kansas City Chiefs" not in _team_names(payload), (
        f"{q!r} resolved the Chiefs from a roster without naming a player in full"
    )


# --------------------------------------------------------------------------
# #8523, dropdown half — the same player, typed into /typeahead
# --------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# #8697 — a resolved team's games lead; a namesake from a teamless sport sinks
# ---------------------------------------------------------------------------


@pytest.fixture
async def search_with_a_namesake_rugby_club(seeded_db, search):
    """`?q=chiefs` on production 2026-09-25, trimmed to one of each class.

        Kansas City Chiefs          NFL team — the TEAMS card resolves it
        Exeter Chiefs v Gloucester  rugby_other, TOMORROW — led the games list
        Miami Dolphins v KC Chiefs  NFL, in 3 days — sat second
        Bath v Exeter Chiefs        rugby_other, in 5 days

    No rugby club named Chiefs is in the teams table, which is the evidence.
    """
    from sqlalchemy import select

    from app.models.models import Event, Sport, Team

    _engine, maker = seeded_db
    now = datetime.now(timezone.utc)
    async with maker() as session:
        nfl = (
            await session.execute(
                select(Sport).where(Sport.key == "americanfootball_nfl")
            )
        ).scalar_one()
        rugby = Sport(key="rugby_other", name="rugby_other")
        session.add(rugby)
        await session.flush()
        session.add(Team(sport_id=nfl.id, name="Kansas City Chiefs", abbreviation="KC"))
        for sport_id, home, away, days in (
            (rugby.id, "Exeter Chiefs", "Gloucester", 1),
            (nfl.id, "Miami Dolphins", "Kansas City Chiefs", 3),
            (rugby.id, "Bath", "Exeter Chiefs", 5),
        ):
            session.add(
                Event(
                    sport_id=sport_id,
                    home_team_name=home,
                    away_team_name=away,
                    commence_time=now + timedelta(days=days),
                    status="scheduled",
                )
            )
        await session.commit()
    return search


def _game_pairs(payload: dict) -> list[str]:
    return [
        f"{r.get('home_team') or r.get('home_team_name')} v "
        f"{r.get('away_team') or r.get('away_team_name')}"
        for r in payload.get("results") or []
    ]


async def test_the_resolved_teams_game_leads_a_namesakes_rugby_match(
    search_with_a_namesake_rugby_club,
):
    payload = await search_with_a_namesake_rugby_club("chiefs")
    assert [t.get("name") for t in payload.get("teams") or []] == ["Kansas City Chiefs"]
    games = _game_pairs(payload)
    assert games[0] == "Miami Dolphins v Kansas City Chiefs", games
    # Sunk, never dropped — and still in kickoff order among themselves.
    assert games[1:] == ["Exeter Chiefs v Gloucester", "Bath v Exeter Chiefs"], games


async def test_without_the_key_the_namesake_leads_again(
    search_with_a_namesake_rugby_club, monkeypatch,
):
    """Strawman: remove the key and tomorrow's rugby match is first again —
    the fixture reproduces the defect, so the test above testifies."""
    from app.routes import events as events_module

    monkeypatch.setattr(
        events_module, "_event_teamless_sport_order_key", lambda *_: None
    )
    games = _game_pairs(await search_with_a_namesake_rugby_club("chiefs"))
    assert games[0] == "Exeter Chiefs v Gloucester", games


async def test_a_query_that_resolves_no_team_keeps_kickoff_order(
    search_with_a_namesake_rugby_club,
):
    """`exeter` matches no team row, so the evidence is disarmed."""
    games = _game_pairs(await search_with_a_namesake_rugby_club("exeter"))
    assert games == ["Exeter Chiefs v Gloucester", "Bath v Exeter Chiefs"], games


# ---------------------------------------------------------------------------
# #8738 — the games list follows the TEAMS card's leader among real namesakes
# ---------------------------------------------------------------------------


@pytest.fixture
async def search_with_a_namesake_hockey_club(seeded_db, search):
    """`?q=lakers` on production 2026-09-25, trimmed to one of each class.

        Los Angeles Lakers          NBA team — the card leads with it (marquee)
        Växjö Lakers                SHL team — a REAL club, so #8697 cannot sink it
        Växjö Lakers v HV71         SHL, TOMORROW — led the games list
        Boston Celtics v LA Lakers  NBA, in 2 days (the base seed's event)
        Frölunda HC v Växjö Lakers  SHL, in 3 days
    """
    from sqlalchemy import select

    from app.models.models import Event, Sport, Team

    _engine, maker = seeded_db
    now = datetime.now(timezone.utc)
    async with maker() as session:
        nba = (
            await session.execute(select(Sport).where(Sport.key == "basketball_nba"))
        ).scalar_one()
        shl = Sport(key="icehockey_sweden_hockey_league", name="SHL")
        session.add(shl)
        await session.flush()
        session.add_all([
            Team(sport_id=nba.id, name="Los Angeles Lakers", abbreviation="LAL"),
            Team(sport_id=shl.id, name="Växjö Lakers", abbreviation="VLH"),
        ])
        for home, away, delta, status in (
            ("Växjö Lakers", "HV71", timedelta(days=1), "scheduled"),
            ("Frölunda HC", "Växjö Lakers", timedelta(days=3), "scheduled"),
        ):
            session.add(
                Event(
                    sport_id=shl.id,
                    home_team_name=home,
                    away_team_name=away,
                    commence_time=now + delta,
                    status=status,
                )
            )
        await session.commit()
    return search


async def test_the_team_cards_leader_leads_a_real_namesakes_games(
    search_with_a_namesake_hockey_club,
):
    payload = await search_with_a_namesake_hockey_club("lakers")
    assert [t.get("name") for t in payload.get("teams") or []][0] == "Los Angeles Lakers"
    games = _game_pairs(payload)
    # Within a state the leader's game is first; the namesake's games are sunk,
    # never dropped, and keep kickoff order among themselves.
    assert games == [
        "Boston Celtics v Los Angeles Lakers",
        "Växjö Lakers v HV71",
        "Frölunda HC v Växjö Lakers",
    ], games


async def test_without_the_lead_key_the_namesake_leads_again(
    search_with_a_namesake_hockey_club, monkeypatch,
):
    """Strawman: remove the key and tomorrow's SHL game is ahead of the Lakers
    again — the fixture reproduces the defect, so the test above testifies."""
    from app.routes import events as events_module

    monkeypatch.setattr(events_module, "_team_card_lead_order_key", lambda *_: None)
    games = _game_pairs(await search_with_a_namesake_hockey_club("lakers"))
    assert games[0] == "Växjö Lakers v HV71", games


async def test_a_query_naming_the_namesake_follows_it(search_with_a_namesake_hockey_club):
    """`växjö lakers`: the SHL club outranks on text — its games lead."""
    games = _game_pairs(await search_with_a_namesake_hockey_club("växjö lakers"))
    assert "Boston Celtics v Los Angeles Lakers" not in games[:2], games


@pytest.fixture
async def typeahead_with_a_rostered_player(search_with_a_rostered_player, typeahead):
    """`typeahead` over the same seed as `search_with_a_rostered_player`.

    The roster index is PROCESS state (`_roster_player_team_ids`), and every
    test here gets a fresh database, so it is expired on the way in and out: an
    index built over another test's rows would answer with that test's ids.
    """
    from app.routes import events as events_route

    events_route._roster_index_expires_at = 0.0
    yield typeahead
    events_route._roster_index_expires_at = 0.0


@pytest.fixture
async def search_with_bears_namesakes(seeded_db, search):
    """#12366: Chicago's schedule beside a live college and a newer final."""
    from sqlalchemy import select
    from zoneinfo import ZoneInfo

    from app.models.models import Event, Sport, Team

    _engine, maker = seeded_db
    now = datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York"))

    def on_day(days):
        return (now + timedelta(days=days)).replace(
            hour=12, minute=0, second=0, microsecond=0,
        )

    # Keep the live fixture on today's Eastern calendar date even during the
    # first five minutes after 00:00 America/New_York (when `now - 5m` would
    # fall on yesterday Eastern and drop out of `"bears today"`).
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    live_kickoff = max(now - timedelta(minutes=5), day_start)

    async with maker() as session:
        sports = {
            row.key: row
            for row in (await session.execute(select(Sport))).scalars().all()
        }
        for key, name, aliases in (
            ("americanfootball_nfl", "Chicago Bears", ["Bears"]),
            ("basketball_ncaab", "Maine Black Bears", ["Black Bears"]),
            ("basketball_wncaab", "Missouri State Bears", ["Bears"]),
        ):
            session.add(Team(
                sport_id=sports[key].id, name=name, alternate_names=aliases,
            ))
        for key, home, away, kickoff, status in (
            ("americanfootball_nfl", "Chicago Bears", "New Orleans Saints", on_day(1), "scheduled"),
            ("americanfootball_nfl", "Detroit Lions", "Chicago Bears", on_day(8), "scheduled"),
            ("americanfootball_nfl", "Chicago Bears", "Tampa Bay Buccaneers", on_day(-2), "completed"),
            ("basketball_ncaab", "Maine Black Bears", "Manhattan Jaspers", live_kickoff, "live"),
            ("basketball_wncaab", "Wyoming Cowgirls", "Missouri State Bears", on_day(-1), "completed"),
        ):
            session.add(Event(
                sport_id=sports[key].id, home_team_name=home, away_team_name=away,
                commence_time=kickoff, status=status,
                home_score=9 if status != "scheduled" else None,
                away_score=8 if status != "scheduled" else None,
            ))
        await session.commit()
    return search


async def test_bears_names_its_franchise_before_live_and_newer_college_games(
    search_with_bears_namesakes,
):
    payload = await search_with_bears_namesakes("bears")
    assert payload["teams"][0]["name"] == "Chicago Bears"
    assert _game_pairs(payload) == [
        "Chicago Bears v New Orleans Saints",
        "Detroit Lions v Chicago Bears",
        "Chicago Bears v Tampa Bay Buccaneers",
        "Maine Black Bears v Manhattan Jaspers",
        "Wyoming Cowgirls v Missouri State Bears",
    ]


async def test_bears_franchise_order_is_applied_before_the_page_cut(
    search_with_bears_namesakes,
):
    first = await search_with_bears_namesakes("bears", per_page=2, page=1)
    second = await search_with_bears_namesakes("bears", per_page=2, page=2)
    assert _game_pairs(first) == [
        "Chicago Bears v New Orleans Saints", "Detroit Lions v Chicago Bears",
    ]
    assert _game_pairs(second)[0] == "Chicago Bears v Tampa Bay Buccaneers"


async def test_bears_today_keeps_the_readers_explicit_day_ahead_of_the_club(
    search_with_bears_namesakes,
):
    payload = await search_with_bears_namesakes("bears today")
    assert _game_pairs(payload)[0] == "Maine Black Bears v Manhattan Jaspers"


async def test_naming_a_bears_college_keeps_its_game(
    search_with_bears_namesakes,
):
    payload = await search_with_bears_namesakes("maine black bears")
    assert _game_pairs(payload) == ["Maine Black Bears v Manhattan Jaspers"]


async def test_bears_explicit_college_sport_keeps_its_game(
    search_with_bears_namesakes,
):
    payload = await search_with_bears_namesakes("bears", sport="basketball_ncaab")
    assert _game_pairs(payload) == ["Maine Black Bears v Manhattan Jaspers"]


async def test_an_unfinished_bears_nickname_keeps_the_existing_state_order(
    search_with_bears_namesakes,
):
    payload = await search_with_bears_namesakes("bear")
    assert _game_pairs(payload)[0] == "Maine Black Bears v Manhattan Jaspers"


async def test_two_exact_giants_franchises_keep_the_live_game_first(seeded_db, search):
    from sqlalchemy import select

    from app.models.models import Event, Sport, Team

    _engine, maker = seeded_db
    now = datetime.now(timezone.utc)
    async with maker() as session:
        nfl = (await session.execute(
            select(Sport).where(Sport.key == "americanfootball_nfl")
        )).scalar_one()
        mlb = (await session.execute(
            select(Sport).where(Sport.key == "baseball_mlb")
        )).scalar_one()
        session.add_all([
            Team(sport_id=nfl.id, name="New York Giants", alternate_names=["Giants"]),
            Team(sport_id=mlb.id, name="San Francisco Giants", alternate_names=["Giants"]),
            Event(
                sport_id=nfl.id, home_team_name="New York Giants",
                away_team_name="Philadelphia Eagles", status="scheduled",
                commence_time=now + timedelta(days=1),
            ),
            Event(
                sport_id=mlb.id, home_team_name="San Francisco Giants",
                away_team_name="Los Angeles Dodgers", status="live",
                commence_time=now - timedelta(hours=1), home_score=1, away_score=0,
            ),
        ])
        await session.commit()
    assert _game_pairs(await search("giants")) == [
        "San Francisco Giants v Los Angeles Dodgers",
        "New York Giants v Philadelphia Eagles",
    ]


def _typeahead_rows(payload) -> list[tuple[str, str]]:
    items = payload.get("suggestions", []) if isinstance(payload, dict) else payload
    return [(i.get("type"), i.get("text")) for i in items if isinstance(i, dict)]


async def test_the_dropdown_offers_a_rostered_players_team_and_its_game(
    typeahead_with_a_rostered_player,
):
    """#8523 — `patrick mahomes` in the search box: his club, then its game.

    Production before (2026-09-25 04:1xZ): five novelty markets, no team, no
    game. The club must also LEAD the novelty that lists him — it carries his
    name as scorer evidence, so a club row sitting under the SNL market would
    mean the evidence never reached the scorer.
    """
    rows = _typeahead_rows(await typeahead_with_a_rostered_player("patrick mahomes"))
    texts = [t for _, t in rows]
    assert ("team", "Kansas City Chiefs") in rows, (
        f"no Chiefs row in the dropdown: {rows!r} (#8523)"
    )
    assert any(k == "event" and "Kansas City Chiefs" in t for k, t in rows), (
        f"the Chiefs resolved but their next game is missing: {rows!r} (#8523)"
    )
    snl = "Who will host Saturday Night Live Season 51?"
    if snl in texts:
        assert texts.index("Kansas City Chiefs") < texts.index(snl), (
            f"the club ranks below a novelty that merely lists him: {rows!r}"
        )


async def test_the_dropdown_ranks_his_teams_game_above_the_novelties(
    typeahead_with_a_rostered_player,
):
    """#8523 — the GAME leads the novelties too, not only the club.

    The test above let the game sit anywhere, and production served it LAST
    (2026-09-25 05:5xZ): club, then Madden / SNL / wedding / two Google-search
    markets, then "Kansas City Chiefs at Miami Dolphins". The game's own name
    holds no word of the query, so without the player's alias it scores the
    fragment class, under every market that lists him as an outcome.
    """
    rows = _typeahead_rows(await typeahead_with_a_rostered_player("patrick mahomes"))
    kinds = [k for k, _ in rows]
    assert "event" in kinds and "futures" in kinds, f"recall moved: {rows!r}"
    game_at = kinds.index("event")
    first_market_at = kinds.index("futures")
    assert game_at < first_market_at, (
        f"the Chiefs' game ranks under a market that merely lists him: {rows!r} (#8523)"
    )
    assert rows[game_at - 1] == ("team", "Kansas City Chiefs"), (
        f"the game is not directly under its club: {rows!r} (#8523)"
    )


async def test_the_dropdown_reads_the_bare_string_roster_form(
    typeahead_with_a_rostered_player,
):
    rows = _typeahead_rows(await typeahead_with_a_rostered_player("travis kelce"))
    assert ("team", "Kansas City Chiefs") in rows, rows


@pytest.mark.parametrize("q", ["mahomes", "patrick maho", "patrick kelce"])
async def test_the_dropdown_resolves_a_team_only_from_a_complete_rostered_name(
    typeahead_with_a_rostered_player, q
):
    """No liveness assert, unlike `/search`'s controls: the dropdown ANDs every
    word, so `patrick kelce` legitimately reaches nothing. The control is live
    anyway, because the roster rescue is gated on an EMPTY TEAM POOL only, which
    every one of these queries has."""
    rows = _typeahead_rows(await typeahead_with_a_rostered_player(q))
    assert ("team", "Kansas City Chiefs") not in rows, (
        f"{q!r} resolved the Chiefs from a roster without naming a player in full"
    )


# --------------------------------------------------------------------------
# #4615 — a resolved team's own game sits directly under the team, above its props
# --------------------------------------------------------------------------


@pytest.fixture
async def typeahead_with_a_team_and_its_inning_markets(seeded_db, typeahead):
    """The `dodg` rows from production 2026-09-25 07:30Z (`6e2f96cb`).

    Dodgers card, then the game's own parent market and four "Nth Inning Winner"
    markets, then tonight's game LAST: the fixture was already in the pool, so
    the lead-team arm never marked it, and `query_names_participant` refuses the
    prefix `dodg` (and the fold `dodger`), so it stayed a plain `event` under
    `futures`. Its own fixture, not `_seed`, so no other test sees a Dodgers row.
    """
    from sqlalchemy import select

    from app.models.models import Event, FuturesMarket, FuturesOutcome, Sport, Team

    _engine, maker = seeded_db
    async with maker() as session:
        mlb = (
            await session.execute(select(Sport).where(Sport.key == "baseball_mlb"))
        ).scalar_one()
        dodgers = Team(
            sport_id=mlb.id,
            name="Los Angeles Dodgers",
            abbreviation="LAD",
            alternate_names=["Los Angeles", "Dodgers", "LAD"],
        )
        session.add(dodgers)
        await session.flush()
        session.add(
            Event(
                sport_id=mlb.id,
                home_team_name="San Francisco Giants",
                away_team_name="Los Angeles Dodgers",
                away_team_id=dodgers.id,
                commence_time=datetime.now(timezone.utc) + timedelta(hours=6),
                status="scheduled",
            )
        )
        parent = "Los Angeles Dodgers vs. San Francisco Giants"
        for suffix in ("", " - 1st Inning Winner", " - 3rd Inning Winner",
                       " - 4th Inning Winner", " - 5th Inning Winner"):
            external_id = f"KXMLBGAME-4615{suffix.replace(' ', '')}"
            market = FuturesMarket(
                source="kalshi",
                external_id=external_id,
                name=f"{parent}{suffix}",
                status="open",
                llm_sport_category="baseball",
                market_tier=3,
                volume=50_000,
                resolution_date=datetime.now(timezone.utc) + timedelta(days=1),
            )
            session.add(market)
            await session.flush()
            for outcome_name in ("Los Angeles Dodgers", "San Francisco Giants"):
                session.add(
                    FuturesOutcome(
                        market_id=market.id,
                        external_id=f"{external_id}:{outcome_name}",
                        name=outcome_name,
                        current_probability=_SEED_PRICE,
                    )
                )
        await session.commit()

    return typeahead


_DODGERS_GAME = ("event", "Los Angeles Dodgers at San Francisco Giants")


@pytest.mark.parametrize("q", ["dodg", "dodger"])
async def test_a_resolved_teams_game_sits_directly_under_it(
    typeahead_with_a_team_and_its_inning_markets, q
):
    """🔴 THE SHIP. `dodg` is the production specimen (MC1B, the unfinished alias);
    `dodger` is the `yankee` shape (the whole alias through the plural fold)."""
    rows = _typeahead_rows(await typeahead_with_a_team_and_its_inning_markets(q))
    kinds = [k for k, _ in rows]
    assert "futures" in kinds, f"{q!r}: recall moved, no inning markets: {rows!r}"
    assert rows[:2] == [("team", "Los Angeles Dodgers"), _DODGERS_GAME], (
        f"{q!r}: the Dodgers' game is not directly under the Dodgers: {rows!r} (#4615)"
    )


async def test_a_team_the_query_only_lands_on_keeps_market_before_game(
    typeahead_with_a_team_and_its_inning_markets,
):
    """The control arm: the same team leads, the gate stays SHUT. `angel` lands on
    the Dodgers only as a prefix of the token "Angeles" (MC2) — not a whole owned
    name, not the unfinished form of one — so their game keeps ruling 041's
    market > event, exactly as before #4615.

    Not `angeles`: that is a whole word of "Los Angeles Dodgers", so #4411's
    `query_names_participant` already promotes every Los Angeles game for it,
    and a control there would pass or fail for a reason the gate never touched.
    """
    rows = _typeahead_rows(await typeahead_with_a_team_and_its_inning_markets("angel"))
    kinds = [k for k, _ in rows]
    # The Dodgers are still the route's lead team here (the only club `angel`
    # reaches) even though their MC2 card falls under the page cut: forcing the
    # gate open turns this test red, which is what proves it testifies.
    assert _DODGERS_GAME in rows and "futures" in kinds, (
        f"the control is dead — `angel` reached no game or no market: {rows!r}"
    )
    assert kinds.index("futures") < rows.index(_DODGERS_GAME), (
        f"`angel` promoted the game over the market: {rows!r} (#4615 gate leaked)"
    )


# ---------------------------------------------------------------------------
# #8704 — the collapse refill reads the rows the window's statement already has
# ---------------------------------------------------------------------------

#: 25 copies of one question rank first (tier 1, top volume), so the 20-row
#: window dedups to ONE answer row and the collapse refill fires; 45 distinct
#: questions follow. Tier<=1 therefore holds 70 rows — more than rank 60 — so
#: the window statement's own spare rows ARE the refill (`skipped` + full page).
_REFILL_WORDS = (
    "alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima "
    "mike november oscar papa quebec romeo sierra tango uniform victor whiskey "
    "xray yankee zulu amber cobalt denim ember fern garnet harbor ivory jade "
    "kelp lotus maple nectar onyx pearl quartz raven slate topaz"
).split()


@pytest.fixture
async def search_with_a_collapsing_window(seeded_db):
    """`/api/events/search?debug_timing=1` over a corpus whose window collapses."""
    from httpx import ASGITransport, AsyncClient

    from app.dependencies.auth import get_optional_user
    from app.main import app
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.services.database import get_db, get_db_rw

    _engine, maker = seeded_db
    names = [("Qzunited Cup Winner?", 1, 10_000_000 - i) for i in range(25)]
    names += [
        (f"Qzunited {word.title()} Trophy Winner?", 2, 1_000_000 - i)
        for i, word in enumerate(_REFILL_WORDS[:45])
    ]
    async with maker() as session:
        for i, (name, tier, volume) in enumerate(names):
            market = FuturesMarket(
                source="kalshi",
                external_id=f"KXQZUNITED-8704-{i}",
                name=name,
                status="open",
                market_tier=tier,
                volume=volume,
                resolution_date=datetime.now(timezone.utc) + timedelta(days=90),
            )
            session.add(market)
            await session.flush()
            session.add(
                FuturesOutcome(
                    market_id=market.id,
                    external_id=f"KXQZUNITED-8704-{i}:yes",
                    name="Yes",
                    current_probability=_SEED_PRICE,
                )
            )
        await session.commit()

    async def _override():
        async with maker() as session:
            yield session

    app.dependency_overrides[get_db] = _override
    app.dependency_overrides[get_db_rw] = _override
    app.dependency_overrides[get_optional_user] = lambda: None
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:

        async def _do(q: str) -> dict:
            resp = await client.get(
                "/api/events/search", params={"q": q, "debug_timing": 1}
            )
            assert resp.status_code == 200, f"{q!r} -> HTTP {resp.status_code}"
            return resp.json()

        yield _do
    app.dependency_overrides.clear()


def _futures_names(payload: dict) -> list[str]:
    return [f.get("name") or f.get("question") for f in payload.get("futures") or []]


async def test_a_collapsed_window_refills_from_rows_already_fetched(
    search_with_a_collapsing_window,
):
    payload = await search_with_a_collapsing_window("qzunited")
    timing = payload.get("debug_timing") or {}
    assert timing.get("futures_outcome_arm") == "skipped", timing
    assert timing.get("futures_refill_source") == "window", timing
    names = _futures_names(payload)
    assert names[0] == "Qzunited Cup Winner?", names
    assert names.count("Qzunited Cup Winner?") == 1, names
    assert len(names) >= 10, f"the refill did not fill the page: {names!r}"


async def test_the_refill_from_the_window_serves_what_the_refill_query_served(
    search_with_a_collapsing_window, monkeypatch,
):
    """Strawman control: force today's query path and compare the served page."""
    from app.routes import events as events_module

    fast = await search_with_a_collapsing_window("qzunited")
    monkeypatch.setattr(events_module, "_futures_refill_in_hand", lambda *_: None)
    slow = await search_with_a_collapsing_window("qzunited")
    assert (slow.get("debug_timing") or {}).get("futures_refill_source") == "query"
    assert _futures_names(fast) == _futures_names(slow)
    assert [f.get("id") for f in fast["futures"]] == [
        f.get("id") for f in slow["futures"]
    ]


# ---------------------------------------------------------------------------
# #8756 — `eagles` shows the Philadelphia Eagles on the teams card
# ---------------------------------------------------------------------------

#: Six college rows that say "Eagles" THREE times across name + aliases — they
#: score 4.5 on `ts_rank_cd`, above Philadelphia's 3.0 (name + one alias).
_EAGLES_REPEATERS = (
    ("American Eagles", ["Eagles", "American", "American University Eagles"]),
    ("Coppin St Eagles", ["Eagles", "Coppin St", "Coppin State Eagles"]),
    ("Morehead St Eagles", ["Morehead State Eagles", "Eagles", "Morehead St"]),
    ("Georgia Southern Eagles", ["Eagles", "GA Southern", "Georgia Southern Eagles"]),
    ("Eastern Washington Eagles", ["Eagles", "E Washington", "Eastern Washington Eagles"]),
    ("Boston College Eagles", ["Eagles", "Boston College", "Boston College Eagles"]),
)
#: Twenty rows tied with Philadelphia at 3.0 whose names sort BEFORE it — so the
#: old `rank, name` window put Philadelphia at row 27 of 25 (production: 26).
_EAGLES_TIES = tuple(
    (f"{school} Eagles", ["Eagles", school])
    for school in (
        "Abilene", "Akron", "Albany", "Alcorn", "Auburn", "Ball", "Baylor",
        "Belmont", "Brown", "Butler", "Campbell", "Canisius", "Cornell",
        "Dayton", "Drake", "Elon", "Furman", "Hofstra", "Idaho", "Lamar",
    )
)


@pytest.fixture
async def search_with_many_eagles(seeded_db, search):
    """`?q=eagles` on production 2026-09-26, reduced to its shape (#8756)."""
    from sqlalchemy import select

    from app.models.models import Sport, Team

    _engine, maker = seeded_db
    async with maker() as session:
        # Both sports are in the base seed.
        sports = {
            s.key: s
            for s in (
                await session.execute(
                    select(Sport).where(
                        Sport.key.in_(("americanfootball_nfl", "basketball_ncaab"))
                    )
                )
            ).scalars()
        }
        nfl, ncaab = sports["americanfootball_nfl"], sports["basketball_ncaab"]
        session.add(
            Team(
                sport_id=nfl.id, name="Philadelphia Eagles",
                abbreviation="PHI", alternate_names=["Eagles"],
            )
        )
        for name, aliases in _EAGLES_REPEATERS + _EAGLES_TIES:
            session.add(Team(sport_id=ncaab.id, name=name, alternate_names=aliases))
        await session.commit()
    return search


def _team_names(payload: dict) -> list[str]:
    return [t.get("name") for t in payload.get("teams") or []]


async def test_eagles_leads_the_teams_card_with_the_philadelphia_eagles(
    search_with_many_eagles,
):
    teams = _team_names(await search_with_many_eagles("eagles"))
    assert teams[0] == "Philadelphia Eagles", teams
    assert len(teams) == 5, teams


async def test_without_the_marquee_tiebreak_philadelphia_is_never_fetched(
    search_with_many_eagles, monkeypatch,
):
    """Strawman: the old `rank, name` window. Philadelphia sorts past row 25, so
    no ranking below can reach it — the fixture reproduces the defect."""
    from sqlalchemy import literal

    from app.routes import events as events_module

    monkeypatch.setattr(events_module, "_team_marquee_order", lambda: literal(0))
    teams = _team_names(await search_with_many_eagles("eagles"))
    assert "Philadelphia Eagles" not in teams, teams


async def test_a_query_naming_a_college_keeps_the_college_first(
    search_with_many_eagles,
):
    """Control: the scorer still ranks text first — `american eagles` is not
    handed to the NFL club because it is marquee."""
    teams = _team_names(await search_with_many_eagles("american eagles"))
    assert teams[0] == "American Eagles", teams


# ---------------------------------------------------------------------------
# #8765 — the `eagles` games list follows the club the teams card leads with
# ---------------------------------------------------------------------------


@pytest.fixture
async def search_with_many_eagles_and_games(seeded_db, search_with_many_eagles):
    """#8756's full window plus the games production listed, 2026-09-26:

        NC Dinos v Hanwha Eagles           KBO, TOMORROW — led the games list
        American Eagles v Navy             NCAAB, tomorrow + 1h
        Philadelphia Eagles v Dallas ...   NFL, in 2 days — the card's leader
    """
    from sqlalchemy import select

    from app.models.models import Event, Sport, Team

    _engine, maker = seeded_db
    now = datetime.now(timezone.utc)
    async with maker() as session:
        sports = {
            s.key: s
            for s in (
                await session.execute(
                    select(Sport).where(
                        Sport.key.in_(("americanfootball_nfl", "basketball_ncaab"))
                    )
                )
            ).scalars()
        }
        kbo = Sport(key="baseball_kbo", name="KBO")
        session.add(kbo)
        await session.flush()
        session.add(Team(sport_id=kbo.id, name="Hanwha Eagles", alternate_names=["Eagles"]))
        for sport, home, away, delta in (
            (kbo, "NC Dinos", "Hanwha Eagles", timedelta(days=1)),
            (sports["basketball_ncaab"], "American Eagles", "Navy Midshipmen",
             timedelta(days=1, hours=1)),
            (sports["americanfootball_nfl"], "Philadelphia Eagles", "Dallas Cowboys",
             timedelta(days=2)),
        ):
            session.add(
                Event(
                    sport_id=sport.id,
                    home_team_name=home,
                    away_team_name=away,
                    commence_time=now + delta,
                    status="scheduled",
                )
            )
        await session.commit()
    return search_with_many_eagles


async def test_eagles_games_lead_with_the_cards_philadelphia_eagles(
    search_with_many_eagles_and_games,
):
    payload = await search_with_many_eagles_and_games("eagles")
    assert _team_names(payload)[0] == "Philadelphia Eagles"
    games = _game_pairs(payload)
    # A key, never a filter: the namesakes' games stay, in kickoff order.
    assert games[:3] == [
        "Philadelphia Eagles v Dallas Cowboys",
        "NC Dinos v Hanwha Eagles",
        "American Eagles v Navy Midshipmen",
    ], games


async def test_with_the_full_window_disarm_the_kbo_game_leads_again(
    search_with_many_eagles_and_games, monkeypatch,
):
    """Strawman: the pre-#8765 rule switched the key off on a FULL window —
    the fixture's window is full, and tomorrow's KBO game leads again."""
    from app.routes import events as events_module

    real = events_module._team_card_lead_sport_keys

    def disarm_when_full(rows, query):
        if rows and len(rows) >= events_module._SEARCH_TEAM_WINDOW:
            return None
        return real(rows, query)

    monkeypatch.setattr(events_module, "_team_card_lead_sport_keys", disarm_when_full)
    games = _game_pairs(await search_with_many_eagles_and_games("eagles"))
    assert games[0] == "NC Dinos v Hanwha Eagles", games


async def test_a_query_naming_a_college_leads_with_the_colleges_game(
    search_with_many_eagles_and_games,
):
    """Control: `american eagles` — the card leads with the college, and so do
    the games; the NFL club is not followed because it is marquee."""
    payload = await search_with_many_eagles_and_games("american eagles")
    assert _team_names(payload)[0] == "American Eagles"
    assert _game_pairs(payload)[0] == "American Eagles v Navy Midshipmen", _game_pairs(payload)


# --------------------------------------------------------------------------
# #14459 — searching any open market by its own displayed name finds it
# --------------------------------------------------------------------------


@pytest.fixture
async def search_own_name_corpus(seeded_db, search):
    """Seed a sample of open markets including display-renamed 108326 and
    punctuation/year-colon titles (`UEFA EURO 2028: Winner`, `U.S.` titles)."""
    from app.models.models import FuturesMarket, FuturesOutcome

    _engine, maker = seeded_db
    future_date = datetime.now(timezone.utc) + timedelta(days=365)
    async with maker() as session:
        specs = [
            (108326, "kalshi", "KXPRESPERSON-28", "2028 U.S. Presidential Election winner?", 1, 5_000_000.0, "Jon Ossoff"),
            (None, "kalshi", "KXPRESPRIOROFFICE-29FEB01", "Prior offices of the President inaugurated in 2029?", 2, 50_000.0, "Senator"),
            (None, "kalshi", "kalshi-pres-winner-2028", "Presidential Election Winner 2028", 1, 10_000_000.0, "Candidate A"),
            (None, "polymarket", "poly-euro-2028", "UEFA EURO 2028: Winner", 1, 200_000.0, "Spain"),
            (None, "polymarket", "poly-pgl-2026", "PGL Major Singapore 2026: Winner", 1, 150_000.0, "Vitality"),
            (None, "kalshi", "kalshi-us-senate-2028", "2028 U.S. Senate winner?", 1, 400_000.0, "Democratic"),
            (None, "kalshi", "kalshi-aliens-confirm", "Will the U.S. confirm that aliens exist?", 2, 300_000.0, "Yes"),
        ]
        for mid, src, ext_id, raw_name, tier, vol, out_name in specs:
            kwargs = dict(
                source=src,
                external_id=ext_id,
                name=raw_name,
                status="open",
                market_tier=tier,
                volume=vol,
                category="politics",
                llm_sport_category="politics",
                resolution_date=future_date,
            )
            if mid is not None:
                kwargs["id"] = mid
            m = FuturesMarket(**kwargs)
            session.add(m)
            await session.flush()
            session.add(
                FuturesOutcome(
                    market_id=m.id,
                    external_id=f"{ext_id}:{out_name}",
                    name=out_name,
                    current_probability=_SEED_PRICE,
                )
            )
        await session.commit()
    return search


async def test_open_markets_are_found_first_three_by_own_displayed_name(
    search_own_name_corpus,
):
    """Class guard (#14459): typing a market's own displayed name returns it
    within the top 3 futures (and 1st for exact displayed title)."""
    samples = [
        ("Who will be inaugurated U.S. president in 2029?", 108326, True),
        ("Who will be inaugurated U.S. president in 2029", 108326, True),
        ("Prior offices of the President inaugurated in 2029?", None, True),
        ("UEFA EURO 2028: Winner", None, True),
        ("PGL Major Singapore 2026: Winner", None, True),
        ("2028 U.S. Senate winner?", None, True),
        ("Will the U.S. confirm that aliens exist?", None, True),
    ]
    for query, expected_id, must_be_first in samples:
        payload = await search_own_name_corpus(query)
        futs = payload.get("futures") or []
        if expected_id is not None:
            ids = [f["id"] for f in futs]
            assert expected_id in ids[:3], (query, ids)
            if must_be_first:
                assert ids[0] == expected_id, (query, ids)
        else:
            names = [f["name"] for f in futs]
            assert query in names[:3], (query, names)
            if must_be_first:
                assert names[0] == query, (query, names)


async def test_14459_table_queries_return_inauguration_market(search_own_name_corpus):
    """Every query in #14459 returns market 108326 (first when naming it)."""
    for q in (
        "Who will be inaugurated U.S. president in 2029",
        "inaugurated U.S. president",
        "who will be inaugurated president",
        "inaugurated",
    ):
        payload = await search_own_name_corpus(q)
        ids = [f["id"] for f in (payload.get("futures") or [])]
        assert ids and ids[0] == 108326, (q, ids)

    for q in ("president 2029", "president", "2028 presidential election"):
        payload = await search_own_name_corpus(q)
        ids = [f["id"] for f in (payload.get("futures") or [])]
        assert 108326 in ids[:3], (q, ids)


# --------------------------------------------------------------------------
# #14522 — "elections", "rain", and "weather" lead with what a person means
# --------------------------------------------------------------------------


@pytest.fixture
async def search_everyday_words_corpus(seeded_db, search):
    """Seed Postgres futures matching #14522's three everyday queries."""
    from app.models.models import FuturesMarket, FuturesOutcome

    _engine, maker = seeded_db
    future_date = datetime.now(timezone.utc) + timedelta(days=365)
    async with maker() as session:
        specs = [
            # `elections`: singular US marquee vs lower-volume foreign plural titles
            ("kalshi-us-pres-2028", "Presidential Election Winner 2028", 1, 600_000_000.0, "politics", "Donald Trump", 0.50),
            ("kalshi-us-inaug-2029", "2028 U.S. Presidential Election winner?", 1, 56_000_000.0, "politics", "JD Vance", 0.35),
            ("kalshi-us-senate-control", "U.S. Senate control after 2026 election?", 1, 15_000_000.0, "politics", "Republican", 0.60),
            ("kalshi-italy-elec", "Italy general elections winner?", 1, 100_000.0, "politics", "Meloni", 0.55),
            ("kalshi-taiwan-elec", "Taiwan Local Elections winner?", 1, 80_000.0, "politics", "KMT", 0.50),
            # `rain` / `weather`
            ("kalshi-rain-dec3", "Where will it rain on Dec 3, 2026?", 2, 180_000.0, "weather", "Seattle", 0.55),
            ("kalshi-weather-disasters", "Will the US break its record for billion-dollar weather and climate disasters in 2026?", 2, 250_000.0, "weather", "Yes", 0.40),
            ("kalshi-grammy-poetry", "Grammy Winner: Best Spoken Word Poetry Album", 1, 50_000.0, "entertainment", "the color of rain", 0.25),
            ("kalshi-weather-delay", "Miami vs Denver: Weather Delay", 5, 500_000.0, "football", "Yes", 0.20),
            ("kalshi-delta-earnings", "What will Delta Air Lines say during their next earnings call?", 2, 1_000_000.0, "economics", "Weather", 0.62),
        ]
        for ext_id, name, tier, vol, cat, out_name, out_prob in specs:
            m = FuturesMarket(
                source="kalshi",
                external_id=ext_id,
                name=name,
                status="open",
                market_tier=tier,
                volume=vol,
                category=cat,
                llm_sport_category=cat,
                resolution_date=future_date,
            )
            session.add(m)
            await session.flush()
            session.add(
                FuturesOutcome(
                    market_id=m.id,
                    external_id=f"{ext_id}:{out_name}",
                    name=out_name,
                    current_probability=out_prob,
                )
            )
        await session.commit()
    return search


async def test_14522_elections_rain_weather_lead_top_three(
    search_everyday_words_corpus,
):
    elec_names = [
        f["name"]
        for f in (await search_everyday_words_corpus("elections")).get("futures") or []
    ]
    assert "Presidential Election Winner 2028" in elec_names[:3], elec_names
    assert elec_names[0] == "Presidential Election Winner 2028", elec_names

    rain_names = [
        f["name"]
        for f in (await search_everyday_words_corpus("rain")).get("futures") or []
    ]
    assert rain_names[0] == "Where will it rain on Dec 3, 2026?", rain_names

    weather_names = [
        f["name"]
        for f in (await search_everyday_words_corpus("weather")).get("futures") or []
    ]
    assert "Where will it rain on Dec 3, 2026?" in weather_names[:3], weather_names
    assert weather_names[0] in {
        "Will the US break its record for billion-dollar weather and climate disasters in 2026?",
        "Where will it rain on Dec 3, 2026?",
    }, weather_names


@pytest.mark.parametrize("props", [1, 10])
async def test_alias_recall_and_headline_on_both_http_readers(monkeypatch, props):
    """#14073: an active headline above a prop, with expired and closed traps."""
    from uuid import uuid4

    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from app.dependencies.auth import get_optional_user
    from app.main import app
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.services.database import Base, get_db, get_db_rw

    cases = {
        "niners": "San Francisco 49ers championship",
        "wolves": "Minnesota Timberwolves championship",
        "mahommes": "Patrick Mahomes MVP winner",
        "wemby": "Victor Wembanyama MVP winner",
        "gta 6": "Grand Theft Auto VI release",
        "fed cut": "Federal Reserve rate cut",
        "oscars": "Oscar Winner: Best Picture",
    }
    engine = create_async_engine(DB_URL)
    schema = "instant_" + uuid4().hex
    now = datetime.now(timezone.utc)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            await conn.execute(text(f"CREATE SCHEMA {schema}"))
            await conn.execute(text(f"SET LOCAL search_path TO {schema},public"))
            await conn.run_sync(Base.metadata.create_all, checkfirst=False)
            async with AsyncSession(
                bind=conn,
                expire_on_commit=False,
                join_transaction_mode="create_savepoint",
            ) as db:
                for i, title in enumerate(cases.values()):
                    for j, (status, delta, tier, suffix) in enumerate(
                        [
                            ("open", 14, 1, ""),
                            *(("open", 14, 5, f" prop {k}") for k in range(props)),
                            ("closed", 14, 1, " settled"),
                            ("open", -1, 1, " expired"),
                        ]
                    ):
                        m = FuturesMarket(
                            source="polymarket",
                            external_id=f"sample-{i}-{j}",
                            name=title + suffix,
                            market_tier=tier,
                            volume=1000 * (j + 1),
                            status=status,
                            resolution_date=now + timedelta(days=delta),
                        )
                        db.add(m)
                        await db.flush()
                        for answer, p in [("Yes", 0.45), ("No", 0.55)]:
                            db.add(
                                FuturesOutcome(
                                    market_id=m.id,
                                    name=answer,
                                    current_probability=p,
                                    external_id=m.external_id + answer,
                                )
                            )
                await db.commit()

            async def override():
                async with AsyncSession(
                    bind=conn, join_transaction_mode="create_savepoint"
                ) as session:
                    yield session

            for dep in (get_db, get_db_rw):
                monkeypatch.setitem(app.dependency_overrides, dep, override)
            monkeypatch.setitem(
                app.dependency_overrides, get_optional_user, lambda: None
            )

            def no_cache():
                raise RuntimeError("Cold search")

            monkeypatch.setattr("app.tasks.redis_state.get_redis_client", no_cache)
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as http:
                for query, expected in cases.items():
                    for path in ("search", "typeahead"):
                        response = await http.get(
                            "/api/events/" + path, params={"q": query}
                        )
                        assert response.status_code == 200
                        data = response.json()
                        if path == "search":
                            assert data["pagination"]["page"] == 1
                            names = [r["name"] for r in data["futures"]]
                            assert len(names) == min(props + 1, 10)
                            # The grouped card renders above the flat list.
                            family = data["futures_families"][0]
                            assert family["headline"]["name"] == expected
                            assert len(family["members"]) == min(props, 4)
                        else:
                            assert len(data["suggestions"]) <= 7
                            names = [
                                r["text"]
                                for r in data["suggestions"]
                                if r["type"] == "futures"
                            ]
                            assert len(names) == min(props + 1, 5)
                        assert names and names[0] == expected, (path, query, names)
                        assert not any(
                            n.endswith(("settled", "expired")) for n in names
                        )
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# #14073 / #13897: markets reached through the thing they are about
# ---------------------------------------------------------------------------
# ``app.utils.cu_entity_search`` is one SQL statement, so only a database can say
# whether it keeps its rules. Every name below is invented.

_ENTITIES = [
    # id, kind, name, public id, metadata, [(name in the registry, type, source)]
    (
        1,
        "person",
        "Avery Stone",
        "wikidata:Q1",
        {},
        [("avery stone", "canonical", "seed"), ("the hawk", "common_name", "cu13903:t")],
    ),
    (2, "competition", "Harbor Cup", "wikidata:Q2", {}, [("harbor cup", "canonical", "seed")]),
    (3, "place", "Stone", "wikidata:Q3", {}, [("stone", "canonical", "seed")]),
    # A country whose only name an older team row holds: loaded with no name at all.
    (4, "place", "Norland", "wikidata:Q4", {"no_alias": True}, []),
    (5, "team", "Norland", None, {}, [("norland", "canonical", "seed")]),
    # The older rows carry other things' names under ``source_name``.
    (
        6,
        "team",
        "Riverton Rovers",
        "wikidata:Q6",
        {},
        [
            ("riverton rovers", "canonical", "seed"),
            ("avery stone", "source_name", "team_identity_mapping"),
        ],
    ),
    (7, "place", "Quiet Hill", "wikidata:Q7", {}, []),
    # Typed like this, Search corrects it to a club that has a game.
    (8, "team", "Boston Celtcs", "wikidata:Q8", {}, [("boston celtcs", "canonical", "seed")]),
    (9, "team", "Marlow", "wikidata:Q9", {}, [("marlow", "canonical", "seed")]),
]
_TIED_MARKETS = {
    # key: (title, title ties, option ties, status, days until it resolves)
    "retire": ("Will Avery Stone retire?", [1], [], "open", 9),
    "hawk": ("Will the Hawk sign a new deal?", [1], [], "open", None),
    "cup": ("Harbor Cup 2030 winner", [2], [1, 6], "open", 9),
    "closed": ("Harbor Cup 2029 winner", [2], [1], "closed", 9),
    "past": ("Harbor Cup 2028 winner", [2], [1], "open", -1),
    "quarry": ("Stone quarry output", [3], [], "open", 9),
    "inn": ("Avery Inn reopens in Stone", [3], [], "open", 9),
    "song": ("Song contest winner", [], [4], "open", 9),
    "coach": ("Next Rovers coach", [6], [], "open", 9),
    "mayor": ("Quiet Hill mayor", [7], [], "open", 9),
    # A competition people call by another name than the venues do.
    "hoops": ("Men's 2030 College Basketball Champion", [], [9], "open", 9),
    "seeds": ("NCAA Tournament 2030: top seeds", [], [9], "open", 9),
    "round": ("Men's Round of 16 Qualifiers", [], [9], "open", 9),
    "bowl": ("Pro Football: 2030 Champion", [], [9], "open", 9),
    "films": ("Best Picture at the 102nd Academy Awards", [], [9], "open", 9),
    # Half of a wording is not the wording.
    "gridiron": ("College Football Playoff 2030 winner", [], [9], "open", 9),
}


@pytest.fixture
async def entity_board(seeded_db):
    from app.models.models import Entity, EntityAlias, FuturesMarket

    engine, maker = seeded_db
    ids: dict[str, int] = {}
    async with maker() as session:
        for entity_id, kind, name, ref, metadata, names in _ENTITIES:
            session.add(
                Entity(
                    id=entity_id,
                    kind=kind,
                    canonical_name=name,
                    external_ref=ref,
                    entity_metadata=metadata,
                )
            )
            await session.flush()
            for alias, alias_type, source in names:
                session.add(
                    EntityAlias(
                        entity_id=entity_id,
                        alias=alias,
                        alias_norm=alias,
                        alias_type=alias_type,
                        source=source,
                    )
                )
        for key, (title, in_title, in_options, status, days) in _TIED_MARKETS.items():
            market = FuturesMarket(
                source="kalshi",
                external_id=f"ENTITY-{key}",
                name=title,
                status=status,
                market_metadata={
                    "cu_entity_links": {"batch": "t", "title": in_title, "options": in_options}
                },
                resolution_date=(
                    None if days is None else datetime.now(timezone.utc) + timedelta(days=days)
                ),
            )
            session.add(market)
            await session.flush()
            ids[key] = market.id
        await session.commit()
    return engine, maker, ids


async def _entity_keys(board, query: str, **more) -> tuple[str, list[str], list[str]]:
    from app.utils.cu_entity_search import find_entity_markets

    _engine, maker, ids = board
    key_of = {market_id: key for key, market_id in ids.items()}
    async with maker() as session:
        found = await find_entity_markets(session, query, room=10, budget_ms=5000, **more)
    return found.state, [key_of[i] for i in found.market_ids], [h.provenance for h in found.hits]


async def test_a_name_reaches_titles_other_wordings_and_option_lists_in_that_order(entity_board):
    """Not the closed or finished markets, not the club that wrongly holds the name, and
    not the inn in "Stone", a place whose name is only a part of this one."""
    state, keys, how = await _entity_keys(entity_board, "Avery Stone")
    assert (state, keys) == ("found", ["retire", "hawk", "cup"])
    assert how == ["title_match", "title_entity_match", "option_entity_match"]
    assert (await _entity_keys(entity_board, "the hawk"))[1] == ["hawk", "retire", "cup"]


@pytest.mark.parametrize(
    "query,state,keys",
    [
        ("avery stone harbor cup", "found", ["cup"]),
        ("harbor cup avery stone", "found", ["cup"]),
        ("avery stone champion", "found", ["cup"]),
        ("avery stone retire", "found", ["retire"]),
        ("avery stone etire", "no_open_market", []),
        ("stone avery", "found", ["inn"]),
        ("norland", "found", ["song"]),
        ("quiet hill", "unknown_name", []),
        ("nobody at all", "unknown_name", []),
        # A nickname for a competition is answered by the venue's wording for it.
        ("marlow march madness", "found", ["hoops", "seeds"]),
        ("march madness marlow", "found", ["hoops", "seeds"]),
        # Asked for the Final Four, the tournament's own board leads its champion's.
        ("marlow final four", "found", ["seeds", "hoops"]),
        ("marlow big dance", "found", ["hoops", "seeds"]),
        ("marlow ncaa tournament", "found", ["hoops", "seeds"]),
        ("marlow march madness champion", "found", ["hoops"]),
        ("marlow super bowl", "found", ["bowl"]),
        ("marlow oscars", "found", ["films"]),
        # One word of a nickname is only a word, and the title has to hold it.
        ("marlow march", "no_open_market", []),
        ("marlow madness basketball", "no_open_market", []),
    ],
)
async def test_every_typed_word_is_answered_for(entity_board, query, state, keys):
    assert (await _entity_keys(entity_board, query))[:2] == (state, keys)


async def test_a_market_the_page_holds_is_not_read_again(entity_board):
    held = [entity_board[2]["retire"], entity_board[2]["cup"]]
    assert (await _entity_keys(entity_board, "avery stone", held=held))[1] == ["hawk"]


async def test_a_read_that_is_cut_off_leaves_the_request_as_it_was(entity_board, monkeypatch):
    from sqlalchemy import select, text

    from app.models.models import FuturesMarket
    from app.utils import cu_entity_search

    _engine, maker, ids = entity_board
    settings = text("SELECT current_setting('statement_timeout'), current_setting('jit')")
    async with maker() as session:
        await session.execute(text("SET LOCAL statement_timeout = '7s'"))
        before = (await session.execute(settings)).one()
        row = await session.scalar(select(FuturesMarket).where(FuturesMarket.id == ids["cup"]))
        await cu_entity_search.find_entity_markets(session, "avery stone", room=3, budget_ms=5000)
        assert (await session.execute(settings)).one() == before
        monkeypatch.setattr(cu_entity_search, "ENTITY_MARKETS_SQL", "SELECT pg_sleep(20)")
        found = await cu_entity_search.find_entity_markets(session, "avery stone", room=3)
        assert found.state == "budget_exceeded" and found.elapsed_ms < 5000
        assert (await session.execute(settings)).one() == before
        assert row.name == "Harbor Cup 2030 winner", "rows already loaded stay readable"


async def test_the_free_slots_are_filled_and_nothing_else_changes(entity_board):
    from sqlalchemy import select

    from app.models.models import FuturesMarket
    from app.utils.cu_entity_search import fill_page

    _engine, maker, ids = entity_board
    async with maker() as session:
        page = [
            await session.get(FuturesMarket, ids["quarry"]),
            await session.get(FuturesMarket, ids["retire"]),
        ]
        filled, found = await fill_page(
            session,
            "avery stone",
            page,
            page=3,
            rows_by_id=lambda market_ids: select(FuturesMarket).where(
                FuturesMarket.id.in_(market_ids)
            ),
            admit=lambda row: row.id != ids["hawk"],
        )
    assert found.state == "found"
    assert [row.id for row in filled] == [ids["quarry"], ids["retire"], ids["cup"]]


async def test_the_statement_is_able_to_use_its_index(entity_board):
    import json
    from dataclasses import asdict

    from sqlalchemy import text

    from app.utils import cu_entity_search as entity_search

    engine, _maker, _ids = entity_board
    params = {
        "wanted": json.dumps([asdict(t) for t in entity_search.names_to_try("avery stone")]),
        "catalog_tag": "cu13903:%",
        "max_entities": 8,
        "per_entity": 20,
        "held": [],
    }
    async with engine.connect() as conn:
        plain = await conn.execution_options(isolation_level="AUTOCOMMIT")
        # A copy with no other index: used at all here means the two conditions agree.
        await plain.execute(text("CREATE TEMP TABLE futures_markets (LIKE futures_markets)"))
        await plain.execute(text(entity_search.ENTITY_LINKS_INDEX_SQL))
        await plain.execute(text("SET enable_seqscan = off"))
        plan = (
            await plain.execute(text("EXPLAIN " + entity_search.ENTITY_MARKETS_SQL), params)
        ).scalars()
        assert entity_search.ENTITY_LINKS_INDEX_NAME in "\n".join(plan)


# ---- the route itself: what the ties add to a page, and what they may not touch ----


def _falling_price(rank: int) -> dict:
    """The price of the option in place ``rank`` of a board that falls from a clear leader."""
    chance = (0.30, 0.20, 0.15, 0.12, 0.08, 0.05, 0.02)[rank - 1]
    return {
        "current_probability": chance,
        "current_yes_bid": chance - 0.01,
        "current_yes_ask": chance + 0.01,
    }


def _tied(key, title, **more) -> dict:
    """An open, priced market about Avery Stone (1). Only the tie says so, not its words."""
    return {
        "key": key,
        "title": title,
        "ties": ([1], []),
        "options": ("A. Stone", "Someone Else"),
        **more,
    }


@pytest.fixture
async def tied_page(entity_board, search, monkeypatch):
    """``await tied_page(query, *markets)`` -> (the answer without the ties, the answer with)."""
    from app.models.models import Event, FuturesMarket, FuturesOutcome, Sport
    from app.routes import search as route
    from app.utils import cu_entity_search

    _engine, maker, _ids = entity_board
    # The index is not built here, so give the read time to go without it.
    real = route.fill_page
    bound = cu_entity_search.find_entity_markets.__kwdefaults__
    monkeypatch.setitem(bound, "budget_ms", 5000)

    async def _seed_market(session, spec) -> None:
        event_id = None
        if "game" in spec:
            home, away = spec["game"]
            event = Event(
                sport_id=await session.scalar(select(Sport.id).limit(1)),
                home_team_name=home,
                away_team_name=away,
                commence_time=datetime.now(timezone.utc) + timedelta(days=2),
                status="scheduled",
            )
            session.add(event)
            await session.flush()
            event_id = event.id
        title_ties, option_ties = spec["ties"]
        market = FuturesMarket(
            source=spec.get("source", "kalshi"),
            external_id=f"ROUTE-{spec['key']}",
            name=spec["title"],
            status="open",
            event_id=event_id,
            market_tier=spec.get("tier", 3),
            volume=spec.get("volume", 100),
            market_type=spec.get("market_type"),
            group_id=spec.get("group_id"),
            mutually_exclusive=spec.get("mutually_exclusive"),
            resolution_date=datetime.now(timezone.utc) + timedelta(days=30),
            market_metadata={
                "cu_entity_links": {"batch": "t", "title": title_ties, "options": option_ties}
            },
        )
        session.add(market)
        await session.flush()
        price = {"current_probability": 0.4, "current_yes_bid": 0.39, "current_yes_ask": 0.41}
        for rank, name in enumerate(spec["options"], 1):
            session.add(
                FuturesOutcome(
                    market_id=market.id,
                    external_id=dict(enumerate(spec.get("legs", ()), 1)).get(
                        rank, f"ROUTE-{spec['key']}-{rank}"
                    ),
                    name=name,
                    rank=rank,
                    last_updated=datetime.now(timezone.utc),
                    **(
                        {}
                        if spec.get("unpriced")
                        else _falling_price(rank)
                        if spec.get("falling")
                        else _settled_price(rank)
                        if spec.get("settled")
                        else price
                    ),
                )
            )

    from sqlalchemy import select

    async def _pages(query, *markets):
        async with maker() as session:
            for spec in markets:
                await _seed_market(session, spec)
            await session.commit()

        async def nothing(_db, _q, existing, **_kw):
            return list(existing), cu_entity_search.EntitySearch("off")

        monkeypatch.setattr(route, "fill_page", nothing)
        before = await search(query)
        monkeypatch.setattr(route, "fill_page", real)
        return before, await search(query)

    return _pages


def _titles(payload: dict) -> list[str]:
    return [row["name"] for row in payload["futures"]]


def _same_apart_from_added_rows(before: dict, after: dict) -> bool:
    """Every part of the answer, and every card that was on the page, byte for byte."""
    clock = {"timing", "query_time_ms", "futures"}
    rest = [{k: v for k, v in page.items() if k not in clock} for page in (before, after)]
    return rest[0] == rest[1] and after["futures"][: len(before["futures"])] == before["futures"]


async def test_free_slots_go_to_markets_about_what_was_typed(tied_page, caplog):
    """Title ties first. The log says how the read went and never what was typed."""
    caplog.set_level("INFO", logger="app.routes.events")
    before, after = await tied_page(
        "avery stone",
        _tied("said", "Avery Stone to retire this year?", options=("Yes", "No")),
        _tied("board", "Harbor Open champion", ties=([], [1])),
        _tied("about", "Next captain of the Hawks"),
    )
    assert _titles(before) == ["Avery Stone to retire this year?"]
    assert _titles(after) == [*_titles(before), "Next captain of the Hawks", "Harbor Open champion"]
    assert _same_apart_from_added_rows(before, after)
    lines = [r.getMessage() for r in caplog.records if "entity rows" in r.getMessage()]
    assert "state=found" in lines[-1] and lines[-1].endswith("added=2")
    assert "avery" not in " ".join(lines).lower()


async def test_a_contender_the_ties_add_is_not_lifted_over_the_page(tied_page, monkeypatch):
    """#9587 hoists a tier-1 board that is on the page. The words' own option read was cut off,
    so this one was not on it."""
    from app.routes import events

    # The option read is a helper in routes/events.py, so that is where its bound is looked up.
    monkeypatch.setattr(events, "_search_outcome_arm_bound_ms", lambda *_a, **_kw: None)
    before, after = await tied_page(
        "avery stone",
        _tied("said", "Avery Stone to retire this year?", options=("Yes", "No")),
        _tied(
            "major",
            "Harbor Major champion",
            ties=([], [1]),
            options=("Avery Stone", "Someone Else"),
            tier=1,
            volume=9_000_000,
        ),
    )
    assert _titles(after) == ["Avery Stone to retire this year?", "Harbor Major champion"]
    assert _same_apart_from_added_rows(before, after)


_LADDER = {"group_id": "polymarket:77", "source": "polymarket"}


async def test_a_ladder_never_replaces_the_date_already_shown(tied_page):
    """The page folds a date away once its ladder is listed (#14658), so the ladder waits."""
    date = {"market_type": "container_member", "options": ("Yes", "No"), **_LADDER}
    before, after = await tied_page(
        "avery stone",
        _tied("date", "Avery Stone back by June 30?", **date),
        _tied("ladder", "When is the Hawk back?", market_type="field", **_LADDER),
        _tied("other", "Next captain of the Hawks"),
    )
    assert _titles(before) == ["Avery Stone back by June 30?"]
    assert _titles(after) == ["Avery Stone back by June 30?", "Next captain of the Hawks"]


async def test_a_ladder_and_its_date_are_not_both_added(tied_page):
    date = {"market_type": "container_member", "options": ("Yes", "No"), **_LADDER}
    _before, after = await tied_page(
        "avery stone",
        _tied("ladder", "When is the Hawk back?", market_type="field", volume=200, **_LADDER),
        _tied("date", "Hawk back by June 30?", **date),
    )
    assert _titles(after) == ["When is the Hawk back?"]


_BOARD = ("Bo Reed", "Cy Lake", "Di Marsh", "Ed Moor")
_REFUSED = {
    # found by its own words, then withdrawn because it has no price to show
    "judged": [
        _tied("w", "Avery Stone wins the Harbor Open?", options=("Yes", "No"), unpriced=True)
    ],
    # never found by words, and nothing to show either
    "unpriced": [_tied("d", "Next captain of the Hawks", unpriced=True)],
    "no options": [_tied("e", "Next captain of the Hawks", options=())],
    # a venue's whole-game row: each of its options is a market of its own (#8375)
    "container": [
        _tied(
            "box",
            "Lake night",
            source="polymarket",
            group_id="polymarket:9",
            mutually_exclusive=False,
            legs=("ROUTE-l1", "ROUTE-l2"),
            game=("Lakeside", "Hillside"),
        ),
        *[
            _tied(key, f"Lake {key}", ties=([], []), source="polymarket", group_id="polymarket:9")
            for key in ("l1", "l2")
        ],
    ],
}


@pytest.mark.parametrize("markets", _REFUSED.values(), ids=_REFUSED)
async def test_what_the_page_refuses_does_not_come_back_by_its_tie(tied_page, markets):
    before, after = await tied_page("avery stone", *markets)
    assert _titles(before) == _titles(after) == []
    assert _same_apart_from_added_rows(before, after)


async def test_a_card_whose_every_price_is_refused_is_not_added(tied_page, monkeypatch):
    from app.routes import search as route

    async def refuse_all(_db, markets, _shed=None):
        return {m.id: {o.id for o in m.outcomes} for m in markets}

    monkeypatch.setattr(route, "_batch_search_withheld_prices", refuse_all)
    _before, after = await tied_page("avery stone", _tied("about", "Next captain of the Hawks"))
    assert _titles(after) == []


@pytest.mark.parametrize(
    "shown,copy",
    [
        ("Next team of the Hawk", "Next team of the Hawk"),
        # two titles only #8851's fold can pair
        ("Best Boat of the Harbor Prize winner? (The Hawk)", "Best Boat of the Harbor Prize"),
    ],
)
async def test_a_second_venues_copy_of_a_shown_board_is_not_added(tied_page, shown, copy):
    before, after = await tied_page(
        "the hawk",
        _tied("k", shown, options=_BOARD, volume=900),
        _tied("p", copy, options=_BOARD, source="polymarket"),
    )
    assert _titles(before) == _titles(after) == [shown]


async def test_the_winner_of_a_game_on_the_page_is_not_added(tied_page):
    """The game's own card answers it (#8734). Another market of that game may come."""
    game = ("Riverton Rovers", "Lakeside")
    before, after = await tied_page(
        "riverton rovers", _tied("win", "RIV vs. LAK", ties=([6], []), game=game)
    )
    assert [r["home_team"] for r in before["results"]] == ["Riverton Rovers"]
    assert "RIV vs. LAK" not in _titles(after)
    assert "Next Rovers coach" not in _titles(after), "that one has no options"


async def test_a_page_with_a_spelling_correction_keeps_it_and_its_games(tied_page):
    """#8750 withdraws a correction, games and all, once one market is on the page."""
    before, after = await tied_page(
        "boston celtcs", _tied("green", "Next captain in green", ties=([8], []))
    )
    assert before["did_you_mean"] == "Boston Celtics" and before["results"]
    assert _titles(after) == [] and _same_apart_from_added_rows(before, after)


async def test_a_full_page_or_a_late_one_is_never_read_for(tied_page, monkeypatch):
    from app.routes import search as route
    from app.utils import cu_entity_search

    real = route._fill_search_page_by_entity

    async def late(*args, **kw):
        return await real(*args, **{**kw, "deadline": 0.0})

    async def must_not_run(*_a, **_kw):
        raise AssertionError("the read ran")

    monkeypatch.setattr(cu_entity_search, "_aside", must_not_run)
    with monkeypatch.context() as patch:
        patch.setattr(route, "_fill_search_page_by_entity", late)
        assert (
            _titles((await tied_page("avery stone", _tied("b", "Harbor Open champion")))[1]) == []
        )
    names = [f"Avery Stone race {i} winner" for i in range(12)]
    before, after = await tied_page(
        "avery stone", *[_tied(f"n{i}", n, options=("Yes", "No")) for i, n in enumerate(names)]
    )
    assert len(_titles(before)) == 10 and _same_apart_from_added_rows(before, after)


def test_the_ties_are_read_after_every_step_that_could_move_a_row():
    import inspect

    from app.routes import search as route

    source = inspect.getsource(route.search_events)
    call = source.index("await _fill_search_page_by_entity(")
    earlier = ("_select_search_futures_page_with_ladder_fold(", '_mark("headline_contenders")')
    later = ("await grammy_nominee_fields(", "_formatted_by_id = {", "_compose_futures_families(")
    assert max(map(source.index, earlier)) < call < min(map(source.index, later))


# ---- a competition by its nickname and one of its options (#14073) ----

_HOOPS = "Men's 2030 College Basketball Champion"
_FIELD = ("Marlow", "Lakeside", "Hillside", "Eastmere")


def _board(key, title, options=_FIELD, **more) -> dict:
    """An open, priced board with no ties at all: only its words can find it."""
    return {"key": key, "title": title, "ties": ([], []), "options": options, **more}


@pytest.mark.parametrize(
    "query, boards",
    [
        ("marlow march madness", [_HOOPS, "Men's NCAA Tournament 2030 top seed"]),
        ("marlow final four", [_HOOPS, "Men's NCAA Tournament 2030 top seed"]),
        ("marlow big dance", [_HOOPS, "Men's NCAA Tournament 2030 top seed"]),
        ("marlow super bowl", ["NFL: 2030 Champion"]),  # as a reader is shown it
        ("marlow world series", ["2030 MLB Champion"]),
        ("marlow nba finals", ["2030 NBA Champion"]),
        ("dara vane masters", ["2030 The Masters Champion"]),
        ("dara vane oscars", ["Best Actor at the 102nd Academy Awards"]),
        ("dara vane grammys", ["Grammy Winner: Best New Artist"]),
    ],
)
async def test_a_nickname_and_an_option_reach_the_board_by_words_alone(tied_page, query, boards):
    """The page was empty: no title holds "march madness", and no option holds all three words.
    With the entity rows off, so this is the route's own split across title and option."""
    people = ("Dara Vane", "Bo Reed", "Cy Lake", "Di Marsh")
    before, _after = await tied_page(
        query,
        _board("hoops", _HOOPS),
        _board("seed", "Men's NCAA Tournament 2030 top seed"),
        _board("round", "Men's Round of 16 Qualifiers"),
        _board("nfl", "Pro Football: 2030 Champion"),
        _board("mlb", "2030 Pro Baseball Champion"),
        _board("nba", "2030 Pro Basketball Champion"),
        _board("golf", "2030 The Masters Champion", people),
        _board("film", "Best Actor at the 102nd Academy Awards", people),
        _board("song", "Grammy Winner: Best New Artist", people),
        # The right words in the title, and the name on no option.
        _board("other", "Women's 2030 College Basketball Champion", ("Lakeside", "Hillside")),
    )
    assert sorted(_titles(before)) == sorted(boards)


async def test_the_tournaments_boards_fill_the_free_slots_and_move_nothing(tied_page):
    """What the page found itself stays first. Then the champion's board, though a week of
    the polls has the better tier and more volume: 40 such weeks would fill every page."""
    own = "College Basketball (M): Marlow Regular Season Wins"
    week = "College Basketball (M): Top 5 Ranked Teams on Jan 11 AP Poll"
    seeds = "Men's College Basketball Tournament: Top 2 Seeds"
    def boards(run):
        return (
            _board(f"week{run}", week, tier=1, volume=900),
            _board(f"seeds{run}", seeds, tier=2, volume=500),
            _board(f"hoops{run}", _HOOPS, tier=3, volume=10),
            _board(f"own{run}", own, ("Over 20.5", "Under 20.5"), tier=5, volume=1),
        )

    before, _after = await tied_page("marlow march madness", *boards(1))
    assert _titles(before) == [own, _HOOPS, seeds, week]


async def test_asked_for_the_final_four_the_tournaments_board_leads(tied_page):
    week = "College Basketball (M): Top 5 Ranked Teams on Jan 11 AP Poll"
    seeds = "Men's College Basketball Tournament: Top 2 Seeds"
    before, _after = await tied_page(
        "marlow final four",
        _board("week", week, tier=1, volume=900),
        _board("hoops", _HOOPS, tier=2, volume=500),
        _board("seeds", seeds, tier=3, volume=10),
    )
    assert _titles(before) == [seeds, _HOOPS, week]


async def test_a_full_page_gets_none_of_them(tied_page):
    wins = [
        _board(f"w{i}", f"College Basketball (M): Marlow wins over {i}.5", ("Yes", "No"))
        for i in range(12)
    ]
    before, _after = await tied_page("marlow march madness", _board("hoops", _HOOPS), *wins)
    assert len(_titles(before)) == 10 and _HOOPS not in _titles(before)


@pytest.mark.parametrize(
    "query, arms",
    [
        ("march madness", 0),
        ("marlow", 0),
        ("final four", 0),
        ("marlow rovers", 0),
        # One arm for each wording: the wording in the title, the rest in one option.
        ("marlow march madness", 2),
        ("march madness marlow", 2),
        ("marlow super bowl", 1),
        # A word on each side of the phrase: either one may be the option.
        ("marlow march madness champion", 4),
    ],
)
async def test_an_arm_is_built_only_for_a_nickname_with_other_words(query, arms):
    from app.routes.events import _topic_split_futures_arms

    assert len(_topic_split_futures_arms(query.split())) == arms


async def test_the_dropdown_reaches_the_board_too(tied_page, typeahead):
    """And in the page's order. Its own order is tier, then volume, and its pool is 20 rows:
    a school's weekly-poll markets would be all of it and the champion's board cut."""
    week = "College Basketball (M): Top 5 Ranked Teams on {} AP Poll"
    weeks = [
        _board(f"w{i}", week.format(f"Jan {i + 1}"), tier=1, volume=900 - i) for i in range(22)
    ]
    await tied_page("marlow march madness", _board("hoops", _HOOPS, tier=5, volume=1), *weeks)
    texts = _typeahead_texts(await typeahead("marlow march madness"))
    assert texts[0] == _HOOPS and week.format("Jan 1") in texts
    assert _typeahead_texts(await typeahead("march madness lakeside"))[0] == _HOOPS
    # No option holds it, so there is nothing to list.
    assert _HOOPS not in _typeahead_texts(await typeahead("quillfeather march madness"))


async def test_the_entity_rows_reach_a_board_whose_options_spell_it_another_way(tied_page):
    before, after = await tied_page(
        "marlow march madness",
        _board("hoops", _HOOPS, ("The Reds", "Lakeside"), ties=([], [9])),
    )
    assert (_titles(before), _titles(after)) == ([], [_HOOPS])


# ---- slot ten: a market sent away late gives its slot to the next (review of #16764) ----

_NINE_ABOUT_STONE = (
    "Avery Stone to retire this year?",
    "Will Avery Stone captain the Hawks?",
    "Avery Stone: goals this season over 20?",
    "Is Avery Stone traded before the deadline?",
    "Avery Stone named player of the year?",
    "Does Avery Stone sign a new contract?",
    "Avery Stone to coach after playing?",
    "Avery Stone picked for the all-star game?",
    "Will Avery Stone miss the opener?",
)


def _refuse_every_price_of(monkeypatch, title, source=None):
    """The late price check, as it is, except that it shows no price of ``title``
    (of that venue's copy of it, when ``source`` is given)."""
    from app.routes import search as route

    real = route._batch_search_withheld_prices

    async def refusing(db, markets, shed=None):
        withheld = await real(db, markets, shed)
        for m in markets:
            if m.name == title and source in (None, m.source):
                withheld[m.id] = {o.id for o in m.outcomes}
        return withheld

    monkeypatch.setattr(route, "_batch_search_withheld_prices", refusing)


async def test_the_next_tied_market_takes_slot_ten_from_one_sent_away_late(tied_page, monkeypatch):
    """Nine rows of the page's own and two tied markets. The better one loses every price
    at the late check. Slot ten stayed empty; it is the other's."""
    _refuse_every_price_of(monkeypatch, "Next captain of the Hawks")
    own = [
        _tied(f"own{n}", title, options=("Yes", "No"), ties=([], []), volume=1000 - n)
        for n, title in enumerate(_NINE_ABOUT_STONE)
    ]
    before, after = await tied_page(
        "avery stone",
        *own,
        _tied("first", "Next captain of the Hawks", volume=900),
        _tied("next", "Harbor Open champion", volume=5),
    )
    assert len(_titles(before)) == 9 and sorted(_titles(before)) == sorted(_NINE_ABOUT_STONE)
    assert _titles(after) == [*_titles(before), "Harbor Open champion"]
    assert _same_apart_from_added_rows(before, after)


async def test_the_next_board_found_by_words_takes_slot_ten_too(tied_page, monkeypatch):
    """The same by the nickname's words: the better board loses every price at the late
    check, and the board after it is seated."""
    _refuse_every_price_of(monkeypatch, _HOOPS)
    seeds = "Men's College Basketball Tournament: Top 2 Seeds"
    stats = "Wins Losses Points Rebounds Assists Steals Blocks Fouls Threes".split()
    own = [
        _board(
            f"own{n}",
            f"College Basketball (M): Marlow {stat} this season?",
            ("Over 20.5", "Under 20.5"),
            volume=1000 - n,
        )
        for n, stat in enumerate(stats)
    ]
    before, _after = await tied_page(
        "marlow march madness",
        *own,
        _board("hoops", _HOOPS, tier=2, volume=500),
        _board("seeds", seeds, tier=3, volume=10),
    )
    assert len(_titles(before)) == 10 and _titles(before)[-1] == seeds
    assert _HOOPS not in _titles(before)


@pytest.mark.parametrize("free", [2, 3])
async def test_a_row_turned_down_for_one_sent_away_is_asked_again(tied_page, monkeypatch, free):
    """Two or three slots free. The best tied market loses every price at the late check.
    The second is another venue's copy of it, turned down as a repeat while the first was
    still seated; the third is unrelated. The copy was never asked again, so only the
    third appeared. Now both do, in rank order, and the page's own rows have not moved."""
    _refuse_every_price_of(monkeypatch, "Next captain of the Hawks", "kalshi")
    own = [
        _tied(f"own{n}", title, options=("Yes", "No"), ties=([], []), volume=1000 - n)
        for n, title in enumerate(_NINE_ABOUT_STONE[: 10 - free])
    ]
    before, after = await tied_page(
        "avery stone",
        *own,
        _tied("first", "Next captain of the Hawks", volume=900),
        _tied("copy", "Next captain of the Hawks", source="polymarket", volume=500),
        _tied("next", "Harbor Open champion", volume=5),
    )
    assert len(_titles(before)) == 10 - free
    assert _titles(after) == [*_titles(before), "Next captain of the Hawks", "Harbor Open champion"]
    captains = [c for c in after["futures"] if c["name"] == "Next captain of the Hawks"]
    assert [c["source"] for c in captains] == ["polymarket"], "the copy, not the one sent away"
    assert _same_apart_from_added_rows(before, after)


# ---- the option the search names, stated on its card (#14073) ----

_SEVEN = ("Lakeside", "Hillside", "Eastmere", "Northgate", "Westbrook", "Southfield", "Marlow")


def _priced(key, title, options=_SEVEN, **more) -> dict:
    """A board whose options fall in price in the order given: the last is far down it."""
    return {"key": key, "title": title, "ties": ([], []), "options": options, "falling": True, **more}


def _card_named(payload: dict, title: str) -> dict:
    return next(card for card in payload["futures"] if card["name"] == title)


async def test_a_nickname_search_states_the_schools_number_on_every_board(tied_page):
    """The filed case, through the route and a real database. Each board led with its
    favourite; the school typed was on none of the cards."""
    seeds = "NCAA Tournament 2030: top seeds"
    before, after = await tied_page(
        "marlow march madness", _priced("hoops", _HOOPS), _priced("seeds", seeds)
    )
    assert before == after, "nothing here is tied, so the entity rows change nothing"
    for title in (_HOOPS, seeds):
        card = _card_named(after, title)
        matched, first = card["matched_outcome"], card["top_outcomes"][0]
        assert matched["name"] == "Marlow" and matched["rank"] == 7
        assert matched["entity_id"] is None, "found by its words: no thing of the registry"
        assert (first["id"], first["name"], first["probability"]) == (
            matched["id"],
            matched["name"],
            matched["probability"],
        )
        assert first["query_match"] is True and first["matched_rank"] == matched["rank"]
        assert card["top_outcomes"][1]["name"] == "Lakeside", "the board's leader is next"
        assert 0 < matched["probability"] < card["top_outcomes"][1]["probability"]
        assert set(matched) == {"id", "name", "probability", "rank", "entity_id"}


@pytest.mark.parametrize("other", ["Marlow State", "Marlow Tech", "North Marlow"])
@pytest.mark.parametrize("other_is_priced_higher", [True, False])
async def test_the_school_typed_is_the_one_named_beside_a_longer_name(
    tied_page, other, other_is_priced_higher
):
    """#16865, through the route and a real database. The board lists Marlow and,
    separately, a school whose name holds "Marlow". Both carry the word typed, and the
    card named whichever was priced higher."""
    options = (
        ("Lakeside", other, "Hillside", "Marlow")
        if other_is_priced_higher
        else ("Lakeside", "Marlow", "Hillside", other)
    )
    before, after = await tied_page(
        "marlow march madness", _priced("hoops", _HOOPS, options=options)
    )
    assert before == after
    card = _card_named(after, _HOOPS)
    matched, first = card["matched_outcome"], card["top_outcomes"][0]
    assert matched["name"] == "Marlow"
    assert matched["rank"] == options.index("Marlow") + 1, "its real place on the board"
    assert (first["id"], first["name"], first["query_match"]) == (matched["id"], "Marlow", True)
    assert [row["name"] for row in card["top_outcomes"]].count(other) == 1, "still listed, once"


@pytest.mark.parametrize("exact", ["Marlow-Reed", "O'Marlow", "J.Marlow", "M\u00e1rlow"])
@pytest.mark.parametrize("longer_after", [True, False])
async def test_a_name_typed_with_the_mark_inside_it_is_the_one_named(tied_page, exact, longer_after):
    """#16865, Checker's replay through the route: the search's terms keep a hyphen, an
    apostrophe, a period or an accent inside a word, so the name typed in full is one
    term. The longer option is priced above it."""
    longer = f"{exact} State" if longer_after else f"North {exact}"
    options = ("Lakeside", longer, "Hillside", exact)
    _before, after = await tied_page(
        f"{exact.lower()} march madness", _priced("hoops", _HOOPS, options=options)
    )
    card = _card_named(after, _HOOPS)
    matched, first = card["matched_outcome"], card["top_outcomes"][0]
    assert (matched["name"], matched["rank"]) == (exact, 4)
    assert (first["id"], first["name"], first["query_match"]) == (matched["id"], exact, True)


async def test_the_longer_name_typed_in_full_is_the_longer_name(tied_page):
    options = ("Lakeside", "Marlow", "Hillside", "Marlow State")
    _before, after = await tied_page(
        "marlow state march madness", _priced("hoops", _HOOPS, options=options)
    )
    assert _card_named(after, _HOOPS)["matched_outcome"]["name"] == "Marlow State"


async def test_a_family_row_says_what_the_flat_card_says(tied_page):
    """Whatever groups this page draws, a market's row in one is the same card."""
    _before, after = await tied_page(
        "marlow march madness",
        _priced("hoops", _HOOPS),
        _priced("seeds", "NCAA Tournament 2030: top seeds"),
    )
    flat = {card["id"]: card for card in after["futures"]}
    assert all(card["matched_outcome"]["name"] == "Marlow" for card in flat.values())
    for family in after.get("futures_families") or []:
        for row in (family["headline"], *family["members"]):
            assert row["matched_outcome"] == flat[row["id"]]["matched_outcome"]


async def test_a_name_the_option_does_not_spell_is_found_through_the_registry(tied_page, caplog):
    """"the hawk" is Avery Stone (1) in the registry. The option is printed "Avery Stone",
    so no word typed is on the board; the tie to its options says which one is meant."""
    caplog.set_level("INFO", logger="app.routes.events")
    people = ("Bo Reed", "Cy Lake", "Di Marsh", "Ed Pike", "Flo Dunn", "Gus Hart", "Avery Stone")
    cup = _priced("cup31", "Harbor Cup 2031 winner", people, ties=([2], [1, 6]))
    _before, after = await tied_page("the hawk harbor cup", cup)

    card = _card_named(after, "Harbor Cup 2031 winner")
    assert card["matched_outcome"]["name"] == "Avery Stone"
    assert card["matched_outcome"]["entity_id"] == 1 and card["matched_outcome"]["rank"] == 7
    assert card["top_outcomes"][0]["name"] == "Avery Stone"
    lines = [r.getMessage() for r in caplog.records if "named entities" in r.getMessage()]
    assert lines and "state=found" in lines[-1] and lines[-1].endswith("named=1")
    assert "hawk" not in " ".join(lines).lower()


async def test_an_older_rows_borrowed_name_names_nobody(tied_page):
    """Riverton Rovers (6) holds "avery stone" under ``source_name``: another thing's name
    on an older row. The Rovers are tied to this board's options and Avery Stone is not.
    The option the words find is Avery Stone's, and it is nobody the registry tied here."""
    clubs = ("Bo Reed", "Cy Lake", "Di Marsh", "Ed Pike", "Flo Dunn", "Avery Stone", "Riverton Rovers")
    cup = _priced("cup32", "Harbor Cup 2032 winner", clubs, ties=([2], [6]))
    _before, after = await tied_page("avery stone harbor cup", cup)
    matched = _card_named(after, "Harbor Cup 2032 winner")["matched_outcome"]
    assert (matched["name"], matched["rank"], matched["entity_id"]) == ("Avery Stone", 6, None)


async def test_a_board_with_no_tied_option_reads_no_names(tied_page, caplog):
    caplog.set_level("INFO", logger="app.routes.events")
    await tied_page("marlow march madness", _priced("hoops", _HOOPS))
    assert not [r for r in caplog.records if "named entities" in r.getMessage()]


async def test_a_tied_board_that_prints_the_name_typed_reads_no_names(tied_page, caplog):
    """Marlow (9) is tied to this board's options and "Marlow" is printed on it: the
    words find it, the registry could add nothing, so its read is not made."""
    caplog.set_level("INFO", logger="app.routes.events")
    _before, after = await tied_page(
        "marlow march madness", _priced("hoops", _HOOPS, ties=([], [9]))
    )
    matched = _card_named(after, _HOOPS)["matched_outcome"]
    assert (matched["name"], matched["rank"], matched["entity_id"]) == ("Marlow", 7, None)
    assert not [r for r in caplog.records if "named entities" in r.getMessage()]


async def test_the_read_of_names_cut_off_leaves_the_card_to_its_words(tied_page, monkeypatch):
    from app.utils import cu_entity_search

    monkeypatch.setattr(cu_entity_search, "NAMED_ENTITIES_SQL", "SELECT pg_sleep(20)")
    people = ("Bo Reed", "Cy Lake", "Di Marsh", "Ed Pike", "Flo Dunn", "Gus Hart", "Avery Stone")
    cup = _priced("cup33", "Harbor Cup 2033 winner", people, ties=([2], [1]))
    _before, after = await tied_page("the hawk harbor cup", cup)
    card = _card_named(after, "Harbor Cup 2033 winner")
    assert card["matched_outcome"] is None and card["top_outcomes"][0]["name"] == "Bo Reed"

    _before, spelled = await tied_page("avery stone harbor cup")
    card = _card_named(spelled, "Harbor Cup 2033 winner")
    assert card["matched_outcome"]["name"] == "Avery Stone", "its words still find it"
    assert card["matched_outcome"]["entity_id"] is None


async def test_named_entities_on_a_real_database(entity_board):
    from app.utils.cu_entity_search import named_entities

    _engine, maker, _ids = entity_board
    async with maker() as session:
        found = await named_entities(session, "the hawk harbor cup", {1, 6, 9})
        assert [(e.entity_id, e.typed) for e in found.entities] == [(1, "the hawk")]
        assert found.entities[0].names == {"avery stone", "the hawk"}
        # Asked only among the things handed in.
        assert (await named_entities(session, "the hawk harbor cup", {6, 9})).entities == ()
        # A competition is a thing too, when it is among them.
        both = await named_entities(session, "the hawk harbor cup", {1, 2})
        assert {e.entity_id for e in both.entities} == {1, 2}
        # A borrowed name on an older row is nobody's.
        assert (await named_entities(session, "avery stone", {6})).entities == ()
        rovers = (await named_entities(session, "riverton rovers", {6})).entities
        assert [e.names for e in rovers] == [{"riverton rovers"}], "nor one of its own names"
        # A name inside a longer known name is not a second mention.
        assert [e.entity_id for e in (await named_entities(session, "avery stone", {1, 3})).entities] == [1]
        # No name of its own in the table: found by the name it is shown with.
        assert [e.entity_id for e in (await named_entities(session, "norland", {4, 5})).entities] == [4]
        # The session is as it was: the bound was put back.
        from sqlalchemy import text

        assert (await session.execute(text("SHOW statement_timeout"))).scalar() != "15ms"


# ---------------------------------------------------------------------------
# #14073: a school on Search, in the dropdown and in the completions
# ---------------------------------------------------------------------------
#
# `teams` holds one row per sport for a school, all under one name, and ingest adds a row
# under the sport's catch-all key (`basketball_other`) when it cannot place a fixture, often
# named "... (W)". A search for a school showed its football row and that copy. It now shows
# football, men's basketball and women's basketball, and the copy is gone from the page, the
# dropdown and the completions. Invented schools; the pure rules are in
# `tests/test_search_school_rows_14073.py`.

_NCAAF, _NCAAB, _WNCAAB = "americanfootball_ncaaf", "basketball_ncaab", "basketball_wncaab"
_GULLS = "Harbor State Gulls"
_SCHOOL_SPORTS = {
    _NCAAF: "NCAA Football",
    _NCAAB: "NCAAB",
    _WNCAAB: "WNCAAB",
    "baseball_ncaa": "NCAA Baseball",
    "lacrosse_ncaa": "NCAA Lacrosse",
    "basketball_other": "Basketball",
    "soccer_harbor": "Harbor League",
    "soccer_other": "Soccer",
}
#: (name, sport key, slug, record). Listed worst-first on purpose: the read's own order must
#: not be what puts football first.
_SCHOOL_TEAMS = [
    (_GULLS, "lacrosse_ncaa", "gulls-lax", "3-1"),
    (f"{_GULLS} (W)", "basketball_other", "gulls-w-other", None),
    (_GULLS, "basketball_other", "gulls-other", None),
    (_GULLS, "baseball_ncaa", "gulls-baseball", "20-9"),
    (_GULLS, _WNCAAB, "gulls-wbb", "9-2"),
    (_GULLS, _NCAAB, "gulls-mbb", "7-4"),
    (_GULLS, _NCAAF, "gulls-fb", "8-5"),
    ("Marlow Gulls", _WNCAAB, "marlow-wbb", "5-5"),
    ("Marlow Gulls", _NCAAB, "marlow-mbb", "6-4"),
    ("Pier Point Herons (W)", "basketball_other", "herons-w", None),
    ("Quay Rovers", "soccer_harbor", "quay-league", "10-2-3"),
    ("Quay Rovers", "soccer_other", "quay-other", None),
]


@pytest.fixture
async def school_routes(seeded_db):
    """The three Search addresses over the seed plus the schools above."""
    from unittest.mock import patch

    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import select

    from app.dependencies.auth import get_optional_user
    from app.main import app
    from app.models.models import Sport, Team
    from app.services.database import get_db, get_db_rw

    _engine, maker = seeded_db
    async with maker() as session:
        sports = {s.key: s for s in (await session.execute(select(Sport))).scalars()}
        for key, name in _SCHOOL_SPORTS.items():
            if key not in sports:
                sports[key] = Sport(key=key, name=name)
                session.add(sports[key])
        await session.flush()
        session.add_all(
            Team(
                sport_id=sports[key].id,
                name=name,
                slug=slug,
                abbreviation="".join(word[0] for word in name.split()[:3]).upper(),
                current_record=record,
                # Every row has a logo, the catch-all copies too: #14218's rule drops a copy
                # only when it has none, and the copies people reported were still listed.
                logo_url_small=f"https://img.test/{slug}.png",
            )
            for name, key, slug, record in _SCHOOL_TEAMS
        )
        await session.commit()

    async def _override():
        async with maker() as session:
            yield session

    app.dependency_overrides[get_db] = _override
    app.dependency_overrides[get_db_rw] = _override
    app.dependency_overrides[get_optional_user] = lambda: None
    with patch("app.tasks.redis_state.get_redis_client", side_effect=RuntimeError("no redis")):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:

            async def ask(path: str, q: str) -> dict:
                resp = await client.get(f"/api/events/{path}", params={"q": q})
                assert resp.status_code == 200, f"{path} {q!r} -> HTTP {resp.status_code}"
                return resp.json()

            yield ask
    app.dependency_overrides.clear()


def _team_cards(answer):
    return [(t["name"], t["sport_key"], t["slug"]) for t in answer["teams"]]


@pytest.mark.parametrize("typed", ["harbor state", "Harbor State Gulls", "harbor"])
async def test_a_school_is_listed_once_per_sport_and_never_as_its_catch_all_copy(
    school_routes, typed
):
    answer = await school_routes("search", typed)
    assert _team_cards(answer) == [
        (_GULLS, _NCAAF, "gulls-fb"),
        (_GULLS, _NCAAB, "gulls-mbb"),
        (_GULLS, _WNCAAB, "gulls-wbb"),
    ]
    assert [t["record"] for t in answer["teams"]] == ["8-5", "7-4", "9-2"]
    assert [t["sport_label"] for t in answer["teams"]] == [
        "Football",
        "Men's Basketball",
        "Women's Basketball",
    ], "plain words a fan says, served so the website and the app print the same ones"
    assert [t["logo"] for t in answer["teams"]] == [
        f"https://img.test/gulls-{sport}.png" for sport in ("fb", "mbb", "wbb")
    ]
    first, *rest = answer["teams"]
    assert all(set(t) == set(first) for t in rest), "one card shape for the client"
    assert all("_aliases" not in t for t in answer["teams"]), "private evidence stays private"
    assert len({t["query_names_team"] for t in answer["teams"]}) == 1


async def test_a_school_with_no_football_leads_with_mens_basketball(school_routes):
    answer = await school_routes("search", "marlow")
    assert _team_cards(answer) == [
        ("Marlow Gulls", _NCAAB, "marlow-mbb"),
        ("Marlow Gulls", _WNCAAB, "marlow-wbb"),
    ]
    assert [t["sport_label"] for t in answer["teams"]] == ["Men's Basketball", "Women's Basketball"]


async def test_a_mascot_lists_each_school_once(school_routes):
    """`gulls` names two schools. Three rows of one would crowd the other off a list of five."""
    answer = await school_routes("search", "gulls")
    assert sorted(_team_cards(answer)) == [
        (_GULLS, _NCAAF, "gulls-fb"),
        ("Marlow Gulls", _NCAAB, "marlow-mbb"),
    ]


async def test_a_catch_all_row_nothing_stands_for_is_still_listed(school_routes):
    answer = await school_routes("search", "pier point")
    assert _team_cards(answer) == [("Pier Point Herons (W)", "basketball_other", "herons-w")]
    assert "sport_label" not in answer["teams"][0], "only a school's three sports are renamed"


async def test_a_club_outside_college_is_listed_as_before(school_routes):
    """One card for the name, the league row (#4489). The catch-all row is not dropped by
    name for a club: it is the same-name collapse that leaves one card, as on master."""
    answer = await school_routes("search", "quay rovers")
    assert _team_cards(answer) == [("Quay Rovers", "soccer_harbor", "quay-league")]
    assert "sport_label" not in answer["teams"][0], "a club's card names its league as before"


async def test_the_dropdown_offers_the_school_once_and_never_the_copy(school_routes):
    answer = await school_routes("typeahead", "harbor state")
    teams = [s for s in answer["suggestions"] if s.get("type") == "team"]
    assert [(t["text"], t["sport_key"], t["team_slug"]) for t in teams] == [
        (_GULLS, _NCAAF, "gulls-fb")
    ]


async def test_the_completions_offer_one_title_that_leads_to_the_football_row(school_routes):
    answer = await school_routes("search/completions", "harbor st")
    teams = [c for c in answer["completions"] if c["type"] == "team"]
    assert teams == [{"text": _GULLS, "type": "team", "sport_key": _NCAAF, "team_slug": "gulls-fb"}]
    herons = await school_routes("search/completions", "pier po")
    assert [c["text"] for c in herons["completions"]] == ["Pier Point Herons (W)"]


# ---------------------------------------------------------------------------
# #14073 / #1206: an empty page for a name one or two letters off
# ---------------------------------------------------------------------------
#
# `stanfrd`, `march madnes`, `wembanyma` and `mahommes` each answered with an empty page.
# Search now looks, on an EMPTY page only, for the search that was meant (a competition's
# nickname, a word of a team's or a registry name) and answers that one, saying so in
# `did_you_mean`. The rules are in `tests/test_search_typo_fallback_14073.py`.

_TYPO_BOARDS = (
    {"key": "hoops", "title": _HOOPS, "ties": ([], [9]), "options": _FIELD},
    {
        "key": "seed",
        "title": "Men's NCAA Tournament 2030 top seed",
        "ties": ([], [9]),
        "options": _FIELD,
    },
    {
        "key": "cup",
        "title": "Harbor Cup 2031 winner",
        "ties": ([2], [1]),
        "options": ("Avery Stone", "Bo Reed"),
    },
)


def _shows_nothing(answer: dict) -> bool:
    keys = ("teams", "results", "futures", "futures_families", "event_concepts")
    return not any(answer.get(key) for key in keys)


@pytest.mark.parametrize(
    "typed, meant",
    [
        ("marlow march madnes", "marlow march madness"),
        ("marlow mrach madness", "marlow march madness"),
        ("marlow final fuor", "marlow final four"),
        ("marlw march madnes", "marlow march madness"),
    ],
)
async def test_a_misspelled_nickname_is_answered_as_the_nickname(tied_page, search, typed, meant):
    _before, right = await tied_page(meant, *_TYPO_BOARDS)
    assert _titles(right), "the search as meant has an answer"

    answer = await search(typed)

    assert answer["query"] == typed and answer["did_you_mean"] == meant
    assert _titles(answer) == _titles(right)
    assert [f.get("matched_outcome") for f in answer["futures"]] == [
        f.get("matched_outcome") for f in right["futures"]
    ]


@pytest.mark.parametrize("typed", ["avry stone", "avery stnoe", "avery stonne", "averry stone"])
async def test_a_misspelled_name_the_registry_holds_is_answered_as_the_name(
    tied_page, search, typed
):
    _before, right = await tied_page("avery stone", *_TYPO_BOARDS)
    assert "Harbor Cup 2031 winner" in _titles(right)

    answer = await search(typed)

    assert answer["query"] == typed and answer["did_you_mean"] == "avery stone"
    assert _titles(answer) == _titles(right)


async def test_a_misspelled_school_is_answered_as_the_school(school_routes):
    answer = await school_routes("search", "harbr state")
    assert _team_cards(answer) == [
        (_GULLS, _NCAAF, "gulls-fb"),
        (_GULLS, _NCAAB, "gulls-mbb"),
        (_GULLS, _WNCAAB, "gulls-wbb"),
    ]
    assert answer["query"] == "harbr state"
    assert answer["did_you_mean"] in ("harbor state", _GULLS)


@pytest.mark.parametrize("typed", ["zzqx quillfeather", "quillfeather", "avery quillfeather"])
async def test_a_search_nothing_is_near_keeps_its_empty_page(tied_page, search, typed):
    await tied_page("avery stone", *_TYPO_BOARDS)
    answer = await search(typed)
    assert _shows_nothing(answer) and "did_you_mean" not in answer and answer["query"] == typed


async def test_a_corrected_search_that_finds_nothing_leaves_the_empty_page(
    tied_page, search, monkeypatch
):
    """`avry quillfeather` is one letter off "avery", and "avery quillfeather" is empty too."""
    from app.routes import search as route

    await tied_page("avery stone", *_TYPO_BOARDS)
    asked: list[str] = []
    real = route._answer_corrected_search

    async def watched(corrected, typed, **more):
        asked.append(corrected)
        return await real(corrected, typed, **more)

    monkeypatch.setattr(route, "_answer_corrected_search", watched)
    answer = await search("avry quillfeather")
    assert asked == ["avery quillfeather"], "asked once, and that answer is not corrected again"
    assert _shows_nothing(answer) and "did_you_mean" not in answer


async def test_a_page_with_anything_on_it_is_never_looked_up(tied_page, search, monkeypatch):
    from app.routes import search as route

    async def never(*_a, **_k):
        raise AssertionError("a search that found something was looked up for a typo")

    await tied_page("avery stone", *_TYPO_BOARDS)
    monkeypatch.setattr(route, "_search_typo_names", never)
    for query in ("avery stone", "marlow march madness", "harbor cup"):
        answer = await search(query)
        assert not _shows_nothing(answer) and "did_you_mean" not in answer


# ---------------------------------------------------------------------------
# #16893: a read of the look-up that cannot finish costs only itself
# ---------------------------------------------------------------------------
#
# The look-up asked the titles, the team names and the registry in ONE statement, under
# 150 ms. The night #16893 was filed PostgreSQL cancelled it eight times in the nightly
# check (`part=typo_names reason=budget_exceeded`), and six misspelled searches of the
# family set kept their empty page: `wembanyma`, `lebron jmes`, `rory mcilory`, `oscrs`,
# `gramys`, `stanfrd march madnes`. A seventh, `duke march madnes`, lost a nickname that
# needs no read at all. Four reads now. Below, a read is really cancelled by PostgreSQL:
# it sleeps past its own bound.

_SLOW_NAMES = "SELECT CAST(pg_sleep(1) AS text) AS name WHERE :word <> '' AND :limit > 0"
_SLOW_TITLES = "SELECT (CAST(pg_sleep(1) AS text) = :contains) AS in_title"
_COPY_OPEN_OPTIONS = """
INSERT INTO open_futures_outcomes (outcome_id, market_id, name)
SELECT o.id, o.market_id, o.name
FROM futures_outcomes o JOIN futures_markets m ON m.id = o.market_id
WHERE m.status = 'open'
ON CONFLICT (outcome_id) DO NOTHING
"""
_UNLISTED = {
    "key": "unlisted",
    "title": "Quay Regatta 2031 winner",
    "ties": ([], []),
    "options": ("Corin Jamesby", "Bo Reed"),
}


@pytest.fixture
def cut_off(monkeypatch, caplog):
    """``cut_off(read, ...)``: those reads run past their bound and are cancelled.

    ``cut_off.lines()`` are the reads the log says gave no answer, with the reason.
    """
    from app.utils import search_typo_fallback as typo

    slow = {
        typo.READ_TITLED: ("TITLED_SQL", _SLOW_TITLES),
        typo.READ_NAMES: ("NAMES_SQL", _SLOW_NAMES),
        typo.READ_ALIAS_NAMES_BY_LETTER: (
            "ALIAS_NAMES_BY_LETTER_SQL",
            _SLOW_NAMES + " AND :first < :after",
        ),
        typo.READ_ALIAS_NAMES: ("ALIAS_NAMES_SQL", _SLOW_NAMES),
    }
    # The look-up's own bound stands: a read that sleeps a second is far past it, and a
    # read that is not slowed has all of it, however busy the machine.
    caplog.set_level("WARNING", logger="app.routes.events")

    def cut(*reads: str) -> None:
        for read in reads:
            attribute, statement = slow[read]
            monkeypatch.setattr(typo, attribute, statement)

    def lines() -> list[str]:
        found = []
        for record in caplog.records:
            message = record.getMessage()
            if "search_partial_part" in message and "part=typo_" in message:
                found.append(" ".join(w for w in message.split() if w.startswith(("part=", "reason="))))
        return found

    cut.lines = lines
    return cut


async def _copy_open_options(entity_board) -> None:
    """What the hourly task keeps: the option names of open markets, in their own table."""
    from sqlalchemy import text

    _engine, maker, _ids = entity_board
    async with maker() as session:
        await session.execute(text(_COPY_OPEN_OPTIONS))
        await session.commit()


async def _add_school(entity_board, name: str, sport_key: str, slug: str) -> None:
    from sqlalchemy import select

    from app.models.models import Sport, Team

    _engine, maker, _ids = entity_board
    async with maker() as session:
        sport = (
            await session.execute(select(Sport).where(Sport.key == sport_key))
        ).scalar_one_or_none()
        if sport is None:
            sport = Sport(key=sport_key, name=_SCHOOL_SPORTS[sport_key])
            session.add(sport)
            await session.flush()
        session.add(
            Team(
                sport_id=sport.id,
                name=name,
                slug=slug,
                abbreviation="MG",
                logo_url_small=f"https://img.test/{slug}.png",
            )
        )
        await session.commit()


@pytest.mark.parametrize("typed", ["avry stone", "avery stnoe", "averry stonne"])
async def test_with_the_registry_read_cut_off_a_name_an_open_market_offers_is_still_put_right(
    tied_page, entity_board, search, cut_off, typed
):
    """THE fault. Before, the cancelled statement took the whole look-up with it."""
    from app.utils import search_typo_fallback as typo

    _before, right = await tied_page("avery stone", *_TYPO_BOARDS)
    await _copy_open_options(entity_board)
    cut_off(typo.READ_ALIAS_NAMES_BY_LETTER, typo.READ_ALIAS_NAMES)

    answer = await search(typed)

    assert answer["query"] == typed and answer["did_you_mean"] == "avery stone"
    assert _titles(answer) == _titles(right)
    assert cut_off.lines() == [
        "part=typo_alias_names_by_letter reason=budget_exceeded",
        "part=typo_alias_names reason=budget_exceeded",
    ], "each cancelled once, and not asked again for the next word of the same search"


async def test_an_option_the_registry_never_heard_of_is_a_spelling_too(
    tied_page, entity_board, search, cut_off
):
    """`wembanyma`: a name the page can show is a name an open market offers."""
    await tied_page("avery stone", *_TYPO_BOARDS, _UNLISTED)
    await _copy_open_options(entity_board)
    right = await search("corin jamesby")
    assert "Quay Regatta 2031 winner" in _titles(right)

    for typed in ("corin jamesbi", "corn jamesby"):
        answer = await search(typed)
        assert answer["did_you_mean"] == "corin jamesby", typed
        assert _titles(answer) == _titles(right)
    assert cut_off.lines() == [], "every read answered"


@pytest.mark.parametrize("known_from", ["a team's name", "an open market's option"])
async def test_with_the_registry_read_cut_off_a_school_is_still_put_right(
    tied_page, entity_board, search, cut_off, known_from
):
    """`stanfrd march madnes`."""
    from app.utils import search_typo_fallback as typo

    _before, right = await tied_page("marlow march madness", *_TYPO_BOARDS)
    if known_from == "a team's name":
        await _add_school(entity_board, "Marlow Gulls", _NCAAB, "marlow-mbb")
    else:
        await _copy_open_options(entity_board)
    cut_off(typo.READ_ALIAS_NAMES_BY_LETTER, typo.READ_ALIAS_NAMES)

    answer = await search("marlw march madnes")

    assert answer["did_you_mean"] == "marlow march madness"
    assert _titles(answer) == _titles(right)


async def test_with_every_read_cut_off_a_misspelled_nickname_is_still_put_right(
    tied_page, search, cut_off
):
    """`duke march madnes`: the look-up of "duke" was cancelled, and "march madnes", which
    needs no read, stayed as typed with it."""
    from app.utils import search_typo_fallback as typo

    _before, right = await tied_page("marlow march madness", *_TYPO_BOARDS)
    cut_off(
        typo.READ_TITLED, typo.READ_NAMES, typo.READ_ALIAS_NAMES_BY_LETTER, typo.READ_ALIAS_NAMES
    )

    answer = await search("marlow march madnes")

    assert answer["query"] == "marlow march madnes"
    assert answer["did_you_mean"] == "marlow march madness"
    assert _titles(answer) == _titles(right)
    assert cut_off.lines() == [
        "part=typo_titles reason=budget_exceeded",
        "part=typo_names reason=budget_exceeded",
        "part=typo_alias_names_by_letter reason=budget_exceeded",
        "part=typo_alias_names reason=budget_exceeded",
    ], "each read says so under its own name, once"


async def test_with_the_whole_registry_read_cut_off_a_name_typed_alone_is_still_put_right(
    tied_page, search, cut_off
):
    """`gramys`. Only the registry holds the name here (no option copy, no team), and the
    read of the whole registry is cancelled. The names of its first letter are a range of
    the registry's ordinary index, and that read finishes."""
    from app.utils import search_typo_fallback as typo

    _before, right = await tied_page("avery stone", *_TYPO_BOARDS)
    cut_off(typo.READ_ALIAS_NAMES)

    for typed in ("avry stone", "avry"):
        answer = await search(typed)
        assert answer.get("did_you_mean") == typed.replace("avry", "avery"), typed
    assert _titles(await search("avry stone")) == _titles(right)
    assert set(cut_off.lines()) == {"part=typo_alias_names reason=budget_exceeded"}


async def test_with_both_registry_reads_cut_off_and_no_other_name_the_empty_page_stands(
    tied_page, search, cut_off
):
    """Only the registry holds this name here (no option copy, no team): what the look-up
    cannot read it does not guess."""
    from app.utils import search_typo_fallback as typo

    await tied_page("avery stone", *_TYPO_BOARDS)
    cut_off(typo.READ_ALIAS_NAMES_BY_LETTER, typo.READ_ALIAS_NAMES)
    answer = await search("avry stone")
    assert _shows_nothing(answer) and "did_you_mean" not in answer
    assert cut_off.lines() == [
        "part=typo_alias_names_by_letter reason=budget_exceeded",
        "part=typo_alias_names reason=budget_exceeded",
    ]


async def test_the_range_of_one_letter_reads_only_names_that_begin_with_it(entity_board):
    """The read on real PostgreSQL, by itself: its range, its floor and its order."""
    from sqlalchemy import text

    from app.utils import search_typo_fallback as typo

    _engine, maker, _ids = entity_board
    async with maker() as session:
        for setting in typo.READ_SETTINGS_SQL:
            await session.execute(text(setting))
        for word, begins in (("avry", "a"), ("stnoe", "s"), ("zzqxv", "z")):
            first, after = typo.letter_range(word)
            rows = (
                await session.execute(
                    text(typo.ALIAS_NAMES_BY_LETTER_SQL),
                    {"word": word, "first": first, "after": after, "limit": typo.CANDIDATES},
                )
            ).all()
            assert all(row.name.startswith(begins) for row in rows), (word, rows)
            if word == "avry":
                assert "avery stone" in [row.name for row in rows]
        whole = (
            await session.execute(
                text(typo.ALIAS_NAMES_SQL), {"word": "stnoe", "limit": typo.CANDIDATES}
            )
        ).all()
        assert "avery stone" in [row.name for row in whole], "the whole read holds it"
        await session.rollback()


async def test_a_word_whose_title_read_was_cut_off_is_kept_as_typed(
    tied_page, entity_board, search, cut_off
):
    """Not known to be in no open market's title, so it is not changed."""
    from app.utils import search_typo_fallback as typo

    await tied_page("avery stone", *_TYPO_BOARDS)
    await _copy_open_options(entity_board)
    cut_off(typo.READ_TITLED)
    answer = await search("avry stone")
    assert _shows_nothing(answer) and "did_you_mean" not in answer
    assert cut_off.lines() == ["part=typo_titles reason=budget_exceeded"]


async def test_only_what_was_typed_is_logged_as_a_search(tied_page, search, monkeypatch):
    from app.routes import events as events_route
    from app.routes import search as route

    await tied_page("avery stone", *_TYPO_BOARDS)
    logged: list[tuple[str, bool, int]] = []

    def record(payload, *, q, request, current_user):
        logged.append((q, events_route._suppress_search_log.get(), len(payload["futures"])))

    monkeypatch.setattr(route, "_record_search_query", record)
    answer = await search("avry stone")
    assert answer["did_you_mean"] == "avery stone"
    counted = [(q, n) for q, quiet, n in logged if not quiet]
    assert counted == [("avry stone", len(answer["futures"]))]
    assert [q for q, quiet, _n in logged if quiet] == ["avery stone"]


class _KeptAnswers:
    """Redis as the route's answer cache uses it: a value, how long it is kept, and a
    clock a test can move (``now``, in seconds)."""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}
        self.ends: dict[str, float] = {}
        self.now = 0.0

    def get(self, key: str):
        if key in self.ends and self.ends[key] <= self.now:
            for held in (self.store, self.ttls, self.ends):
                held.pop(key, None)
        return self.store.get(key)

    def setex(self, key: str, ttl: int, value: str) -> bool:
        self.store[key] = value
        self.ttls[key] = ttl
        self.ends[key] = self.now + ttl
        return True

    def ttl(self, key: str) -> int:
        if self.get(key) is None:
            return -2
        return int(self.ends[key] - self.now) if key in self.ends else -1


class _StatementCutOff(Exception):
    """What Postgres raises when a statement outruns its bound."""

    sqlstate = "57014"


@pytest.fixture
async def kept_typo(tied_page, search, monkeypatch):
    """`avry stone` answered as `avery stone`, with the answer cache on and in reach.

    ``kept.fail(how)`` makes the SECOND answer's futures read fail ("cut_off": the
    statement is cancelled, the stage is lost; "out_of_time": the outcome arm does not
    merge; "retry": the second answer fails outright) or the names read before it
    ("names"), and ``kept.mend()`` puts it back. ``kept.age`` is the worker's age in
    seconds, and ``kept.redis.now`` the cache's clock.
    """
    import json
    from types import SimpleNamespace

    from app.routes import events as events_route
    from app.routes import search as route
    from app.utils import search_cache as sc

    _before, right = await tied_page("avery stone", *_TYPO_BOARDS)
    assert "Harbor Cup 2031 winner" in _titles(right)
    redis = _KeptAnswers()
    monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda **_kw: redis)
    kept = SimpleNamespace(redis=redis, right=right, search=search, age=3600.0, how=None)
    for module in (events_route, route):
        if hasattr(module, "_search_worker_age_seconds"):
            monkeypatch.setattr(module, "_search_worker_age_seconds", lambda: kept.age)
    real = events_route._fetch_futures_window

    async def window(*args, **kwargs):
        if kept.how and route._search_typo_retry.get():
            if kept.how == "cut_off":
                raise _StatementCutOff("canceling statement due to statement timeout")
            if kept.how == "retry":
                raise RuntimeError("the second answer failed")
            if kept.how == "out_of_time":
                if kwargs.get("split_report") is not None:
                    kwargs["split_report"]["state"] = "absent"
                return [], "budget_exceeded"
        return await real(*args, **kwargs)

    monkeypatch.setattr(events_route, "_fetch_futures_window", window)
    real_names = route._search_typo_names

    async def names(*args, **kwargs):
        return None if kept.how == "names" else await real_names(*args, **kwargs)

    monkeypatch.setattr(route, "_search_typo_names", names)

    def key(q: str) -> str:
        return sc.search_response_cache_key(
            q=q, sport=None, tags=None, page=1, per_page=25, days_back=30, include_upcoming=True
        )

    def last_complete(q: str) -> list[str] | None:
        raw = redis.store.get(sc.search_last_good_cache_key(key(q)))
        return _titles(json.loads(raw)) if raw else None

    def run_out() -> None:
        """The three minutes pass: the kept answers go, the last complete copies stay."""
        for q in ("avry stone", "avery stone"):
            redis.store.pop(key(q), None)
            redis.ttls.pop(key(q), None)

    kept.key, kept.last_complete, kept.run_out = key, last_complete, run_out
    kept.fail = lambda how: setattr(kept, "how", how)
    kept.mend = lambda: setattr(kept, "how", None)
    return kept


async def test_a_corrected_answer_is_kept_under_both_spellings_when_it_was_complete(kept_typo):
    kept = kept_typo
    answer = await kept.search("avry stone")
    assert answer["did_you_mean"] == "avery stone" and _titles(answer) == _titles(kept.right)
    for q in ("avry stone", "avery stone"):
        assert kept.redis.ttls[kept.key(q)] == 180, q
        assert kept.last_complete(q) == _titles(kept.right), q


async def test_a_typo_answered_while_the_second_lookup_loses_a_stage_recovers_on_the_next_ask(kept_typo):
    """Checker's replay on real rows. The market is back the moment the read is."""
    kept = kept_typo
    await kept.search("avry stone")
    kept.run_out()

    kept.fail("cut_off")
    broken = await kept.search("avry stone")
    # Whatever the second answer still found is shown, and the page says it stopped early.
    assert broken.get("degraded"), "a page that lost a stage is not known to be whole"
    # Nothing is kept under either spelling, and the complete copies from before stand.
    for q in ("avry stone", "avery stone"):
        assert kept.key(q) not in kept.redis.store, q
        assert kept.last_complete(q) == _titles(kept.right), q

    kept.mend()
    for q in ("avry stone", "avery stone"):
        recovered = await kept.search(q)
        assert _titles(recovered) == _titles(kept.right), f"{q!r} did not recover at once"
        assert kept.redis.ttls[kept.key(q)] == 180, q
    assert (await kept.search("avry stone"))["did_you_mean"] == "avery stone"


async def test_inside_the_restart_window_the_last_complete_copy_stands_in_for_the_lost_stage(kept_typo):
    kept = kept_typo
    await kept.search("avry stone")
    kept.run_out()

    kept.age = 5.0
    kept.fail("cut_off")
    answer = await kept.search("avry stone")
    assert _titles(answer) == _titles(kept.right) and answer["did_you_mean"] == "avery stone"
    assert kept.last_complete("avry stone") == _titles(kept.right)
    # The stand-in is kept for the short life only.
    assert kept.redis.ttls[kept.key("avry stone")] == 30


async def test_a_second_answer_whose_arm_ran_out_of_time_is_kept_for_the_short_life_under_both_spellings(
    kept_typo,
):
    kept = kept_typo
    await kept.search("avry stone")
    kept.run_out()

    kept.fail("out_of_time")
    await kept.search("avry stone")
    for q in ("avry stone", "avery stone"):
        assert kept.redis.ttls.get(kept.key(q), 30) == 30, f"{q!r} kept a thin page for the full life"
        assert kept.last_complete(q) == _titles(kept.right), q

    kept.mend()
    kept.run_out()
    recovered = await kept.search("avry stone")
    assert _titles(recovered) == _titles(kept.right) and kept.redis.ttls[kept.key("avry stone")] == 180


_NEW_MARKET = "Harbor Cup 2031 winner"


def _older_typo_copy(right: dict) -> dict:
    """The typo's page as it was before the new market appeared: last year's in its place."""
    cards = [
        {**card, "id": 1, "name": "Harbor Cup 2030 winner"} if card["name"] == _NEW_MARKET else card
        for card in right["futures"]
    ]
    assert _NEW_MARKET in _titles(right) and _NEW_MARKET not in [card["name"] for card in cards]
    return {**right, "query": "avry stone", "did_you_mean": "avery stone", "futures": cards}


@pytest.mark.parametrize("first", ["avery stone", "avry stone"], ids=["correct first", "typo first"])
@pytest.mark.parametrize("fault", ["cut_off", "out_of_time", "names", "retry"])
async def test_after_a_restart_the_older_copy_never_replaces_a_newer_complete_answer(
    kept_typo, fault, first
):
    """Checker's second replay on real rows, in both orders and past every expiry.

    The worker is five seconds old. The typo holds a complete copy from 15 seconds ago,
    before a market appeared; the corrected spelling holds none. The second lookup fails
    once, and the old copy stands in: that is the restart protection, and it is expected.
    Then the fault is gone. Correct spelling first, its fresh complete answer is kept;
    the typo's second answer is read from that cache and reports no health, and the
    older copy was put back in its place, every 30 seconds, until 186 seconds."""
    import json

    from app.utils import search_cache as sc

    kept = kept_typo
    redis = kept.redis
    whole = _titles(kept.right)
    older = _older_typo_copy(kept.right)
    redis.setex(sc.search_last_good_cache_key(kept.key("avry stone")), 165, json.dumps(older, default=str))
    second = "avry stone" if first == "avery stone" else "avery stone"

    kept.age = 5.0
    kept.fail(fault)
    stood_in = await kept.search("avry stone")
    assert _titles(stood_in) == _titles(older), "the restart protection: the copy from before"

    kept.mend()
    for at in (31, 62, 93, 124, 155, 166, 186, 217):
        redis.now, kept.age = float(at), 5.0 + at
        for q in (first, second):
            answer = await kept.search(q)
            assert _titles(answer) == whole, f"{q!r} at {at}s is missing a market it had"
        # The typo's own copy is never older than the page it was just given.
        assert kept.last_complete("avry stone") == whole, at


@pytest.mark.parametrize("first", ["avery stone", "avry stone"], ids=["correct first", "typo first"])
@pytest.mark.parametrize("old_copy, age", [(False, 5.0), (True, 3600.0)], ids=["no older copy", "long up"])
async def test_recovery_is_the_same_with_no_older_copy_and_outside_the_restart_window(
    kept_typo, first, old_copy, age
):
    import json

    from app.utils import search_cache as sc

    kept = kept_typo
    redis = kept.redis
    whole = _titles(kept.right)
    if old_copy:
        older = _older_typo_copy(kept.right)
        redis.setex(sc.search_last_good_cache_key(kept.key("avry stone")), 165, json.dumps(older, default=str))
    second = "avry stone" if first == "avery stone" else "avery stone"
    kept.age = age
    kept.fail("cut_off")
    await kept.search("avry stone")
    kept.mend()
    for at in (31, 62, 166, 186):
        redis.now, kept.age = float(at), age + at
        for q in (first, second):
            assert _titles(await kept.search(q)) == whole, f"{q!r} at {at}s"


async def test_the_corrected_spellings_own_stand_in_is_what_the_typo_is_given(kept_typo):
    """Both spellings hold a copy, the typo's the older. Inside the restart window the
    second answer loses its stage and serves its own last complete copy: that page, not
    the typo's older one, is the typo's page, and it is not marked as stopped early."""
    import json

    from app.utils import search_cache as sc

    kept = kept_typo
    redis = kept.redis
    whole = _titles(kept.right)
    older = _older_typo_copy(kept.right)
    redis.setex(sc.search_last_good_cache_key(kept.key("avry stone")), 100, json.dumps(older, default=str))
    redis.setex(sc.search_last_good_cache_key(kept.key("avery stone")), 150, json.dumps(kept.right, default=str))

    kept.age = 5.0
    kept.fail("cut_off")
    answer = await kept.search("avry stone")
    assert _titles(answer) == whole and "degraded" not in answer
    assert answer["did_you_mean"] == "avery stone" and answer["query"] == "avry stone"
    assert redis.ttls[kept.key("avry stone")] == 30
    assert kept.last_complete("avry stone") == whole
    assert redis.ttl(sc.search_last_good_cache_key(kept.key("avry stone"))) == 150, "the corrected copy's own life"


async def test_the_look_up_leaves_the_session_as_it_found_it(entity_board):
    import time

    from sqlalchemy import text

    from app.routes import search as route

    _engine, maker, _ids = entity_board
    async with maker() as session:
        plan_mode = (await session.execute(text("SHOW plan_cache_mode"))).scalar()
        read = await route._search_typo_names(session, "stnoe", time.monotonic() + 5)
        assert "avery stone" in read.names and read.in_title is False and read.whole is True
        # pg_trgm's own default, once the first read has loaded it: each read's looser
        # floor went back with its savepoint.
        floor = (await session.execute(text("SHOW pg_trgm.word_similarity_threshold"))).scalar()
        assert float(floor) == 0.6
        known = await route._search_typo_names(session, "stone", time.monotonic() + 5)
        assert known.in_title is True and known.whole is True
        nothing = await route._search_typo_names(session, "zzqxv", time.monotonic() + 5)
        assert nothing == ([], False, True), "four reads, four answers, no name"
        after = (await session.execute(text("SHOW pg_trgm.word_similarity_threshold"))).scalar()
        assert after == floor, "the floor was set for the read only"
        assert (await session.execute(text("SHOW plan_cache_mode"))).scalar() == plan_mode, (
            "the plan mode was set for the read only (#16893)"
        )
        assert plan_mode != "force_custom_plan"
        assert (await session.execute(text("SHOW statement_timeout"))).scalar() != "150ms"


# ---- a winner question opens with the winner board (#14073) ----
#
# "who will win the super bowl" opened with a page of "Will <brand> run an Ad during the
# Super Bowl?" markets. Each holds both typed words, has the better tier and trades more;
# the board that answers the search is titled "Pro Football Champion" and holds neither.


def _settled_price(rank: int) -> dict:
    """A board with nothing left to ask: its first option at 99%, the rest at next to nothing."""
    at = 0.99 if rank == 1 else 0.003
    return {"current_probability": at, "current_yes_bid": at, "current_yes_ask": at}


_CHAMPION = "2030 NFL Champion"  # stored "2030 Pro Football Champion"; as a reader is shown it
_YES_NO = ("Yes", "No")


def _super_bowl_boards():
    """More side markets than a page holds, every one ahead of the champion's board by tier
    and by volume, and the champion's board with the worst of both."""
    ads = [
        _board(f"ad{i}", f"Will Brand {i} run an Ad during Super Bowl LXV?", _YES_NO, tier=1, volume=900_000 - i)
        for i in range(8)
    ]
    seen = [
        _board(f"seen{i}", f"Will Person {i} attend Super Bowl LXV?", _YES_NO, tier=1, volume=800_000 - i)
        for i in range(6)
    ]
    return (
        *ads,
        *seen,
        _board("half", "Pro Football Championship Halftime Show: Performers", tier=1, volume=950_000),
        _board("mvp", "Pro Football Championship MVP?", tier=1, volume=940_000),
        _board("division", "Pro Football Champion: Winning Division", tier=1, volume=930_000),
        _board("nfc", "Pro Football: 2030 NFC Champion", tier=1, volume=920_000),
        _board("toss", "Super Bowl LXV Coin Toss Winner", ("Heads", "Tails"), tier=1, volume=910_000),
        _board("champion", "2030 Pro Football Champion", tier=5, volume=1),
    )


@pytest.mark.parametrize(
    "typed",
    [
        "who will win the super bowl",
        "Who wins the Super Bowl?",
        "super bowl winner",
        "super bowl champion",
        "superbowl winner",
    ],
)
async def test_a_winner_question_opens_with_the_board_that_says_who_wins(tied_page, typed):
    before, after = await tied_page(typed, *_super_bowl_boards())
    for page in (before, after):
        assert _titles(page)[0] == _CHAMPION, _titles(page)
        assert len(_titles(page)) == len(set(_titles(page))), "one card each"


@pytest.mark.parametrize(
    "typed", ["who will win the super bowl", "super bowl winner", "super bowl champion"]
)
async def test_the_dropdown_lists_the_winner_board_ahead_of_its_other_markets(
    tied_page, typeahead, typed
):
    await tied_page(typed, *_super_bowl_boards())
    rows = (await typeahead(typed))["suggestions"]
    markets = [row["text"] for row in rows if row["type"] == "futures"]
    assert markets and markets[0] == _CHAMPION, markets


@pytest.mark.parametrize("typed", ["super bowl", "Super Bowl", "the super bowl", "superbowl"])
async def test_the_bare_name_of_a_marquee_championship_opens_with_its_champion_board(tied_page, typed):
    """Ruled 2026-12-27: the name alone is a search for the winner too. It opened with the
    same page of ad and attendance markets that the winner question did."""
    before, after = await tied_page(typed, *_super_bowl_boards())
    for page in (before, after):
        assert _titles(page)[0] == _CHAMPION, _titles(page)
        assert len(_titles(page)) == len(set(_titles(page))), "one card each"
        assert len(_titles(page)) == 10 and any("Ad during" in title for title in _titles(page)[1:])


async def test_the_game_itself_leads_beside_the_champion_board(tied_page):
    """"Super Bowl LXV Winner" says who wins as plainly as the season's board does."""
    game = "Super Bowl LXV Winner"
    before, _after = await tied_page(
        "super bowl", _board("game", game, ("Marlow", "Lakeside"), tier=5, volume=2), *_super_bowl_boards()
    )
    assert sorted(_titles(before)[:2]) == sorted([_CHAMPION, game]), _titles(before)


async def test_the_dropdown_of_the_bare_name_lists_the_champion_board_first_too(tied_page, typeahead):
    await tied_page("super bowl", *_super_bowl_boards())
    rows = (await typeahead("super bowl"))["suggestions"]
    markets = [row["text"] for row in rows if row["type"] == "futures"]
    assert markets and markets[0] == _CHAMPION, markets


@pytest.mark.parametrize("typed", ["super bowl ad", "super bowl attend"])
async def test_a_search_for_more_than_the_name_keeps_the_page_it_had(tied_page, typed):
    """"super bowl ad" asks about the ads. Only the name alone is a search for the winner."""
    before, _after = await tied_page(typed, *_super_bowl_boards())
    assert _titles(before) and _CHAMPION not in _titles(before)[:1], _titles(before)
    assert "Super Bowl" in _titles(before)[0]


@pytest.mark.parametrize(
    "typed, stored, shown, crowd",
    [
        ("world series", "2030 Pro Baseball Champion", "2030 MLB Champion",
         "Will Team {i} advance to the World Series in the 2030 MLB Playoffs?"),
        ("stanley cup", "2030 Pro Hockey Champion", "2030 NHL Champion",
         "Will Team {i} advance to the Second Round of the 2030 Stanley Cup Playoffs?"),
        ("nba finals", "2030 Pro Basketball Champion", "2030 NBA Champion",
         "Will Team {i} advance to the NBA Finals in the 2030 NBA Playoffs?"),
        ("the masters", "2030 The Masters Champion", "2030 The Masters Champion",
         "Will Player {i} make the cut at the Masters?"),
    ],
)
async def test_each_marquee_name_opens_with_its_own_board(tied_page, typed, stored, shown, crowd):
    """The board is at the bottom by tier and by volume, under more side markets than a
    page holds, each of which holds the typed name."""
    side = [_board(f"s{i}", crowd.format(i=i), _YES_NO, tier=1, volume=900_000 - i) for i in range(14)]
    before, after = await tied_page(typed, *side, _board("board", stored, tier=5, volume=1))
    for page in (before, after):
        assert _titles(page)[0] == shown, _titles(page)


async def test_march_madness_alone_opens_with_both_champion_boards(tied_page):
    wins = [
        _board(f"w{i}", f"College Basketball (M): Team {i} Regular Season Wins", ("Over", "Under"), tier=1, volume=900 - i)
        for i in range(12)
    ]
    womens = "Women's 2030 College Basketball Champion"
    before, _after = await tied_page(
        "march madness", *wins, _board("hoops", _HOOPS, tier=5, volume=2), _board("womens", womens, tier=5, volume=1)
    )
    assert sorted(_titles(before)[:2]) == sorted([_HOOPS, womens]), _titles(before)


# ---- the Super Bowl's ad and halftime markets, by what a fan types (#14073) ----
#
# "super bowl ads", "super bowl commercials" and "super bowl halftime" found nothing: the
# venues title those markets "... run an Ad during Super Bowl LXV?", "... advertise during
# the Big Game?" and "Pro Football Championship Halftime Show: Performers".

_AD_BOARD = "Which brands will advertise during the Big Game?"
_HALFTIME_BOARD = "NFL Championship Halftime Show: Performers"  # stored "Pro Football ..."


def _super_bowl_side_markets():
    """The ad and halftime markets the way the venues title them, each board of a whole
    question at the bottom by tier and by volume, under more yes-or-no slices than a page
    holds, with titles that only hold the letters beside them."""
    ad_slices = [
        _board(f"adslice{i}", f"Will Brand {i} run an Ad during Super Bowl LXV?", _YES_NO, tier=1, volume=900_000 - i)
        for i in range(12)
    ]
    song_slices = [
        _board(f"song{i}", f"Will Song {i} be played at the 2030 Big Game halftime show?", _YES_NO, tier=1, volume=800_000 - i)
        for i in range(24)
    ]
    return (
        *ad_slices,
        *song_slices,
        _board("adsboard", "Which companies will run ads during the 2030 Big Game?", tier=2, volume=700_000),
        _board("cameo", "Who will appear in a 2030 Big Game commercial?", tier=2, volume=690_000),
        _board("adboard", _AD_BOARD, tier=5, volume=1),
        _board("halfboard", "Pro Football Championship Halftime Show: Performers", tier=5, volume=1),
        # Titles that hold the letters and are about something else.
        _board("bunny", "Will Bad Bishop attend Super Bowl LXV?", _YES_NO, tier=1, volume=999_000),
        _board("lady", "Will Lady Marlow attend Super Bowl LXV?", _YES_NO, tier=1, volume=998_000),
        _board("adam", "Will Adam Reed attend Super Bowl LXV?", _YES_NO, tier=1, volume=997_000),
        _board("big12", "Big 12 Points Per Game Leader", tier=1, volume=996_000),
        _board("toss", "Super Bowl LXV Coin Toss Winner", ("Heads", "Tails"), tier=1, volume=995_000),
        _board("champion", "2030 Pro Football Champion", tier=5, volume=1),
    )


def _is_about_the_ads(title: str) -> bool:
    import re

    return re.search(r"\b(ad|ads|advertise|commercial)\b", title, re.IGNORECASE) is not None


@pytest.mark.parametrize(
    "typed",
    [
        "super bowl ads",
        "super bowl ad",
        "super bowl commercial",
        "super bowl commercials",
        "Super Bowl Ads",
        "superbowl ads",
        "superbowl commercials",
    ],
)
async def test_a_search_for_the_super_bowls_ads_finds_them_and_opens_with_the_board(tied_page, typed):
    before, after = await tied_page(typed, *_super_bowl_side_markets())
    for page in (before, after):
        titles = _titles(page)
        assert titles and titles[0] == _AD_BOARD, titles
        assert len(titles) == 10 and len(set(titles)) == 10
        assert all(_is_about_the_ads(title) for title in titles), titles
        assert any("run an Ad during Super Bowl" in title for title in titles), titles


@pytest.mark.parametrize(
    "typed", ["super bowl halftime", "super bowl halftime show", "superbowl halftime", "Super Bowl Halftime"]
)
async def test_a_search_for_the_super_bowls_halftime_finds_it_and_opens_with_the_board(tied_page, typed):
    before, after = await tied_page(typed, *_super_bowl_side_markets())
    for page in (before, after):
        titles = _titles(page)
        assert titles and titles[0] == _HALFTIME_BOARD, titles
        assert len(titles) == 10 and all("halftime" in title.lower() for title in titles), titles


@pytest.mark.parametrize("typed, board", [("super bowl ads", _AD_BOARD), ("super bowl halftime", _HALFTIME_BOARD)])
async def test_the_dropdown_lists_the_board_ahead_of_its_slices(tied_page, typeahead, typed, board):
    await tied_page(typed, *_super_bowl_side_markets())
    rows = (await typeahead(typed))["suggestions"]
    markets = [row["text"] for row in rows if row["type"] == "futures"]
    assert markets and markets[0] == board, markets
    if "ads" in typed:
        assert all(_is_about_the_ads(title) for title in markets), markets


@pytest.mark.parametrize("typed", ["super bowl", "super bowl winner", "who will win the super bowl"])
async def test_the_name_and_the_winner_question_still_open_with_the_champion_board(tied_page, typed):
    """With every ad and halftime market on the board: the champion's board leads them."""
    before, after = await tied_page(typed, *_super_bowl_side_markets())
    for page in (before, after):
        assert _titles(page)[0] == _CHAMPION, _titles(page)
        assert _AD_BOARD not in _titles(page)[:1] and _HALFTIME_BOARD not in _titles(page)[:1]


async def test_a_question_about_one_team_is_not_a_winner_question(tied_page):
    """"will marlow win the super bowl" asks about Marlow. The champion's board is on its
    page for Marlow's sake (one of its options), not hoisted over what the search found."""
    own = "Will Marlow win Super Bowl LXV?"
    before, _after = await tied_page(
        "will marlow win the super bowl", _board("own", own, _YES_NO, tier=5, volume=1), *_super_bowl_boards()
    )
    assert _titles(before)[0] == own


async def test_a_nickname_no_title_holds_is_asked_by_its_other_wording(tied_page):
    """"win" stayed a typed word, so every title had to hold it, and the champion's board
    ("... College Basketball Champion") holds neither "win" nor "march madness"."""
    wins = [
        _board(f"w{i}", f"College Basketball (M): Team {i} Regular Season Wins", ("Over", "Under"), tier=1, volume=900 - i)
        for i in range(12)
    ]
    womens = "Women's 2030 College Basketball Champion"
    before, _after = await tied_page(
        "who will win march madness",
        *wins,
        _board("mop", "Men's NCAA Tournament Most Outstanding Player Winner", tier=1, volume=950),
        _board("hoops", _HOOPS, tier=5, volume=2),
        _board("womens", womens, tier=5, volume=1),
    )
    assert sorted(_titles(before)[:2]) == sorted([_HOOPS, womens]), _titles(before)


async def test_a_board_with_nothing_left_to_ask_does_not_lead(tied_page):
    """Last season's board, still stored open at 99%, is not the answer to who WILL win."""
    before, _after = await tied_page(
        "super bowl winner",
        _board("old", "2029 Pro Football Champion", tier=1, volume=999_999, settled=True),
        *_super_bowl_boards(),
    )
    assert _titles(before)[0] == _CHAMPION, _titles(before)


async def test_champions_league_is_an_events_name_not_a_winner_word(tied_page):
    """"champions" is set aside from no search: with it gone "champions league winner" is
    any league's winner, and the shortest such title led the page."""
    boards = (
        _board("j", "Harbor League: 2030 Winner", tier=1, volume=990),
        _board("f", "J League Winner", tier=1, volume=980),
        _board("q", "Will Marlow qualify for the Champions League?", _YES_NO, tier=1, volume=960),
        _board("cl", "Champions League Winner", tier=5, volume=1),
    )
    before, _after = await tied_page("champions league winner", *boards)
    assert _titles(before)[0] == "Champions League Winner", _titles(before)


async def test_a_search_that_asks_for_no_winner_compiles_no_winner_arm():
    from app.routes import events as events_route

    plain = [("super", None), ("bowl", None)]
    assert events_route._winner_question_futures_arms([*plain, ("halftime", None)], "super bowl halftime") == []
    assert events_route._winner_question_futures_arms([*plain, ("ads", None)], "super bowl ads") == []
    # The bare name of a marquee championship is a search for the winner (ruled 2026-12-27).
    assert len(events_route._winner_question_futures_arms(plain, "super bowl")) == 2
    assert events_route._winner_question_futures_arms([("winner", "champion")], "winner") == []
    arms = events_route._winner_question_futures_arms([*plain, ("winner", "champion")], "super bowl winner")
    assert len(arms) == 2, "the typed name, and the nickname's other wording"


# ---- the instant answer: the searched thing's own numbers, first (#14073) ----


async def test_a_thing_and_what_about_it_gets_its_numbers_above_the_cards(tied_page):
    seeds = "NCAA Tournament 2030: top seeds"
    before, after = await tied_page(
        "marlow march madness", _priced("hoops", _HOOPS), _priced("seeds", seeds)
    )
    assert before == after
    answer = after["instant_answer"]
    assert set(answer) == {"label", "entity_id", "rows"}
    assert (answer["label"], answer["entity_id"]) == ("Marlow", None)
    assert [row["label"] for row in answer["rows"]] == _titles(after)[:2], "the page's own order"
    for row in answer["rows"]:
        card = _card_named(after, row["label"])
        lead = card["top_outcomes"][0]
        assert set(row) == {"market_id", "outcome_id", "label", "probability"}
        assert (row["market_id"], row["outcome_id"]) == (card["id"], lead["id"])
        assert row["probability"] == lead["probability"] == card["matched_outcome"]["probability"]


async def test_a_yes_or_no_market_about_the_same_school_is_a_row_with_its_yes(tied_page):
    makes_it = "Will Marlow make the NCAA Tournament?"
    _before, after = await tied_page(
        "marlow march madness",
        _priced("hoops", _HOOPS),
        _board("makes", makes_it, ("Yes", "No")),
        _board("other", "Will Lakeside make the NCAA Tournament?", ("Yes", "No")),
    )
    answer = after["instant_answer"]
    assert sorted(row["label"] for row in answer["rows"]) == sorted([_HOOPS, makes_it])
    row = next(row for row in answer["rows"] if row["label"] == makes_it)
    card = _card_named(after, makes_it)
    yes = next(leg for leg in card["top_outcomes"] if leg["name"] == "Yes")
    assert (row["market_id"], row["outcome_id"], row["probability"]) == (
        card["id"],
        yes["id"],
        yes["probability"],
    )


@pytest.mark.parametrize("other", ["Marlow State", "Marlow Tech", "North Marlow"])
async def test_a_yes_or_no_market_about_a_school_with_a_longer_name_is_not_a_row(tied_page, other):
    """Checker's replay, through the route and a real database. A board lists Marlow and,
    separately, the other school. The other school's yes-or-no market holds every word of
    "Marlow" and is on the page; its Yes is not set under Marlow's name."""
    makes_it = "Will Marlow make the NCAA Tournament?"
    theirs = f"Will {other} make the NCAA Tournament?"
    _before, after = await tied_page(
        "marlow march madness",
        _priced("hoops", _HOOPS, options=("Lakeside", "Marlow", "Hillside", other)),
        _board("makes", makes_it, ("Yes", "No")),
        _board("theirs", theirs, ("Yes", "No")),
    )
    assert theirs in _titles(after), "the other school's market is on the page"
    assert _card_named(after, _HOOPS)["matched_outcome"]["name"] == "Marlow"
    answer = after["instant_answer"]
    assert answer["label"] == "Marlow"
    assert sorted(row["label"] for row in answer["rows"]) == sorted([_HOOPS, makes_it])
    their_ids = {leg["id"] for leg in _card_named(after, theirs)["top_outcomes"]}
    assert not their_ids & {row["outcome_id"] for row in answer["rows"]}


async def test_the_other_schools_market_alone_leaves_no_instant_answer(tied_page):
    """With Marlow's own yes-or-no market gone, one board is not an answer: the other
    school's market does not make up the second row."""
    theirs = "Will Marlow State make the NCAA Tournament?"
    _before, after = await tied_page(
        "marlow march madness",
        _priced("hoops", _HOOPS, options=("Lakeside", "Marlow", "Hillside", "Marlow State")),
        _board("theirs", theirs, ("Yes", "No")),
    )
    assert {_HOOPS, theirs} <= set(_titles(after))
    assert _card_named(after, _HOOPS)["matched_outcome"]["name"] == "Marlow"
    assert "instant_answer" not in after


@pytest.mark.parametrize("leads_on", [(), ("hoops",), ("seeds",), ("hoops", "seeds")])
async def test_the_answer_stands_when_the_school_leads_a_board_on_price(tied_page, leads_on):
    """Checker's replay through the route and a real database. Two boards list Marlow.
    Where a rival is priced above it the card moves Marlow to the head and marks it;
    where Marlow leads on price the card is left alone and carries no mark. The answer
    has both boards either way, each with Marlow's own number."""
    seeds = "NCAA Tournament 2030: top seeds"
    trails, leads = ("Lakeside", "Marlow", "Hillside"), ("Marlow", "Lakeside", "Hillside")
    _before, after = await tied_page(
        "marlow march madness",
        _priced("hoops", _HOOPS, options=leads if "hoops" in leads_on else trails),
        _priced("seeds", seeds, options=leads if "seeds" in leads_on else trails),
    )
    for key, title in (("hoops", _HOOPS), ("seeds", seeds)):
        card = _card_named(after, title)
        assert card["top_outcomes"][0]["name"] == "Marlow"
        # The card's own contract is unchanged: a leader is not marked.
        assert (card["matched_outcome"] is None) == (key in leads_on), key
        assert bool(card["top_outcomes"][0].get("query_match")) == (key not in leads_on), key
    answer = after["instant_answer"]
    assert answer["label"] == "Marlow"
    assert sorted(row["label"] for row in answer["rows"]) == sorted([_HOOPS, seeds])
    for row in answer["rows"]:
        lead = _card_named(after, row["label"])["top_outcomes"][0]
        assert (row["outcome_id"], row["probability"]) == (lead["id"], lead["probability"])


async def test_a_board_led_by_another_school_is_still_no_row(tied_page):
    """The control: a favourite the search does not name is not taken for the answer."""
    seeds = "NCAA Tournament 2030: top seeds"
    _before, after = await tied_page(
        "marlow march madness",
        _priced("hoops", _HOOPS, options=("Lakeside", "Marlow", "Hillside")),
        _priced("seeds", seeds, options=("Lakeside", "Hillside", "Eastmere")),
    )
    assert {_HOOPS} <= set(_titles(after))
    assert "instant_answer" not in after


async def test_one_board_is_not_an_instant_answer(tied_page):
    _before, after = await tied_page("marlow march madness", _priced("hoops", _HOOPS))
    assert _titles(after) == [_HOOPS] and "instant_answer" not in after


async def test_a_bare_name_has_no_instant_answer(tied_page):
    """Its page is already that thing's markets: two boards that list Marlow, and no
    word typed about either."""
    seeds = "NCAA Tournament 2030: top seeds"
    _before, after = await tied_page("marlow", _priced("hoops", _HOOPS), _priced("seeds", seeds))
    assert {_HOOPS, seeds} <= set(_titles(after))
    assert "instant_answer" not in after



# ---- the Super Bowl's reviewed board (#16893) ----
#
# The night #16893 was filed, three Super Bowl searches missed "the first market is the
# NFL champion's". The page had opened with the champion's board each time. Three venues
# list that question; one title is reviewed as the board their prices are blended on, the
# sportsbook's "NFL Super Bowl Winner", and a card of any of the three is served under
# that title once the blend is held. The check asked for a title holding "champion".
#
# What was wrong in the order: counted by its words the reviewed board has one beyond the
# event ("NFL"). A venue's own copy ("2027 Pro Football Champion", none) was listed ahead
# of it, in the dropdown and on a page built before the blend was held. And with no copy
# in reach it tied with every board one word narrower, a most-valuable-player market
# among them, and the order they came in decided which led.

_REVIEWED = "NFL Super Bowl Winner"
_CLUBS = (
    ("Marlow Herons", "MRH", 0.30),
    ("Lakeside Gulls", "LKG", 0.25),
    ("Hillside Otters", "HSO", 0.20),
    ("Eastmere Terns", "EMT", 0.15),
)


def _narrower_boards():
    """Every one ahead of the champion's boards by tier and by volume: the ad and
    attendance markets that hold the typed words, and the boards one word narrower."""
    return (
        *[
            _board(f"ad{i}", f"Will Brand {i} run an Ad during Super Bowl LXV?", _YES_NO, tier=1, volume=900_000 - i)
            for i in range(8)
        ],
        *[
            _board(f"seen{i}", f"Will Person {i} attend Super Bowl LXV?", _YES_NO, tier=1, volume=800_000 - i)
            for i in range(6)
        ],
        _board("mvpwinner", "Super Bowl LXV MVP Winner", tier=1, volume=990_000),
        _board("nfc", "Pro Football: 2030 NFC Champion", tier=1, volume=980_000),
        _board("afc", "Pro Football: 2030 AFC Champion", tier=1, volume=970_000),
        _board("toss", "Super Bowl LXV Coin Toss Winner", ("Heads", "Tails"), tier=1, volume=960_000),
        _board("mvp", "Pro Football Championship MVP?", tier=1, volume=950_000),
    )


@pytest.fixture
async def super_bowl(tied_page, entity_board, monkeypatch):
    """``await super_bowl(query, *markets, held=True, copy=True, kickoff=None)``: the
    page of a search over the Super Bowl as three venues list it, on real PostgreSQL.

    The sportsbook's board is the reviewed one while its anchor names the reviewed game
    (``kickoff``, that game unless given). ``copy``: Kalshi's own board of the question
    is listed too. ``held``: the blend of the three is in hand when the page is built,
    composed by the route's own resolver from these rows; without it the page is built
    as it is when the blend passes its bound.
    """
    from sqlalchemy import select

    from app.models.models import FuturesMarket, FuturesOutcome, Sport, Team
    from app.routes import events as events_route
    from app.routes import futures as futures_route
    from app.routes import search as route
    from app.utils.futures_verified_title import (
        NFL_TITLE,
        SUPER_BOWL_2027_ALIAS_ID,
        SUPER_BOWL_2027_BOARD_ID,
        Composition,
    )

    _engine, maker, _ids = entity_board
    game = NFL_TITLE.games[0]

    def _priced_option(market_id, key, name, chance):
        return FuturesOutcome(
            market_id=market_id,
            external_id=key,
            name=name,
            rank=1,
            current_probability=chance,
            current_yes_bid=chance - 0.01,
            current_yes_ask=chance + 0.01,
            last_updated=datetime.now(timezone.utc),
        )

    async def _seed_the_venues(session, copy, kickoff) -> None:
        nfl = await session.scalar(select(Sport).where(Sport.key == NFL_TITLE.team_sport_key))
        for name, code, _chance in _CLUBS:
            session.add(Team(sport_id=nfl.id, name=name, abbreviation=code))
        key = NFL_TITLE.odds_api_sport_key
        boards = [
            FuturesMarket(
                id=SUPER_BOWL_2027_BOARD_ID,
                source="odds_api",
                external_id=key,
                name=_REVIEWED,
                market_tier=5,
                market_metadata={
                    "odds_api_current_event": {
                        "scope": "current_quotes_only",
                        "sport_key": key,
                        "event_id": "an-event",
                        "commence_time": (kickoff or game.game_at).isoformat(),
                        "polled_at": datetime.now(timezone.utc).isoformat(),
                    }
                },
            ),
            FuturesMarket(
                id=SUPER_BOWL_2027_ALIAS_ID,
                source="polymarket",
                external_id="PM-EVENT",
                name=f"Pro Football: {game.edition} Champion",
                market_tier=5,
                volume=2,
                resolution_date=game.game_at + timedelta(days=45),
                market_metadata={
                    "polymarket_event_id": "PM-EVENT",
                    "polymarket_event_slug": NFL_TITLE.polymarket_slug_stem(game.edition),
                },
            ),
        ]
        ticker = NFL_TITLE.kalshi_event_ticker(game.edition)
        if copy:
            boards.append(
                FuturesMarket(
                    source="kalshi",
                    external_id=ticker,
                    name=f"{game.edition} Pro Football Champion",
                    market_tier=5,
                    volume=1,
                    resolution_date=game.game_at,
                )
            )
        for board in boards:
            board.status, board.market_type, board.mutually_exclusive = "open", "field", True
            board.sport_id = nfl.id
            session.add(board)
            await session.flush()
            for place, (name, code, chance) in enumerate(_CLUBS):
                # Each venue words a club its own way, and prices it a little apart.
                if board.source == "kalshi":
                    option = _priced_option(board.id, f"{ticker}-{code}", name.split()[0], chance + 0.02)
                elif board.source == "polymarket":
                    option = _priced_option(board.id, f"PM-{code}", name, chance - 0.02)
                else:
                    option = _priced_option(board.id, f"BOOK-{code}", name, chance)
                option.rank = place + 1
                session.add(option)
        await session.commit()

    async def _blend(_db, markets, _deadline, *, missed=None, started=None):
        """The route's own resolver over these rows, with no bound to pass."""
        out = {}
        async with maker() as session:
            for market in markets:
                if market.id in out or not events_route._is_verified_search_market(market):
                    continue
                row = (
                    await session.execute(
                        futures_route._verified_title_market_stmt().where(FuturesMarket.id == market.id)
                    )
                ).unique().scalar_one()
                verdict = await futures_route._compose_verified_title(session, row)
                if isinstance(verdict, Composition):
                    out[market.id] = verdict
        return out

    async def _not_in_time(_db, markets, _deadline, *, missed=None, started=None):
        if missed is not None:
            missed.extend(m.id for m in markets if events_route._is_verified_search_market(m))
        return {}

    async def _page(query, *markets, held=True, copy=True, kickoff=None):
        async with maker() as session:
            await _seed_the_venues(session, copy, kickoff)
        monkeypatch.setattr(route, "_search_verified_titles", _blend if held else _not_in_time)
        _before, after = await tied_page(query, *markets)
        return after

    return _page


def _ids(payload: dict) -> list[int]:
    return [row["id"] for row in payload["futures"]]


_NIGHTLY_SUPER_BOWL = ("super bowl", "who will win the super bowl", "super bowl winner")


@pytest.mark.parametrize("typed", [*_NIGHTLY_SUPER_BOWL, "Super Bowl champion", "superbowl"])
async def test_a_super_bowl_search_opens_with_the_one_board_its_prices_are_blended_on(super_bowl, typed):
    from app.utils.futures_verified_title import SUPER_BOWL_2027_BOARD_ID
    from app.utils.search_results_page import first_market

    page = await super_bowl(typed, *_narrower_boards())
    assert _titles(page)[0] == _REVIEWED and _ids(page)[0] == SUPER_BOWL_2027_BOARD_ID, _titles(page)
    assert first_market(page)["id"] == SUPER_BOWL_2027_BOARD_ID
    # one card for the question: the venues' own copies are that card
    assert _ids(page).count(SUPER_BOWL_2027_BOARD_ID) == 1
    assert not [title for title in _titles(page) if title.endswith("NFL Champion") or title == "NFL: 2027 Champion"]
    # and it states the blend of the three venues, not one venue's price
    lead = page["futures"][0]["top_outcomes"][0]
    assert lead["name"] == "Marlow Herons" and lead["probability"] not in (0.30, 0.32, 0.28)


@pytest.mark.parametrize("typed", _NIGHTLY_SUPER_BOWL)
async def test_the_nightly_check_takes_the_reviewed_board_for_the_champions(super_bowl, typed):
    """What the three searches of #16893 missed. The page is the page production served:
    it opens with the champion's board, under the title that holds no "champion"."""
    from app.tasks.flow_sentinel import GOLD_FAMILY, family_markers_noted, family_markers_unmet

    page = await super_bowl(typed, *_narrower_boards())
    asked = dict(GOLD_FAMILY)[typed]
    assert family_markers_unmet(page, asked) == [] and family_markers_noted(page, asked) == []
    as_it_was_asked = ("first:nfl champion",)
    assert family_markers_unmet(page, as_it_was_asked) == ["first:nfl champion"]
    assert family_markers_noted(page, as_it_was_asked) == [
        f"first:nfl champion: the page opens with '{_REVIEWED}'"
    ]


@pytest.mark.parametrize("typed", _NIGHTLY_SUPER_BOWL)
@pytest.mark.parametrize("held", [True, False])
async def test_with_no_venues_copy_in_reach_the_reviewed_board_still_leads_the_narrower_ones(
    super_bowl, typed, held
):
    """A most-valuable-player market and the conference boards have one word beyond the
    event, as the reviewed board has by its words, and each is ahead of it by tier and by
    volume. A market that is not the champion's opened the page."""
    page = await super_bowl(typed, *_narrower_boards(), held=held, copy=False)
    assert _titles(page)[0] == _REVIEWED, _titles(page)
    assert "Super Bowl LXV MVP Winner" in _titles(page)[1:]


@pytest.mark.parametrize("typed", _NIGHTLY_SUPER_BOWL)
async def test_before_the_blend_is_held_the_reviewed_board_is_first_and_the_venues_copy_after_it(
    super_bowl, typed
):
    """Two cards for one question until the blend is in hand, which is as it was. The
    reviewed board is the first of the two now; the venue's copy was."""
    from app.tasks.flow_sentinel import GOLD_FAMILY, family_markers_unmet

    page = await super_bowl(typed, *_narrower_boards(), held=False)
    assert _titles(page)[:2] == [_REVIEWED, "2027 NFL Champion"], _titles(page)
    assert "verified_title" in (page.get("degraded") or [])
    assert family_markers_unmet(page, dict(GOLD_FAMILY)[typed]) == []


@pytest.mark.parametrize("typed", _NIGHTLY_SUPER_BOWL)
async def test_the_dropdown_lists_the_reviewed_board_first(super_bowl, typeahead, typed):
    from app.tasks.flow_sentinel import dropdown_row_matches

    await super_bowl(typed, *_narrower_boards())
    rows = [row for row in (await typeahead(typed))["suggestions"] if row["type"] == "futures"]
    assert rows and rows[0]["text"] == _REVIEWED, [row["text"] for row in rows]
    assert dropdown_row_matches(rows[0], "says:super bowl")
    assert "Super Bowl LXV MVP Winner" not in [row["text"] for row in rows[:1]]


async def test_a_sportsbook_board_dated_to_another_seasons_game_is_counted_by_its_words(super_bowl):
    """Once the sportsbook rolls its board to the next game it is no longer the reviewed
    one. The venue's own board of this season has no word beyond the event and leads."""
    from app.tasks.flow_sentinel import GOLD_FAMILY, family_markers_unmet
    from app.utils.futures_verified_title import NFL_TITLE

    next_seasons = NFL_TITLE.games[0].game_at + timedelta(days=364)
    page = await super_bowl("super bowl", *_narrower_boards(), kickoff=next_seasons)
    assert _titles(page)[0] == "2027 NFL Champion", _titles(page)
    assert family_markers_unmet(page, dict(GOLD_FAMILY)["super bowl"]) == []


@pytest.mark.parametrize("typed", _NIGHTLY_SUPER_BOWL)
@pytest.mark.parametrize("copy", [True, False])
async def test_the_dropdown_counts_a_rolled_board_by_its_words_as_the_page_does(
    super_bowl, typeahead, typed, copy
):
    """The same board must not lose its standing on the page and keep it in the
    dropdown. Rolled to another season's game it is one board among the narrower ones
    on both, whether or not a venue's copy of this season is in reach."""
    from app.utils.futures_verified_title import NFL_TITLE

    next_seasons = NFL_TITLE.games[0].game_at + timedelta(days=364)
    page = await super_bowl(typed, *_narrower_boards(), kickoff=next_seasons, copy=copy)
    rows = [row for row in (await typeahead(typed))["suggestions"] if row["type"] == "futures"]
    texts = [row["text"] for row in rows]
    assert texts, typed
    if copy:
        assert texts[0] == "2027 NFL Champion", texts
        assert _titles(page)[0] == "2027 NFL Champion", _titles(page)
    else:
        assert texts[0] != _REVIEWED, texts
        assert _titles(page)[0] != _REVIEWED, _titles(page)


async def test_last_seasons_settled_board_does_not_lead_the_reviewed_one(super_bowl):
    old = _board("old", "2029 Pro Football Champion", tier=1, volume=999_999, settled=True)
    page = await super_bowl("super bowl winner", old, *_narrower_boards())
    assert _titles(page)[0] == _REVIEWED, _titles(page)
    assert "2029 NFL Champion" not in _titles(page)[:1]


async def test_the_game_itself_leads_beside_the_reviewed_board(super_bowl):
    game = "Super Bowl LXV Winner"
    page = await super_bowl(
        "super bowl", _board("game", game, ("Marlow", "Lakeside"), tier=5, volume=2), *_narrower_boards()
    )
    assert sorted(_titles(page)[:2]) == sorted([_REVIEWED, game]), _titles(page)


@pytest.mark.parametrize("typed", ["super bowl ad", "super bowl attend"])
async def test_a_search_for_more_than_the_name_does_not_open_with_the_reviewed_board(super_bowl, typed):
    page = await super_bowl(typed, *_narrower_boards())
    assert _titles(page) and _titles(page)[0] != _REVIEWED, _titles(page)
    assert "Super Bowl" in _titles(page)[0]
