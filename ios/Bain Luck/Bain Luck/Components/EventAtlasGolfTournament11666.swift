import Charts
import SwiftUI

/// #11666 (Items 14a–b, 91-C) — Native Golf Tournament Atlas presentation:
///   1. Tournament Win-Probability Journey card with `Auto` / `Full` (`0–100%`) scale toggle
///      and selectable contender chips.
///   2. Selected Golfer's Finish Expectations (`GolfFinishExpectationPresentation10868`)
///      with 4 slots (`Win / Top 5 / Top 10 / Top 20`) plus the optional 5th `"Make cut"`
///      slot when the tournament holds a Make-the-Cut market — each slot reading only its
///      own market's unclamped price, timestamp, and venue grade.
///   3. Contender Chooser with `Chances` / `Movement` / `All` modes and surname bands
///      (`A–F`, `G–L`, `M–R`, `S–Z`).
///   4. Round Leaders & Top Finishers card (`roundTopGroups`) and Closing-Round
///      strokes-against-par card (`ClosingRoundCard`).
enum EventAtlasGolfTournament11666 {
    static let palette: [Color] = [
        Color(red: 0.05, green: 0.45, blue: 0.42),
        Color(red: 0.14, green: 0.39, blue: 0.78),
        Color(red: 0.78, green: 0.38, blue: 0.08),
        Color(red: 0.56, green: 0.24, blue: 0.68),
        Color(red: 0.74, green: 0.19, blue: 0.32),
        Color(red: 0.22, green: 0.52, blue: 0.24),
    ]

    // MARK: - Chooser Mode & Surname Band

    nonisolated enum ChooserMode: String, CaseIterable, Equatable, Sendable {
        case chances = "Chances"
        case movement = "Movement"
        case all = "All"
    }

    nonisolated enum SurnameBand: String, CaseIterable, Equatable, Sendable {
        case all = "All"
        case aToF = "A–F"
        case gToL = "G–L"
        case mToR = "M–R"
        case sToZ = "S–Z"

        func contains(golferName: String) -> Bool {
            guard self != .all else { return true }
            let surname = EventAtlasGolfTournament11666.surnameSortKey(golferName)
            guard let first = surname.uppercased().first else { return false }
            switch self {
            case .all: return true
            case .aToF: return first >= "A" && first <= "F"
            case .gToL: return first >= "G" && first <= "L"
            case .mToR: return first >= "M" && first <= "R"
            case .sToZ: return first >= "S" && first <= "Z"
            }
        }
    }

    // MARK: - Held Atlas Data

    nonisolated struct TournamentAtlasData: Equatable, Sendable {
        var winnerMarket: FuturesMarketDetail? = nil
        var winnerTimeline: ProbabilityTimelineResponse? = nil
        var top5Market: FuturesMarketDetail? = nil
        var top10Market: FuturesMarketDetail? = nil
        var top20Market: FuturesMarketDetail? = nil
        var makeCutMarket: FuturesMarketDetail? = nil
        var closingRound: ClosingRoundCard? = nil
        var liveLeaderboard: LiveLeaderboardCard? = nil
        var hasMakeCutMarket: Bool = false
        var failedMarketSlots: Set<String> = []
        var winnerTimelineFailed: Bool = false
        var liveLeaderboardFailed: Bool = false

        static func == (lhs: Self, rhs: Self) -> Bool {
            lhs.winnerMarket?.id == rhs.winnerMarket?.id
                && lhs.winnerMarket?.updatedAt == rhs.winnerMarket?.updatedAt
                && lhs.winnerTimeline?.marketId == rhs.winnerTimeline?.marketId
                && lhs.winnerTimeline?.timeline.count == rhs.winnerTimeline?.timeline.count
                && lhs.top5Market?.id == rhs.top5Market?.id
                && lhs.top10Market?.id == rhs.top10Market?.id
                && lhs.top20Market?.id == rhs.top20Market?.id
                && lhs.makeCutMarket?.id == rhs.makeCutMarket?.id
                && lhs.closingRound == rhs.closingRound
                && lhs.liveLeaderboard == rhs.liveLeaderboard
                && lhs.hasMakeCutMarket == rhs.hasMakeCutMarket
                && lhs.failedMarketSlots == rhs.failedMarketSlots
                && lhs.winnerTimelineFailed == rhs.winnerTimelineFailed
                && lhs.liveLeaderboardFailed == rhs.liveLeaderboardFailed
        }
    }

    // MARK: - Live Leaderboard Overlay Model (Pass 4 Sheet 4)

    nonisolated struct LiveLeaderboardRow: Equatable, Identifiable, Sendable {
        var id: String { golferName }
        let golferName: String
        let position: String
        let parDisplay: String
        let totalScoreRaw: Int?
        var todayDisplay: String? = nil
        var thruDisplay: String? = nil
        var isCut: Bool? = nil
        var winProbability: Double? = nil
        var top5Probability: Double? = nil
        var top10Probability: Double? = nil
        var top20Probability: Double? = nil
        var makeCutProbability: Double? = nil
        var movement1h: Double? = nil
        var movement1hPoints: Double? = nil
        var headshotUrl: String? = nil
        var headshotPresentation: String? = nil
        var headshotMonogram: GolfHeadshotMonogram? = nil
        var isWinner: Bool? = nil
    }

    nonisolated struct LiveLeaderboardCard: Equatable, Sendable {
        let eventName: String
        let currentRound: Int?
        let rows: [LiveLeaderboardRow]
        var liveState: GolfLiveState? = nil
        var cutLine: GolfCutLineData? = nil
        var playStatus: String? = nil
        var delayReason: String? = nil
        var movers1h: [GolfOneHourMoverData] = []

        var hasEnrichedLiveData: Bool {
            if liveState != nil || cutLine != nil || delayReason != nil || !movers1h.isEmpty {
                return true
            }
            return rows.contains { row in
                row.todayDisplay != nil
                    || row.thruDisplay != nil
                    || row.isCut != nil
                    || row.top5Probability != nil
                    || row.top10Probability != nil
                    || row.top20Probability != nil
                    || row.makeCutProbability != nil
                    || row.movement1h != nil
                    || row.movement1hPoints != nil
                    || row.headshotUrl != nil
                    || row.headshotMonogram != nil
            }
        }

        func selectedRow(named golferName: String?) -> LiveLeaderboardRow? {
            guard let golferName else { return rows.first }
            let target = EventAtlasGolfTournament11666.normalizeGolferName(golferName)
            guard !target.isEmpty else { return nil }
            let matches = rows.filter { EventAtlasGolfTournament11666.normalizeGolferName($0.golferName) == target }
            return matches.count == 1 ? matches[0] : nil
        }

        static func formatParDisplay(score: String, totalScoreRaw: Int?) -> String {
            let trimmed = score.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty {
                if trimmed.uppercased() == "E" || trimmed == "0" || trimmed == "+0" || trimmed == "-0" {
                    return "E"
                }
                if trimmed.hasPrefix("-") {
                    return "−" + trimmed.dropFirst()
                }
                return trimmed
            }
            if let raw = totalScoreRaw {
                if raw == 0 { return "E" }
                return raw > 0 ? "+\(raw)" : "−\(abs(raw))"
            }
            return "—"
        }
    }

    // MARK: - Closing Round Card Model

    nonisolated struct ClosingRoundRow: Equatable, Identifiable, Sendable {
        let id: String
        let golferName: String
        let strokesToPar: Int
        let preTournamentWinChance: Double?
        let finishLabel: String?
        let verdict: OutcomeVerdict?
    }

    nonisolated struct ClosingRoundCard: Equatable, Sendable {
        let tournamentName: String
        let rows: [ClosingRoundRow]

        var minStrokes: Int { rows.map(\.strokesToPar).min() ?? -10 }
        var maxStrokes: Int { rows.map(\.strokesToPar).max() ?? 5 }

        func selectedRow(named golferName: String?) -> ClosingRoundRow? {
            guard let golferName else { return rows.first }
            let target = EventAtlasGolfTournament11666.normalizeGolferName(golferName)
            let matches = rows.filter { EventAtlasGolfTournament11666.normalizeGolferName($0.golferName) == target }
            return matches.count == 1 ? matches[0] : nil
        }

        static func formatStrokes(_ strokes: Int) -> String {
            if strokes == 0 { return "E" }
            return strokes > 0 ? "+\(strokes)" : "\(strokes)"
        }
    }

    // MARK: - Details Sheet Item

    nonisolated struct FinishDetailsSheetItem: Identifiable, Equatable, Sendable {
        let id: String
        let finishTitle: String
        let golferName: String
        let marketName: String
        let phase: GolfFinishPhase10868
        let beforePercent: String?
        let recordedPercent: String?
        var beforeMissingText: String = "Not recorded"
        var recordedMissingText: String = "No recent probability"
        var deltaText: String? = nil
        let resultText: String?
        let observedTimestampPT: String?
        let sourceAttribution: String?
    }

    // MARK: - Pure Builders & Helpers

    nonisolated static func normalizeGolferName(_ raw: String) -> String {
        let folded = raw.folding(options: [.diacriticInsensitive, .caseInsensitive], locale: Locale(identifier: "en_US_POSIX"))
        let scalars = folded.unicodeScalars.filter { CharacterSet.alphanumerics.contains($0) || $0 == " " }
        return String(String.UnicodeScalarView(scalars))
            .split(whereSeparator: \.isWhitespace)
            .joined(separator: " ")
    }

    private nonisolated static let tournamentStopwords: Set<String> = [
        "the", "presented", "by", "at", "in", "of", "for", "and", "golf",
        "tournament", "pga", "tour", "dp", "world", "lpga", "liv",
        "2024", "2025", "2026", "2027",
    ]

    private nonisolated static let genericTournamentWords: Set<String> = [
        "open", "championship", "classic", "invitational", "cup", "challenge", "masters",
    ]

    private nonisolated static func tournamentTokens(_ raw: String?) -> [String] {
        guard let raw else { return [] }
        return normalizeGolferName(raw.replacingOccurrences(of: "-", with: " ").replacingOccurrences(of: "_", with: " "))
            .lowercased()
            .split(whereSeparator: \.isWhitespace)
            .map(String.init)
            .filter { !tournamentStopwords.contains($0) }
    }

    /// Ensures `/api/golf/leaderboard` only attaches to the matching tournament page.
    nonisolated static func matchesTournamentIdentity(
        tournamentName: String,
        slug: String?,
        leaderboardEventName: String?
    ) -> Bool {
        let lbTokens = tournamentTokens(leaderboardEventName)
        guard !lbTokens.isEmpty else { return false }

        let candidates = [tournamentTokens(tournamentName), tournamentTokens(slug)].filter { !$0.isEmpty }
        guard !candidates.isEmpty else { return false }

        let lbJoined = lbTokens.joined(separator: " ")
        for candTokens in candidates {
            let candJoined = candTokens.joined(separator: " ")
            if candJoined == lbJoined {
                return true
            }
            let shorter = candTokens.count <= lbTokens.count ? candTokens : lbTokens
            let longerSet = Set(candTokens.count <= lbTokens.count ? lbTokens : candTokens)
            let specificShorter = shorter.filter { !genericTournamentWords.contains($0) }
            if !specificShorter.isEmpty, shorter.allSatisfy({ longerSet.contains($0) }) {
                return true
            }
        }
        return false
    }

    nonisolated static func buildLiveLeaderboardCard(
        for tournament: GolfTournamentData,
        from response: GolfLeaderboardResponse,
        moversFallback: [GolfOneHourMoverData] = []
    ) -> LiveLeaderboardCard? {
        let rawStatus = response.status.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let isActiveStatus = rawStatus == "live"
            || response.liveState == .inPlay
            || response.liveState == .delayed
        guard isActiveStatus,
              response.liveState != .settled,
              tournament.liveState != .settled,
              !response.players.isEmpty,
              matchesTournamentIdentity(
                  tournamentName: tournament.name,
                  slug: tournament.slug,
                  leaderboardEventName: response.eventName
              )
        else {
            return nil
        }

        let resolvedRound = response.currentRound
            ?? tournament.currentRound
            ?? response.players.compactMap(\.currentRound).max()
        let rows: [LiveLeaderboardRow] = response.players.compactMap { player in
            let name = player.name.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !name.isEmpty else { return nil }
            let pos = player.position.trimmingCharacters(in: .whitespacesAndNewlines)
            let todayFormatted = GolfLiveSurfacing16771.formatDisplayScore(player.today, raw: player.todayRaw)
            let thruTrimmed = player.thru.trimmingCharacters(in: .whitespacesAndNewlines)
            let winProb01: Double? = {
                if let nested = player.finishProbabilities {
                    return validChance(nested.win)
                }
                if let pct = player.winProb, pct.isFinite {
                    return validChance(pct / 100.0)
                }
                return nil
            }()
            return LiveLeaderboardRow(
                golferName: name,
                position: pos.isEmpty ? "—" : pos,
                parDisplay: LiveLeaderboardCard.formatParDisplay(
                    score: player.score,
                    totalScoreRaw: player.totalScoreRaw
                ),
                totalScoreRaw: player.totalScoreRaw,
                todayDisplay: todayFormatted,
                thruDisplay: thruTrimmed.isEmpty ? nil : thruTrimmed,
                isCut: player.isCut,
                winProbability: winProb01,
                top5Probability: validChance(player.finishProbabilities?.top5 ?? player.top5Prob.map { $0 / 100.0 }),
                top10Probability: validChance(player.finishProbabilities?.top10 ?? player.top10Prob.map { $0 / 100.0 }),
                top20Probability: validChance(player.finishProbabilities?.top20 ?? player.top20Prob.map { $0 / 100.0 }),
                makeCutProbability: validChance(player.finishProbabilities?.makeCut ?? player.makeCutProb.map { $0 / 100.0 }),
                movement1h: player.movement1h,
                movement1hPoints: player.movement1hPoints,
                headshotUrl: player.headshotUrl,
                headshotPresentation: player.headshotPresentation,
                headshotMonogram: player.headshotMonogram
            )
        }
        guard !rows.isEmpty else { return nil }
        let resolvedState: GolfLiveState? = {
            if let s = response.liveState { return s }
            if let s = tournament.liveState { return s }
            if GolfLiveSurfacing16771.isDelayStatus(response.playStatus)
                || GolfLiveSurfacing16771.isDelayStatus(tournament.playStatus) {
                return .delayed
            }
            return nil
        }()
        return LiveLeaderboardCard(
            eventName: response.eventName ?? tournament.name,
            currentRound: resolvedRound,
            rows: rows,
            liveState: resolvedState,
            cutLine: response.cutLine ?? tournament.cutLine,
            playStatus: response.playStatus ?? tournament.playStatus,
            delayReason: response.delayReason ?? tournament.delayReason,
            movers1h: response.movers1h.isEmpty ? moversFallback : response.movers1h
        )
    }

