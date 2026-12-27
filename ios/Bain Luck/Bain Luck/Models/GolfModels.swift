import Foundation

// MARK: - Live Golf State & #16777 Contract Helpers

/// Canonical live tournament lifecycle state matching Atlas's `#16777` backend contract.
nonisolated enum GolfLiveState: String, Decodable, Equatable, Sendable {
    case preTournament = "pre_tournament"
    case inPlay = "in_play"
    case delayed = "delayed"
    case settled = "settled"

    init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        let raw = try container.decode(String.self)
        let normalized = raw
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased()
            .replacingOccurrences(of: "-", with: "_")
            .replacingOccurrences(of: " ", with: "_")
        switch normalized {
        case "pre_tournament", "pretournament", "upcoming", "scheduled":
            self = .preTournament
        case "in_play", "in_progress", "live", "active":
            self = .inPlay
        case "delayed", "weather_delay", "rain_delay", "lightning_delay",
             "suspended", "postponed", "halted", "play_suspended":
            self = .delayed
        case "settled", "completed", "final", "finished", "closed":
            self = .settled
        default:
            throw DecodingError.dataCorruptedError(
                in: container,
                debugDescription: "Unknown GolfLiveState value: \(raw)"
            )
        }
    }
}

/// Cut-line payload matching `cut_line` in Atlas's `#16777` backend contract.
nonisolated struct GolfCutLineData: Decodable, Equatable, Sendable {
    let cutLineScore: Int?
    let cutLineDisplay: String?
    let cutLineStatus: String?
    let playersMakingCut: Int?
    let playersMissedCut: Int?

    init(
        cutLineScore: Int? = nil,
        cutLineDisplay: String? = nil,
        cutLineStatus: String? = nil,
        playersMakingCut: Int? = nil,
        playersMissedCut: Int? = nil
    ) {
        self.cutLineScore = cutLineScore
        self.cutLineDisplay = cutLineDisplay
        self.cutLineStatus = cutLineStatus
        self.playersMakingCut = playersMakingCut
        self.playersMissedCut = playersMissedCut
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        cutLineScore = decodeTolerantInt(container, forKey: .cutLineScore)
        cutLineDisplay = decodeTolerantString(container, forKey: .cutLineDisplay)
        cutLineStatus = decodeTolerantString(container, forKey: .cutLineStatus)
        playersMakingCut = decodeTolerantInt(container, forKey: .playersMakingCut)
        playersMissedCut = decodeTolerantInt(container, forKey: .playersMissedCut)
    }

    private enum CodingKeys: String, CodingKey {
        case cutLineScore, cutLineDisplay, cutLineStatus, playersMakingCut, playersMissedCut
    }

    var isProjected: Bool {
        cutLineStatus?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == "projected"
    }

    var isFinal: Bool {
        cutLineStatus?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == "final"
    }

    var resolvedDisplay: String? {
        if let trimmed = cutLineDisplay?.trimmingCharacters(in: .whitespacesAndNewlines),
           !trimmed.isEmpty, trimmed != "—" {
            if trimmed == "0" || trimmed == "+0" || trimmed == "-0" { return "E" }
            return trimmed
        }
        guard let score = cutLineScore else { return nil }
        return GolfLiveSurfacing16771.formatScoreToPar(score)
    }
}

/// Nested multi-finish probabilities (`0.0...1.0`) preserving explicit `nil` vs `0.0`.
nonisolated struct GolfFinishProbabilities: Decodable, Equatable, Sendable {
    let win: Double?
    let top5: Double?
    let top10: Double?
    let top20: Double?
    let makeCut: Double?

    init(
        win: Double? = nil,
        top5: Double? = nil,
        top10: Double? = nil,
        top20: Double? = nil,
        makeCut: Double? = nil
    ) {
        self.win = win
        self.top5 = top5
        self.top10 = top10
        self.top20 = top20
        self.makeCut = makeCut
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        win = decodeTolerantDouble(container, forKey: .win)
        top5 = decodeTolerantDouble(container, forKey: .top5)
        top10 = decodeTolerantDouble(container, forKey: .top10)
        top20 = decodeTolerantDouble(container, forKey: .top20)
        makeCut = decodeTolerantDouble(container, forKey: .makeCut)
    }

    private enum CodingKeys: String, CodingKey {
        case win, top5, top10, top20, makeCut
    }
}

/// Optional source provenance marks per finish column (`#16777`).
nonisolated struct GolfFinishSourceMarks: Decodable, Equatable, Sendable {
    let win: SourceMark?
    let top5: SourceMark?
    let top10: SourceMark?
    let top20: SourceMark?
    let makeCut: SourceMark?

    init(
        win: SourceMark? = nil,
        top5: SourceMark? = nil,
        top10: SourceMark? = nil,
        top20: SourceMark? = nil,
        makeCut: SourceMark? = nil
    ) {
        self.win = win
        self.top5 = top5
        self.top10 = top10
        self.top20 = top20
        self.makeCut = makeCut
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        win = try? container.decodeIfPresent(SourceMark.self, forKey: .win)
        top5 = try? container.decodeIfPresent(SourceMark.self, forKey: .top5)
        top10 = try? container.decodeIfPresent(SourceMark.self, forKey: .top10)
        top20 = try? container.decodeIfPresent(SourceMark.self, forKey: .top20)
        makeCut = try? container.decodeIfPresent(SourceMark.self, forKey: .makeCut)
    }

    private enum CodingKeys: String, CodingKey {
        case win, top5, top10, top20, makeCut
    }
}

