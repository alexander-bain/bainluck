import Charts
import SwiftUI

/// Exact website strings for the Call 213 post-game result graphs (`Points, card by card` and
/// `Chance of winning, card by card`).
nonisolated enum DailyGameResultGraphsCopyCall213 {
    static let pointsTitle = "Points, card by card"
    static let winChanceTitle = "Chance of winning, card by card"
    static let winChanceNote = "Our estimate after each card, from the cards played so far."
    static let aloneOnBoardNote = "Nobody else in your group has played yet."
    static let loadingGroupGraphsNote = "Loading group graphs."
    static let pureLuckLabel = "Pure Luck"
}

/// Group-board load state controlling when the result graphs hold a loading seat,
/// draw group lines, and show the alone-in-group line (`#15797`).
nonisolated enum DailyGameResultGraphsGroupState15797: Equatable, Sendable {
    case noGroup
    case loading
    case loaded
    case failed
}

/// One plotted point along either cumulative points or win-chance history.
nonisolated struct DailyGameResultGraphPointCall213: Identifiable, Equatable, Sendable {
    let id: String
    let cardIndex: Int
    let value: Double
    let seriesId: String
    let seriesName: String
    let isPureLuck: Bool
}

/// One named line plotted across both Daily result graphs (`#15797`, matching website `ChartSeries`).
nonisolated struct DailyGameResultGraphSeriesCall213: Identifiable, Equatable, Sendable {
    let id: String
    let name: String
    let colorIndex: Int
    let isPureLuck: Bool
    let isSelf: Bool
    let points: [Int]
    let winChancePct: [Double]

    var pointMarks: [DailyGameResultGraphPointCall213] {
        points.enumerated().map { idx, pts in
            DailyGameResultGraphPointCall213(
                id: "points-\(id)-\(idx)",
                cardIndex: idx,
                value: Double(pts),
                seriesId: id,
                seriesName: name,
                isPureLuck: isPureLuck
            )
        }
    }

    var winChanceMarks: [DailyGameResultGraphPointCall213] {
        winChancePct.enumerated().map { idx, pct in
            DailyGameResultGraphPointCall213(
                id: "chance-\(id)-\(idx)",
                cardIndex: idx,
                value: pct,
                seriesId: id,
                seriesName: name,
                isPureLuck: isPureLuck
            )
        }
    }
}