    /// Builds a unified `#16771` leaderboard card straight from `GolfTournamentPresentation`
    /// when the tournament detail response carries `#16777` live scoring / multi-finish metadata.
    nonisolated static func buildLiveLeaderboardCard(
        from presentation: GolfTournamentPresentation
    ) -> LiveLeaderboardCard? {
        let hasAnyEnrichment = presentation.liveState != nil
            || presentation.cutLine != nil
            || presentation.delayReason != nil
            || !presentation.movers1h.isEmpty
            || presentation.field.contains(where: { $0.hasEnrichedLiveMetadata })
        guard hasAnyEnrichment, !presentation.field.isEmpty else { return nil }

        let rows: [LiveLeaderboardRow] = presentation.field.map { row in
            let winProb01: Double? = {
                if let raw = row.rawWinProbability { return validChance(raw) }
                if presentation.liveState == .delayed { return nil }
                return validChance(row.probability)
            }()
            let resolvedPosition: String = {
                if let reported = (row.positionDisplay?.trimmingCharacters(in: .whitespacesAndNewlines)),
                   !reported.isEmpty {
                    return reported
                }
                return presentation.liveState == .preTournament ? "\(row.position)" : "—"
            }()
            return LiveLeaderboardRow(
                golferName: row.name,
                position: resolvedPosition,
                parDisplay: GolfLiveSurfacing16771.formatDisplayScore(row.totalScoreDisplay, raw: row.totalScore) ?? "—",
                totalScoreRaw: row.totalScore,
                todayDisplay: GolfLiveSurfacing16771.formatDisplayScore(row.todayScoreDisplay, raw: row.todayScore),
                thruDisplay: (row.thru?.trimmingCharacters(in: .whitespacesAndNewlines)).flatMap { $0.isEmpty ? nil : $0 },
                isCut: row.isCut,
                winProbability: winProb01,
                top5Probability: validChance(row.top5Probability),
                top10Probability: validChance(row.top10Probability),
                top20Probability: validChance(row.top20Probability),
                makeCutProbability: validChance(row.makeCutProbability),
                movement1h: row.movement1h,
                movement1hPoints: row.movement1hPoints,
                headshotUrl: row.headshotUrl,
                headshotPresentation: row.headshotPresentation,
                headshotMonogram: row.headshotMonogram,
                isWinner: GolfTournamentPresentation.resolvedWinnerFlag(for: row)
            )
        }
        return LiveLeaderboardCard(
            eventName: presentation.name,
            currentRound: presentation.currentRound,
            rows: rows,
            liveState: presentation.liveState,
            cutLine: presentation.cutLine,
            playStatus: presentation.playStatus,
            delayReason: presentation.delayReason,
            movers1h: presentation.movers1h
        )
    }

    /// Merges `/api/golf/leaderboard` data with `/api/golf/tournaments/{slug}` `#16777` enrichment
    /// so every column (scoring, multi-finish, cut line, headshots, 1h swing) is populated without
    /// duplicating rows or letting stale live metadata overwrite a settled tournament.
    nonisolated static func buildUnifiedLiveLeaderboardCard(
        from presentation: GolfTournamentPresentation,
        atlasData: TournamentAtlasData,
        resolvedState: GolfLiveState
    ) -> LiveLeaderboardCard? {
        guard let base = buildLiveLeaderboardCard(from: presentation) ?? atlasData.liveLeaderboard else {
            return nil
        }
        guard base.hasEnrichedLiveData || atlasData.liveLeaderboard?.hasEnrichedLiveData == true else {
            return nil
        }
        let lb = atlasData.liveLeaderboard
        let fieldByName = Dictionary(
            presentation.field.map { (normalizeGolferName($0.name), $0) },
            uniquingKeysWith: { first, _ in first }
        )
        let isSettled = resolvedState == .settled
        let sourceRows: [LiveLeaderboardRow] = {
            if isSettled, let fromDetail = buildLiveLeaderboardCard(from: presentation) {
                return fromDetail.rows
            }
            if let lb, !lb.rows.isEmpty {
                return lb.rows
            }
            return base.rows
        }()
        let mergedRows: [LiveLeaderboardRow] = sourceRows.map { row in
            let fieldRow = fieldByName[normalizeGolferName(row.golferName)]
            let mergedWin: Double? = {
                if row.winProbability != nil { return row.winProbability }
                if let fieldRow { return fieldRow.rawWinProbability }
                return nil
            }()
            return LiveLeaderboardRow(
                golferName: row.golferName,
                position: row.position != "—" ? row.position : (fieldRow?.positionDisplay ?? row.position),
                parDisplay: row.parDisplay != "—" ? row.parDisplay : (GolfLiveSurfacing16771.formatDisplayScore(fieldRow?.totalScoreDisplay, raw: fieldRow?.totalScore) ?? "—"),
                totalScoreRaw: row.totalScoreRaw ?? fieldRow?.totalScore,
                todayDisplay: isSettled ? nil : (row.todayDisplay ?? GolfLiveSurfacing16771.formatDisplayScore(fieldRow?.todayScoreDisplay, raw: fieldRow?.todayScore)),
                thruDisplay: isSettled ? nil : (row.thruDisplay ?? fieldRow?.thru),
                isCut: row.isCut ?? fieldRow?.isCut,
                winProbability: mergedWin,
                top5Probability: row.top5Probability ?? fieldRow?.top5Probability,
                top10Probability: row.top10Probability ?? fieldRow?.top10Probability,
                top20Probability: row.top20Probability ?? fieldRow?.top20Probability,
                makeCutProbability: row.makeCutProbability ?? fieldRow?.makeCutProbability,
                movement1h: isSettled ? nil : (row.movement1h ?? fieldRow?.movement1h),
                movement1hPoints: isSettled ? nil : (row.movement1hPoints ?? fieldRow?.movement1hPoints),
                headshotUrl: row.headshotUrl ?? fieldRow?.headshotUrl,
                headshotPresentation: row.headshotPresentation ?? fieldRow?.headshotPresentation,
                headshotMonogram: row.headshotMonogram ?? fieldRow?.headshotMonogram,
                isWinner: row.isWinner ?? fieldRow.flatMap { GolfTournamentPresentation.resolvedWinnerFlag(for: $0) }
            )
        }
        let resolvedCutLine = isSettled ? (presentation.cutLine ?? lb?.cutLine) : (lb?.cutLine ?? presentation.cutLine)
        let sortedRows: [LiveLeaderboardRow] = {
            if isSettled {
                return mergedRows.sorted { lhs, rhs in
                    let lKey = (
                        lhs.isWinner == true ? 0 : 1,
                        Self.isConfirmedExit(row: lhs, cutLine: resolvedCutLine) ? 1 : 0,
                        Self.parsedNumericPosition(lhs.position) ?? Int.max,
                        lhs.totalScoreRaw ?? Int.max
                    )
                    let rKey = (
                        rhs.isWinner == true ? 0 : 1,
                        Self.isConfirmedExit(row: rhs, cutLine: resolvedCutLine) ? 1 : 0,
                        Self.parsedNumericPosition(rhs.position) ?? Int.max,
                        rhs.totalScoreRaw ?? Int.max
                    )
                    return lKey < rKey
                }
            }
            if resolvedState == .preTournament {
                return mergedRows.sorted { ($0.winProbability ?? -1) > ($1.winProbability ?? -1) }
            }
            return mergedRows.sorted { lhs, rhs in
                let lKey = (
                    Self.isConfirmedExit(row: lhs, cutLine: resolvedCutLine) ? 1 : 0,
                    Self.parsedNumericPosition(lhs.position) ?? Int.max,
                    lhs.totalScoreRaw ?? Int.max,
                    -(lhs.winProbability ?? -1.0)
                )
                let rKey = (
                    Self.isConfirmedExit(row: rhs, cutLine: resolvedCutLine) ? 1 : 0,
                    Self.parsedNumericPosition(rhs.position) ?? Int.max,
                    rhs.totalScoreRaw ?? Int.max,
                    -(rhs.winProbability ?? -1.0)
                )
                return lKey < rKey
            }
        }()
        return LiveLeaderboardCard(
            eventName: presentation.name,
            currentRound: presentation.currentRound ?? lb?.currentRound,
            rows: sortedRows,
            liveState: resolvedState,
            cutLine: resolvedCutLine,
            playStatus: isSettled ? nil : (presentation.playStatus ?? lb?.playStatus),
            delayReason: isSettled ? nil : (presentation.delayReason ?? lb?.delayReason),
            movers1h: isSettled ? [] : (presentation.movers1h.isEmpty ? (lb?.movers1h ?? []) : presentation.movers1h)
        )
    }

