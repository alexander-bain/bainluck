"""
SQLAlchemy database models.
"""

from datetime import date, datetime
from typing import Optional
from uuid import UUID

from sqlalchemy import (
    DDL,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    LargeBinary,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy import event as sa_event
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.services.database import Base
from app.utils import wps_revision as _wps_revision

# The one runtime allowlist for `discover_interactions.provenance`, imported
# rather than re-spelled: a second copy of this tuple is how the enum and its
# values drifted apart the first time. `app.utils.discover_provenance` imports
# nothing, so this cannot create a cycle.
from app.utils.discover_provenance import PROVENANCE_VALUES


class Sport(Base):
    """Sports we track (NBA, NFL, etc.)."""

    __tablename__ = "sports"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    group: Mapped[Optional[str]] = mapped_column(String(50))
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    # Relationships
    teams: Mapped[list["Team"]] = relationship(back_populates="sport")
    events: Mapped[list["Event"]] = relationship(back_populates="sport")


class Team(Base):
    """Teams or players."""

    __tablename__ = "teams"

    id: Mapped[int] = mapped_column(primary_key=True)
    sport_id: Mapped[int] = mapped_column(ForeignKey("sports.id"))
    external_id: Mapped[Optional[str]] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[Optional[str]] = mapped_column(String(200), unique=True, index=True)
    abbreviation: Mapped[Optional[str]] = mapped_column(String(20))
    logo_url: Mapped[Optional[str]] = mapped_column(Text)

    # ESPN enrichment fields
    espn_id: Mapped[Optional[str]] = mapped_column(String(50), index=True)
    primary_color: Mapped[Optional[str]] = mapped_column(
        String(7)
    )  # Hex color e.g. #552583
    secondary_color: Mapped[Optional[str]] = mapped_column(String(7))
    logo_url_small: Mapped[Optional[str]] = mapped_column(String(512))
    logo_url_large: Mapped[Optional[str]] = mapped_column(String(512))
    alternate_names: Mapped[Optional[dict]] = mapped_column(
        JSONB
    )  # ["Lakers", "LA Lakers"]
    current_record: Mapped[Optional[str]] = mapped_column(String(20))  # "34-18"
    location: Mapped[Optional[str]] = mapped_column(
        String(100)
    )  # ESPN "location" field (city/region/school)
    roster_players: Mapped[Optional[dict]] = mapped_column(
        JSONB
    )  # ["Jayson Tatum", "Jaylen Brown", ...]

    # StatPal enrichment
    statpal_team_id: Mapped[Optional[str]] = mapped_column(String(100), index=True)
    standings_data: Mapped[Optional[dict]] = mapped_column(JSONB)
    standings_updated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True)
    )
    season_stats: Mapped[Optional[dict]] = mapped_column(JSONB)
    season_stats_updated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True)
    )

    # Relationships
    sport: Mapped["Sport"] = relationship(back_populates="teams")
    home_events: Mapped[list["Event"]] = relationship(
        back_populates="home_team", foreign_keys="Event.home_team_id"
    )
    away_events: Mapped[list["Event"]] = relationship(
        back_populates="away_team", foreign_keys="Event.away_team_id"
    )
    favorited_by: Mapped[list["UserFavorite"]] = relationship(back_populates="team")


class Event(Base):
    """Individual games/matches."""

    __tablename__ = "events"

    # ONE GAME, ONE AUTHORITY ID (#2693). `espn_id` is declared WITHOUT
    # `index=True` because its index is not the ordinary one: the
    # `uq_event_espn_id` migration replaces the loose `ix_events_espn_id` with a
    # PARTIAL UNIQUE index, and the model has to say so or the first
    # `--autogenerate` after that lands emits a revision that drops the unique
    # index and re-adds the loose one — quietly undoing the invariant.
    #
    # Partial (`WHERE espn_id IS NOT NULL`) because a row need not have an
    # authority id; it may not SHARE one. 228,451 of 236,786 production rows
    # carry none, and Postgres keeps NULLs distinct in a unique index anyway.
    __table_args__ = (
        Index(
            "uq_events_espn_id",
            "espn_id",
            unique=True,
            postgresql_where=text("espn_id IS NOT NULL"),
            sqlite_where=text("espn_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    sport_id: Mapped[int] = mapped_column(ForeignKey("sports.id"), index=True)
    external_id: Mapped[Optional[str]] = mapped_column(String(100), unique=True)
    home_team_id: Mapped[Optional[int]] = mapped_column(ForeignKey("teams.id"))
    away_team_id: Mapped[Optional[int]] = mapped_column(ForeignKey("teams.id"))

    # For quick lookups before team records exist
    home_team_name: Mapped[str] = mapped_column(String(200))
    away_team_name: Mapped[str] = mapped_column(String(200))

    commence_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    status: Mapped[str] = mapped_column(String(20), default="scheduled", index=True)

    home_score: Mapped[Optional[int]] = mapped_column(Integer)
    away_score: Mapped[Optional[int]] = mapped_column(Integer)

    # WHEN THE SCORE ABOVE WAS OBSERVED, AND BY WHOM (#4571).
    #
    # Every PRICE on an event payload knows its own age —
    # `win_probability_sources[*].updated_at` — and the score, the number the
    # reader actually looks at, knew nothing. Measured 2026-09-09 on the NFL
    # opener (event 14780138, live): four fresh price stamps beside a bare
    # `home_score = 0`. ESPN's own scoreboard read `14:48 Q2` against our
    # `15:00 Q2`, so the score was ~12s behind — correct that night, and
    # unknowable from the payload on any other one.
    #
    # STAMPED ON OBSERVATION, NOT ON CHANGE, and that is the whole point. The
    # row that most needs an age is the 0-0 game the writer agrees with, which
    # produces no change at all; a stamp gated on `!=` would leave exactly the
    # issue's own specimen null all night. Same reasoning as the tennis games
    # line (`espn_sync`, live/073), which is unconditional for the same reason.
    #
    # `score_source` names the writer, so a regression is attributable from a
    # query instead of a log stakeout (#4576: 172 non-monotonic transitions on
    # 78 events in 24h, with no way to say which of two writers wrote the stale
    # number). See `app/utils/score_observation.py` — the one decision site.
    score_source: Mapped[Optional[str]] = mapped_column(String(20))
    score_observed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True)
    )

    # Opening odds (set once when first odds received, never updated)
    # Used to detect favorite switches, score swings, etc.
    opening_home_probability: Mapped[Optional[float]] = mapped_column(Numeric(5, 4))
    opening_away_probability: Mapped[Optional[float]] = mapped_column(Numeric(5, 4))
    opening_home_spread: Mapped[Optional[float]] = mapped_column(Numeric(4, 1))
    opening_over_under: Mapped[Optional[float]] = mapped_column(Numeric(5, 1))
    opening_favorite: Mapped[Optional[str]] = mapped_column(
        String(10)
    )  # 'home', 'away', 'even'

    # Closing line (last odds before commence_time, pre-computed by backfill)
    closing_home_probability: Mapped[Optional[float]] = mapped_column(Numeric(5, 4))
    closing_away_probability: Mapped[Optional[float]] = mapped_column(Numeric(5, 4))
    closing_home_spread: Mapped[Optional[float]] = mapped_column(Numeric(4, 1))
    closing_home_spread_odds: Mapped[Optional[int]] = mapped_column(Integer)
    closing_away_spread_odds: Mapped[Optional[int]] = mapped_column(Integer)
    closing_over_under: Mapped[Optional[float]] = mapped_column(Numeric(5, 1))
    closing_over_odds: Mapped[Optional[int]] = mapped_column(Integer)
    closing_under_odds: Mapped[Optional[int]] = mapped_column(Integer)

    # Excitement Index (EI) — standard GEI: cumulative probability travel distance
    raw_ei: Mapped[Optional[float]] = mapped_column(Numeric(6, 4))
    ei_metadata: Mapped[Optional[str]] = mapped_column(
        Text
    )  # JSON: {raw_ei, lead_changes, comeback_factor}
    ei_computed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    # LLM metadata enrichment
    llm_gender: Mapped[Optional[str]] = mapped_column(
        String(20)
    )  # men/women/mixed/unknown
    llm_level: Mapped[Optional[str]] = mapped_column(
        String(20)
    )  # professional/college/amateur/youth
    llm_league: Mapped[Optional[str]] = mapped_column(String(50))  # NFL/NCAAF/NBA/etc
    llm_importance: Mapped[Optional[str]] = mapped_column(
        String(30)
    )  # playoff/championship/regular_season

    # Normalized team names for better matching (ESPN, search, etc.)
    home_team_normalized: Mapped[Optional[str]] = mapped_column(
        String(200)
    )  # Full canonical name
    away_team_normalized: Mapped[Optional[str]] = mapped_column(String(200))
    home_team_alt_names: Mapped[Optional[list]] = mapped_column(
        JSONB
    )  # ["Lakers", "LA Lakers", etc.]
    away_team_alt_names: Mapped[Optional[list]] = mapped_column(JSONB)

    # ESPN enrichment
    espn_id: Mapped[Optional[str]] = mapped_column(String(50))
    venue_id: Mapped[Optional[int]] = mapped_column(ForeignKey("venues.id"))
    broadcast_info: Mapped[Optional[str]] = mapped_column(String(255))  # "ESPN, ESPN+"
    game_clock: Mapped[Optional[str]] = mapped_column(String(20))  # "4:32"
    period: Mapped[Optional[str]] = mapped_column(
        String(100)
    )  # "Q4", "2nd Half", "OT", or schedule info
    espn_win_prob_home: Mapped[Optional[float]] = mapped_column(
        Numeric(5, 4)
    )  # ESPN's model
    win_probability_sources: Mapped[Optional[dict]] = mapped_column(
        JSONB
    )  # {"espn": 0.65, "betting": 0.60}
    # #9051: bumped by the database, never by a writer, whenever the bag above
    # changes (`app/utils/wps_revision.py`). Commit-ordered per row, so a client
    # can order two folds without trusting a quote clock. `server_default`, not
    # `default=`: raw INSERTs in the real-Postgres gates must store what
    # production stores.
    win_probability_sources_rev: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0")
    )

    # StatPal enrichment
    statpal_fixture_id: Mapped[Optional[str]] = mapped_column(String(100), index=True)
    statpal_end_time: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True)
    )
    commence_time_source: Mapped[Optional[str]] = mapped_column(
        String(20)
    )  # 'odds_api', 'espn', 'statpal'

    # Authoritative game end time — set when any source confirms the game is over.
    # Sources (in priority): statpal_end_time > ESPN "post"/"final" > Odds API completed > staleness.
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    # ESPN box score data (populated after game completion)
    box_score_data: Mapped[Optional[dict]] = mapped_column(JSONB)

    # Taxonomy tags (namespaced, e.g., ["sport:basketball", "tier:1", "signal:upset"])
    event_tags: Mapped[Optional[list]] = mapped_column(JSONB, server_default="[]")

    # March Madness / NCAA tournament fields (nullable — only set for tournament games)
    tournament_seed_home: Mapped[Optional[int]] = mapped_column()
    tournament_seed_away: Mapped[Optional[int]] = mapped_column()
    tournament_region: Mapped[Optional[str]] = mapped_column(
        String(30)
    )  # "East", "West", "Midwest", "South"
    tournament_round: Mapped[Optional[str]] = mapped_column(
        String(30)
    )  # "First Four", "Round of 64", etc.
    tournament_type: Mapped[Optional[str]] = mapped_column(
        String(10)
    )  # "mens" or "womens"
    is_tournament_game: Mapped[Optional[bool]] = mapped_column(default=False)

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    # Relationships
    sport: Mapped["Sport"] = relationship(back_populates="events")
    home_team: Mapped[Optional["Team"]] = relationship(
        back_populates="home_events", foreign_keys=[home_team_id]
    )
    away_team: Mapped[Optional["Team"]] = relationship(
        back_populates="away_events", foreign_keys=[away_team_id]
    )
    venue: Mapped[Optional["Venue"]] = relationship(back_populates="events")
    odds_snapshots: Mapped[list["OddsSnapshot"]] = relationship(back_populates="event")
    espn_snapshots: Mapped[list["ESPNSnapshot"]] = relationship(
        back_populates="event", cascade="all, delete-orphan"
    )
    scoring_plays: Mapped[list["ScoringPlay"]] = relationship(
        back_populates="event", cascade="all, delete-orphan"
    )


# #9051: the revision trigger is part of the table. `create_all` on Postgres (every
# real-Postgres gate) installs the same statements the migration runs, so no gate
# tests a table production does not have. SQLite has no plpgsql and skips it.
sa_event.listen(
    Event.__table__,
    "after_create",
    DDL(_wps_revision.CREATE_FUNCTION_SQL).execute_if(dialect="postgresql"),
)
sa_event.listen(
    Event.__table__,
    "after_create",
    DDL(_wps_revision.CREATE_TRIGGER_SQL).execute_if(dialect="postgresql"),
)


class ScoringPlay(Base):
    """Individual scoring plays from StatPal/ESPN for live games.

    Persistent, queryable play-by-play history. Used to correlate specific plays
    with odds movements for line-movement explanations ("Tatum three-pointer
    capped a 12-0 run — odds jumped 9%").

    Replaces the ephemeral "last 10 plays" JSONB pattern with full game history.
    """

    __tablename__ = "scoring_plays"

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"), index=True)
    source: Mapped[str] = mapped_column(String(20))  # "statpal" or "espn"

    # Game context
    period: Mapped[Optional[str]] = mapped_column(
        String(30)
    )  # "Q1", "1st Half", "Inning 5"
    game_clock: Mapped[Optional[str]] = mapped_column(String(20))  # "4:32", "02:15"

    # Play description
    description: Mapped[str] = mapped_column(Text)
    play_type: Mapped[Optional[str]] = mapped_column(
        String(50)
    )  # "field_goal", "turnover"
    team_name: Mapped[Optional[str]] = mapped_column(String(100))
    player_name: Mapped[Optional[str]] = mapped_column(String(100))

    # Score at time of play
    home_score: Mapped[Optional[int]] = mapped_column(Integer)
    away_score: Mapped[Optional[int]] = mapped_column(Integer)

    # Timestamps
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    # Relationship
    event: Mapped["Event"] = relationship(back_populates="scoring_plays")


class GameMoment(Base):
    """A key in-game moment: a real-world event (score/home run/goal…) joined to a
    win-probability delta, carrying a confidence from the #871 explainability gate.

    THE MOMENTS ENGINE (#1168): an offline, per-event join detects prob deltas in a
    tracked WP series and attaches the nearest causal event within a window. Rows
    are precomputed and stored here (never computed at render); the event-history
    payload surfaces the confident subset as ``moments:[{ts,label,confidence}]``.
    MLB first — its scoring plays plus the MLB Stats API's per-play win probability
    let the join be validated against the source's own attribution.
    """

    __tablename__ = "game_moments"

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), index=True
    )
    # Wall-clock time of the moment, for chart placement. Nullable when only
    # game-state (inning/score) is known and no snapshot timestamp matched.
    ts: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)

    # Real-world EVENT stream
    moment_type: Mapped[str] = mapped_column(String(30))  # score/home_run/goal/…
    description: Mapped[str] = mapped_column(Text)
    actor_team: Mapped[Optional[str]] = mapped_column(String(100))
    actor_player: Mapped[Optional[str]] = mapped_column(String(100))
    period: Mapped[Optional[str]] = mapped_column(String(30))  # "Inning 5 (Top)"
    home_score: Mapped[Optional[int]] = mapped_column(Integer)
    away_score: Mapped[Optional[int]] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(20))  # "espn"/"mlb"/"statpal"

    # The JOIN result (#871 gate) — null until a cause attaches; the history payload
    # only surfaces rows above the confidence gate.
    prob_delta: Mapped[Optional[float]] = mapped_column(Numeric(5, 4))
    confidence: Mapped[Optional[float]] = mapped_column(Numeric(4, 3))
    label: Mapped[Optional[str]] = mapped_column(String(200))

    # Event-scoped idempotent upsert key — dedups re-runs of the offline join.
    dedupe_key: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    event: Mapped["Event"] = relationship()

    __table_args__ = (
        UniqueConstraint("event_id", "dedupe_key", name="uq_game_moment_event_key"),
        Index("ix_game_moments_event_conf", "event_id", "confidence"),
    )


class OddsSnapshot(Base):
    """Raw odds readings (high frequency, pruned after aggregation)."""

    __tablename__ = "odds_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"), index=True)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    bookmaker: Mapped[str] = mapped_column(String(50))

    # Moneyline
    home_moneyline: Mapped[Optional[int]] = mapped_column(Integer)
    away_moneyline: Mapped[Optional[int]] = mapped_column(Integer)

    # Spread
    home_spread: Mapped[Optional[float]] = mapped_column(Numeric(4, 1))
    home_spread_odds: Mapped[Optional[int]] = mapped_column(Integer)
    away_spread_odds: Mapped[Optional[int]] = mapped_column(Integer)

    # Totals
    over_under: Mapped[Optional[float]] = mapped_column(Numeric(5, 1))
    over_odds: Mapped[Optional[int]] = mapped_column(Integer)
    under_odds: Mapped[Optional[int]] = mapped_column(Integer)

    # Calculated fields (denormalized for query speed)
    home_win_probability: Mapped[Optional[float]] = mapped_column(Numeric(5, 4))
    away_win_probability: Mapped[Optional[float]] = mapped_column(Numeric(5, 4))
    projected_home_score: Mapped[Optional[float]] = mapped_column(Numeric(5, 1))
    projected_away_score: Mapped[Optional[float]] = mapped_column(Numeric(5, 1))

    # Deduplication fields
    # reading_count: how many times we polled and saw this exact same value
    # valid_until: last time we confirmed this value (for charting continuity)
    reading_count: Mapped[int] = mapped_column(Integer, default=1)
    valid_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    # Relationships
    event: Mapped["Event"] = relationship(back_populates="odds_snapshots")


class OddsAggregated(Base):
    """Aggregated odds history (permanent storage)."""

    __tablename__ = "odds_aggregated"

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"), index=True)
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    avg_home_win_prob: Mapped[Optional[float]] = mapped_column(Numeric(5, 4))
    min_home_win_prob: Mapped[Optional[float]] = mapped_column(Numeric(5, 4))
    max_home_win_prob: Mapped[Optional[float]] = mapped_column(Numeric(5, 4))

    avg_projected_total: Mapped[Optional[float]] = mapped_column(Numeric(5, 1))
    snapshot_count: Mapped[int] = mapped_column(Integer, default=0)

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("event_id", "period_start", name="uq_event_period"),
    )


class ESPNSnapshot(Base):
    """ESPN win probability history (captured every 60 seconds during live games)."""

    __tablename__ = "espn_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), index=True
    )
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    # Win probability from ESPN's model
    home_win_probability: Mapped[Optional[float]] = mapped_column(Numeric(5, 4))
    away_win_probability: Mapped[Optional[float]] = mapped_column(Numeric(5, 4))

    # Game state at capture time
    home_score: Mapped[Optional[int]] = mapped_column(Integer)
    away_score: Mapped[Optional[int]] = mapped_column(Integer)
    game_clock: Mapped[Optional[str]] = mapped_column(String(20))
    period: Mapped[Optional[str]] = mapped_column(String(100))

    # Relationships
    event: Mapped["Event"] = relationship(back_populates="espn_snapshots")


class WinProbSnapshot(Base):
    """Win probability history from any source (ESPN, statistical model, etc.)."""

    __tablename__ = "win_prob_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), index=True
    )
    source: Mapped[str] = mapped_column(
        String(30)
    )  # "espn", "stat_model", "kalshi", etc.
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    # Win probabilities
    home_win_probability: Mapped[Optional[float]] = mapped_column(Numeric(5, 4))
    away_win_probability: Mapped[Optional[float]] = mapped_column(Numeric(5, 4))
    draw_probability: Mapped[Optional[float]] = mapped_column(Numeric(5, 4))

    # Source-specific game state (clock, period, score, etc.)
    game_state: Mapped[Optional[dict]] = mapped_column(JSONB)

    # Deduplication (same pattern as OddsSnapshot)
    reading_count: Mapped[int] = mapped_column(Integer, default=1)
    valid_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    # Relationships
    event: Mapped["Event"] = relationship()

    __table_args__ = (
        # #10090: the chart writers' series lookups (newest row, and the row
        # before/after an observation) read one entry here instead of the
        # event's whole series. Built by hand with CREATE INDEX CONCURRENTLY
        # (attended, gotcha #31); no migration builds it.
        Index(
            "ix_winprob_event_source_captured", "event_id", "source", "captured_at"
        ),
    )


class OwedChartPoint(Base):
    """#11181: one committed live stamp's chart observation, owed until written.

    Chart custody is inserted in the stamp's transaction and deleted in the
    savepoint that writes ``win_prob_snapshots``; replay pays nothing twice.
    Those rows are never UPDATEd and exist only while the chart writer is
    behind. No foreign key: insertion takes no lock on an event or chart row.

    Source-scoped PM recovery also stores withdrawal and notification custody
    under ``polymarket_withdrawal`` and ``polymarket_withdrawal_publish``.
    The exact ``polymarket_withdrawal_owner`` source is different: one
    persistent coordination row (event_id/value 0, reading.owner token),
    updated when ownership is claimed and held FOR SHARE by withdrawal
    transactions. It is not unpaid work. Drain checks exclude that exact
    source; never delete it to force a zero count. PMWithdrawalDebt documents
    the claim, guard and recovery lifecycle.
    """

    __tablename__ = "owed_chart_points"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source: Mapped[str] = mapped_column(String(30), nullable=False)
    event_id: Mapped[int] = mapped_column(Integer, nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    #: Source-specific chart scalars, withdrawal custody, or ownership token.
    reading: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        # Source-scoped custody reads and persistent-owner lookup.
        Index("ix_owed_chart_points_source_id", "source", "id"),
        # #11676: per-event ACK settlement (source, event_id). Built by hand with
        # CREATE INDEX CONCURRENTLY (attended, gotcha #31); no migration builds it.
        Index("ix_owed_chart_points_source_event", "source", "event_id"),
    )