/// Deterministic series builder for Calls 213 and 218, computed directly from the same scoring
/// and Monte Carlo win-chance helpers used by the live bar above the cards (`DailyGameWinChanceA9`).
/// Passing `completedCount` builds the exact "so far" prefix for between-step screens and
/// in-play taps on the scores bar; `nil` builds the full game.
nonisolated struct DailyGameResultGraphsModelCall213: Equatable, Sendable {
    static let maxChartLines = 8

    let playerName: String
    let totalCards: Int
    let completedCount: Int
    let perRound: Int
    let roundDividerIndices: [Int]
    let groupBoardStatus: DailyGameResultGraphsGroupState15797
    let hasOtherGroupPlayers: Bool
    let coinOn: Bool
    let series: [DailyGameResultGraphSeriesCall213]
    let playerPoints: [Int]
    let pureLuckPoints: [Int]
    let topPoints: Int
    let playerWinChancePct: [Double]
    let pureLuckWinChancePct: [Double]

    var showsAloneInGroupNote: Bool {
        groupBoardStatus == .loaded && !hasOtherGroupPlayers
    }

    var playerPointMarks: [DailyGameResultGraphPointCall213] {
        series.first(where: { $0.isSelf })?.pointMarks ?? []
    }

    var pureLuckPointMarks: [DailyGameResultGraphPointCall213] {
        series.first(where: { $0.isPureLuck })?.pointMarks ?? []
    }

    var playerWinChanceMarks: [DailyGameResultGraphPointCall213] {
        series.first(where: { $0.isSelf })?.winChanceMarks ?? []
    }

    var pureLuckWinChanceMarks: [DailyGameResultGraphPointCall213] {
        series.first(where: { $0.isPureLuck })?.winChanceMarks ?? []
    }

    /// Reads `coinSliders[index]` when valid for a non-tap card, otherwise falls back to the
    /// card's middle guess; delegates tap cards to `DailyGameWinChanceA9.coinGuess`.
    static func pureLuckGuess(
        pack: DailyGamePack12619,
        index: Int,
        coinSliders: [Int?]? = nil
    ) -> Int {
        guard pack.cards.indices.contains(index) else { return 0 }
        let card = pack.cards[index]
        if !DailyGameScoring12619.isTap(card) {
            if let sliders = coinSliders,
               sliders.indices.contains(index),
               let drawn = sliders[index],
               DailyGameScoring12619.isValidGuess(card, guess: drawn) {
                return drawn
            }
            return DailyGameWinChanceA9.coinSliderStartGuess(for: card)
        }
        return DailyGameWinChanceA9.coinGuess(pack: pack, index: index)
    }

    private static let generatedPlayerNameRegex = try! NSRegularExpression(
        pattern: #"^Player\s+\d+$"#,
        options: [.caseInsensitive]
    )

    private static func isGeneratedPlayerName(_ name: String) -> Bool {
        let fullRange = NSRange(name.startIndex..<name.endIndex, in: name)
        return generatedPlayerNameRegex.firstMatch(in: name, options: [], range: fullRange) != nil
    }

    /// Resolves the self line label for both result graphs (`Call 548`, Report `352`).
    /// When local name state is empty (`""` or `"You"`), uses only a verified visible self row
    /// from the loaded active group board matching `selfGroupEntryId`, while preserving explicit
    /// stand-in (`Player XXXX`), blocked, blank, and `"You"` fallbacks.
    static func resolvedSelfDisplayName548(
        playerName: String,
        groupBoardStatus: DailyGameResultGraphsGroupState15797,
        groupEntries: [DailyGameGroupBoardEntry12619],
        selfGroupEntryId: Int?,
        blockedNicknames: Set<String>
    ) -> String {
        let blockedKeys = Set(
            blockedNicknames
                .map { DailyGameBoardBlockedNamesStore15642.normalizedKey(for: $0) }
                .filter { !$0.isEmpty }
        )
        let trimmedName = playerName.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedName.isEmpty && isGeneratedPlayerName(trimmedName) {
            return "You"
        }
        if !trimmedName.isEmpty && trimmedName.caseInsensitiveCompare("you") != .orderedSame {
            let cleanedLocal = DailyGameChallengeLink639A.cleanNickname(trimmedName) ?? trimmedName
            let rawLocalKey = DailyGameBoardBlockedNamesStore15642.normalizedKey(for: trimmedName)
            let cleanLocalKey = DailyGameBoardBlockedNamesStore15642.normalizedKey(for: cleanedLocal)
            if blockedKeys.contains(rawLocalKey) || blockedKeys.contains(cleanLocalKey) {
                return "You"
            }
            return cleanedLocal
        }
        guard groupBoardStatus == .loaded,
              let selfId = selfGroupEntryId,
              selfId > 0,
              let selfRow = groupEntries.first(where: { $0.entryId == selfId }) else {
            return "You"
        }
        let rawNick = selfRow.nickname.trimmingCharacters(in: .whitespacesAndNewlines)
        let cleanNick = DailyGameChallengeLink639A.cleanNickname(rawNick) ?? rawNick
        guard !cleanNick.isEmpty,
              cleanNick.caseInsensitiveCompare("you") != .orderedSame,
              !isGeneratedPlayerName(cleanNick),
              !isGeneratedPlayerName(rawNick) else {
            return "You"
        }
        let rawBlockedKey = DailyGameBoardBlockedNamesStore15642.normalizedKey(for: rawNick)
        let cleanBlockedKey = DailyGameBoardBlockedNamesStore15642.normalizedKey(for: cleanNick)
        if blockedKeys.contains(rawBlockedKey) || blockedKeys.contains(cleanBlockedKey) {
            return "You"
        }
        return cleanNick
    }

    static func build(
        pack: DailyGamePack12619,
        playerAnswers: [Int?],
        playerName: String = "You",
        coinSliders: [Int?]? = nil,
        completedCount: Int? = nil,
        groupEntries: [DailyGameGroupBoardEntry12619] = [],
        selfGroupEntryId: Int? = nil,
        blockedNicknames: Set<String> = [],
        groupBoardStatus: DailyGameResultGraphsGroupState15797 = .noGroup
    ) -> DailyGameResultGraphsModelCall213 {
        let trimmedName = playerName.trimmingCharacters(in: .whitespacesAndNewlines)
        let isSelfGenerated = !trimmedName.isEmpty && Self.isGeneratedPlayerName(trimmedName)
        let resolvedName = resolvedSelfDisplayName548(
            playerName: playerName,
            groupBoardStatus: groupBoardStatus,
            groupEntries: groupEntries,
            selfGroupEntryId: selfGroupEntryId,
            blockedNicknames: blockedNicknames
        )
        let total = pack.cards.count
        let resolvedDone = max(0, min(completedCount ?? total, total))

        let paddedPlayer: [Int?] = (0..<total).map { idx in
            idx < playerAnswers.count ? playerAnswers[idx] : nil
        }
        let coinGuesses: [Int?] = (0..<total).map { idx in
            pureLuckGuess(pack: pack, index: idx, coinSliders: coinSliders)
        }

        struct BoardParticipant {
            let id: String
            let displayName: String
            let entry: DailyGameWinChanceA9.PlayerEntry
            let colorIndex: Int
            let isPureLuck: Bool
            let isSelf: Bool
        }

        let blockedKeys = Set(
            blockedNicknames
                .map { DailyGameBoardBlockedNamesStore15642.normalizedKey(for: $0) }
                .filter { !$0.isEmpty }
        )

        var seenEntryIds: Set<Int> = []
        if let selfGroupEntryId, selfGroupEntryId > 0 {
            seenEntryIds.insert(selfGroupEntryId)
        }
        var seenLowerNames: Set<String> = []
        if !trimmedName.isEmpty && !isSelfGenerated && resolvedName.lowercased() != "you" {
            seenLowerNames.insert(resolvedName.lowercased())
            seenLowerNames.insert(trimmedName.lowercased())
        }

        var people: [BoardParticipant] = [
            BoardParticipant(
                id: "self",
                displayName: resolvedName,
                entry: DailyGameWinChanceA9.PlayerEntry(name: resolvedName, guesses: paddedPlayer, from: .here),
                colorIndex: 0,
                isPureLuck: false,
                isSelf: true
            )
        ]

        struct PeerCandidate {
            let id: String
            let entryId: Int
            let lowerKey: String
            let displayName: String
            let paddedGuesses: [Int?]
        }

        var peerCandidates: [PeerCandidate] = []
        for entry in groupEntries {
            guard entry.answers.contains(where: { $0 != nil }) else { continue }
            if entry.entryId > 0 && seenEntryIds.contains(entry.entryId) { continue }

            let cleanNick = DailyGameChallengeLink639A.cleanNickname(entry.nickname)
                ?? entry.nickname.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !cleanNick.isEmpty else { continue }

            // Call 370: never draw a blocked board name on any graph.
            let rawBlockedKey = DailyGameBoardBlockedNamesStore15642.normalizedKey(for: entry.nickname)
            let cleanBlockedKey = DailyGameBoardBlockedNamesStore15642.normalizedKey(for: cleanNick)
            if blockedKeys.contains(rawBlockedKey) || blockedKeys.contains(cleanBlockedKey) {
                continue
            }

            if selfGroupEntryId == nil && !trimmedName.isEmpty && cleanNick.caseInsensitiveCompare(trimmedName) == .orderedSame {
                continue
            }
            let lowerKey = cleanNick.lowercased()
            // #16927: when the server gave this row a unique entryId, keep distinct players
            // who share a display name instead of dropping them via name-only deduplication.
            if entry.entryId <= 0 && seenLowerNames.contains(lowerKey) {
                continue
            }
            if entry.entryId > 0 {
                seenEntryIds.insert(entry.entryId)
            }
            seenLowerNames.insert(lowerKey)

            // Mask any unrevealed answers past `resolvedDone` so partial graphs cannot leak
            // later results through downstream scoring or win-chance math.
            let paddedFriend: [Int?] = (0..<total).map { idx in
                idx < resolvedDone && idx < entry.answers.count ? entry.answers[idx] : nil
            }
            peerCandidates.append(
                PeerCandidate(
                    id: "board-\(entry.entryId > 0 ? String(entry.entryId) : lowerKey)",
                    entryId: entry.entryId,
                    lowerKey: lowerKey,
                    displayName: cleanNick,
                    paddedGuesses: paddedFriend
                )
            )
        }

        // #16927: order peers canonically by stable identity (entryId, then lowercased name)
        // before assigning colors or breaking prefix ties so partial-progress legend order,
        // colors, and the 8-line cap are strictly independent of final standings and input order.
        peerCandidates.sort { a, b in
            let aHasId = a.entryId > 0
            let bHasId = b.entryId > 0
            if aHasId != bHasId { return aHasId }
            if aHasId && a.entryId != b.entryId { return a.entryId < b.entryId }
            if a.lowerKey != b.lowerKey { return a.lowerKey < b.lowerKey }
            return a.id < b.id
        }

        for peer in peerCandidates {
            people.append(
                BoardParticipant(
                    id: peer.id,
                    displayName: peer.displayName,
                    entry: DailyGameWinChanceA9.PlayerEntry(name: peer.displayName, guesses: peer.paddedGuesses, from: .server),
                    colorIndex: people.count,
                    isPureLuck: false,
                    isSelf: false
                )
            )
        }

        let hasOtherGroupPlayers = people.count > 1
        // Match website `coinOn = people.length <= 2` rule (`ChanceGame.tsx`).
        let coinOn = people.count <= 2
        var board = people
        if coinOn {
            board.append(
                BoardParticipant(
                    id: "pure-luck",
                    displayName: DailyGameResultGraphsCopyCall213.pureLuckLabel,
                    entry: DailyGameWinChanceA9.PlayerEntry(
                        name: DailyGameWinChanceA9.coinName,
                        guesses: coinGuesses,
                        from: .house
                    ),
                    colorIndex: -1,
                    isPureLuck: true,
                    isSelf: false
                )
            )
        }

        var runningPointsByBoardIdx: [[Int]] = []
        runningPointsByBoardIdx.reserveCapacity(board.count)
        for participant in board {
            var running: [Int] = [0]
            running.reserveCapacity(resolvedDone + 1)
            for idx in 0..<resolvedDone {
                let card = pack.cards[idx]
                let pts = DailyGameScoring12619.pointsFor(card, guess: participant.entry.guesses[idx])
                running.append((running.last ?? 0) + pts)
            }
            runningPointsByBoardIdx.append(running)
        }

        // Sort by visible-prefix points at `resolvedDone` descending; break ties deterministically
        // with self first, Pure Luck last, and peers in canonical identity order (never by
        // input array / final standings order).
        let chartedBoardIndices = board.indices
            .sorted { a, b in
                let ptsA = runningPointsByBoardIdx[a].last ?? 0
                let ptsB = runningPointsByBoardIdx[b].last ?? 0
                if ptsA != ptsB { return ptsA > ptsB }
                let pA = board[a]
                let pB = board[b]
                if pA.isSelf != pB.isSelf { return pA.isSelf }
                if pA.isPureLuck != pB.isPureLuck { return !pA.isPureLuck }
                return a < b
            }
            .prefix(maxChartLines)

        let topPoints = max(
            20,
            chartedBoardIndices.map { runningPointsByBoardIdx[$0].last ?? 0 }.max() ?? 0
        )

        var dividers: [Int] = []
        if pack.perRound > 0 && total > pack.perRound {
            var mark = pack.perRound
            while mark < total {
                dividers.append(mark)
                mark += pack.perRound
            }
        }

        let entriesForChance = board.map(\.entry)
        var winChanceByBoardIdx: [[Double]] = Array(repeating: [], count: board.count)
        for idx in board.indices {
            winChanceByBoardIdx[idx].reserveCapacity(resolvedDone + 1)
        }
        for step in 0...resolvedDone {
            let chances = DailyGameWinChanceA9.winChances(
                pack: pack,
                entries: entriesForChance,
                upTo: step
            )
            for boardIdx in board.indices {
                let pct = (boardIdx < chances.count ? chances[boardIdx] : 0.0) * 100.0
                winChanceByBoardIdx[boardIdx].append(pct)
            }
        }

        let builtSeries: [DailyGameResultGraphSeriesCall213] = chartedBoardIndices.map { boardIdx in
            let p = board[boardIdx]
            return DailyGameResultGraphSeriesCall213(
                id: p.id,
                name: p.displayName,
                colorIndex: p.colorIndex,
                isPureLuck: p.isPureLuck,
                isSelf: p.isSelf,
                points: runningPointsByBoardIdx[boardIdx],
                winChancePct: winChanceByBoardIdx[boardIdx]
            )
        }

        let selfSeries = builtSeries.first(where: { $0.isSelf })
        let coinSeries = builtSeries.first(where: { $0.isPureLuck })

        return DailyGameResultGraphsModelCall213(
            playerName: resolvedName,
            totalCards: total,
            completedCount: resolvedDone,
            perRound: pack.perRound,
            roundDividerIndices: dividers,
            groupBoardStatus: groupBoardStatus,
            hasOtherGroupPlayers: hasOtherGroupPlayers,
            coinOn: coinOn,
            series: builtSeries,
            playerPoints: selfSeries?.points ?? runningPointsByBoardIdx[0],
            pureLuckPoints: coinSeries?.points ?? [],
            topPoints: topPoints,
            playerWinChancePct: selfSeries?.winChancePct ?? winChanceByBoardIdx[0],
            pureLuckWinChancePct: coinSeries?.winChancePct ?? []
        )
    }
}