    /// Parses an official numeric leaderboard place (`"1"`, `"T3"`, `"t12"`), or `nil`
    /// for non-numeric statuses (`"CUT"`, `"MC"`, `"WD"`, `"DQ"`, `"—"`).
    nonisolated static func parsedNumericPosition(_ raw: String) -> Int? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines).uppercased()
        guard !trimmed.isEmpty else { return nil }
        let digits = trimmed.hasPrefix("T") ? String(trimmed.dropFirst()) : trimmed
        guard let value = Int(digits), value > 0 else { return nil }
        return value
    }

    /// Returns true for confirmed tournament exits (`CUT`, `MC`, `WD`, `DQ`, or `isCut == true`
    /// outside a projected cut line). Projected cuts with active numeric places stay active.
    nonisolated static func isConfirmedExit(
        row: LiveLeaderboardRow,
        cutLine: GolfCutLineData?
    ) -> Bool {
        let normalizedPos = row.position
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .uppercased()
        if normalizedPos == "CUT" || normalizedPos == "MC" || normalizedPos == "WD" || normalizedPos == "DQ" {
            return true
        }
        guard row.isCut == true else { return false }
        return cutLine?.isProjected != true
    }

    nonisolated static func wholePercentProbabilityText(_ p: Double) -> String {
        let clamped = max(0.0, min(1.0, p))
        return formatProbability(clamped)
    }

    nonisolated static func liveStreamingProbabilityText(_ p: Double) -> String {
        let clamped = max(0.0, min(1.0, p))
        let pct = clamped * 100.0
        if pct > 0 && pct < 0.05 {
            return "<0.1%"
        }
        return String(format: "%.1f%%", pct)
    }

    nonisolated static func surnameSortKey(_ name: String) -> String {
        let parts = name.trimmingCharacters(in: .whitespacesAndNewlines)
            .split(whereSeparator: \.isWhitespace)
            .map(String.init)
        guard let last = parts.last else { return name }
        let suffixes: Set<String> = ["jr", "jr.", "sr", "sr.", "ii", "iii", "iv"]
        if parts.count >= 2, suffixes.contains(last.lowercased()) {
            return parts[parts.count - 2] + " " + parts.dropLast(2).joined(separator: " ")
        }
        return last + " " + parts.dropLast().joined(separator: " ")
    }

    private nonisolated static func normalizeStatus(_ raw: String?) -> String? {
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(),
              !trimmed.isEmpty
        else {
            return nil
        }
        return trimmed.replacingOccurrences(of: "-", with: "_")
    }

    nonisolated static func resolvePhase(
        scheduleStatus: String?,
        commenceTime: String?,
        winnerMarket: FuturesMarketDetail?,
        field: [GolfTournamentFieldRow],
        now: Date = Date(),
        liveState: GolfLiveState? = nil
    ) -> GolfFinishPhase10868 {
        let status = normalizeStatus(scheduleStatus)
        let marketStatus = normalizeStatus(winnerMarket?.status)
        if liveState == .settled
            || EventState.isFinished(status)
            || SettledQuote.isSettled(status)
            || EventState.isFinished(marketStatus)
            || SettledQuote.isSettled(marketStatus)
            || field.contains(where: { GolfTournamentPresentation.resolvedWinnerFlag(for: $0) == true })
            || (winnerMarket?.outcomes.contains(where: { $0.isWinner == true }) == true)
        {
            return .final
        }
        if liveState == .delayed || liveState == .inPlay {
            return .recorded
        }
        if liveState == .preTournament {
            return .before
        }
        if let status, !status.isEmpty, !SettledQuote.isPregame(status) || status == "active" {
            return .recorded
        }
        if let iso = commenceTime ?? winnerMarket?.commenceTime,
           let start = iso.asDate
        {
            return now >= start ? .recorded : .before
        }
        return .before
    }

    nonisolated static func isMarketResolved(_ market: FuturesMarketDetail?) -> Bool {
        guard let market else { return false }
        let st = normalizeStatus(market.status)
        if EventState.isFinished(st) || SettledQuote.isSettled(st) { return true }
        return market.outcomes.contains(where: { $0.isWinner == true })
    }

    /// Finds an unambiguous 1-to-1 outcome match for `golferName` inside `market`.
    /// Never guesses when 0 or >1 outcomes match the normalized name.
    nonisolated static func findOutcome(
        for golferName: String,
        in market: FuturesMarketDetail?
    ) -> FuturesOutcome? {
        guard let market else { return nil }
        let target = normalizeGolferName(golferName)
        guard !target.isEmpty else { return nil }
        let matches = market.outcomes.filter { normalizeGolferName($0.name) == target }
        return matches.count == 1 ? matches[0] : nil
    }

    private nonisolated static func validChance(_ value: Double?) -> Double? {
        guard let value, value.isFinite, value >= 0, value <= 1 else { return nil }
        return value
    }

    /// Resolves the tournament's first tee time from full ISO-8601 (`"2026-11-13T13:00:00Z"`)
    /// or date-only (`"2026-11-13"`) strings.
    nonisolated static func resolveFirstTeeTime(
        commenceTime: String?,
        fallbackMarketCommenceTime: String? = nil
    ) -> Date? {
        for candidate in [commenceTime, fallbackMarketCommenceTime] {
            guard let raw = candidate?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else { continue }
            if let dt = raw.asDate { return dt }
            if raw.count == 10, let dt = "\(raw)T00:00:00Z".asDate { return dt }
        }
        return nil
    }

    /// Interim pregame rule (#12740): `/api/futures/{id}` does not carry a per-outcome timestamp
    /// for `opening_probability`, only `created_at` when the market was first seen. Show a starting
    /// number under `"Pregame"` ONLY when the market was first seen strictly before the tournament's
    /// first tee time; leave `"Pregame"` empty for markets first seen at/after play began or when unknown.
    nonisolated static func isPreTeeTimeMarket(
        market: FuturesMarketDetail?,
        tournamentCommenceTime: String?
    ) -> Bool {
        guard let createdIso = market?.createdAt,
              let createdAt = createdIso.asDate,
              let firstTee = resolveFirstTeeTime(
                  commenceTime: tournamentCommenceTime,
                  fallbackMarketCommenceTime: market?.commenceTime
              )
        else {
            return false
        }
        return createdAt < firstTee
    }

    nonisolated static func formatSourceDisplay(_ raw: String?) -> String {
        guard let raw = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else {
            return "Market source"
        }
        switch raw.lowercased() {
        case "datagolf", "datagolf_model": return "DataGolf model"
        case "kalshi", "polymarket", "odds_api", "sportsbook": return "Market"
        default: return raw.capitalized
        }
    }

    private nonisolated static func buildSlot(
        selection: String,
        name: String,
        color: Color,
        golferName: String,
        phase: GolfFinishPhase10868,
        market: FuturesMarketDetail?,
        tournamentCommenceTime: String? = nil,
        fallbackWinRow: GolfTournamentFieldRow? = nil,
        hasConfirmedTournamentWinner: Bool = false,
        isTournamentSettled: Bool = false,
        loadFailed: Bool = false,
        now: Date
    ) -> GolfFinishSlot10868 {
        if loadFailed {
            return GolfFinishSlot10868(
                selection: selection,
                name: name,
                color: color,
                before: nil,
                recorded: nil,
                beforeMissing: "Couldn’t load market",
                recordedMissing: "Couldn’t load market",
                actual: GolfFinishResult10868(
                    text: phase == .final ? "Couldn’t load market" : "Pending",
                    mark: .unknown
                ),
                deltaText: nil
            )
        }

        let outcome = findOutcome(for: golferName, in: market)
        let observedIso = outcome?.observedAt ?? outcome?.lastUpdated ?? market?.updatedAt
        let recent = market == nil ? true : NFLMilestoneCard9483.isRecent(observedIso, now: now)
        let sourceText = formatSourceDisplay(market?.source)
        let timeText = observedIso?.asDate.map { EventAtlasChartMarks11666.formatMinuteTimestampPT($0) }

        let detailSuffix: String = {
            if let timeText {
                return "recorded \(timeText) · \(sourceText)"
            }
            return sourceText
        }()

        let beforeObs: GolfFinishObservation10868?
        let recordedObs: GolfFinishObservation10868?
        let beforeMissing: String
        let recordedMissing: String

        switch phase {
        case .before:
            // Before tee-off, never read openingProbability as the current quote.
            let winProb = fallbackWinRow?.rawWinProbability
            let rawProb = validChance(fallbackWinRow != nil ? winProb : outcome?.probability)
            if let rawProb, recent {
                let text = formatProbability(rawProb)
                beforeObs = GolfFinishObservation10868(
                    probability: rawProb,
                    text: text,
                    accessibilityDetail: detailSuffix
                )
                beforeMissing = "Not recorded"
            } else {
                beforeObs = nil
                beforeMissing = (rawProb != nil && !recent) ? "No recent probability" : "Not recorded"
            }
            recordedObs = nil
            recordedMissing = "Not recorded"

        case .recorded:
            if let pregameProb = validChance(fallbackWinRow?.pregameProbability ?? outcome?.pregameProbability) {
                beforeObs = GolfFinishObservation10868(
                    probability: pregameProb,
                    text: formatProbability(pregameProb),
                    accessibilityDetail: "Pregame · \(sourceText)"
                )
                beforeMissing = "Not recorded"
            } else {
                beforeObs = nil
                beforeMissing = "Not recorded"
            }
            let winProb = fallbackWinRow?.rawWinProbability
            let liveProb = validChance(fallbackWinRow != nil ? winProb : outcome?.probability)
            if let liveProb, recent {
                recordedObs = GolfFinishObservation10868(
                    probability: liveProb,
                    text: formatProbability(liveProb),
                    accessibilityDetail: detailSuffix
                )
                recordedMissing = "Not recorded"
            } else {
                recordedObs = nil
                recordedMissing = (liveProb != nil && !recent) ? "No recent probability" : "Not recorded"
            }

        case .final:
            if let pregameProb = validChance(fallbackWinRow?.pregameProbability ?? outcome?.pregameProbability) {
                beforeObs = GolfFinishObservation10868(
                    probability: pregameProb,
                    text: formatProbability(pregameProb),
                    accessibilityDetail: "Pregame · \(sourceText)"
                )
            } else {
                beforeObs = nil
            }
            beforeMissing = "Not recorded"
            recordedObs = nil
            recordedMissing = "Not recorded"
        }

        let deltaText: String? = {
            guard phase == .recorded,
                  let openProb = beforeObs?.probability,
                  let liveProb = recordedObs?.probability
            else { return nil }
            if let pts = formatMovementPoints(liveProb - openProb) {
                return "\(pts) since pregame"
            }
            return "0.0 points since pregame"
        }()

        let actual: GolfFinishResult10868 = {
            guard phase == .final else {
                return GolfFinishResult10868(text: "Pending", mark: .unknown)
            }
            let resolved = isMarketResolved(market) || isTournamentSettled
            if let outcome,
               let verdict = OutcomeVerdict.verdict(
                   isWinner: outcome.isWinner,
                   resolutionSource: outcome.resolutionSource,
                   marketResolved: resolved
               ) {
                switch verdict {
                case .won:
                    return GolfFinishResult10868(text: positiveResultWord(for: selection), mark: .success)
                case .lost:
                    return GolfFinishResult10868(text: negativeResultWord(for: selection), mark: .failure)
                }
            }
            if selection == "win" {
                if let fieldFlag = fallbackWinRow.flatMap({ GolfTournamentPresentation.resolvedWinnerFlag(for: $0) }) {
                    return fieldFlag
                        ? GolfFinishResult10868(text: positiveResultWord(for: selection), mark: .success)
                        : GolfFinishResult10868(text: negativeResultWord(for: selection), mark: .failure)
                }
                if hasConfirmedTournamentWinner {
                    return GolfFinishResult10868(text: negativeResultWord(for: selection), mark: .failure)
                }
            }
            return GolfFinishResult10868(text: "Result not confirmed", mark: .unknown)
        }()

        return GolfFinishSlot10868(
            selection: selection,
            name: name,
            color: color,
            before: beforeObs,
            recorded: recordedObs,
            beforeMissing: beforeMissing,
            recordedMissing: recordedMissing,
            actual: actual,
            deltaText: deltaText
        )
    }

    private nonisolated static func positiveResultWord(for selection: String) -> String {
        switch selection {
        case "win": return "Won"
        case "top5": return "Inside Top 5"
        case "top10": return "Inside Top 10"
        case "top20": return "Inside Top 20"
        case "makeCut": return "Made cut"
        default: return "Won"
        }
    }

    private nonisolated static func negativeResultWord(for selection: String) -> String {
        switch selection {
        case "win": return "Not won"
        case "top5": return "Outside Top 5"
        case "top10": return "Outside Top 10"
        case "top20": return "Outside Top 20"
        case "makeCut": return "Missed cut"
        default: return "Not won"
        }
    }

    /// Builds `GolfFinishExpectationInput10868` for `selectedGolferName`.
    /// Includes the 5th `makeCut` slot when `atlasData.makeCutMarket` is present or its market exists in the tournament.
    nonisolated static func buildFinishExpectations(
        selectedGolferName: String,
        presentation: GolfTournamentPresentation,
        atlasData: TournamentAtlasData,
        selectedFinish: String? = nil,
        color: Color = palette[0],
        now: Date = Date()
    ) -> GolfFinishExpectationInput10868 {
        let phase = resolvePhase(
            scheduleStatus: presentation.scheduleStatus,
            commenceTime: presentation.commenceTime,
            winnerMarket: atlasData.winnerMarket,
            field: presentation.field,
            now: now,
            liveState: presentation.liveState ?? atlasData.liveLeaderboard?.liveState
        )
        let isSettled = phase == .final
        let target = normalizeGolferName(selectedGolferName)
        let fieldMatches = presentation.field.filter { normalizeGolferName($0.name) == target }
        let fallbackWinRow = fieldMatches.count == 1 ? fieldMatches[0] : nil
        let hasConfirmedWinner = hasConfirmedTournamentWinner(
            presentation: presentation,
            winnerMarket: atlasData.winnerMarket,
            phase: phase
        )

        let winSlot = buildSlot(
            selection: "win",
            name: "Win",
            color: color,
            golferName: selectedGolferName,
            phase: phase,
            market: atlasData.winnerMarket,
            tournamentCommenceTime: presentation.commenceTime,
            fallbackWinRow: fallbackWinRow,
            hasConfirmedTournamentWinner: hasConfirmedWinner,
            isTournamentSettled: isSettled,
            loadFailed: atlasData.failedMarketSlots.contains("win"),
            now: now
        )
        let top5Slot = buildSlot(
            selection: "top5",
            name: "Top 5",
            color: color,
            golferName: selectedGolferName,
            phase: phase,
            market: atlasData.top5Market,
            tournamentCommenceTime: presentation.commenceTime,
            isTournamentSettled: isSettled,
            loadFailed: atlasData.failedMarketSlots.contains("top5"),
            now: now
        )
        let top10Slot = buildSlot(
            selection: "top10",
            name: "Top 10",
            color: color,
            golferName: selectedGolferName,
            phase: phase,
            market: atlasData.top10Market,
            tournamentCommenceTime: presentation.commenceTime,
            isTournamentSettled: isSettled,
            loadFailed: atlasData.failedMarketSlots.contains("top10"),
            now: now
        )
        let top20Slot = buildSlot(
            selection: "top20",
            name: "Top 20",
            color: color,
            golferName: selectedGolferName,
            phase: phase,
            market: atlasData.top20Market,
            tournamentCommenceTime: presentation.commenceTime,
            isTournamentSettled: isSettled,
            loadFailed: atlasData.failedMarketSlots.contains("top20"),
            now: now
        )
        let shouldIncludeMakeCut = atlasData.makeCutMarket != nil
            || atlasData.hasMakeCutMarket
            || atlasData.failedMarketSlots.contains("makeCut")
        let makeCutSlot: GolfFinishSlot10868? = shouldIncludeMakeCut ? buildSlot(
            selection: "makeCut",
            name: "Make cut",
            color: color,
            golferName: selectedGolferName,
            phase: phase,
            market: atlasData.makeCutMarket,
            tournamentCommenceTime: presentation.commenceTime,
            isTournamentSettled: isSettled,
            loadFailed: atlasData.failedMarketSlots.contains("makeCut"),
            now: now
        ) : nil

        let allSlots = [winSlot, top5Slot, top10Slot, top20Slot] + (makeCutSlot.map { [$0] } ?? [])
        let anyHasPregameBaseline = allSlots.contains { $0.before != nil }
        let anyConfirmedResult = allSlots.contains { $0.actual.mark != .unknown }

        let contextText: String? = {
            let observedIso = findOutcome(for: selectedGolferName, in: atlasData.winnerMarket)?.observedAt
                ?? findOutcome(for: selectedGolferName, in: atlasData.winnerMarket)?.lastUpdated
                ?? atlasData.winnerMarket?.updatedAt
            let pt = observedIso?.asDate.map { EventAtlasChartMarks11666.formatMinuteTimestampPT($0) }
            switch phase {
            case .before:
                return pt.map { "Pre-tournament · updated \($0)" } ?? "Pre-tournament expectations"
            case .recorded:
                if anyHasPregameBaseline {
                    return pt.map { "In play · latest recorded \($0) · vs pregame" } ?? "In play · recorded vs pregame chance"
                }
                return pt.map { "In play · latest recorded \($0)" } ?? "In play · recorded estimates"
            case .final:
                if anyConfirmedResult {
                    return anyHasPregameBaseline
                        ? "Final · pregame chances beside confirmed results"
                        : "Final · confirmed results"
                }
                return anyHasPregameBaseline
                    ? "Final · pregame chances · results pending"
                    : "Final · results pending"
            }
        }()

        let actualSummary: String? = {
            guard phase == .final,
                  let closingRow = atlasData.closingRound?.selectedRow(named: selectedGolferName)
            else { return nil }
            let strokes = ClosingRoundCard.formatStrokes(closingRow.strokesToPar)
            if let finish = closingRow.finishLabel, !finish.isEmpty {
                return "\(finish) · \(strokes)"
            }
            return strokes
        }()

        let anyLoadFailed = !atlasData.failedMarketSlots.isEmpty
        let allEmpty = allSlots.allSatisfy { $0.before == nil && $0.recorded == nil }
        let useOpeningLabels = phase != .before

        return GolfFinishExpectationInput10868(
            win: winSlot,
            top5: top5Slot,
            top10: top10Slot,
            top20: top20Slot,
            phase: phase,
            title: "Finish expectations",
            golferName: selectedGolferName,
            context: contextText,
            actualSummary: actualSummary,
            selected: phase == .recorded ? selectedFinish : nil,
            makeCut: makeCutSlot,
            beforeLabel: useOpeningLabels ? "Pregame" : GolfFinishExpectationInput10868.beforeTitle,
            beforeColumnLabel: useOpeningLabels ? "Pregame" : "Before",
            finalBarsExplanation: "Bars show pregame market chances.",
            missingBaselinesExplanation: (anyLoadFailed && allEmpty)
                ? "Couldn’t load finish markets."
                : (useOpeningLabels ? "Pregame chances weren’t recorded." : "Pre-tournament chances weren’t recorded."),
            missingRecordedExplanation: (anyLoadFailed && allEmpty)
                ? "Couldn’t load finish markets."
                : "No recorded finish estimates for this golfer at this moment.",
            finalFootnotePrefix: "Actual finish is separate from each pregame chance."
        )
    }

    nonisolated static func buildFinishDetailsItem(
        selection: String,
        golferName: String,
        finishInput: GolfFinishExpectationInput10868,
        atlasData: TournamentAtlasData
    ) -> FinishDetailsSheetItem? {
        guard let slot = finishInput.slots.first(where: { $0.selection == selection }) else { return nil }
        let market: FuturesMarketDetail? = {
            switch selection {
            case "win": return atlasData.winnerMarket
            case "top5": return atlasData.top5Market
            case "top10": return atlasData.top10Market
            case "top20": return atlasData.top20Market
            case "makeCut": return atlasData.makeCutMarket
            default: return nil
            }
        }()
        let outcome = findOutcome(for: golferName, in: market)
        let observedIso = outcome?.observedAt ?? outcome?.lastUpdated ?? market?.updatedAt
        let pt = observedIso?.asDate.map { EventAtlasChartMarks11666.formatMinuteTimestampPT($0) }
        let sourceAttr: String? = {
            guard let src = market?.source, !src.isEmpty else { return nil }
            return "\(formatSourceDisplay(src)) market"
        }()

        return FinishDetailsSheetItem(
            id: "\(golferName)-\(selection)",
            finishTitle: slot.name,
            golferName: golferName,
            marketName: market?.name ?? "\(slot.name) market",
            phase: finishInput.phase,
            beforePercent: slot.before?.text,
            recordedPercent: slot.recorded?.text,
            beforeMissingText: slot.beforeMissing,
            recordedMissingText: slot.recordedMissing,
            deltaText: slot.deltaText,
            resultText: finishInput.phase == .final ? slot.actual.text : nil,
            observedTimestampPT: pt,
            sourceAttribution: sourceAttr
        )
    }

    // MARK: - Journey Chart Model

    nonisolated struct JourneyPoint: Equatable, Identifiable, Sendable {
        var id: String { "\(golferName)-\(date.timeIntervalSince1970)" }
        let golferName: String
        let date: Date
        let probability: Double
    }

    nonisolated struct JourneyContender: Equatable, Identifiable, Sendable {
        var id: String { name }
        let name: String
        let colorIndex: Int
        let pregameProbability: Double?
        let currentProbability: Double?
        let finalVerdict: OutcomeVerdict?
        var loadFailed: Bool = false
        let points: [JourneyPoint]
    }

    /// Computes the `Auto` Y-axis upper bound (`0.20`, `0.30`, `0.50`, `0.75`, `1.00`)
    /// or `1.00` when `fullScale` is true, via `ChartScaleRule201` (Ruling 202-A).
    nonisolated static func yAxisCeiling(contenders: [JourneyContender], fullScale: Bool) -> Double {
        let maxPoint = contenders.flatMap { $0.points.map(\.probability) }.max() ?? 0
        let maxCurrent = contenders.compactMap(\.currentProbability).max() ?? 0
        let maxPregame = contenders.compactMap(\.pregameProbability).max() ?? 0
        let peak = max(maxPoint, max(maxCurrent, maxPregame))
        return ChartScaleRule201.zeroToTopCeilingFraction(peakFraction: peak, fullScale: fullScale)
    }

    /// Ruling 192-A: the Golf headline card names the top 4 golfers, and the first-screen
    /// inline chart plots those exact 4 contenders with right-edge labels and zero picker.
    static let headlineContenderCount = 4
    static let firstScreenChartHeight: CGFloat = 228

    nonisolated enum GolfTimeRange192A: String, CaseIterable, Identifiable, Equatable, Sendable {
        case day = "24h"
        case week = "7d"
        case event = "Event"
        case season = "Season"

        var id: String { rawValue }
    }

    private nonisolated static let surnameParticles: Set<String> = [
        "van", "von", "de", "del", "della", "der", "den", "di", "da", "du", "la", "le", "st", "st.", "san", "mc", "mac",
    ]

    nonisolated static func shortChartSurname(_ name: String) -> String {
        var parts = name.trimmingCharacters(in: .whitespacesAndNewlines)
            .split(whereSeparator: \.isWhitespace)
            .map(String.init)
        guard !parts.isEmpty else { return name }
        let suffixes: Set<String> = ["jr", "jr.", "sr", "sr.", "ii", "iii", "iv", "v"]
        if parts.count >= 2, let last = parts.last, suffixes.contains(last.lowercased()) {
            parts.removeLast()
        }
        guard parts.count >= 2 else { return parts[0] }
        var surnameStart = parts.count - 1
        while surnameStart > 1 && surnameParticles.contains(parts[surnameStart - 1].lowercased()) {
            surnameStart -= 1
        }
        return parts[surnameStart...].joined(separator: " ")
    }

    nonisolated static func shortChartEndLabel(
        for contender: JourneyContender,
        phase: GolfFinishPhase10868
    ) -> String {
        let surname = shortChartSurname(contender.name)
        if phase == .final {
            switch contender.finalVerdict {
            case .won: return "\(surname) ✓"
            case .lost, nil:
                if let last = contender.points.last?.probability {
                    return "\(surname) \(wholePercentProbabilityText(last))"
                }
                return surname
            }
        }
        if let cur = contender.currentProbability ?? contender.points.last?.probability {
            return "\(surname) \(wholePercentProbabilityText(cur))"
        }
        return surname
    }

    /// Spaces right-edge label Y coordinates so adjacent contender labels never collide.
    nonisolated static func decollidedLabelYPositions(
        targets: [CGFloat],
        minGap: CGFloat = 14,
        plotHeight: CGFloat
    ) -> [CGFloat] {
        guard !targets.isEmpty else { return [] }
        let topPad: CGFloat = 8
        let bottomPad: CGFloat = max(topPad, plotHeight - 8)
        let indexed = targets.enumerated().sorted { $0.element < $1.element }
        var placed = indexed.map { min(max($0.element, topPad), bottomPad) }
        for i in 1..<placed.count {
            if placed[i] - placed[i - 1] < minGap {
                placed[i] = placed[i - 1] + minGap
            }
        }
        if let last = placed.last, last > bottomPad {
            let overflow = last - bottomPad
            for i in placed.indices {
                placed[i] -= overflow
            }
            for i in (0..<(placed.count - 1)).reversed() {
                if placed[i + 1] - placed[i] < minGap {
                    placed[i] = placed[i + 1] - minGap
                }
            }
            for i in placed.indices {
                placed[i] = max(topPad, min(bottomPad, placed[i]))
            }
        }
        var out = Array(repeating: CGFloat(0), count: targets.count)
        for (orderIdx, pair) in indexed.enumerated() {
            out[pair.offset] = placed[orderIdx]
        }
        return out
    }

    nonisolated static func filterContendersByTimeRange(
        _ contenders: [JourneyContender],
        range: GolfTimeRange192A,
        commenceTime: String?,
        now: Date = Date()
    ) -> [JourneyContender] {
        let latestDate = contenders.flatMap { $0.points.map(\.date) }.max() ?? now
        let cutoff: Date? = {
            switch range {
            case .day:
                return latestDate.addingTimeInterval(-24 * 3600)
            case .week:
                return latestDate.addingTimeInterval(-7 * 24 * 3600)
            case .event:
                if let start = commenceTime?.asDate {
                    return start.addingTimeInterval(-12 * 3600)
                }
                return latestDate.addingTimeInterval(-5 * 24 * 3600)
            case .season:
                return nil
            }
        }()
        guard let cutoff else { return contenders }
        let filtered = contenders.map { c in
            let pts = c.points.filter { $0.date >= cutoff }
            return JourneyContender(
                name: c.name,
                colorIndex: c.colorIndex,
                pregameProbability: c.pregameProbability,
                currentProbability: c.currentProbability,
                finalVerdict: c.finalVerdict,
                loadFailed: c.loadFailed,
                points: pts.count >= 2 ? pts : c.points
            )
        }
        return filtered
    }

    private nonisolated static func hasConfirmedTournamentWinner(
        presentation: GolfTournamentPresentation,
        winnerMarket: FuturesMarketDetail?,
        phase: GolfFinishPhase10868
    ) -> Bool {
        if presentation.field.contains(where: { GolfTournamentPresentation.resolvedWinnerFlag(for: $0) == true }) {
            return true
        }
        guard phase == .final else { return false }
        let resolved = isMarketResolved(winnerMarket) || phase == .final
        return winnerMarket?.outcomes.contains(where: {
            OutcomeVerdict.verdict(
                isWinner: $0.isWinner,
                resolutionSource: $0.resolutionSource,
                marketResolved: resolved
            ) == .won
        }) == true
    }

    nonisolated static func buildJourneyContenders(
        presentation: GolfTournamentPresentation,
        atlasData: TournamentAtlasData,
        selectedGolferName: String?,
        now: Date = Date()
    ) -> [JourneyContender] {
        let phase = resolvePhase(
            scheduleStatus: presentation.scheduleStatus,
            commenceTime: presentation.commenceTime,
            winnerMarket: atlasData.winnerMarket,
            field: presentation.field,
            now: now,
            liveState: presentation.liveState ?? atlasData.liveLeaderboard?.liveState
        )
        let resolved = isMarketResolved(atlasData.winnerMarket) || phase == .final
        let winFailed = atlasData.failedMarketSlots.contains("win")
        let confirmedWinner = hasConfirmedTournamentWinner(
            presentation: presentation,
            winnerMarket: atlasData.winnerMarket,
            phase: phase
        )

        var chosenNames: [String] = Array(presentation.field.prefix(headlineContenderCount).map(\.name))
        if let selected = selectedGolferName,
           !chosenNames.contains(where: { normalizeGolferName($0) == normalizeGolferName(selected) }),
           presentation.field.contains(where: { normalizeGolferName($0.name) == normalizeGolferName(selected) })
        {
            chosenNames.append(selected)
        }

        let entries = atlasData.winnerTimeline?.timeline ?? []
        let parsedEntries: [(Date, [String: Double])] = entries.compactMap { entry in
            guard let d = entry.timestamp.asDate else { return nil }
            return (d, entry.outcomes)
        }.sorted { $0.0 < $1.0 }

        return chosenNames.enumerated().map { idx, name in
            let norm = normalizeGolferName(name)
            let fieldRow = presentation.field.first { normalizeGolferName($0.name) == norm }
            let outcome = findOutcome(for: name, in: atlasData.winnerMarket)
            let meta = atlasData.winnerTimeline?.outcomes.first { normalizeGolferName($0.name) == norm }

            let pts: [JourneyPoint] = parsedEntries.compactMap { date, map in
                if let exact = map[name], exact.isFinite, exact >= 0, exact <= 1 {
                    return JourneyPoint(golferName: name, date: date, probability: exact)
                }
                if let matched = map.first(where: { normalizeGolferName($0.key) == norm })?.value,
                   matched.isFinite, matched >= 0, matched <= 1
                {
                    return JourneyPoint(golferName: name, date: date, probability: matched)
                }
                return nil
            }

            let pregameProb: Double? = {
                guard phase != .before, !winFailed else { return nil }
                return validChance(fieldRow?.pregameProbability ?? outcome?.pregameProbability ?? meta?.pregameProbability)
            }()

            let observedIso = outcome?.observedAt ?? outcome?.lastUpdated ?? meta?.observedAt ?? atlasData.winnerMarket?.updatedAt
            let recent = (atlasData.winnerMarket == nil && meta?.observedAt == nil)
                ? true
                : NFLMilestoneCard9483.isRecent(observedIso, now: now)

            let currentProb: Double? = {
                guard phase != .final, !winFailed else { return nil }
                guard recent else { return nil }
                if let fieldRow {
                    return validChance(fieldRow.rawWinProbability)
                }
                return validChance(outcome?.probability ?? meta?.currentProbability)
            }()

            let verdict: OutcomeVerdict? = {
                guard phase == .final, !winFailed else { return nil }
                if let outcome,
                   let marketVerdict = OutcomeVerdict.verdict(
                       isWinner: outcome.isWinner,
                       resolutionSource: outcome.resolutionSource,
                       marketResolved: resolved
                   ) {
                    return marketVerdict
                }
                if let fieldFlag = fieldRow.flatMap({ GolfTournamentPresentation.resolvedWinnerFlag(for: $0) }) {
                    return fieldFlag ? .won : .lost
                }
                if confirmedWinner {
                    return .lost
                }
                return nil
            }()

            var anchoredPoints = pts
            if phase != .final,
               let liveProb = currentProb,
               let lastPt = anchoredPoints.last,
               abs(lastPt.probability - liveProb) >= 0.0005 {
                if let liveDate = observedIso?.asDate,
                   liveDate.timeIntervalSince(lastPt.date) > 60 {
                    anchoredPoints.append(JourneyPoint(golferName: name, date: liveDate, probability: liveProb))
                } else {
                    anchoredPoints[anchoredPoints.count - 1] = JourneyPoint(
                        golferName: name,
                        date: lastPt.date,
                        probability: liveProb
                    )
                }
            }

            return JourneyContender(
                name: name,
                colorIndex: idx % palette.count,
                pregameProbability: pregameProb,
                currentProbability: currentProb,
                finalVerdict: verdict,
                loadFailed: winFailed,
                points: anchoredPoints
            )
        }
    }

    // MARK: - Chooser Filtering & Ordering

    nonisolated static func filterAndSortField(
        field: [GolfTournamentFieldRow],
        mode: ChooserMode,
        band: SurnameBand
    ) -> [GolfTournamentFieldRow] {
        switch mode {
        case .chances:
            return field
        case .movement:
            return field
                .filter { ($0.movement24h ?? 0).isFinite && abs($0.movement24h ?? 0) >= 0.001 }
                .sorted { abs($0.movement24h ?? 0) > abs($1.movement24h ?? 0) }
        case .all:
            return field
                .filter { band.contains(golferName: $0.name) }
                .sorted {
                    surnameSortKey($0.name).localizedCaseInsensitiveCompare(surnameSortKey($1.name)) == .orderedAscending
                }
        }
    }

    nonisolated static func formatMovementPoints(_ delta: Double?) -> String? {
        guard let delta, delta.isFinite, abs(delta) >= 0.001 else { return nil }
        let pts = delta * 100
        let sign = pts > 0 ? "+" : ""
        return String(format: "%@%.1f points", sign, pts)
    }
}

