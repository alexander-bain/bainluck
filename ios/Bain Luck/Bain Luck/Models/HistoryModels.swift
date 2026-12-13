import Foundation

// MARK: - Event History Response

/// Historical probability, score, and source data for an event.
///
/// #10090 — `Equatable` is SYNTHESIZED over every stored field, here and on
/// every nested type, so the chart can tell a re-delivered identical payload
/// from a real correction (`OddsChartViewModel.history`). Never hand-write a
/// partial `==` on any of these: a same-edge backfill, a score or marker fix,
/// a withdrawn source or a moved pin must read as a change. Arrays compare in
/// order, optionals keep nil apart from empty, and a NaN compares unequal —
/// every doubt resolves to "changed", which only costs a rebuild.
nonisolated struct EventHistoryResponse: Decodable, Sendable, Equatable {
    let eventId: Int
    let homeTeam: String
    let awayTeam: String
    let completedAt: String?
    let status: String?
    let history: [HistoryPoint]
    let bookmakerHistory: [String: [BookmakerHistoryPoint]]?
    let scoreHistory: [ScoreHistoryPoint]?
    let espnHistory: [ESPNHistoryPoint]?
    let winProbHistory: [String: [WinProbHistoryPoint]]?
    let winProbSources: [String: WinProbSourceInfo]?
    let scoringPlays: [ScoringPlay]?
    /// The server's period boundaries with their provenance (#3348). Optional
    /// for the same reason `moments` is: additive, and an older cached payload
    /// has no key at all. Decoded per element by a tolerant initialiser — see
    /// `PeriodMarkerPayload` — so one malformed marker cannot blank the chart.
    let periodMarkers: [PeriodMarkerPayload]?
    /// The Moments Engine's confident subset (#1168 consumer 3, #3196). Optional
    /// because it is additive: an older cached payload has no key at all.
    let moments: [GameMomentPoint]?
    let aggregateLine: [AggregateLinePoint]?
    /// `false` when `commence_time` is the venue's expected RESOLUTION hour and
    /// not a start (#7878 / #8215 — Kalshi publishes no kick-off, so a tennis row
    /// clocked from it holds the far end of the match). The chart may not cut
    /// "Since Start" there, nor open the page's axis there. Optional: an older
    /// payload has no key, and absent keeps the scheduled start as before.
    let commenceTimeIsKickoff: Bool?
    /// `{v: "7878.v1", resolution_s: 300}`, served once per response by a server
    /// that classifies `win_prob_history` points (#7878, producer #8438). Its
    /// absence means the per-point `evidence` keys do not exist and the chart
    /// keeps its pre-contract gap rule. Optional and never-throwing: additive,
    /// and a malformed contract must not blank the chart.
    let evidenceContract: EvidenceContract?
    /// #9051 — whether the aggregate line's last point is the server's live pin
    /// of the detail hero, and the fold revision that pinned value was computed
    /// from (detail's `blend_fold_revision` twin; null when there is no pin).
    let blendEdgePinned: Bool?
    /// Observation time behind the synthetic read-time pin, never the pin time.
    var blendEdgeObservedAt: String? = nil
    let blendEdgeFoldRevision: ServedFoldRevision?
    /// #10090 — `{row_id: rev}` a complete FRESH build read every series it
    /// draws after, for exactly the rows it charts, pinned or not (producer
    /// `app/utils/history_coverage.py`). Read ordering only: never a price, a
    /// clock, a new point, a pin or a drawn vertex. Null on any cacheable,
    /// partial or doubtful build; a malformed vector decodes as no claim.
    let historyFoldRevision: ServedFoldRevision?
    /// #9496 — the prediction-market spread/total ladders' projected final
    /// (`pm_spread_data.projected_final`). Only that one field is read; see
    /// `PMSpreadData`. Optional and never-throwing: additive, and a malformed
    /// block must not blank the chart.
    let pmSpreadData: PMSpreadData?
    /// `true` when the server truncated pre-kickoff / pre-window history under
    /// `range=since_start` (#13606 Part 2), telling the phone to upgrade lazily
    /// to `range=all` if the reader taps "All".
    var preWindowOmitted: Bool? = nil
    let points: Int?
    let bookmakerCount: Int?
    let snapshotCount: Int?
    let espnSnapshotCount: Int?
}

