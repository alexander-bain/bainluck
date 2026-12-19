import Foundation

// MARK: - Search Response

/// Search results response containing teams, events, futures, and facets.
nonisolated struct SearchResponse: Decodable, Sendable {
    let query: String
    let teams: [SearchTeam]?
    /// Tournament/ceremony concepts the server derived from the matched markets
    /// (#999 L2-65). Optional because it post-dates this model and an older
    /// cached payload has no such key.
    let eventConcepts: [SearchEventConcept]?
    let results: [SearchEvent]
    let futures: [SearchFuturesMarket]
    /// Server-composed topical families (#993 L2-41/42) — the grouping that turns
    /// ten sibling rows into one answer. See `SearchFuturesFamily`.
    let futuresFamilies: [SearchFuturesFamily]?
    let pagination: SearchPagination?
    let sports: [SportFacet]?
    let filters: SearchFilters?
    let didYouMean: String?
    /// The stages `/api/events/search` could not finish (#1740 site 2).
    ///
    /// The route carries a 20,000 ms deadline and sheds stages rather than
    /// erroring when it runs out, naming each one it dropped here. ADDITIVE on
    /// the wire — `**({"degraded": degraded} if degraded else {})` at the payload
    /// site — so an absent key, and an empty list, both mean the answer really
    /// was complete. A list of stage names, NOT a boolean: `["futures"]`,
    /// `["teams", "event_count"]`.
    ///
    /// Undecoded until now, which is the whole defect: the phone saw six empty
    /// collections and printed "No results found for X" — an assertion about what
    /// exists, made from a request we abandoned. See `SearchAnswerState`.
    ///
    /// The stage names are for US, not for the reader: nothing built from this
    /// puts a stage name on screen (notice 34).
    let degraded: [String]?
    /// #15578 — metadata when `/api/events/search` ran a chance-based number search.
    let numberSearch: SearchNumberSearchMeta15578?
    /// Optional top-level `collections` producer cards (#9653). The shared
    /// decoder tolerates missing/null lists and isolates malformed siblings.
    let collectionDiscovery: ContainerDiscoveryResponse?
    /// #12417: the server's one best answer (search answer contract v0, #12290).
    /// Absent, null, or malformed all read as nil so the door falls back to lists.
    var answer: SearchAnswer12417? = nil
}

extension SearchResponse {
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        query = try c.decode(String.self, forKey: .query)
        teams = try c.decodeIfPresent([SearchTeam].self, forKey: .teams)
        eventConcepts = try c.decodeIfPresent([SearchEventConcept].self, forKey: .eventConcepts)
        results = try c.decode([SearchEvent].self, forKey: .results)
        futures = try c.decode([SearchFuturesMarket].self, forKey: .futures)
        futuresFamilies = try c.decodeIfPresent([SearchFuturesFamily].self, forKey: .futuresFamilies)
        pagination = try c.decodeIfPresent(SearchPagination.self, forKey: .pagination)
        sports = try c.decodeIfPresent([SportFacet].self, forKey: .sports)
        filters = try c.decodeIfPresent(SearchFilters.self, forKey: .filters)
        didYouMean = try c.decodeIfPresent(String.self, forKey: .didYouMean)
        degraded = try c.decodeIfPresent([String].self, forKey: .degraded)
        numberSearch = try c.decodeIfPresent(SearchNumberSearchMeta15578.self, forKey: .numberSearch)
        // Optional/new collection data must never make an ordinary answer fail.
        // This reads the SAME response envelope; it performs no network request.
        collectionDiscovery = try? ContainerDiscoveryResponse(from: decoder)
        answer = (try? c.decodeIfPresent(SearchAnswer12417.self, forKey: .answer)) ?? nil
    }

    private enum CodingKeys: String, CodingKey {
        case query, teams, eventConcepts, results, futures, futuresFamilies
        case pagination, sports, filters, didYouMean, degraded, numberSearch, answer
    }
}