// MARK: - Top-Level Golf Tournament Atlas View

struct EventAtlasGolfTournamentSection11666: View {
    let presentation: GolfTournamentPresentation
    let atlasData: EventAtlasGolfTournament11666.TournamentAtlasData
    var retryingLiveLeaderboard: Bool = false
    var onRetryLiveLeaderboard: (() -> Void)? = nil
    var now: Date = Date()

    @State private var selectedGolferName: String? = nil
    @State private var selectedFinishKey: String? = nil
    @State private var fullScale: Bool = false
    @State private var fullscreenTimeRange: EventAtlasGolfTournament11666.GolfTimeRange192A = .event
    @State private var chooserMode: EventAtlasGolfTournament11666.ChooserMode = .chances
    @State private var surnameBand: EventAtlasGolfTournament11666.SurnameBand = .all
    @State private var selectedRoundNumber: Int? = nil
    @State private var activeDetailsItem: EventAtlasGolfTournament11666.FinishDetailsSheetItem? = nil
    @State private var showFullFieldSheet: Bool = false
    @State private var showFullscreenChartSheet: Bool = false

    private var effectiveSelectedGolfer: String {
        if let selectedGolferName,
           presentation.field.contains(where: {
               EventAtlasGolfTournament11666.normalizeGolferName($0.name)
                   == EventAtlasGolfTournament11666.normalizeGolferName(selectedGolferName)
           })
        {
            return selectedGolferName
        }
        return presentation.field.first?.name ?? ""
    }

