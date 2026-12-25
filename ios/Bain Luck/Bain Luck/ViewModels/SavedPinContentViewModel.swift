import Combine
import Foundation

/// #10011 — what My Stuff can draw for one saved pin that the team feed did not
/// carry. Build 33 showed pins only when they were ALSO in the followed-team
/// feed (`vm.items.filter(savedIDs)`), so a pinned market or another sport's
/// game had no content anywhere in My Stuff.
nonisolated enum SavedPinContent: Sendable {
    case event(FeedEventData)
    case market(FeedFuturesData)
    /// The server answered 404/410: the item is gone, the pin is not.
    case unavailable
    case failed

    /// The management list's vocabulary, so a fallback row reuses its titles.
    var metadata: PinMetadata? {
        switch self {
        case .event(let e): return .available(title: "\(e.awayTeam) at \(e.homeTeam)")
        case .market(let f): return .available(title: f.name)
        case .unavailable: return .unavailable
        case .failed: return .failed
        }
    }

    var hasCard: Bool {
        switch self {
        case .event, .market: return true
        case .unavailable, .failed: return false
        }
    }

    /// The server said something about the item — a card or "gone". A failed
    /// read said nothing, so it never replaces one of these.
    var isAnswer: Bool {
        if case .failed = self { return false }
        return true
    }

    /// The Pinned section, in saved-pin order. Futures use the detail's current
    /// field when available. Game pins keep the team feed card when present.
    /// Pins with nothing to draw yet are `fallbacks` — they stay
    /// listed and removable rather than disappearing. A confirmed gone answer
    /// (404/410) outranks a feed card for the same item: the feed can still
    /// carry a deleted row, and that card would read as a live game. A failed
    /// read says nothing about the item, so it never displaces the feed card.
    /// Collapse `container_member` future pins when their parent board (`parentLadderId`)
    /// is also present in `pins` (`#15187`), so My Stuff renders one row instead of two.
    /// Holds a `container_member` back while its matching `parentLadderId` board pin is still unloaded
    /// (lesson 553).
    static func dedupePins(
        _ pins: [SavedPin],
        content: [SavedPin: SavedPinContent]
    ) -> [SavedPin] {
        var boardIDs = Set<Int>()
        var pendingBoardIDs = Set<Int>()
        for pin in pins where pin.type == "future" {
            guard let entry = content[pin] else {
                pendingBoardIDs.insert(pin.value)
                continue
            }
            guard case .market(let f) = entry,
                  f.marketType != "container_member" else { continue }
            boardIDs.insert(f.id)
        }
        guard !boardIDs.isEmpty || !pendingBoardIDs.isEmpty else { return pins }
        return pins.filter { pin in
            guard pin.type == "future",
                  case .market(let f) = content[pin],
                  f.marketType == "container_member" else {
                return true
            }
            if let parentID = f.parentLadderId,
               boardIDs.contains(parentID) || pendingBoardIDs.contains(parentID) {
                return false
            }
            return true
        }
    }

    static func section(
        pins: [SavedPin],
        feed: [FeedItem],
        content: [SavedPin: SavedPinContent]
    ) -> (items: [FeedItem], fallbacks: [SavedPin]) {
        let visiblePins = dedupePins(pins, content: content)
        var items: [FeedItem] = []
        var fallbacks: [SavedPin] = []
        for pin in visiblePins {
            if case .unavailable = content[pin] {
                fallbacks.append(pin)
                continue
            }
            if pin.type == "future", case .market(let f) = content[pin] {
                items.append(item(type: "futures", event: nil, futures: f))
                continue
            }
            if let fed = feed.first(where: { matches($0, pin) }) {
                items.append(fed)
                continue
            }
            switch content[pin] {
            case .event(let e) where pin.type == "event":
                items.append(item(type: "event", event: e, futures: nil))
            default:
                fallbacks.append(pin)
            }
        }
        return (items, fallbacks)
    }

    private static func matches(_ item: FeedItem, _ pin: SavedPin) -> Bool {
        if pin.type == "event", item.type == "event", let e = item.event { return e.id == pin.value }
        if pin.type == "future", item.type == "futures", let f = item.futures { return f.id == pin.value }
        return false
    }

    private static func item(type: String, event: FeedEventData?, futures: FeedFuturesData?) -> FeedItem {
        FeedItem(type: type, score: 0, reason: nil, headline: nil, contextSummary: nil,
                 event: event, futures: futures, tournament: nil, concept: nil, bundle: nil,
                 personalized: nil, baseScore: nil, multiplier: nil, personalizationReasons: nil)
    }
}