/// Deterministic monogram fallback emitted when no verified golf headshot exists.
nonisolated struct GolfHeadshotMonogram: Decodable, Equatable, Sendable {
    let initials: String?
    let label: String?
    let kind: String?
    let bgHex: String?
    let accentHex: String?

    init(
        initials: String? = nil,
        label: String? = nil,
        kind: String? = nil,
        bgHex: String? = nil,
        accentHex: String? = nil
    ) {
        self.initials = initials
        self.label = label
        self.kind = kind
        self.bgHex = bgHex
        self.accentHex = accentHex
    }
}

/// One 1-hour probability mover row for the `"What just moved"` strip (`#16777`).
nonisolated struct GolfOneHourMoverData: Decodable, Equatable, Identifiable, Sendable {
    let name: String
    let probability: Double?
    let winProb: Double?
    /// `movement_1h` converts to `movement1H` under `.convertFromSnakeCase`.
    let movement1h: Double?
    /// `movement_1h_points` converts to `movement1HPoints` under `.convertFromSnakeCase`.
    let movement1hPoints: Double?
    let sourceMark: SourceMark?

    var id: String { name }

    init(
        name: String,
        probability: Double? = nil,
        winProb: Double? = nil,
        movement1h: Double? = nil,
        movement1hPoints: Double? = nil,
        sourceMark: SourceMark? = nil
    ) {
        self.name = name
        self.probability = probability
        self.winProb = winProb
        self.movement1h = movement1h
        self.movement1hPoints = movement1hPoints
        self.sourceMark = sourceMark
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        name = try container.decode(String.self, forKey: .name)
        probability = decodeTolerantDouble(container, forKey: .probability)
        winProb = decodeTolerantDouble(container, forKey: .winProb)
        movement1h = decodeTolerantDouble(container, forKey: .movement1h)
        movement1hPoints = decodeTolerantDouble(container, forKey: .movement1hPoints)
        sourceMark = try? container.decodeIfPresent(SourceMark.self, forKey: .sourceMark)
    }

    private enum CodingKeys: String, CodingKey {
        case name, probability, winProb
        case movement1h = "movement1H"
        case movement1hPoints = "movement1HPoints"
        case sourceMark
    }
}

/// Pure rules shared across Golf models, view models, leaderboard UI, and Sports surfacing (#16771).
enum GolfLiveSurfacing16771 {
    nonisolated static let delayStatusTokens: Set<String> = [
        "delayed",
        "weather_delay",
        "rain_delay",
        "lightning_delay",
        "suspended",
        "postponed",
        "halted",
        "play_suspended",
    ]

    private nonisolated static let disallowedHeadshotSegments: [String] = [
        "/headshots/nba/",
        "/headshots/nfl/",
        "/headshots/nhl/",
        "/headshots/mlb/",
        "/headshots/college-football/",
    ]

    nonisolated static func normalizeStatusToken(_ raw: String?) -> String? {
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(),
              !trimmed.isEmpty else {
            return nil
        }
        return trimmed
            .replacingOccurrences(of: "-", with: "_")
            .replacingOccurrences(of: " ", with: "_")
    }

    nonisolated static func isDelayStatus(_ raw: String?) -> Bool {
        guard let token = normalizeStatusToken(raw) else { return false }
        return delayStatusTokens.contains(token)
    }

    nonisolated static func isLiveOrDelayed(
        liveState: GolfLiveState?,
        scheduleStatus: String?,
        playStatus: String?,
        isSettled: Bool = false
    ) -> Bool {
        if isSettled { return false }
        if let liveState {
            return liveState == .inPlay || liveState == .delayed
        }
        let sched = normalizeStatusToken(scheduleStatus)
        if EventState.isFinished(sched) || SettledQuote.isSettled(sched) {
            return false
        }
        if sched == "in_progress" || sched == "live" {
            return true
        }
        return isDelayStatus(scheduleStatus) || isDelayStatus(playStatus)
    }

    nonisolated static func formatScoreToPar(_ score: Int?) -> String? {
        guard let score else { return nil }
        if score == 0 { return "E" }
        return score > 0 ? "+\(score)" : "−\(abs(score))"
    }

    nonisolated static func formatDisplayScore(_ display: String?, raw: Int?) -> String? {
        if let trimmed = display?.trimmingCharacters(in: .whitespacesAndNewlines),
           !trimmed.isEmpty, trimmed != "—" {
            if trimmed.uppercased() == "E" || trimmed == "0" || trimmed == "+0" || trimmed == "-0" {
                return "E"
            }
            if trimmed.hasPrefix("-") {
                return "−" + trimmed.dropFirst()
            }
            return trimmed
        }
        return formatScoreToPar(raw)
    }