    /// Ruling 192-A: the first-screen headline and chart always pair the exact top 4 golfers.
    private var headlineContenders: [EventAtlasGolfTournament11666.JourneyContender] {
        EventAtlasGolfTournament11666.buildJourneyContenders(
            presentation: presentation,
            atlasData: atlasData,
            selectedGolferName: nil,
            now: now
        )
    }

    private var contenders: [EventAtlasGolfTournament11666.JourneyContender] {
        EventAtlasGolfTournament11666.buildJourneyContenders(
            presentation: presentation,
            atlasData: atlasData,
            selectedGolferName: effectiveSelectedGolfer,
            now: now
        )
    }

    private var selectedGolferColor: Color {
        if let match = contenders.first(where: {
            EventAtlasGolfTournament11666.normalizeGolferName($0.name)
                == EventAtlasGolfTournament11666.normalizeGolferName(effectiveSelectedGolfer)
        }) {
            return EventAtlasGolfTournament11666.palette[match.colorIndex % EventAtlasGolfTournament11666.palette.count]
        }
        return EventAtlasGolfTournament11666.palette[0]
    }

    private var finishInput: GolfFinishExpectationInput10868 {
        EventAtlasGolfTournament11666.buildFinishExpectations(
            selectedGolferName: effectiveSelectedGolfer,
            presentation: presentation,
            atlasData: atlasData,
            selectedFinish: selectedFinishKey,
            color: selectedGolferColor,
            now: now
        )
    }

    private var resolvedLiveState: GolfLiveState {
        presentation.resolvedLiveState(
            winnerMarket: atlasData.winnerMarket,
            leaderboard: atlasData.liveLeaderboard,
            now: now
        )
    }

    private var unifiedLeaderboard: EventAtlasGolfTournament11666.LiveLeaderboardCard? {
        EventAtlasGolfTournament11666.buildUnifiedLiveLeaderboardCard(
            from: presentation,
            atlasData: atlasData,
            resolvedState: resolvedLiveState
        )
    }

    var body: some View {
        let activeState = resolvedLiveState
        let activeLeaderboard = unifiedLeaderboard
        let delayReason = presentation.delayReason ?? atlasData.liveLeaderboard?.delayReason
        let playStatus = presentation.playStatus ?? atlasData.liveLeaderboard?.playStatus
        let movers = activeState == .settled
            ? []
            : (presentation.movers1h.isEmpty ? (atlasData.liveLeaderboard?.movers1h ?? []) : presentation.movers1h)

        VStack(alignment: .leading, spacing: 12) {
            if activeState == .delayed {
                GolfRainDelayBannerView16771(
                    currentRound: presentation.currentRound ?? atlasData.liveLeaderboard?.currentRound,
                    delayReason: delayReason,
                    playStatus: playStatus
                )
            }

            EventAtlasGolfHeadlineCardView192A(
                presentation: presentation,
                contenders: headlineContenders,
                closingRound: atlasData.closingRound,
                liveLeaderboard: atlasData.liveLeaderboard,
                liveLeaderboardFailed: atlasData.liveLeaderboardFailed,
                retryingLiveLeaderboard: retryingLiveLeaderboard,
                onRetryLiveLeaderboard: onRetryLiveLeaderboard,
                phase: finishInput.phase,
                liveState: activeState,
                delayReason: delayReason,
                onOpenFullField: { showFullFieldSheet = true },
                onOpenDetails: {
                    activeDetailsItem = EventAtlasGolfTournament11666.buildFinishDetailsItem(
                        selection: "win",
                        golferName: effectiveSelectedGolfer,
                        finishInput: finishInput,
                        atlasData: atlasData
                    )
                }
            )

            if !movers.isEmpty {
                GolfWhatJustMovedStrip16771(
                    movers: movers,
                    onSelectGolfer: { name in selectedGolferName = name }
                )
            }

            if let activeLeaderboard {
                GolfLiveLeaderboardCardView16771(
                    card: activeLeaderboard,
                    liveState: activeState,
                    selectedGolferName: effectiveSelectedGolfer,
                    onSelectGolfer: { name in selectedGolferName = name }
                )
            }

            EventAtlasGolfJourneyCardView11666(
                contenders: headlineContenders,
                phase: finishInput.phase,
                fieldCount: presentation.field.count,
                liveRound: atlasData.liveLeaderboard?.currentRound,
                timelineLoadFailed: atlasData.winnerTimelineFailed,
                onOpenFullscreenChart: { showFullscreenChartSheet = true },
                onOpenFullField: { showFullFieldSheet = true }
            )

            if !effectiveSelectedGolfer.isEmpty {
                VStack(alignment: .leading, spacing: 10) {
                    GolfFinishExpectationPresentation10868(
                        input: finishInput,
                        onSelectFinish: { selection in
                            if selectedFinishKey == selection {
                                selectedFinishKey = nil
                            } else {
                                selectedFinishKey = selection
                            }
                        },
                        onDetails: { selection in
                            activeDetailsItem = EventAtlasGolfTournament11666.buildFinishDetailsItem(
                                selection: selection,
                                golferName: effectiveSelectedGolfer,
                                finishInput: finishInput,
                                atlasData: atlasData
                            )
                        }
                    )
                }
                .padding(14)
                .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 14))
                .accessibilityIdentifier("golf.atlas.finishExpectationsCard")
            }

            if let closingRound = atlasData.closingRound,
               finishInput.phase == .final,
               !closingRound.rows.isEmpty
            {
                EventAtlasGolfClosingRoundCardView11666(
                    card: closingRound,
                    selectedGolferName: effectiveSelectedGolfer,
                    onSelectGolfer: { name in
                        selectedGolferName = name
                    }
                )
            }

            if !presentation.roundTopGroups.isEmpty {
                EventAtlasGolfRoundsCardView11666(
                    groups: presentation.roundTopGroups,
                    selectedRound: $selectedRoundNumber,
                    selectedGolferName: effectiveSelectedGolfer,
                    onSelectGolfer: { name in
                        selectedGolferName = name
                    }
                )
            }
        }
        .sheet(item: $activeDetailsItem) { item in
            EventAtlasGolfFinishDetailsSheet11666(item: item)
        }
        .sheet(isPresented: $showFullFieldSheet) {
            EventAtlasGolfFieldSheet192A(
                presentation: presentation,
                atlasData: atlasData,
                phase: finishInput.phase,
                selectedGolferName: $selectedGolferName,
                effectiveSelectedGolfer: effectiveSelectedGolfer,
                finishInput: finishInput,
                mode: $chooserMode,
                band: $surnameBand
            )
        }
        .sheet(isPresented: $showFullscreenChartSheet) {
            EventAtlasGolfFullscreenChartSheet192A(
                tournamentName: presentation.name,
                commenceTime: presentation.commenceTime,
                contenders: contenders,
                phase: finishInput.phase,
                timeRange: $fullscreenTimeRange,
                fullScale: $fullScale,
                now: now
            )
        }
    }
}

// MARK: - 0. Ruling 192-A Golf First-Screen Headline Card

struct EventAtlasGolfHeadlineCardView192A: View {
    let presentation: GolfTournamentPresentation
    let contenders: [EventAtlasGolfTournament11666.JourneyContender]
    let closingRound: EventAtlasGolfTournament11666.ClosingRoundCard?
    var liveLeaderboard: EventAtlasGolfTournament11666.LiveLeaderboardCard? = nil
    var liveLeaderboardFailed: Bool = false
    var retryingLiveLeaderboard: Bool = false
    var onRetryLiveLeaderboard: (() -> Void)? = nil
    let phase: GolfFinishPhase10868
    var liveState: GolfLiveState? = nil
    var delayReason: String? = nil
    let onOpenFullField: () -> Void
    let onOpenDetails: () -> Void

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private var showsPregameColumn: Bool {
        phase != .before && contenders.contains { $0.pregameProbability != nil }
    }

    private var showsParColumn: Bool {
        if phase == .recorded, let liveLeaderboard {
            if contenders.contains(where: { liveLeaderboard.selectedRow(named: $0.name) != nil }) {
                return true
            }
        }
        guard let closingRound else { return false }
        return contenders.contains { closingRound.selectedRow(named: $0.name) != nil }
    }

    private var trailingColumnHeader: String {
        switch phase {
        case .before: return "Chance"
        case .recorded: return "Now"
        case .final: return "Final"
        }
    }

    private var tournamentLiveRoundCapsuleText: String {
        let round = liveLeaderboard?.currentRound ?? presentation.currentRound
        if liveState == .delayed {
            if let round, round >= 1 {
                return "DELAYED · R\(round)"
            }
            return "DELAYED"
        }
        if let round, round >= 1 {
            return "LIVE · R\(round)"
        }
        return "LIVE"
    }

    private var eyebrowContextLine: String {
        if phase == .recorded, liveLeaderboard != nil {
            if let tour = presentation.tourLabel?.trimmingCharacters(in: .whitespacesAndNewlines), !tour.isEmpty {
                return tour
            }
            return "Golf"
        }
        let parts = [presentation.tourLabel, presentation.dateRange]
            .compactMap { $0 }
            .filter { !$0.isEmpty }
        return parts.isEmpty ? "Golf" : parts.joined(separator: " · ")
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            topEyebrowRow
            titleAndFieldLinkRow
            if let venue = presentation.venue?.trimmingCharacters(in: .whitespacesAndNewlines), !venue.isEmpty {
                Text(venue)
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .lineLimit(nil)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if !dynamicTypeSize.isAccessibilitySize {
                columnHeaderRow
            }
            VStack(spacing: 6) {
                ForEach(Array(contenders.prefix(EventAtlasGolfTournament11666.headlineContenderCount).enumerated()), id: \.element.id) { idx, contender in
                    golferHeadlineRow(contender, rank: idx + 1)
                }
            }
            if phase == .recorded, liveLeaderboard == nil, liveLeaderboardFailed {
                Divider()
                liveLeaderboardRetryRow
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 12)
        .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(Color.primary.opacity(0.08), lineWidth: 1)
        )
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("golf.atlas.headlineCard192A")
    }

    @ViewBuilder
    private var liveLeaderboardRetryRow: some View {
        Group {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 6) {
                    Text("Couldn't load live leaderboard.")
                        .font(.caption)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                    if let onRetryLiveLeaderboard {
                        Button(action: onRetryLiveLeaderboard) {
                            if retryingLiveLeaderboard {
                                ProgressView()
                            } else {
                                Text("Try again")
                                    .font(.caption.weight(.semibold))
                                    .foregroundStyle(DS.blueReadable)
                            }
                        }
                        .buttonStyle(.borderless)
                        .disabled(retryingLiveLeaderboard)
                    }
                }
            } else {
                HStack(spacing: 8) {
                    Text("Couldn't load live leaderboard.")
                        .font(.caption)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 8)
                    if let onRetryLiveLeaderboard {
                        Button(action: onRetryLiveLeaderboard) {
                            if retryingLiveLeaderboard {
                                ProgressView()
                            } else {
                                Text("Try again")
                                    .font(.caption.weight(.semibold))
                                    .foregroundStyle(DS.blueReadable)
                            }
                        }
                        .buttonStyle(.borderless)
                        .disabled(retryingLiveLeaderboard)
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, minHeight: 28, alignment: .leading)
        .accessibilityIdentifier("golf.atlas.liveLeaderboard.failedRow")
        .noteReviewPromptTrouble12304()
    }