/// `pm_spread_data` on `/history` (#9496), reduced to the one field the page
/// prints.
///
/// The server solves `projected_final` from Kalshi/Polymarket spread and total
/// LADDERS (`backend/app/utils/binary_spread.py` `select_projected_final`),
/// names the source of each half, refuses any pair that is not a scoreline,
/// and withholds it once the game is final (#5078). Web's
/// `eventPageProjectedPair` falls back to it before kickoff whenever the
/// sportsbooks' pair is not a margin — baseball's run line — and the phone
/// never read it, so tomorrow's Red Sox–Yankees page held a served forecast it
/// could not use. The ladders themselves are the chart's business and are not
/// decoded here.
nonisolated struct PMSpreadData: Decodable, Sendable, Equatable {
    let projectedFinal: ProjectedFinal?

    nonisolated struct ProjectedFinal: Decodable, Sendable, Equatable {
        let homeScore: Double
        let awayScore: Double
        let spreadSource: String?
        let totalSource: String?
        var spreadSources: [String]? = nil
        var totalSources: [String]? = nil

        /// Call 298 (`#15527`): true when `/history`'s `pm_spread_data.projected_final`
        /// relied on sportsbook spread or total lines.
        var usesSportsbooks: Bool {
            spreadSource == "sportsbook"
                || totalSource == "sportsbook"
                || (spreadSources?.contains("sportsbook") ?? false)
                || (totalSources?.contains("sportsbook") ?? false)
        }
    }

    private enum CodingKeys: String, CodingKey { case projectedFinal }

    init(projectedFinal: ProjectedFinal?) {
        self.projectedFinal = projectedFinal
    }

    /// NEVER THROWS, for the reason `EvidenceContract.init(from:)` gives: a
    /// mistyped block degrades to "no projection", never to "no chart".
    init(from decoder: Decoder) throws {
        let c = try? decoder.container(keyedBy: CodingKeys.self)
        projectedFinal = (try? c?.decodeIfPresent(ProjectedFinal.self, forKey: .projectedFinal)) ?? nil
    }
}

// MARK: - History Points

/// Aggregated odds history point for an event.
nonisolated struct HistoryPoint: Decodable, Sendable, Equatable {
    let timestamp: String
    let homeProbability: Double?
    let awayProbability: Double?
    var drawProbability: Double? = nil
    let bookmakerCount: Int?
    let projectedHomeScore: Double?
    let projectedAwayScore: Double?
}

/// Bookmaker-specific odds history point for an event.
nonisolated struct BookmakerHistoryPoint: Decodable, Sendable, Equatable {
    let timestamp: String
    let homeProbability: Double?
    let awayProbability: Double?
    let homeMoneyline: Int?
    let awayMoneyline: Int?
    let projectedHomeScore: Double?
    let projectedAwayScore: Double?
    /// #10239 / #10461 — `"recorded"` / `"synthetic"` (a row the route re-stamped
    /// at its window cutoff). ABSENCE PROVES NOTHING: a reader may treat an
    /// unmarked row as recorded only where the route had no cutoff
    /// (`ProjectedFinalPointsMount`). A mistyped value decodes as nil.
    let kind: String?
    /// #10461 — OUR original capture instant (ISO-8601 with its offset), never a
    /// venue trade time. A mistyped value decodes as nil.
    let observedAt: String?
    /// True when the row carries a `kind` or `observed_at` key at all, whatever
    /// its value. A mistyped `kind` decodes as nil, and without this a row with
    /// malformed provenance would read exactly like a pre-contract row.
    let servesProvenance: Bool

    private enum CodingKeys: String, CodingKey {
        case timestamp, homeProbability, awayProbability, homeMoneyline, awayMoneyline
        case projectedHomeScore, projectedAwayScore, kind, observedAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        timestamp = try c.decode(String.self, forKey: .timestamp)
        homeProbability = try c.decodeIfPresent(Double.self, forKey: .homeProbability)
        awayProbability = try c.decodeIfPresent(Double.self, forKey: .awayProbability)
        homeMoneyline = try c.decodeIfPresent(Int.self, forKey: .homeMoneyline)
        awayMoneyline = try c.decodeIfPresent(Int.self, forKey: .awayMoneyline)
        projectedHomeScore = try c.decodeIfPresent(Double.self, forKey: .projectedHomeScore)
        projectedAwayScore = try c.decodeIfPresent(Double.self, forKey: .projectedAwayScore)
        kind = (try? c.decodeIfPresent(String.self, forKey: .kind)) ?? nil
        observedAt = (try? c.decodeIfPresent(String.self, forKey: .observedAt)) ?? nil
        servesProvenance = c.contains(.kind) || c.contains(.observedAt)
    }
}