class ProbabilityPublication(Base):
    """#4971: one committed nonvenue publication of an event's source bag.

    Written inside the writing transaction by
    ``app/utils/probability_publication.py``, whose docstring is the contract:
    the final committed bag, its exact blend, the producer evidence, explicit
    coverage. Prospective only. Rows start when recording is switched on and
    imply nothing about history before that.
    """

    __tablename__ = "probability_publications"
    __table_args__ = (
        UniqueConstraint("event_id", "rev", name="uq_probability_publications_event_rev"),
        # #14074 / Decision 813: covering Index-Only Scan for
        # `/api/events/{id}/publications` (`WHERE event_id = :id ORDER BY rev`).
        # Built on production via detached `CREATE INDEX CONCURRENTLY` (gotcha #31);
        # declared here so future Alembic `--autogenerate` never drops it.
        Index(
            "ix_probability_publications_event_rev_cover",
            "event_id",
            "rev",
            postgresql_include=["recorded_at", "blend_probability"],
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # No foreign key, on purpose: the record of what was published outlives a
    # drained duplicate row, and creating the table takes no lock on `events`.
    event_id: Mapped[int] = mapped_column(Integer, nullable=False)
    # `events.win_probability_sources_rev` as COMMIT stored it: per-row commit order.
    rev: Mapped[int] = mapped_column(BigInteger, nullable=False)
    schema_version: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    sources: Mapped[dict] = mapped_column(JSONB, nullable=False)
    event_status: Mapped[Optional[str]] = mapped_column(String(20))
    blend_inputs: Mapped[dict] = mapped_column(JSONB, nullable=False)
    # NULL only when no source, ESPN or opening value yields a probability.
    blend_probability: Mapped[Optional[float]] = mapped_column(Float)
    blend_tier: Mapped[Optional[str]] = mapped_column(String(16))
    blend_method: Mapped[str] = mapped_column(String(80), nullable=False)
    source_clocks: Mapped[dict] = mapped_column(JSONB, nullable=False)
    removed_sources: Mapped[list] = mapped_column(JSONB, nullable=False)
    observations: Mapped[list] = mapped_column(JSONB, nullable=False)
    coverage: Mapped[str] = mapped_column(String(32), nullable=False)
    uncovered_keys: Mapped[list] = mapped_column(JSONB, nullable=False)
    unobserved_bumps: Mapped[int] = mapped_column(Integer, nullable=False)
    # NULL: the probe did not run. Only False establishes the committed baseline.
    prior_txn_row_write: Mapped[Optional[bool]] = mapped_column(Boolean)
    # The frame handed to fanout on this commit (not a receipt); NULL if none.
    queued_frame: Mapped[Optional[dict]] = mapped_column(JSONB)
    queued_frame_matches: Mapped[Optional[bool]] = mapped_column(Boolean)
    txn_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    # clock_timestamp() at INSERT, before COMMIT. Commit time is not recorded.
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)


class User(Base):
    """Users (optional auth for personalization)."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    firebase_uid: Mapped[Optional[str]] = mapped_column(String(128), unique=True)
    email: Mapped[Optional[str]] = mapped_column(String(255))
    display_name: Mapped[Optional[str]] = mapped_column(String(100))
    photo_url: Mapped[Optional[str]] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    # Email compliance (CAN-SPAM) — per-type opt-in, all default False
    # Shape: {"digest": false, "bug_updates": false, "market_alerts": false}
    email_preferences: Mapped[Optional[dict]] = mapped_column(
        JSONB, server_default="{}"
    )
    # Push notification preferences — per-type opt-in, all default True
    # Shape: {"daily_challenge": true, "big_moves": true}
    push_preferences: Mapped[Optional[dict]] = mapped_column(JSONB, server_default="{}")

    # HMAC-signed unsubscribe token — unique per user, generated on first email send
    unsubscribe_token: Mapped[Optional[str]] = mapped_column(
        String(255), unique=True, index=True
    )

    # #11996 (537: A): stored account privilege tier (reader | labeler | admin | owner).
    access_level: Mapped[str] = mapped_column(
        String(16), nullable=False, default="reader", server_default="reader"
    )
    # #14562 (604: A): optional owner-set category restriction list for a helper account.
    label_allowed_categories: Mapped[Optional[list[str]]] = mapped_column(
        JSONB, nullable=True
    )

    # #15370 (749: A): Sign in with Apple grant & retryable deletion state.
    # NULL apple_linked means the legacy login did not record its provider.
    apple_linked: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    apple_subject: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # One encrypted refresh grant per Apple client (native app or Services ID).
    apple_grants: Mapped[Optional[dict]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=True
    )
    deletion_retry_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        Index(
            "ix_users_pending_deletion",
            "deletion_retry_at",
            postgresql_where=text("deletion_retry_at IS NOT NULL"),
            sqlite_where=text("deletion_retry_at IS NOT NULL"),
        ),
    )

    # Relationships
    favorites: Mapped[list["UserFavorite"]] = relationship(back_populates="user")
    preferences: Mapped[Optional["UserPreference"]] = relationship(
        back_populates="user", uselist=False
    )
    pins: Mapped[list["UserPin"]] = relationship(back_populates="user")


class UserFavorite(Base):
    """User's team relationships (follow, local, alma_mater, rival)."""

    __tablename__ = "user_favorites"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))
    relation_type: Mapped[str] = mapped_column(
        String(20), default="follow"
    )  # follow, local, alma_mater, rival
    source: Mapped[str] = mapped_column(
        String(20), default="manual"
    )  # manual, onboarding, inferred
    weight: Mapped[float] = mapped_column(Numeric(3, 2), default=1.0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    __table_args__ = (
        UniqueConstraint(
            "user_id", "team_id", "relation_type", name="uq_user_team_relation"
        ),
    )

    # Relationships
    user: Mapped["User"] = relationship(back_populates="favorites")
    team: Mapped["Team"] = relationship(back_populates="favorited_by")


class UserPreference(Base):
    """User preferences from onboarding and settings."""

    __tablename__ = "user_preferences"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    home_location: Mapped[Optional[str]] = mapped_column(String(100))
    sport_affinities: Mapped[Optional[dict]] = mapped_column(JSONB, default=dict)
    onboarding_completed: Mapped[bool] = mapped_column(Boolean, default=False)
    onboarding_raw: Mapped[Optional[dict]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Relationships
    user: Mapped["User"] = relationship(back_populates="preferences")


class UserPin(Base):
    """User's pinned events and futures (replaces localStorage for authenticated users)."""

    __tablename__ = "user_pins"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    pin_type: Mapped[str] = mapped_column(
        String(20), nullable=False
    )  # 'event' or 'future'
    target_id: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("user_id", "pin_type", "target_id", name="uq_user_pin"),
    )

    # Relationships
    user: Mapped["User"] = relationship(back_populates="pins")


class Tournament(Base):
    """Tournaments and championships."""

    __tablename__ = "tournaments"

    id: Mapped[int] = mapped_column(primary_key=True)
    sport_id: Mapped[int] = mapped_column(ForeignKey("sports.id"))
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    year: Mapped[Optional[int]] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="active")

    # Relationships
    odds: Mapped[list["TournamentOdds"]] = relationship(back_populates="tournament")


class TournamentOdds(Base):
    """Odds for tournament/championship winners."""

    __tablename__ = "tournament_odds"

    id: Mapped[int] = mapped_column(primary_key=True)
    tournament_id: Mapped[int] = mapped_column(ForeignKey("tournaments.id"))
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    odds: Mapped[Optional[int]] = mapped_column(Integer)
    win_probability: Mapped[Optional[float]] = mapped_column(Numeric(5, 4))

    # Relationships
    tournament: Mapped["Tournament"] = relationship(back_populates="odds")


class ScoreSnapshot(Base):
    """Score history snapshots for live score progression tracking."""

    __tablename__ = "score_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"), index=True)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    home_score: Mapped[int] = mapped_column(Integer)
    away_score: Mapped[int] = mapped_column(Integer)

    # Relationships
    event: Mapped["Event"] = relationship()


class EIPercentile(Base):
    """Percentile thresholds for Excitement Index scoring."""

    __tablename__ = "ei_percentiles"

    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str] = mapped_column(
        String(50), nullable=False
    )  # 'global', 'basketball_nba', etc.
    percentile: Mapped[int] = mapped_column(Integer, nullable=False)  # 1-100
    raw_ei_threshold: Mapped[float] = mapped_column(
        Numeric(6, 4)
    )  # Raw EI value at this percentile
    sample_size: Mapped[int] = mapped_column(Integer)  # Number of events in this scope
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("scope", "percentile", name="uq_scope_percentile"),
    )


class Venue(Base):
    """Venue/arena information from ESPN."""

    __tablename__ = "venues"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    city: Mapped[Optional[str]] = mapped_column(String(100))
    state: Mapped[Optional[str]] = mapped_column(String(50))
    country: Mapped[Optional[str]] = mapped_column(String(50))
    capacity: Mapped[Optional[int]] = mapped_column(Integer)
    espn_id: Mapped[Optional[str]] = mapped_column(String(50), index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Relationships
    events: Mapped[list["Event"]] = relationship(back_populates="venue")


class FuturesMarket(Base):
    """A futures market (e.g., 'NBA Championship 2025-26', 'Super Bowl Winner')."""

    __tablename__ = "futures_markets"

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(
        String(50), nullable=False, index=True
    )  # 'odds_api', 'kalshi'
    external_id: Mapped[str] = mapped_column(
        String(200), nullable=False
    )  # sport_key or event_ticker
    sport_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sports.id"), index=True)
    event_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("events.id"), index=True
    )  # Game-level market → event link

    name: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    category: Mapped[str] = mapped_column(
        String(50), default="championship"
    )  # championship, mvp, division, prop
    llm_sport_category: Mapped[Optional[str]] = mapped_column(
        String(50)
    )  # LLM-assigned sport category
    market_tier: Mapped[Optional[int]] = mapped_column(
        Integer
    )  # 1=championship, 2=conference, 3=awards, 4=division, 5=props/other
    market_type: Mapped[Optional[str]] = mapped_column(
        String(30)
    )  # Market SHAPE (Queue #194): claim | quantity | duel | field |
    # container_member | unshaped. Assigned by app.utils.market_shape from
    # outcome structure + names + group membership (backfill_market_shapes task).
    # side_kind + shape metadata live in market_metadata["shape"].

    # LLM metadata enrichment
    llm_gender: Mapped[Optional[str]] = mapped_column(
        String(20)
    )  # men/women/mixed/unknown
    llm_level: Mapped[Optional[str]] = mapped_column(
        String(20)
    )  # professional/college/amateur/youth
    llm_league: Mapped[Optional[str]] = mapped_column(String(50))  # NFL/NBA/EPL/etc

    # Cross-source matching key: {sport}:{league}:{category}:{season}
    # e.g., "basketball:NBA:championship:2025-26"
    canonical_market_key: Mapped[Optional[str]] = mapped_column(String(200), index=True)

    # Multi-category tags for cross-category discovery
    # e.g., ["basketball", "nba", "mvp"] or ["politics", "trump", "crypto"]
    category_tags: Mapped[Optional[list]] = mapped_column(JSONB, server_default="[]")

    # Taxonomy tags (namespaced, e.g., ["sport:basketball", "tier:1", "category:championship"])
    market_tags: Mapped[Optional[list]] = mapped_column(JSONB, server_default="[]")

    # Flexible metadata (leaderboard state, round history, source-specific data)
    market_metadata: Mapped[Optional[dict]] = mapped_column(
        "market_metadata", JSONB, nullable=True
    )

    # For multi-outcome markets, whether exactly one outcome can win
    mutually_exclusive: Mapped[bool] = mapped_column(Boolean, default=True)

    # When the event/tournament begins (e.g., when the Masters starts)
    commence_time: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    # When the market resolves (e.g., when the champion is crowned).
    # Kalshi: max(close_time) — when trading actually stops (CAL-P989, #2660).
    resolution_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    # Kalshi's legal backstop, max(expiration_time) — the LATEST a market could
    # possibly expire, which is what resolution_date used to hold. Kept in its own
    # column so the switch to close_time loses nothing; see
    # app/utils/kalshi_resolution_window.py for why the backstop is the wrong
    # field to render or to run `past resolution_date` predicates against.
    expiration_time: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(
        String(20), default="open", index=True
    )  # open, suspended, resolved

    # WHEN status became 'resolved' — the transition timestamp this table has
    # never had (LINKLOSS-02). `created_at` is ingest, `updated_at` is any write
    # and is not even bumped by the raw-SQL settlement writers, and
    # `resolution_date` is a SCHEDULE ("when this market is due to close"), not
    # an observation. So "how many linked markets left the open population last
    # night" — the number that has to be subtracted before a drop in linked
    # markets can be called a link loss — was unanswerable.
    #
    # NULL MEANS UNKNOWN AND IS NEVER BACKFILLED. Every row resolved before this
    # column existed stays NULL; stamping them with the migration's clock would
    # assert that ~400k markets settled the moment the release ran, which is the
    # fabricated-timestamp failure the column was added to end. Consumers must
    # treat NULL as "we did not see it settle", never as "not settled" — the
    # status column already answers that.
    settled_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), index=True
    )

    # Cross-source event grouping (e.g., "NBA Championship 2025-26" from multiple sources)
    group_id: Mapped[Optional[str]] = mapped_column(String(200), index=True)
    group_type: Mapped[Optional[str]] = mapped_column(
        String(50)
    )  # championship, conference, division, award, game, prop
    group_position: Mapped[Optional[int]] = mapped_column(
        Integer
    )  # Display order within group (e.g., by liquidity)

    # Discover feed enrichment
    image_url: Mapped[Optional[str]] = mapped_column(
        String(500)
    )  # Unsplash/Pexels photo URL
    # True pixel size of the raster image_url returns. NOT derivable from the
    # URL: Pexels renders through imgix, so "?h=350" is 350 tall and whatever
    # width the aspect gives (measured live: 450-586px). Written beside
    # image_url and cleared whenever image_url changes — a dimension pair that
    # outlives its photo describes the wrong image. NULL = not measured yet;
    # consumers must fall back to their pre-existing conservative behaviour.
    # Derivation + safety direction: app/utils/image_dimensions.py.
    image_width: Mapped[Optional[int]] = mapped_column(Integer)
    image_height: Mapped[Optional[int]] = mapped_column(Integer)
    hook_description: Mapped[Optional[str]] = mapped_column(
        String(500)
    )  # LLM-generated context blurb
    hook_generated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True)
    )
    hook_leader_at_generation: Mapped[Optional[str]] = mapped_column(String(200))

    # Precomputed editorial recall flag — set during polling to avoid
    # 44-ILIKE scan on every /api/feed request.
    is_editorial_recall: Mapped[Optional[bool]] = mapped_column(
        Boolean, server_default="false"
    )

    # Curator score adjustment — accumulated from boost/demote signals
    curation_score_adj: Mapped[Optional[int]] = mapped_column(
        Integer, server_default="0"
    )

    # Volume/liquidity from prediction markets (internal signal, never user-facing).
    # BigInteger: prod ALTER applied 2026-07-06 (#990) — World Cup volume exceeded
    # int32 (2.147B cap). Models synced to match; keep in lockstep with the DB type.
    volume: Mapped[Optional[int]] = mapped_column(
        BigInteger
    )  # Lifetime volume in contracts/dollars
    volume_24h: Mapped[Optional[int]] = mapped_column(
        BigInteger
    )  # 24-hour trading volume
    max_movement_24h: Mapped[Optional[float]] = mapped_column(
        Numeric(7, 4)
    )  # MAX(ABS(outcome.probability_change_24h))
    open_interest: Mapped[Optional[int]] = mapped_column(
        Integer
    )  # Currently open contracts (Kalshi)
    liquidity: Mapped[Optional[float]] = mapped_column(
        Numeric(14, 2)
    )  # Available liquidity in USD (Polymarket)
    volume_updated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True)
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        UniqueConstraint("source", "external_id", name="uq_futures_source_external"),
        # #1586: the settled-Kalshi cohort page walks markets by
        # `(resolution_date, id)` across EVERY status; the existing
        # resolution_date indexes are open/eventless partials and cannot drive it.
        # Production builds this one by a separately attended
        # `CREATE INDEX CONCURRENTLY` (gotcha #31: never in Alembic/release), so no
        # migration creates it. It is declared here so the first `--autogenerate`
        # after it exists does not emit a revision that drops it.
        Index(
            "ix_fm_kalshi_resdate_id",
            "resolution_date",
            "id",
            postgresql_where=text("source = 'kalshi' AND resolution_date IS NOT NULL"),
            sqlite_where=text("source = 'kalshi' AND resolution_date IS NOT NULL"),
        ),
    )

    # Relationships
    sport: Mapped[Optional["Sport"]] = relationship()
    event: Mapped[Optional["Event"]] = relationship()
    outcomes: Mapped[list["FuturesOutcome"]] = relationship(
        back_populates="market", cascade="all, delete-orphan"
    )


class FuturesOutcome(Base):
    """A single outcome in a futures market (e.g., 'Los Angeles Lakers')."""

    __tablename__ = "futures_outcomes"

    id: Mapped[int] = mapped_column(primary_key=True)
    market_id: Mapped[int] = mapped_column(ForeignKey("futures_markets.id"), index=True)
    external_id: Mapped[str] = mapped_column(String(200))  # outcome name or ticker

    name: Mapped[str] = mapped_column(String(300), nullable=False)
    team_id: Mapped[Optional[int]] = mapped_column(ForeignKey("teams.id"))

    # Current consensus odds (denormalized for quick display)
    current_probability: Mapped[Optional[float]] = mapped_column(
        Numeric(7, 6)
    )  # 0.0-1.0
    current_american_odds: Mapped[Optional[int]] = mapped_column(Integer)

    # For Kalshi: store bid/ask spread (nullable for traditional books)
    current_yes_bid: Mapped[Optional[float]] = mapped_column(Numeric(5, 4))
    current_yes_ask: Mapped[Optional[float]] = mapped_column(Numeric(5, 4))

    # Opening odds (for detecting movement)
    opening_probability: Mapped[Optional[float]] = mapped_column(Numeric(7, 6))
    opening_american_odds: Mapped[Optional[int]] = mapped_column(Integer)
    opening_captured_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True)
    )

    # Pre-computed calibration price (closing line or settled price)
    calibration_probability: Mapped[Optional[float]] = mapped_column(Numeric(7, 6))

    # Movement tracking
    probability_change_24h: Mapped[Optional[float]] = mapped_column(Numeric(7, 6))
    rank: Mapped[Optional[int]] = mapped_column(Integer)
    rank_change_24h: Mapped[Optional[int]] = mapped_column(Integer)

    # Opening price derivation
    opening_source: Mapped[Optional[str]] = mapped_column(String(30))

    # Resolution.
    #
    # 🔴 NULLABLE ON PURPOSE, AND THE ANNOTATION IS THE WHOLE POINT (Alex,
    # `runner-inbox/calibration/910`). Production has always been
    # `is_nullable = YES` with a False default; the model said
    # ``Mapped[bool]``, from which SQLAlchemy infers ``nullable=False``, so
    # ``Base.metadata.create_all`` built the column **NOT NULL**. Every gate that
    # builds its schema from this model therefore ran against a database in
    # which "nobody graded this" was not expressible — and that distinction is
    # exactly what 12-CAL, gotcha #21 and Queue 299 rung 1b rest on: NULL is
    # UNKNOWN truth, False is an affirmative graded loss, and publishing the
    # first as the second corrupts the calibration curve.
    #
    # This is a SCHEMA-EXPRESSIVENESS fix, not a behaviour change. No production
    # column is altered (production is already nullable), no data moves, and
    # every writer keeps storing False for unsettled via the default below —
    # which still fires, including when ``None`` is passed explicitly.
    #
    # 🔴 THE `server_default` IS LOAD-BEARING AND IT IS THE HALF THAT WAS MISSING
    # (CERT-521 [P1]). Nullability alone is not parity. Production's DDL is
    # `boolean NULL DEFAULT false` — the migration that built it
    # (`add_futures_tables.py`) declared `server_default='false'` — while a
    # client-side `default=` only fires on an ORM insert. So with nullability
    # widened and no server default, a RAW `INSERT` that omits the column, which
    # is how every real-Postgres gate here seeds, would store NULL in the test
    # database and FALSE in production. That is the same test/prod semantic split
    # this column was widened to close, re-opened one layer down: a gate could
    # manufacture "ungraded truth" out of a field it merely forgot to name.
    # `tests/test_pg_gate_seed_completeness.py` states the asymmetry as its own
    # reason to exist — "a raw INSERT bypasses SQLAlchemy's Python-side
    # `default=` ... only a `server_default` is [excused]".
    is_winner: Mapped[Optional[bool]] = mapped_column(
        Boolean, nullable=True, default=False, server_default=text("false")
    )
    resolution_source: Mapped[Optional[str]] = mapped_column(String(30))

    # Trading activity (from Kalshi settled events API, per sub-market)
    # NULL = not yet fetched, 0 = confirmed zero trading
    volume: Mapped[Optional[int]] = mapped_column(Integer)

    # TOUCH-STAMP. Written unconditionally by every poll, so it answers "when
    # did the poller last SEE this row", NOT "when did this price move".
    # `app/routes/playoffs.py` depends on exactly that reading as a liveness
    # gate — see `price_changed_at` below and #2024. Do not narrow it.
    last_updated: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # #2024. When the stored price last actually CHANGED, maintained by
    # `app/utils/price_change_stamp.py` on every price-writing poll path.
    #
    # A SEPARATE COLUMN RATHER THAN A NARROWED `last_updated`, and the UX-P106
    # consumer audit is what decided that: the two live readings of that column
    # CONFLICT (`playoffs.py` = poller alive, `admin_judgments.py` = price
    # fresh), so no single value can serve both, and making the touch-stamp
    # conditional would drop stable prices out of the playoff grid.
    #
    # NULLABLE, and it stays that way: the column is populated forward by the
    # polls, so every pre-existing row reads NULL until its market is next
    # polled. A consumer switching to it must decide what NULL means for its own
    # question rather than inheriting a fabricated value — gotcha #53's rule,
    # applied at the schema.
    price_changed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True)
    )

    # #7747. The venue's own 24-hour traded volume FOR THIS LEG, captured on the
    # price poll. Same vocabulary as `volume` above — NULL = never asked, 0 =
    # the venue says nobody traded this — and the distinction is load-bearing
    # rather than tidy: `utils/futures_unsupported_price` WITHHOLDS a price on a
    # reading of 0, so a fabricated 0 blanks a board. Populated forward, so every
    # row predating the first capture reads NULL and is served.
    #
    # NEITHER EXISTING VOLUME COLUMN ANSWERS THIS QUESTION, measured rather than
    # assumed (2026-09-21). `volume` above is LIFETIME and is written only on the
    # ingest INSERT, so it is NULL on the whole specimen population and never
    # refreshed. `FuturesMarket.volume_24h` is the BOARD's figure and aggregates
    # every leg on it, so a quiet leg on a busy field is invisible to it — which
    # is the specimen's exact shape (Mensik's board read 1 while he traded 0).
    #
    # Numeric(14, 2) AND NOT AN INTEGER. Kalshi publishes this as a two-decimal
    # fixed-point string and sub-unit figures are real — the smallest in the
    # falsifying set is Congo Republic's $0.04, which an integral column stores
    # as 0, i.e. as the withhold trigger itself. Matches `FuturesMarket.liquidity`,
    # the existing two-decimal venue money column. Keep in lockstep with the DB
    # type (`alembic/versions/fo_volume_24h_add_per_leg_venue_volume.py`).
    volume_24h: Mapped[Optional[float]] = mapped_column(Numeric(14, 2))

    # When `volume_24h` was OBSERVED, and it is a separate column for the reason
    # #2024 split `price_changed_at` off `last_updated`. Borrowing `last_updated`
    # as the volume's freshness would let a writer that touches only the
    # touch-stamp (the resolution writes in `tasks/kalshi.py`, the withdrawal
    # clears) present a three-day-old zero as a reading taken minutes ago — a
    # self-sealing lie in the withholding direction. #7747 was BLOCKed twice for
    # conflations of exactly this shape.
    volume_24h_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("market_id", "external_id", name="uq_outcome_market_external"),
        # #2408: the dated-24h movement statement (A11) reads every ungraded,
        # priced row touched in the last 24 hours. Through the full
        # `ix_futures_outcomes_last_updated` that range also returns every
        # graded row the pollers re-stamp, and each one costs a heap visit.
        # The predicate repeats A11's own clauses exactly so the planner can
        # prove it. Plain key on purpose: a covering variant only skips the heap
        # on all-visible pages, and a re-stamp clears its page's all-visible bit
        # until vacuum sets it again. In the local rig's churn state no page was
        # all-visible and the covering form saved nothing over the plain key;
        # that is the tested state, not an invariant
        # (artifacts/2408-index-prereq-20261016). Production builds it by a
        # separately attended `CREATE INDEX CONCURRENTLY` (gotcha #31),
        # so no migration creates it; it is declared here so a later
        # `--autogenerate` does not emit a revision that drops it.
        Index(
            "ix_fo_unresolved_priced_last_updated",
            "last_updated",
            postgresql_where=text(
                "resolution_source IS NULL AND current_probability IS NOT NULL"
            ),
            sqlite_where=text(
                "resolution_source IS NULL AND current_probability IS NOT NULL"
            ),
        ),
        # #13573: covers `_query_team_futures` (`q1_fk`: `team_id IN ...` joined to
        # open `futures_markets`) and `_championship_path_stmt` as an Index-Only
        # Scan over non-null `team_id` rows instead of probing ~62k cold historical
        # heap pages on big clubs. Built by attended `CREATE INDEX CONCURRENTLY`
        # (gotcha #31); declared here so `--autogenerate` never drops it.
        Index(
            "ix_fo_team_market_id",
            "team_id",
            "market_id",
            postgresql_include=["id"],
            postgresql_where=text("team_id IS NOT NULL"),
            sqlite_where=text("team_id IS NOT NULL"),
        ),
    )

    # Relationships
    market: Mapped["FuturesMarket"] = relationship(back_populates="outcomes")
    team: Mapped[Optional["Team"]] = relationship()
    snapshots: Mapped[list["FuturesOddsSnapshot"]] = relationship(
        back_populates="outcome", cascade="all, delete-orphan"
    )

    @property
    def probability(self) -> Optional[float]:
        """Backward-compatible alias for current_probability."""
        return self.current_probability

    @probability.setter
    def probability(self, value: Optional[float]) -> None:
        self.current_probability = value

    @property
    def american_odds(self) -> Optional[int]:
        """Backward-compatible alias for current_american_odds."""
        return self.current_american_odds

    @american_odds.setter
    def american_odds(self, value: Optional[int]) -> None:
        self.current_american_odds = value