/// Hydrates saved pins from their detail endpoints, at most three at once,
/// independent of followed teams, ranking, onboarding and team-feed state.
final class SavedPinContentViewModel: ObservableObject {
    typealias Lookup = @Sendable (SavedPin) async -> SavedPinContent
    @Published private(set) var content: [SavedPin: SavedPinContent] = [:]
    private let lookup: Lookup
    /// #16327: the read for a pull or a return. The ordinary read of a game may answer from the
    /// client's own copy for 15 seconds, and that copy is the old score the reader wants replaced.
    private let reread: Lookup
    private var generation = UUID()
    /// #16327: shown pins whose re-read was asked for and has not been answered. A later load
    /// calls off the one before it, and the screen starts a plain load of its own each time it
    /// comes back, so that load finishes these instead of leaving their old number up.
    private var awaitingReread: Set<SavedPin> = []

    init(client: APIClient = .shared) {
        lookup = { await SavedPinContentViewModel.lookupPin($0, client: client, fresh: false) }
        reread = { await SavedPinContentViewModel.lookupPin($0, client: client, fresh: false) }
    }

    /// One lookup for both reads.
    init(lookup: @escaping Lookup) {
        self.lookup = lookup
        reread = lookup
    }

    /// `refresh` re-reads every pin from the server (pull to refresh, or coming
    /// back to the screen) while the previous card stays up; a failed re-read
    /// keeps the card it had rather than turning a shown game into an error row.
    /// Otherwise only unread pins (and failed ones when `retryFailed`) are fetched.
    @MainActor
    func load(_ pins: [SavedPin], refresh: Bool = false, retryFailed: Bool = false) async {
        let token = UUID()
        generation = token
        content = content.filter { pins.contains($0.key) }
        awaitingReread = refresh ? Set(pins) : awaitingReread.intersection(pins)
        let needed = pins.filter { pin in
            guard let known = content[pin] else { return true }
            if awaitingReread.contains(pin) { return true }
            if case .failed = known { return retryFailed }
            return false
        }
        let rereading = awaitingReread
        await withTaskGroup(of: (SavedPin, SavedPinContent).self) { group in
            var iterator = needed.makeIterator()
            for _ in 0..<min(3, needed.count) {
                if let pin = iterator.next() {
                    let read = rereading.contains(pin) ? reread : lookup
                    group.addTask { (pin, await read(pin)) }
                }
            }
            while let (pin, result) = await group.next() {
                guard !Task.isCancelled, generation == token else {
                    group.cancelAll()
                    return
                }
                awaitingReread.remove(pin)
                if case .failed = result, let known = content[pin], known.isAnswer {
                    // keep the last good card, or the confirmed gone answer
                    // that keeps a stale feed card from coming back
                } else {
                    content[pin] = result
                }
                if let next = iterator.next() {
                    let read = rereading.contains(next) ? reread : lookup
                    group.addTask { (next, await read(next)) }
                }
            }
        }
    }

    /// A different account's pins must not inherit this one's in-flight reads.
    @MainActor
    func reset() {
        generation = UUID()
        awaitingReread = []
        content = [:]
    }

    /// `fresh` leaves the phone for a game. A market's read always does.
    nonisolated static func lookupPin(_ pin: SavedPin, client: APIClient, fresh: Bool) async -> SavedPinContent {
        do {
            if pin.type == "event" {
                let detail: EventDetail
                if fresh {
                    detail = try await client.fetchFreshEvent(id: pin.value)
                } else {
                    detail = try await client.fetchEvent(id: pin.value)
                }
                return .event(FeedEventData(savedPinDetail: detail))
            }
            return .market(FeedFuturesData(savedPinDetail: try await client.fetchFuturesDetail(
                id: pin.value, representation: .verifiedTitle
            )))
        } catch APIError.httpError(let code, _) where code == 404 || code == 410 {
            return .unavailable
        } catch {
            return .failed
        }
    }
}

