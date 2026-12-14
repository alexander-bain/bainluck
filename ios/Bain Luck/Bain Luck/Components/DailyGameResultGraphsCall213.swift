import Charts
import SwiftUI

/// Exact website strings for the Call 213 post-game result graphs (`Points, card by card` and
/// `Chance of winning, card by card`).
nonisolated enum DailyGameResultGraphsCopyCall213 {
    static let pointsTitle = "Points, card by card"
    static let winChanceTitle = "Chance of winning, card by card"
    static let winChanceNote = "Our estimate after each card, from the cards played so far."
    static let pureLuckLabel = "Pure Luck"
}

/// One plotted point along either cumulative points or win-chance history.
nonisolated struct DailyGameResultGraphPointCall213: Identifiable, Equatable, Sendable {
    let id: String
    let cardIndex: Int
    let value: Double
    let seriesName: String
    let isPureLuck: Bool
}

/// Deterministic series builder for Calls 213 and 218, computed directly from the same scoring
/// and Monte Carlo win-chance helpers used by the live bar above the cards (`DailyGameWinChanceA9`).
/// Passing `completedCount` builds the exact "so far" prefix for between-step screens and
/// in-play taps on the scores bar; `nil` builds the full game.
nonisolated struct DailyGameResultGraphsModelCall213: Equatable, Sendable {
    let playerName: String
    let totalCards: Int
    let completedCount: Int
    let perRound: Int
    let roundDividerIndices: [Int]
    let playerPoints: [Int]
    let pureLuckPoints: [Int]
    let topPoints: Int
    let playerWinChancePct: [Double]
    let pureLuckWinChancePct: [Double]

    var playerPointMarks: [DailyGameResultGraphPointCall213] {
        playerPoints.enumerated().map { idx, pts in
            DailyGameResultGraphPointCall213(
                id: "points-player-\(idx)",
                cardIndex: idx,
                value: Double(pts),
                seriesName: playerName,
                isPureLuck: false
            )
        }
    }

    var pureLuckPointMarks: [DailyGameResultGraphPointCall213] {
        pureLuckPoints.enumerated().map { idx, pts in
            DailyGameResultGraphPointCall213(
                id: "points-coin-\(idx)",
                cardIndex: idx,
                value: Double(pts),
                seriesName: DailyGameResultGraphsCopyCall213.pureLuckLabel,
                isPureLuck: true
            )
        }
    }

    var playerWinChanceMarks: [DailyGameResultGraphPointCall213] {
        playerWinChancePct.enumerated().map { idx, pct in
            DailyGameResultGraphPointCall213(
                id: "chance-player-\(idx)",
                cardIndex: idx,
                value: pct,
                seriesName: playerName,
                isPureLuck: false
            )
        }
    }

    var pureLuckWinChanceMarks: [DailyGameResultGraphPointCall213] {
        pureLuckWinChancePct.enumerated().map { idx, pct in
            DailyGameResultGraphPointCall213(
                id: "chance-coin-\(idx)",
                cardIndex: idx,
                value: pct,
                seriesName: DailyGameResultGraphsCopyCall213.pureLuckLabel,
                isPureLuck: true
            )
        }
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

    static func build(
        pack: DailyGamePack12619,
        playerAnswers: [Int?],
        playerName: String = "You",
        coinSliders: [Int?]? = nil,
        completedCount: Int? = nil
    ) -> DailyGameResultGraphsModelCall213 {
        let trimmedName = playerName.trimmingCharacters(in: .whitespacesAndNewlines)
        let resolvedName: String = {
            let fullRange = NSRange(trimmedName.startIndex..<trimmedName.endIndex, in: trimmedName)
            let isGenerated = Self.generatedPlayerNameRegex.firstMatch(in: trimmedName, options: [], range: fullRange) != nil
            if trimmedName.isEmpty || isGenerated {
                return "You"
            }
            return trimmedName
        }()
        let total = pack.cards.count
        let resolvedDone = max(0, min(completedCount ?? total, total))

        let paddedPlayer: [Int?] = (0..<total).map { idx in
            idx < playerAnswers.count ? playerAnswers[idx] : nil
        }
        let coinGuesses: [Int?] = (0..<total).map { idx in
            pureLuckGuess(pack: pack, index: idx, coinSliders: coinSliders)
        }

        let playerEntry = DailyGameWinChanceA9.PlayerEntry(
            name: resolvedName,
            guesses: paddedPlayer,
            from: .here
        )
        let coinEntry = DailyGameWinChanceA9.PlayerEntry(
            name: DailyGameWinChanceA9.coinName,
            guesses: coinGuesses,
            from: .house
        )

        var runningPlayer: [Int] = [0]
        var runningCoin: [Int] = [0]
        runningPlayer.reserveCapacity(resolvedDone + 1)
        runningCoin.reserveCapacity(resolvedDone + 1)

        for idx in 0..<resolvedDone {
            let card = pack.cards[idx]
            let playerCardPts = DailyGameScoring12619.pointsFor(card, guess: paddedPlayer[idx])
            let coinCardPts = DailyGameScoring12619.pointsFor(card, guess: coinGuesses[idx])
            runningPlayer.append((runningPlayer.last ?? 0) + playerCardPts)
            runningCoin.append((runningCoin.last ?? 0) + coinCardPts)
        }

        let topPoints = max(20, runningPlayer.last ?? 0, runningCoin.last ?? 0)

        var dividers: [Int] = []
        if pack.perRound > 0 && total > pack.perRound {
            var mark = pack.perRound
            while mark < total {
                dividers.append(mark)
                mark += pack.perRound
            }
        }

        var playerPct: [Double] = []
        var coinPct: [Double] = []
        playerPct.reserveCapacity(resolvedDone + 1)
        coinPct.reserveCapacity(resolvedDone + 1)

        for step in 0...resolvedDone {
            let chances = DailyGameWinChanceA9.winChances(
                pack: pack,
                entries: [playerEntry, coinEntry],
                upTo: step
            )
            playerPct.append((chances.first ?? 0.5) * 100.0)
            coinPct.append((chances.count > 1 ? chances[1] : 0.5) * 100.0)
        }

        return DailyGameResultGraphsModelCall213(
            playerName: resolvedName,
            totalCards: total,
            completedCount: resolvedDone,
            perRound: pack.perRound,
            roundDividerIndices: dividers,
            playerPoints: runningPlayer,
            pureLuckPoints: runningCoin,
            topPoints: topPoints,
            playerWinChancePct: playerPct,
            pureLuckWinChancePct: coinPct
        )
    }
}

/// Calls 213 & 218 stacked Daily graphs: `Points, card by card` and `Chance of winning, card by card`
/// (supports both full-game results and `completedCount` "so far" views between steps or mid-game).
struct DailyGameResultGraphsViewCall213: View {
    let model: DailyGameResultGraphsModelCall213
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    init(
        pack: DailyGamePack12619,
        playerAnswers: [Int?],
        playerName: String = "You",
        coinSliders: [Int?]? = nil,
        completedCount: Int? = nil
    ) {
        self.model = DailyGameResultGraphsModelCall213.build(
            pack: pack,
            playerAnswers: playerAnswers,
            playerName: playerName,
            coinSliders: coinSliders,
            completedCount: completedCount
        )
    }

    init(model: DailyGameResultGraphsModelCall213) {
        self.model = model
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
        VStack(alignment: .leading, spacing: 14) {
            graphCard(
                title: DailyGameResultGraphsCopyCall213.pointsTitle,
                note: nil,
                playerMarks: model.playerPointMarks,
                pureLuckMarks: model.pureLuckPointMarks,
                yDomain: 0...Double(max(1, model.topPoints)),
                formatYAxis: { "\(Int($0.rounded()))" },
                accessibilityId: "dailyGame.resultPointsGraph"
            )

            graphCard(
                title: DailyGameResultGraphsCopyCall213.winChanceTitle,
                note: DailyGameResultGraphsCopyCall213.winChanceNote,
                playerMarks: model.playerWinChanceMarks,
                pureLuckMarks: model.pureLuckWinChanceMarks,
                yDomain: 0...100,
                formatYAxis: { "\(Int($0.rounded()))%" },
                accessibilityId: "dailyGame.resultWinChanceGraph"
            )
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dailyGame.resultGraphs")
    }

    @ViewBuilder
    private func graphCard(
        title: String,
        note: String?,
        playerMarks: [DailyGameResultGraphPointCall213],
        pureLuckMarks: [DailyGameResultGraphPointCall213],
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

                ForEach(pureLuckMarks) { point in
                    LineMark(
                        x: .value("Card", point.cardIndex),
                        y: .value("Value", point.value),
                        series: .value("Series", point.seriesName)
                    )
                    .foregroundStyle(DS.textSecondaryReadable)
                    .lineStyle(StrokeStyle(lineWidth: 2, dash: [9, 4]))
                    .interpolationMethod(.linear)
                }

                ForEach(playerMarks) { point in
                    LineMark(
                        x: .value("Card", point.cardIndex),
                        y: .value("Value", point.value),
                        series: .value("Series", point.seriesName)
                    )
                    .foregroundStyle(DS.blueReadable)
                    .lineStyle(StrokeStyle(lineWidth: 2.5))
                    .interpolationMethod(.linear)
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
        let playerItem = HStack(spacing: 6) {
            RoundedRectangle(cornerRadius: 1.5, style: .continuous)
                .fill(DS.blueReadable)
                .frame(width: 18, height: 3)
            Text(model.playerName)
                .font(.caption.weight(.semibold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
        }

        let pureLuckItem = HStack(spacing: 6) {
            Path { path in
                path.move(to: CGPoint(x: 0, y: 1.5))
                path.addLine(to: CGPoint(x: 22, y: 1.5))
            }
            .stroke(DS.textSecondaryReadable, style: StrokeStyle(lineWidth: 2, dash: [9, 4]))
            .frame(width: 22, height: 3)
            Text(DailyGameResultGraphsCopyCall213.pureLuckLabel)
                .font(.caption.weight(.medium))
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
        }

        if dynamicTypeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 6) {
                playerItem
                pureLuckItem
            }
        } else {
            HStack(spacing: 14) {
                playerItem
                pureLuckItem
            }
        }
    }
}