/// Score snapshot captured during an event.
nonisolated struct ScoreHistoryPoint: Decodable, Sendable, Equatable {
    let timestamp: String
    let homeScore: Int
    let awayScore: Int
}

/// ESPN win-probability and game-state snapshot.
nonisolated struct ESPNHistoryPoint: Decodable, Sendable, Equatable {
    let timestamp: String
    let homeProbability: Double?
    let gameClock: String?
    let period: String?
    let homeScore: Int?
    let awayScore: Int?
}

/// Source-specific win-probability snapshot with optional game state.
nonisolated struct WinProbHistoryPoint: Decodable, Sendable, Equatable {
    let timestamp: String
    let homeProbability: Double?
    var awayProbability: Double? = nil
    var drawProbability: Double? = nil
    let gameState: WinProbGameState?
    /// `true` on the ONE point the backend synthesises at "now" on a live game,
    /// carrying the series' last real value forward
    /// (`_extend_win_prob_history_to_live_edge`, #920). A delivery time, not an
    /// observation: never a dot, never cadence, never a reading. Absent on
    /// every real row.
    let liveEdge: Bool?
    /// #7878 — what this point IS, under the response's `evidenceContract`.
    /// ABSENT on a plain reading (nearly every point). Read only when the
    /// response carries a contract this client knows; see
    /// `OddsChartView.servedEvidence(for:resolution:)`.
    let evidence: WinProbEvidence?
}

/// The served evidence contract (#7878, `backend/app/utils/winprob_evidence.py`).
///
/// `resolution_s` is the display evidence resolution G — an interval between
/// readings wider than G is UNKNOWN. It is NOT a freshness SLA and not proof of
/// continuous observation (Codex card-B decision, 2026-09-24).
nonisolated struct EvidenceContract: Decodable, Sendable, Equatable {
    /// The only contract version this client knows how to read.
    static let knownVersion = "7878.v1"

    let v: String?
    let resolutionS: Double?

    private enum CodingKeys: String, CodingKey { case v, resolutionS }

    init(v: String?, resolutionS: Double?) {
        self.v = v
        self.resolutionS = resolutionS
    }

    /// NEVER THROWS, for the reason `PeriodMarkerPayload.init(from:)` gives: this
    /// sits inside `EventHistoryResponse`, so a scalar or mistyped contract must
    /// degrade to "no contract", never to "no chart".
    init(from decoder: Decoder) throws {
        let c = try? decoder.container(keyedBy: CodingKeys.self)
        v = (try? c?.decodeIfPresent(String.self, forKey: .v)) ?? nil
        resolutionS = (try? c?.decodeIfPresent(Double.self, forKey: .resolutionS)) ?? nil
    }

    /// G in seconds, or nil when this is not a contract this client can read —
    /// an unknown version, or a missing / non-positive / non-finite resolution.
    /// Nil keeps the pre-contract gap rule, exactly as before the producer shipped.
    var readableResolution: TimeInterval? {
        guard v == Self.knownVersion, let resolutionS,
              resolutionS.isFinite, resolutionS > 0 else { return nil }
        return resolutionS
    }
}