/// Calls 213 & 218 stacked Daily graphs: `Points, card by card` and `Chance of winning, card by card`
/// (supports both full-game results and `completedCount` "so far" views between steps or mid-game).
struct DailyGameResultGraphsViewCall213: View {
    let model: DailyGameResultGraphsModelCall213
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private static let seriesPalette: [Color] = [
        DS.blueReadable,
        DS.greenReadable,
        DS.purple,
        DS.amber,
        DS.danger,
        Color.teal,
        Color.pink,
        Color.orange,
    ]

    init(
        pack: DailyGamePack12619,
        playerAnswers: [Int?],
        playerName: String = "You",
        coinSliders: [Int?]? = nil,
        completedCount: Int? = nil,
        groupEntries: [DailyGameGroupBoardEntry12619] = [],
        selfGroupEntryId: Int? = nil,
        blockedNicknames: Set<String> = [],
        groupBoardStatus: DailyGameResultGraphsGroupState15797 = .noGroup
    ) {
        self.model = DailyGameResultGraphsModelCall213.build(
            pack: pack,
            playerAnswers: playerAnswers,
            playerName: playerName,
            coinSliders: coinSliders,
            completedCount: completedCount,
            groupEntries: groupEntries,
            selfGroupEntryId: selfGroupEntryId,
            blockedNicknames: blockedNicknames,
            groupBoardStatus: groupBoardStatus
        )
    }

