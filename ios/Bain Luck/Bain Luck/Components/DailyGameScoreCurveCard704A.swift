import Charts
import SwiftUI

nonisolated enum DailyGameScoreCurveCopy704A {
    static func percentileSentence(
        beatPercent: Int,
        beatByCount: Int,
        source: String,
        randomGamesCount: Int
    ) -> String {
        if source == "players" {
            let clamped = max(0, min(100, beatPercent))
            return "You beat \(clamped)% of today's players"
        }
        let us = Locale(identifier: "en_US")
        let formattedRandom = max(1, randomGamesCount).formatted(.number.locale(us))
        let prefix = "Pure Luck played today's game \(formattedRandom) times."
        if beatByCount <= 0 {
            return "\(prefix) It never beat your score."
        }
        if beatByCount == 1 {
            return "\(prefix) It beat your score once."
        }
        let formattedBeats = beatByCount.formatted(.number.locale(us))
        return "\(prefix) It beat your score \(formattedBeats) times."
    }

    static func markerLabel(playerScore: Int) -> String {
        "You · \(playerScore)"
    }

    static let noScoresCurveMessage = "No score curve yet. No saved scores to chart."
    static let missingDataCurveMessage = "No score curve yet. Saved totals aren't ready."
    static let failedLoadCurveMessage = "Score curve didn't load. Retry the board below."
}

nonisolated struct DailyGameScoreCurveBinPoint704A: Identifiable, Equatable, Sendable {
    let x: Double
    let count: Double

    var id: Double { x }
}

nonisolated struct DailyGameScoreCurveModel704A: Equatable, Sendable {
    let source: String
    let randomGamesCount: Int
    let playerCount: Int
    let playerScore: Int
    let beatPercent: Int
    let strictlyAboveCount: Int
    let xMin: Int
    let xMax: Int
    let bins: [DailyGameScoreCurveBinPoint704A]
    let playerY: Double
    let yMax: Double
    let sentence: String
    let markerLabel: String

    static func build(
        scoreCurve: DailyGamePublicBoardScoreCurve12619?,
        playerScore: Int,
        possibleTopScore: Int? = nil,
        excludedOwnScore: Int? = nil
    ) -> DailyGameScoreCurveModel704A? {
        guard let scoreCurve else { return nil }
        let activeCounts = scoreCurve.source == "players"
            ? scoreCurve.parsedPlayerCounts
            : scoreCurve.parsedRandomCounts
        return build(
            source: scoreCurve.source,
            counts: activeCounts,
            randomGamesCount: scoreCurve.randomGamesCount,
            playerCount: scoreCurve.playerCount,
            playerScore: playerScore,
            possibleTopScore: possibleTopScore,
            excludedOwnScore: excludedOwnScore
        )
    }

    static func build(
        source: String,
        counts: [Int: Int],
        randomGamesCount: Int,
        playerCount: Int,
        playerScore: Int,
        possibleTopScore: Int? = nil,
        excludedOwnScore: Int? = nil
    ) -> DailyGameScoreCurveModel704A? {
        let positive = counts.filter { $0.value > 0 }
        let totalCount = positive.values.reduce(0, +)
        guard totalCount > 0 else { return nil }

        // From 30 players on, subtract the player's own game when the board reply names their
        // entry so the best of 30 reads 100% rather than 96%.
        var percentileCounts = positive
        if source == "players",
           let ownScore = excludedOwnScore,
           let ownCount = percentileCounts[ownScore],
           ownCount > 0 {
            if ownCount == 1 {
                percentileCounts.removeValue(forKey: ownScore)
            } else {
                percentileCounts[ownScore] = ownCount - 1
            }
        }
        let percentileTotal = percentileCounts.values.reduce(0, +)
        guard percentileTotal > 0 else { return nil }

        // Call 224: exact share strictly below playerScore, rounded down (floor). Tie is not a beat;
        // never reads 100% unless every other score is strictly lower.
        let strictlyBelow = percentileCounts.reduce(0) { sum, item in
            sum + (item.key < playerScore ? item.value : 0)
        }
        // Ruling 715: A (#15176) — strictly higher count for Pure Luck's 10,000 games (tie is not a beat).
        let strictlyAbove = percentileCounts.reduce(0) { sum, item in
            sum + (item.key > playerScore ? item.value : 0)
        }
        let beatPercent = max(0, min(100, (strictlyBelow * 100) / percentileTotal))

        let observedMin = positive.keys.min() ?? 0
        let observedMax = positive.keys.max() ?? 100
        let rawTop = max(observedMax, playerScore, possibleTopScore ?? 0)
        let xMin = max(0, (min(observedMin, playerScore) / 10) * 10)
        let xMax = max(xMin + 20, ((rawTop + 9) / 10) * 10)

        let bucketWidth = 10
        var bucketStarts: [Int] = []
        var cursor = xMin
        while cursor < xMax {
            bucketStarts.append(cursor)
            cursor += bucketWidth
        }

        var bucketCounts = Array(repeating: 0, count: bucketStarts.count)
        for (score, count) in positive {
            let clampedOffset = max(0, min(xMax - xMin - 1, score - xMin))
            let idx = min(bucketStarts.count - 1, clampedOffset / bucketWidth)
            bucketCounts[idx] += count
        }

        var rawBins: [DailyGameScoreCurveBinPoint704A] = [
            DailyGameScoreCurveBinPoint704A(x: Double(xMin), count: 0)
        ]
        rawBins.reserveCapacity(bucketStarts.count + 2)
        for (idx, start) in bucketStarts.enumerated() {
            let midpoint = Double(start) + Double(bucketWidth) / 2.0
            rawBins.append(DailyGameScoreCurveBinPoint704A(x: midpoint, count: Double(bucketCounts[idx])))
        }
        rawBins.append(DailyGameScoreCurveBinPoint704A(x: Double(xMax), count: 0))

        let playerX = Double(max(xMin, min(xMax, playerScore)))
        let playerY = Self.interpolateY(at: playerX, in: rawBins)
        let peakY = max(rawBins.map(\.count).max() ?? 1.0, playerY, 1.0)

        let effectiveRandomTotal = max(totalCount, randomGamesCount)
        let sentence = DailyGameScoreCurveCopy704A.percentileSentence(
            beatPercent: beatPercent,
            beatByCount: strictlyAbove,
            source: source,
            randomGamesCount: effectiveRandomTotal
        )

        return DailyGameScoreCurveModel704A(
            source: source,
            randomGamesCount: effectiveRandomTotal,
            playerCount: playerCount,
            playerScore: playerScore,
            beatPercent: beatPercent,
            strictlyAboveCount: strictlyAbove,
            xMin: xMin,
            xMax: xMax,
            bins: rawBins,
            playerY: playerY,
            yMax: peakY * 1.14,
            sentence: sentence,
            markerLabel: DailyGameScoreCurveCopy704A.markerLabel(playerScore: playerScore)
        )
    }

    static func interpolateY(at x: Double, in bins: [DailyGameScoreCurveBinPoint704A]) -> Double {
        guard let first = bins.first else { return 0 }
        if x <= first.x { return first.count }
        for idx in 1..<bins.count {
            let a = bins[idx - 1]
            let b = bins[idx]
            if x <= b.x {
                let dx = b.x - a.x
                guard dx > 0 else { return b.count }
                let t = (x - a.x) / dx
                return a.count + t * (b.count - a.count)
            }
        }
        return bins.last?.count ?? 0
    }
}