    /// Accepts only verified HTTPS golf portraits; rejects stock photos and other-sport headshots.
    nonisolated static func verifiedHeadshotURL(from raw: String?, presentation: String?) -> URL? {
        if presentation?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == "monogram" {
            return nil
        }
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines),
              !trimmed.isEmpty else {
            return nil
        }
        let lower = trimmed.lowercased()
        guard lower.hasPrefix("https://"),
              !lower.contains("pexels.com"),
              !disallowedHeadshotSegments.contains(where: { lower.contains($0) }),
              let url = URL(string: trimmed),
              url.scheme?.lowercased() == "https",
              url.host != nil else {
            return nil
        }
        return url
    }

    nonisolated static func monogramInitials(for name: String, monogram: GolfHeadshotMonogram?) -> String {
        if let raw = monogram?.initials?.trimmingCharacters(in: .whitespacesAndNewlines),
           !raw.isEmpty {
            return String(raw.prefix(2)).uppercased()
        }
        let parts = name.trimmingCharacters(in: .whitespacesAndNewlines)
            .split(whereSeparator: \.isWhitespace)
            .map(String.init)
        if parts.isEmpty { return "?" }
        if parts.count == 1 {
            return String(parts[0].prefix(2)).uppercased()
        }
        let first = parts.first?.first.map(String.init) ?? ""
        let last = parts.last?.first.map(String.init) ?? ""
        return (first + last).uppercased()
    }

    /// Preserves explicit `nil` (`"—"`) vs explicit `0.0` (`"0%"`) vs active non-zero (`"<1%"` ... `">99%"`).
    nonisolated static func formatFinishProbability(_ prob: Double?) -> String {
        guard let prob, prob.isFinite else { return absentProbabilityMarker }
        let clamped = max(0.0, min(1.0, prob))
        if clamped == 0.0 { return "0%" }
        return formatProbability(clamped)
    }

    nonisolated static func formatOneHourSwing(delta: Double?, points: Double?) -> String? {
        let resolvedPoints: Double? = {
            if let points, points.isFinite { return points }
            if let delta, delta.isFinite { return delta * 100.0 }
            return nil
        }()
        guard let pts = resolvedPoints, abs(pts) >= 0.05 else { return nil }
        return String(format: "%@%.1fpp", pts > 0 ? "+" : "", pts)
    }
}

// MARK: - Golf Leaderboard Models

/// Live golf leaderboard response with event status and player probabilities.
nonisolated struct GolfLeaderboardResponse: Decodable, Sendable {
    let status: String // "live", "completed", or "no_event"
    let liveState: GolfLiveState?
    let eventName: String?
    let currentRound: Int?
    let cutLine: GolfCutLineData?
    let playStatus: String?
    let delayReason: String?
    let movers1h: [GolfOneHourMoverData]
    let lastUpdated: String?
    let tour: String?
    let playerCount: Int?
    let hasSnapshot: Bool?
    let players: [GolfLeaderboardPlayer]
    let message: String?

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        status = try container.decode(String.self, forKey: .status)
        liveState = try? container.decodeIfPresent(GolfLiveState.self, forKey: .liveState)
        eventName = try? container.decodeIfPresent(String.self, forKey: .eventName)
        currentRound = decodeTolerantInt(container, forKey: .currentRound)
        cutLine = try? container.decodeIfPresent(GolfCutLineData.self, forKey: .cutLine)
        playStatus = decodeTolerantString(container, forKey: .playStatus)
        delayReason = decodeTolerantString(container, forKey: .delayReason)
        movers1h = decodeTolerantArray(container, forKey: .movers1h)
        lastUpdated = try? container.decodeIfPresent(String.self, forKey: .lastUpdated)
        tour = try? container.decodeIfPresent(String.self, forKey: .tour)
        playerCount = decodeTolerantInt(container, forKey: .playerCount)
        hasSnapshot = try? container.decodeIfPresent(Bool.self, forKey: .hasSnapshot)
        players = decodeTolerantArray(container, forKey: .players)
        message = try? container.decodeIfPresent(String.self, forKey: .message)
    }

    private enum CodingKeys: String, CodingKey {
        case status, liveState, eventName, currentRound, cutLine, playStatus, delayReason
        case movers1h = "movers1H"
        case lastUpdated, tour, playerCount, hasSnapshot, players, message
    }
}