    @ViewBuilder
    private var topEyebrowRow: some View {
        HStack(spacing: 8) {
            if phase == .recorded {
                let isDelayed = liveState == .delayed
                HStack(spacing: 4) {
                    Circle()
                        .fill(isDelayed ? Color.white : DS.cardBg)
                        .frame(width: 5, height: 5)
                    Text(tournamentLiveRoundCapsuleText)
                        .font(.caption2.weight(.bold))
                        .foregroundStyle(isDelayed ? Color.white : DS.cardBg)
                }
                .padding(.horizontal, 7)
                .padding(.vertical, 3)
                .background(Capsule().fill(isDelayed ? Color(hex: "#B45309") : DS.danger))
            } else if phase == .final {
                Text("FINAL")
                    .font(.caption2.weight(.bold))
                    .foregroundStyle(DS.textSecondaryReadable)
            }

            Text(eyebrowContextLine)
                .font(.caption.weight(.medium))
                .foregroundStyle(DS.textSecondaryReadable)
                .lineLimit(1)

            Spacer(minLength: 4)

            if phase == .recorded && liveState != .delayed {
                EkgTraceShape(beating: true)
                    .stroke(style: StrokeStyle(lineWidth: 1.5, lineCap: .round, lineJoin: .round))
                    .foregroundStyle(DS.emerald)
                    .frame(width: 26, height: 9)
                    .accessibilityHidden(true)
            }

            Button(action: onOpenDetails) {
                Image(systemName: "info.circle")
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .frame(width: 28, height: 28)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Tournament market details")
        }
    }

    @ViewBuilder
    private var titleAndFieldLinkRow: some View {
        if dynamicTypeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 4) {
                Text(presentation.name)
                    .font(.headline.weight(.bold))
                    .foregroundStyle(.primary)
                    .fixedSize(horizontal: false, vertical: true)
                if !presentation.field.isEmpty {
                    Button(action: onOpenFullField) {
                        Text("All \(presentation.field.count) golfers ›")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(DS.blueReadable)
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("golf.atlas.allGolfersHeaderButton")
                }
            }
        } else {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(presentation.name)
                    .font(.headline.weight(.bold))
                    .foregroundStyle(.primary)
                    .lineLimit(1)
                Spacer(minLength: 6)
                if !presentation.field.isEmpty {
                    Button(action: onOpenFullField) {
                        Text("All \(presentation.field.count) golfers ›")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(DS.blueReadable)
                            .fixedSize(horizontal: true, vertical: false)
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("golf.atlas.allGolfersHeaderButton")
                }
            }
        }
    }

    private var columnHeaderRow: some View {
        VStack(spacing: 4) {
            HStack(spacing: 4) {
                Text("Pos")
                    .lineLimit(1)
                    .frame(width: 24, alignment: .leading)
                Text("Golfer")
                    .lineLimit(1)
                Spacer(minLength: 4)
                if showsParColumn {
                    Text("Score")
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                        .frame(width: 38, alignment: .trailing)
                }
                if showsPregameColumn {
                    Text("Pregame")
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                        .frame(width: 54, alignment: .trailing)
                }
                Text(trailingColumnHeader)
                    .lineLimit(1)
                    .frame(width: 50, alignment: .trailing)
            }
            .font(.caption2.weight(.medium))
            .foregroundStyle(DS.textSecondaryReadable)

            Rectangle()
                .fill(Color.primary.opacity(0.08))
                .frame(height: 0.5)
        }
    }

    @ViewBuilder
    private func golferHeadlineRow(
        _ contender: EventAtlasGolfTournament11666.JourneyContender,
        rank: Int
    ) -> some View {
        let color = EventAtlasGolfTournament11666.palette[contender.colorIndex % EventAtlasGolfTournament11666.palette.count]
        let liveRow = phase == .recorded ? liveLeaderboard?.selectedRow(named: contender.name) : nil
        let closingRow = closingRound?.selectedRow(named: contender.name)
        let posLabel = liveRow?.position ?? closingRow?.finishLabel ?? "\(rank)"
        let parLabel: String? = {
            if let liveRow { return liveRow.parDisplay }
            if let closingRow { return EventAtlasGolfTournament11666.ClosingRoundCard.formatStrokes(closingRow.strokesToPar) }
            return nil
        }()

        if dynamicTypeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text(posLabel)
                        .font(.caption.weight(.semibold).monospacedDigit())
                        .foregroundStyle(DS.textSecondaryReadable)
                    Circle()
                        .fill(color)
                        .frame(width: 8, height: 8)
                    Text(contender.name)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(.primary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                HStack(spacing: 10) {
                    if let parLabel {
                        Text(parLabel)
                            .font(.subheadline.weight(.semibold).monospacedDigit())
                    }
                    if showsPregameColumn, let pregame = contender.pregameProbability {
                        Text(EventAtlasGolfTournament11666.wholePercentProbabilityText(pregame))
                            .font(.subheadline.monospacedDigit())
                            .foregroundStyle(DS.textSecondaryReadable)
                    }
                    Spacer()
                    golferTrailingValue(contender, color: color)
                }
            }
            .padding(.vertical, 2)
        } else {
            HStack(spacing: 4) {
                Text(posLabel)
                    .font(.caption.weight(.semibold).monospacedDigit())
                    .foregroundStyle(DS.textSecondaryReadable)
                    .frame(width: 24, alignment: .leading)

                HStack(spacing: 5) {
                    Circle()
                        .fill(color)
                        .frame(width: 7, height: 7)
                    Text(contender.name)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(.primary)
                        .lineLimit(1)
                        .minimumScaleFactor(0.88)
                }

                Spacer(minLength: 4)

                if showsParColumn {
                    Text(parLabel ?? "—")
                        .font(.subheadline.weight(.semibold).monospacedDigit())
                        .foregroundStyle(.primary)
                        .frame(width: 38, alignment: .trailing)
                }

                if showsPregameColumn {
                    Text(contender.pregameProbability.map { EventAtlasGolfTournament11666.wholePercentProbabilityText($0) } ?? "—")
                        .font(.subheadline.monospacedDigit())
                        .foregroundStyle(DS.textSecondaryReadable)
                        .frame(width: 54, alignment: .trailing)
                }

                golferTrailingValue(contender, color: color)
                    .frame(minWidth: 50, alignment: .trailing)
            }
            .padding(.vertical, 1)
        }
    }

    @ViewBuilder
    private func golferTrailingValue(
        _ contender: EventAtlasGolfTournament11666.JourneyContender,
        color: Color
    ) -> some View {
        if contender.loadFailed {
            Text("—")
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
        } else if phase == .final {
            switch contender.finalVerdict {
            case .won:
                Text("✓ Won")
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(DS.emeraldDark)
            case .lost:
                Text("Lost")
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.textSecondaryReadable)
            case nil:
                Text("—")
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
            }
        } else if let current = contender.currentProbability {
            let formatted = phase == .recorded
                ? (current == 0.0 ? "0%" : EventAtlasGolfTournament11666.liveStreamingProbabilityText(current))
                : EventAtlasGolfTournament11666.wholePercentProbabilityText(current)
            Text(formatted)
                .font(.callout.weight(.bold).monospacedDigit())
                .foregroundStyle(color)
        } else if phase == .recorded {
            Text(absentProbabilityMarker)
                .font(.callout.weight(.semibold).monospacedDigit())
                .foregroundStyle(DS.textSecondaryReadable)
        } else {
            Text("No recent probability")
                .font(.caption2)
                .foregroundStyle(DS.textSecondaryReadable)
        }
    }
}

// MARK: - 1. Tournament Win-Probability Journey Card (Ruling 192-A First-Screen Chart)

struct EventAtlasGolfJourneyCardView11666: View {
    let contenders: [EventAtlasGolfTournament11666.JourneyContender]
    let phase: GolfFinishPhase10868
    var fieldCount: Int = 0
    var liveRound: Int? = nil
    var timelineLoadFailed: Bool = false
    let onOpenFullscreenChart: () -> Void
    let onOpenFullField: () -> Void

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private var ceiling: Double {
        EventAtlasGolfTournament11666.yAxisCeiling(contenders: contenders, fullScale: false)
    }

    private var hasSeriesPoints: Bool {
        contenders.contains { $0.points.count >= 2 }
    }

    private var footerJourneyCaption: String {
        let hasPregame = contenders.contains { $0.pregameProbability != nil }
        switch phase {
        case .before:
            return "Pre-tournament win history"
        case .recorded:
            if let round = liveRound, round >= 1 {
                return "Round 1 tee-off → Round \(round) live"
            }
            return hasPregame ? "Pregame to live" : "Live tournament history"
        case .final:
            return hasPregame ? "Pregame to final" : "Tournament history"
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .center, spacing: 8) {
                Text("Leaders' Win Chance")
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(.primary)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 4)
                Button(action: onOpenFullscreenChart) {
                    Text("Full chart ↗")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 5)
                        .background(Color.groupedBackground, in: Capsule())
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("golf.atlas.fullChartButton")
            }

            if hasSeriesPoints {
                HStack(alignment: .top, spacing: 4) {
                    Chart {
                        ForEach(contenders) { contender in
                            let color = EventAtlasGolfTournament11666.palette[contender.colorIndex % EventAtlasGolfTournament11666.palette.count]
                            ForEach(contender.points) { pt in
                                LineMark(
                                    x: .value("Time", pt.date),
                                    y: .value("Win chance", min(pt.probability, ceiling)),
                                    series: .value("Golfer", contender.name)
                                )
                                .foregroundStyle(color)
                                .lineStyle(StrokeStyle(lineWidth: 2.0, lineCap: .round, lineJoin: .round))
                            }
                            if let lastPt = contender.points.last {
                                PointMark(
                                    x: .value("Time", lastPt.date),
                                    y: .value("Win chance", min(lastPt.probability, ceiling))
                                )
                                .foregroundStyle(color)
                                .symbolSize(24)
                            }
                        }
                    }
                    .chartYScale(domain: 0...ceiling)
                    .chartXAxis {
                        let allDates = contenders.flatMap { $0.points.map(\.date) }
                        if let minD = allDates.min(), let maxD = allDates.max(), maxD > minD {
                            let spanHours = maxD.timeIntervalSince(minD) / 3600
                            let midD = minD.addingTimeInterval(maxD.timeIntervalSince(minD) / 2.0)
                            let useTwoTicks = dynamicTypeSize.isAccessibilitySize || spanHours < 48
                            let tickDates = useTwoTicks ? [minD, maxD] : [minD, midD, maxD]
                            AxisMarks(values: tickDates) { value in
                                AxisGridLine(stroke: StrokeStyle(lineWidth: 0.4, dash: [3, 3]))
                                if spanHours < 6 {
                                    AxisValueLabel(
                                        format: .dateTime.hour().minute(),
                                        anchor: OddsChartView.xAxisLabelAnchor(index: value.index, count: value.count)
                                    )
                                    .font(.caption2)
                                } else if spanHours < 48 {
                                    AxisValueLabel(
                                        format: .dateTime.weekday(.abbreviated).hour(),
                                        anchor: OddsChartView.xAxisLabelAnchor(index: value.index, count: value.count)
                                    )
                                    .font(.caption2)
                                } else {
                                    AxisValueLabel(
                                        format: .dateTime.month(.abbreviated).day(),
                                        anchor: OddsChartView.xAxisLabelAnchor(index: value.index, count: value.count)
                                    )
                                    .font(.caption2)
                                }
                            }
                        } else {
                            AxisMarks(values: .automatic(desiredCount: 2))
                        }
                    }
                    .chartYAxis {
                        AxisMarks(position: .leading, values: [0.0, ceiling / 2.0, ceiling]) { val in
                            AxisGridLine(stroke: StrokeStyle(lineWidth: 0.4, dash: [3, 3]))
                            AxisValueLabel {
                                if let d = val.as(Double.self) {
                                    Text("\(Int((d * 100).rounded()))%")
                                        .font(.caption2)
                                        .monospacedDigit()
                                }
                            }
                        }
                    }
                    .chartLegend(.hidden)
                    .frame(height: EventAtlasGolfTournament11666.firstScreenChartHeight)
                    .accessibilityIdentifier("golf.atlas.journeyChart")

                    if !dynamicTypeSize.isAccessibilitySize {
                        rightEdgeLabelsColumn
                            .frame(width: 98, height: EventAtlasGolfTournament11666.firstScreenChartHeight)
                    }
                }
            } else {
                Text(
                    timelineLoadFailed
                        ? "Couldn’t load win-probability history."
                        : "Win-probability history isn’t available for this tournament yet."
                )
                .font(.footnote)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.vertical, 8)
            }

            Divider()

            HStack(spacing: 8) {
                Text(footerJourneyCaption)
                    .font(.caption2)
                    .foregroundStyle(DS.textSecondaryReadable)
                Spacer(minLength: 4)
                if fieldCount > 0 {
                    Button(action: onOpenFullField) {
                        Text("All \(fieldCount) golfers ›")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(Color.blue)
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("golf.atlas.allGolfersFooterButton")
                }
            }
        }
        .padding(14)
        .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(Color.primary.opacity(0.08), lineWidth: 1)
        )
        .accessibilityIdentifier("golf.atlas.journeyCard")
    }

    private var rightEdgeLabelsColumn: some View {
        let plotTopInset: CGFloat = 8
        let plotBottomInset: CGFloat = 22
        let usableHeight = max(40, EventAtlasGolfTournament11666.firstScreenChartHeight - plotTopInset - plotBottomInset)
        let plotted = contenders.filter { !$0.points.isEmpty }
        let rawTargets: [CGFloat] = plotted.map { contender in
            let lastVal = min(
                max((phase != .final ? contender.currentProbability : nil) ?? contender.points.last?.probability ?? 0, 0),
                ceiling
            )
            let norm = ceiling > 0 ? (lastVal / ceiling) : 0
            return plotTopInset + usableHeight * CGFloat(1.0 - norm)
        }
        let yPositions = EventAtlasGolfTournament11666.decollidedLabelYPositions(
            targets: rawTargets,
            minGap: 14,
            plotHeight: EventAtlasGolfTournament11666.firstScreenChartHeight - plotBottomInset
        )

        let labels = plotted.map { EventAtlasGolfTournament11666.shortChartEndLabel(for: $0, phase: phase) }
        let sharedLabelFontSize = CardTeamNameSizing.sharedSingleLineFontSize(
            names: labels,
            baseSize: 10.5,
            weight: .bold,
            availableWidth: 94,
            minimumScale: 0.68
        )

        return ZStack(alignment: .topLeading) {
            ForEach(Array(plotted.enumerated()), id: \.element.id) { idx, contender in
                let color = EventAtlasGolfTournament11666.palette[contender.colorIndex % EventAtlasGolfTournament11666.palette.count]
                Text(labels[idx])
                    .font(.system(size: sharedLabelFontSize, weight: .bold).monospacedDigit())
                    .foregroundStyle(color)
                    .lineLimit(1)
                    .minimumScaleFactor(0.9)
                    .allowsTightening(true)
                    .frame(width: 96, alignment: .leading)
                    .position(x: 49, y: yPositions[idx])
            }
        }
    }
}