/// #12417: `answer` on `GET /api/events/search`, contract v0 (#12290).
nonisolated struct SearchAnswer12417: Decodable, Sendable {
    nonisolated enum Kind: String, Decodable, Sendable {
        case game, outcome, market, set
    }

    nonisolated struct Outcome: Decodable, Sendable {
        let id: Int
        let name: String
        let probability: Double?
    }

    nonisolated struct AnswerSet: Decodable, Sendable {
        let slug: String?
        let title: String?
        let href: String?
        /// The set's games, in order.
        let items: [SearchEvent]

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            slug = try? c.decodeIfPresent(String.self, forKey: .slug)
            title = try? c.decodeIfPresent(String.self, forKey: .title)
            href = try? c.decodeIfPresent(String.self, forKey: .href)
            // One malformed game must not cost the reader the others.
            var rows = try c.nestedUnkeyedContainer(forKey: .items)
            var decoded: [SearchEvent] = []
            while !rows.isAtEnd {
                if let row = try? rows.decode(SearchEvent.self) { decoded.append(row) }
                else { _ = try? rows.decode(SkipRow12417.self) }
            }
            items = decoded
        }

        private enum CodingKeys: String, CodingKey { case slug, title, href, items }
    }

    let kind: Kind
    let understood: String?
    let exact: Bool
    let game: SearchEvent?
    let market: SearchFuturesMarket?
    let outcome: Outcome?
    let set: AnswerSet?

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        kind = try c.decode(Kind.self, forKey: .kind)
        understood = try? c.decodeIfPresent(String.self, forKey: .understood)
        exact = ((try? c.decodeIfPresent(Bool.self, forKey: .exact)) ?? nil) ?? false
        game = (try? c.decodeIfPresent(SearchEvent.self, forKey: .game)) ?? nil
        if let row = (try? c.decodeIfPresent(SearchFuturesMarket.self, forKey: .market)) ?? nil {
            market = row
        } else {
            market = ((try? c.decodeIfPresent(SearchFuturesFamily.self, forKey: .market)) ?? nil)?.headline
        }
        outcome = (try? c.decodeIfPresent(Outcome.self, forKey: .outcome)) ?? nil
        set = (try? c.decodeIfPresent(AnswerSet.self, forKey: .set)) ?? nil
    }

    private enum CodingKeys: String, CodingKey {
        case kind, understood, exact, game, market, outcome, set
    }
}

/// Advances past one row that does not decode.
nonisolated struct SkipRow12417: Decodable {}

nonisolated struct SearchNumberSearchMeta15578: Decodable, Equatable, Sendable {
    let kind: String
    let targetPct: Int?
    let category: String?
    let poolLimit: Int?
}

nonisolated struct SearchFuturesNumberSearch15578: Decodable, Equatable, Sendable {
    let kind: String
    let gapPct: Double?
    let chancePct: Double?
    let poolLimit: Int?
}

/// A tournament, ceremony or race the query names, derived server-side from the
/// winner-field markets that matched (#999 L2-65).
///
/// `marketId` is the market it was DERIVED FROM, not a separate thing — which is
/// why `SearchGrouping.novelConcepts` exists. See the note there.
nonisolated struct SearchEventConcept: Decodable, Identifiable, Sendable {
    /// Canonical `event:<domain>:<slug>`.
    let key: String
    let name: String
    let domain: String?
    let marketId: Int?

    var id: String { key }
}

/// One server-composed family of related markets.
///
/// The server groups by story key or query-named entity, ranks the members, and
/// hands back a `headline` plus up to four `members`. A family forms only at two
/// or more members, so a lone market never arrives wrapped in group chrome.
///
/// Two counts, and they mean different things:
///  - `memberCount` is the TRUE family size (19 for Grand Slam Tennis today).
///  - `moreCount` is a promise about THIS PAGE: how many further members the
///    response also ships in the flat `futures` list, i.e. how many are drawn
///    BELOW this card. It is deliberately not `memberCount - shown` (#2646);
///    that read once printed "+6 more markets below" above a page with one.
nonisolated struct SearchFuturesFamily: Decodable, Identifiable, Sendable {
    let familyKey: String
    let label: String
    let headline: SearchFuturesMarket
    let members: [SearchFuturesMarket]
    let moreCount: Int?
    let memberCount: Int?

    var id: String { familyKey }
}