class FuturesOddsSnapshot(Base):
    """Historical odds snapshot for a futures outcome from a specific bookmaker."""

    __tablename__ = "futures_odds_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    outcome_id: Mapped[int] = mapped_column(
        ForeignKey("futures_outcomes.id"), index=True
    )
    bookmaker: Mapped[str] = mapped_column(
        String(50)
    )  # 'draftkings', 'fanduel', 'kalshi'

    # RAW implied probability for THIS ONE BOOKMAKER — vig-inclusive.
    #
    # Normalized from American odds, and nothing more: it is NOT de-vigged and
    # NOT a consensus. A full column of these sums to 1.16-1.33 on a 30-outcome
    # futures market, not to 1.0. This comment used to read "Normalized
    # probability (always calculated)", and that wording is why #1844 shipped:
    # a reader took it for a de-vigged consensus and subtracted one of these
    # rows from a real one, publishing an all-red movers row for months.
    #
    # To get a distribution, de-vig the column first —
    # app/utils/odds_math.devig_consensus(). Never compare a raw row to a blend.
    probability: Mapped[float] = mapped_column(Numeric(7, 6))

    # Source-specific raw data
    american_odds: Mapped[Optional[int]] = mapped_column(
        Integer
    )  # For traditional books
    yes_bid: Mapped[Optional[float]] = mapped_column(Numeric(5, 4))  # For Kalshi
    yes_ask: Mapped[Optional[float]] = mapped_column(Numeric(5, 4))  # For Kalshi
    last_price: Mapped[Optional[float]] = mapped_column(Numeric(5, 4))  # For Kalshi

    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    # Deduplication (same pattern as OddsSnapshot)
    reading_count: Mapped[int] = mapped_column(Integer, default=1)
    valid_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    # Relationships
    outcome: Mapped["FuturesOutcome"] = relationship(back_populates="snapshots")


# ── #683: Kalshi historical-tier (archive) evidence, kept apart from live capture ──
#
# THREE TABLES, AND WHY NOT A ``bookmaker`` VALUE IN ``futures_odds_snapshots``.
# That table has no unique key and no provenance column beyond ``bookmaker``, and
# every calibration phase reads it WITHOUT a bookmaker filter (Part B takes the
# first snapshot an hour after the opening with no cutoff at all). A reader-only
# archive candle written there would enter the published curve. Goal Root chose
# a separate store (``ROOT-STORAGE-DECISION.md``, 2026-10-15): nothing that reads
# snapshots today can see these rows until it is explicitly joined.
#
# * ``kalshi_archive_imports``: one row per attended apply of one reviewed plan,
#   holding the plan's content address and the ids it inserted, so a restore
#   removes exactly that import's own rows and nothing else.
# * ``kalshi_archive_outcome_evidence``: per import and outcome, the identity
#   and forecast-cutoff evidence the apply revalidated, kept SEPARATE from the
#   price observations (a cutoff is a judgement about an event; a candle is a
#   market fact). Exactly one of cutoff / refusal is set.
# Checks that call PostgreSQL-only functions carry ``ddl_if(dialect="postgresql")``:
# several unit suites ``create_all`` every model on SQLite, which cannot run them.
#
# * ``kalshi_archive_intervals``: the observations. One per outcome, period and
#   interval end, enforced by a real unique constraint, so a re-import of the
#   same interval conflicts instead of doubling. The database refuses an
#   interval that ends at or after the venue's settlement.


class KalshiArchiveImport(Base):
    """One attended apply of one content-addressed archive plan. (#683)"""

    __tablename__ = "kalshi_archive_imports"
    __table_args__ = (
        CheckConstraint(
            "status IN ('applying', 'applied', 'partial', 'failed', 'restored')",
            name="ck_kai_status",
        ),
        CheckConstraint("char_length(plan_digest) = 64", name="ck_kai_plan_digest").ddl_if(dialect="postgresql"),
        CheckConstraint(
            "(status = 'restored') = (restored_at IS NOT NULL)", name="ck_kai_restored"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    import_key: Mapped[str] = mapped_column(String(64), unique=True)
    plan_digest: Mapped[str] = mapped_column(String(64), index=True)
    archive_cutoff: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20))
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    restored_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    inserted_ids: Mapped[list] = mapped_column(
        ARRAY(BigInteger), server_default=text("'{}'")
    )
    outcome_ids: Mapped[list] = mapped_column(
        ARRAY(Integer), server_default=text("'{}'")
    )
    report: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'"))
    #: Per inserted interval id: ``[xmin, seal]`` read back from the stored row
    #: inside the inserting transaction. A restore refuses any row whose version
    #: or content no longer matches (it was changed after this import wrote it).
    inserted_seals: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'"))
    #: Per inserted evidence id: its ``xmin``, for the same refusal.
    evidence_versions: Mapped[dict] = mapped_column(
        JSONB, server_default=text("'{}'")
    )


class KalshiArchiveOutcomeEvidence(Base):
    """Identity + forecast-cutoff evidence for one outcome in one import. (#683)"""

    __tablename__ = "kalshi_archive_outcome_evidence"
    __table_args__ = (
        UniqueConstraint("import_id", "outcome_id", name="uq_kaoe_import_outcome"),
        CheckConstraint(
            "(forecast_cutoff_ts IS NULL) <> (cutoff_refusal IS NULL)",
            name="ck_kaoe_cutoff_xor_refusal",
        ),
        CheckConstraint(
            "venue_settlement_ts < archive_cutoff", name="ck_kaoe_archive_tier"
        ),
        CheckConstraint(
            "forecast_cutoff_ts IS NULL OR forecast_cutoff_ts <= venue_settlement_ts",
            name="ck_kaoe_cutoff_before_settlement",
        ),
        CheckConstraint("char_length(input_fingerprint) = 64", name="ck_kaoe_fp").ddl_if(dialect="postgresql"),
        CheckConstraint("period_minutes IN (1, 60)", name="ck_kaoe_period"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    import_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("kalshi_archive_imports.id")
    )
    outcome_id: Mapped[int] = mapped_column(
        ForeignKey("futures_outcomes.id"), index=True
    )
    market_ticker: Mapped[str] = mapped_column(String(120))
    event_ticker: Mapped[str] = mapped_column(String(120))
    period_minutes: Mapped[int] = mapped_column(SmallInteger)
    venue_open_ts: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    venue_settlement_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    archive_cutoff: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    coverage: Mapped[str] = mapped_column(String(20))
    input_fingerprint: Mapped[str] = mapped_column(String(64))
    #: What the apply re-read: event id + start + its provenance, and row versions.
    cutoff_inputs: Mapped[dict] = mapped_column(JSONB)
    forecast_cutoff_ts: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True)
    )
    cutoff_refusal: Mapped[Optional[str]] = mapped_column(String(80))
    plan_forecast_cutoff_ts: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True)
    )
    plan_cutoff_refusal: Mapped[Optional[str]] = mapped_column(String(80))
    #: Window lineage (bounds, echoed ticker, response digest, retrieval time).
    windows: Mapped[list] = mapped_column(JSONB)
    owed_windows: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class KalshiArchiveInterval(Base):
    """One archive candle interval for one outcome: a market observation. (#683)

    Drawn by the history readers at ``interval_end`` with its interval, never as
    a polling instant. ``futures_odds_snapshots`` readers cannot see it.
    """

    __tablename__ = "kalshi_archive_intervals"
    __table_args__ = (
        UniqueConstraint(
            "outcome_id", "period_minutes", "interval_end", name="uq_kai_interval"
        ),
        CheckConstraint("period_minutes IN (1, 60)", name="ck_kaiv_period"),
        CheckConstraint(
            "date_part('epoch', interval_end - interval_start) = period_minutes * 60",
            name="ck_kaiv_span",
        ).ddl_if(dialect="postgresql"),
        CheckConstraint(
            "interval_end < venue_settlement_ts", name="ck_kaiv_before_settlement"
        ),
        CheckConstraint(
            "probability > 0 AND probability < 1", name="ck_kaiv_probability"
        ),
        CheckConstraint(
            "price_basis IN ('traded_interval', 'quote_only')", name="ck_kaiv_basis"
        ),
        CheckConstraint("echoed_ticker = market_ticker", name="ck_kaiv_echo"),
        CheckConstraint("char_length(raw_response_sha256) = 64", name="ck_kaiv_sha").ddl_if(dialect="postgresql"),
        CheckConstraint(
            "admission_at_plan IN ('forecast', 'reader_only')", name="ck_kaiv_plan_adm"
        ),
        CheckConstraint(
            "admission_at_apply IN ('forecast', 'reader_only')",
            name="ck_kaiv_apply_adm",
        ),
        Index("ix_kaiv_outcome_end", "outcome_id", "interval_end"),
        Index("ix_kaiv_import", "import_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    import_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("kalshi_archive_imports.id")
    )
    evidence_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("kalshi_archive_outcome_evidence.id")
    )
    outcome_id: Mapped[int] = mapped_column(ForeignKey("futures_outcomes.id"))
    market_ticker: Mapped[str] = mapped_column(String(120))
    event_ticker: Mapped[str] = mapped_column(String(120))
    period_minutes: Mapped[int] = mapped_column(SmallInteger)
    interval_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    interval_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    venue_settlement_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    probability: Mapped[float] = mapped_column(Numeric(7, 6))
    price_basis: Mapped[str] = mapped_column(String(20))
    volume: Mapped[Optional[str]] = mapped_column(String(40))
    echoed_ticker: Mapped[str] = mapped_column(String(120))
    raw_response_sha256: Mapped[str] = mapped_column(String(64))
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    admission_at_plan: Mapped[str] = mapped_column(String(20))
    admission_at_apply: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class VenueHistoryPoint(Base):
    """One venue-reported price for one futures leg at the venue's own time. (#11929)

    PR-A of the gap backfill: preserves Kalshi's hourly candles for recently
    settled markets before the venue purges them. The writer is
    ``app/tasks/venue_history_backfill.py``. **Nothing reads this table yet.**
    Serving it on charts is PR-B. ``futures_odds_snapshots`` readers (calibration,
    ``/history``, movers) cannot see these rows.

    ``observed_at`` is the venue's timestamp (a candle's ``end_period_ts``), never
    our fetch time, which is ``fetched_at``. The UNIQUE key makes a rerun conflict
    instead of doubling (``ON CONFLICT DO NOTHING``). Its leading column is
    ``outcome_id``, so it also serves per-leg lookups.

    ``ondelete=CASCADE``: several existing deleters remove ``futures_outcomes``
    rows (orphan cleanup, crypto retention, admin repair). They already delete
    the leg's snapshots first. Without the cascade, the first deleter to reach a
    leg with preserved history would fail on this foreign key.
    """

    __tablename__ = "venue_history_points"
    __table_args__ = (
        UniqueConstraint("outcome_id", "observed_at", name="uq_vhp_outcome_observed"),
        CheckConstraint("probability > 0 AND probability < 1", name="ck_vhp_probability"),
        CheckConstraint("resolution_s > 0", name="ck_vhp_resolution"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    outcome_id: Mapped[int] = mapped_column(
        ForeignKey("futures_outcomes.id", ondelete="CASCADE"), nullable=False
    )
    market_id: Mapped[int] = mapped_column(Integer, nullable=False)
    venue: Mapped[str] = mapped_column(Text, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    probability: Mapped[float] = mapped_column(Numeric(7, 6), nullable=False)
    yes_bid: Mapped[Optional[float]] = mapped_column(Numeric(7, 6), nullable=True)
    yes_ask: Mapped[Optional[float]] = mapped_column(Numeric(7, 6), nullable=True)
    price_basis: Mapped[str] = mapped_column(Text, nullable=False)
    resolution_s: Mapped[int] = mapped_column(Integer, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class VenueHistoryBackfillProgress(Base):
    """Per-market progress of the #11929 gap backfill, so the sweep never re-starts at its head.

    One row per (venue, market). ``legs_done`` lists the outcome ids whose whole
    life has been fetched and written. A run stopped by its wall budget resumes at
    the next leg, not at the first one. ``attempts`` counts runs that failed on
    this market with a venue error other than 429. At ``MAX_ATTEMPTS`` the
    market is skipped, so one market the venue keeps refusing cannot block the
    oldest-first sweep (gotchas #34, #41). Written only by
    ``app/tasks/venue_history_backfill.py``; nothing else reads it.
    """

    __tablename__ = "venue_history_backfill_progress"
    __table_args__ = (
        CheckConstraint(
            "status IN ('in_progress', 'done', 'failed')", name="ck_vhbp_status"
        ),
    )

    venue: Mapped[str] = mapped_column(Text, primary_key=True)
    market_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    legs_done: Mapped[list] = mapped_column(
        ARRAY(Integer), nullable=False, server_default=text("'{}'")
    )
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    points_inserted: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0")
    )
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class StreamObservedSpan(Base):
    """One stretch a socket consumer observed one futures leg live. (#11929 27-B)

    Opened (``ended_at`` NULL) at the first minute tick that finds the leg on a
    connected, subscribed connection with a message in the last 180 s; closed
    once when it leaves that population (disconnect, unsubscribe, silence, or
    the consumer run ending). The writer is ``app/utils/stream_observed_spans.py``.
    **Nothing reads this table yet**; drawing a span flat on charts is the serve
    PR. An open span ends, for any reader, at its venue's
    :class:`StreamSpanHeartbeat`.

    No foreign key to ``futures_outcomes``, on purpose: adding one takes SHARE
    ROW EXCLUSIVE on that table, and #12020's FK showed what that costs the live
    Kalshi flushes (8 lock timeouts in one second). An orphaned span names a leg
    no chart can request, so it is never read.
    """

    __tablename__ = "stream_observed_spans"
    __table_args__ = (
        CheckConstraint(
            "ended_at IS NULL OR ended_at >= started_at", name="ck_sos_order"
        ),
        CheckConstraint("venue IN ('kalshi', 'polymarket')", name="ck_sos_venue"),
        Index("ix_sos_outcome_started", "outcome_id", "started_at"),
        Index(
            "ix_sos_open_by_venue", "venue", postgresql_where=text("ended_at IS NULL")
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    venue: Mapped[str] = mapped_column(Text, nullable=False)
    outcome_id: Mapped[int] = mapped_column(Integer, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    end_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class StreamSpanHeartbeat(Base):
    """Per venue, the last minute tick the span writer committed. (#11929 27-B)

    Written in the same transaction as every tick, so an open
    :class:`StreamObservedSpan` is never read as lasting past the last tick
    that saw its leg alive.
    """

    __tablename__ = "stream_span_heartbeats"

    venue: Mapped[str] = mapped_column(Text, primary_key=True)
    beat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class LineMovementAnalysis(Base):
    """Cached LLM-generated explanations for significant line movements."""

    __tablename__ = "line_movement_analyses"

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[Optional[int]] = mapped_column(ForeignKey("events.id"), index=True)

    # Movement data (snapshot of what triggered the analysis)
    movement_data: Mapped[Optional[dict]] = mapped_column(JSONB)
    # Detected movements as JSON: [{timestamp, home_prob_before, home_prob_after, change, ...}]

    # LLM-generated explanation
    explanation: Mapped[Optional[str]] = mapped_column(Text)

    # Market disagreement explanation (when prediction markets diverge from sportsbooks)
    disagreement_explanation: Mapped[Optional[str]] = mapped_column(Text)
    disagreement_data: Mapped[Optional[dict]] = mapped_column(JSONB)
    # {source, sportsbook_prob, prediction_market_prob, divergence}

    # Cache management
    analysis_type: Mapped[str] = mapped_column(String(30), default="line_movement")
    # "line_movement" or "market_disagreement"
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    # Line movement explanations expire:
    # - Scheduled games: 1 hour (news can change quickly)
    # - Live games: 15 minutes
    # - Completed games: never (historical analysis)

    # Relationship
    event: Mapped[Optional["Event"]] = relationship()


class TeamIdentityMapping(Base):
    """Maps team identities across external data sources.

    Enables O(1) team lookups instead of fuzzy name matching on every poll.
    Each row links a Team record to one external identifier (ESPN ID, Kalshi
    abbreviation, Odds API name, etc.) scoped by sport_key.
    """

    __tablename__ = "team_identity_mapping"

    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"), index=True
    )
    source: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    source_id: Mapped[Optional[str]] = mapped_column(String(200))
    source_name: Mapped[Optional[str]] = mapped_column(String(300), index=True)
    source_abbreviation: Mapped[Optional[str]] = mapped_column(String(20))
    sport_key: Mapped[Optional[str]] = mapped_column(String(50), index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Relationships
    team: Mapped["Team"] = relationship()


class Entity(Base):
    """A1 (#1020) — Universal identity-graph entity (Layer 0).

    One store for every real-world thing markets can reference: **team**,
    **person** (players/fighters/golfers/drivers/candidates/nominees),
    **event_concept** (tournament/card/GP/award-ceremony/election-night), and
    **competition** (league/tour/promotion). Teams are the first kind, folded in
    from the existing ``teams`` table (``source_team_id`` bridges the two during
    the transition — the legacy team readers are UNTOUCHED, so team matching
    cannot regress; the L1-L4 audit is the guard). Downstream layers (A2 grammar
    adapters, A4 resolution engine) read ``entity_aliases`` to resolve a mention
    to an entity, and use ``date_window_*`` as a first-class match signal (a
    concept carries its own date window so time is a signature dimension).
    """

    __tablename__ = "entities"

    id: Mapped[int] = mapped_column(primary_key=True)
    # 'team' | 'person' | 'event_concept' | 'competition'
    kind: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    canonical_name: Mapped[str] = mapped_column(String(300), nullable=False, index=True)
    slug: Mapped[Optional[str]] = mapped_column(String(300), index=True)

    # Competition/sport this entity belongs to (a team's league, a concept's
    # tour). sport_key is denormalized for fast grammar binding without a join.
    sport_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sports.id"), index=True)
    sport_key: Mapped[Optional[str]] = mapped_column(String(50), index=True)

    # Transition bridge for kind='team': points back to the folded-in teams row
    # so existing team consumers can be migrated onto the registry incrementally.
    source_team_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("teams.id", ondelete="SET NULL"), index=True
    )

    # Date-windows as first-class match signals (event-concepts carry their own
    # window: a tournament's dates, a card's night, an election night).
    date_window_start: Mapped[Optional[date]] = mapped_column(Date, index=True)
    date_window_end: Mapped[Optional[date]] = mapped_column(Date)

    # External anchor for concepts/competitions (Kalshi series ticker, Poly event
    # id, etc.) so a source's own identifier can pin the entity.
    external_ref: Mapped[Optional[str]] = mapped_column(String(200), index=True)

    entity_metadata: Mapped[Optional[dict]] = mapped_column(JSONB)
    confidence: Mapped[Optional[float]] = mapped_column(
        Numeric(3, 2), server_default="1.0"
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    aliases: Mapped[list["EntityAlias"]] = relationship(
        back_populates="entity", cascade="all, delete-orphan"
    )

    # #13903: one row per (kind, external_ref). Declared here as well as in the
    # migration (`uq_entity_kind_ref_13903`) so `--autogenerate` does not emit a
    # revision that drops it. Partial: a row need not have an anchor (a team
    # folded in from `teams` has none); two rows may not share one. The catalog
    # loader's `ON CONFLICT (kind, external_ref) WHERE external_ref IS NOT NULL`
    # names exactly this index and is refused without it.
    __table_args__ = (
        Index("ix_entities_kind_sport_key", "kind", "sport_key"),
        Index("ix_entities_date_window", "date_window_start", "date_window_end"),
        Index(
            "uq_entities_kind_external_ref",
            "kind",
            "external_ref",
            unique=True,
            postgresql_where=text("external_ref IS NOT NULL"),
            sqlite_where=text("external_ref IS NOT NULL"),
        ),
    )


class EntityAlias(Base):
    """A1 (#1020) — a typed, provenance-tagged name for an :class:`Entity`.

    The resolution read path matches on ``alias_norm`` (normalized: lowercased,
    diacritics/punct stripped) so "resolve mention -> entity" is an indexed O(1)
    lookup for the grammar adapters (A2) and the resolution engine (A4). Alias
    types: ``canonical``, ``common_name``, ``abbreviation``, ``source_name`` (a
    source's own label, e.g. Odds API team name), ``ticker_token`` (a Kalshi
    ticker fragment). ``source`` records where the alias came from and
    ``confidence`` how trustworthy it is.
    """

    __tablename__ = "entity_aliases"

    id: Mapped[int] = mapped_column(primary_key=True)
    entity_id: Mapped[int] = mapped_column(
        ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True
    )
    alias: Mapped[str] = mapped_column(String(300), nullable=False)
    alias_norm: Mapped[str] = mapped_column(String(300), nullable=False, index=True)
    # 'canonical' | 'common_name' | 'abbreviation' | 'source_name' | 'ticker_token'
    alias_type: Mapped[str] = mapped_column(String(30), nullable=False)
    source: Mapped[Optional[str]] = mapped_column(String(50), index=True)
    confidence: Mapped[Optional[float]] = mapped_column(
        Numeric(3, 2), server_default="1.0"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    entity: Mapped["Entity"] = relationship(back_populates="aliases")

    __table_args__ = (
        # Idempotent seeding/annotation: the same normalized alias of the same
        # type from the same source collapses to one row per entity.
        UniqueConstraint(
            "entity_id",
            "alias_norm",
            "alias_type",
            "source",
            name="uq_entity_alias_norm_type_source",
        ),
        Index("ix_entity_aliases_norm_type", "alias_norm", "alias_type"),
    )


class OscarsPool(Base):
    """A private Oscars prediction pool (e.g., family competition)."""

    __tablename__ = "oscars_pools"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    code: Mapped[str] = mapped_column(
        String(8), unique=True, nullable=False, index=True
    )
    ceremony_year: Mapped[int] = mapped_column(Integer, default=2026)
    created_by_name: Mapped[str] = mapped_column(String(50), nullable=False)
    picks_locked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # JSON list of bonus market questions set by pool creator
    bonus_markets: Mapped[Optional[dict]] = mapped_column(JSONB, default=list)
    # JSON dict of category_key -> winner_name for scoring
    results: Mapped[Optional[dict]] = mapped_column(JSONB, default=dict)

    # Relationships
    members: Mapped[list["OscarsPoolMember"]] = relationship(
        back_populates="pool", cascade="all, delete-orphan"
    )


class OscarsPoolMember(Base):
    """A participant in an Oscars pool."""

    __tablename__ = "oscars_pool_members"

    id: Mapped[int] = mapped_column(primary_key=True)
    pool_id: Mapped[int] = mapped_column(
        ForeignKey("oscars_pools.id", ondelete="CASCADE"), index=True
    )
    display_name: Mapped[str] = mapped_column(String(50), nullable=False)
    avatar_emoji: Mapped[str] = mapped_column(String(10), default="🎬")
    member_token: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id"), nullable=True
    )
    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("pool_id", "display_name", name="uq_pool_member_name"),
    )

    # Relationships
    pool: Mapped["OscarsPool"] = relationship(back_populates="members")
    picks: Mapped[list["OscarsPoolPick"]] = relationship(
        back_populates="member", cascade="all, delete-orphan"
    )


class OscarsPoolPick(Base):
    """A single category pick by a pool member."""

    __tablename__ = "oscars_pool_picks"

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int] = mapped_column(
        ForeignKey("oscars_pool_members.id", ondelete="CASCADE"), index=True
    )
    category_key: Mapped[str] = mapped_column(String(50), nullable=False)
    nominee_name: Mapped[str] = mapped_column(String(200), nullable=False)
    probability_at_pick: Mapped[float] = mapped_column(Numeric(7, 6), nullable=False)
    is_confidence_pick: Mapped[bool] = mapped_column(Boolean, default=False)
    is_correct: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    points_earned: Mapped[Optional[float]] = mapped_column(Numeric(8, 2), nullable=True)
    picked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("member_id", "category_key", name="uq_member_category_pick"),
    )

    # Relationships
    member: Mapped["OscarsPoolMember"] = relationship(back_populates="picks")


class MatchingOverride(Base):
    """Admin-curated matching overrides for championship grids.

    Stores human decisions about team name merges, team inclusions/exclusions,
    and market-to-column assignments. Applied during grid building to ensure
    matching accuracy across all playoff grids.

    Inspired by Google Photos face-matching: the system surfaces uncertain
    matches, the admin approves/rejects, and decisions persist.
    """

    __tablename__ = "matching_overrides"

    id: Mapped[int] = mapped_column(primary_key=True)
    league_slug: Mapped[str] = mapped_column(String(50), index=True)
    override_type: Mapped[str] = mapped_column(String(50))
    # Types:
    #   "team_alias"   — source_name is an alias for target_name (merge them)
    #   "team_exclude" — source_name should be excluded from the grid
    #   "team_include" — source_name must appear in the grid
    #   "market_column"— source_name is a market ID, target_name is the column key
    #   "source_trust" — source_name is "source:column", trust_level in context

    source_name: Mapped[str] = mapped_column(String(300))
    target_name: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    decision: Mapped[str] = mapped_column(String(20), default="approved")
    # "approved" or "rejected"

    context: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    # Freeform metadata: reason, who decided, confidence, etc.

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "league_slug", "override_type", "source_name", name="uq_override_key"
        ),
    )


class GolfLeaderboardSnapshot(Base):
    """Start-of-day leaderboard snapshot for computing "today" deltas.

    Stores full leaderboard state (position, score, win probability per player)
    at a point in time — typically the start of each tournament day. The
    leaderboard endpoint uses this to compute position_change and win_prob_change.
    """

    __tablename__ = "golf_leaderboard_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    tour: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    event_name: Mapped[str] = mapped_column(String(300), nullable=False)
    snapshot_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    snapshot_type: Mapped[str] = mapped_column(
        String(30), nullable=False, default="start_of_day"
    )
    # JSONB array of {player_name, position, total_score, win_prob, ...}
    data: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "tour", "snapshot_date", "snapshot_type", name="uq_golf_snapshot"
        ),
    )


