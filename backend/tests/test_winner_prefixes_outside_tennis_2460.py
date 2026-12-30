"""#2460 — cricket and darts match winners reach the blend, and a registered
``…match`` / ``…fight`` prefix can no longer be left out in silence.

THE BUG THIS CLASS EXISTS TO CATCH. `feeds_win_prob_blend` is an allowlist, and
an allowlist fails by saying nothing: a sport whose winner ticker is not on it
is not refused loudly, its match page just carries one source fewer. Combat was
the first sport found that way (#1024), tennis the second and third (Q501,
#10507), and each repair added the entries in front of it and stopped. Cricket
and darts spell the winner ``…match`` exactly as tennis does and were still out.

TWO HALVES, AND THE SECOND IS THE ONE THAT ENDS THE SERIES:

  * the verified two-sided winners are admitted — `OTHER_MATCH_WINNER_PREFIXES`.
    The venue read that verified each one is recorded beside that set in
    `app/utils/prediction_market_matching.py`, not repeated here;
  * every prefix in this repo's Kalshi series registry that ends in ``match`` or
    ``fight`` must be DECIDED — a declared winner line, or named in
    `MATCH_OR_FIGHT_PREFIXES_KEPT_OUT_OF_THE_BLEND` with its reason. A new one
    that is on neither list fails here, on the pull request that registers it.

WHY NOT ``endswith("match")``. Three kinds of series end in it without being a
two-sided winner: the tennis exact score (a prop), rugby (the venue lists a
``-TIE`` leg beside the two clubs) and every series nobody has read yet.
`TestTheLinesKeptOutStayOut` is the half of this file that fails on the suffix.

Every team, player and ticker below is invented.
"""

import pytest

import app.tasks.backfill_winners as bw
from app.tasks.live_blend_refresh import LiveBlendRefresher
from app.utils.live_blend import MarketOutcomes, compute_source_home_probability
from app.utils.prediction_market_matching import (
    COMBAT_FIGHT_WINNER_PREFIXES,
    MATCH_OR_FIGHT_PREFIXES_KEPT_OUT_OF_THE_BLEND,
    OTHER_MATCH_WINNER_PREFIXES,
    TENNIS_MATCH_WINNER_PREFIXES,
    feeds_win_prob_blend,
)

SUFFIXES = ("match", "fight")
ENUMERATED_WINNERS = (
    COMBAT_FIGHT_WINNER_PREFIXES
    | TENNIS_MATCH_WINNER_PREFIXES
    | OTHER_MATCH_WINNER_PREFIXES
)


class _Outcome:
    def __init__(self, name, prob, rank=None):
        self.name = name
        self.current_probability = prob
        self.current_yes_bid = None
        self.current_yes_ask = None
        self.rank = rank


class _Market:
    def __init__(self, id, external_id, name, source="kalshi"):
        self.id = id
        self.source = source
        self.external_id = external_id
        self.name = name


def _group(ticker, home, away, home_price):
    """One linked Kalshi market carrying one leg per side."""
    return [
        MarketOutcomes(
            _Market(1, ticker, f"{home} vs {away}"),
            [_Outcome(home, home_price), _Outcome(away, round(1.0 - home_price, 4))],
        )
    ]


#: (ticker, home side, away side, Kalshi's price for the home side).
ADMITTED_SPECIMENS = [
    ("KXT20MATCH-20JAN050130HARVAL", "Harbour City", "Valley Stars", 0.62),
    ("KXWT20MATCH-20JAN052000LAKRIV", "Lakeside Women", "Riverton Women", 0.55),
    ("KXODIMATCH-20JAN052230NORSOU", "Northfield", "Southport", 0.41),
    ("KXWODIMATCH-20JAN062230EASWES", "Eastvale Women", "Westbrook Women", 0.47),
    ("KXDARTSMATCH-20JAN050740AVERBQUI", "Ada Vernon", "Bo Quill", 0.84),
]


class TestVerifiedMatchWinnersAreAdmitted:
    """The five series read at the venue as one leg per side feed the blend."""

    @pytest.mark.parametrize("ticker", [row[0] for row in ADMITTED_SPECIMENS])
    def test_the_match_winner_feeds_the_blend(self, ticker):
        assert feeds_win_prob_blend(ticker) is True
        # The per-side leg ticker and a lower-cased ticker are the same line.
        assert feeds_win_prob_blend(f"{ticker}-HAR") is True
        assert feeds_win_prob_blend(ticker.lower()) is True

    @pytest.mark.parametrize("ticker,home,away,price", ADMITTED_SPECIMENS)
    def test_the_linked_market_now_produces_a_reading(self, ticker, home, away, price):
        """The gate was the only thing in the way: same rows, a number comes out."""
        reading = compute_source_home_probability(
            _group(ticker, home, away, price), home, away
        )
        assert reading is not None, f"{ticker} is linked and priced and says nothing"
        assert reading.market.external_id == ticker
        assert reading.outcome.name == home
        assert reading.home_probability == pytest.approx(price)

    @pytest.mark.parametrize("ticker,home,away,price", ADMITTED_SPECIMENS)
    def test_orientation_follows_the_event_not_the_outcome_order(
        self, ticker, home, away, price
    ):
        """Swap which side the event calls home and the number swaps with it."""
        reading = compute_source_home_probability(
            _group(ticker, home, away, price), away, home
        )
        assert reading is not None
        assert reading.outcome.name == away
        assert reading.home_probability == pytest.approx(1.0 - price)