// MARK: - 1b. Ruling 192-A Full-Screen Golf Chart Sheet (Time Range Lives Here)

struct EventAtlasGolfFullscreenChartSheet192A: View {
    let tournamentName: String
    let commenceTime: String?
    let contenders: [EventAtlasGolfTournament11666.JourneyContender]
    let phase: GolfFinishPhase10868
    @Binding var timeRange: EventAtlasGolfTournament11666.GolfTimeRange192A
    @Binding var fullScale: Bool
    var now: Date = Date()

    @Environment(\.dismiss) private var dismiss

    private var filteredContenders: [EventAtlasGolfTournament11666.JourneyContender] {
        EventAtlasGolfTournament11666.filterContendersByTimeRange(
            contenders,
            range: timeRange,
            commenceTime: commenceTime,
            now: now
        )
    }

    private var ceiling: Double {
        EventAtlasGolfTournament11666.yAxisCeiling(contenders: filteredContenders, fullScale: fullScale)
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    HStack(spacing: 8) {
                        HStack(spacing: 0) {
                            ForEach(EventAtlasGolfTournament11666.GolfTimeRange192A.allCases) { range in
                                Button {
                                    timeRange = range
                                } label: {
                                    Text(range.rawValue)
                                        .font(.caption.weight(timeRange == range ? .semibold : .regular))
                                        .padding(.horizontal, 10)
                                        .padding(.vertical, 6)
                                        .background(timeRange == range ? Color.blue.opacity(0.15) : Color.clear)
                                        .foregroundStyle(timeRange == range ? Color.blue : Color.secondary)
                                }
                                .buttonStyle(.plain)
                            }
                        }
                        .clipShape(RoundedRectangle(cornerRadius: 8))
                        .overlay(
                            RoundedRectangle(cornerRadius: 8)
                                .stroke(Color.secondary.opacity(0.25), lineWidth: 0.5)
                        )
                        .accessibilityIdentifier("golf.atlas.fullscreenTimeRangeBar")

                        Spacer(minLength: 4)

                        HStack(spacing: 4) {
                            scaleChip("Auto", isFull: false)
                            scaleChip("Full", isFull: true)
                        }
                        .accessibilityIdentifier("golf.atlas.scaleToggle")
                    }

                    Chart {
                        ForEach(filteredContenders) { contender in
                            let color = EventAtlasGolfTournament11666.palette[contender.colorIndex % EventAtlasGolfTournament11666.palette.count]
                            ForEach(contender.points) { pt in
                                LineMark(
                                    x: .value("Time", pt.date),
                                    y: .value("Win chance", min(pt.probability, ceiling)),
                                    series: .value("Golfer", contender.name)
                                )
                                .foregroundStyle(color)
                                .lineStyle(StrokeStyle(lineWidth: 2.2, lineCap: .round, lineJoin: .round))
                            }
                        }
                    }
                    .chartYScale(domain: 0...ceiling)
                    .chartYAxis {
                        AxisMarks(position: .leading, values: [0.0, ceiling / 2.0, ceiling]) { val in
                            AxisGridLine()
                            AxisValueLabel {
                                if let d = val.as(Double.self) {
                                    Text("\(Int((d * 100).rounded()))%")
                                        .font(.caption2.monospacedDigit())
                                }
                            }
                        }
                    }
                    .frame(height: 310)

                    VStack(alignment: .leading, spacing: 8) {
                        ForEach(filteredContenders) { contender in
                            let color = EventAtlasGolfTournament11666.palette[contender.colorIndex % EventAtlasGolfTournament11666.palette.count]
                            HStack(spacing: 8) {
                                Circle()
                                    .fill(color)
                                    .frame(width: 9, height: 9)
                                Text(contender.name)
                                    .font(.subheadline.weight(.semibold))
                                Spacer()
                                if let pregame = contender.pregameProbability {
                                    Text("Pregame \(formatProbability(pregame))")
                                        .font(.caption.monospacedDigit())
                                        .foregroundStyle(DS.textSecondaryReadable)
                                }
                                if let cur = contender.currentProbability {
                                    Text(formatProbability(cur))
                                        .font(.subheadline.weight(.bold).monospacedDigit())
                                        .foregroundStyle(color)
                                }
                            }
                            .padding(.vertical, 4)
                        }
                    }
                }
                .padding(16)
            }
            .background(Color.groupedBackground)
            .navigationTitle(tournamentName)
            #if os(iOS)
            .navigationBarTitleDisplayMode(.inline)
            #endif
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
        }
    }

    private func scaleChip(_ title: String, isFull: Bool) -> some View {
        let active = fullScale == isFull
        return Button {
            fullScale = isFull
        } label: {
            Text(title)
                .font(.caption.weight(active ? .semibold : .regular))
                .foregroundStyle(active ? Color.primary : Color.secondary)
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
                .background(active ? Color.tertiaryFill : Color.clear, in: Capsule())
        }
        .buttonStyle(.plain)
    }
}

// MARK: - 1c. Ruling 192-A Full-Field Sheet ("All N golfers ›")

struct EventAtlasGolfFieldSheet192A: View {
    let presentation: GolfTournamentPresentation
    let atlasData: EventAtlasGolfTournament11666.TournamentAtlasData
    let phase: GolfFinishPhase10868
    @Binding var selectedGolferName: String?
    let effectiveSelectedGolfer: String
    let finishInput: GolfFinishExpectationInput10868
    @Binding var mode: EventAtlasGolfTournament11666.ChooserMode
    @Binding var band: EventAtlasGolfTournament11666.SurnameBand

    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    EventAtlasGolfContenderChooserView11666(
                        field: presentation.field,
                        phase: phase,
                        selectedGolferName: effectiveSelectedGolfer,
                        mode: $mode,
                        band: $band,
                        onSelectGolfer: { name in
                            selectedGolferName = name
                        }
                    )
                }
                .padding(16)
            }
            .background(Color.groupedBackground)
            .navigationTitle("All \(presentation.field.count) Golfers")
            #if os(iOS)
            .navigationBarTitleDisplayMode(.inline)
            #endif
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
        }
    }
}

// MARK: - 2. Closing-Round Strokes-Against-Par Card (Item 14b)

struct EventAtlasGolfClosingRoundCardView11666: View {
    let card: EventAtlasGolfTournament11666.ClosingRoundCard
    let selectedGolferName: String
    let onSelectGolfer: (String) -> Void

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private var selectedRow: EventAtlasGolfTournament11666.ClosingRoundRow? {
        card.selectedRow(named: selectedGolferName)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text("Closing round · strokes against par")
                    .font(.headline)
                    .fixedSize(horizontal: false, vertical: true)
                Text("Final field distribution (\(card.rows.count) golfers) on one signed strokes-against-par axis")
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if let selectedRow {
                selectedComparison(selectedRow)
            }

            strokesPlot
        }
        .padding(14)
        .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 14))
        .accessibilityIdentifier("golf.atlas.closingRoundCard")
    }

    @ViewBuilder
    private func selectedComparison(_ row: EventAtlasGolfTournament11666.ClosingRoundRow) -> some View {
        let preText = row.preTournamentWinChance.map { formatProbability($0) } ?? "Not recorded"
        let scoreText = EventAtlasGolfTournament11666.ClosingRoundCard.formatStrokes(row.strokesToPar)
        let finishText = row.finishLabel ?? "Result not confirmed"

        Group {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 6) {
                    Text(row.golferName)
                        .font(.subheadline.weight(.bold))
                        .fixedSize(horizontal: false, vertical: true)
                    Text("Pregame win chance: \(preText)")
                        .font(.caption)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                    Text("Reported finish: \(finishText) · \(scoreText)")
                        .font(.subheadline.weight(.semibold))
                        .fixedSize(horizontal: false, vertical: true)
                }
            } else {
                HStack(alignment: .top, spacing: 16) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(row.golferName)
                            .font(.subheadline.weight(.bold))
                            .fixedSize(horizontal: false, vertical: true)
                        Text("Reported finish: \(finishText)")
                            .font(.caption)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 4)
                    VStack(alignment: .trailing, spacing: 2) {
                        Text(scoreText)
                            .font(.title3.weight(.bold))
                            .monospacedDigit()
                        Text("○ Pregame \(preText)")
                            .font(.caption)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .monospacedDigit()
                    }
                }
            }
        }
        .padding(10)
        .background(Color.groupedBackground, in: RoundedRectangle(cornerRadius: 10))
    }

    private var strokesPlot: some View {
        let minS = min(card.minStrokes, -5)
        let maxS = max(card.maxStrokes, 2)
        let span = Double(max(1, maxS - minS))

        return VStack(alignment: .leading, spacing: 6) {
            GeometryReader { geo in
                let width = max(1, geo.size.width)
                let zeroX = width * CGFloat(Double(0 - minS) / span)
                ZStack(alignment: .leading) {
                    Capsule()
                        .fill(Color.barTrack.opacity(0.35))
                        .frame(height: 2)
                        .offset(y: 22)

                    if minS <= 0 && maxS >= 0 {
                        Rectangle()
                            .fill(Color.secondary.opacity(0.45))
                            .frame(width: 1, height: 32)
                            .offset(x: zeroX, y: 6)
                    }

                    ForEach(card.rows) { row in
                        let isSelected = EventAtlasGolfTournament11666.normalizeGolferName(row.golferName)
                            == EventAtlasGolfTournament11666.normalizeGolferName(selectedGolferName)
                        let frac = CGFloat(Double(row.strokesToPar - minS) / span)
                        let xPos = min(max(6, width * frac), width - 6)
                        Circle()
                            .fill(isSelected ? EventAtlasGolfTournament11666.palette[0] : Color.secondary.opacity(0.45))
                            .frame(width: isSelected ? 12 : 7, height: isSelected ? 12 : 7)
                            .overlay(
                                Circle()
                                    .strokeBorder(Color.white, lineWidth: isSelected ? 2 : 0)
                            )
                            .position(x: xPos, y: 22)
                            .onTapGesture {
                                onSelectGolfer(row.golferName)
                            }
                    }
                }
            }
            .frame(height: 44)

            HStack {
                Text(EventAtlasGolfTournament11666.ClosingRoundCard.formatStrokes(minS))
                Spacer()
                if minS < 0 && maxS > 0 {
                    Text("E (Par)")
                    Spacer()
                }
                Text(EventAtlasGolfTournament11666.ClosingRoundCard.formatStrokes(maxS))
            }
            .font(.caption2)
            .foregroundStyle(DS.textSecondaryReadable)
            .monospacedDigit()
        }
    }
}

// MARK: - 3. Round Leaders & Top Finishers Card (Item 14b)

struct EventAtlasGolfRoundsCardView11666: View {
    let groups: [GolfRoundTopGroup]
    @Binding var selectedRound: Int?
    let selectedGolferName: String
    let onSelectGolfer: (String) -> Void

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private var availableRounds: [Int] {
        Array(Set(groups.compactMap(\.round))).sorted()
    }

    private var activeRound: Int? {
        if let selectedRound, availableRounds.contains(selectedRound) {
            return selectedRound
        }
        return availableRounds.first
    }