/// Player row on a live golf leaderboard.
nonisolated struct GolfLeaderboardPlayer: Decodable, Sendable, Identifiable {
    let position: String
    let name: String
    let score: String
    let totalScoreRaw: Int?
    let today: String
    let todayRaw: Int?
    let thru: String
    let hole: String
    /// Preserves explicit `nil` (missing) vs explicit `0.0` (zero chance) (#16771 / #16777).
    let winProb: Double?
    let winProbChange: Double?
    let positionChange: Int?
    let top5Prob: Double?
    let top10Prob: Double?
    let top20Prob: Double?
    let makeCutProb: Double?
    let currentRound: Int?
    let isCut: Bool?
    let finishProbabilities: GolfFinishProbabilities?
    let sourceMark: SourceMark?
    let finishSourceMarks: GolfFinishSourceMarks?
    let movement1h: Double?
    let movement1hPoints: Double?
    let headshotUrl: String?
    let headshotPresentation: String?
    let headshotMonogram: GolfHeadshotMonogram?
    let headshotCredit: String?

    var id: String { name }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        position = decodeTolerantString(container, forKey: .position) ?? "—"
        name = try container.decode(String.self, forKey: .name)
        score = decodeTolerantString(container, forKey: .score) ?? ""
        totalScoreRaw = decodeTolerantInt(container, forKey: .totalScoreRaw)
        today = decodeTolerantString(container, forKey: .today) ?? ""
        todayRaw = decodeTolerantInt(container, forKey: .todayRaw)
        thru = decodeTolerantString(container, forKey: .thru) ?? ""
        hole = decodeTolerantString(container, forKey: .hole) ?? ""
        winProb = decodeTolerantDouble(container, forKey: .winProb)
        winProbChange = decodeTolerantDouble(container, forKey: .winProbChange)
        positionChange = decodeTolerantInt(container, forKey: .positionChange)
        top5Prob = decodeTolerantDouble(container, forKey: .top5Prob)
        top10Prob = decodeTolerantDouble(container, forKey: .top10Prob)
        top20Prob = decodeTolerantDouble(container, forKey: .top20Prob)
        makeCutProb = decodeTolerantDouble(container, forKey: .makeCutProb)
        currentRound = decodeTolerantInt(container, forKey: .currentRound)
        isCut = try? container.decodeIfPresent(Bool.self, forKey: .isCut)
        finishProbabilities = try? container.decodeIfPresent(GolfFinishProbabilities.self, forKey: .finishProbabilities)
        sourceMark = try? container.decodeIfPresent(SourceMark.self, forKey: .sourceMark)
        finishSourceMarks = try? container.decodeIfPresent(GolfFinishSourceMarks.self, forKey: .finishSourceMarks)
        movement1h = decodeTolerantDouble(container, forKey: .movement1h)
        movement1hPoints = decodeTolerantDouble(container, forKey: .movement1hPoints)
        headshotUrl = decodeTolerantString(container, forKey: .headshotUrl)
        headshotPresentation = decodeTolerantString(container, forKey: .headshotPresentation)
        headshotMonogram = try? container.decodeIfPresent(GolfHeadshotMonogram.self, forKey: .headshotMonogram)
        headshotCredit = decodeTolerantString(container, forKey: .headshotCredit)
    }

    private enum CodingKeys: String, CodingKey {
        case position, name, score, totalScoreRaw, today, todayRaw, thru, hole
        case winProb, winProbChange, positionChange
        case top5Prob, top10Prob, top20Prob, makeCutProb
        case currentRound, isCut
        case finishProbabilities, sourceMark, finishSourceMarks
        case movement1h = "movement1H"
        case movement1hPoints = "movement1HPoints"
        case headshotUrl, headshotPresentation, headshotMonogram, headshotCredit
    }
}

// MARK: - Golf Landing Page Models

/// Golf landing response with tournaments, movers, current event, and schedule.
nonisolated struct GolfLandingResponse: Decodable, Sendable {
    let tournaments: [GolfTournamentData]
    let biggestMovers: [GolfMoverData]
    let currentEvent: GolfCurrentEventData?
    let totalTournaments: Int?
    let pgaSchedule: [GolfScheduleEntry]?

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        tournaments = (try? container.decodeIfPresent([GolfTournamentData].self, forKey: .tournaments)) ?? []
        biggestMovers = (try? container.decodeIfPresent([GolfMoverData].self, forKey: .biggestMovers)) ?? []
        currentEvent = try container.decodeIfPresent(GolfCurrentEventData.self, forKey: .currentEvent)
        totalTournaments = try container.decodeIfPresent(Int.self, forKey: .totalTournaments)
        pgaSchedule = try container.decodeIfPresent([GolfScheduleEntry].self, forKey: .pgaSchedule)
    }

    private enum CodingKeys: String, CodingKey {
        case tournaments, biggestMovers, currentEvent, totalTournaments, pgaSchedule
    }
}