class UserPrediction(Base):
    """Tracks Higher/Lower guesses from the Discover feed."""

    __tablename__ = "user_predictions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[Optional[int]] = mapped_column(Integer)
    session_id: Mapped[Optional[str]] = mapped_column(String(100), index=True)
    market_id: Mapped[int] = mapped_column(Integer, nullable=False)
    guess: Mapped[str] = mapped_column(String(10), nullable=False)
    threshold: Mapped[int] = mapped_column(Integer, nullable=False)
    actual_probability: Mapped[float] = mapped_column(Numeric(5, 4), nullable=False)
    correct: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class UserSeenMarket(Base):
    """Tracks which markets/events a user has seen in the Discover feed."""

    __tablename__ = "user_seen_markets"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    session_id: Mapped[Optional[str]] = mapped_column(String(100), index=True)
    item_type: Mapped[str] = mapped_column(String(10), nullable=False)
    item_id: Mapped[int] = mapped_column(Integer, nullable=False)
    seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class DiscoverInteraction(Base):
    """Append-only interaction events from web and native Discover surfaces."""

    __tablename__ = "discover_interactions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    session_id: Mapped[Optional[str]] = mapped_column(String(100), index=True)
    surface: Mapped[str] = mapped_column(String(20), nullable=False, default="unknown")
    action: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    item_type: Mapped[str] = mapped_column(String(20), nullable=False)
    item_id: Mapped[str] = mapped_column(String(100), nullable=False)
    category: Mapped[Optional[str]] = mapped_column(String(80), index=True)
    item_name: Mapped[Optional[str]] = mapped_column(String(300))
    score: Mapped[Optional[int]] = mapped_column(Integer)
    rank: Mapped[Optional[int]] = mapped_column(Integer)
    source: Mapped[Optional[str]] = mapped_column(String(50))
    # Queue 310 — canonical market shape at interaction time, mirroring
    # FuturesMarket.market_type (claim | quantity | duel | field |
    # container_member | unshaped). Nullable: every row written before this
    # column existed predates the signal, and there is no backfill — a null
    # here means "not recorded", never "unshaped".
    market_type: Mapped[Optional[str]] = mapped_column(String(20))
    # Pre-training gate — who/what produced this row, so Alex's 250 labels
    # do not train on warmer/sentinel echo. Nullable pre-column: NULL is
    # treated as unknown at read time (silent-default lesson: absence must
    # not impersonate the valuable class). Historical NULLs are re-estimated
    # by a separate dry-run heuristic (89% / 23.6% fingerprints) — never
    # unattended rewrites. See add_disc_interactions_provenance migration.
    #
    # THE TYPE IS THE NAMED POSTGRES ENUM, NOT `String`. It was `String(20)`
    # from 2026-08-18 to 2026-08-29, and that one word cost every interest
    # signal the product received in those eleven days.
    #
    # `add_disc_int_provenance` created a real `CREATE TYPE discover_provenance`
    # and added the column as that type. The model kept saying `String`, so
    # SQLAlchemy compiled the bind as `$13::VARCHAR`, and PostgreSQL refuses
    # varchar -> enum without a cast:
    #
    #   DatatypeMismatchError: column "provenance" is of type
    #   discover_provenance but expression is of type character varying
    #
    # Every INSERT into this table therefore 500ed. `POST /api/feed/interactions`
    # is the only writer, the browser sends it `keepalive` inside a
    # `.catch(() => {})`, and nothing reads the table on a request path — so the
    # rail failed in total silence. The last row banked 2026-08-18T19:34Z; the
    # next eleven days produced zero. This is the mirror of the defect
    # `app/utils/discover_provenance.py` documents one layer up ("the ORM took a
    # value the database would reject"): there the VALUE list drifted from the
    # enum, here the COLUMN TYPE did, and only the second one was fatal.
    #
    # No test caught it because the recording double does not enforce types and
    # there is no local Postgres. `tests/test_discover_interaction_write_path.py`
    # closes that by compiling the INSERT against the real asyncpg dialect and
    # reading the cast, which needs no database at all.
    #
    # Generic `sa.Enum` and not `postgresql.ENUM`: it renders the named type on
    # Postgres (what production has) and VARCHAR on SQLite (what most of the
    # suite runs), so `Base.metadata.create_all` keeps working on both. The
    # value order is `PROVENANCE_VALUES` because enum ordinals are what
    # `ORDER BY provenance` means, and that tuple is asserted equal to the
    # migration chain's order by `tests/test_discover_provenance.py`.
    provenance: Mapped[Optional[str]] = mapped_column(
        Enum(
            *PROVENANCE_VALUES,
            name="discover_provenance",
            # The type is created by the migration on production and by
            # `create_all` on a fresh test database; never let the ORM invent a
            # second definition with a different label order.
            create_constraint=False,
            validate_strings=False,
        ),
        nullable=True,
        index=True,
        server_default="unknown",
    )
    # #12095 (Decide 37-B): the list this event was shown in — the feed
    # response's `edition` token — and the deploy sha that ranked it. Stored
    # only while `RANKING_SNAPSHOTS` is on; NULL means "not recorded", never a
    # slate. `rank` is the position.
    slate_id: Mapped[Optional[str]] = mapped_column(String(64))
    ranker_version: Mapped[Optional[str]] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    __table_args__ = (
        Index(
            "ix_discover_interactions_rollup",
            "created_at",
            "surface",
            "category",
            "action",
        ),
        Index("ix_discover_interactions_item", "item_type", "item_id", "created_at"),
    )


class SearchQueryLog(Base):
    """Append-only log of /api/events/search queries (#239 Item 4).

    Lightweight instrumentation to see what people actually search for, whether it
    returns results, and which result leads — feeding the Instant Answers program
    (search miss = the #1 reliability failure class) and the search-sentinel gold
    set. Written fire-and-forget so it never adds latency to the search path;
    identity is best-effort (user_id when signed in, session_id from x-session-id)."""

    __tablename__ = "search_query_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    session_id: Mapped[Optional[str]] = mapped_column(String(100), index=True)
    query: Mapped[str] = mapped_column(String(300), nullable=False)
    result_count: Mapped[Optional[int]] = mapped_column(Integer)
    top_result_id: Mapped[Optional[int]] = mapped_column(Integer)
    #: #1916: provenance recorded AT WRITE TIME — the verbatim `x-bainluck-origin`
    #: header, lowercased and truncated to 64. NULL means "no stamp", never "human":
    #: rows written before the stamp shipped, and writers that do not stamp, are
    #: unknown and must read as unknown (gotcha #53). `'user'` is stored as a literal
    #: string so humanity is assertable POSITIVELY, which the existing
    #: `session_id IS NOT NULL` proxy in `_USER_HEAD_SQL` cannot do — that infers
    #: attestation from a side effect of client code, and LAT-P102 measured the
    #: consequence at 13 attested rows out of 4,257.
    origin: Mapped[Optional[str]] = mapped_column(String(64))
    #: #4836 (latency's ask, folded into #1916's migration so one attended DDL slot
    #: covers both): which SECTION `top_result_id` came out of — `'event'`, `'team'`,
    #: `'futures'` or `'event_concept'`. `top_result_id` alone is ambiguous across
    #: tables, so LAT-P117 deliberately left it NULL whenever a search was led by
    #: anything but an event; that is 556 of 1,261 answered searches (44%) over 7
    #: days. NULL here keeps meaning "not recorded", never "led by an event".
    #: Nothing writes it in this commit — the write site is latency's follow-up.
    top_result_kind: Mapped[Optional[str]] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class DiscoverReviewDecision(Base):
    """Admin decisions on aggregate Discover engagement signals."""

    __tablename__ = "discover_review_decisions"

    id: Mapped[int] = mapped_column(primary_key=True)
    item_type: Mapped[str] = mapped_column(String(20), nullable=False)
    item_id: Mapped[str] = mapped_column(String(100), nullable=False)
    item_name: Mapped[Optional[str]] = mapped_column(String(300))
    category: Mapped[Optional[str]] = mapped_column(String(80), index=True)
    surface: Mapped[Optional[str]] = mapped_column(String(20))
    auth_segment: Mapped[Optional[str]] = mapped_column(String(20))
    family_key: Mapped[Optional[str]] = mapped_column(String(300))
    archetype: Mapped[Optional[str]] = mapped_column(String(80))
    decision: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    admin_notes: Mapped[Optional[str]] = mapped_column(Text)
    features: Mapped[Optional[dict]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    __table_args__ = (
        Index(
            "ix_discover_review_decisions_item", "item_type", "item_id", "created_at"
        ),
    )


class DiscoverGroundTruthDiagnostic(Base):
    """Persisted Discover ground-truth hit/miss diagnostics."""

    __tablename__ = "discover_ground_truth_diagnostics"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    source_group: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    source: Mapped[Optional[str]] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    item_name: Mapped[str] = mapped_column(String(500), nullable=False)
    feed_name: Mapped[Optional[str]] = mapped_column(String(500))
    category: Mapped[Optional[str]] = mapped_column(String(100), index=True)
    probability: Mapped[Optional[str]] = mapped_column(String(250))
    source_url: Mapped[Optional[str]] = mapped_column(Text)
    published_at: Mapped[Optional[str]] = mapped_column(String(50))
    rank: Mapped[Optional[int]] = mapped_column(Integer)
    score: Mapped[Optional[int]] = mapped_column(Integer)
    quality_class: Mapped[Optional[str]] = mapped_column(String(40))
    archetype: Mapped[Optional[str]] = mapped_column(String(80))
    family_key: Mapped[Optional[str]] = mapped_column(String(300))
    story_key: Mapped[Optional[str]] = mapped_column(String(300))
    triage_bucket: Mapped[Optional[str]] = mapped_column(String(80), index=True)
    recommended_action: Mapped[Optional[str]] = mapped_column(Text)
    matched_market_id: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    trace_status: Mapped[Optional[str]] = mapped_column(String(80), index=True)
    trace_summary: Mapped[Optional[str]] = mapped_column(Text)
    db_match_count: Mapped[Optional[int]] = mapped_column(Integer)
    raw: Mapped[Optional[dict]] = mapped_column(JSONB)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    __table_args__ = (
        Index(
            "ix_discover_gt_diag_run_group",
            "run_id",
            "source_group",
            "status",
        ),
        Index(
            "ix_discover_gt_diag_captured",
            "captured_at",
            "source_group",
            "triage_bucket",
        ),
    )


class RankingSlateSnapshot(Base):
    """#12095 (Decide 37-B): one served ranking slate, as a single document.

    The served order (item keys) and up to 500 candidates with the features the
    ranker had and the truth-gate flags (``app/utils/ranking_eval.py``).
    ``slate_id`` is the deck's ``edition`` token, which events carry, so the
    two join. No foreign keys: nothing here may lock a hot table. 90-day
    retention, enforced by the writer.
    """

    __tablename__ = "ranking_slate_snapshots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    surface: Mapped[str] = mapped_column(String(32), nullable=False)
    slate_id: Mapped[str] = mapped_column(String(64), nullable=False)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ranker_version: Mapped[str] = mapped_column(String(64), nullable=False)
    served_order: Mapped[list] = mapped_column(JSONB, nullable=False)
    candidates: Mapped[list] = mapped_column(JSONB, nullable=False)
    summary: Mapped[dict] = mapped_column(JSONB, nullable=False)

    __table_args__ = (
        Index("ix_ranking_slates_surface_captured", "surface", "captured_at"),
        Index("ix_ranking_slates_slate_id", "slate_id"),
    )


class RankingGrade(Base):
    """#12095 Phase 2: one grader's grade for one card of one captured slate.

    Written by the admin grading page; ``tools/ranking/grades.py export`` copies
    them to ``evals/ranking/grades/<date>-<surface>-<grader>.json``, the store
    the scorecard reads. ``expert`` False marks a non-expert (kid) grader, kept
    apart from the founder grades. No foreign keys.
    """

    __tablename__ = "ranking_grades"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    slate_id: Mapped[str] = mapped_column(String(64), nullable=False)
    surface: Mapped[str] = mapped_column(String(32), nullable=False)
    grader: Mapped[str] = mapped_column(String(40), nullable=False)
    expert: Mapped[bool] = mapped_column(Boolean, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    item_key: Mapped[str] = mapped_column(String(120), nullable=False)
    grade: Mapped[str] = mapped_column(String(16), nullable=False)
    note: Mapped[Optional[str]] = mapped_column(String(300))
    served_card_json: Mapped[Optional[dict]] = mapped_column(JSONB)
    graded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "grade IN ('shareable', 'interesting', 'neither', 'dull', 'great')",
            name="ck_ranking_grades_grade",
        ),
        Index("ix_ranking_grades_slate", "slate_id", "grader"),
        Index("ix_ranking_grades_graded_at", "graded_at"),
    )