    init(model: DailyGameResultGraphsModelCall213) {
        self.model = model
    }

    private func color(for s: DailyGameResultGraphSeriesCall213) -> Color {
        if s.isPureLuck { return DS.textSecondaryReadable }
        let idx = max(0, s.colorIndex)
        return Self.seriesPalette[idx % Self.seriesPalette.count]
    }

    private var groupSeatHeight: CGFloat {
        if dynamicTypeSize.isAccessibilitySize {
            return 960
        }
        if dynamicTypeSize >= .xxLarge {
            return 720
        }
        return 620
    }

    private var xAxisTicks: [Int] {
        var ticks = [0]
        ticks.append(contentsOf: model.roundDividerIndices)
        if model.totalCards > 0 && !ticks.contains(model.totalCards) {
            ticks.append(model.totalCards)
        }
        return ticks
    }

    var body: some View {
        Group {
            if model.groupBoardStatus == .noGroup {
                graphsContent
            } else {
                ZStack(alignment: .top) {
                    if model.groupBoardStatus == .loading {
                        groupLoadingSeat
                    } else {
                        graphsContent
                    }
                }
                .frame(height: groupSeatHeight, alignment: .top)
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dailyGame.resultGraphs")
    }

    private var graphsContent: some View {
        VStack(alignment: .leading, spacing: 14) {
            graphCard(
                title: DailyGameResultGraphsCopyCall213.pointsTitle,
                note: nil,
                marksKeyPath: \.pointMarks,
                yDomain: 0...Double(max(1, model.topPoints)),
                formatYAxis: { "\(Int($0.rounded()))" },
                accessibilityId: "dailyGame.resultPointsGraph"
            )

            graphCard(
                title: DailyGameResultGraphsCopyCall213.winChanceTitle,
                note: DailyGameResultGraphsCopyCall213.winChanceNote,
                marksKeyPath: \.winChanceMarks,
                yDomain: 0...100,
                formatYAxis: { "\(Int($0.rounded()))%" },
                accessibilityId: "dailyGame.resultWinChanceGraph"
            )

            if model.showsAloneInGroupNote {
                Text(DailyGameResultGraphsCopyCall213.aloneOnBoardNote)
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("dailyGame.resultGraphs.aloneNote")
            }
        }
    }

    private var groupLoadingSeat: some View {
        VStack(spacing: 10) {
            Spacer()
            ProgressView()
            Text(DailyGameResultGraphsCopyCall213.loadingGroupGraphsNote)
                .font(.caption)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
            Spacer()
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("dailyGame.resultGraphs.loading")
    }

    @ViewBuilder
    private func graphCard(
        title: String,
        note: String?,
        marksKeyPath: KeyPath<DailyGameResultGraphSeriesCall213, [DailyGameResultGraphPointCall213]>,
        yDomain: ClosedRange<Double>,
        formatYAxis: @escaping (Double) -> String,
        accessibilityId: String
    ) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(title)
                .font(.headline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            legendRow

            Chart {
                ForEach(model.roundDividerIndices, id: \.self) { divider in
                    RuleMark(x: .value("Round", divider))
                        .foregroundStyle(DS.border)
                        .lineStyle(StrokeStyle(lineWidth: 1))
                }

                ForEach(model.series) { lineSeries in
                    let lineColor = color(for: lineSeries)
                    ForEach(lineSeries[keyPath: marksKeyPath]) { point in
                        LineMark(
                            x: .value("Card", point.cardIndex),
                            y: .value("Value", point.value),
                            series: .value("Series", point.seriesId)
                        )
                        .foregroundStyle(lineColor)
                        .lineStyle(
                            lineSeries.isPureLuck
                                ? StrokeStyle(lineWidth: 2, dash: [9, 4])
                                : StrokeStyle(lineWidth: lineSeries.isSelf ? 2.5 : 2.0)
                        )
                        .interpolationMethod(.linear)
                    }
                }
            }
            .chartXScale(domain: 0...max(1, model.totalCards))
            .chartYScale(domain: yDomain)
            .chartXAxis {
                AxisMarks(values: xAxisTicks) { value in
                    AxisGridLine(stroke: StrokeStyle(lineWidth: 0.5))
                        .foregroundStyle(DS.border)
                    AxisValueLabel {
                        if let intVal = value.as(Int.self) {
                            Text("\(intVal)")
                                .font(.caption2.monospacedDigit())
                                .foregroundStyle(DS.textSecondaryReadable)
                        }
                    }
                }
            }
            .chartYAxis {
                AxisMarks(position: .leading) { value in
                    AxisGridLine(stroke: StrokeStyle(lineWidth: 0.5))
                        .foregroundStyle(DS.border)
                    AxisValueLabel {
                        if let doubleVal = value.as(Double.self) {
                            Text(formatYAxis(doubleVal))
                                .font(.caption2.monospacedDigit())
                                .foregroundStyle(DS.textSecondaryReadable)
                        }
                    }
                }
            }
            .frame(height: 156)

            if let note {
                Text(note)
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier(accessibilityId)
    }

    @ViewBuilder
    private var legendRow: some View {
        FlowLayout(spacing: 12) {
            ForEach(model.series) { item in
                HStack(spacing: 6) {
                    if item.isPureLuck {
                        Path { path in
                            path.move(to: CGPoint(x: 0, y: 1.5))
                            path.addLine(to: CGPoint(x: 22, y: 1.5))
                        }
                        .stroke(DS.textSecondaryReadable, style: StrokeStyle(lineWidth: 2, dash: [9, 4]))
                        .frame(width: 22, height: 3)
                    } else {
                        RoundedRectangle(cornerRadius: 1.5, style: .continuous)
                            .fill(color(for: item))
                            .frame(width: 18, height: 3)
                    }
                    Text(item.name)
                        .font(item.isPureLuck ? .caption.weight(.medium) : .caption.weight(.semibold))
                        .foregroundStyle(item.isPureLuck ? DS.textSecondaryReadable : DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("dailyGame.resultGraphs.legend")
    }
}