/// Golf tournament market data with participating golfers.
nonisolated struct GolfTournamentData: Decodable, Sendable, Identifiable {
    let key: String?
    let name: String
    let slug: String?
    let isMajor: Bool?
    let isTourEvent: Bool?
    let isWomens: Bool?
    let tour: String?
    let tourLabel: String?
    let commenceTime: String?
    let resolutionDate: String?
    let startDate: String?
    let endDate: String?
    let venue: String?
    let location: String?
    let scheduleStatus: String?
    let pregameAsOf: String?
    let pregameCutoffBasis: String?
    let liveState: GolfLiveState?
    let currentRound: Int?
    let cutLine: GolfCutLineData?
    let leaderboardUpdatedAt: String?
    let playStatus: String?
    let delayReason: String?
    let golfers: [GolfGolferData]
    let overflowOutcomes: [GolfGolferData]

    var id: String { slug ?? name }

    var isLiveOrDelayedSurfacing: Bool {
        GolfLiveSurfacing16771.isLiveOrDelayed(
            liveState: liveState,
            scheduleStatus: scheduleStatus,
            playStatus: playStatus
        )
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        key = try container.decodeIfPresent(String.self, forKey: .key)
        name = try container.decode(String.self, forKey: .name)
        slug = try container.decodeIfPresent(String.self, forKey: .slug)
        isMajor = try container.decodeIfPresent(Bool.self, forKey: .isMajor)
        isTourEvent = try container.decodeIfPresent(Bool.self, forKey: .isTourEvent)
        isWomens = try container.decodeIfPresent(Bool.self, forKey: .isWomens)
        tour = try container.decodeIfPresent(String.self, forKey: .tour)
        tourLabel = try container.decodeIfPresent(String.self, forKey: .tourLabel)
        commenceTime = try container.decodeIfPresent(String.self, forKey: .commenceTime)
        resolutionDate = try container.decodeIfPresent(String.self, forKey: .resolutionDate)
        startDate = try container.decodeIfPresent(String.self, forKey: .startDate)
        endDate = try container.decodeIfPresent(String.self, forKey: .endDate)
        venue = try container.decodeIfPresent(String.self, forKey: .venue)
        location = try container.decodeIfPresent(String.self, forKey: .location)
        scheduleStatus = try container.decodeIfPresent(String.self, forKey: .scheduleStatus)
        pregameAsOf = try container.decodeIfPresent(String.self, forKey: .pregameAsOf)
        pregameCutoffBasis = try container.decodeIfPresent(String.self, forKey: .pregameCutoffBasis)
        liveState = try? container.decodeIfPresent(GolfLiveState.self, forKey: .liveState)
        currentRound = decodeTolerantInt(container, forKey: .currentRound)
        cutLine = try? container.decodeIfPresent(GolfCutLineData.self, forKey: .cutLine)
        leaderboardUpdatedAt = decodeTolerantString(container, forKey: .leaderboardUpdatedAt)
        playStatus = decodeTolerantString(container, forKey: .playStatus)
        delayReason = decodeTolerantString(container, forKey: .delayReason)
        golfers = decodeTolerantArray(container, forKey: .golfers)
        overflowOutcomes = decodeTolerantArray(container, forKey: .overflowOutcomes)
    }

    private enum CodingKeys: String, CodingKey {
        case key, name, slug, isMajor, isTourEvent, isWomens, tour, tourLabel
        case commenceTime, resolutionDate, startDate, endDate, venue, location, scheduleStatus
        case pregameAsOf, pregameCutoffBasis
        case liveState, currentRound, cutLine, leaderboardUpdatedAt, playStatus, delayReason
        case golfers, overflowOutcomes
    }
}