class TestTheLinesKeptOutStayOut:
    """The half of this file that fails a naive ``endswith("match")``."""

    @pytest.mark.parametrize(
        "prefix", sorted(MATCH_OR_FIGHT_PREFIXES_KEPT_OUT_OF_THE_BLEND)
    )
    def test_a_kept_out_prefix_does_not_feed_the_blend(self, prefix):
        assert feeds_win_prob_blend(f"{prefix.upper()}-20JAN05AAABBB") is False

    @pytest.mark.parametrize(
        "ticker,why",
        [
            ("KXRUGBYFRA14MATCH-20JAN05OAKELM", "three-way: the venue lists a TIE leg"),
            ("KXRUGBYNRLMATCH-20JAN05REDBLU", "not verified: no markets to read"),
            ("KXBOXINGFIGHT-20JAN05STOFEN", "not verified: no markets to read"),
            ("KXATPEXACTMATCH-20JAN05ALPBET", "prop: the exact set score"),
        ],
    )
    def test_a_kept_out_series_writes_nothing_even_when_its_names_resolve(
        self, ticker, why
    ):
        """These carry the same two names a winner line would, so the resolver
        would happily read them. The gate is what keeps them silent."""
        group = _group(ticker, "Oakmont", "Elmwood", 0.47)
        assert compute_source_home_probability(group, "Oakmont", "Elmwood") is None, why

    @pytest.mark.parametrize(
        "ticker",
        [
            "KXT20-20SEASON",
            "KXT20MATCHTOSS-20JAN050130HARVAL",
            "KXWT20TOTAL-20JAN052000LAKRIV",
            "KXODIMATCHRUNS-20JAN052230NORSOU",
            "KXDARTS-20WORLDS",
            "KXDARTSMATCH180S-20JAN050740AVERBQUI",
        ],
    )
    def test_admitting_a_winner_admits_nothing_that_shares_its_family_name(
        self, ticker
    ):
        """The prefix is matched WHOLE. These invented neighbours share a stem
        with an admitted series and are not its winner line."""
        assert feeds_win_prob_blend(ticker) is False

    def test_the_suffix_alone_would_admit_what_this_keeps_out(self):
        """Pins WHY the set is enumerated: a three-way series ends in ``match``."""
        assert "kxrugbyfra14match".endswith("match")
        assert feeds_win_prob_blend("KXRUGBYFRA14MATCH-20JAN05OAKELM") is False


class TestExistingAdmissionsSurvive:
    """The allowlist grew; it did not change shape."""

    @pytest.mark.parametrize(
        "ticker",
        [
            "KXMLBGAME-X",
            "KXNBAGAME-X",
            "KXUFCFIGHT-X",
            "KXBOXING-X",
            "KXATPMATCH-X",
            "KXWTADOUBLES-X",
            "KXITFMATCH-X",
        ],
    )
    def test_previously_admitted_still_admitted(self, ticker):
        assert feeds_win_prob_blend(ticker) is True

    @pytest.mark.parametrize("ticker", ["KXATPGAME-X", "KXWTAGAME-X"])
    def test_the_two_tennis_game_series_stay_admitted(self, ticker):
        """#2460 asked for these out, reading "game" as one game inside a set.
        The venue titles the two series "ATP Tennis Winner" and "WTA Tennis
        Winner" on its public API, so they are the match winner and stay in."""
        assert feeds_win_prob_blend(ticker) is True

    @pytest.mark.parametrize(
        "ticker",
        [
            "KXNFLSPREAD-X",
            "KXUFCROUNDS-X",
            "KXATPSETWINNER-X",
            "KXITFDOUBLES-X",
            "KXSOMETHINGNEW-X",
            "",
            None,
        ],
    )
    def test_previously_excluded_still_excluded(self, ticker):
        assert feeds_win_prob_blend(ticker) is False


def _registered_prefixes() -> set[str]:
    """Every Kalshi series prefix this repo registers by name.

    The two ticker maps and the display-label map in `sport_keys`, plus the
    rescue list of series the poller fetches by name. Imported, not scraped, so
    commenting a registry out empties this set and the red arm below notices.
    """
    from app.services.kalshi_api import _RESCUE_SERIES_TICKERS
    from app.utils.sport_keys import (
        KALSHI_FUTURES_TICKER_TO_SPORT_KEY,
        KALSHI_TICKER_TO_DISPLAY_LABEL,
        KALSHI_TICKER_TO_SPORT_KEY,
    )

    return {
        prefix.lower()
        for registry in (
            KALSHI_TICKER_TO_SPORT_KEY,
            KALSHI_FUTURES_TICKER_TO_SPORT_KEY,
            KALSHI_TICKER_TO_DISPLAY_LABEL,
            _RESCUE_SERIES_TICKERS,
        )
        for prefix in registry
    }