class DiscoverCandidateSnapshot(Base):
    """Daily snapshot of the pre-ranking Discover candidate pool (#142/RANK-2).

    One row per scored futures candidate per run. Persists the served rank plus
    the per-candidate interestingness features and RANK-1 score anatomy so the
    offline replay runner can re-rank a frozen pool under a different config and
    diff top-K vs (i) the served ordering, (ii) the human-label gold set, and
    (iii) classifier metrics. Bounded per run and purged after ~30 days.
    """

    __tablename__ = "discover_candidate_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    market_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    item_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="futures"
    )
    served_rank: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    name: Mapped[Optional[str]] = mapped_column(String(500))
    category: Mapped[Optional[str]] = mapped_column(String(100), index=True)
    source: Mapped[Optional[str]] = mapped_column(String(50))
    quality_class: Mapped[Optional[str]] = mapped_column(String(40))
    family_key: Mapped[Optional[str]] = mapped_column(String(300))
    story_key: Mapped[Optional[str]] = mapped_column(String(300))
    # served ordering value (post interestingness blend, uncapped float — #141)
    rank_score: Mapped[Optional[float]] = mapped_column(Float)
    # served capped display score
    display_score: Mapped[Optional[int]] = mapped_column(Integer)
    # anonymous pre-blend uncapped ranking score (from the tracer) — the base the
    # replay runner re-blends a different interestingness weight/blend against
    pre_blend_rank_score: Mapped[Optional[float]] = mapped_column(Float)
    # category base term, so replay can apply a base-score override cleanly
    category_base: Mapped[Optional[float]] = mapped_column(Float)
    interestingness_score: Mapped[Optional[float]] = mapped_column(Float)
    # MarketInterestingnessInputs source dict (for recomputing under new weights)
    features: Mapped[Optional[dict]] = mapped_column(JSONB)
    # full RANK-1 score_anatomy for explainability
    anatomy: Mapped[Optional[dict]] = mapped_column(JSONB)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    __table_args__ = (
        Index("ix_discover_candidate_snap_run", "run_id", "served_rank"),
        Index("ix_discover_candidate_snap_captured", "captured_at", "market_id"),
    )


class ExternalCuratorGroundTruthItem(Base):
    """Reviewed external-curator/social ground-truth rows for Discover audits."""

    __tablename__ = "external_curator_ground_truth_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    dedupe_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    source: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    category: Mapped[Optional[str]] = mapped_column(String(100), index=True)
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    probability: Mapped[Optional[str]] = mapped_column(String(250))
    hook: Mapped[Optional[str]] = mapped_column(Text)
    url: Mapped[Optional[str]] = mapped_column(Text)
    published_at: Mapped[Optional[str]] = mapped_column(String(50))
    platform: Mapped[Optional[str]] = mapped_column(String(50), index=True)
    handle: Mapped[Optional[str]] = mapped_column(String(100), index=True)
    engagement: Mapped[Optional[str]] = mapped_column(String(100))
    evidence: Mapped[Optional[str]] = mapped_column(Text)
    confidence: Mapped[Optional[str]] = mapped_column(String(20), index=True)
    extraction_notes: Mapped[Optional[str]] = mapped_column(Text)
    review_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="accepted", index=True
    )
    raw: Mapped[Optional[dict]] = mapped_column(JSONB)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        index=True,
    )

    __table_args__ = (
        Index(
            "ix_external_curator_gt_source_date",
            "source",
            "published_at",
        ),
    )


class BugReport(Base):
    """User-submitted bug reports via rage shake."""

    __tablename__ = "bug_reports"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    user_email: Mapped[Optional[str]] = mapped_column(String(255))
    session_id: Mapped[Optional[str]] = mapped_column(String(100))
    description: Mapped[Optional[str]] = mapped_column(Text)
    screenshot_base64: Mapped[Optional[str]] = mapped_column(Text)
    app_state: Mapped[Optional[dict]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), default="new", index=True)
    category: Mapped[Optional[str]] = mapped_column(String(30))
    admin_notes: Mapped[Optional[str]] = mapped_column(Text)
    backlog_ref: Mapped[Optional[str]] = mapped_column(String(20))
    resolution_summary: Mapped[Optional[str]] = mapped_column(Text)
    notification_sent_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class PredictionChallenge(Base):
    """Friend challenge: shareable Higher/Lower prediction link."""

    __tablename__ = "prediction_challenges"

    id: Mapped[int] = mapped_column(primary_key=True)
    creator_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id"), index=True
    )
    creator_session_id: Mapped[Optional[str]] = mapped_column(String(100))
    challenge_code: Mapped[str] = mapped_column(
        String(20), unique=True, nullable=False, index=True
    )
    market_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("futures_markets.id"), nullable=False
    )
    market_name: Mapped[Optional[str]] = mapped_column(Text)
    creator_guess: Mapped[str] = mapped_column(String(10), nullable=False)
    creator_threshold: Mapped[int] = mapped_column(Integer, nullable=False)
    friend_guess: Mapped[Optional[str]] = mapped_column(String(10))
    friend_session_id: Mapped[Optional[str]] = mapped_column(String(100))
    actual_probability: Mapped[Optional[float]] = mapped_column(Numeric)
    creator_correct: Mapped[Optional[bool]] = mapped_column(Boolean)
    friend_correct: Mapped[Optional[bool]] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    # Relationships
    market: Mapped["FuturesMarket"] = relationship()
    creator: Mapped[Optional["User"]] = relationship()


class DeviceToken(Base):
    """APNS/FCM device tokens for push notifications."""

    __tablename__ = "device_tokens"
    __table_args__ = (UniqueConstraint("device_token", name="uq_device_tokens_token"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    device_token: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    platform: Mapped[str] = mapped_column(
        String(10), nullable=False
    )  # "ios" or "macos"
    # Which KIND of token this row holds (Queue 311 / #1159). "apns" is a raw
    # APNS hex token, which FCM's messaging.send() REJECTS; "fcm" is a Firebase
    # registration token, the only kind that can actually be sent to. The server
    # default makes every pre-existing row self-describe correctly as the
    # unsendable APNS token it is — no backfill script needed.
    #
    # Deliberately its own column rather than an overloaded platform="ios_fcm":
    # that fits in String(10) and would work, which is what makes it tempting,
    # but it destroys `platform` as a platform axis (gotcha #40's class of "one
    # column means two things").
    #
    # NOTE: one device legitimately produces TWO rows here — an apns row and an
    # fcm row — because they are two different tokens and the unique constraint
    # is on the token. Anything counting DEVICES must count distinct
    # (user_id, platform), never rows.
    token_kind: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default="apns", default="apns"
    )  # "apns" or "fcm"
    user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id"), index=True
    )
    session_id: Mapped[Optional[str]] = mapped_column(String(100), index=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Relationships
    user: Mapped[Optional["User"]] = relationship()


class FeaturedMarketCapture(Base):
    """Daily capture of Kalshi/Polymarket front-page/featured markets.

    Used as advisory ground truth for Discover ranking review.
    Captures are based on top-volume markets since neither API
    exposes a dedicated "featured" endpoint.
    """

    __tablename__ = "featured_market_captures"

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(
        String(40), nullable=False, index=True
    )  # kalshi_featured, polymarket_featured, manual
    captured_date: Mapped[str] = mapped_column(
        String(10), nullable=False, index=True
    )  # YYYY-MM-DD
    market_name: Mapped[str] = mapped_column(String(500), nullable=False)
    external_id: Mapped[Optional[str]] = mapped_column(
        String(200), index=True
    )  # Kalshi ticker or Polymarket condition_id
    matched_market_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("futures_markets.id"), index=True
    )
    category: Mapped[Optional[str]] = mapped_column(String(100), index=True)
    url: Mapped[Optional[str]] = mapped_column(Text)
    rank: Mapped[Optional[int]] = mapped_column(Integer)  # 1-based rank by volume
    volume_24h: Mapped[Optional[float]] = mapped_column(Numeric)
    probability: Mapped[Optional[float]] = mapped_column(Numeric)
    extra: Mapped[Optional[dict]] = mapped_column(JSONB)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    # Relationships
    matched_market: Mapped[Optional["FuturesMarket"]] = relationship()

    __table_args__ = (
        UniqueConstraint(
            "source",
            "captured_date",
            "external_id",
            name="uq_featured_capture_source_date_ext",
        ),
        Index(
            "ix_featured_capture_source_date",
            "source",
            "captured_date",
        ),
    )


class DiscoverPairwiseLabel(Base):
    """Pairwise preference label for Discover card ranking calibration.

    An admin reviewer sees two Discover cards side by side and picks which
    is more interesting. These explicit editorial preferences can later
    be used to calibrate feed ranking scores.
    """

    __tablename__ = "discover_pairwise_labels"

    id: Mapped[int] = mapped_column(primary_key=True)
    reviewer: Mapped[str] = mapped_column(String(100), nullable=False)
    card_a_market_id: Mapped[int] = mapped_column(
        ForeignKey("futures_markets.id"), nullable=False
    )
    card_b_market_id: Mapped[int] = mapped_column(
        ForeignKey("futures_markets.id"), nullable=False
    )
    card_a_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    card_b_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    choice: Mapped[str] = mapped_column(
        String(10), nullable=False
    )  # 'a', 'b', 'both', 'neither', 'skip'
    pair_id: Mapped[Optional[str]] = mapped_column(
        String(100), nullable=True, index=True
    )
    pair_strategy: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    surface: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    batch_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    confidence: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    ranking_error: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    card_a_snapshot: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    card_b_snapshot: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Relationships
    card_a_market: Mapped["FuturesMarket"] = relationship(
        foreign_keys=[card_a_market_id]
    )
    card_b_market: Mapped["FuturesMarket"] = relationship(
        foreign_keys=[card_b_market_id]
    )


class RankingJudgment(Base):
    """Human judgment on a feed card from the Discover admin review.

    Labels (love/fine/bad/kill) with reason tags and optional pairwise
    comparisons. Captures the scoring context at review time so judgments
    can be used for scorer regression tests.
    """

    __tablename__ = "ranking_judgments"

    id: Mapped[int] = mapped_column(primary_key=True)
    date: Mapped[date] = mapped_column(Date, server_default=func.current_date())
    surface: Mapped[str] = mapped_column(String(50), default="discover")
    rank_seen: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    item_type: Mapped[str] = mapped_column(String(20), default="futures")
    market_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("futures_markets.id"), nullable=True
    )
    event_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("events.id"), nullable=True
    )
    market_name: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    label: Mapped[str] = mapped_column(String(10), nullable=False)
    reason_tags: Mapped[Optional[list]] = mapped_column(ARRAY(String), default=[])
    better_than: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    worse_than: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    score_at_review: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    category_at_review: Mapped[Optional[str]] = mapped_column(
        String(100), nullable=True
    )
    archetype_at_review: Mapped[Optional[str]] = mapped_column(
        String(100), nullable=True
    )
    quality_class_at_review: Mapped[Optional[str]] = mapped_column(
        String(50), nullable=True
    )
    headline_at_review: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    feed_request_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    label_metadata: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    fixable_interesting: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    repair_type: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    repair_target_entity: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    repair_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reviewer: Mapped[str] = mapped_column(String(100), default="alex")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class CurationSignal(Base):
    """Quick boost/demote signal from the curator (iOS Share Sheet or admin)."""

    __tablename__ = "curation_signals"

    id: Mapped[int] = mapped_column(primary_key=True)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    source_platform: Mapped[Optional[str]] = mapped_column(String(30))
    market_ticker: Mapped[Optional[str]] = mapped_column(String(200), index=True)
    signal: Mapped[str] = mapped_column(String(20), nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    source_device: Mapped[Optional[str]] = mapped_column(String(30))
    processed: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    market_id: Mapped[Optional[int]] = mapped_column(ForeignKey("futures_markets.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class DiscoverLabelEvalRun(Base):
    """Persisted offline eval runs for human-labeled Discover ranking data."""

    __tablename__ = "discover_label_eval_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True
    )
    eval_name: Mapped[str] = mapped_column(
        String(80), nullable=False, default="discover_label_gold_set"
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="ok", index=True
    )
    input_source: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    dataset_window_start: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    dataset_window_end: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    surface: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    reviewer: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    top_k: Mapped[int] = mapped_column(Integer, nullable=False, default=20)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tapworthy_at_k: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    boring_rate_at_k: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    duplicate_family_rate_at_k: Mapped[Optional[float]] = mapped_column(
        Float, nullable=True
    )
    unclear_rate_at_k: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    bad_explanation_rate_at_k: Mapped[Optional[float]] = mapped_column(
        Float, nullable=True
    )
    bad_image_rate_at_k: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    broad_appeal_at_k: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    fixable_interest_rate_at_k: Mapped[Optional[float]] = mapped_column(
        Float, nullable=True
    )
    tapworthy_recall_at_k: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    metric_summary: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    category_breakdowns: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    notable_regressions: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list
    )
    eval_metadata: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    __table_args__ = (
        Index("ix_discover_label_eval_name_captured", "eval_name", "captured_at"),
        Index("ix_discover_label_eval_status_captured", "status", "captured_at"),
    )


class DnplAuthority(Base):
    """One durable ordering domain; Redis is never allowed to recreate it."""

    __tablename__ = "dnpl_authority"
    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    protocol: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    incarnation: Mapped[int] = mapped_column(BigInteger, nullable=False)
    namespace: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    operation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    state: Mapped[str] = mapped_column(String(9), nullable=False)
    redis_run_id: Mapped[str] = mapped_column(String(40), nullable=False)
    redis_master_replid: Mapped[str] = mapped_column(String(40), nullable=False)
    policy_fingerprint: Mapped[str] = mapped_column(String(128), nullable=False)

    activation_step: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")
    activation_bootstrap: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))

    __table_args__ = (
        CheckConstraint("activation_step BETWEEN 0 AND 2", name="dnpl_activation_step"),
        CheckConstraint("id = 1 AND protocol = 3", name="dnpl_authority_singleton"),
        CheckConstraint(
            "incarnation BETWEEN 0 AND 9007199254740991", name="dnpl_authority_range"
        ),
        CheckConstraint(
            "state IN ('preparing', 'ready', 'disabled')", name="dnpl_authority_state"
        ),
        CheckConstraint(
            "(incarnation = 0 AND state = 'disabled' AND "
            "namespace = '00000000-0000-0000-0000-000000000000'::uuid AND "
            "operation_id = '00000000-0000-0000-0000-000000000000'::uuid AND "
            "redis_run_id = '' AND redis_master_replid = '' AND policy_fingerprint = '') OR "
            "(incarnation > 0 AND namespace <> '00000000-0000-0000-0000-000000000000'::uuid AND "
            "operation_id <> '00000000-0000-0000-0000-000000000000'::uuid AND "
            "redis_run_id ~ '^[0-9a-f]{40}$' AND redis_master_replid ~ '^[0-9a-f]{40}$' AND "
            "length(policy_fingerprint) BETWEEN 1 AND 128)",
            name="dnpl_authority_identity",
        ).ddl_if(dialect="postgresql"),
    )


class DnplNamespaceRetirement(Base):
    """One exact predecessor retained until guarded cleanup is acknowledged."""

    __tablename__ = "dnpl_namespace_retirement"
    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    protocol: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    incarnation: Mapped[int] = mapped_column(BigInteger, nullable=False)
    namespace: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    operation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    state: Mapped[str] = mapped_column(String(9), nullable=False)
    redis_run_id: Mapped[str] = mapped_column(String(40), nullable=False)
    redis_master_replid: Mapped[str] = mapped_column(String(40), nullable=False)
    policy_fingerprint: Mapped[str] = mapped_column(String(128), nullable=False)

    __table_args__ = (
        CheckConstraint("incarnation > 0", name="dnpl_retirement_allocated"),
        CheckConstraint("id = 1 AND protocol = 3", name="dnpl_authority_singleton"),
        CheckConstraint(
            "incarnation BETWEEN 0 AND 9007199254740991", name="dnpl_authority_range"
        ),
        CheckConstraint(
            "state IN ('preparing', 'ready', 'disabled')", name="dnpl_authority_state"
        ),
        CheckConstraint(
            "(incarnation = 0 AND state = 'disabled' AND "
            "namespace = '00000000-0000-0000-0000-000000000000'::uuid AND "
            "operation_id = '00000000-0000-0000-0000-000000000000'::uuid AND "
            "redis_run_id = '' AND redis_master_replid = '' AND policy_fingerprint = '') OR "
            "(incarnation > 0 AND namespace <> '00000000-0000-0000-0000-000000000000'::uuid AND "
            "operation_id <> '00000000-0000-0000-0000-000000000000'::uuid AND "
            "redis_run_id ~ '^[0-9a-f]{40}$' AND redis_master_replid ~ '^[0-9a-f]{40}$' AND "
            "length(policy_fingerprint) BETWEEN 1 AND 128)",
            name="dnpl_authority_identity",
        ).ddl_if(dialect="postgresql"),
    )


class DnplAutoRebindEvent(Base):
    """Durable log of automatic DNPL rebinds on Redis primary switch (#14652)."""

    __tablename__ = "dnpl_auto_rebind_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    bound_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    old_incarnation: Mapped[int] = mapped_column(BigInteger, nullable=False)
    new_incarnation: Mapped[int] = mapped_column(BigInteger, nullable=False)
    redis_run_id: Mapped[str] = mapped_column(String(40), nullable=False)
    redis_master_replid: Mapped[str] = mapped_column(String(40), nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)

    __table_args__ = (
        Index("ix_dnpl_auto_rebind_events_bound_at", "bound_at"),
    )


class DurableStateSnapshot(Base):
    """Cross-process last-good state that must outlive Redis (Queue 298, #1512).

    ONE narrow row per artifact identity — the calibration payload and each
    sentinel's verdict scorecard. Deliberately generic and deliberately small:
    C117 found no existing durable-state primitive to reuse, and ruled that the
    domain JSONB tables must not be repurposed for it.

    Not a history table. Each identity keeps exactly its latest trustworthy
    generation, replaced in one atomic statement guarded by ``generation``, so a
    slow/failed writer can never destroy a newer good copy (see
    ``app.services.durable_snapshots.publish_snapshot``).
    """

    __tablename__ = "durable_state_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    #: Stable artifact name, e.g. ``calibration:main`` / ``sentinel:flow``.
    identity: Mapped[str] = mapped_column(
        String(120), unique=True, nullable=False, index=True
    )
    #: The PAYLOAD's contract version (calibration's population_version, a
    #: sentinel's scorecard version) — not the envelope format version.
    schema_version: Mapped[str] = mapped_column(String(60), nullable=False)
    #: Monotonic build ordering; epoch-ms of ``generated_at`` (see
    #: ``durable_state.generation_for``). Guards the atomic replace.
    generation: Mapped[int] = mapped_column(BigInteger, nullable=False)
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    #: sha256 of the canonical payload — catches a torn write that still parses.
    checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    #: False means "do not serve this": a partial build that was recorded but is
    #: not a trustworthy answer.
    complete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    #: Producer that wrote it, for provenance on the served payload.
    source: Mapped[str] = mapped_column(String(80), nullable=False, default="unknown")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class TypeaheadIndex(Base):
    """Option D (#1866): ONE narrow searchable row per entity, so the typeahead
    working set FITS IN THE POOL.

    THE MECHANISM, which is a residency argument and not a read-volume one.
    LAT-P062 cut DB-wide physical reads 79.1 -> 34.50 MB/s (a 56% cut against a
    predicted 21%) and the typeahead tail did not move at all — bootstrap 95% CI
    [+25.9%, +111.7%], 0.00% of resamples reaching the 30% that would have
    halted. Freeing 44.6 MB/s moved the tail NOT AT ALL. The binding constraint
    is that the typeahead trigram surface is 688.6 MB against a 1 GiB
    ``shared_buffers`` that also serves every other query in the product — 67.2%
    of the pool, evicted continuously by everything. This table is the same
    recall over a working set small enough that the clock-sweep keeps it.

    WHY EVERY COLUMN IS THE WIDTH IT IS. The heap width IS the feature; a wide
    row here is not a style preference, it is the mechanism failing. The sketch
    in ``docs/audits/latency/lat-p063-option-d-mechanism-and-prediction.md``
    assumed ~120 B/row => ~46 MB heap. This schema is honestly ~177 B/row =>
    **~67 MB** at ~380k rows (see the migration docstring for the arithmetic).
    That is a real +21 MB against the registered sketch and it is recorded
    rather than quietly absorbed: D3's bar (< 200 MB total, HALT at > 350 MB)
    still passes, with less margin than the sketch implied.

    Two width decisions are load-bearing:

    * ``content_hash`` is a **BIGINT**, not the sha256 hex a hash column usually
      is. 64 hex chars would cost 64 B/row — **24 MB of pure drift-detection
      overhead**, more than a third of the heap this table is trying to be. A
      64-bit digest is ample for detecting an entity's projection changing.
    * ``rank_hint`` is ``REAL`` (4 B), not ``Float``/double (8 B). It is a
      ranking nudge, never an arithmetic result.

    THIS TABLE IS A SECOND COPY OF TRUTH, so it ships with a sentinel or it does
    not ship (D4, and it is not negotiable). #1866's whole history is
    instruments that reported success while doing nothing: a trade backfill that
    recorded SUCCESS every 6 h for ten weeks while recovering nothing
    (gotcha #53), a warmer whose ``fresh`` skip could never fire, two tests that
    passed while asserting a model production had refuted. A denormalised index
    that silently goes stale is a WORSE defect than the slow query it replaced,
    because the slow query was at least correct. See
    ``app.tasks.typeahead_index``.

    NOTHING READS THIS TABLE YET, and that is deliberate, not unfinished. The
    registered D3 halt says "> 350 MB ⇒ the sizing model is wrong; re-derive
    **before building the read path**" — so the read path is gated on a
    measurement that cannot be taken until this table exists and is populated in
    production. Building it now would be building through a halt gate.
    """

    __tablename__ = "typeahead_index"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)

    #: Which source table this row projects. One of
    #: ``app.tasks.typeahead_index.ENTITY_TYPES``.
    entity_type: Mapped[str] = mapped_column(String(24), nullable=False)
    #: The source row's primary key, as text. Text because concepts and hubs are
    #: slug-keyed while teams/events/markets are integer-keyed, and one column
    #: that means "the source id" beats two nullable ones that drift apart.
    entity_id: Mapped[str] = mapped_column(String(120), nullable=False)

    #: What the dropdown shows. Never matched against — see ``search_text``.
    display_text: Mapped[str] = mapped_column(String(300), nullable=False)
    #: The lowercased haystack the trigram GIN indexes: name + aliases +
    #: abbreviation + (for events) both team names. Matching reads ONLY this, so
    #: recall equivalence with the surface it replaces is a property of the
    #: BUILDER, and it is what D2's 46 armed gold probes prove.
    search_text: Mapped[str] = mapped_column(Text, nullable=False)

    #: Denormalised for cheap filtering/ordering; nullable because concepts and
    #: cross-sport markets legitimately have none.
    sport_key: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    #: Prominence nudge for ordering the candidate pool. REAL on purpose (4 B).
    rank_hint: Mapped[float] = mapped_column(
        Float(precision=24), nullable=False, default=0.0
    )

    #: 64-bit digest of the projected content (see ``project_*`` in the builder).
    #: Equal hash => the projection is unchanged => the row is not rewritten and
    #: the sentinel counts it clean. This is the drift signal.
    content_hash: Mapped[int] = mapped_column(BigInteger, nullable=False)

    #: False = tombstoned (the source row went away or left the searchable set).
    #: Kept rather than deleted so a reconcile pass is idempotent and so the
    #: sentinel can tell "removed on purpose" from "never built".
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    #: Last time the builder confirmed this row against its source — whether or
    #: not it changed. The sentinel's staleness read is over THIS, not over
    #: ``updated_at``-style "last write", because a row that is correct and
    #: re-verified is fresh while a row that is correct and unvisited is not.
    refreshed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("entity_type", "entity_id", name="uq_typeahead_index_entity"),
        # The reconcile cursor's ordering, and the sentinel's staleness scan.
        Index("ix_typeahead_index_type_refreshed", "entity_type", "refreshed_at"),
    )