/// Golfer probability row inside a tournament market.
nonisolated struct GolfGolferData: Decodable, Sendable, Identifiable, Equatable {
    let name: String
    let probability: Double
    /// Preserves explicit `nil` (missing) vs explicit `0.0` (zero chance) (#16771 / #16777).
    var rawWinProbability: Double? = nil
    let renderedPercent: Int?
    let rank: Int?
    let movement24h: Double?
    var movementIsDated: Bool? = nil
    let openingProbability: Double?
    let pregameProbability: Double?
    var pregameSourceMark: SourceMark? = nil
    let americanOdds: Int?
    var isWinner: Bool? = nil
    var won: Bool? = nil
    var sourceMark: SourceMark? = nil
    // Optional `#16777` live leaderboard fields
    var position: String? = nil
    var totalScore: Int? = nil
    var totalScoreDisplay: String? = nil
    var todayScore: Int? = nil
    var todayScoreDisplay: String? = nil
    var thru: String? = nil
    var currentRound: Int? = nil
    var isCut: Bool? = nil
    var winProb: Double? = nil
    var top5Prob: Double? = nil
    var top10Prob: Double? = nil
    var top20Prob: Double? = nil
    var makeCutProb: Double? = nil
    var finishProbabilities: GolfFinishProbabilities? = nil
    var finishSourceMarks: GolfFinishSourceMarks? = nil
    var movement1h: Double? = nil
    var movement1hPoints: Double? = nil
    var headshotUrl: String? = nil
    var headshotPresentation: String? = nil
    var headshotMonogram: GolfHeadshotMonogram? = nil
    var headshotCredit: String? = nil

    var id: String { name }

    init(
        name: String,
        probability: Double,
        renderedPercent: Int? = nil,
        rank: Int? = nil,
        movement24h: Double? = nil,
        openingProbability: Double? = nil,
        pregameProbability: Double? = nil,
        pregameSourceMark: SourceMark? = nil,
        americanOdds: Int? = nil,
        isWinner: Bool? = nil,
        won: Bool? = nil,
        sourceMark: SourceMark? = nil,
        rawWinProbability: Double? = nil,
        position: String? = nil,
        totalScore: Int? = nil,
        totalScoreDisplay: String? = nil,
        todayScore: Int? = nil,
        todayScoreDisplay: String? = nil,
        thru: String? = nil,
        currentRound: Int? = nil,
        isCut: Bool? = nil,
        winProb: Double? = nil,
        top5Prob: Double? = nil,
        top10Prob: Double? = nil,
        top20Prob: Double? = nil,
        makeCutProb: Double? = nil,
        finishProbabilities: GolfFinishProbabilities? = nil,
        finishSourceMarks: GolfFinishSourceMarks? = nil,
        movement1h: Double? = nil,
        movement1hPoints: Double? = nil,
        headshotUrl: String? = nil,
        headshotPresentation: String? = nil,
        headshotMonogram: GolfHeadshotMonogram? = nil,
        headshotCredit: String? = nil
    ) {
        self.name = name
        self.probability = probability
        self.rawWinProbability = rawWinProbability ?? probability
        self.renderedPercent = renderedPercent
        self.rank = rank
        self.movement24h = movement24h
        self.openingProbability = openingProbability
        self.pregameProbability = pregameProbability
        self.pregameSourceMark = pregameSourceMark
        self.americanOdds = americanOdds
        self.isWinner = isWinner
        self.won = won
        self.sourceMark = sourceMark
        self.position = position
        self.totalScore = totalScore
        self.totalScoreDisplay = totalScoreDisplay
        self.todayScore = todayScore
        self.todayScoreDisplay = todayScoreDisplay
        self.thru = thru
        self.currentRound = currentRound
        self.isCut = isCut
        self.winProb = winProb
        self.top5Prob = top5Prob
        self.top10Prob = top10Prob
        self.top20Prob = top20Prob
        self.makeCutProb = makeCutProb
        self.finishProbabilities = finishProbabilities
        self.finishSourceMarks = finishSourceMarks
        self.movement1h = movement1h
        self.movement1hPoints = movement1hPoints
        self.headshotUrl = headshotUrl
        self.headshotPresentation = headshotPresentation
        self.headshotMonogram = headshotMonogram
        self.headshotCredit = headshotCredit
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        name = try container.decode(String.self, forKey: .name)
        let decodedProb = decodeTolerantDouble(container, forKey: .probability)
        let decodedFinishProbs = try? container.decodeIfPresent(GolfFinishProbabilities.self, forKey: .finishProbabilities)
        finishProbabilities = decodedFinishProbs
        if let decodedFinishProbs, container.contains(.finishProbabilities) {
            rawWinProbability = decodedFinishProbs.win
        } else {
            rawWinProbability = decodedProb
        }
        probability = decodedProb ?? decodedFinishProbs?.win ?? 0
        renderedPercent = try? container.decodeIfPresent(Int.self, forKey: .renderedPercent)
        rank = try? container.decodeIfPresent(Int.self, forKey: .rank)
        // Tolerant: a malformed or Decimal-string numeric value must not erase
        // this golfer or wipe the entire tournament field (#13535).
        movement24h = decodeTolerantDouble(container, forKey: .movement24h)
        movementIsDated = try? container.decodeIfPresent(Bool.self, forKey: .movementIsDated)
        openingProbability = decodeTolerantDouble(container, forKey: .openingProbability)
        pregameProbability = decodeTolerantDouble(container, forKey: .pregameProbability)
        pregameSourceMark = try? container.decodeIfPresent(SourceMark.self, forKey: .pregameSourceMark)
        americanOdds = try? container.decodeIfPresent(Int.self, forKey: .americanOdds)
        isWinner = try? container.decodeIfPresent(Bool.self, forKey: .isWinner)
        won = try? container.decodeIfPresent(Bool.self, forKey: .won)
        sourceMark = try? container.decodeIfPresent(SourceMark.self, forKey: .sourceMark)
        position = decodeTolerantString(container, forKey: .position)
        totalScore = decodeTolerantInt(container, forKey: .totalScore)
        totalScoreDisplay = decodeTolerantString(container, forKey: .totalScoreDisplay)
        todayScore = decodeTolerantInt(container, forKey: .todayScore)
        todayScoreDisplay = decodeTolerantString(container, forKey: .todayScoreDisplay)
        thru = decodeTolerantString(container, forKey: .thru)
        currentRound = decodeTolerantInt(container, forKey: .currentRound)
        isCut = try? container.decodeIfPresent(Bool.self, forKey: .isCut)
        winProb = decodeTolerantDouble(container, forKey: .winProb)
        top5Prob = decodeTolerantDouble(container, forKey: .top5Prob)
        top10Prob = decodeTolerantDouble(container, forKey: .top10Prob)
        top20Prob = decodeTolerantDouble(container, forKey: .top20Prob)
        makeCutProb = decodeTolerantDouble(container, forKey: .makeCutProb)
        finishSourceMarks = try? container.decodeIfPresent(GolfFinishSourceMarks.self, forKey: .finishSourceMarks)
        movement1h = decodeTolerantDouble(container, forKey: .movement1h)
        movement1hPoints = decodeTolerantDouble(container, forKey: .movement1hPoints)
        headshotUrl = decodeTolerantString(container, forKey: .headshotUrl)
        headshotPresentation = decodeTolerantString(container, forKey: .headshotPresentation)
        headshotMonogram = try? container.decodeIfPresent(GolfHeadshotMonogram.self, forKey: .headshotMonogram)
        headshotCredit = decodeTolerantString(container, forKey: .headshotCredit)
    }

    private enum CodingKeys: String, CodingKey {
        // `movement_24h` converts to the key `movement24H`, not `movement24h` —
        // the previous raw value here matched nothing. See `TolerantNumeric`.
        case name, probability, renderedPercent, rank, movement24h = "movement24H", movementIsDated
        case openingProbability, pregameProbability, pregameSourceMark, americanOdds
        case isWinner, won, sourceMark
        case position, totalScore, totalScoreDisplay, todayScore, todayScoreDisplay, thru, currentRound, isCut
        case winProb, top5Prob, top10Prob, top20Prob, makeCutProb
        case finishProbabilities, finishSourceMarks
        case movement1h = "movement1H"
        case movement1hPoints = "movement1HPoints"
        case headshotUrl, headshotPresentation, headshotMonogram, headshotCredit
    }
}