def _undecided(prefixes) -> list[str]:
    """``…match`` / ``…fight`` prefixes that are neither a winner nor kept out."""
    return sorted(
        prefix
        for prefix in prefixes
        if prefix.endswith(SUFFIXES)
        and not feeds_win_prob_blend(f"{prefix}-x")
        and prefix not in MATCH_OR_FIGHT_PREFIXES_KEPT_OUT_OF_THE_BLEND
    )


class TestEveryRegisteredMatchOrFightPrefixIsDecided:
    """The completeness guard: registering a series can not skip the decision."""

    def test_every_registered_match_or_fight_prefix_is_a_winner_or_is_kept_out(self):
        undecided = _undecided(_registered_prefixes())
        assert undecided == [], (
            f"{undecided} end in 'match' or 'fight' and are registered, but "
            "feeds_win_prob_blend does not admit them and they are not named in "
            "MATCH_OR_FIGHT_PREFIXES_KEPT_OUT_OF_THE_BLEND. Read the series' "
            "markets at the venue: one leg per side goes in a winner set, "
            "anything else (or anything unread) is named in the kept-out set "
            "with its reason. Both live in app/utils/prediction_market_matching.py."
        )

    def test_the_guard_is_looking_at_the_real_registry(self):
        """Not vacuous: the population holds winners AND kept-out prefixes."""
        population = {p for p in _registered_prefixes() if p.endswith(SUFFIXES)}
        assert {"kxatpmatch", "kxufcfight"} <= population
        assert {"kxatpexactmatch", "kxboxingfight"} <= population
        assert population & MATCH_OR_FIGHT_PREFIXES_KEPT_OUT_OF_THE_BLEND
        assert any(feeds_win_prob_blend(f"{p}-x") for p in population)

    def test_a_new_unlisted_prefix_fails_the_guard(self):
        """Red arm: the next sport's series is caught the day it is registered."""
        with_new = _registered_prefixes() | {"kxinventedmatch", "kxinventedfight"}
        assert _undecided(with_new) == ["kxinventedfight", "kxinventedmatch"]
        # A prefix with neither suffix is not this guard's business.
        assert _undecided({"kxinventedspread", "kxinventedgame"}) == []

    def test_no_prefix_is_on_both_lists(self):
        assert not ENUMERATED_WINNERS & MATCH_OR_FIGHT_PREFIXES_KEPT_OUT_OF_THE_BLEND
        for prefix in MATCH_OR_FIGHT_PREFIXES_KEPT_OUT_OF_THE_BLEND:
            assert not feeds_win_prob_blend(f"{prefix}-x"), prefix

    def test_both_lists_hold_only_what_their_names_say(self):
        """A prefix with another suffix has no business on either list, and a
        winner that ended in ``game`` would not need to be enumerated at all."""
        assert all(p.endswith("match") for p in OTHER_MATCH_WINNER_PREFIXES)
        assert all(
            p.endswith(SUFFIXES) for p in MATCH_OR_FIGHT_PREFIXES_KEPT_OUT_OF_THE_BLEND
        )


class TestTheOtherReadersOfTheVocabularyFollow:
    """Two more places ask "is this the contest winner?" and must not disagree."""

    @pytest.mark.asyncio
    async def test_the_live_refreshers_sql_binds_every_enumerated_winner_prefix(self):
        """`LiveBlendRefresher._read_groups` restates the gate in SQL. A prefix
        the gate admits and that statement omits would be linked, priced and
        never read on the live path — so the bound list is compared whole."""
        import tests.test_live_blend_read_footprint as rig

        winner = rig.market(1)
        session = rig.ReadSession([rig.event()], [winner], rig.outcomes(winner))
        await LiveBlendRefresher("kalshi")._read_groups(session, [1])

        bound = [
            set(value)
            for value in session.statements[0].compile().params.values()
            if isinstance(value, (list, tuple))
            and value
            and all(isinstance(item, str) for item in value)
        ]
        assert set(ENUMERATED_WINNERS) in bound, (
            "the refresher's Kalshi read does not bind the same enumerated "
            "winner prefixes feeds_win_prob_blend admits"
        )

    def test_every_new_winner_is_score_gradeable_too(self):
        assert OTHER_MATCH_WINNER_PREFIXES <= bw._CANONICAL_WINNER_FAMILIES
        for prefix in sorted(OTHER_MATCH_WINNER_PREFIXES):
            ticker = f"{prefix.upper()}-20JAN05AAABBB"
            assert feeds_win_prob_blend(ticker)
            assert bw._score_gradeable_family(ticker), ticker