/// One point's served `evidence` object: `{kind, covered_through?}`.
///
/// Kinds the producer writes: `observed` (a reading that also proves coverage
/// through `covered_through`), `candle` / `price_history` (venue backfill),
/// `live_edge`, `final` (our resolved result), `terminal_row` (a finished
/// game's last row, rewritten in place). Every field optional and the
/// initialiser never throws: an unreadable object still says "this point is
/// not a plain reading", which is exactly how the chart treats it (fails
/// closed — drawn, proves nothing).
nonisolated struct WinProbEvidence: Decodable, Sendable, Equatable {
    let kind: String?
    let coveredThrough: String?

    private enum CodingKeys: String, CodingKey { case kind, coveredThrough }

    init(kind: String?, coveredThrough: String? = nil) {
        self.kind = kind
        self.coveredThrough = coveredThrough
    }

    init(from decoder: Decoder) throws {
        let c = try? decoder.container(keyedBy: CodingKeys.self)
        kind = (try? c?.decodeIfPresent(String.self, forKey: .kind)) ?? nil
        coveredThrough = (try? c?.decodeIfPresent(String.self, forKey: .coveredThrough)) ?? nil
    }
}

/// Game-state fields paired with a win-probability snapshot.
nonisolated struct WinProbGameState: Decodable, Sendable, Equatable {
    let period: String?
    let clock: String?
    let inning: Int?
    let homeScore: Int?
    let awayScore: Int?
    /// #11356 — how the producer timed this reading: `"espn"` (the game clock
    /// ESPN served) or `"wall_clock"` (the imprecise fallback when the ESPN name
    /// match fails; `odds_polling.py`). Additive and lenient: absent, null or
    /// unreadable is nil — never `"wall_clock"` — and can never fail the point,
    /// its siblings or the response. Read only by
    /// `OddsChartView.withheldSources9483`.
    @LenientDecode var timeSource: String? = nil
}

// MARK: - Win Prob Source Info

/// Display and attribution metadata for a win-probability source.
nonisolated struct WinProbSourceInfo: Decodable, Sendable, Equatable {
    let displayName: String?
    let type: String?
    let color: String?
    let dashPattern: String?
    let methodology: String?
    let attribution: String?
}

// MARK: - Scoring Play

/// Scoring event shown on the event history timeline.
nonisolated struct ScoringPlay: Decodable, Sendable, Equatable {
    let timestamp: String?
    let team: String?
    let description: String?
    let type: String?
    let shortText: String?
    let homeScore: Int?
    let awayScore: Int?
    let period: String?
    let gameClock: String?
}

// MARK: - Period Marker (served)