    private var filteredGroups: [GolfRoundTopGroup] {
        guard let activeRound else { return groups }
        return groups.filter { $0.round == activeRound }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text("Round leaders & top finishers")
                    .font(.headline)
                    .fixedSize(horizontal: false, vertical: true)
                Text("Round-scoped markets settle per round and never carry into later rounds")
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if availableRounds.count > 1 {
                FlowLayout(spacing: 8) {
                    ForEach(availableRounds, id: \.self) { rnd in
                        let active = activeRound == rnd
                        Button {
                            selectedRound = rnd
                        } label: {
                            Text("Round \(rnd)")
                                .font(.caption.weight(active ? .semibold : .regular))
                                .foregroundStyle(active ? Color.primary : Color.secondary)
                                .padding(.horizontal, 12)
                                .padding(.vertical, 6)
                                .frame(minHeight: 36)
                                .background(
                                    active ? Color.tertiaryFill : Color.groupedBackground,
                                    in: Capsule()
                                )
                        }
                        .buttonStyle(.plain)
                    }
                }
            }

            ForEach(filteredGroups) { group in
                roundGroupSection(group)
            }
        }
        .padding(14)
        .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 14))
        .accessibilityIdentifier("golf.atlas.roundsCard")
    }

    @ViewBuilder
    private func roundGroupSection(_ group: GolfRoundTopGroup) -> some View {
        let isSettled = group.settled == true
        VStack(alignment: .leading, spacing: 8) {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    Text(group.round.map { "Round \($0) · \(group.label)" } ?? group.label)
                        .font(.subheadline.weight(.semibold))
                        .fixedSize(horizontal: false, vertical: true)
                    if isSettled {
                        if let winner = group.gradedWinner, !winner.isEmpty {
                            Text("✓ Won · \(winner)")
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(DS.emeraldDark)
                                .fixedSize(horizontal: false, vertical: true)
                        } else {
                            Text("Round complete · result not confirmed")
                                .font(.caption)
                                .foregroundStyle(DS.textSecondaryReadable)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
            } else {
                HStack(alignment: .firstTextBaseline) {
                    Text(group.round.map { "Round \($0) · \(group.label)" } ?? group.label)
                        .font(.subheadline.weight(.semibold))
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 4)
                    if isSettled {
                        if let winner = group.gradedWinner, !winner.isEmpty {
                            Text("✓ Won · \(winner)")
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(DS.emeraldDark)
                                .fixedSize(horizontal: false, vertical: true)
                        } else {
                            Text("Round complete · result not confirmed")
                                .font(.caption)
                                .foregroundStyle(DS.textSecondaryReadable)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
            }

            ForEach(Array(group.outcomes.prefix(5))) { outcome in
                let isWinner = isSettled && group.gradedWinner.map {
                    EventAtlasGolfTournament11666.normalizeGolferName($0)
                        == EventAtlasGolfTournament11666.normalizeGolferName(outcome.name)
                } == true

                Button {
                    onSelectGolfer(outcome.name)
                } label: {
                    Group {
                        if dynamicTypeSize.isAccessibilitySize {
                            VStack(alignment: .leading, spacing: 4) {
                                Text(outcome.name)
                                    .font(.subheadline.weight(isWinner ? .bold : .regular))
                                    .foregroundStyle(.primary)
                                    .fixedSize(horizontal: false, vertical: true)
                                HStack(spacing: 8) {
                                    if isSettled {
                                        Text(isWinner ? "✓ Won" : (group.gradedWinner != nil ? "—" : "Unconfirmed"))
                                            .font(.caption.weight(isWinner ? .semibold : .regular))
                                            .foregroundStyle(isWinner ? DS.emeraldDark : .secondary)
                                    } else {
                                        Text(formatProbability(outcome.probability))
                                            .font(.subheadline.weight(.semibold))
                                            .foregroundStyle(.primary)
                                            .monospacedDigit()
                                    }
                                }
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                        } else {
                            HStack(spacing: 8) {
                                Text(outcome.name)
                                    .font(.subheadline.weight(isWinner ? .bold : .regular))
                                    .foregroundStyle(.primary)
                                    .fixedSize(horizontal: false, vertical: true)
                                Spacer(minLength: 4)
                                if isSettled {
                                    Text(isWinner ? "✓ Won" : (group.gradedWinner != nil ? "—" : "Unconfirmed"))
                                        .font(.caption.weight(isWinner ? .semibold : .regular))
                                        .foregroundStyle(isWinner ? DS.emeraldDark : .secondary)
                                } else {
                                    Text(formatProbability(outcome.probability))
                                        .font(.subheadline.weight(.semibold))
                                        .foregroundStyle(.primary)
                                        .monospacedDigit()
                                }
                            }
                        }
                    }
                    .padding(.vertical, 4)
                    .frame(minHeight: 36)
                }
                .buttonStyle(.plain)
            }
        }
        .padding(10)
        .background(Color.groupedBackground, in: RoundedRectangle(cornerRadius: 10))
    }
}

// MARK: - 4. Contender Chooser Card (Item 14b)

struct EventAtlasGolfContenderChooserView11666: View {
    let field: [GolfTournamentFieldRow]
    let phase: GolfFinishPhase10868
    let selectedGolferName: String
    @Binding var mode: EventAtlasGolfTournament11666.ChooserMode
    @Binding var band: EventAtlasGolfTournament11666.SurnameBand
    let onSelectGolfer: (String) -> Void

    @State private var pageIndex: Int = 0
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private let pageSize = 15

    private var rows: [GolfTournamentFieldRow] {
        EventAtlasGolfTournament11666.filterAndSortField(field: field, mode: mode, band: band)
    }

    private var pageCount: Int {
        max(1, Int(ceil(Double(rows.count) / Double(pageSize))))
    }

    private var clampedPage: Int {
        min(max(0, pageIndex), pageCount - 1)
    }

    private var pagedRows: [GolfTournamentFieldRow] {
        guard !rows.isEmpty else { return [] }
        let start = clampedPage * pageSize
        let end = min(rows.count, start + pageSize)
        return Array(rows[start..<end])
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text("Choose golfer")
                    .font(.headline)
                    .fixedSize(horizontal: false, vertical: true)
                Text("Tap any golfer in the field (\(field.count)) to inspect their finish expectations")
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }

            FlowLayout(spacing: 6) {
                ForEach(EventAtlasGolfTournament11666.ChooserMode.allCases, id: \.self) { m in
                    let active = mode == m
                    Button {
                        mode = m
                        pageIndex = 0
                    } label: {
                        Text(m.rawValue)
                            .font(.caption.weight(active ? .semibold : .regular))
                            .foregroundStyle(active ? Color.primary : Color.secondary)
                            .padding(.horizontal, 12)
                            .padding(.vertical, 6)
                            .frame(minHeight: 36)
                            .background(
                                active ? Color.tertiaryFill : Color.groupedBackground,
                                in: Capsule()
                            )
                    }
                    .buttonStyle(.plain)
                }
            }
            .accessibilityIdentifier("golf.atlas.chooserModes")

            if mode == .all && field.count > 12 {
                FlowLayout(spacing: 6) {
                    ForEach(EventAtlasGolfTournament11666.SurnameBand.allCases, id: \.self) { b in
                        let active = band == b
                        Button {
                            band = b
                            pageIndex = 0
                        } label: {
                            Text(b.rawValue)
                                .font(.caption2.weight(active ? .semibold : .regular))
                                .foregroundStyle(active ? Color.primary : Color.secondary)
                                .padding(.horizontal, 10)
                                .padding(.vertical, 5)
                                .frame(minHeight: 32)
                                .background(
                                    active ? Color.tertiaryFill : Color.groupedBackground,
                                    in: Capsule()
                                )
                        }
                        .buttonStyle(.plain)
                    }
                }
                .accessibilityIdentifier("golf.atlas.surnameBands")
            }

            if pagedRows.isEmpty {
                Text(mode == .movement ? "No 24-hour movement recorded for this field." : "No golfers in this surname band.")
                    .font(.footnote)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.vertical, 6)
            } else {
                VStack(spacing: 6) {
                    ForEach(pagedRows) { row in
                        chooserRow(row)
                    }
                }
            }

            if pageCount > 1 {
                HStack {
                    Button {
                        pageIndex = max(0, clampedPage - 1)
                    } label: {
                        Text("Previous")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(clampedPage > 0 ? .blue : .secondary)
                            .frame(minHeight: 36)
                    }
                    .disabled(clampedPage == 0)
                    .buttonStyle(.plain)

                    Spacer()
                    Text("Page \(clampedPage + 1) of \(pageCount)")
                        .font(.caption2)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .monospacedDigit()
                    Spacer()

                    Button {
                        pageIndex = min(pageCount - 1, clampedPage + 1)
                    } label: {
                        Text("Next")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(clampedPage < pageCount - 1 ? .blue : .secondary)
                            .frame(minHeight: 36)
                    }
                    .disabled(clampedPage >= pageCount - 1)
                    .buttonStyle(.plain)
                }
            }
        }
        .padding(14)
        .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 14))
        .accessibilityIdentifier("golf.atlas.chooserCard")
    }

    @ViewBuilder
    private func chooserRow(_ row: GolfTournamentFieldRow) -> some View {
        let isSelected = EventAtlasGolfTournament11666.normalizeGolferName(row.name)
            == EventAtlasGolfTournament11666.normalizeGolferName(selectedGolferName)

        Button {
            onSelectGolfer(row.name)
        } label: {
            Group {
                if dynamicTypeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("\(row.position). \(row.name)")
                            .font(.subheadline.weight(isSelected ? .bold : .medium))
                            .foregroundStyle(.primary)
                            .fixedSize(horizontal: false, vertical: true)
                        chooserRowTrailing(row)
                    }
                } else {
                    HStack(spacing: 8) {
                        Text("\(row.position)")
                            .font(.caption2.weight(.bold))
                            .frame(width: 24, alignment: .trailing)
                            .foregroundStyle(row.position == 1 ? .orange : .secondary)
                            .monospacedDigit()
                        Text(row.name)
                            .font(.subheadline.weight(isSelected ? .bold : .medium))
                            .foregroundStyle(.primary)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        chooserRowTrailing(row)
                            .layoutPriority(1)
                    }
                }
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 8)
            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
            .background(
                isSelected ? EventAtlasGolfTournament11666.palette[0].opacity(0.12) : Color.groupedBackground,
                in: RoundedRectangle(cornerRadius: 10)
            )
            .overlay(
                RoundedRectangle(cornerRadius: 10)
                    .strokeBorder(isSelected ? EventAtlasGolfTournament11666.palette[0] : Color.clear, lineWidth: 1.5)
            )
        }
        .buttonStyle(.plain)
    }

    @ViewBuilder
    private func chooserRowTrailing(_ row: GolfTournamentFieldRow) -> some View {
        let moveText = EventAtlasGolfTournament11666.formatMovementPoints(row.movement24h)
        if dynamicTypeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 4) {
                chooserPrimaryValue(row)
                if let moveText {
                    Text(moveText)
                        .font(.caption.weight(.medium))
                        .foregroundStyle((row.movement24h ?? 0) > 0 ? DS.emeraldDark : .red)
                        .monospacedDigit()
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        } else {
            VStack(alignment: .trailing, spacing: 2) {
                chooserPrimaryValue(row)
                if let moveText {
                    Text(moveText)
                        .font(.caption.weight(.medium))
                        .foregroundStyle((row.movement24h ?? 0) > 0 ? DS.emeraldDark : .red)
                        .monospacedDigit()
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                }
            }
        }
    }

    @ViewBuilder
    private func chooserPrimaryValue(_ row: GolfTournamentFieldRow) -> some View {
        let winnerFlag = GolfTournamentPresentation.resolvedWinnerFlag(for: row)
        if phase == .final {
            if winnerFlag == true {
                HStack(spacing: 4) {
                    Text("✓ Won")
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(DS.emeraldDark)
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                    if let mark = SourceMarkButton(row.sourceMark, number: nil, subject: row.name, numberSize: 15, compactRow: true) {
                        mark.buttonStyle(.borderless)
                    }
                }
            } else if let pregame = row.pregameProbability, pregame > 0, pregame < 1 {
                HStack(spacing: 4) {
                    Text("○ Pregame \(formatProbability(pregame))")
                        .font(.caption)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .monospacedDigit()
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                    if let mark = SourceMarkButton(row.pregameSourceMark ?? row.sourceMark, number: nil, subject: row.name, numberSize: 13, compactRow: true) {
                        mark.buttonStyle(.borderless)
                    }
                }
            } else if winnerFlag == false {
                HStack(spacing: 4) {
                    Text("Lost")
                        .font(.caption.weight(.medium))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                    if let mark = SourceMarkButton(row.sourceMark, number: nil, subject: row.name, numberSize: 13, compactRow: true) {
                        mark.buttonStyle(.borderless)
                    }
                }
            } else {
                Text("—")
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .lineLimit(1)
                    .fixedSize(horizontal: true, vertical: false)
            }
        } else {
            HStack(spacing: 4) {
                Text(row.probabilityLabel)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(row.position == 1 ? .blue : .primary)
                    .monospacedDigit()
                    .lineLimit(1)
                    .fixedSize(horizontal: true, vertical: false)
                if let mark = SourceMarkButton(
                    row.sourceMark,
                    number: row.probability,
                    renderedPercent: row.sourceMark?.state == .settled ? nil : row.renderedPercent,
                    subject: row.name,
                    numberSize: 15,
                    compactRow: true,
                    showsTenths: row.probabilityLabel.contains(".")
                ) {
                    mark.buttonStyle(.borderless)
                }
            }
        }
    }
}

// MARK: - 5. Finish Market Details Sheet

struct EventAtlasGolfFinishDetailsSheet11666: View {
    let item: EventAtlasGolfTournament11666.FinishDetailsSheetItem
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            List {
                Section {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(item.golferName)
                            .font(.headline)
                        Text("\(item.finishTitle) · \(item.marketName)")
                            .font(.subheadline)
                            .foregroundStyle(DS.textSecondaryReadable)
                    }
                    .padding(.vertical, 4)
                }

                Section("Readings") {
                    LabeledContent(
                        item.phase == .before ? "Before tournament" : "Pregame",
                        value: item.beforePercent ?? item.beforeMissingText
                    )
                    if item.phase == .recorded {
                        LabeledContent("Recorded estimate", value: item.recordedPercent ?? item.recordedMissingText)
                        if let deltaText = item.deltaText {
                            LabeledContent("Since pregame", value: deltaText)
                        }
                    }
                    if let resultText = item.resultText {
                        LabeledContent("Confirmed result", value: resultText)
                    }
                }

                Section("Recorded time & source") {
                    LabeledContent("Observed", value: item.observedTimestampPT ?? "Timestamp unavailable")
                    LabeledContent("Source", value: item.sourceAttribution ?? "Source unavailable")
                }
            }
            .navigationTitle("\(item.finishTitle) details")
            #if os(iOS)
            .navigationBarTitleDisplayMode(.inline)
            #endif
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
        }
        .presentationDetents([.medium, .large])
    }
}