class SettlementCapture(Base):
    """What a settlement source SAID, recorded before its retention window closes.

    Queue 389 Item 1 (#2077). Append-only, additive, and deliberately **write-only
    with respect to grading**: nothing in the capture path may write
    ``futures_outcomes.is_winner``. The capture answers "what did the source say,
    and when did we ask" — a separate, later, reviewable step decides what to do
    about it.

    WHY A TABLE AND NOT A JSONB COLUMN. Three reasons, in order of weight:

    1. **The population is the point.** C-CLIFF-CENSUS-1 dates the whole burn-down
       (273,682 verifiable-missing across five buckets, the oldest expiring
       2026-08-28 and the largest 2026-11-03). Answering "which buckets have we
       saved" is a GROUP BY, and a JSONB blob hanging off ``futures_markets``
       cannot be grouped without a scan of the table we are auditing.
    2. **Captures are plural per market.** A market probed at 60 days remaining and
       re-probed at 10 produces two records, and the second must not overwrite the
       first — an ``AMBIGUOUS_EMPTY`` that later resolves to ``SETTLED`` is exactly
       the history the audit needs.
    3. **``DurableStateSnapshot`` is explicitly not this.** It is one latest row per
       identity, and C117 ruled that domain JSONB tables must not be repurposed as
       durable-state primitives. The same reasoning forbids the reverse.

    The row records the **raw response**, not just the parse. A parse can be wrong;
    a recorded body lets a later reader re-derive the verdict without re-probing a
    source that may by then have purged the record. That is the whole insurance
    policy: the capture window closes permanently, so what we fail to store today
    is not recoverable at any price tomorrow.
    """

    __tablename__ = "settlement_captures"

    id: Mapped[int] = mapped_column(primary_key=True)

    #: The market whose settlement we probed. Indexed for the per-market history
    #: read; NOT unique, because re-probes are the point (see reason 2 above).
    market_id: Mapped[int] = mapped_column(
        ForeignKey("futures_markets.id", ondelete="CASCADE"), nullable=False, index=True
    )

    #: ``kalshi`` / ``polymarket`` / ``datagolf``.
    source: Mapped[str] = mapped_column(String(40), nullable=False)

    #: The EXACT settlement key used — the full Kalshi ticker or the Polymarket
    #: ``conditionId``/event id. Recorded rather than re-derived because
    #: C-WINNER-TRUTH-1 got a false mismatch rate from a truncated ticker, and a
    #: capture whose key cannot be reproduced cannot be re-checked.
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)

    #: One of ``app.utils.settlement_truth.Disposition``. Stored as text rather
    #: than a PG enum so adding a disposition is a code change, not a migration —
    #: the vocabulary is expected to grow as new response shapes are met.
    disposition: Mapped[str] = mapped_column(String(40), nullable=False, index=True)

    #: The source's own winning-outcome label, verbatim and un-normalised.
    #: **NULL unless ``disposition == 'settled'``** — enforced by a CHECK
    #: constraint below, so the invariant survives a caller that forgets it.
    winning_outcome: Mapped[Optional[str]] = mapped_column(Text)

    #: Which HTTP channel actually answered (``kalshi_market``, ``kalshi_event``,
    #: ``gamma``, ``clob``). Provenance: a Gamma claim and a CLOB claim have
    #: different retention and different reliability.
    answered_by: Mapped[Optional[str]] = mapped_column(String(40))

    #: Every channel consulted with its HTTP status, in order. This is what makes
    #: the gotcha #53 disambiguation auditable rather than merely asserted.
    channels: Mapped[Optional[dict]] = mapped_column(JSONB)

    #: The raw bodies, keyed by channel, truncated by the writer. Constraint (a).
    raw_response: Mapped[Optional[dict]] = mapped_column(JSONB)

    #: Human-readable WHY, always populated for a non-settled disposition.
    reason: Mapped[Optional[str]] = mapped_column(Text)

    #: Why this market entered the sweep — one of
    #: ``settlement_truth.CANDIDATE_REASONS``. A candidate reason is a reason to
    #: LOOK, never evidence: ``scores_derivable`` in particular is a guess wearing
    #: arithmetic, because closed events keep frozen mid-game scores.
    candidate_reason: Mapped[str] = mapped_column(String(40), nullable=False)

    #: Days of retention left at the moment of capture, per
    #: ``kalshi_retention.days_until_purge``. Negative means we probed past the
    #: measured cliff on purpose. This is the column the burn-down groups on.
    days_remaining_at_capture: Mapped[Optional[int]] = mapped_column(Integer)

    #: Which sweep run wrote this, so a bad run is identifiable and excludable
    #: wholesale without guessing from timestamps.
    sweep_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    #: Version of the PROBE PROTOCOL that produced the disposition. If the
    #: classifier's rules change, old rows must not be silently re-read under the
    #: new vocabulary — they were produced by a different question.
    protocol_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )

    __table_args__ = (
        # The invariant of the whole design, enforced by the DATABASE and not only
        # by the dataclass: a settlement may exist only under the disposition that
        # licenses it. A caller that bypasses the writer still cannot record a
        # winner it was not told.
        CheckConstraint(
            "(disposition = 'settled') = (winning_outcome IS NOT NULL)",
            name="ck_settlement_capture_winner_requires_settled",
        ),
        # The burn-down read: "what have we saved, per bucket, per source".
        Index("ix_settlement_captures_sweep_disp", "sweep_id", "disposition"),
        # The re-probe read: newest capture per market.
        Index("ix_settlement_captures_market_time", "market_id", "captured_at"),
    )


class EventProviderAnchor(Base):
    """One provider id, one event — the channel ruling 048's drain clause needs.

    The table shipped EMPTY on 2026-08-24 (migration ``anchors_and_captures``,
    #1946 / #2119 / #2114) and had no ORM model, so nothing could read or write
    it from application code. That is why the measured state on 2026-08-25 was
    **0 rows**, and why gotcha #32's bounding clause — *"id-keyed reconciliation
    drains the duplicate when an id arrives"* — was still prose eleven months
    after it was written.

    WHAT A ROW MEANS. Exactly one thing: *provider ``source`` calls this event
    ``source_id``, and that id is of kind ``id_kind``.* It is a correspondence
    record, not a merge instruction and not a claim of quality. The registry
    reads it as cascade Step 2 (cross-source id), which is ruling 048 **arm A**
    — a SHARED id — reached through the channel instead of through one of the
    three id columns that happen to exist on ``events``. Arm A never needed
    ``schedule_derived`` and still does not; this widens nothing.

    WHY ``id_kind`` IS THE LOAD-BEARING COLUMN. **Only ``id_kind='game'`` may
    anchor an absorption.** A Kalshi player-prop ticker and a Polymarket
    ``conditionId`` are ``market``; a Polymarket event id is ``container``. All
    three are worth recording, because they are how an anchor is *discovered* —
    but only one of them asserts "these two rows are the same game". A table
    that stored all three without saying which kind they are would rebuild
    ruling 048's original defect with better indexing.

    WHY THE UNIQUE INDEX IS ALSO THE DUPLICATE DETECTOR. ``(source, source_id,
    id_kind)`` is unique, so a second event trying to claim an id that is
    already bound cannot succeed. The conflict is not an error to swallow — it
    is the *first* moment the system holds proof that two rows are one game,
    keyed on an id rather than guessed from names and a time window. The writer
    in ``app/services/anchor_channel.py`` reads that conflict deliberately and
    reports ``COLLISION``.

    ``source_id`` IS NAMESPACE-QUALIFIED, NEVER BARE. It is a plain
    ``VARCHAR(200)`` with no per-provider structure, so two different games can
    collide on one key unless the writer qualifies it. Alex ruled the Kalshi
    instance on 2026-08-21 (#1946 Item 7): a bare game-id token collides at
    0.0404%, so a Kalshi anchor is written only as ``sport_key:game_id``.
    ``app/utils/provider_anchor_keys.py`` applies that rule to every provider,
    including the StatPal namespace split (6-digit vs 10-digit fixture ids under
    one column name) that produced the 21 conflicting duplicate groups on #2213.
    Callers must build keys with that module. Never hand-format a ``source_id``.
    """

    __tablename__ = "event_provider_anchors"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)

    #: The event this provider id names. ``CASCADE`` on delete: an anchor to a
    #: row that no longer exists is not history, it is a dangling assertion that
    #: a later absorption would act on.
    event_id: Mapped[int] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), nullable=False, index=True
    )

    #: ``odds_api`` | ``espn`` | ``statpal`` | ``kalshi`` | ``polymarket``.
    source: Mapped[str] = mapped_column(String(32), nullable=False)

    #: The namespace-qualified id. See the class docstring — never bare.
    source_id: Mapped[str] = mapped_column(String(200), nullable=False)

    #: ``game`` | ``market`` | ``container``. Only ``game`` may anchor.
    id_kind: Mapped[str] = mapped_column(String(32), nullable=False)

    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )

    #: Provenance of the claim that attached this anchor — which call site, and
    #: whether that claim was schedule-derived. Recorded because an anchor that
    #: cannot say who wrote it cannot be selectively withdrawn when a call site
    #: turns out to have been wrong, and ruling 048 exists because two call
    #: sites were wrong for months.
    claim_context: Mapped[Optional[dict]] = mapped_column(JSONB)

    __table_args__ = (
        # Identity, and the duplicate detector. ``id_kind`` is IN the key so one
        # value may legitimately appear as both a ``market`` and a ``container``
        # without colliding. Name matches the migration exactly.
        Index("uq_anchor_source_id", "source", "source_id", "id_kind", unique=True),
    )


class MarketMatchReceipt(Base):
    """What the matcher saw and decided, the last time it looked at a market.

    #2705 (step 1 of the durable matching program, #2693). The full argument for
    one-row-per-market, and for the reject reason being a closed enum, lives in
    ``app/utils/match_receipts.py`` — read that first.

    THE ROW IS A RECORD, NOT A CONSTRAINT. Nothing reads a receipt to decide a
    link. Deleting the table would change no matching behaviour and answer no
    questions; that asymmetry is the point. ``ON DELETE CASCADE`` on
    ``market_id`` because a receipt for a market that no longer exists is not
    history, it is a dangling answer to a question nobody can now ask.

    THE UNIQUE KEY IS THE DESIGN. ``market_id`` is unique, so an attempt is an
    upsert and the table is bounded by the market count (~450k), not by
    attempts (~2M/day at 96 cycles). ``attempt_count`` and ``first_attempted_at``
    keep the part of the history that answers a real question — *"this has been
    refused for the same reason 340 times since 8/28"* — without keeping 340
    near-identical rows to say it.

    ``last_attempted_at`` IS THE COVERAGE METRIC. ``max(now() -
    last_attempted_at)`` over open unlinked markets is the number that says
    whether "never attempted" is still possible. It is why the index on that
    column exists, and it is what the backlog pass (``PHASE_PASS3_BACKLOG``)
    orders on — NULLS FIRST, so a market with no receipt at all is always at
    the front of the queue.
    """

    __tablename__ = "market_match_receipts"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)

    #: The market this receipt explains. Unique — one receipt per market.
    market_id: Mapped[int] = mapped_column(
        ForeignKey("futures_markets.id", ondelete="CASCADE"), nullable=False
    )

    #: Denormalized from the market so the bus can answer "why is
    #: KXATPMATCH-… unattached" without a join, and so a receipt stays readable
    #: in an export.
    source: Mapped[str] = mapped_column(String(50), nullable=False)
    external_id: Mapped[Optional[str]] = mapped_column(String(200))
    market_name: Mapped[Optional[str]] = mapped_column(String(300))

    #: Which scan reached it: ``pass1_ticker`` | ``pass2_general`` |
    #: ``pass3_backlog``. A market that only ever shows ``pass3_backlog`` is one
    #: the ordinary scans never get to — that is a finding, not noise.
    phase: Mapped[str] = mapped_column(String(32), nullable=False)

    #: ``linked`` | ``rejected`` | ``unlinked`` | ``superseded_by_twin_merge``.
    #: The last two arrived with LINKLOSS-02 and are the only ones that describe
    #: a link that ENDED rather than an attempt to make one.
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)

    #: One of ``app.utils.match_receipts.REJECT_REASONS``, or NULL when linked.
    #: Indexed because every question the reconciliation job asks is a GROUP BY
    #: on this column.
    reject_reason: Mapped[Optional[str]] = mapped_column(String(40))

    #: The event this attempt linked to. Plain integer, no FK: a receipt should
    #: still be able to say "it linked to 15299648" after a twin cleanup has
    #: deleted 15299648 — that is exactly the forensic the Li–Vekic ghost-twin
    #: case needed.
    linked_event_id: Mapped[Optional[int]] = mapped_column(Integer)

    #: Where the link pointed BEFORE this attempt, on the attempts that ended or
    #: moved one. Read with ``linked_event_id``: ``(prev=42, linked=NULL)`` is a
    #: loss, ``(42, 91)`` a move, ``(NULL, 91)`` a first attach. Plain integer,
    #: no FK — for a twin merge the previous event is usually about to be
    #: deleted, and a receipt that vanishes with it is the forensic gone.
    previous_event_id: Mapped[Optional[int]] = mapped_column(Integer)

    #: One of ``app.utils.match_receipts.ACTORS`` — who ended or moved the link
    #: (``matcher_pass`` | ``twin_cleanup`` | ``settlement`` | ``admin_repair``).
    #: NULL when this attempt neither ended nor moved one.
    actor: Mapped[Optional[str]] = mapped_column(String(24))

    #: The candidates considered, best score first, with a per-candidate
    #: verdict. Capped at ``MAX_TRACE_CANDIDATES``.
    candidates: Mapped[Optional[list]] = mapped_column(JSONB, server_default="[]")

    #: Parsed matchup, ticker date, the time window actually searched, sport
    #: prefix — the inputs the decision was made on, so a wrong decision can be
    #: re-derived instead of re-guessed.
    detail: Mapped[Optional[dict]] = mapped_column(JSONB)

    first_attempted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    last_attempted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    #: The container this attempt was judged against, when the deciding pass was
    #: container assembly rather than the matcher (#2927). NULL for every
    #: receipt the matcher writes, which is all of them today.
    #:
    #: WHY THE COLUMN LIVES HERE RATHER THAN ON A SECOND TABLE. Container
    #: assembly makes exactly the same kind of decision the matcher makes —
    #: *this candidate is a member / this candidate is not, and here is the test
    #: it failed* — and the spec's rule is that membership is never a curated
    #: list, the receipt is how that is proved rather than asserted. A separate
    #: ``container_match_receipts`` would duplicate every column and split the
    #: one question the bus asks ("why is KXATPMATCH-… reachable from nowhere")
    #: across two tables.
    #:
    #: ``ON DELETE SET NULL``, not CASCADE. Deleting a container must not delete
    #: the evidence of what it refused — a container rebuilt from scratch after
    #: a bad assembly is the exact moment those receipts are worth most. The
    #: matcher's own ``market_id`` cascade is different because a receipt for a
    #: market that no longer exists answers a question nobody can ask.
    container_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("containers.id", ondelete="SET NULL")
    )

    __table_args__ = (
        # Identity. Names match the migration exactly.
        Index("uq_match_receipt_market", "market_id", unique=True),
        # The coverage metric's index (see the class docstring).
        Index("ix_match_receipt_last_attempted", "last_attempted_at"),
        # Every reconciliation question is a GROUP BY on the reason, usually
        # scoped to one source.
        Index("ix_match_receipt_reason", "reject_reason", "source"),
        # "Which markets did the matcher put on this event, and why" — the
        # by-event-id half of the admin lookup.
        Index("ix_match_receipt_event", "linked_event_id"),
        # The link-loss census: "what ended links tonight, and who did it".
        # Leading on ``outcome`` because the census always scopes to the two
        # ending outcomes first — ``actor`` alone would sit at low cardinality
        # over a table that is overwhelmingly ``rejected``.
        Index("ix_match_receipt_outcome_actor", "outcome", "actor"),
        # "Which markets came OFF this event" — the mirror of the lookup above,
        # and the one the merge question is asked in.
        Index("ix_match_receipt_prev_event", "previous_event_id"),
        # "What did assembly refuse from this container, and why" — the
        # by-container half of the membership proof. Partial in spirit (almost
        # every row is NULL) but plain here: Alembic runs this on an empty
        # table, and a partial index would need its own predicate kept in sync
        # with the model forever for no measured gain at ~450k rows.
        Index("ix_match_receipt_container", "container_id"),
    )


class MarketLinkChange(Base):
    """Every time a market's event link ENDED or MOVED. Append-only (LINKLOSS-03).

    THE ROW BESIDE IT IS NOT ENOUGH, AND THAT IS THE WHOLE REASON THIS TABLE
    EXISTS. ``MarketMatchReceipt`` is deliberately one upserted row per market —
    "the last time the matcher looked, here is what it decided" — and LINKLOSS-02
    wrote the link-change vocabulary onto it. But a market the matcher just
    unlinked sits at ``event_id IS NULL``, which is precisely the population the
    scheduled pass re-scans every 15 minutes: the next attempt upserts an
    ordinary ``rejected`` over the ``unlinked``, and the record of why a price
    left a card is gone, usually inside the hour. CERT-791 measured it — a real
    unlink receipt read ``{outcome: unlinked, previous_event_id: 42, actor:
    matcher_pass}`` and the next attempt on the same market rewrote all three to
    ``{rejected, null, null}``. The 24h census then counted only the link changes
    nobody had re-attempted, which shrinks as the matcher works and looks exactly
    like a quiet night.

    So the two tables answer two different questions and neither can be the
    other. Current state is a row you overwrite; history is a row you append.
    Nothing here is ever UPDATEd — there is no unique key to conflict on, and
    :func:`app.utils.match_receipts.append_link_changes` issues a plain INSERT.

    NO FK ON ``market_id``, for the same reason ``linked_event_id`` carries none:
    the forensic has to outlive its subject. The events in ``previous_event_id``
    are frequently deleted moments after the change that names them (a twin
    cleanup deletes the loser), and a history row that vanishes with the thing it
    explains explains nothing.

    VOLUME. Bounded by link CHANGES, not by attempts — hundreds a day, against
    the ~2M attempts a day the receipt upsert exists to avoid storing. A count
    here in the tens of thousands is not a storage problem to solve, it is the
    finding: something is unlinking the estate.
    """

    __tablename__ = "market_link_changes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)

    #: The market whose link changed. Plain integer, no FK — see the docstring.
    market_id: Mapped[int] = mapped_column(BigInteger, nullable=False)

    #: Denormalized off the market, so one exported row is readable alone.
    source: Mapped[str] = mapped_column(String(50), nullable=False)
    external_id: Mapped[Optional[str]] = mapped_column(String(200))
    market_name: Mapped[Optional[str]] = mapped_column(String(300))

    #: Which pass or rail made the change — one of
    #: ``app.utils.match_receipts.PHASES``.
    phase: Mapped[str] = mapped_column(String(32), nullable=False)

    #: ``unlinked`` | ``superseded_by_twin_merge`` | ``linked`` (a relink).
    #: Never ``rejected``: an attempt that changed nothing is not history.
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)

    #: One of ``app.utils.match_receipts.ACTORS``. NOT NULL — a change whose
    #: actor is unknown cannot be grouped, and the census is a GROUP BY actor.
    actor: Mapped[str] = mapped_column(String(24), nullable=False)

    #: Where the link pointed before. NOT NULL: a row that cannot name what it
    #: came off is not a link change, it is a first attach.
    previous_event_id: Mapped[int] = mapped_column(Integer, nullable=False)

    #: Where it points now, NULL for a loss. ``(prev, new)`` reads as
    #: loss / move exactly as it does on the receipt.
    new_event_id: Mapped[Optional[int]] = mapped_column(Integer)

    #: The deciding pass's own detail, copied at the moment of the change —
    #: the receipt's copy is overwritten by the next attempt.
    detail: Mapped[Optional[dict]] = mapped_column(JSONB)

    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    __table_args__ = (
        # The census is always "in this window", so the window leads.
        Index("ix_link_change_changed_at", "changed_at"),
        # "What came off event 42" — the card that went quiet.
        Index("ix_link_change_prev_event", "previous_event_id", "changed_at"),
        # "Everything that ever happened to this market's link."
        Index("ix_link_change_market", "market_id", "changed_at"),
    )


# ---------------------------------------------------------------------------
# The event graph: containers, edges, participants (#2927, Phase 1).
#
# The graph has nodes and no edges. `tournaments` is five columns and inert —
# nothing joins to it; `events` has no `tournament_id` at all; the US Open hub
# is a hand-versioned JSON file committed to the repo. These four tables are
# the additive half of the fix: nothing here is altered, nothing dropped, and
# the down migration is four DROP TABLEs.
#
# Full spec, with the measurements behind every column:
# `.claude/handoff/ARTIFACT-LANE1B-CONTAINERS-SPEC.md`.
# ---------------------------------------------------------------------------


