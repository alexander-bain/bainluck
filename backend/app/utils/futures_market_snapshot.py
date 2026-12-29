"""Frozen, session-free snapshots of the Discover futures candidate rows.

LAT-P174, #2143 residual. This is the piece `principal_independent_cache.py`
explicitly left on the table:

    "A hydrated ORM row therefore CANNOT enter this cache. ... and it is why
     `futures.market_load` (567-617ms of hydrated rows) is left on the table by
     this change."

## Why this is the residual worth taking

Measured on production 2026-08-31, one returning reader (`x-session-id` with 117
recorded impressions), `/api/feed?limit=20&event_pct=0.15`, server-side stage
header, not wall clock:

    x-feed-cache: miss   x-feed-elapsed-ms: 1533.04
    futures=1043.96  futures.market_load=588.48  futures.scoring_loop=433.64
    events=219.28  personalization=113.08  golf=88.19  ranking=41.78

`market_load` is **38% of the whole request** and it is principal-INDEPENDENT by
construction: its only input is the ordered candidate-ID list, which
`candidate_base.py` already shares across principals because the pools depend
only on `(now, sport_filter, static_tag_filter)`. Two principals a second apart
issue the identical three-round-trip SELECT and get the identical rows.

The reason it was not shared was never the data — it was the CARRIER. Which is
what this module changes: the shared artifact is a plain-data table of the
loaded COLUMN VALUES, and the hydrated objects are rebuilt per request as inert
snapshots that hold no session, no identity map and no lazy loaders.

## The load surface is closed, and that is what makes the snapshot faithful

`_score_futures` does not read arbitrary attributes — it reads exactly what the
query loads, because anything else already crashes today. The `load_only` list
is not an optimisation there, it is a contract, and it carries two comments
saying so (#1698 on `market_type`, L2-172 on `calibration_probability`): an
omitted column lazy-loads under async and raises `MissingGreenlet` inside the
per-item serializer, emptying the whole futures pool (gotcha #42).

So the column tuples below ARE the load surface, and `market_load_options()`
builds the query's `load_only` FROM them. A column added to one and not the
other is not possible; there is one list.

## Reading the ORM instance

Every read goes through `instance.__dict__.get(name)`, never `getattr`. On a
`load_only` query an unloaded attribute is *deferred*, and `getattr` on a
deferred attribute in an async context does not return a default — it attempts
a lazy load and raises. `__dict__.get` returns what was loaded and `None`
otherwise, which is the same idiom `feed.py` already uses at its own
`market.__dict__.get("curation_score_adj", 0)` call sites.

The snapshots expose a real instance `__dict__` for the same reason: `feed.py`
reads `market.__dict__.get("story_key")` for a column that is deliberately NOT
loaded, and must keep getting `None` rather than an `AttributeError`.

## What is NOT claimed here

These snapshots are inert data, not ORM rows. They cannot be added to a session,
refreshed, or lazily navigated, and nothing in the futures scoring path does any
of those (verified call-site by call-site: every consumer reads attributes).
`test_futures_market_snapshot_lat_p174.py` pins the surface so a future consumer
that needs a live row fails a test instead of a request.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable, Sequence

#: Columns loaded for `FuturesMarket` on the Discover futures candidate query.
#:
#: ORDER IS THE WIRE FORMAT — of the FIRST part of the market row. The row is
#: `MARKET_ROW_COLUMNS`: these loaded columns, then `DERIVED_MARKET_COLUMNS`.
#: This tuple alone is what `market_load_options()` projects, so it alone is the
#: load surface; nothing derived may be added here.
#:
#: A row is a positional list, not a dict, because the
#: repeated key names of a 700-row dict payload are pure overhead on a shared
#: artifact that is size-capped (`MAX_ENVELOPE_BYTES`). Reordering or removing
#: requires a `SNAPSHOT_SCHEMA_VERSION` bump, which is part of the cache key and
#: therefore self-invalidating.
#:
#: Appending is safe but NOT wire-compatible, and CERT-615 [P2] is why that
#: distinction is now stated: row arity is validated exactly, so an in-flight
#: entry written by the previous width is REJECTED and rebuilt rather than
#: zip-truncated into a pool whose new column is invisibly absent on every row.
#: Rebuilding one artifact once is the cheap outcome; the truncation was not.
MARKET_COLUMNS: tuple[str, ...] = (
    "id",
    "name",
    "source",
    "external_id",
    "sport_id",
    "category",
    "llm_sport_category",
    "market_tier",
    # #1698: the serializer reads `market_type`, so it MUST be loaded. Omitted,
    # the attribute access lazy-loads, and a lazy load under async raises
    # MissingGreenlet INSIDE the per-item serializer — which empties the WHOLE
    # futures pool rather than dropping one card (gotcha #42).
    "market_type",
    "canonical_market_key",
    "group_id",
    "group_type",
    "image_url",
    # LAT-P195 (#2614): the hero `srcset` needs the raster's TRUE width, not the
    # one the URL implies. Same rule as `market_type` above — unprojected, these
    # lazy-load inside the per-item serializer and empty the whole futures pool
    # (gotcha #42). They are also why a snapshot that omitted them would not be
    # faithful: the cached path would serve `None` dimensions where the direct
    # path serves real ones, which is a DIFFERENT feed, not a cheaper one.
    "image_width",
    "image_height",
    "hook_description",
    "hook_generated_at",
    "hook_leader_at_generation",
    "market_metadata",
    "curation_score_adj",
    "volume_24h",
    "updated_at",
    "commence_time",
    "resolution_date",
    "status",
    "created_at",
    "llm_league",
    "llm_gender",
    "llm_level",
    # #7808: the venue's own "exactly one of these can win" flag. Same rule as
    # `market_type` above, and the sharper half of it — unloaded, the attribute
    # does not merely read `None` on the cached path, it does not EXIST on the
    # snapshot at all, and `classify_fabricated_book`'s caller raises
    # AttributeError inside the per-item scorer, which drops the whole card
    # (gotcha #42). Loaded but absent from the wire it would be worse than
    # either: the direct path would re-lead an incoherent field and the cached
    # path would not, so a reader's card would change its named favourite as the
    # cache turned over — a DIFFERENT feed, not a cheaper one.
    "mutually_exclusive",
)

#: Columns loaded for each `FuturesOutcome`.
OUTCOME_COLUMNS: tuple[str, ...] = (
    "id",
    "name",
    "team_id",
    "current_probability",
    "probability_change_24h",
    "rank",
    "rank_change_24h",
    "opening_probability",
    # L2-172: needed for the has_closing_line calibration signal; deferred here
    # would lazy-load per outcome and crash this async route.
    "calibration_probability",
    # UX-P011 (#1574): the fabricated-midpoint gate reads the book. Same rule as
    # the line above — omitting these lazy-loads per outcome and crashes the
    # async route.
    "current_yes_bid",
    "current_yes_ask",
    # Q480 / CERT-622: `drop_duplicate_legs(..., lambda o: o.external_id)` runs
    # on these rows at BOTH scorers — and on the shared path it runs on the
    # SNAPSHOTS. This is the column whose absence emptied the futures pool once
    # already; omitted here it would not lazy-load, it would simply not exist on
    # the rebuilt outcome and raise `AttributeError` instead. Same pool, same
    # emptiness, one layer down.
    "external_id",
)

# D1 clause a (#4066) wanted `opening_captured_at` HERE, on the outcome row —
# the day an opening price was taken, which is what turns "moved 37.5 points
# from opening" into a fact about a calendar. IT IS STILL REFUSED IN THIS
# TUPLE, on the same measurement as `last_updated` below and for the same
# reason: one timestamp per outcome, over 6,904 outcomes, grew the fixture's
# envelope from 2,928,973 B to 3,289,739 B (+12%) and the validator node count
# from 115,133 to 122,028. Every hard cap still passed with headroom; what
# failed is the pair of calibration tests that hold the fixture to the MEASURED
# production artifact, and re-deriving those constants from a fixture I had
# just changed would turn the file into a fixture testing itself — which is
# precisely the decoration LAT-P221 was written to end.
#
# Borrowing the market's own `created_at` as the date was measured as the cheap
# alternative and REFUSED on the data, not on taste: across the 93,481 top-5
# outcomes of open markets that carry an opening (production 2026-09-08),
# `opening_captured_at` sits within a day of `created_at` for only 80,483 of
# them (86%), a mean 4.41 days apart and a maximum of 214.9 days. Publishing
# `created_at` as "the opening date" would date one card in seven wrongly, some
# by months.
#
# 🟢 #4758 — THE BASELINE IS NOW BUILT, AND IT IS NEITHER OF THOSE TWO THINGS.
# The column is LOADED (`OUTCOME_LOAD_ONLY_EXTRA`) and folded at build time into
# ONE derived market value, `opening_baseline_at`, published only when every
# outcome of the market that carries a stamp carries the SAME one. That is what
# makes it exact rather than cheap: the fold cannot date an outcome by another
# outcome's stamp, because a market whose outcomes disagree publishes nothing
# and stays exactly as silent as it is today.
#
# MEASURED on production 2026-09-11, open markets with a future
# `resolution_date` that carry any stamp (30,944 markets): 26,310 (85.0%) have
# exactly one distinct `opening_captured_at` and are dated by this fold; 4,634
# disagree (mean spread 4.0 days, max 217.9) and are not. On the two-outcome
# markets — the yes/no shape whose copy is composed by
# `compose_binary_card_copy` — it is 13,886 of 14,196 (97.8%).
#
# The wire cost is one datetime per MARKET, not per outcome: +700 nodes on the
# LAT-P221 fixture (115,133 -> 115,833) against a 200,000 cap, and an envelope
# delta inside that file's +/-10% band. The +12% refusal above is what this is
# the alternative TO, and it is why the outcome tuple did not grow.

# ux/1070 item 5 wanted a price AGE, and `last_updated` is deliberately NOT in
# the outcome tuple above. It was added there once, and two guards in a row
# priced that decision: `test_feed_outcome_projection_cert622` demanded the
# projection grow (correct — an unprojected read is a MissingGreenlet inside the
# serializer), and then `test_feed_market_load_fits_the_shared_wire_lat_p221`
# measured the result at 3,361,009 B against a 2,928,973 B budget — a 15% growth
# in a shared Redis artifact, for one timestamp repeated across up to 193
# outcomes per market. That refusal stands.
#
# 🔴 WHAT DID **NOT** WORK, AND WHY IT IS WRITTEN HERE (CERT-949):
# the next attempt read `FuturesMarket.updated_at` instead — already loaded, one
# value per market, and measured on production 2026-09-04 within 0.4h of
# `max(outcome.last_updated)` on every row of the in-window population. The
# measurement was real and the inference from it was still wrong.
# `FuturesMarket.updated_at` is `onupdate=func.now()`: it means ANY write, and
# `app/tasks/enrich_markets.py` runs a SIX-HOURLY update of `hook_description` /
# `hook_generated_at` / `hook_leader_at_generation` / `market_metadata` that
# touches no price. So a market whose prices last moved in May reads as hours
# fresh — and it re-stamps exactly the stale markets the bound exists to
# exclude, because a stale market is the one whose hook keeps being regenerated.
# The defence offered at the time ("the threshold sits in a measured 6h–92h gap")
# does not survive the writer's own cadence being INSIDE that gap.
#
# So the signal is derived, not borrowed: `price_polled_at` below.

#: Outcome columns LOADED but never carried on the wire.
#:
#: The load surface is a superset of the wire format for exactly one reason, and
#: this is the whole of it: `price_polled_at` is folded out of these values at
#: BUILD time (`to_plain`), while the hydrated rows are still in hand, and the
#: per-outcome value itself never needs to reach a reader.
#:
#: The rule the wire format actually enforces is unchanged — anything the
#: SERIALIZER reads must be loaded AND carried, or the cached path serves `None`
#: where the direct path serves a value. Nothing downstream reads
#: `outcome.last_updated`; `test_my_stuff_price_freshness_cert949.py` pins that,
#: because reading it off a rebuilt snapshot is an `AttributeError` in the
#: per-item serializer, i.e. the whole futures pool (gotcha #42).
#:
#: MEASURED, and the measurement is why it is done this way (production
#: 2026-09-05, EXPLAIN ANALYZE, the ~700-id candidate set): a separate
#: `SELECT market_id, MAX(last_updated) … GROUP BY market_id` over the same ids
#: is a second bitmap heap scan of the same 9,220 rows and costs **423 ms warm**
#: — roughly 72% of the entire 588 ms `market_load` stage, on the flagship
#: route's cold build. Adding the column to the outcome SELECT that is already
#: fetching those rows is inside that statement's own run-to-run noise
#: (base 493/741/426 ms vs wide 531/242/292 ms, interleaved).
#:
#: `opening_captured_at` joins it for #4758, under the same rule and the same
#: economics: it is read once per market at BUILD time by
#: `_opening_baseline_at`, and the per-outcome value never needs to reach a
#: reader. It rides the outcome SELECT that is already fetching these rows, so
#: it is the free half of the measurement above, not a second query.
#:
#: 🟢 #5809 AMENDS THE SECOND PARAGRAPH, NOT THE FIRST. `last_updated` itself is
#: still loaded-and-dropped; what IS carried now is one DERIVED INTEGER per
#: outcome — see `DERIVED_OUTCOME_COLUMNS` directly below, and the measurement
#: that separates the two.
#:
#: 🔴 #7632 ADDS FOUR, AND THEY ARE HERE RATHER THAN IN `OUTCOME_COLUMNS` ON
#: PURPOSE. `resolution_source`, `volume_24h`, `volume_24h_at` and `is_winner`
#: are what the detail page's five withheld-price arms read. The card used to
#: read none of them and so printed prices the page refuses — WTA Seoul offered
#: three co-favourites at 49% on a board the page prices 1 of 16 legs of. The
#: arms now run at BUILD time (`withheld_price_outcome_ids_for_markets`) and
#: only their VERDICT reaches the wire, as one id list per market in
#: `DERIVED_MARKET_COLUMNS`. So these four are loaded-and-dropped exactly like
#: `last_updated`: four columns in, one list out, and no per-leg growth in a
#: size-capped shared artifact.
#:
#: ⚠️ Every arm reads them through `getattr(..., None)`, which on a
#: `load_only`-restricted row does not raise — it silently refuses nothing. That
#: is the failure mode this tuple exists to prevent, and it is why dropping one
#: of these four is a card/page divergence rather than a crash.
OUTCOME_LOAD_ONLY_EXTRA: tuple[str, ...] = (
    "last_updated",
    "opening_captured_at",
    "resolution_source",
    "volume_24h",
    "volume_24h_at",
    "is_winner",
    # Ruling 188 (#11937): when the price last actually MOVED, folded into the
    # derived `price_changed_at` market column below so the feed can refuse a
    # market nobody is trading.
    "price_changed_at",
)

#: Outcome-level values COMPUTED for the artifact, not loaded (#5809).
#:
#: ═══ WHY THE +15% REFUSAL ABOVE DOES NOT COVER THIS ═══
#:
#: The refusal on record is against carrying `last_updated` — a `datetime`, and
#: a datetime is a TAGGED value on this wire: `{"__pic__":"dt","v":"…"}` is ~31
#: bytes of codec around one instant, repeated across up to 193 legs per market.
#: Measured on the LAT-P221 production-shape fixture, that is
#: 3,026,119 B -> 3,358,462 B, i.e. 1.15x the measured artifact and straight
#: through that file's +/-10% band.
#:
#: `price_observed_epoch` is the same fact as an UNTAGGED int of whole UTC
#: seconds. Measured on the same fixture, same seed, in the same run:
#: 3,026,119 B -> 3,065,886 B (+39,767 B, +1.3%), and 116,527 -> 123,446
#: validator nodes against a 200,000 cap (58% -> 62%, alarm at 133,333). So the
#: refusal stands exactly where it was measured and this column is not an
#: erosion of it; it is the cheap encoding that was never priced.
#:
#: ═══ WHY IT HAS TO BE PER OUTCOME AND CANNOT BE ANOTHER FOLD ═══
#:
#: #5809 shipped `top_price_observed_at` first: MIN over the top three legs BY
#: PROBABILITY, folded per market at build time. That closed most of the defect
#: and left a residue it could not reach, and the residue is the reason this
#: column exists. `feed.py` does not print the top three by probability — it
#: prints the top three of a FILTERED list (`drop_duplicate_legs`, the expired-
#: rung and fabricated-book gates, `display_rank_order`,
#: `drop_incoherent_ladder_outcomes`, `_strip_mixed_binary_meta`,
#: `drop_dominant_field_outcomes`), and the two serializers do not even apply
#: the same chain as each other. Half of those filters are feed-internal and one
#: of them reads the REQUEST's clock, so no build-time fold over any fixed rule
#: can name the set a given card will print.
#:
#: The only carrier that can is one that lets the fold happen where the
#: selection is already in hand — at the serializer, over `card_outcomes[:3]`
#: themselves. That is `displayed_price_stamp`, and this column is what makes it
#: answerable on a rehydrated snapshot, whose outcomes have no `last_updated`.
#: The market-level fold is therefore GONE rather than kept beside it: two folds
#: answering "how old are the prices on this card" from two different sets is
#: the drift this module keeps a changelog about.
DERIVED_OUTCOME_COLUMNS: tuple[str, ...] = ("price_observed_epoch",)

#: The full positional outcome row on the wire: loaded columns, then derived.
#:
#: Same construction and the same reason as `MARKET_ROW_COLUMNS` below — build,
#: validate and rebuild all read this one name, so the appended block cannot
#: drift out of position, while `market_load_options()` keeps projecting
#: `OUTCOME_COLUMNS` alone, which is still exactly the load surface.
OUTCOME_ROW_COLUMNS: tuple[str, ...] = OUTCOME_COLUMNS + DERIVED_OUTCOME_COLUMNS

#: Market-level values that are COMPUTED for the artifact, not loaded from the
#: `futures_markets` row.
#:
#: `price_polled_at` is `MAX(FuturesOutcome.last_updated)` for the market — the
#: newest price-poll stamp across its outcomes, which is the question "are these
#: numbers current?" asked of the rows that actually hold the numbers. It is
#: derived because neither carrier alone can answer it: the market row's own
#: timestamps mean "any write" (see the note above), and the per-outcome column
#: costs 15% of a size-capped shared artifact to say one thing per market.
#:
#: These ride in the SAME positional row as `MARKET_COLUMNS`, appended after it —
#: see `MARKET_ROW_COLUMNS`. They are NOT in `MARKET_COLUMNS` for a mechanical
#: reason as well as a conceptual one: `market_load_options()` does
#: `getattr(FuturesMarket, c)` over that tuple, and there is no such attribute.
#:
#: The honest bound on what this measures: `last_updated` is written by the price
#: writers (`futures_price_refresh`, `kalshi`, `kalshi_ws`, `polymarket_ws`,
#: `tournament_price_refresh`) and also by the settlement writers in
#: `backfill_winners`. A settlement write therefore reads as a poll — which is a
#: far narrower overlap than "any write", and it lands on markets that have just
#: RESOLVED, i.e. the ones a `resolution_date`-in-the-future window already
#: excludes.
#: `opening_baseline_at` (#4758) is the market's single opening-capture instant
#: — the day "up 83 points since ___" is measured FROM — or `None` when its
#: outcomes do not agree on one. See the long note above `OUTCOME_COLUMNS` for
#: why it is folded to one value per market instead of carried per outcome, and
#: for the production coverage the fold buys.
#: `top_price_observed_at` (#5809) lived here for one deploy and is GONE. It
#: folded MIN over the top three legs by PROBABILITY, which is a close proxy for
#: "the legs the card prints" and not an identity — the card prints the top three
#: of a filtered list. `DERIVED_OUTCOME_COLUMNS` carries the per-leg observation
#: instead, so the fold happens at the serializer over the actual selection; see
#: `displayed_price_stamp`. Keeping the market fold beside it would leave two
#: answers to one reader-visible question, differing exactly on the cards the
#: filters touch.
#: `withheld_outcome_ids` (#7632) is the detail page's five-arm withheld set,
#: computed once at build time over the whole candidate pool and carried so both
#: card serializers can drop exactly what the page drops. A LIST OF IDS, not a
#: per-outcome flag, because a board withholds nothing far more often than it
#: withholds something and an absent-by-default list costs one empty sequence
#: rather than a column on every leg.
#:
#: 🔴 `None` AND `[]` ARE DIFFERENT FACTS AND THE CONSUMER TREATS THEM SO.
#: `None` means NOT COMPUTED — an ORM row that never went through the builder —
#: and must drop nothing, which is the pre-#7632 behaviour and the fail-open
#: direction. `[]` means COMPUTED, REFUSED NOTHING. Collapsing them would make a
#: carrier that never ran the arms indistinguishable from a healthy board, which
#: is how a shared artifact quietly becomes "a DIFFERENT feed, not a cheaper
#: one". `_drop_withheld_price_legs` keys on exactly this distinction and
#: `test_card_and_page_share_the_withheld_set_7632` gives each case a control.
DERIVED_MARKET_COLUMNS: tuple[str, ...] = (
    "price_polled_at",
    "opening_baseline_at",
    "withheld_outcome_ids",
    # Ruling 188 (#11937): `MAX(outcome.price_changed_at)`, i.e. when any leg's
    # stored price last moved. `None` = no leg has a stamp, "we do not know",
    # which the not-trading rule reads as trading (it never refuses on unknown).
    "price_changed_at",
)

#: The full positional market row on the wire: loaded columns, then derived ones.
#: Building/validating/rebuilding all go through this, so the appended block can
#: never drift out of position — and `market_load_options()` keeps using
#: `MARKET_COLUMNS` alone, which is still exactly the load surface.
MARKET_ROW_COLUMNS: tuple[str, ...] = MARKET_COLUMNS + DERIVED_MARKET_COLUMNS

#: Columns loaded for the related `Sport`.
SPORT_COLUMNS: tuple[str, ...] = ("key", "name")

#: Bumped whenever the tuples above change shape. It travels in the shared cache
#: key, so a deploy that changes the wire format cannot read a predecessor's
#: entries — they simply expire under their own TTL.
#:
#: CERT-615 [P2]: the version is necessary but NOT sufficient. A same-version
#: payload whose rows are the wrong shape used to be accepted by
#: `is_snapshot_payload` and then silently dropped row-by-row by `from_plain`,
#: so a corrupt entry read as "there are no candidate markets" rather than
#: "rebuild this" — an empty result reported as a fact (gotcha #53). Arity is
#: now validated per row, and a single bad row rejects the whole envelope.
#:
#: v2 — the rebase onto master, and the direction the two checks divide. The
#: columns grew: `image_width` / `image_height` were INSERTED after `image_url`
#: to keep the tuple in load-surface order, and `external_id` appended to the
#: outcome row. Arity alone would in fact catch THESE entries (27 values against
#: 29), but arity is not what makes the bump unnecessary — a future edit that
#: swaps or renames two same-width columns keeps the arity and changes the
#: MEANING of every position, and only the version stops that entry being read.
#: So: the version guards the shape a row CLAIMS, per-row arity guards the shape
#: it HAS, and neither is the other's backstop.
#:
#: v3 — `DERIVED_MARKET_COLUMNS` appended to the market row (`price_polled_at`,
#: CERT-949). The bump is not optional politeness: an in-flight v2 entry has a
#: market row one value SHORT, and the reader must not decide that every market
#: has an unknown price age for the life of that entry. Under v3 those entries
#: are simply never read and expire under their own TTL.
#:
#: v4 — `opening_baseline_at` appended to the same derived block (#4758), for
#: exactly the reason v3 was bumped: an in-flight v3 entry is one value short,
#: and reading it would tell the copy layer that no market on the cached path
#: has a dated opening while the build path knows the date — a DIFFERENT feed,
#: which is the failure this module exists to make impossible. Arity would in
#: fact reject those rows too (30 values against 31); the version is what makes
#: the rejection intentional rather than incidental.
#:
#: v5 — `top_price_observed_at` appended to the derived block (#5809), for the
#: third time and the same reason: an in-flight v4 entry is one value short, and
#: the failure it would cause is the SPECIFIC one this column ships to end. The
#: cached path would report "we cannot date this card" for every market it holds
#: while the build path knows the date, so a reader's age mark would blink in and
#: out with the cache rather than track the price — worse than either behaviour
#: on its own. Under v5 those entries are never read and expire under their TTL.
#:
#: v6 — the completion of #5809, and the FIRST bump that moves the OUTCOME row:
#: `price_observed_epoch` appended to it, `top_price_observed_at` removed from
#: the market row. Arity alone would catch a v5 entry on either half (a market
#: row one value LONG, an outcome row one value SHORT), but the two changes in
#: one commit are exactly the case the note above says arity is not the backstop
#: for: a same-width swap is invisible to it, and this commit is one column out
#: and one column in. Under v6 a v5 entry is never read and expires under its
#: TTL, which is the whole cost — one 2.9 MB rebuild per worker, once.
#:
#: v7 — `mutually_exclusive` appended to `MARKET_COLUMNS` (#7808). Arity alone
#: WOULD catch an in-flight v6 entry here (a market row one value short), and the
#: bump is still the right instrument rather than the incidental one: the column
#: decides whether a field whose prices do not add up may be re-led, so a v6 row
#: read as if it were v7 would leave `mutually_exclusive` absent on the cached
#: path and the clause silently off — the card naming a different favourite
#: depending on which path served it. Under v7 those entries are never read and
#: expire under their own TTL.
#: 7 → 8 (#7632): `withheld_outcome_ids` joins `DERIVED_MARKET_COLUMNS`, so a
#: v7 payload is a row of the wrong width and must never be decoded as a v8 one.
#: The version is part of the shared-cache key, so the bump is self-cleaning —
#: v7 entries are unreachable rather than stale, and the first read after deploy
#: is a MISS that rebuilds.
# v9 carries whether every opening belongs to the one recorded field instant.
# Older cache entries cannot prove that complete normalized comparison.
# v10 (ruling 188, #11937): `price_changed_at` joins `DERIVED_MARKET_COLUMNS`,
# so a v9 row is one value short and must never be decoded as a v10 one.
# v11 carries the pricing basis in the metadata of trade-backed markets.
SNAPSHOT_SCHEMA_VERSION = 11


class _Snapshot:
    """A plain object whose attributes are its loaded columns.

    Deliberately NOT `__slots__`: `feed.py` reads `market.__dict__.get(...)` for
    columns that are intentionally unloaded and must keep getting `None`, so a
    real instance dict is part of the contract, not an accident.
    """

    def __repr__(self) -> str:  # pragma: no cover - diagnostics only
        ident = self.__dict__.get("id", self.__dict__.get("key"))
        return f"<{type(self).__name__} {ident!r}>"


class SportSnapshot(_Snapshot):
    """Inert stand-in for a `load_only`-restricted `Sport` row."""

    def __init__(self, values: Sequence[Any]) -> None:
        for name, value in zip(SPORT_COLUMNS, values):
            self.__dict__[name] = value


_SNAPSHOT_OUTCOME_SETTLEMENT_KEY = "_snapshot_outcome_settlement"
_SNAPSHOT_METADATA_WAS_NONE_KEY = "_snapshot_metadata_was_none"
_SNAPSHOT_OPENING_COMPLETE_KEY = "_snapshot_opening_field_complete"
_SNAPSHOT_SETTLEMENT_COMPLETE_KEY = "_snapshot_settlement_complete"
_SNAPSHOT_DATED_TRADE_KEY = "_snapshot_dated_trade_prices"
_MARKET_METADATA_COLUMN_INDEX = MARKET_COLUMNS.index("market_metadata")


class FuturesOutcomeSnapshot(_Snapshot):
    """Inert stand-in for a `load_only`-restricted `FuturesOutcome` row.

    `OUTCOME_ROW_COLUMNS`, not `OUTCOME_COLUMNS` (#5809): the derived
    observation is part of the row, and a rebuilt outcome that dropped it would
    tell every cached card its prices cannot be dated while the build path knows
    when they were seen — the "a DIFFERENT feed, not a cheaper one" failure this
    module exists to make impossible, one level down from the market row.
    """

    def __init__(self, values: Sequence[Any]) -> None:
        for name, value in zip(OUTCOME_ROW_COLUMNS, values):
            self.__dict__[name] = value
        self.__dict__["is_winner"] = None
        self.__dict__["resolution_source"] = None


class FuturesMarketSnapshot(_Snapshot):
    """Inert stand-in for a hydrated `FuturesMarket` + its outcomes + its sport."""

    def __init__(
        self,
        values: Sequence[Any],
        outcomes: list[FuturesOutcomeSnapshot],
        sport: SportSnapshot | None,
    ) -> None:
        # `MARKET_ROW_COLUMNS`, not `MARKET_COLUMNS`: the derived values are part
        # of the row and a snapshot that dropped them would report "price age
        # unknown" for every market on the cached path while the build path knew
        # it — a DIFFERENT feed, which is the failure this module exists to make
        # impossible.
        for name, value in zip(MARKET_ROW_COLUMNS, values):
            self.__dict__[name] = value
        raw_meta = self.__dict__.get("market_metadata")
        if isinstance(raw_meta, dict) and _SNAPSHOT_OPENING_COMPLETE_KEY in raw_meta:
            raw_meta = dict(raw_meta)
            self.__dict__["_opening_field_complete"] = raw_meta.pop(
                _SNAPSHOT_OPENING_COMPLETE_KEY
            )
            self.__dict__["market_metadata"] = raw_meta
        if isinstance(raw_meta, dict) and _SNAPSHOT_OUTCOME_SETTLEMENT_KEY in raw_meta:
            meta = dict(raw_meta)
            settlement_map = meta.pop(_SNAPSHOT_OUTCOME_SETTLEMENT_KEY, None)
            settlement_complete = bool(meta.pop(_SNAPSHOT_SETTLEMENT_COMPLETE_KEY, False))
            # Legacy v11 snapshots carry only a boolean. It proves the basis,
            # never an observation time for any individual price.
            trade_stamps = meta.pop(_SNAPSHOT_DATED_TRADE_KEY, False)
            if trade_stamps:
                self.__dict__["has_dated_trade_prices"] = True
            if isinstance(trade_stamps, dict):
                from app.utils.source_mark import observation_stamp

                for outcome in outcomes:
                    stamp = observation_stamp(trade_stamps.get(str(outcome.id)))
                    if stamp:
                        outcome.dated_trade_observed_at = datetime.fromisoformat(stamp)
            was_none = bool(meta.pop(_SNAPSHOT_METADATA_WAS_NONE_KEY, False))
            self.__dict__["market_metadata"] = None if (was_none and not meta) else meta
            if isinstance(settlement_map, dict):
                for outcome in outcomes:
                    oid = outcome.__dict__.get("id")
                    entry = settlement_map.get(str(oid)) if oid is not None else None
                    if isinstance(entry, (list, tuple)) and len(entry) == 2:
                        outcome.__dict__["is_winner"] = entry[0]
                        outcome.__dict__["resolution_source"] = entry[1]
                    if settlement_complete:
                        outcome.__dict__["_settlement_loaded"] = True
        self.__dict__["outcomes"] = outcomes
        self.__dict__["sport"] = sport


def market_load_options() -> list[Any]:
    """The `load_only` / `selectinload` options for the candidate SELECT.

    Built from the column tuples above so the query and the snapshot can never
    disagree about what is loaded. Imported lazily so this module stays cheap
    for callers that only need the column names (tests, the codec, tooling).
    """
    from sqlalchemy.orm import load_only, selectinload

    from app.models.models import FuturesMarket, FuturesOutcome, Sport

    return [
        load_only(*(getattr(FuturesMarket, c) for c in MARKET_COLUMNS)),
        selectinload(FuturesMarket.outcomes).load_only(
            *(
                getattr(FuturesOutcome, c)
                for c in OUTCOME_COLUMNS + OUTCOME_LOAD_ONLY_EXTRA
            )
        ),
        selectinload(FuturesMarket.sport).load_only(
            *(getattr(Sport, c) for c in SPORT_COLUMNS)
        ),
    ]


def _row(instance: Any, columns: tuple[str, ...]) -> list[Any]:
    """One positional row of loaded values.

    `__dict__.get`, never `getattr` — a deferred attribute would lazy-load and
    raise `MissingGreenlet` on this async path rather than return a default.
    """
    state = instance.__dict__
    return [state.get(name) for name in columns]


#: Read-only stand-in for the instance dict of a `__slots__` row, so the folds
#: below keep reading `__dict__` (never `getattr` — gotcha #42) on a carrier
#: that has no instance dict. Module-level and shared because it is never
#: written to; a fresh `{}` per outcome would allocate once per leg per fold.
_NO_INSTANCE_DICT: dict[str, Any] = {}


def _instance_dict(obj: Any) -> dict[str, Any] | None:
    """`obj.__dict__`, or `None` for a `__slots__` row that has none (#5778).

    🔴 `try`/`except AttributeError`, never the three-argument `getattr` form,
    and the distinction is not cosmetic. `test_feed_dead_market_clock_uxp251`
    asserts that call form never appears in `price_poll_stamp`, and it is right
    to assert the mechanism rather than the outcome: reaching `__dict__` that
    way is harmless in itself, but it is one edit from the same call on a
    MAPPED attribute, which lazy-loads and raises `MissingGreenlet` inside the
    per-item serializer — emptying the whole futures pool instead of dropping
    one card (gotcha #42). This form cannot become that one by accident.

    (Spelled without the open paren on purpose: the scan that pins this rule
    matches the call form as a substring, and a docstring is source too.)

    Extracted rather than inlined so `price_poll_stamp` and `_price_polled_at`
    answer the carrier question identically; the `None`-vs-`{}` distinction is
    the caller's, because only `price_poll_stamp` needs to tell "this row has
    no instance dict" from "it has one and the key is missing".
    """
    try:
        return obj.__dict__
    except AttributeError:
        return None


def _price_polled_at(outcomes: Iterable[Any]) -> Any:
    """`MAX(outcome.last_updated)` for one market, or `None` if it has no price.

    Folded here, at build time, off the hydrated rows — see
    `OUTCOME_LOAD_ONLY_EXTRA` for why this is not a second query and not a wire
    column. `__dict__.get`, never `getattr`, for this module's usual reason: a
    deferred attribute lazy-loads and raises `MissingGreenlet` on this async
    path. That also means a projection that stops loading the column degrades to
    `None` — "we do not know" — rather than to a wrong answer, and `None` is
    exclusion at every consumer.

    `_NO_INSTANCE_DICT` extends that same degradation to an outcome with no
    instance dict at all (#5778). `tennis_population.OutcomeRow` is a
    `__slots__` row carrying exactly `("name", "current_probability",
    "is_winner")` — the compact projection LAT-P146 caches — so it cannot hold
    `last_updated` no matter how it is read, and reading `o.__dict__` on it
    raised `AttributeError` through this fold. Contributing nothing is the
    correct answer for such a row and is the rule already stated above: an
    outcome with no stamp is ignored rather than treated as a disagreement.
    Note this is a genuine "we cannot date this", not a silent zero papering
    over a bug — the column is absent from the carrier BY DESIGN, and widening
    that cache row is latency's call, not this module's.
    """
    stamps = [
        stamp
        for stamp in (
            (_instance_dict(o) or _NO_INSTANCE_DICT).get("last_updated")
            for o in outcomes
        )
        if stamp is not None
    ]
    return max(stamps) if stamps else None



def latest_price_change(outcomes: Iterable[Any]) -> Any:
    """`MAX(outcome.price_changed_at)` for one market, or `None` when no leg has
    a stamp (ruling 188). Same carrier rules as `_price_polled_at`: `__dict__`
    reads only, and an outcome with no stamp contributes nothing."""
    stamps = [
        stamp
        for stamp in (
            (_instance_dict(o) or _NO_INSTANCE_DICT).get("price_changed_at")
            for o in outcomes
        )
        if stamp is not None
    ]
    return max(stamps) if stamps else None

#: How many legs a Discover futures card PRINTS. `feed.py` slices
#: `card_outcomes[:3]` at both of its futures serializers, and
#: `test_card_price_age_fold_5809` scans that module for the literal so the two
#: cannot drift apart silently — a fold over more legs than the card shows
#: over-states the age, one over fewer under-states it, and #5809 is on record
#: that both directions are equally a lie to the reader.
CARD_PRICE_AGE_LEG_COUNT = 3


def _outcome_probability(outcome: Any) -> float:
    """An outcome's display probability as a sortable float; `-1.0` if unreadable.

    `__dict__.get`, never `getattr`, for this module's usual reason (gotcha
    #42). An outcome whose probability cannot be read sorts BELOW every one that
    can, so it is the first thing pushed out of the top-N window rather than
    something that can displace a leg the reader actually sees.
    """
    value = (_instance_dict(outcome) or _NO_INSTANCE_DICT).get("current_probability")
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return -1.0


def outcome_prints_a_price(outcome: Any) -> bool:
    """Whether a card rendering this leg would put a NUMBER beside it (#6256).

    THE ONE PREDICATE BOTH SIDES OF THE CARD MUST AGREE ON. The futures
    serializers decide what to PRINT by calling this function, and
    `displayed_price_stamp` decides what may date the mark. #6256 is what
    happens when those two disagree: the Premier Lacrosse League Championship
    card printed two probabilities observed 41 minutes earlier, a third row
    rendering `—`, and the mark `2d ago` — because the fold read the blank row's
    stamp. `Which party will win the House in 2026?` read `125d ago` over two
    prices from the same 41 minutes. So both sides call THIS, and a future edit
    to what counts as printable moves them together or not at all.

    🔴 `0.0` PRINTS, AND `None` DOES NOT (#6195, landed here). This test read
    `not value` for as long as the serializers did, so a leg stored `0.000000`
    rendered `—` and — through this same predicate — forfeited its vote on the
    age mark. Both halves moved in ONE change, which is the whole reason this is
    one function: search's `_build_search_top_outcomes` and the two feed card
    serializers now key on `is not None`, so such a leg prints `0%` AND may date
    the mark.

    The distinction that survives is the one that was always meant: ABSENT IS
    NOT ZERO (ruling 051). A leg we hold no price for renders `—`; a leg the
    field has priced at nothing renders `0%`, which is an answer rather than a
    silence. PLL's six eliminated legs are `0.000000`, not `NULL`, and that is
    the difference the reader is owed.

    Specimen, measured on production 2026-09-21: `/api/events/search?q=Super
    Bowl` served `probability: null` for four rungs of *Sports Emmy Award for
    Outstanding Live Sports Special: Championship Event?* (13886744) whose
    stored value is `0.000000`, while `/api/futures/13886744` served `0.0` for
    those same four — two surfaces disagreeing about one number, with the
    near-empty board on the surface a reader meets first.

    #4679 IS THE OTHER HALF OF THIS AND LANDED FIRST. It swept the ten
    `float(o.current_probability) if o.current_probability else None` reads in
    `routes/feed.py` to `is not None`, so a 0% rung became COUNTED — by
    `incoherent_ladder_verdict`'s `priced_rungs` and by the suppression filters
    — and deliberately left the PRINT sites, which call this function, to this
    change. What the card counts and what the card prints were answered in two
    places on purpose for exactly that interval; they are one answer again.

    `__dict__.get`, never `getattr`, for this module's usual reason (gotcha
    #42). The `__slots__` carrier with no instance dict answers `False`, the
    same honest degradation it already gets from `_outcome_observed_epoch`.
    """
    value = (_instance_dict(outcome) or _NO_INSTANCE_DICT).get("current_probability")
    if value is None:
        return False
    try:
        float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    return True


def _top_price_observed_at(
    outcomes: Iterable[Any], leg_count: int = CARD_PRICE_AGE_LEG_COUNT
) -> Any:
    """`MIN(last_updated)` over the legs the CARD SHOWS, or `None` (#5809).

    `leg_count` DEFAULTS to the futures card's three and is passed explicitly
    only by the concept path, which shows one leg or two — see
    `concept_card_leg_count`. It is a parameter rather than two copies of this
    fold because the rule ("the oldest of what is displayed") is identical and
    only the window differs; what must never be shared is the *choice* of
    window, which is why no caller may pass a number it computed itself.

    ═══ WHY THIS EXISTS BESIDE `_price_polled_at` AND DOES NOT REPLACE IT ═══

    `price_polled_at` is `MAX` over ALL of a market's outcomes and answers "when
    did we last read this book" — which is the right question for a freshness
    bound over the whole market, and is what `my-stuff` and the dead-market clock
    consume. It is the WRONG question for the age mark under a card, and the
    difference is reader-visible: a card prints three probabilities, so an
    outcome nobody can see must not vouch for the ones they can.

    MEASURED on production `/api/feed?limit=40`, 2026-09-13 ~03:00Z, over the 38
    cards carrying the key: **1 card** served a stamp newer than EVERY price it
    displayed, and 3 served one more than an hour newer than the oldest price
    displayed. The specimen is market `108445`, "2028 Democratic presidential
    nominee" — 48 outcomes, 3 shown. Ossoff 17% / AOC 16% / Newsom 14% were all
    last observed `2026-09-12 03:51:10Z`, twenty-three hours old, and the served
    `price_observed_at` was byte-identical to the `last_updated` of Chris Van
    Hollen at 1%, who is not on the card. `PriceAgeMark` only draws above 30
    minutes, so the card computed ~0 and drew NOTHING: the disclosure went silent
    on exactly the card it exists for. Reach: 890 of 26,971 open markets (3.3%)
    carry a leader more than an hour behind their own market max, 503 by a day.

    ═══ WHY `MIN`, WHEN THE FUNCTION ABOVE TAKES `MAX` ═══

    The two are the same rule applied to different sets, not a disagreement —
    `heroFreshness`'s "max WITHIN a number, min ACROSS facts". Three displayed
    probabilities are three FACTS, each with its own observation time, and one
    mark speaks for all of them; the oldest is the only claim all three support.

    The `MAX` docstring defends itself with a real measurement — one market's
    fifth leg at 123 DAYS while its leader was 50 minutes old — and that concern
    survives here intact, but it is answered by the TOP-N FILTER rather than by
    `MAX`: a dead fifth leg is not in the top three, so it cannot date the card.
    What does not survive is that docstring's premise, that "a futures card's
    legs are one market's prices, written by one poll of one venue, so their
    stamps answer one question". Market `108445` has one leg written today and 47
    written yesterday. `last_updated` is a per-outcome TOUCH stamp (the model is
    explicit that it stays unconditional so stable prices do not drop out of the
    playoff grid, and `price_changed_at` carries change), and a poll only touches
    the outcomes it writes.

    ═══ THE RESIDUE, STATED RATHER THAN PAPERED OVER ═══

    Top-N-by-probability is a close PROXY for "displayed", not an identity.
    `feed.py` applies `_strip_mixed_binary_meta` and `drop_dominant_field_outcomes`
    before its slice, so on a card whose filters drop a high-probability leg the
    two sets diverge by one row and the fold can read a leg the card does not
    print. That cannot be closed on this carrier: the filters are feed-internal
    and the per-outcome column is deliberately off the wire (see
    `OUTCOME_LOAD_ONLY_EXTRA` — it was measured at +15% of a 2.9 MB size-capped
    shared artifact). Narrowing 48 legs to 3 is the whole of the available win;
    the last row of it is not reachable from here.

    An outcome with no stamp is IGNORED rather than treated as undatable, which
    is this module's rule everywhere (see `_opening_baseline_at`) and is also not
    a regression: `MAX` ignored it too. `None` when no displayed leg has a stamp
    — "we do not know", which every consumer reads as not-fresh (gotcha #53).

    ═══ THE RESIDUE IS CLOSED FOR THE FUTURES CARD, NOT BY THIS FUNCTION ═══

    The paragraph above used to end "the last row of it is not reachable from
    here", and it is still true OF HERE. What changed is that the futures
    serializers no longer come here at all: they hold the filtered selection
    already and call `displayed_price_stamp` on it directly, over a per-leg
    carrier (`DERIVED_OUTCOME_COLUMNS`) that did not exist when this was
    written. This function survives for the CONCEPT path, where the caller hands
    over a full adapter-filtered competitor list and the top-N window is still
    the thing that has to be applied — see `concept_price_observed_at_iso`.
    """
    ranked = sorted(outcomes, key=_outcome_probability, reverse=True)
    return displayed_price_stamp(ranked[:leg_count])


def _price_observed_epoch(outcome: Any) -> int | None:
    """One outcome's `last_updated` as whole UTC seconds, for the wire (#5809).

    The build-time producer behind `DERIVED_OUTCOME_COLUMNS`. `__dict__.get`,
    never `getattr`, for this module's usual reason (gotcha #42), so an outcome
    whose column was not projected contributes `None` — "we do not know" — and
    never a fabricated instant.

    🔴 A NAIVE STAMP IS READ AS UTC, NOT AS THE DYNO'S LOCAL TIME. The column is
    `DateTime(timezone=True)` and production hands back aware values, but the
    SQLite fixtures every guard in this repo runs on do not, and
    `datetime.timestamp()` on a naive value silently applies the HOST's offset.
    That is a whole-hours error in a value whose only consumer is a thirty-minute
    threshold, i.e. exactly the size of mistake that reads as a real finding.

    WHOLE SECONDS, and the truncation is deliberate rather than incidental: the
    same fold has to give the same answer on a rehydrated snapshot and on a live
    ORM row, or the cached path serves a different feed from the direct one, and
    the only way to guarantee that is for BOTH paths to go through the same
    resolution. `displayed_price_stamp` therefore truncates the ORM side too.
    Sub-second fidelity buys a reader nothing: the value is rendered as an age in
    minutes and drawn only above thirty of them.
    """
    stamp = (_instance_dict(outcome) or _NO_INSTANCE_DICT).get("last_updated")
    if stamp is None:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return int(stamp.timestamp())


def _outcome_observed_epoch(outcome: Any) -> int | None:
    """One outcome's observation second, off WHICHEVER carrier it is (#5809).

    `price_poll_stamp`'s two-carrier resolution, one level down and for one leg:

    * an outcome rebuilt by `from_plain` carries `price_observed_epoch` on the
      row, folded at build time. It does NOT carry `last_updated` — that column
      is `OUTCOME_LOAD_ONLY_EXTRA`, and reading it here would be `None` on every
      rebuilt leg, i.e. every card on the cached path silently undatable.
    * an outcome from a plain ORM query has no derived value at all, because
      `price_observed_epoch` is not a database column; but it DOES carry
      `last_updated`, because `market_load_options()` projects it.

    So the derived value is read FIRST and the raw column is the fallback — the
    two carriers, in the order that makes each authoritative where it exists,
    not a defensive `or`. A third carrier that has neither (the `__slots__`
    `tennis_population.OutcomeRow`, whose whole projection is three fields)
    contributes `None`, which is the honest degradation this module applies
    everywhere.
    """
    state = _instance_dict(outcome) or _NO_INSTANCE_DICT
    carried = state.get("price_observed_epoch")
    if carried is not None:
        return int(carried)
    return _price_observed_epoch(outcome)


def outcome_observed_at(outcome: Any) -> Any:
    """One leg's observation instant as a UTC datetime, or `None` (#7537).

    `_outcome_observed_epoch`'s two-carrier resolution, handed out in the type a
    caller comparing legs to each other needs. `displayed_price_stamp` folds the
    same epochs to one MIN for a card's age mark; this answers the per-leg
    question that a WITHIN-board comparison asks, and neither is derivable from
    the other — a MIN over the board is exactly the datum that cannot say which
    leg is behind which.

    🔴 IT RETURNS A `datetime` AND THAT IS THE WHOLE REASON IT EXISTS.
    `market_staleness._as_utc` — which every predicate in that module funnels
    its stamps through, `stale_observation_keys` included — answers `None` for
    anything that is not a `datetime`, deliberately, so that a non-stamp reads
    as "no evidence" rather than raising inside `_score_futures`'s per-market
    `try/except`. Hand it the raw epoch int this function wraps and every leg
    resolves to `None`, the predicate returns the empty set, and the caller is
    not wrong-but-loud — it is SILENTLY INERT, on the cached path only, which is
    the path nearly every card is served from. That failure is invisible to any
    test built on ORM rows, because those carry `last_updated` and pass.

    An outcome with neither carrier (`tennis_population.OutcomeRow`) answers
    `None`, the honest degradation the rest of this module applies.
    """
    epoch = _outcome_observed_epoch(outcome)
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, tz=timezone.utc)


def displayed_price_stamp(outcomes: Iterable[Any]) -> Any:
    """`MIN` observation over the legs HANDED IN — no ranking, no window (#5809).

    The completion of #5809, and the one function that can be exactly right
    about a futures card: its argument IS the card's printed selection, already
    filtered and already sliced by the serializer that is about to render it.
    Nothing here re-derives which legs those are, because every attempt to do so
    from a market is a proxy — `_top_price_observed_at`'s docstring records the
    measurement that killed the last one.

    `MIN`, for the reason stated at length above: three printed probabilities
    are three facts, one mark speaks for all of them, and the oldest is the only
    claim all three support.

    An outcome with no readable observation is IGNORED, and `None` comes back
    only when NO leg has one. That is the same rule as every other fold in this
    module, and it is deliberately not "unknown if ANY leg is unknown": on a
    card whose third leg was never polled, the honest thing the other two
    support is still their own age, and `None` there would delete a disclosure
    that is currently correct.

    ═══ A LEG THAT PRINTS NO NUMBER IS NOT A PRICE FACT EITHER (#6256) ═══

    The rule above, one step further, and the step #5809 did not take: this
    ignored a leg with no readable STAMP but not a leg with no readable PRICE.
    A row rendering `—` contributes no probability for the mark to speak for,
    so dating the mark from it states an age for prices that do not exist —
    while the prices the card DOES show go undisclosed. Measured on production
    2026-09-15: `2d ago` under two 41-minute-old prices, `125d ago` under two
    more, and 521 open markets in the reachable population.

    `_top_price_observed_at`'s defence against this — `_outcome_probability`
    returns `-1.0` for an unreadable price so it sorts out of the top-N window —
    is structurally unreachable for exactly this population: when a market has
    fewer than three priced legs, a three-leg slice has nothing to push the
    blank row out WITH. A ranking cannot exclude what there is no replacement
    for; only a predicate can.

    `None` still means "we do not know" and now also covers a card on which no
    printed leg carries both a price and a stamp — which is a card showing no
    numbers at all, so there is no disclosure being deleted.
    """
    seconds = [
        epoch
        for epoch in (
            _outcome_observed_epoch(o)
            for o in outcomes
            if outcome_prints_a_price(o)
        )
        if epoch is not None
    ]
    if not seconds:
        return None
    return datetime.fromtimestamp(min(seconds), tz=timezone.utc)


def _opening_baseline_at(outcomes: Iterable[Any]) -> Any:
    """The market's one opening-capture instant, or `None` if it has no ONE.

    #4758. The copy layer needs to name the day a lifetime move is measured
    from — `format_baseline_date` in `feed_reasons`, and the branches gated on
    it — and until this fold existed there was no carrier for that day at all,
    so the dated sentence was unreachable and four of the fourteen bundle rows
    page one served on 2026-09-11 rendered with no caption whatsoever.

    🔴 THE UNANIMITY RULE IS THE WHOLE POINT, NOT A DEFENSIVE EXTRA. A market
    whose outcomes carry two different opening dates has no single answer to
    "since when?", and the two ways of pretending otherwise were both measured
    and both refused (see the note above `OUTCOME_COLUMNS`): borrowing
    `created_at` dates one market in seven wrongly, and picking one outcome's
    stamp for the whole market dates the OTHER outcomes by a day they were not
    captured on. Publishing nothing keeps such a market exactly as silent as it
    is today, which is the honest state and not a regression.

    Outcomes with no stamp are ignored rather than treated as a disagreement:
    the question is whether the stamps that EXIST agree, and a leg that was
    never stamped is not evidence that they do not.

    `__dict__.get`, never `getattr`, for this module's usual reason — a
    deferred attribute lazy-loads and raises `MissingGreenlet` on this async
    path (gotcha #42). A projection that stops loading the column therefore
    degrades to `None`, "we do not know", which is exclusion at every consumer.
    """
    stamps = {
        stamp
        for stamp in (o.__dict__.get("opening_captured_at") for o in outcomes)
        if stamp is not None
    }
    if len(stamps) != 1:
        return None
    return next(iter(stamps))


# ─── THE DATED BASIS A "TODAY" CLAIM RESTS ON (#4079, statement A8) ───────────
#
# `probability_change_24h` is a PER-WRITE delta — `new - previous` at write
# time, for a previous write of unknown age — and the card spends it on the
# sentence "Up 9.5 points today". Measured on production 2026-09-19 09:2xZ over
# every row that makes that claim (open market, non-null delta at or above the
# card floor): of 2,445 rows, **927 (38%) are supported by a dated comparison**
# and the rest are not. 797 carry the right SIGN and a materially wrong AMOUNT,
# 260 of those against a dated move that does not even clear the card floor; a
# further 513 have no qualifying dated basis at all, so nothing can authorise
# the word "today" for them.
#
# The sweep's A4 and A7 retire the two loudest wrong classes at the source, but
# neither can make the AMOUNT right, and neither can cover the ten minutes
# between a price write and the next sweep — a poll writes a fresh per-write
# delta and the card spends it immediately.
#
# So the claim is not fixed by deleting more deltas. It is fixed by giving the
# copy layer the dated evidence it was always missing: ONE observed price per
# in-scope outcome, WITH the instant it was observed. The card then subtracts
# that from the price it is already holding and states the answer, and a write
# between sweeps changes that answer to the new correct one rather than to an
# unvetted per-write number.
#
# 🔴 THIS DOES NOT REINTERPRET `probability_change_24h`. That column keeps its
# meaning and every one of its readers — the sweep, `max_movement_24h`,
# `/api/futures/movers`' ranking, and `compute_futures_highlight`'s CHOICE of
# which outcome a card talks about. The bank is a separate, differently-named
# value that answers a different question: not "is this market interesting"
# but "may this card print a number and call it today's".

#: The `market_metadata` key the sweep banks the dated observations under.
#:
#: A key in the market's existing JSONB rather than a column, because a column
#: is DDL and the measured alternative was refused on cost: one timestamp per
#: OUTCOME grew the size-capped shared load artifact 12% (#4079). One small blob
#: per MARKET, published only for the ~1,495 markets that actually make a
#: movement claim, is roughly two orders of magnitude cheaper than that.
DATED_BASIS_METADATA_KEY = "dated_movement_basis"

#: The window a banked basis may be read inside, and the minimum age it must
#: have before it can date a claim about "today".
#:
#: 🔴 BOTH BOUNDS ARE LOAD-BEARING AND THE READER APPLIES THEM ITSELF. The
#: producer already refuses to bank a basis younger than the minimum — a
#: twenty-minute-old price cannot date a claim about the day — so the lower
#: bound here is belt and braces. The UPPER bound is not: it is what makes a
#: stopped sweep fail CLOSED. A bank nobody refreshes only ever gets older, so
#: once its basis leaves the window the card stops saying "today" on its own,
#: without anything having to notice that the sweep died.
#:
#: Their twins in `app/tasks/__init__.py` (`MOVEMENT_WINDOW_HOURS`,
#: `DATED_BASIS_MIN_AGE_HOURS`) are the producer's copy, and the two live in
#: different modules only because this one may not import Celery. They are held
#: equal by `test_the_carrier_and_the_sweep_agree_on_the_window` rather than by
#: hope.
DATED_BASIS_WINDOW_HOURS = 24
DATED_BASIS_MIN_AGE_HOURS = DATED_BASIS_WINDOW_HOURS // 2

#: The sibling key that says WHICH arm wrote a market's bank (#10248, D4).
#:
#: The shared arm banks only legs whose last per-write move cleared the card
#: floor, so its reader keeps refusing a stored 0. DataGolf's arm banks every
#: priced leg with a previous price, so a 0 there means "this poll did not
#: move", not "no claim" — the reader may then date the day off the bank. The
#: sweep writes and removes this key together with the bank, and only on
#: `source = 'datagolf'` markets.
DATED_BASIS_ELIGIBILITY_METADATA_KEY = "dated_movement_basis_eligibility"
DATED_BASIS_PRICED_LEG = "priced_leg"


def dated_movement_basis(market: Any) -> dict:
    """The banked `{outcome_id: [price, observed_at]}` for one market.

    `{}` for every unreadable case, which at the one caller means "no dated
    evidence" and therefore no dated sentence — the honest-unavailable path,
    never a guess.

    `market_metadata` is a real column in `MARKET_COLUMNS`, so it is present on
    BOTH carrier shapes — projected on a plain ORM row, folded onto the row by
    `to_plain`/`from_plain` — and needs none of `_carrier_stamp`'s branching.
    What it does need is `__dict__`, never `getattr`: a deferred attribute
    lazy-loads and raises `MissingGreenlet` on this async path inside the
    per-item serializer, which empties the whole futures pool rather than
    dropping one card (gotcha #42). A projection that stopped loading the column
    therefore degrades to `{}` — exclusion — rather than to an exception.

    The shape is validated here and not at the caller, because a malformed cell
    is exactly the case where a caller reading it positionally would print a
    number it made up.
    """
    state = _instance_dict(market)
    if state is None:
        # The `__slots__` carrier (`tennis_population.MarketRow`, #5778). It has
        # no instance dict and no metadata slot; reading the attribute is safe
        # there for the reason `_carrier_stamp` gives, but there is nothing to
        # read, so this is exclusion by construction.
        return {}
    metadata = state.get("market_metadata")
    if not isinstance(metadata, dict):
        return {}
    bank = metadata.get(DATED_BASIS_METADATA_KEY)
    if not isinstance(bank, dict):
        return {}
    return bank


#: The `market_metadata` key the sweep lists UNPRICED OPENINGS under (#8612):
#: the outcome ids whose `opening_probability` was captured on a book that could
#: not price it (spread at or over `FEED_PHANTOM_MIN_SPREAD`, or one side empty).
#:
#: Specimen, 2026-09-25: "Kanye West performs in Russia by October 31: 8%
#: chance, down 86.3 points since Aug 19". The 0.94 opening was stored off a
#: 16c/96c book; nothing ever traded at 94. Same class as #8594's "today"
#: basis, on the lifetime baseline instead.
#:
#: A LIST OF THE REFUSED, not a verdict per leg, for the reason
#: `withheld_outcome_ids` is one: this rides the size-capped shared artifact,
#: and most legs have nothing to say. Absent means NOT JUDGED and refuses
#: nothing — today's behaviour — so a sweep that has not reached a market yet,
#: or has stopped, cannot silence a card that was right.
UNPRICED_OPENING_METADATA_KEY = "unpriced_opening_ids"


def unpriced_opening_ids(market: Any) -> frozenset[int]:
    """The outcome ids whose opening a card may not measure a move from.

    Read through `__dict__` for `dated_movement_basis`'s reason (a deferred
    attribute lazy-loads on the async path, gotcha #42), and every unreadable
    shape folds to the empty set, which refuses nothing.
    """
    state = _instance_dict(market)
    if state is None:
        return frozenset()
    metadata = state.get("market_metadata")
    if not isinstance(metadata, dict):
        return frozenset()
    listed = metadata.get(UNPRICED_OPENING_METADATA_KEY)
    if not isinstance(listed, list):
        return frozenset()
    return frozenset(
        v for v in listed if isinstance(v, int) and not isinstance(v, bool)
    )


def dated_basis_admits_zero(market: Any) -> bool:
    """True when the market's bank was written by the DataGolf arm (#10248, D4).

    Read through `__dict__` for `dated_movement_basis`'s reason; every
    unreadable shape is False, which keeps the shared `if not stored_change`
    refusal.
    """
    state = _instance_dict(market)
    if state is None:
        return False
    metadata = state.get("market_metadata")
    if not isinstance(metadata, dict):
        return False
    return metadata.get(DATED_BASIS_ELIGIBILITY_METADATA_KEY) == DATED_BASIS_PRICED_LEG


def read_dated_basis_entry(entry: Any) -> tuple[float | None, datetime | None]:
    """One bank cell as `(price, observed_at)`, or `(None, None)`.

    Written as a named function rather than a two-line unpack at the caller
    because every failure mode here is a wrong NUMBER on a card: a cell that is
    the wrong length, a price that is not a price, a stamp that will not parse.
    Each of those folds to "no dated evidence", and none of them may fold to a
    partial answer — a price with no instant cannot be aged, and an instant with
    no price cannot be subtracted.

    The stamp is written by the sweep as `...Z`; `fromisoformat` accepts that
    from Python 3.11, which is this project's floor. A naive stamp is read as
    UTC, the same reading every other consumer in this module applies to the
    columns `tasks/` writes.
    """
    if not isinstance(entry, (list, tuple)) or len(entry) != 2:
        return None, None
    raw_price, raw_at = entry
    if isinstance(raw_price, bool) or not isinstance(raw_price, (int, float, str)):
        return None, None
    try:
        price = float(raw_price)
    except (TypeError, ValueError):
        return None, None
    if not isinstance(raw_at, str):
        return None, None
    try:
        observed_at = datetime.fromisoformat(raw_at)
    except ValueError:
        return None, None
    if observed_at.tzinfo is None:
        observed_at = observed_at.replace(tzinfo=timezone.utc)
    return price, observed_at


def dated_movement_points(
    market: Any,
    outcome_id: Any,
    current_probability: Any,
    stored_change: Any,
    now: datetime | None = None,
) -> float | None:
    """The 24h move a SERVED NUMBER may carry, or `None` (#4079).

    ═══ WHY THIS IS HERE AND NOT AT A CALLER ═══

    #7176 taught the copy layer to date its sentence, and left every NUMBER
    beside that sentence reading the per-write delta: the Discover card's
    `movement`, the distribution row's `movement`, and the detail ladder's
    `probability_change_24h`. Alex's phone line 21 is about the number, not the
    prose — a green `+30.5` beside a plotted line that is nearly flat — and the
    prose fix structurally cannot reach it, because the clients draw the badge
    off the raw field whether or not a caption was suppressed (#7226 is that
    gap, reported from the other side).

    So this is the ONE subtraction, and both routes call it. `feed.py`'s
    `_dated_movement_change` — the caption's answer — is this function plus the
    card floor, which is why the sentence and the badge beside it can no longer
    be computed from two different bases.

    ═══ WHAT IT RETURNS IS A SUBTRACTION, NOT A LOOKUP ═══

    `current - basis`, where the basis is the oldest price the sweep actually
    OBSERVED inside the window and `current` is the price the caller is already
    holding. Banking an observation rather than a computed change is what makes
    the answer survive a WRITE BETWEEN SWEEPS: a poll landing thirty seconds
    after the bank moves this result to the new, correct dated move, where a
    banked change would have gone stale for ten minutes. See
    `DATED_BASIS_METADATA_KEY` for the producer's side of that bargain.

    Same scale as the column it replaces — a probability fraction off the raw
    stored price, never a display-scaled one — so a caller that normalizes its
    probabilities for display must still hand this the unscaled price, exactly
    as it hands the stored delta today.

    ═══ IT NARROWS WHAT MAY BE SAID, NEVER WHAT IS SHOWN OR CHOSEN ═══

    🔴 `stored_change` is the gate on whether there is a claim AT ALL, on its
    truthiness, exactly as every serving site tests it today. A row the writers
    left NULL stays silent even when the bank can date a large move for it —
    promoting it would be a new selection policy, and the `US bank failure`
    specimen (a real -9.0 point day with a NULL delta) is deliberately still
    silent after this. The column keeps every reader it has: `/api/futures/movers`
    ranking, `compute_futures_highlight`'s choice of subject, the confidence
    signal's liveness test, and the archetype classifier's format choice all go
    on reading the stored value.

    ═══ EVERY REFUSAL IS THE SAME REFUSAL ═══

    `None` for: no stored claim, no price, no id, no bank, an unreadable cell,
    or a basis outside the window. Every client already treats a null movement
    as "draw no badge" (`MovementBadge` renders nothing, `OutcomeRow` gates on
    `abs(change) >= 0.005`), so a row that cannot date its move loses a badge
    rather than gaining a wrong one. A refusal is never 0.0: that value is
    reserved for a day the bank MEASURED as flat, and returning it for a day
    nobody measured would be the one wrong answer this cannot afford.

    NO CARD FLOOR HERE, unlike the caption's wrapper. The floor decides whether
    a SENTENCE is worth a card's line; each client already has its own
    threshold for the badge, and applying the caption's floor here would delete
    a truthful 1.5-point arrow in the name of a rule about prose.

    The upper age bound is what makes a STOPPED SWEEP fail closed: a bank nobody
    refreshes only ever gets older, so it leaves the window by itself and the
    badges go quiet without anything having to detect the outage.
    """
    if dated_basis_admits_zero(market):
        # #10248 D4: the DataGolf arm banks every priced leg with a previous
        # price, so a stored 0 is an unchanged poll, not a missing claim. NULL
        # (a new or revived leg) still refuses.
        if stored_change is None:
            return None
    elif not stored_change:
        return None
    if current_probability is None or outcome_id is None:
        return None
    basis, observed_at = read_dated_basis_entry(
        dated_movement_basis(market).get(str(outcome_id))
    )
    if basis is None or observed_at is None:
        return None
    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    age_hours = (reference - observed_at).total_seconds() / 3600.0
    if not DATED_BASIS_MIN_AGE_HOURS <= age_hours <= DATED_BASIS_WINDOW_HOURS:
        return None
    return float(current_probability) - basis


#: `FuturesMarket.source` for every DataGolf market (`tasks/datagolf.py`).
DATAGOLF_MARKET_SOURCE = "datagolf"


def reader_change_24h(
    market: Any,
    outcome_id: Any,
    current_probability: Any,
    stored_change: Any,
    now: datetime | None = None,
) -> Any:
    """The value a reader of the RAW `probability_change_24h` may use (#10248, D5).

    Sources other than DataGolf and Polymarket: `stored_change`, so each caller keeps
    its own formatting and its exact current behaviour.

    DataGolf and Polymarket: `dated_movement_points`. These rows carry the shared
    per-write delta (D1), which on a 90 s in-play poll is a 90 s move; a reader
    that printed it under a "24h" label would be printing the wrong day. The
    dated move is the same answer the detail ladder serves, or `None`. #12658:
    the Polymarket change from an old trade to a current quote must not become
    a claimed daily move. The existing dated bank excludes wide-book bases.

    `source` is read through `__dict__` for this module's usual reason (gotcha
    #42); a row with no instance dict or no loaded source keeps the stored value.
    """
    state = _instance_dict(market)
    if state is not None and state.get("source") in (DATAGOLF_MARKET_SOURCE, "polymarket"):
        return dated_movement_points(
            market, outcome_id, current_probability, stored_change, now
        )
    return stored_change


def normalized_field_comparisons(
    market: Any,
    outcomes: list[dict],
    *,
    field_complete: bool = True,
    now: datetime | None = None,
) -> dict[int, dict] | None:
    """Compare complete distributions at their own recorded instants (ruling21-A).

    The dated bank already carries each leg's observed price and instant. It
    defines a historical FIELD only when every member is present at one instant;
    never sum staggered observations, use today's divisor for yesterday, or turn
    a missing leg into zero. The existing raw bank and stored columns are intact.
    """
    from app.utils.field_opening_coherence import field_openings_publishable
    from app.utils.outcome_display import (
        display_probability_divisor,
        normalize_display_probs,
    )

    state = _instance_dict(market) or {}
    if (
        state.get("status") == "resolved"
        or state.get("mutually_exclusive") is not True
        or not field_complete
    ):
        return None
    rows = [dict(row) for row in outcomes]
    if any(row.get("id") is None for row in rows):
        return None
    question = state.get("name")
    divisor = display_probability_divisor(
        rows, field_complete=field_complete, question=question
    )
    if divisor is None:
        return None
    normalize_display_probs(
        rows,
        field_complete=field_complete,
        question=question,
        allocate_whole=False,
        precomputed_divisor=divisor,
    )

    def reference(values):
        column = [
            {
                "id": row["id"],
                "name": row.get("name", ""),
                "probability": values.get(row["id"]),
            }
            for row in rows
        ]
        ref_divisor = display_probability_divisor(column, question=question)
        if ref_divisor is None:
            return {}
        normalize_display_probs(
            column,
            question=question,
            allocate_whole=False,
            precomputed_divisor=ref_divisor,
        )
        return {row["id"]: row["probability"] for row in column}

    bank = dated_movement_basis(market)
    cells = {
        row["id"]: read_dated_basis_entry(bank.get(str(row["id"]))) for row in rows
    }
    # #12490: the sweep may bank only one side of a Yes/No pair. The pair is
    # exclusive, so that observation fixes the other side at the same instant.
    # The unbanked leg still gets no dated move of its own below.
    names = sorted(str(row.get("name") or "").strip().casefold() for row in rows)
    if names == ["no", "yes"]:
        banked = [c for c in cells.values() if c[0] is not None and c[1] is not None]
        if len(banked) == 1 and 0 <= banked[0][0] <= 1:
            value, at = banked[0]
            cells = {
                oid: cell if cell == banked[0] else (1 - value, at)
                for oid, cell in cells.items()
            }
    instants = {
        at for value, at in cells.values() if value is not None and at is not None
    }
    historical = (
        reference({oid: value for oid, (value, _) in cells.items()})
        if (
            len(instants) == 1
            and all(
                value is not None and at is not None for value, at in cells.values()
            )
        )
        else {}
    )

    complete_opening = state.get("_opening_field_complete")
    if complete_opening is None:
        own = {
            getattr(row, "id", None): (_instance_dict(row) or {}).get(
                "opening_captured_at"
            )
            for row in state.get("outcomes") or []
        }
        stamps = list(own.values())
        complete_opening = (
            bool(stamps)
            and all(at is not None for at in stamps)
            and len(set(stamps)) == 1
        )
    openings = {row["id"]: row.get("opening_probability") for row in rows}
    refused = unpriced_opening_ids(market)
    opening = (
        reference(openings)
        if (
            complete_opening
            and not refused.intersection(openings)
            and field_openings_publishable(
                list(openings.values()), mutually_exclusive=True
            )
        )
        else {}
    )
    result = {}
    stored_changes = {
        getattr(row, "id", None): getattr(row, "probability_change_24h", None)
        for row in state.get("outcomes") or []
    }
    raw_by_id = {row["id"]: row for row in outcomes}
    for row in rows:
        oid = row["id"]
        raw = raw_by_id[oid]
        dated = dated_movement_points(
            market,
            oid,
            raw.get("probability"),
            stored_changes.get(oid, raw.get("probability_change_24h")),
            now=now,
        )
        result[oid] = {
            "probability": row["probability"],
            "opening_probability": opening.get(oid),
            "probability_change_24h": (
                row["probability"] - historical[oid]
                if dated is not None and oid in historical
                else None
            ),
        }
    return result


# A priced subset is not proof of a whole specialty field (#8334 / #12084).
SPECIALTY_FIELD_MASS_MIN = 0.9


def normalize_blended_field(
    rows: list[dict],
    members: Sequence[Sequence[tuple[Any, Any]]],
    *,
    mutually_exclusive: bool | None = True,
    field_complete: bool = True,
    now: datetime | None = None,
) -> None:
    """Normalize a specialty panel after its existing blend, including references.

    Each group lists the exact market/outcome contributors to one printed row.
    A reference uses the same contributors and mean as the current blend, then
    its OWN full-field divisor. Every contributor must carry a valid observation
    at one recorded instant; an incomplete reference withholds the comparison.
    No source row, stored bank, timestamp, or blend weight is changed.
    """
    import math

    from app.utils.field_opening_coherence import field_openings_publishable
    from app.utils.outcome_display import normalize_display_probs

    def probability(value):
        if value is None or isinstance(value, bool):
            return None
        try:
            value = float(value)
        except (TypeError, ValueError):
            return None
        return value if math.isfinite(value) and 0 <= value <= 1 else None

    current = [probability(row.get("probability")) for row in rows]
    field_complete = (
        field_complete
        and all(p is not None for p in current)
        and (sum(p for p in current if p is not None) >= SPECIALTY_FIELD_MASS_MIN)
    )
    changed = normalize_display_probs(
        rows, mutually_exclusive=mutually_exclusive, field_complete=field_complete
    )
    allocated = bool(rows) and all("rendered_percent" in row for row in rows)
    if not changed and not allocated:
        return
    groups = members if len(members) == len(rows) else [[] for _ in rows]
    reference_now = now or datetime.now(timezone.utc)
    if reference_now.tzinfo is None:
        reference_now = reference_now.replace(tzinfo=timezone.utc)

    def reference(*, opening: bool) -> list[float] | None:
        if not allocated:
            return None
        instants, values, checked_markets = set(), [], set()
        for group in groups:
            if not group:
                return None
            column = []
            for market, outcome in group:
                state = _instance_dict(outcome) or {}
                oid = state.get("id")
                if opening:
                    value, at = state.get("opening_probability"), state.get(
                        "opening_captured_at"
                    )
                    if oid in unpriced_opening_ids(market):
                        return None
                    if id(market) not in checked_markets:
                        own = (_instance_dict(market) or {}).get("outcomes") or []
                        source_openings = [
                            probability(
                                (_instance_dict(o) or {}).get("opening_probability")
                            )
                            for o in own
                        ]
                        if (
                            not own
                            or any(p is None for p in source_openings)
                            or not field_openings_publishable(
                                source_openings,
                                mutually_exclusive=True,
                            )
                        ):
                            return None
                        checked_markets.add(id(market))
                else:
                    value, at = read_dated_basis_entry(
                        dated_movement_basis(market).get(str(oid))
                    )
                value = probability(value)
                if value is None or not isinstance(at, datetime):
                    return None
                if at.tzinfo is None:
                    at = at.replace(tzinfo=timezone.utc)
                if not opening:
                    age = (reference_now - at).total_seconds() / 3600
                    if not DATED_BASIS_MIN_AGE_HOURS <= age <= DATED_BASIS_WINDOW_HOURS:
                        return None
                instants.add(at)
                column.append(value)
            values.append(sum(column) / len(column))
        if len(instants) != 1 or sum(values) < SPECIALTY_FIELD_MASS_MIN:
            return None
        field = [
            {"name": row["name"], "probability": value}
            for row, value in zip(rows, values)
        ]
        normalize_display_probs(field)
        if any("rendered_percent" not in row for row in field):
            return None
        return [row["probability"] for row in field]

    historical, opening = reference(opening=False), reference(opening=True)
    for index, (row, group) in enumerate(zip(rows, groups)):
        dated_claim = row.get("movement_24h") is not None and (
            row.get("movement_is_dated") is True
            or any(
                dated_movement_points(
                    market,
                    (_instance_dict(outcome) or {}).get("id"),
                    (_instance_dict(outcome) or {}).get("current_probability"),
                    (_instance_dict(outcome) or {}).get("probability_change_24h"),
                    now=reference_now,
                )
                is not None
                for market, outcome in group
            )
        )
        row["movement_24h"] = (
            row["probability"] - historical[index]
            if historical is not None and dated_claim
            else None
        )
        row["opening_probability"] = opening[index] if opening is not None else None
        if "movement_is_dated" in row:
            row["movement_is_dated"] = row["movement_24h"] is not None


def opening_baseline_stamp(market: Any) -> Any:
    """`opening_baseline_at` for a market on EITHER carrier shape (#4758).

    The same two carriers as `price_poll_stamp`, in the same order and for the
    same reason: a market rebuilt by `from_plain` has the value already folded
    onto its row and outcomes that do not carry the column at all, while a
    market from a plain ORM query has no derived column and outcomes that DO
    carry it because `market_load_options()` projects it. Reading the folded
    value first and falling back to the fold makes each carrier authoritative
    exactly where it is the one that exists.

    A snapshot written by a pre-v4 build has neither, and reads `None` — but it
    cannot reach this function anyway, because the schema version rejects it.
    """
    state = market.__dict__
    if "opening_baseline_at" in state:
        return state["opening_baseline_at"]
    return _opening_baseline_at(state.get("outcomes") or [])


def price_poll_stamp(market: Any) -> Any:
    """`price_polled_at` for a market on EITHER carrier shape (UX-P251).

    The same value reaches a reader by two different routes and a caller must
    not have to know which one it holds:

    * a market rebuilt by `from_plain` carries the value ALREADY FOLDED, on the
      row, because `to_plain` reduced it at build time. Its outcomes do **not**
      carry `last_updated` — that column is `OUTCOME_LOAD_ONLY_EXTRA`,
      deliberately loaded and deliberately not on the wire — so re-deriving it
      from them there would read `None` off every outcome.
    * a market from a plain ORM query (`_score_sports_mode_futures`) has no
      derived column at all, because `price_polled_at` is not a database column;
      but its outcomes DO carry `last_updated`, because `market_load_options()`
      projects it.

    Reading the folded value first and falling back to the fold is therefore not
    a defensive `or` — it is the two carriers, in the order that makes each one
    authoritative where it is the one that exists.

    `_carrier_stamp` holds those branches (#5809) now that `top_price_stamp`
    needs the identical resolution for a different key; every branch there uses
    `__dict__.get`, never `getattr`, for this module's usual reason — a deferred
    attribute lazy-loads and raises `MissingGreenlet` on the async feed path,
    inside the per-item serializer, which empties the whole futures pool rather
    than dropping one card (gotcha #42). That also makes the degradation safe in
    the one case no branch covers — a market rehydrated from a snapshot written
    by an OLDER build, which has neither the derived key nor the outcome column:
    it reads `None`, "we do not know", never a wrong stamp.
    """
    return _carrier_stamp(market, "price_polled_at", _price_polled_at)



def price_change_stamp(market: Any) -> Any:
    """When any of the market's prices last moved, on either carrier shape
    (ruling 188): the folded `price_changed_at` on a rebuilt snapshot row, else
    the fold over an ORM row's projected outcomes. `None` = we do not know."""
    return _carrier_stamp(market, "price_changed_at", latest_price_change)

def _carrier_stamp(market: Any, key: str, fold: Any) -> Any:
    """One derived stamp off whichever of the three carriers `market` is.

    Extracted (#5809) so `price_poll_stamp` and `top_price_stamp` could not
    drift on the carrier question. `top_price_stamp` is gone — the displayed-legs
    answer is no longer a market-level fold at all (`displayed_price_stamp`) —
    so this has one caller again, and it is kept rather than inlined for the
    reason it was written: the three branches below are the subtle part, and the
    next derived market column will want them rather than a second copy.
    """
    state = _instance_dict(market)
    if state is None:
        # THIRD CARRIER (#5778): a `__slots__` row. `tennis_population.MarketRow`
        # is "deliberately duck-type-identical to the ORM object it replaces" —
        # and it is, for every reader that uses attributes. This module does not:
        # it reads `__dict__` on purpose, and a slots class has no instance dict
        # at all, so both branches below raised `AttributeError` on it rather
        # than degrading (nine tennis tests, not a wrong number).
        #
        # Such a row can only ever hold the outcome carrier — there is no folded
        # `key` slot to read.
        #
        # 🔴 THE ATTRIBUTE READ BELOW IS SAFE, AND ONLY HERE. Touching
        # `.outcomes` on a mapped object is precisely what this module forbids:
        # it is a relationship, and on an unloaded one it emits IO and raises
        # `MissingGreenlet`. It cannot happen on this line, because this line is
        # only reachable when the object has NO instance dict — and every
        # SQLAlchemy-mapped instance has one. A slots row's `outcomes` is a
        # plain slot holding an already-materialised list; there is no loader
        # behind it to fire.
        #
        # An empty or absent `outcomes` (the row was never selected for the
        # page, which is exactly what the two-phase load leaves behind) folds to
        # `None`: "we do not know", the same honest degradation as every other
        # unreadable case here.
        try:
            outcomes = market.outcomes
        except AttributeError:
            return None
        return fold(outcomes or [])
    if key in state:
        return state[key]
    return fold(state.get("outcomes") or [])


def price_observed_at_iso(market: Any) -> str | None:
    """`price_poll_stamp` as a UTC ISO string, for a payload (#5778).

    The one way a market's price age reaches a reader. `price_poll_stamp`
    answers the carrier question and returns a `datetime`; this puts that
    datetime on the wire, and exists as a named function for two reasons that
    are not stylistic.

    ═══ THE OFFSET IS NOT OPTIONAL ═══

    A naive `isoformat()` carries no offset, and `Date.parse` reads an
    offsetless stamp as LOCAL time in the reader's browser — which ages a fresh
    price by the reader's own UTC offset and would print "3h ago" on a
    just-polled market in California. The two carriers hand back stamps that
    differ in `tzinfo` (a plain ORM row's column is naive; a `from_plain`
    rebuild's folded value is aware), so the normalisation has to happen
    somewhere, and doing it once here is what stops each caller getting it
    right separately.

    ═══ 🔴 NO APP CALL SITE TODAY, AND THAT IS DELIBERATE (#5809) ═══

    This shipped (#5778) as the one helper all seven concept adapters called.
    #5809 then moved every one of them to `concept_price_observed_at_iso`,
    because folding `MAX` over a MARKET answers a different question from "how
    old are the prices this CARD shows" — see that function for the filtering
    that makes the two sets genuinely different rather than merely differently
    computed.

    It is kept rather than deleted for one named consumer, not on general
    principle: `feed.py`'s `_card_price_observed_at` (#5752) is this exact rule
    open-coded on the futures serializers and should be collapsed onto this
    function. That collapse is not done here because those lines are inside a
    gated sha in the desk tray and rewriting them would invalidate it.

    So a reader finding this unused should NOT wire it back into a concept
    adapter — the guard in `test_concept_card_price_observed_at_5778` refuses
    that by name, and the refusal message says why.

    ═══ `None` IS AN ANSWER ═══

    `price_poll_stamp` already returns `None` for a market whose outcomes carry
    no stamp, and that propagates rather than being papered over: the reader
    draws nothing for a price we cannot date, which is honest, where a borrowed
    `created_at` would be a wrong stamp (gotcha #53 — "it returned" is not "it
    worked"). Serving the key with a null is the #2088 rule: null is "checked,
    and there is no stamp"; the key being ABSENT is "a payload built before
    this shipped".
    """
    stamp = price_poll_stamp(market)
    if stamp is None:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.isoformat()


#: A concept card that renders a BOUT prints both sides, so both are displayed
#: facts and the mark must speak for the older of them.
CONCEPT_BOUT_LEG_COUNT = 2
#: Every other concept card prints exactly one probability — `leader`, the
#: favourite — so exactly one price is displayed and nothing else may date it.
CONCEPT_LEADER_LEG_COUNT = 1
#: `_bout_from_competitors`' archetype gate, named here so this module and
#: `feed.py` cannot drift on it silently; the guard test scans both for it.
CONCEPT_BOUT_KIND = "co_equal_list"


def concept_card_leg_count(kind: Any, competitor_count: int) -> int:
    """How many prices a concept card DISPLAYS, given its envelope (#5809).

    ═══ WHY THIS IS NOT `CARD_PRICE_AGE_LEG_COUNT` ═══

    A futures card prints its top three outcomes. A concept card never prints
    three. `ConceptCard.tsx` renders exactly one of two things on its unsettled
    branch, and they are mutually exclusive in the source (`leader` is computed
    as `!whatHit && !bout && …`):

      * a BOUT — two names, two percentages, one row each; or
      * a LEADER — one big percentage and one name.

    So reusing the futures three here would date a concept card by two
    candidates it does not show. ux/1226 declined to ship that on exactly this
    reasoning, and it is worth restating why an over-statement is not the safe
    direction merely because it errs old: the mark's whole job is to tell a
    reader which numbers to trust. A card whose three-deep fold reaches a dead
    47th leg would print "priced 3 days ago" over two prices polled a minute
    ago — the disclosure firing when it should be silent, which teaches a reader
    to ignore it, and an ignored disclosure protects nobody on the card that
    needed it. Both directions are a lie; #5809 is on record about that.

    ═══ THE GATE MIRRORS `_bout_from_competitors`, DELIBERATELY ═══

    The bout is admitted by ARCHETYPE AND COUNT, not by count alone — a
    two-entry `winner_field` (a Grand Tour thinned to two riders, a golf major
    down to a final pair) stays an outright and prints one number. That is
    `_bout_from_competitors`' own rule and the copy here is the risk this
    function exists to concentrate: one place to read, one place to scan. The
    guard test asserts the two agree on all four corners of (kind, count).

    A count this function cannot trust degrades to the LEADER window, which is
    the narrow one: a wrong guess there dates the card by the single price it
    most certainly does display.
    """
    if kind == CONCEPT_BOUT_KIND and competitor_count == CONCEPT_BOUT_LEG_COUNT:
        return CONCEPT_BOUT_LEG_COUNT
    return CONCEPT_LEADER_LEG_COUNT


def concept_price_observed_at_iso(
    outcomes: Iterable[Any], kind: Any, competitor_count: int
) -> str | None:
    """When the prices a CONCEPT card displays were last polled (#5809).

    `price_observed_at_iso`' sibling for the concept envelope, and it takes
    OUTCOMES rather than a market on purpose. That is the whole correction.

    ═══ WHY NOT A MARKET ═══

    `price_observed_at_iso(market)` folds over `market.outcomes` — every leg the
    market has. A concept adapter's `competitors` list is NOT that set: every
    adapter filters it first, and the rows they drop are exactly the rows most
    likely to carry the extreme probability that a top-N-by-probability fold
    would then select. `event_cycling._real_outcomes` and the `_outcomes`
    closures in `event_awards` / `event_election` drop `is_field_outcome` names
    (the "Field" / "any other" catch-all, which on a 184-rider Grand Tour can
    out-price every named rider), `is_placeholder_outcome_name` rows, and rows
    with no probability at all; awards and election additionally cap at 40.

    So a fold over the MARKET can rank a leg the card never prints and date the
    card by it — which is #5809's own defect wearing a concept costume. Passing
    the adapter's already-filtered list means the fold ranks the same rows the
    reader sees, and the "is this the displayed set?" question is answered by
    construction at the call site instead of being re-derived here from data
    that no longer knows what was filtered.

    ═══ `None` IS AN ANSWER, AND TENNIS IS WHY IT HAS TO BE ═══

    An outcome carrying no `last_updated` contributes nothing, and a set in
    which none does folds to `None` — "we do not know", which every consumer
    reads as not-fresh (gotcha #53), never as fresh. `tennis_population`'s
    `OutcomeRow` is a `__slots__` row carrying exactly
    `("name", "current_probability", "is_winner")`, so tennis genuinely cannot
    date its prices and correctly discloses nothing; `_instance_dict` degrades
    it rather than raising. The call stays at that site for the reason #5778
    gave: if that row ever widens, the card lights up with no edit here.

    The UTC offset is applied here for the same reason `price_observed_at_iso`
    applies it — an offsetless stamp is parsed as LOCAL time by `Date.parse`,
    which would age a just-polled price by the reader's own offset.
    """
    stamp = _top_price_observed_at(
        outcomes, concept_card_leg_count(kind, competitor_count)
    )
    if stamp is None:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.isoformat()


def _withheld_ids_row(
    market: Any, withheld_by_market: dict[int, set[int]] | None
) -> list[int] | None:
    """This market's withheld-price ids as a plain sorted list, or `None` (#7632).

    `None` for BOTH "the caller did not compute the set" and "the caller
    computed a set that has no entry for this market" — the second is a builder
    bug, and the honest answer to a bug is "I do not know", never an empty list
    that reads as a clean bill of health (gotcha #53). The consumer drops
    nothing on `None`, so an unmapped board degrades to the pre-#7632 card
    rather than to a card with its prices silently removed.

    SORTED, because this list lands in a shared cache artifact keyed by content
    digest and a set's iteration order is not stable across processes — an
    unsorted list would make two byte-equal builds produce two payloads.
    """
    if withheld_by_market is None:
        return None
    ids = withheld_by_market.get(market.__dict__.get("id"))
    if ids is None:
        return None
    return sorted(int(i) for i in ids)


def to_plain(
    markets: Iterable[Any],
    withheld_by_market: dict[int, set[int]] | None = None,
) -> dict[str, Any]:
    """Convert hydrated ORM markets into the shareable plain-data artifact.

    The result contains only `None`/`bool`/`int`/`float`/`str`/`datetime`/
    `Decimal` and lists of those — i.e. it passes `assert_plain_data`, which is
    what makes it eligible for the cross-worker cache at all. `Decimal` and
    `datetime` are carried AS THEMSELVES rather than normalised to float/str:
    the scoring path compares and rounds these values, and a snapshot that
    silently changed their type would change the feed.

    This is also where `DERIVED_MARKET_COLUMNS` are folded — the one moment in
    the request when the hydrated outcome rows exist and their price-poll stamps
    and opening-capture stamps can each be reduced to one value per market. A
    market with no outcomes, or one whose stamps are all `NULL`, gets `None`:
    "we do not know", which every consumer must read as not-fresh rather than
    fresh (gotcha #53), and which for `opening_baseline_at` also covers the
    market whose outcomes disagree about their opening day.

    `withheld_by_market` (#7632) is the detail page's five-arm withheld set for
    each market, computed by the caller because the arms are `async` and this
    function is not. OMITTING IT IS A REAL CHOICE, NOT A DEGRADED ONE: every
    market then carries `withheld_outcome_ids = None`, which the consumer reads
    as "not computed, drop nothing" — the pre-#7632 card. A caller that HAS the
    set passes it and the card drops exactly what the page drops. What must
    never happen is the two collapsing into each other; see the column's note.
    """
    from app.utils.futures_price_screen import dated_trade_points, project_dated_trade_outcome
    from app.utils.source_mark import observation_stamp

    # Keyed by column NAME and read by name below, so a derived column added to
    # the tuple without a producer here is a `KeyError` at build time rather
    # than a row of the wrong width that the validator then rejects forever.
    #
    # All three take `(market, outcomes)` so the mapping stays uniform and that
    # `KeyError` guard keeps covering every name — #7632's column is folded from
    # the market's id rather than from its outcome rows, and a second producer
    # mapping for that one case would be a second place to forget a column.
    producers = {
        "price_polled_at": lambda market, outcomes: _price_polled_at(outcomes),
        "opening_baseline_at": lambda market, outcomes: _opening_baseline_at(
            outcomes
        ),
        "withheld_outcome_ids": lambda market, outcomes: _withheld_ids_row(
            market, withheld_by_market
        ),
        "price_changed_at": lambda market, outcomes: latest_price_change(outcomes),
    }
    # Same rule, one level down (#5809): keyed by NAME so a derived outcome
    # column added to the tuple without a producer here is a `KeyError` on the
    # first build rather than a short row the validator then rejects forever.
    outcome_producers = {
        "price_observed_epoch": _price_observed_epoch,
    }
    rows: list[list[Any]] = []
    for market in markets:
        state = market.__dict__
        outcomes = state.get("outcomes") or []
        sport = state.get("sport")
        withheld = (withheld_by_market or {}).get(state.get("id"), ())
        market_row = _row(market, MARKET_COLUMNS)
        settlement_by_outcome: dict[str, list[Any]] = {}
        all_settlement_loaded = bool(outcomes)
        for o in outcomes:
            o_state = _instance_dict(o) or _NO_INSTANCE_DICT
            if "is_winner" not in o_state or "resolution_source" not in o_state:
                all_settlement_loaded = False
            oid = o_state.get("id")
            if oid is None:
                continue
            is_winner_val = o_state.get("is_winner")
            res_source_val = o_state.get("resolution_source")
            if is_winner_val is not None or res_source_val is not None:
                settlement_by_outcome[str(oid)] = [
                    bool(is_winner_val) if is_winner_val is not None else None,
                    str(res_source_val) if res_source_val is not None else None,
                ]
        if settlement_by_outcome or outcomes:
            raw_meta = market_row[_MARKET_METADATA_COLUMN_INDEX]
            if isinstance(raw_meta, dict):
                folded_meta = dict(raw_meta)
            else:
                folded_meta = {_SNAPSHOT_METADATA_WAS_NONE_KEY: True}
            folded_meta[_SNAPSHOT_OUTCOME_SETTLEMENT_KEY] = settlement_by_outcome
            if all_settlement_loaded:
                folded_meta[_SNAPSHOT_SETTLEMENT_COMPLETE_KEY] = True
            folded_meta.pop(_SNAPSHOT_DATED_TRADE_KEY, None)
            if dated_trade_points(withheld):
                folded_meta[_SNAPSHOT_DATED_TRADE_KEY] = True
            opening_stamps = [
                (_instance_dict(o) or {}).get("opening_captured_at") for o in outcomes
            ]
            folded_meta[_SNAPSHOT_OPENING_COMPLETE_KEY] = (
                bool(opening_stamps)
                and all(at is not None for at in opening_stamps)
                and len(set(opening_stamps)) == 1
            )
            market_row[_MARKET_METADATA_COLUMN_INDEX] = folded_meta
        outcome_rows = []
        trade_stamps = {}
        for raw_outcome in outcomes:
            outcome = project_dated_trade_outcome(raw_outcome, withheld)
            # Fold only explicit execution times from the projected prices.
            # Keep the ordinary outcome tuple and undated siblings untouched.
            at = outcome.__dict__.get("dated_trade_observed_at")
            if at is not None and outcome.id not in (withheld or ()):
                if stamp := observation_stamp(at):
                    trade_stamps[str(outcome.id)] = stamp
            values = _row(outcome, OUTCOME_COLUMNS)
            derived = [outcome_producers[name](outcome) for name in DERIVED_OUTCOME_COLUMNS]
            outcome_rows.append(values + derived)
        if trade_stamps:
            folded_meta[_SNAPSHOT_DATED_TRADE_KEY] = trade_stamps
        rows.append(
            [
                market_row
                + [
                    producers[name](market, outcomes)
                    for name in DERIVED_MARKET_COLUMNS
                ],
                outcome_rows,
                _row(sport, SPORT_COLUMNS) if sport is not None else None,
            ]
        )
    return {"v": SNAPSHOT_SCHEMA_VERSION, "rows": rows}


def _is_value_tuple(values: Any, width: int) -> bool:
    """Whether `values` is a positional row of exactly `width` entries.

    Exactly, not at-least: `__init__` builds the attributes with `zip`, and
    `zip` TRUNCATES. A short row would therefore construct a snapshot whose
    trailing columns are silently absent rather than `None`, and reading one of
    them raises `AttributeError` inside the per-item serializer — which empties
    the whole futures pool (gotcha #42). A long row would carry a column this
    build has no name for. Both are corruption; neither is readable.
    """
    return isinstance(values, (list, tuple)) and len(values) == width


def _validated_rows(payload: Any) -> list | None:
    """The rows of a well-formed CURRENT-schema artifact, or `None`.

    The single validator behind both `is_snapshot_payload` and `from_plain`, so
    the two can no longer disagree about what "readable" means. CERT-615 [P2]:
    they did — the check accepted any same-version dict with a list of rows,
    while the rebuilder quietly dropped every row it could not unpack, so a
    corrupt envelope decoded to an empty pool and the route, having been told
    the payload was fine, served it.

    One bad row rejects the WHOLE payload rather than being skipped. A partial
    candidate base is not a cheaper answer than rebuilding — it is a feed
    missing markets nobody can see are missing.
    """
    if not isinstance(payload, dict) or payload.get("v") != SNAPSHOT_SCHEMA_VERSION:
        return None
    rows = payload.get("rows")
    if not isinstance(rows, list):
        return None
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) != 3:
            return None
        market_values, outcome_rows, sport_values = row
        if not _is_value_tuple(market_values, len(MARKET_ROW_COLUMNS)):
            return None
        if not isinstance(outcome_rows, (list, tuple)):
            return None
        if any(not _is_value_tuple(o, len(OUTCOME_ROW_COLUMNS)) for o in outcome_rows):
            return None
        if sport_values is not None and not _is_value_tuple(
            sport_values, len(SPORT_COLUMNS)
        ):
            return None
    return rows


def _build_snapshots_from_rows(rows: list[Any]) -> list[FuturesMarketSnapshot]:
    return [
        FuturesMarketSnapshot(
            market_values,
            [FuturesOutcomeSnapshot(o) for o in outcome_rows],
            SportSnapshot(sport_values) if sport_values is not None else None,
        )
        for market_values, outcome_rows, sport_values in rows
    ]


def try_from_plain(payload: Any) -> list[FuturesMarketSnapshot] | None:
    """Validate and rebuild snapshots in one pass, or return ``None`` if invalid."""
    rows = _validated_rows(payload)
    if rows is None:
        return None
    return _build_snapshots_from_rows(rows)


def from_plain(payload: Any) -> list[FuturesMarketSnapshot]:
    """Rebuild snapshots from the artifact `to_plain` produced.

    Returns `[]` for anything that is not a fully well-formed payload of this
    schema version — a shape the caller must treat as "build it yourself", never
    as "there are no candidate markets". The caller checks
    `is_snapshot_payload` before deciding; this function refuses rather than
    guesses, and the two now share `_validated_rows` so the check the caller
    makes is the check this function makes.
    """
    rows = _validated_rows(payload)
    if rows is None:
        return []
    return _build_snapshots_from_rows(rows)


def is_snapshot_payload(payload: Any) -> bool:
    """Whether `payload` is a well-formed artifact of the CURRENT schema.

    "Well-formed" means every row too, not merely the envelope — see
    `_validated_rows`. `True` here is the caller's licence to use the decoded
    pool as the answer, so it has to mean the decode will be complete.
    """
    return _validated_rows(payload) is not None


__all__ = [
    "MARKET_COLUMNS",
    "DERIVED_MARKET_COLUMNS",
    "MARKET_ROW_COLUMNS",
    "OUTCOME_COLUMNS",
    "DERIVED_OUTCOME_COLUMNS",
    "OUTCOME_ROW_COLUMNS",
    "SPORT_COLUMNS",
    "SNAPSHOT_SCHEMA_VERSION",
    "FuturesMarketSnapshot",
    "FuturesOutcomeSnapshot",
    "SportSnapshot",
    "market_load_options",
    "DATED_BASIS_METADATA_KEY",
    "DATED_BASIS_WINDOW_HOURS",
    "DATED_BASIS_MIN_AGE_HOURS",
    "DATED_BASIS_ELIGIBILITY_METADATA_KEY",
    "DATED_BASIS_PRICED_LEG",
    "dated_movement_basis",
    "dated_basis_admits_zero",
    "read_dated_basis_entry",
    "dated_movement_points",
    "DATAGOLF_MARKET_SOURCE",
    "reader_change_24h",
    "opening_baseline_stamp",
    "price_poll_stamp",
    "displayed_price_stamp",
    "outcome_prints_a_price",
    "concept_card_leg_count",
    "concept_price_observed_at_iso",
    "to_plain",
    "try_from_plain",
    "from_plain",
    "is_snapshot_payload",
]