/// One entry of the served `period_markers` array (#3348).
///
/// `source` names the tier that answered — `statpal`, `espn_box`, `win_prob`
/// and `espn_state` are INSTRUMENTS; `estimated` is arithmetic on the scheduled
/// start and nobody observed it. `precision` (`boundary_observed` /
/// `first_seen` / `first_score`) and `notBefore` ride only on the observed
/// football transition tier: the period began after `notBefore` and at or
/// before `timestamp`. A marker without them is a first observation, not an
/// exact start.
///
/// EVERY FIELD IS OPTIONAL AND EVERY FIELD IS DECODED WITH `try?`, for the
/// reason `GameMomentPoint` gives: this type sits inside `EventHistoryResponse`,
/// and a single throwing element takes the whole history payload down with it
/// (gotcha #42). A marker the client cannot read is dropped in exactly one
/// place, `OddsChartView.servedPeriodMarkers(from:)`, which is pure and tested.
nonisolated struct PeriodMarkerPayload: Decodable, Sendable, Equatable {
    let timestamp: String?
    let period: String?
    let source: String?
    let precision: String?
    let notBefore: String?

    /// The server's word for "placed by arithmetic, seen by nobody".
    static let estimatedSource = "estimated"

    /// True when the server says nobody observed this boundary.
    var isEstimated: Bool { source == Self.estimatedSource }

    /// True when a NAMED instrument observed this boundary. A marker with no
    /// `source` is UNKNOWN — neither observed nor estimated — and the phone,
    /// which draws only what was observed (#6718), does not admit it. Missing
    /// evidence is not evidence of observation (codex 2026-09-23 correction).
    var isObserved: Bool {
        guard let source, !source.isEmpty else { return false }
        return source != Self.estimatedSource
    }

    private enum CodingKeys: String, CodingKey {
        case timestamp, period, source, precision, notBefore
    }

    init(timestamp: String?, period: String?, source: String?,
         precision: String? = nil, notBefore: String? = nil) {
        self.timestamp = timestamp
        self.period = period
        self.source = source
        self.precision = precision
        self.notBefore = notBefore
    }

    /// NEVER THROWS. `try?` on each field covers a mistyped field, but the
    /// container itself is the other failure: a `null` or a bare scalar in the
    /// array reaches this initialiser with no keyed container to open, and
    /// `decoder.container(keyedBy:)` throws — which took the WHOLE
    /// `EventHistoryResponse` down (codex 2026-09-23, `CODEX-marker-decode.log`:
    /// scalar and null entries each failed the envelope while the reviewed
    /// candidate claimed per-element tolerance). Such an entry decodes to an
    /// all-nil marker, which `servedPeriodMarkers(from:)` drops for having no
    /// timestamp. The element is still consumed, so the unkeyed cursor moves on.
    init(from decoder: Decoder) throws {
        guard let c = try? decoder.container(keyedBy: CodingKeys.self) else {
            timestamp = nil
            period = nil
            source = nil
            precision = nil
            notBefore = nil
            return
        }
        timestamp = try? c.decodeIfPresent(String.self, forKey: .timestamp)
        period = try? c.decodeIfPresent(String.self, forKey: .period)
        source = try? c.decodeIfPresent(String.self, forKey: .source)
        precision = try? c.decodeIfPresent(String.self, forKey: .precision)
        notBefore = try? c.decodeIfPresent(String.self, forKey: .notBefore)
    }
}

// MARK: - Game Moment

/// One confident "this is what moved the line" annotation from the Moments Engine
/// (#1168): a scoring event joined to a win-probability swing, offline, and gated
/// server-side.
///
/// EVERY FIELD IS OPTIONAL AND THAT IS THE POINT. This type sits inside
/// `EventHistoryResponse`, so a single moment row that throws takes the whole
/// history payload down and blanks the chart — the reader loses the curve to gain
/// nothing (gotcha #42: one bad item must never wipe the pass). Optional fields make
/// the element unable to throw, which is also why there is no tolerant per-element
/// decoder here: it would be unreachable code. The rows that cannot be drawn are
/// dropped in exactly one place, `OddsChartView.chartMoments(from:points:)`, which is
/// pure and tested.
///
/// The `confidence >= 0.5` gate and the `moments:surface_enabled` kill switch both
/// live in `routes/events.py`. The client deliberately does NOT re-gate: an empty
/// array is the kill switch working, and a second client-side threshold would make
/// the server's switch a half-measure that needs an App Store release to complete.
nonisolated struct GameMomentPoint: Decodable, Sendable, Equatable {
    let ts: String?
    let label: String?
    let confidence: Double?
    let momentType: String?
    let actorTeam: String?
    /// Signed swing in probability points, 0.0–1.0 (0.935 = "+93.5 pts" in the label).
    let probDelta: Double?
    let period: String?
}

// MARK: - Aggregate Line

/// Aggregated home and away probability point for charting.
nonisolated struct AggregateLinePoint: Decodable, Sendable, Equatable {
    let timestamp: String
    let homeProbability: Double
    let awayProbability: Double?
    var drawProbability: Double? = nil
}