class Container(Base):
    """A thing that gathers events and markets: a tournament, a card, a season.

    THE SHIP. A person opening the US Open hub sees the doubles draw, the side
    questions and the props that are on the site today but reachable from
    nowhere — and when Wimbledon or the Oscars arrives, sees the same thing
    with no one having written a list.

    NESTING IS ONE LEVEL OF MEANING, NOT ONE LEVEL OF DEPTH. US Open 2026
    (``kind='tournament'``) has children Men's Singles · Women's Singles ·
    Men's Doubles · Women's Doubles · Mixed Doubles, each *also*
    ``kind='tournament'`` with ``parent_container_id`` set. A hub renders the
    parent; its sections come from the children and from the class on each
    ``contains`` edge. One container per draw is what lets Men's Doubles carry
    its own anchor and its own status.

    ``status`` OBEYS D27. The authority decides a container's state exactly as
    it decides an event's. A container is ``final`` when its authority says the
    tournament is over — **never** when its last known child finished, which is
    the inference that makes a hub go dark early on a fixture we missed.

    THE CYCLE GUARD IS NOT ENTIRELY IN THE SCHEMA. ``parent_container_id`` is
    self-referential and nullable. A one-hop cycle (a container parented to
    itself) is a CHECK constraint below, because that much a CHECK can express.
    A longer cycle cannot be expressed as a CHECK and belongs to the assembly
    job, which walks the chain before it writes.
    """

    __tablename__ = "containers"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)

    #: One of ``app.utils.container_graph.CONTAINER_KINDS``.
    kind: Mapped[str] = mapped_column(String(24), nullable=False)

    #: Display name, e.g. "US Open 2026 — Men's Doubles".
    name: Mapped[str] = mapped_column(String(200), nullable=False)

    #: The URL the hub is served at: ``/api/containers/{slug}``. Unique — the
    #: slug IS the public identity, so two containers cannot claim one URL.
    slug: Mapped[str] = mapped_column(String(200), nullable=False)

    sport_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sports.id"))

    #: For containers that are not a sport at all (an award show). Nullable
    #: alongside ``sport_id`` rather than one polymorphic column, because a
    #: sport FK is worth having where a sport exists.
    category: Mapped[Optional[str]] = mapped_column(String(50))

    window_start: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    window_end: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    #: One of ``CONTAINER_STATUSES``. See the class docstring — authority-set.
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="scheduled"
    )

    parent_container_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("containers.id", ondelete="SET NULL")
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        # The public identity.
        Index("uq_container_slug", "slug", unique=True),
        # "Every live tournament" — the hub index and the assembly job's own
        # work queue.
        Index("ix_container_kind_status", "kind", "status"),
        # "The children of US Open 2026", rendered on every hub load.
        Index("ix_container_parent", "parent_container_id"),
        # "What is on this weekend in tennis."
        Index("ix_container_sport_window", "sport_id", "window_start"),
        # A one-hop cycle is expressible and therefore refused. Longer cycles
        # are the assembly job's (see the class docstring).
        CheckConstraint(
            "parent_container_id IS NULL OR parent_container_id <> id",
            name="ck_container_not_own_parent",
        ),
    )


class ContainerProviderAnchor(Base):
    """One provider id, one container. Mirrors ``event_provider_anchors``.

    THE UNIQUE CONSTRAINT IS THE WHOLE POINT, and it is the same lesson
    ``event_provider_anchors`` exists for: one provider id names ONE container,
    and a second claim **raises or tags — it never silently no-ops** (D55). A
    no-op here is how two draws quietly become one hub.

    ``id_kind`` IS EXPLICIT AND NEVER INFERRED FROM THE SHAPE OF THE STRING
    (D55 again). Inferring an anchor key from digit count is what put StatPal's
    6-digit and 10-digit fixture ids in one namespace and produced 21
    conflicting duplicate groups on #2213.

    WHY THIS IS A SEPARATE TABLE FROM ``event_provider_anchors`` RATHER THAN A
    NULLABLE ``container_id`` ON IT. The unique key differs. An event anchor is
    unique on ``(source, source_id, id_kind)`` across all events; a container
    anchor is unique on ``(provider, sport, id_kind, provider_id)`` across all
    containers — and the same ESPN league id legitimately appears in both
    spaces meaning different things. Sharing the table would make one of those
    two constraints unstatable.

    ``sport`` MUST BE WRITTEN THROUGH
    ``container_graph.normalize_anchor_sport`` (CERT-2006's follow-up). The
    index is ``NULLS NOT DISTINCT``, which makes NULL a single namespace — but
    that only holds if "no sport" is spelled exactly one way. An empty string
    is not NULL, so ``''`` would open a THIRD namespace beside NULL and the
    real sports, and two anchors could then claim one provider id without
    colliding: the same silent no-op D55 forbids, rebuilt out of whitespace.
    ``'Tennis'`` versus ``'tennis'`` is the same bug wearing different case.
    The normaliser folds both, and it is applied at the writer rather than as a
    CHECK because the fix is a canonicalisation, not a refusal.
    """

    __tablename__ = "container_provider_anchors"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)

    #: CASCADE: an anchor to a container that no longer exists is not history,
    #: it is a dangling assertion that the next assembly run would act on.
    container_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("containers.id", ondelete="CASCADE"),
        nullable=False,
    )

    #: One of ``ANCHOR_PROVIDERS``.
    provider: Mapped[str] = mapped_column(String(32), nullable=False)

    #: The sport this id is scoped to, where the provider namespaces by sport.
    sport: Mapped[Optional[str]] = mapped_column(String(32))

    #: ESPN league/tournament id, StatPal tournament id, DataGolf event id,
    #: Kalshi series ticker, Polymarket event slug or tag.
    provider_id: Mapped[str] = mapped_column(String(200), nullable=False)

    #: One of ``ANCHOR_ID_KINDS``. In the key, so one string may legitimately
    #: be both a ``series`` and a ``tag`` without colliding.
    id_kind: Mapped[str] = mapped_column(String(32), nullable=False)

    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    #: Which call site claimed it, so a bad call site's anchors can be withdrawn
    #: selectively instead of the table being rebuilt.
    claim_context: Mapped[Optional[dict]] = mapped_column(JSONB)

    __table_args__ = (
        # Identity, and the collision detector. Name matches the migration.
        #
        # ``sport`` IS IN THE KEY (CERT-2001). It was omitted in the first cut —
        # the key was ``(provider, id_kind, provider_id)`` — which contradicted
        # D55's explicit ``(provider, sport, id)`` namespace and made two
        # legitimate containers collide: ESPN tournament id ``1234`` in tennis
        # and ``1234`` in golf are different tournaments, and the second one to
        # claim would have been REFUSED. The failure is silent in the worst
        # direction, because a refused anchor is a container assembly can never
        # resolve, so an entire hub goes missing rather than wrong.
        #
        # ``NULLS NOT DISTINCT`` is the other half and is not optional. A plain
        # unique index treats every NULL as distinct, so making ``sport``
        # nullable-and-in-the-key would have quietly UNDONE the constraint for
        # every provider that does not namespace by sport — two rows with
        # ``sport IS NULL`` and the same provider id would both be accepted,
        # which is exactly the silent no-op D55 forbids. Postgres 15+ (CI runs
        # 15, production runs 17), so the feature is available on both.
        Index(
            "uq_container_anchor",
            "provider",
            "sport",
            "id_kind",
            "provider_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        # "Resolve this container's anchors" — assembly's first step.
        Index("ix_container_anchor_container", "container_id"),
    )


class EventEdge(Base):
    """The relationships: membership, identity, derivation, progression.

    NO POLYMORPHIC FOREIGN KEYS, DELIBERATELY. ``parent_id``/``child_id``
    cannot carry a real FK because the type varies. That integrity is bought
    back two ways, and **both are part of this ship, not a follow-up**:
    (a) assembly writes an edge only for ids it just read, and (b) a nightly
    invariant check — *every ``contains`` edge resolves to a live row of its
    declared type* — files through the reconciliation rail exactly as the
    golden check does. An edges table without (b) is a second place for
    dangling ids to hide, and #2914 already shows what unreachable rows cost.

    ``class`` IS REQUIRED WHEN ``kind='contains'`` and refused otherwise. The
    required half is the CHECK constraint below; the refused half is enforced
    by ``container_graph.validate_edge_kind_and_class``. A ``contains`` edge
    with no class is a member the hub cannot put in a section — and the answer
    is ``'unclassified'``, never NULL, because an unclassified member must stay
    visible.

    ``same_as`` IS THE DRAIN'S LEDGER AND IS NOT WRITTEN CASUALLY. Ruling 048
    is unchanged by this table. An id-less claim still never absorbs; a
    ``same_as`` edge *records* a correspondence that an anchored id already
    proved, it does not create one. Assembly may write ``contains`` and nothing
    else (``ASSEMBLY_WRITABLE_KINDS``); twins remain lane1's under #2693 / D39.

    EVERY EDGE NAMES A SOURCE AND A CONFIDENCE, AND EVERY CANDIDATE **NOT**
    EDGED GETS A RECEIPT (``market_match_receipts.container_id``, with
    ``outcome='rejected'`` and a ``reject_reason`` naming the test it failed).
    Membership is never a curated list, and the receipt is how that is proved
    rather than asserted.

    ON THE COLUMN NAME ``class``: measured against production's
    ``pg_get_keywords()`` before it was chosen — ``class`` is ``unreserved`` in
    Postgres, so raw SQL may use it unquoted. The Python attribute is
    ``edge_class`` only because ``class`` is a Python keyword.
    """

    __tablename__ = "event_edges"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)

    parent_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    #: One of ``EDGE_NODE_TYPES``; resolves via ``EDGE_NODE_TABLES``.
    parent_type: Mapped[str] = mapped_column(String(16), nullable=False)

    child_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    child_type: Mapped[str] = mapped_column(String(16), nullable=False)

    #: One of ``EDGE_KINDS``. See the class docstring for what each means and
    #: which ones assembly may write.
    kind: Mapped[str] = mapped_column(String(24), nullable=False)

    #: One of ``EDGE_CLASSES``. Required when ``kind='contains'``.
    #: DB column is ``class``; the attribute is renamed only for Python.
    edge_class: Mapped[Optional[str]] = mapped_column("class", String(32))

    #: One of ``EDGE_SOURCES``.
    source: Mapped[str] = mapped_column(String(32), nullable=False)

    confidence: Mapped[float] = mapped_column(Numeric(4, 3), nullable=False)

    #: The receipt that recorded the decision, when there was one.
    receipt_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("market_match_receipts.id", ondelete="SET NULL")
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        # Identity: one edge of a given kind between two nodes. This is the
        # ON CONFLICT target assembly upserts against, which is what makes a
        # re-run idempotent instead of duplicating every member.
        Index(
            "uq_event_edge",
            "parent_type",
            "parent_id",
            "child_type",
            "child_id",
            "kind",
            unique=True,
        ),
        # "What contains this event?" — the reverse lookup a card needs to
        # print "part of the US Open".
        Index("ix_event_edge_child", "child_type", "child_id", "kind"),
        # "This container's members, by section" — the hub's own read, and the
        # reason ``class`` is stored rather than inferred.
        Index("ix_event_edge_parent", "parent_type", "parent_id", "kind", "class"),
        # A member with no section cannot be rendered. ``'unclassified'`` is
        # the answer for "we could not tell"; NULL is not.
        CheckConstraint(
            "kind <> 'contains' OR class IS NOT NULL",
            name="ck_event_edge_contains_has_class",
        ),
        # A node cannot contain itself.
        CheckConstraint(
            "NOT (parent_type = child_type AND parent_id = child_id)",
            name="ck_event_edge_not_self",
        ),
        CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="ck_event_edge_confidence_range",
        ),
    )


class EventParticipant(Base):
    """A side of an event that can hold more than one person.

    ONE SHAPE FOR ALL OF THEM: a doubles match (two rows per side, ``position``
    0 and 1), a golf field (many rows, ``side='field'``), an award category
    (many ``nominee`` rows), a fight-card bout.

    ``entity_name`` IS DENORMALISED ON PURPOSE. A participant must be
    recordable *before* it resolves to a ``teams`` row, or doubles ingest
    blocks on entity resolution. ARTIFACT-M-20260903-I lists ten name shapes
    that will not all resolve on day one — "Y. Bu" is Bu Yunchaokete,
    "C. Wong" is Chak Lam Coleman Wong — and a side we cannot name is a side we
    do not store.

    ``position``, NOT ``order``. ``order`` is reserved in Postgres and quoting
    it forever is a tax. (``position`` is unreserved as a column name —
    measured against production's ``pg_get_keywords()``, where it is
    "unreserved (cannot be function or type name)".)

    ``events.home_team_name`` / ``away_team_name`` BECOME A PROJECTION, NOT THE
    TRUTH — but only after the participants backfill, and only for sports that
    migrate. They are read by a large surface area and they stay written and
    correct throughout. **No column is dropped by this program.**

    WHY THIS UNBLOCKS THE DOUBLES GUARD. D60 asks for a test that a doubles
    fixture can never attach to a singles event. That test is only statable
    once a side can have two participants: a two-participant side cannot equal
    a one-participant side. Name matching is what the register does today, and
    artifact I measured its cost — 79 doubles slash-teams that never match
    2-name rows, and token-fallback catching 30+ false doubles→singles hits. A
    doubles fixture matched by name onto a singles row is a wrong answer that
    looks like a right one.
    """

    __tablename__ = "event_participants"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)

    event_id: Mapped[int] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), nullable=False
    )

    #: One of ``PARTICIPANT_SIDES``.
    side: Mapped[str] = mapped_column(String(16), nullable=False)

    #: ``teams.id`` or a player id per ``entity_type``. NULL until resolved —
    #: no FK, because the id space depends on the type.
    entity_id: Mapped[Optional[int]] = mapped_column(BigInteger)

    #: One of ``PARTICIPANT_ENTITY_TYPES``.
    entity_type: Mapped[str] = mapped_column(String(16), nullable=False)

    #: Denormalised, and never NULL. See the class docstring.
    entity_name: Mapped[str] = mapped_column(String(200), nullable=False)

    #: One of ``PARTICIPANT_ROLES``.
    role: Mapped[Optional[str]] = mapped_column(String(24))

    #: Order within the side. 0 and 1 for a doubles pair.
    position: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, server_default="0"
    )

    __table_args__ = (
        # Identity: one participant per slot. This is what makes the ingest
        # idempotent, and what stops a re-run turning a doubles pair into four.
        Index("uq_event_participant_slot", "event_id", "side", "position", unique=True),
        # "Every event this player is in."
        Index("ix_event_participant_entity", "entity_type", "entity_id"),
        # "This event's sides", the read every card and every guard makes.
        Index("ix_event_participant_event", "event_id"),
        CheckConstraint("position >= 0", name="ck_event_participant_position"),
    )


class ClientTimingEvent(Base):
    """A single client-observed performance packet (LAT-P232, #2751).

    THE SHIP THIS SERVES. Every latency claim this lane has ever made is a
    server-side proxy for a wait it cannot see: the felt number — how long after
    a tap the reader actually sees a card — is computed in the browser on every
    screen arrival (`first_card_ms`, marked "🔴 THE NEEDLE" in
    `lib/screenTiming.ts`) and then thrown away, because its only transport was
    gtag and this lane holds no GA credential. This table is where it lands
    instead.

    WHAT MAY BE IN HERE. `app/utils/client_timing_contract.py` is the authority
    and carries the full privacy claim. In short: durations, counts and bounded
    enums that are ALREADY sent to Google for that same reader, in that same
    moment, under that same consent grant. No user id, no session id, no cookie,
    no token, no query string, no entity id, no free text, no IP. Route-shaped
    fields are shape-masked before they get here, so this table is strictly
    NARROWER than what GA already receives.

    There is deliberately no foreign key and no user column. A row cannot be
    attributed to a person, and that is a property of the schema, not of the
    code that writes it.
    """

    __tablename__ = "client_timing_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    #: One of `client_timing_contract.ACCEPTED_EVENT_NAMES`.
    event_name: Mapped[str] = mapped_column(String(32), nullable=False)

    # --- promoted dimensions ------------------------------------------------
    # Copies of allowlisted keys that also live in `params`. Promoted so the
    # aggregate read can GROUP BY them on a plain btree index instead of a
    # functional one over JSONB.

    #: Shape-masked surface slug, e.g. `discover`, `event/:id`. Never a raw path.
    surface: Mapped[Optional[str]] = mapped_column(String(64))
    device_class: Mapped[Optional[str]] = mapped_column(String(64))
    network_class: Mapped[Optional[str]] = mapped_column(String(64))
    entry: Mapped[Optional[str]] = mapped_column(String(64))
    outcome_class: Mapped[Optional[str]] = mapped_column(String(64))

    #: The whole validated packet, exactly as stored by the contract module.
    params: Mapped[dict] = mapped_column(JSONB, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        # Every read is "this event, in this window" — the pair, in that order.
        Index("ix_client_timing_name_time", "event_name", "created_at"),
        # A retention sweep walks the window alone.
        Index("ix_client_timing_created_at", "created_at"),
    )


class MetricKitPayload(Base):
    """#12309: one Apple MetricKit diagnostic, or one day's metrics, from a phone.

    THE SHIP THIS SERVES. Hangs, slow launches and the crashes Crashlytics never
    sees (watchdog kills, memory terminations, a crash before it starts) reach us
    as Apple's own call stacks, so a fix like #12278 starts from a stack rather
    than a guess.

    WHAT MAY BE IN HERE. Only what a reader who GRANTED telemetry consent sends:
    the app forwards nothing for anyone else (`TelemetryConsent`, deny by
    default). Each row is MetricKit's JSON for one diagnostic (or the day's
    metrics), untouched, plus the version and device fields copied out of its
    own metadata. MetricKit carries no user id, and neither does this table:
    no foreign key, no user, session, IP or cookie column. A row cannot be
    attributed to a person, and that is a property of the schema.

    Rows older than `app.routes.metrickit.RETENTION_DAYS` are deleted by the
    ingest path.
    """

    __tablename__ = "metrickit_payloads"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    #: One of `app.routes.metrickit.ACCEPTED_KINDS`.
    kind: Mapped[str] = mapped_column(String(16), nullable=False)

    # Copied out of the payload's own metadata, so a read can group by them
    # without opening the JSONB.
    app_version: Mapped[Optional[str]] = mapped_column(String(64))
    app_build: Mapped[Optional[str]] = mapped_column(String(64))
    os_version: Mapped[Optional[str]] = mapped_column(String(64))
    device_type: Mapped[Optional[str]] = mapped_column(String(64))

    #: MetricKit's own JSON for this diagnostic or day, as the phone sent it.
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    payload_bytes: Mapped[int] = mapped_column(Integer, nullable=False)

    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        # Every read is "this kind, in this window".
        Index("ix_metrickit_kind_time", "kind", "received_at"),
        # The retention sweep walks the window alone.
        Index("ix_metrickit_received_at", "received_at"),
    )


class AnonymousInstallCount(Base):
    """434: A / 424: A — daily aggregate install lifecycle counts (#13261).

    Stores ONLY summed daily counts keyed by ``(day, app_version, event)`` for
    the three pre-consent lifecycle milestones (``first_open``,
    ``first_run_finished``, ``previous_session_crashed``). Zero per-event rows,
    zero IP addresses, and zero user/device/install identifiers by construction.
    """

    __tablename__ = "anonymous_install_counts"

    day: Mapped[date] = mapped_column(Date, primary_key=True, nullable=False)
    app_version: Mapped[str] = mapped_column(
        String(16), primary_key=True, nullable=False
    )
    event: Mapped[str] = mapped_column(String(32), primary_key=True, nullable=False)
    count: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )

    __table_args__ = (
        CheckConstraint(
            "event IN ('first_open', 'first_run_finished', 'previous_session_crashed')",
            name="ck_anon_install_counts_event",
        ),
        CheckConstraint(
            "count >= 0",
            name="ck_anon_install_counts_count_nonneg",
        ),
    )


class OpenFuturesOutcome(Base):
    """Outcome names and poll admission fields for open markets.

    The dropdown's and Search's outcome-name lookups ran a pg_trgm match over
    ``futures_outcomes`` — 9.4 GB, 8.8 M rows, about 95% on closed markets — so a
    common fragment like "chi" read ~67 k matching outcomes to keep the ~1,200
    open markets among them (Nov 7, 8.5 s at best). This copy holds only open
    markets' outcomes (~262 k rows), and the same match runs over it instead.

    A SECOND COPY, NEVER THE AUTHORITY. ``app.tasks.open_futures_outcomes`` keeps
    it; readers use it only while that task's state says a full pass is recent
    (``app.utils.open_futures_outcomes``), read outcomes newer than its watermark
    from ``futures_outcomes`` directly, and re-check every market against
    ``futures_markets`` as before. Stale, empty or gone, they fall back to the
    original lookup. The price poll also waits for the three admission fields
    to be filled and checks the real outcome before writing a price.
    """

    __tablename__ = "open_futures_outcomes"

    outcome_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    market_id: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    external_id: Mapped[Optional[str]] = mapped_column(String(200))
    is_winner: Mapped[Optional[bool]] = mapped_column(Boolean)
    resolution_source: Mapped[Optional[str]] = mapped_column(String(30))

    # The pg_trgm GIN on `name` (`ix_open_futures_outcomes_name_trgm`) lives in
    # the migration only, like `ix_futures_outcomes_name_trgm` on the original:
    # declared here, every test rig that runs `create_all` without the pg_trgm
    # extension would fail on its operator class.
    __table_args__ = (Index("ix_open_futures_outcomes_market_id", "market_id"),)