extension FeedEventData {
    /// #10011 — the game card for a pin outside the team feed, from the same
    /// event-detail payload the canonical page reads — including the settled
    /// forecast and period, so a saved final compares as it does in Sports
    /// (#11296). Card-only fields the
    /// detail route does not serve (imagery, confidence, `ended_at`) stay nil,
    /// which every card already reads as "not said".
    nonisolated init(savedPinDetail d: EventDetail) {
        self.init(
            id: d.id, externalId: d.externalId, sport: d.sport, sportName: nil,
            homeTeam: d.homeTeam, awayTeam: d.awayTeam, commenceTime: d.commenceTime,
            startIsTbd: d.startIsTbd, status: d.status, homeScore: d.homeScore, awayScore: d.awayScore,
            scoreSourceUnavailable: d.scoreSourceUnavailable,
            blendFoldRevision: d.blendFoldRevision, heroProbabilitySource: d.heroProbabilitySource,
            heroProbabilityObservedAt: d.heroProbabilityObservedAt, currentOdds: d.currentOdds,
            openingOdds: d.openingOdds, prematchOdds: d.prematchOdds,
            pregameProjection: d.pregameProjection, finalScorePeriod: d.finalScorePeriod,
            highlight: d.highlight,
            homeTeamData: d.homeTeamData, awayTeamData: d.awayTeamData, metadata: d.metadata,
            espn: d.espn, ei: d.ei, pulse: d.pulse, winProbabilitySources: d.winProbabilitySources,
            confidenceTier: nil, confidenceScore: nil,
            homeImageUrl: nil, awayImageUrl: nil, homeFlagUrl: nil, awayFlagUrl: nil,
            endedAt: nil, discoverMarqueeFinal: nil, venueClosedNoWinner: d.venueClosedNoWinner,
            heroProbability: d.heroProbability, heroProbabilityAway: d.heroProbabilityAway
        )
    }
}

extension FeedFuturesData {
    /// #10011 — the market card for a pin outside the team feed. Leaders are the
    /// highest-priced outcomes; a graded winner leads and is named, so
    /// `FeedLifecycle.futuresIsSettled` treats the card as settled.
    /// #698: "graded winner" is the hero's own rule — a settled row whose
    /// result is unknown (a midrange `is_winner true`) is never named.
    nonisolated init(savedPinDetail d: FuturesMarketDetail) {
        let crowned = { (o: FuturesOutcome) in SettledResultDisplay698.heroWearsWinnerBadge(o, in: d) }
        let winner = d.outcomes.first(where: crowned)
        let ordered = d.outcomes.sorted { a, b in
            if crowned(a) != crowned(b) { return crowned(a) }
            if d.previewOutcomeLimit != nil, a.probability == b.probability { return a.id < b.id }
            return (a.probability ?? -1) > (b.probability ?? -1)
        }
        let leaders = ordered.prefix(Self.previewRowLimit(d.previewOutcomeLimit)).enumerated().map { index, o in
            var leader = FeedFuturesOutcome(id: o.id, name: o.name, probability: o.probability,
                                            rank: index + 1, movement: o.probabilityChange24h,
                                            isWinner: o.isWinner, resolutionSource: o.resolutionSource)
            leader.renderedPercent = o.renderedPercent
            if d.previewOutcomeLimit != nil { leader.sourceMark = o.sourceMark }
            return leader
        }
        self.init(
            id: d.id, externalId: d.externalId, name: d.name, sport: d.sport, sportName: d.sportName,
            llmSportCategory: d.llmSportCategory, source: d.source, sourceCount: nil, sources: nil,
            marketTier: nil, status: d.status, resolutionDate: d.resolutionDate,
            topOutcomes: leaders, previewOutcomeLimit: d.previewOutcomeLimit,
            outcomeCount: d.outcomeCount ?? d.outcomes.count,
            canonicalMarketKey: nil, groupId: d.groupId, groupType: nil,
            marketType: d.marketType, imageUrl: d.imageUrl,
            hookDescription: d.hookDescription, matchedOutcomes: nil, discoverCard: nil,
            confidenceTier: nil, confidenceScore: nil, resolved: nil, winner: winner?.name,
            winnerOpeningProbability: winner.flatMap(FuturesReadableOpening8313.of), storyKey: nil,
            priceObservedAt: nil, cardSumReason: nil,
            parentLadderId: d.parentLadder?.id
        )
    }
}