struct DailyGameScoreCurveCard704A: View {
    let model: DailyGameScoreCurveModel704A

    private var xTicks: [Int] {
        let mid = (model.xMin + model.xMax) / 2
        if mid == model.xMin || mid == model.xMax {
            return [model.xMin, model.xMax]
        }
        return [model.xMin, mid, model.xMax]
    }

    private var markerAlignment: Alignment {
        let span = max(1.0, Double(model.xMax - model.xMin))
        let fraction = (Double(model.playerScore) - Double(model.xMin)) / span
        if fraction <= 0.18 { return .leading }
        if fraction >= 0.82 { return .trailing }
        return .center
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(model.sentence)
                .font(.headline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("dailyGame.scoreCurveSentence")

            Chart {
                ForEach(model.bins) { pt in
                    AreaMark(
                        x: .value("Score", pt.x),
                        y: .value("Count", pt.count)
                    )
                    .foregroundStyle(
                        LinearGradient(
                            colors: [
                                DS.blueReadable.opacity(0.22),
                                DS.blueReadable.opacity(0.03),
                            ],
                            startPoint: .top,
                            endPoint: .bottom
                        )
                    )
                    .interpolationMethod(.linear)

                    LineMark(
                        x: .value("Score", pt.x),
                        y: .value("Count", pt.count)
                    )
                    .foregroundStyle(DS.blueReadable.opacity(0.9))
                    .lineStyle(StrokeStyle(lineWidth: 2))
                    .interpolationMethod(.linear)
                }

                RuleMark(
                    x: .value("Your score", Double(model.playerScore)),
                    yStart: .value("Baseline", 0),
                    yEnd: .value("Curve", model.playerY)
                )
                .foregroundStyle(DS.blueReadable)
                .lineStyle(StrokeStyle(lineWidth: 2))

                PointMark(
                    x: .value("Your score", Double(model.playerScore)),
                    y: .value("Curve", model.playerY)
                )
                .symbolSize(72)
                .foregroundStyle(DS.blueReadable)
                .annotation(
                    position: .top,
                    alignment: markerAlignment,
                    spacing: 6,
                    overflowResolution: .init(x: .fit(to: .chart), y: .fit(to: .chart))
                ) {
                    Text(model.markerLabel)
                        .font(.caption.weight(.bold).monospacedDigit())
                        .foregroundStyle(Color.white)
                        .padding(.horizontal, 9)
                        .padding(.vertical, 3.5)
                        .background(DS.blueReadable)
                        .clipShape(Capsule())
                        .accessibilityIdentifier("dailyGame.scoreCurveMarkerLabel")
                }
            }
            .chartXScale(domain: Double(model.xMin)...Double(model.xMax))
            .chartYScale(domain: 0...max(1.0, model.yMax))
            .chartYAxis(.hidden)
            .chartXAxis {
                AxisMarks(values: xTicks) { _ in
                    AxisGridLine(stroke: StrokeStyle(lineWidth: 0.5))
                        .foregroundStyle(DS.border)
                }
            }
            .frame(height: 100)
            .accessibilityValue(model.markerLabel)

            if xTicks.count == 3 {
                HStack(spacing: 8) {
                    Text("\(xTicks[0])")
                        .font(.caption2.weight(.semibold).monospacedDigit())
                        .foregroundStyle(DS.textPrimary)
                    Spacer(minLength: 8)
                    Text("\(xTicks[1])")
                        .font(.caption2.weight(.semibold).monospacedDigit())
                        .foregroundStyle(DS.textPrimary)
                    Spacer(minLength: 8)
                    Text("\(xTicks[2])")
                        .font(.caption2.weight(.semibold).monospacedDigit())
                        .foregroundStyle(DS.textPrimary)
                }
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("dailyGame.scoreCurveXAxisLabels")
            } else {
                HStack(spacing: 8) {
                    ForEach(xTicks, id: \.self) { tick in
                        Text("\(tick)")
                            .font(.caption2.weight(.semibold).monospacedDigit())
                            .foregroundStyle(DS.textPrimary)
                        if tick != xTicks.last {
                            Spacer(minLength: 8)
                        }
                    }
                }
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("dailyGame.scoreCurveXAxisLabels")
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
        .accessibilityIdentifier("dailyGame.scoreCurveCard")
    }
}

/// Holds the vertical space of `DailyGameScoreCurveCard704A` while `GET /api/guess/board`
/// is loading so views below the score summary do not jump when the curve arrives.
/// Collapses immediately if the loaded board has no curve or the request fails.
struct DailyGameScoreCurvePlaceholderCard704A: View {
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            ZStack(alignment: .leading) {
                Text("Pure Luck played today's game 10,000 times. It beat your score 6,212 times.")
                    .font(.headline.weight(.bold))
                    .fixedSize(horizontal: false, vertical: true)
                    .hidden()
                    .accessibilityHidden(true)

                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .fill(DS.surface)
                    .frame(width: 210, height: 14)
            }

            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(DS.surface)
                .frame(maxWidth: .infinity)
                .frame(height: 100)

            ZStack(alignment: .leading) {
                Text("0")
                    .font(.caption2.weight(.semibold).monospacedDigit())
                    .hidden()
                    .accessibilityHidden(true)

                HStack(spacing: 8) {
                    RoundedRectangle(cornerRadius: 3, style: .continuous)
                        .fill(DS.surface)
                        .frame(width: 18, height: 8)
                    Spacer(minLength: 8)
                    RoundedRectangle(cornerRadius: 3, style: .continuous)
                        .fill(DS.surface)
                        .frame(width: 22, height: 8)
                    Spacer(minLength: 8)
                    RoundedRectangle(cornerRadius: 3, style: .continuous)
                        .fill(DS.surface)
                        .frame(width: 26, height: 8)
                }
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
        .accessibilityElement(children: .ignore)
        .accessibilityHidden(true)
    }
}

/// Compact explanation shown in expanded `More details` when the score curve cannot render
/// because no scores are saved, score totals are unavailable, or the public board failed to load
/// (`#16138`, Call 474). Reuses `DailyGamePublicBoardCard12619`'s existing retry button below.
struct DailyGameScoreCurveNoticeCard704A: View {
    let message: String

    var body: some View {
        Text(message)
            .font(.footnote.weight(.medium))
            .foregroundStyle(DS.textPrimary)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 12)
            .padding(.vertical, 10)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(DS.cardBg)
            .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 14, style: .continuous)
                    .stroke(DS.border, lineWidth: 1)
            )
            .accessibilityIdentifier("dailyGame.scoreCurveNotice")
    }
}