/// Event result returned by search endpoints.
nonisolated struct SearchEvent: Decodable, Identifiable, Sendable {
    let id: Int
    let externalId: String?
    let sport: String?
    let homeTeam: String
    let awayTeam: String
    let commenceTime: String?
    /// #8841 — the server's word that `commenceTime` is a PLACEHOLDER the venue
    /// has not announced (StatPal lists MLB postseason games on the hour before
    /// MLB sets a time; the Red Sox @ Yankees Wild Card games sat at 20:00Z and
    /// printed "Sep 29 1:00 PM"). The day is real, the clock is not. Optional
    /// because an older server or cache omits it; absent reads as `false` — read
    /// it as `startIsTbd == true`, never as a third state.
    let startIsTbd: Bool?
    let status: String?
    let homeScore: Int?
    let awayScore: Int?
    var scoreSourceUnavailable: Bool? = nil
    let metadata: EventMetadata?
    let espn: ESPNData?
    let winProbabilitySources: [String: WinProbSource]?
    let ei: EIData?
    let pulse: EIData?
    let currentOdds: CurrentOdds?
    let bookmakerOdds: [BookmakerOdds]?
    let highlight: Highlight?
    let openingOdds: OpeningOdds?
    /// #4967 — search can serve a hero chance without a `current_odds` object.
    let heroProbability: Double?
    let heroProbabilityAway: Double?
    /// #12824 — older search results can identify the hero pair as an opening line.
    var heroProbabilitySource: String? = nil
    /// #5811 — `venue_closed_no_winner`, served by `/api/events/search`;
    /// present only when true. See `EventDetail.venueClosedNoWinner`.
    let venueClosedNoWinner: Bool?
    var sportKey: String? = nil
    var sportName: String? = nil
    var prematchOdds: PrematchOdds? = nil
    var pregameProjection: PregameProjection? = nil
    var finalScorePeriod: String? = nil
    var homeTeamData: TeamData? = nil
    var awayTeamData: TeamData? = nil
    var homeImageUrl: String? = nil
    var awayImageUrl: String? = nil
    var homeFlagUrl: String? = nil
    var awayFlagUrl: String? = nil

    /// The TEAM-PAGE rails' own probability pair, and the two orientation fields
    /// that come with them (`routes/teams.py::_format_event_brief`).
    ///
    /// #6444 — **this is #4967 exactly, one route over.** That fix named the two
    /// fields `/api/events` serves; the team brief serves two *differently named*
    /// ones and kept the bug. Its whole key set is
    ///
    ///     id · home_team · away_team · home_score · away_score · status
    ///     commence_time · sport_key · is_home · opponent · win_probability
    ///     pregame_win_probability · completed_at
    ///
    /// — no `current_odds`, no `hero_probability` — so the row that drew a
    /// percentage only from `currentOdds?.homeProbability` could never bind, and
    /// every Upcoming row on every team page drew no number at all, including a
    /// game an hour from first pitch. Measured on production 2026-09-15:
    /// `/api/teams/boston-red-sox-mlb` served a number on 8 of the 10 rows Alex
    /// saw blank.
    ///
    /// **`winProbability` is already THIS PAGE'S TEAM's number.** The server
    /// applies the away complement itself (`teams.py:559`) off the two-way
    /// normalised blend, so a client complement would be the #5363 defect
    /// re-introduced rather than avoided: do not take `1 −` it, and do not put it
    /// through `DrawPricedWinner`, whose input was the raw three-way book price
    /// this route does not serve. Cross-checked on a draw-priced league: Arsenal
    /// away at Brighton serves `win_probability` 0.730 beside a
    /// `pregame_win_probability` of 0.737 — the complement of the blend and the
    /// stored away column, two independent derivations, agreeing.
    ///
    /// 🔴 **`winProbability` IS NOT A RESULT.** On a settled row it is the last
    /// mid-game blend, frozen where capture stopped, and it contradicts the event
    /// page one tap away: measured 2026-09-15, 15309637 reads 0.079 here and
    /// `hero_probability: 0.0, source: "settled"` there; 15311111 reads 0.999
    /// against 1.0; 15312924 reads 0.036 against 0.0. A settled row prints
    /// `pregameWinProbability` as the call we made, which is what the web card
    /// does and why its docstring refuses the current number. ``TeamGameRow``
    /// owns that rule so no second surface has to rediscover it.
    let winProbability: Double?
    let pregameWinProbability: Double?
    /// #12581 / #12926 / #12865 — server-owned source attribution marks.
    /// On `/api/teams/{slug}`, `sourceMark` and `pregameSourceMark` describe this
    /// page's team (`isHome`); on `/api/events/search`, `sourceMark` and
    /// `awaySourceMark` describe the home and away sides.
    var sourceMark: SourceMark? = nil
    var awaySourceMark: SourceMark? = nil
    var pregameSourceMark: SourceMark? = nil
    var awayPregameSourceMark: SourceMark? = nil
    /// Served orientation. Preferred over comparing `homeTeam` to the page's team
    /// name: one name variant flips the row to the wrong side silently, and the
    /// payload states the answer outright.
    let isHome: Bool?
    let opponent: String?
    /// #9208 — the team brief's `stoppage` ("Canceled", "Postponed"), the
    /// server's own run of the authority-stoppage allowlist (ux #10052). The
    /// team door serves no `espn` block, so this is the only place that row
    /// carries the word. Absent on search rows, which carry `espn.period`.
    let stoppage: String?

    /// The authority's word for a suspended row, whichever door served it:
    /// `espn.period` (search, feed) or the team brief's `stoppage`. Read by the
    /// badge through ``EventState/suspendedLabel(authorityPeriod:)``.
    var authorityPeriod: String? { espn?.period ?? stoppage }
}