/// Summary of the currently active golf event.
nonisolated struct GolfCurrentEventData: Decodable, Sendable {
    let key: String?
    let name: String?
    let slug: String?
    let venue: String?
    let golferCount: Int?
    let leader: String?
    let leaderProbability: Double?
    let liveState: GolfLiveState?
    let currentRound: Int?
    let cutLine: GolfCutLineData?
    let playStatus: String?
    let delayReason: String?
    let topGolfers: [GolfGolferData]?

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        key = try container.decodeIfPresent(String.self, forKey: .key)
        name = try container.decodeIfPresent(String.self, forKey: .name)
        slug = try container.decodeIfPresent(String.self, forKey: .slug)
        venue = try container.decodeIfPresent(String.self, forKey: .venue)
        golferCount = try container.decodeIfPresent(Int.self, forKey: .golferCount)
        leader = try container.decodeIfPresent(String.self, forKey: .leader)
        leaderProbability = try container.decodeIfPresent(Double.self, forKey: .leaderProbability)
        liveState = try? container.decodeIfPresent(GolfLiveState.self, forKey: .liveState)
        currentRound = decodeTolerantInt(container, forKey: .currentRound)
        cutLine = try? container.decodeIfPresent(GolfCutLineData.self, forKey: .cutLine)
        playStatus = decodeTolerantString(container, forKey: .playStatus)
        delayReason = decodeTolerantString(container, forKey: .delayReason)
        topGolfers = try container.decodeIfPresent([GolfGolferData].self, forKey: .topGolfers)
    }

    private enum CodingKeys: String, CodingKey {
        case key, name, slug, venue, golferCount, leader, leaderProbability
        case liveState, currentRound, cutLine, playStatus, delayReason
        case topGolfers
    }
}

/// Golfer with notable movement on the golf landing page.
nonisolated struct GolfMoverData: Decodable, Sendable, Identifiable {
    let name: String
    let tournamentKey: String?
    let tournamentName: String?
    /// `movement_24h`. See `TolerantNumeric`. Decode-only today — `biggestMovers`
    /// is parsed but no view reads it, so repairing the key changes no pixel.
    @TolerantNumeric var movement24h: Double?
    let probability: Double?

    var id: String { name + (tournamentKey ?? "") }

    private enum CodingKeys: String, CodingKey {
        case name, tournamentKey, tournamentName
        case movement24h = "movement24H"
        case probability
    }
}

/// Scheduled golf event shown on the golf landing page.
nonisolated struct GolfScheduleEntry: Decodable, Sendable, Identifiable {
    let eventName: String?
    let course: String?
    let startDate: String?
    let endDate: String?
    let status: String?
    let tour: String?
    let location: String?
    let country: String?

    var id: String { (eventName ?? "") + (startDate ?? "") }
}

// MARK: - One golf tournament (#1471)

/// `GET /api/golf/tournaments/{slug}` — the destination a golf tournament card
/// leads to.
///
/// ⚠️ **THIS IS NOT `/api/tournaments/{slug}`, AND THE DIFFERENCE IS A BUG ALEX
/// HIT.** That one is the *registered hub* — tennis draws — and it answers
/// `404 {"detail":"No registered tournament 'biltmore-championship-asheville'"}`
/// for every golf slug there is. Routing a golf tournament there is what
/// produced "Couldn't load Biltmore Championship Asheville" on his phone, and
/// why the retry button could not help: the second call is the same 404.
/// Measured 2026-09-16 — `/api/tournaments/us-open` 200, `/api/tournaments/the-open`
/// and `/api/tournaments/biltmore-championship-asheville` both 404, while
/// `/api/golf/tournaments/biltmore-championship-asheville` served 132 golfers.
///
/// The field arrives at the TOP LEVEL, not inside `tournament` — so
/// `tournament.golfers` is empty here and the field is read from `golfers`.
/// Do not "tidy" that by reaching for `tournament.golfers`; it is the shape the
/// server sends.
nonisolated struct GolfTournamentMarketGroup: Decodable, Equatable, Sendable {
    let type: String
    let label: String
    let marketIds: [Int]
    let marketNames: [String]

    init(type: String, label: String, marketIds: [Int], marketNames: [String] = []) {
        self.type = type
        self.label = label
        self.marketIds = marketIds
        self.marketNames = marketNames
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        type = try container.decode(String.self, forKey: .type)
        label = (try? container.decodeIfPresent(String.self, forKey: .label)) ?? type
        marketIds = (try? container.decodeIfPresent([Int].self, forKey: .marketIds)) ?? []
        marketNames = (try? container.decodeIfPresent([String].self, forKey: .marketNames)) ?? []
    }

    private enum CodingKeys: String, CodingKey {
        case type, label, marketIds, marketNames
    }
}