class RetiredTeamRedirect(Base):
    """Maps a folded/retired team row id and slug to its surviving canonical team (#13229).

    Written atomically inside a duplicate-team fold transaction before the donor
    row is deleted from ``teams``. Read by ``GET /api/teams/{identifier}``,
    ``POST/DELETE /api/me/favorites``, and all three ``Team(...)`` creation sites
    so bookmarked URLs, cached 1.0.8 Follow taps, and incoming short spellings
    resolve transparently to the surviving team instead of 404ing or recreating
    the retired row.
    """

    __tablename__ = "retired_team_redirects"

    retired_team_id: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=False
    )
    retired_slug: Mapped[Optional[str]] = mapped_column(
        String(200), unique=True, index=True
    )
    retired_name: Mapped[Optional[str]] = mapped_column(String(200))
    sport_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sports.id", ondelete="SET NULL"), index=True
    )
    canonical_team_id: Mapped[int] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"), nullable=False, index=True
    )
    retired_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    reason: Mapped[Optional[str]] = mapped_column(String(200))

    __table_args__ = (
        CheckConstraint(
            "retired_team_id <> canonical_team_id",
            name="ck_retired_team_redirects_not_self",
        ),
        Index(
            "ix_retired_team_redirects_sport_name",
            "sport_id",
            "retired_name",
        ),
    )


class GuessDailyEdition(Base):
    """One PT calendar day's frozen /guess pack resolved from open markets (#12619, 443: A)."""

    __tablename__ = "guess_daily_editions"

    day_pt: Mapped[date] = mapped_column(Date, primary_key=True)
    edition_code: Mapped[str] = mapped_column(String(6), nullable=False, unique=True)
    frozen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    pack_json: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False
    )
    source_snapshot: Mapped[list] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False
    )


class GuessGroupEntry(Base):
    """One finished daily /guess entry inside a single group link (#12619, 443: A).

    Stores ONLY day_pt, group_code, nickname(+lower), 15 answers, per-step
    decision times, and nullable moderation hidden_at — zero user/account/
    device/IP/address/score columns.
    """

    __tablename__ = "guess_group_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    day_pt: Mapped[date] = mapped_column(Date, nullable=False)
    group_code: Mapped[str] = mapped_column(String(24), nullable=False)
    nickname: Mapped[str] = mapped_column(String(12), nullable=False)
    nickname_lower: Mapped[str] = mapped_column(String(12), nullable=False)
    answers: Mapped[list] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False
    )
    step_times: Mapped[list] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False
    )
    hidden_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    hidden_non_restorable: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "day_pt",
            "group_code",
            "nickname_lower",
            name="uq_guess_group_entries_day_group_nick",
        ),
        Index("ix_guess_group_entries_day_group", "day_pt", "group_code"),
    )


class GuessUserGame(Base):
    """Signed-in player's finished or uploaded game summary across Daily, Rodeo, and Showdown (#15024, Building on #14590).

    `game_kind` "daily_five" is not a finished game. It marks a day someone played the
    first five Daily cards, which counts for the streak (570: A, #15273).

    Separated from `guess_group_entries` (optional `board_entry_id` SET NULL)
    so group/public board rows remain strictly zero-PII and zero guest rows are
    stored here.
    """

    __tablename__ = "guess_user_games"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    game_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    day_pt: Mapped[date] = mapped_column(Date, nullable=False)
    client_game_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    edition_code: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    board_entry_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("guess_group_entries.id", ondelete="SET NULL"), nullable=True
    )
    score: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    correct_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    cards_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    avg_miss: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    step_times: Mapped[list] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=list,
        server_default=text("'[]'"),
    )
    meta_json: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )
    completed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=func.now(),
        server_default=func.now(),
    )

    __table_args__ = (
        Index(
            "uq_guess_user_games_user_day_daily",
            "user_id",
            "day_pt",
            unique=True,
            postgresql_where=text("game_kind = 'daily'"),
            sqlite_where=text("game_kind = 'daily'"),
        ),
        Index(
            "uq_guess_user_games_user_kind_client_id",
            "user_id",
            "game_kind",
            "client_game_id",
            unique=True,
            postgresql_where=text("client_game_id IS NOT NULL"),
            sqlite_where=text("client_game_id IS NOT NULL"),
        ),
        Index(
            "ix_guess_user_games_user_kind_completed",
            "user_id",
            "game_kind",
            "completed_at",
        ),
        Index(
            "ix_guess_user_games_board_entry_id",
            "board_entry_id",
            postgresql_where=text("board_entry_id IS NOT NULL"),
            sqlite_where=text("board_entry_id IS NOT NULL"),
        ),
    )


class GuessUserAnswer(Base):
    """Per-card signed-in answer across Daily, Rodeo, and Showdown (#15024 4a & 3b).

    Captures the market/outcome, the world's number at play time (`answer_value`),
    and the Content Understanding `categories_snapshot` at that moment so user
    acumen and Rodeo handicap never drift if markets settle or re-tag later.
    """

    __tablename__ = "guess_user_answers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    game_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("guess_user_games.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    game_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    day_pt: Mapped[date] = mapped_column(Date, nullable=False)
    card_index: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    card_id: Mapped[str] = mapped_column(String(80), nullable=False)
    card_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    market_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    outcome_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    topic: Mapped[str] = mapped_column(String(40), nullable=False)
    categories_snapshot: Mapped[list] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=list,
        server_default=text("'[]'"),
    )
    guess_value: Mapped[int] = mapped_column(Integer, nullable=False)
    answer_value: Mapped[int] = mapped_column(Integer, nullable=False)
    abs_error: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    signed_bias: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    is_correct: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    points: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    answered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=func.now(),
        server_default=func.now(),
    )

    __table_args__ = (
        UniqueConstraint("game_id", "card_index", name="uq_guess_user_answers_game_card"),
        Index(
            "ix_guess_user_answers_user_kind_answered",
            "user_id",
            "game_kind",
            "answered_at",
        ),
        Index("ix_guess_user_answers_user_answered", "user_id", "answered_at"),
        Index(
            "ix_guess_user_answers_market_id",
            "market_id",
            postgresql_where=text("market_id IS NOT NULL"),
            sqlite_where=text("market_id IS NOT NULL"),
        ),
    )


class GuessShowdownRound(Base):
    """Link-shared Showdown 10-card round (#15350, Call 272, 745: A).

    Freezes the 10 dealt cards with their answers and Pure Luck's 10 draws at
    round creation (`expires_at` = +7d play window; `last_submitted_at` drives
    30d post-last-entry retention). Zero PII — no user, IP, device, or plaintext
    token columns.
    """

    __tablename__ = "guess_showdown_rounds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    round_code: Mapped[str] = mapped_column(String(16), nullable=False)
    parent_round_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("guess_showdown_rounds.id", ondelete="SET NULL"),
        nullable=True,
    )
    create_key_hash: Mapped[Optional[str]] = mapped_column(
        String(64), nullable=True
    )
    cards_json: Mapped[list] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False
    )
    luck_guesses: Mapped[list] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=func.now(),
        server_default=func.now(),
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    last_submitted_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        Index("uq_guess_showdown_rounds_round_code", "round_code", unique=True),
        Index(
            "uq_guess_showdown_rounds_parent_round_id",
            "parent_round_id",
            unique=True,
            postgresql_where=text("parent_round_id IS NOT NULL"),
            sqlite_where=text("parent_round_id IS NOT NULL"),
        ),
        Index(
            "uq_guess_showdown_rounds_create_key_hash",
            "create_key_hash",
            unique=True,
            postgresql_where=text("create_key_hash IS NOT NULL"),
            sqlite_where=text("create_key_hash IS NOT NULL"),
        ),
        Index("ix_guess_showdown_rounds_expires_at", "expires_at"),
        Index(
            "ix_guess_showdown_rounds_last_submitted_at",
            "last_submitted_at",
            postgresql_where=text("last_submitted_at IS NOT NULL"),
            sqlite_where=text("last_submitted_at IS NOT NULL"),
        ),
    )


class GuessShowdownSeat(Base):
    """One submitted player seat (1..6) inside a link-shared Showdown round (#15350, Call 272).

    Stores ONLY `(round_id, seat_number, nickname, guesses_json, token_hash,
    submitted_at)` — zero PII and strictly redacted before a caller's own ten
    guesses are recorded.
    """

    __tablename__ = "guess_showdown_seats"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    round_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("guess_showdown_rounds.id", ondelete="CASCADE"),
        nullable=False,
    )
    seat_number: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    nickname: Mapped[str] = mapped_column(String(12), nullable=False)
    guesses_json: Mapped[list] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=func.now(),
        server_default=func.now(),
    )
    hidden_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        UniqueConstraint(
            "round_id", "seat_number", name="uq_guess_showdown_seats_round_seat"
        ),
        UniqueConstraint(
            "round_id", "token_hash", name="uq_guess_showdown_seats_round_token"
        ),
        CheckConstraint(
            "seat_number >= 1 AND seat_number <= 6",
            name="ck_guess_showdown_seats_seat_number_range",
        ),
    )


class GuessCardRating(Base):
    """Aggregate per-card and per-roast player rating counters (#14482 Part 2, #14495, 588: A).

    Stores ONLY `(day_pt, card_id)` and integer counters `card_up`, `card_down`,
    plus 5 roast-face counters (`roast_no`, `roast_okay`, `roast_good`,
    `roast_funny`, `roast_too_good`) counting every rating (signed-in and
    anonymous guest) — zero user/account/device/IP/session columns.
    """

    __tablename__ = "guess_card_ratings"

    day_pt: Mapped[date] = mapped_column(Date, primary_key=True)
    card_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    card_up: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    card_down: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    down_unknown_subject: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    down_too_obvious: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    down_too_hard: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    down_confusing: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    down_not_interesting: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    roast_no: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    roast_okay: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    roast_good: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    roast_funny: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    roast_too_good: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class GuessCardUserRating(Base):
    """Per-account card/roast rating rows for signed-in helpers/players (#14482 Part 2, 581: C, 588: A).

    Enforces one vote per `(user_id, day_pt, card_id, target)` so the first stands,
    and feeds account-level summary counts (`owner` / `helper` / `other`) on `/admin/eval-summary`.
    """

    __tablename__ = "guess_card_user_ratings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    day_pt: Mapped[date] = mapped_column(Date, nullable=False)
    card_id: Mapped[str] = mapped_column(String(80), nullable=False)
    target: Mapped[str] = mapped_column(String(16), nullable=False)
    vote: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "day_pt",
            "card_id",
            "target",
            name="uq_guess_card_user_ratings_user_day_card_target",
        ),
        Index("ix_guess_card_user_ratings_day_card", "day_pt", "card_id"),
        Index("ix_guess_card_user_ratings_user_day", "user_id", "day_pt"),
    )


class GuessReturnModelRun(Base):
    """Nightly return-forecast model rules + aggregate plain rate (#14564, 606: A, 609: A)."""

    __tablename__ = "guess_return_model_runs"

    day_pt: Mapped[date] = mapped_column(Date, primary_key=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    model_name: Mapped[str] = mapped_column(String(80), nullable=False)
    plain_rate_pct: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    rules_json: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False
    )
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    estimated_cost_usd: Mapped[float] = mapped_column(Float, nullable=False, server_default="0.0")
    cap_usd: Mapped[float] = mapped_column(Float, nullable=False, server_default="0.5")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class GuessReturnUserForecast(Base):
    """Per-signed-in-user daily return forecast and next-day settlement (#14564, 609: A)."""

    __tablename__ = "guess_return_user_forecasts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    day_pt: Mapped[date] = mapped_column(Date, nullable=False)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    predicted_pct: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    basis_text: Mapped[str] = mapped_column(String(240), nullable=False)
    signals_json: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False
    )
    self_forecast: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    asks_accepted: Mapped[list] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=list,
        server_default=text("'[]'"),
    )
    returned_next_day: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    played_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    settled_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "day_pt",
            "user_id",
            name="uq_guess_return_user_forecasts_day_user",
        ),
        Index("ix_guess_return_user_forecasts_user_day", "user_id", "day_pt"),
    )


class GuessReturnDailyGrade(Base):
    """Morning grade comparing return forecast vs plain return rate (#14564, 606: A)."""

    __tablename__ = "guess_return_daily_grades"

    day_pt: Mapped[date] = mapped_column(Date, primary_key=True)
    n_graded: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    actual_return_rate: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    plain_rate_pct: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    model_brier: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    plain_brier: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    model_beats_plain: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    trailing_14d_model_brier: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    trailing_14d_plain_brier: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    trailing_14d_days: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    model_behind_plain_14d: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    graded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class GuessReturnCount(Base):
    """Aggregate daily-game return counter (#14505 Piece 3, 569: A).

    Stores ONLY `(first_played_date, day_n, event)` and integer `count` — zero
    user, account, device, install, IP, or session columns.
    """

    __tablename__ = "guess_return_counts"

    first_played_date: Mapped[date] = mapped_column(Date, primary_key=True)
    day_n: Mapped[int] = mapped_column(Integer, primary_key=True)
    event: Mapped[str] = mapped_column(String(64), primary_key=True)
    count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("day_n >= 0", name="ck_guess_return_counts_day_n_nonneg"),
        CheckConstraint("count >= 0", name="ck_guess_return_counts_count_nonneg"),
    )


def _default_rodeo_card_key(context) -> Optional[str]:
    """Derive a default single-outcome key so existing writers stay valid."""
    params = context.get_current_parameters() or {}
    if (
        params.get("card_kind", "single_outcome") == "single_outcome"
        and params.get("market_id") is not None
        and params.get("outcome_id") is not None
    ):
        return f"single:{params['market_id']}:{params['outcome_id']}"
    return None


class GuessRodeoCard(Base):
    """Curated Rodeo card entry backed by an open market or event (#14919, 671: A).

    Stores ONLY market/event/outcome identity, card kind, formula, immutable statement
    wording, topic/tags, active flag, and curation version — never stored probabilities
    or player/device/IP columns.
    """

    __tablename__ = "guess_rodeo_cards"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    card_kind: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="single_outcome",
        server_default=text("'single_outcome'"),
    )
    market_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("futures_markets.id", ondelete="CASCADE"), nullable=True
    )
    outcome_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("futures_outcomes.id", ondelete="CASCADE"), nullable=True
    )
    event_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("events.id", ondelete="CASCADE"), nullable=True
    )
    formula: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )
    card_key: Mapped[Optional[str]] = mapped_column(
        String(128), nullable=True, default=_default_rodeo_card_key
    )
    prompt: Mapped[str] = mapped_column(String(120), nullable=False)
    sub: Mapped[str] = mapped_column(
        String(200), nullable=False, default="", server_default=text("''")
    )
    topic: Mapped[str] = mapped_column(String(32), nullable=False)
    tags: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )
    active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=func.now(),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=func.now(),
        onupdate=func.now(),
        server_default=func.now(),
    )

    __table_args__ = (
        UniqueConstraint("card_key", name="uq_guess_rodeo_cards_card_key"),
        Index(
            "uq_guess_rodeo_cards_single_market_outcome",
            "market_id",
            "outcome_id",
            unique=True,
            postgresql_where=text("card_kind = 'single_outcome'"),
            sqlite_where=text("card_kind = 'single_outcome'"),
        ),
        CheckConstraint(
            "market_id IS NOT NULL OR event_id IS NOT NULL",
            name="ck_guess_rodeo_cards_target",
        ),
        Index("ix_guess_rodeo_cards_active_topic", "active", "topic"),
        Index("ix_guess_rodeo_cards_market_id", "market_id"),
        Index("ix_guess_rodeo_cards_event_id", "event_id"),
        Index("ix_guess_rodeo_cards_active_kind", "active", "card_kind"),
    )


class CuFactLabel(Base):
    """Human fact-labeling and blind dual-rater agreement record (#13900).

    Isolated from Discover's gold-set tables (`ranking_judgments`, `ranking_grades`)
    so Content Understanding fact evaluations never mix into feed training/evals.
    """

    __tablename__ = "cu_fact_labels"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dataset_split: Mapped[str] = mapped_column(String(16), nullable=False)
    market_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("futures_markets.id"), nullable=False
    )
    rater: Mapped[str] = mapped_column(String(64), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    subjects_answer: Mapped[Optional[dict]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=True
    )
    event_date_answer: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    no_single_day: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    geography_answer: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    structure_answer: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    claim_frame: Mapped[Optional[dict]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=True
    )
    stakes: Mapped[Optional[int]] = mapped_column(SmallInteger, nullable=True)
    breadth: Mapped[Optional[int]] = mapped_column(SmallInteger, nullable=True)
    evidence_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "dataset_split",
            "market_id",
            "rater",
            "role",
            name="uq_cu_fact_labels_split_market_rater_role",
        ),
        Index("ix_cu_fact_labels_split_market", "dataset_split", "market_id"),
        Index(
            "ix_cu_fact_labels_split_rater_role",
            "dataset_split",
            "rater",
            "role",
        ),
    )


class FuturesChartCache(Base):
    """Cached raw snapshot prefixes for futures charts (#14002, Ruling 517: A).

    Clean-up / LRU eviction deletes cached prefix rows from this table ONLY
    and never modifies or deletes readings in ``futures_odds_snapshots``.
    """

    __tablename__ = "futures_chart_cache"

    market_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("futures_markets.id", ondelete="CASCADE"),
        primary_key=True,
    )
    scope_key: Mapped[str] = mapped_column(String(48), primary_key=True)
    schema_version: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1)
    market_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    window_cutoff: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    fill_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending"
    )
    fill_cursor_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    fill_fail_streak: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=0
    )
    last_fill_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    watermark_captured_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    tail_from: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_zlib: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, default=b"")
    carry_state_zlib: Mapped[Optional[bytes]] = mapped_column(
        LargeBinary, nullable=True
    )
    built_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_read_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=func.now()
    )
    dirty: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    row_version: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    fold_sig_text: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)

    __table_args__ = (
        Index("ix_futures_chart_cache_last_read", "last_read_at"),
    )


class FunnelStepCounter(Base):
    """Aggregate anonymous funnel step counts per door/day/version/campaign (#14566, 608: A, 617: A).

    Stores ONLY daily aggregate integer counts keyed by (day_pt, door, step, app_version, campaign).
    Never stores user_id, device_id, session_id, IP address, or per-request rows.
    """

    __tablename__ = "funnel_step_counters"

    day_pt: Mapped[date] = mapped_column(Date, primary_key=True)
    door: Mapped[str] = mapped_column(String(8), primary_key=True)
    step: Mapped[str] = mapped_column(String(48), primary_key=True)
    app_version: Mapped[str] = mapped_column(String(32), primary_key=True)
    campaign: Mapped[str] = mapped_column(
        String(16), primary_key=True, default="none", server_default="none"
    )
    count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=func.now(), onupdate=func.now()
    )


class ResearchTrialManifest(Base):
    """Write-once immutable pre-offer research trial manifest (#16355).

    Separates ``public_metadata`` (safe for unsealed reads) from
    ``sealed_payload`` (pre-offer ground truth / arms / frozen model scores).
    PostgreSQL triggers reject ``UPDATE``, ``DELETE``, and ``TRUNCATE`` with
    SQLSTATE ``55000``; the exact same DDL lives in
    ``app.utils.trial_manifest_contract`` and the Alembic migration.
    """

    __tablename__ = "research_trial_manifests"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    trial_key: Mapped[str] = mapped_column(String(120), nullable=False)
    batch_id: Mapped[str] = mapped_column(String(120), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(String(120), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(40), nullable=False)
    manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    item_count: Mapped[int] = mapped_column(Integer, nullable=False)
    is_historical_backfill: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    public_metadata: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )
    sealed_payload: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False
    )
    frozen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    historical_frozen_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_by: Mapped[str] = mapped_column(
        String(80), nullable=False, default="system", server_default="system"
    )

    __table_args__ = (
        UniqueConstraint("trial_key", name="uq_research_trial_manifests_trial_key"),
        CheckConstraint("item_count >= 1", name="ck_rtm_item_count_pos"),
        CheckConstraint(
            "(is_historical_backfill = false AND historical_frozen_at IS NULL) "
            "OR (is_historical_backfill = true AND historical_frozen_at IS NOT NULL)",
            name="ck_rtm_historical_provenance",
        ),
        Index(
            "ix_research_trial_manifests_batch_frozen",
            "batch_id",
            frozen_at.desc(),
        ),
    )


def _install_trial_manifest_triggers(target, connection, **kw) -> None:
    if connection.dialect.name != "postgresql":
        return
    from app.utils.trial_manifest_contract import (
        CREATE_ROW_IMMUTABILITY_FN_SQL,
        CREATE_ROW_IMMUTABILITY_TRIGGER_SQL,
        CREATE_TRUNCATE_IMMUTABILITY_FN_SQL,
        CREATE_TRUNCATE_IMMUTABILITY_TRIGGER_SQL,
        DROP_ROW_IMMUTABILITY_TRIGGER_SQL,
        DROP_TRUNCATE_IMMUTABILITY_TRIGGER_SQL,
        SHA256_PATTERN,
        TABLE_NAME,
        TRIAL_KEY_PATTERN,
    )

    # PostgreSQL-only regex CHECK constraints (SQLite lacks `~`, so ORM
    # Base.metadata.create_all stays portable while PG enforces identical rules
    # to the Alembic migration).
    for sql in (
        f"ALTER TABLE {TABLE_NAME} DROP CONSTRAINT IF EXISTS ck_rtm_trial_key_fmt",
        f"ALTER TABLE {TABLE_NAME} ADD CONSTRAINT ck_rtm_trial_key_fmt "
        f"CHECK (trial_key ~ '{TRIAL_KEY_PATTERN}')",
        f"ALTER TABLE {TABLE_NAME} DROP CONSTRAINT IF EXISTS ck_rtm_sha256_hex",
        f"ALTER TABLE {TABLE_NAME} ADD CONSTRAINT ck_rtm_sha256_hex "
        f"CHECK (manifest_sha256 ~ '{SHA256_PATTERN}')",
        CREATE_ROW_IMMUTABILITY_FN_SQL,
        DROP_ROW_IMMUTABILITY_TRIGGER_SQL,
        CREATE_ROW_IMMUTABILITY_TRIGGER_SQL,
        CREATE_TRUNCATE_IMMUTABILITY_FN_SQL,
        DROP_TRUNCATE_IMMUTABILITY_TRIGGER_SQL,
        CREATE_TRUNCATE_IMMUTABILITY_TRIGGER_SQL,
    ):
        connection.execute(text(sql))


sa_event.listen(
    ResearchTrialManifest.__table__, "after_create", _install_trial_manifest_triggers
)