/// Futures market result returned by search endpoints.
nonisolated struct SearchFuturesMarket: Decodable, Identifiable, Sendable {
    let id: Int
    let name: String
    let sport: String?
    let sportName: String?
    let category: String?
    let llmSportCategory: String?
    let status: String?
    let source: String?
    let resolutionDate: String?
    let topOutcomes: [SearchFuturesOutcome]?
    let outcomeCount: Int?
    let updatedAt: String?
    /// #10298 — set only when this market is the venue's listing for a game
    /// whose own card is in the same response. The row then links to the
    /// questions instead of printing a second favourite beside the game card.
    var relatedGameListing: RelatedGameListing? = nil
    /// #14758: optional short label emitted on question-named sibling_family members.
    var shortLabel: String? = nil
    /// #15378: withheld price count and explicit no-recent-probability flag for search rows.
    var pricesWithheld: Int? = nil
    var noRecentProbability: Bool? = nil
    /// #15578: chance/gap metadata attached by the server's number-search selector.
    var numberSearch: SearchFuturesNumberSearch15578? = nil

    /// #9963: date-ordered search outcomes are a ladder, not a ranked field.
    /// Name the earliest date at or above even, using Discover's existing rule.
    /// Unrecognized/mixed labels, called leaders and no crossover keep the
    /// row's existing fallback; neither array position nor rank proves a date.
    @MainActor var dateLadderAnswer: SearchFuturesOutcome? {
        guard status != "resolved", let outcomes = topOutcomes, outcomes.count > 1 else { return nil }
        // Each row keeps its existing called-result leader, including a called
        // leg on an open market. Flat rows can show its grade without a quote.
        guard outcomes.first?.verdict(in: self) == nil,
              outcomes.first(where: { $0.probability != nil })?.verdict(in: self) == nil else { return nil }
        let dated = outcomes.compactMap { outcome -> (SearchFuturesOutcome, Double)? in
            Self.dateRungValue(outcome.name).map { (outcome, $0) }
        }
        guard dated.count == outcomes.count else { return nil }
        let ordered = dated.sorted { $0.1 < $1.1 }
        let points = ordered.map { outcome, value in
            FeedDiscoverThresholdPoint(
                source: "date_bucket", label: outcome.name, value: value, unit: nil,
                direction: "before",
                probability: outcome.probability.flatMap { $0.isFinite && (0...1).contains($0) ? $0 : nil },
                needsSiblingMarkets: nil
            )
        }
        return heatMapBetterThanEvenIndex(points).map { ordered[$0].0 }
    }

    /// Direction 228 (#12885) & #8834: on a numerical scale search row (which `/search`
    /// may serve in threshold order with row 0 at 99%), quote the modal / crossing answer
    /// rung rather than blindly assuming index 0 is the leader.
    @MainActor var numericalLadderAnswer: SearchFuturesOutcome? {
        guard status != "resolved", let outcomes = topOutcomes, outcomes.count > 1 else { return nil }
        guard outcomes.first?.verdict(in: self) == nil,
              outcomes.first(where: { $0.probability != nil })?.verdict(in: self) == nil else { return nil }
        let probSum = outcomes.compactMap(\.probability).reduce(0, +)
        let isCumulative = probSum > 1.35 || outcomes.allSatisfy {
            let r = NumericalMarketScaleOrder228.parseLabelKey($0.name)?.relationRank ?? 0
            return r <= -1 || r >= 2
        }
        return NumericalMarketScaleOrder228.orderedAll(
            outcomes,
            label: \.name,
            probability: \.probability,
            totalOutcomeCount: outcomeCount ?? outcomes.count,
            isCumulative: isCumulative
        )?.first(where: \.isLeader)?.element
    }

    private static func dateRungValue(_ label: String) -> Double? {
        // Search does not serve threshold-point metadata. Recognize only a
        // complete calendar-date label, including Discover's Before/By form.
        let pattern = #"^(?:(?:Before|By) )?[A-Za-z]+ \d{1,2}, \d{4}$"#
        guard label.range(of: pattern, options: [.regularExpression, .caseInsensitive]) != nil else { return nil }
        let raw = label.replacingOccurrences(of: #"^(?:Before|By) "#, with: "", options: [.regularExpression, .caseInsensitive])
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        formatter.isLenient = false
        for format in ["MMMM d, yyyy", "MMM d, yyyy"] {
            formatter.dateFormat = format
            if let date = formatter.date(from: raw),
               formatter.string(from: date).caseInsensitiveCompare(raw) == .orderedSame {
                let parts = formatter.calendar.dateComponents([.year, .month, .day], from: date)
                if let year = parts.year, let month = parts.month, let day = parts.day {
                    return Double(year * 10_000 + month * 100 + day)
                }
            }
        }
        return nil
    }
}

/// Top outcome for a futures market search result.
nonisolated struct SearchFuturesOutcome: Decodable, Identifiable, Sendable {
    var renderedPercent: Int? = nil
    let id: Int
    let name: String
    let probability: Double?
    let americanOdds: Int?
    let rank: Int?
    let movement: Double?
    /// #8640: the leg's grade and who wrote it (latency's #8648). Read only
    /// through `OutcomeVerdict` — `is_winner` alone is not a grade. `var` with a
    /// default so the memberwise init keeps its old shape; `Decodable` still
    /// reads both keys.
    var isWinner: Bool? = nil
    var resolutionSource: String? = nil

    /// Has the venue already called this leg, as the row may say it?
    func verdict(in market: SearchFuturesMarket) -> OutcomeVerdict? {
        OutcomeVerdict.verdict(
            isWinner: isWinner,
            resolutionSource: resolutionSource,
            marketResolved: market.status == "resolved"
        )
    }
}

/// Pagination metadata for search results.
nonisolated struct SearchPagination: Decodable, Sendable {
    let page: Int
    let perPage: Int
    let totalResults: Int
    let totalPages: Int
    let hasNext: Bool
    let hasPrev: Bool
}

/// Sport facet count returned with search filters.
nonisolated struct SportFacet: Decodable, Sendable {
    let key: String
    let name: String
    let count: Int
}

/// Filters applied to a search request.
nonisolated struct SearchFilters: Decodable, Sendable {
    let sport: String?
    let daysBack: Int?
    let includeUpcoming: Bool?
}

// MARK: - Faceted Events Response

/// Paginated event results with facet counts for browse views.
nonisolated struct FacetedEventsResponse: Decodable, Sendable {
    let total: Int
    let page: Int
    let perPage: Int
    let filters: [String]
    let events: [FeedEventData]
    let facets: [String: [FacetTag]]
}

// MARK: - Faceted Futures Response

/// Paginated futures market results with facet counts for browse views.
nonisolated struct FacetedFuturesResponse: Decodable, Sendable {
    let total: Int
    let page: Int
    let perPage: Int
    let filters: [String]
    let markets: [FacetedFuturesMarket]
    let facets: [String: [FacetTag]]
}

/// Futures market row returned by faceted browsing.
nonisolated struct FacetedFuturesMarket: Decodable, Identifiable, Sendable {
    let id: Int
    let name: String
    let llmSportCategory: String?
    let source: String?
    let resolutionDate: String?
    let marketTags: [String]?
    let topOutcomes: [FacetedFuturesOutcome]?
    let outcomeCount: Int?
    let imageUrl: String?
    let hookDescription: String?
    var marketType: String? = nil
    var mutuallyExclusive: Bool? = nil
}

/// Outcome row embedded in a faceted futures market.
nonisolated struct FacetedFuturesOutcome: Decodable, Identifiable, Sendable {
    var renderedPercent: Int? = nil
    let id: Int
    let name: String
    let probability: Double?
    let movement: Double?
    var sortKey: Double? = nil
}

/// Named facet value and count used by browse filters.
nonisolated struct FacetTag: Decodable, Sendable {
    let tag: String
    let count: Int
}

// MARK: - Futures Movers Response

/// Response from the /api/futures/movers endpoint.
nonisolated struct FuturesMoversResponse: Decodable, Sendable {
    let movers: [FuturesMover]
    let timeframeHours: Int
}

/// Single outcome with significant probability movement.
nonisolated struct FuturesMover: Decodable, Identifiable, Sendable {
    let outcomeId: Int
    let name: String
    let marketId: Int
    let marketName: String?
    let currentProbability: Double?
    /// `probability_change_24h` / `rank_change_24h`. See `TolerantNumeric`.
    @TolerantNumeric var probabilityChange24h: Double?
    let currentAmericanOdds: Int?
    let rank: Int?
    @TolerantNumeric var rankChange24h: Int?

    var id: Int { outcomeId }

    private enum CodingKeys: String, CodingKey {
        case outcomeId, name, marketId, marketName, currentProbability
        case probabilityChange24h = "probabilityChange24H"
        case currentAmericanOdds, rank
        case rankChange24h = "rankChange24H"
    }
}

// MARK: - Typeahead Response

/// Typeahead suggestion response for the active query.
nonisolated struct TypeaheadResponse: Decodable, Sendable {
    let suggestions: [TypeaheadSuggestion]
    let query: String
    let didYouMean: String?
}

/// Lightweight catalog title completion returned by `GET /api/events/search/completions` (`840: D`).
nonisolated struct SearchCompletion840D: Decodable, Identifiable, Equatable, Sendable {
    let text: String
    let type: String
    let sportKey: String?
    let teamSlug: String?
    let eventId: Int?
    let marketId: Int?

    var id: String { "\(type)-\(text)-\(teamSlug ?? "")-\(eventId ?? 0)-\(marketId ?? 0)" }
}

/// Response from `GET /api/events/search/completions` (`840: D`).
nonisolated struct SearchCompletionsResponse840D: Decodable, Equatable, Sendable {
    let query: String
    let completions: [SearchCompletion840D]
}

/// Trending search queries for search discovery.
nonisolated struct TrendingSearchesResponse: Decodable, Sendable {
    let trending: [TrendingQuery]
}

/// Single trending query and its usage count.
nonisolated struct TrendingQuery: Codable, Equatable, Identifiable, Sendable {
    let query: String
    let count: Int
    var id: String { query }
}

/// Search typeahead suggestion for a team, event, or market.
nonisolated struct TypeaheadSuggestion: Decodable, Identifiable, Sendable {
    let type: String
    let text: String
    let abbreviation: String?
    let logo: String?
    let teamId: Int?
    let teamSlug: String?
    let sportKey: String?
    let eventId: Int?
    let status: String?
    let commenceTime: String?
    let marketId: Int?
    let marketTier: Int?
    let marketTypeLabel: String?
    /// #9208 — "Canceled" / "Postponed" on a suspended event row whose
    /// authority period is one of those words (live #10153, the same server
    /// allowlist as the team brief's `stoppage`). The key is ABSENT otherwise,
    /// and absent until that PR is on production — nil keeps the old badge.
    let stoppage: String?
    /// #10298 — the same key as ``SearchFuturesMarket/relatedGameListing``, on
    /// a futures row whose game is among the dropdown's event rows.
    var relatedGameListing: RelatedGameListing? = nil
    /// #14758: optional short label emitted on question-named sibling_family members.
    var shortLabel: String? = nil
    /// #15378: withheld price count and explicit no-recent-probability flag for search rows.
    var pricesWithheld: Int? = nil
    var noRecentProbability: Bool? = nil
    /// #15578: chance/gap metadata attached by the server's number-search selector.
    var numberSearch: SearchFuturesNumberSearch15578? = nil
    /// #10598 — `home_score` / `away_score`, served by `_typeahead_final_score`
    /// (#9226) on a FINISHED event row with both sides reported, and absent
    /// everywhere else. Without them the phone decoded the row and dropped the
    /// result: "Padres at Brewers · FINAL · Oct 4, 1:00 PM", while the web
    /// dropdown and the submitted results both said 3 - 4.
    var homeScore: Int? = nil
    var awayScore: Int? = nil

    var id: String { "\(type)-\(text)-\(marketId ?? teamId ?? eventId ?? 0)" }

    /// #10598 — the result a finished event suggestion prints beside its badge,
    /// or nil. The submitted-results row's arm (`SearchView`, #4306): AWAY
    /// first, because the row's text is away-first. Finished only — the server
    /// never sends a live score here, and a stray one would go stale between
    /// keystrokes. A half score is not a result, so it prints nothing. `0` is a
    /// score.
    var finalScoreText: String? {
        guard type == "event", EventState.isFinished(status),
              let away = awayScore, let home = homeScore else { return nil }
        return "\(away) - \(home)"
    }

    /// #10598 / #6444 — a played game prints the DAY, not the clock, as the
    /// submitted-results row does; every other row keeps the full form.
    var timeStyle: RelativeTimeText.Style {
        EventState.isFinished(status) ? .dayOnly : .full
    }
}

/// #10298 / #10089 — `related_game_listing`: a multi-question venue listing
/// for a game that is already on the page. Beside its own game it is shown as
/// "N questions on this game", never as percentages: its legs are spreads and
/// totals as well as winners, and naming a favourite from them put "Packers
/// 53%" next to the game card's "Lions 56%". The server decides membership and
/// the count; the phone never guesses either from leg names.
nonisolated struct RelatedGameListing: Decodable, Equatable, Sendable {
    let eventId: Int
    let questionCount: Int

    var label: String {
        "\(questionCount) \(questionCount == 1 ? "market" : "markets") on this game"
    }
}

/// Team result returned by search.
nonisolated struct SearchTeam: Decodable, Identifiable, Sendable {
    let id: Int
    let name: String
    let slug: String?
    let abbreviation: String?
    let logo: String?
    let record: String?
    let sportKey: String?
    /// The server's word that the search words name this team, not just share
    /// a word with it ("Patriots" names New England and George Mason; it does
    /// not name St Kitts & Nevis). Siri's team choice reads it (ruling 208-A).
    let queryNamesTeam: Bool?
}

// MARK: - Team Page

/// Full team page response with games, futures, and championship path.
nonisolated struct TeamPageResponse: Decodable, Sendable {
    let team: TeamPageTeam
    let upcomingEvents: [SearchEvent]
    let recentEvents: [SearchEvent]
    let futures: [TeamFutureItem]
    let championshipPath: [ChampionshipPathEntry]
    /// #13604 / #13583: Server marks cold/timed-out futures price screens distinctly
    /// so the client never presents a failed futures screen as "no futures".
    var futuresUnavailable: Bool? = nil
    var futuresPartial: Bool? = nil
    var futuresOmittedCount: Int? = nil
}

/// Roster player entry served on `/api/teams/{slug}` (`team.roster`).
nonisolated struct TeamRosterMember: Decodable, Equatable, Sendable {
    let name: String
    let espnId: String?
    let headshot: String?
    let position: String?
}

/// Lenient wrapper around `/api/teams/{slug}`'s `team.roster` (`team.roster_players`).
/// `roster_sync.py` appends plain ASCII-variant strings alongside rich player dicts for
/// accented names, and legacy rows may hold plain strings or non-array payloads.
/// Skips string/malformed elements and degrades non-array payloads to `[]` so `TeamPageResponse`
/// never fails decoding because of `roster`.
nonisolated struct LossyTeamRoster: Decodable, Equatable, Sendable {
    let members: [TeamRosterMember]

    private nonisolated struct AnyJSONValue: Decodable {
        init(from decoder: Decoder) throws {}
    }

    init(members: [TeamRosterMember] = []) {
        self.members = members
    }

    init(from decoder: Decoder) throws {
        guard var container = try? decoder.unkeyedContainer() else {
            self.members = []
            return
        }
        var parsed: [TeamRosterMember] = []
        while !container.isAtEnd {
            if let member = try? container.decode(TeamRosterMember.self) {
                parsed.append(member)
            } else if (try? container.decode(AnyJSONValue.self)) == nil {
                break
            }
        }
        self.members = parsed
    }
}

/// Team identity and display metadata for a team page.
nonisolated struct TeamPageTeam: Decodable, Sendable {
    let id: Int
    let slug: String
    let name: String
    let abbreviation: String?
    let location: String?
    let sportKey: String?
    let sportName: String?
    let primaryColor: String?
    let secondaryColor: String?
    let logoSmall: String?
    let logoLarge: String?
    let record: String?
    let standings: [String: AnyCodable]?
    var roster: LossyTeamRoster? = nil

    var rosterMembers: [TeamRosterMember] {
        roster?.members ?? []
    }
}

// TeamFutureItem defined in FuturesModels.swift (shared with team page + futures browsing)

/// One stage in a team's championship path summary.
nonisolated struct ChampionshipPathEntry: Decodable, Identifiable, Sendable {
    let tier: Int
    let label: String
    let marketName: String
    let marketId: Int
    let probability: Double?
    let rank: Int?
    let movement: Double?
    /// #11493 — the grid's verdict for this step. See ``TeamGridVerdict``.
    var state: String? = nil
    /// #12959 / #12581 — server-owned provenance mark for this step's displayed
    /// chance or settled grid verdict. Optional and defaulted to `nil`.
    var sourceMark: SourceMark? = nil

    var id: Int { tier }

    var gridVerdict: TeamGridVerdict? { state.flatMap(TeamGridVerdict.init(rawValue:)) }
}

// AnyCodable moved to CommonTypes.swift