nonisolated struct GolfRoundTopOutcome: Decodable, Equatable, Identifiable, Sendable {
    let name: String
    let probability: Double
    let openingProbability: Double?

    var id: String { name }

    init(name: String, probability: Double, openingProbability: Double? = nil) {
        self.name = name
        self.probability = probability
        self.openingProbability = openingProbability
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        name = try container.decode(String.self, forKey: .name)
        probability = decodeTolerantDouble(container, forKey: .probability) ?? 0
        openingProbability = decodeTolerantDouble(container, forKey: .openingProbability)
    }

    private enum CodingKeys: String, CodingKey {
        case name, probability, openingProbability
    }
}

nonisolated struct GolfRoundTopGroup: Decodable, Equatable, Identifiable, Sendable {
    let marketId: Int
    let marketName: String
    let round: Int?
    let topN: Int?
    let kind: String
    let label: String
    let source: String?
    let outcomes: [GolfRoundTopOutcome]
    let settled: Bool?
    let gradedWinner: String?

    var id: Int { marketId }
}

nonisolated struct GolfTournamentDetailResponse: Decodable, Sendable {
    let tournament: GolfTournamentData
    let golfers: [GolfGolferData]
    let overflowOutcomes: [GolfGolferData]
    let biggestMovers: [GolfMoverData]
    let movers1h: [GolfOneHourMoverData]
    let evolutionMarketId: Int?
    let markets: [GolfTournamentMarketGroup]
    let roundTopGroups: [GolfRoundTopGroup]

    init(
        tournament: GolfTournamentData,
        golfers: [GolfGolferData],
        overflowOutcomes: [GolfGolferData] = [],
        biggestMovers: [GolfMoverData] = [],
        movers1h: [GolfOneHourMoverData] = [],
        evolutionMarketId: Int? = nil,
        markets: [GolfTournamentMarketGroup] = [],
        roundTopGroups: [GolfRoundTopGroup] = []
    ) {
        self.tournament = tournament
        self.golfers = golfers
        self.overflowOutcomes = overflowOutcomes
        self.biggestMovers = biggestMovers
        self.movers1h = movers1h
        self.evolutionMarketId = evolutionMarketId
        self.markets = markets
        self.roundTopGroups = roundTopGroups
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        tournament = try container.decode(GolfTournamentData.self, forKey: .tournament)
        // Tolerant on everything but the tournament itself: a malformed mover,
        // string-encoded decimal, or unknown row must not blank a page whose
        // subject decoded cleanly (#1471, #13535).
        golfers = decodeTolerantArray(container, forKey: .golfers)
        overflowOutcomes = decodeTolerantArray(container, forKey: .overflowOutcomes)
        biggestMovers = decodeTolerantArray(container, forKey: .biggestMovers)
        movers1h = decodeTolerantArray(container, forKey: .movers1h)
        evolutionMarketId = try? container.decodeIfPresent(Int.self, forKey: .evolutionMarketId)
        markets = decodeTolerantArray(container, forKey: .markets)
        roundTopGroups = decodeTolerantArray(container, forKey: .roundTopGroups)
    }

    private enum CodingKeys: String, CodingKey {
        case tournament, golfers, overflowOutcomes, biggestMovers
        case movers1h = "movers1H"
        case evolutionMarketId, markets, roundTopGroups
    }
}

nonisolated private struct LenientGolfElement<T: Decodable>: Decodable {
    let value: T?
    init(from decoder: Decoder) throws {
        value = try? T(from: decoder)
    }
}

nonisolated private func decodeTolerantArray<T: Decodable, K: CodingKey>(
    _ container: KeyedDecodingContainer<K>,
    forKey key: K
) -> [T] {
    ((try? container.decodeIfPresent([LenientGolfElement<T>].self, forKey: key)) ?? nil)?
        .compactMap(\.value) ?? []
}

nonisolated private func decodeTolerantDouble<K: CodingKey>(
    _ container: KeyedDecodingContainer<K>,
    forKey key: K
) -> Double? {
    if let number = try? container.decodeIfPresent(Double.self, forKey: key), number.isFinite {
        return number
    }
    if let text = try? container.decodeIfPresent(String.self, forKey: key) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if let parsed = Double(trimmed), parsed.isFinite {
            return parsed
        }
    }
    return nil
}

nonisolated private func decodeTolerantInt<K: CodingKey>(
    _ container: KeyedDecodingContainer<K>,
    forKey key: K
) -> Int? {
    if let number = try? container.decodeIfPresent(Int.self, forKey: key) {
        return number
    }
    if let dbl = try? container.decodeIfPresent(Double.self, forKey: key),
       dbl.isFinite, dbl.rounded() == dbl,
       dbl >= Double(Int.min), dbl <= Double(Int.max) {
        return Int(dbl)
    }
    if let text = try? container.decodeIfPresent(String.self, forKey: key) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if let parsed = Int(trimmed) {
            return parsed
        }
    }
    return nil
}

nonisolated private func decodeTolerantString<K: CodingKey>(
    _ container: KeyedDecodingContainer<K>,
    forKey key: K
) -> String? {
    if let text = try? container.decodeIfPresent(String.self, forKey: key) {
        return text
    }
    if let number = try? container.decodeIfPresent(Int.self, forKey: key) {
        return String(number)
    }
    if let dbl = try? container.decodeIfPresent(Double.self, forKey: key), dbl.isFinite {
        if dbl.rounded() == dbl {
            return String(Int(dbl))
        }
        return String(dbl)
    }
    return nil
}
