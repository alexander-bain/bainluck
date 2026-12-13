import Charts
import SwiftUI

/// Single plotted point in the end-of-Showdown win-chance chart (#15315 Step 5).
struct ShowdownWinChancePoint15315: Identifiable, Equatable {
    let id: String
    let cardNumber: Int
    let value: Double
    let seriesName: String
    let isPureLuck: Bool
}

/// Series for one Showdown seat across the 10 played cards (#15315 Step 5).
struct ShowdownWinChanceSeries15315: Identifiable, Equatable {
    var id: Int { seatIndex }
    let seatIndex: Int
    let name: String
    let isPureLuck: Bool
    let values: [Double]

    var points: [ShowdownWinChancePoint15315] {
        values.enumerated().map { idx, pct in
            ShowdownWinChancePoint15315(
                id: "seat-\(seatIndex)-card-\(idx + 1)",
                cardNumber: idx + 1,
                value: pct,
                seriesName: name,
                isPureLuck: isPureLuck
            )
        }
    }
}

/// Pure data builder for the end-of-Showdown win-chance chart (#15315 Step 5).
nonisolated struct ShowdownWinChanceChartModel15315: Equatable {
    let cardCount: Int
    let series: [ShowdownWinChanceSeries15315]

    static func build(
        seats: [ShowdownSeat14919],
        history: [[Double]]
    ) -> ShowdownWinChanceChartModel15315? {
        guard !seats.isEmpty else { return nil }
        let perCard = Array(history.dropFirst())
        guard !perCard.isEmpty else { return nil }

        let ordered = ShowdownRules14919.standingsByCards(seats)
        let series: [ShowdownWinChanceSeries15315] = ordered.compactMap { row in
            guard row.seat >= 0 && row.seat < seats.count else { return nil }
            let seat = seats[row.seat]
            let values = perCard.map { snap in
                let raw = row.seat < snap.count ? snap[row.seat] : 0.0
                return min(100.0, max(0.0, raw))
            }
            return ShowdownWinChanceSeries15315(
                seatIndex: row.seat,
                name: seat.name,
                isPureLuck: seat.isLuck,
                values: values
            )
        }
        guard !series.isEmpty else { return nil }
        return ShowdownWinChanceChartModel15315(cardCount: perCard.count, series: series)
    }
}

/// Unsmoothed per-card win-chance line chart rendered on the Showdown final screen (#15315 Step 5).
struct ShowdownWinChanceChart15315: View {
    let model: ShowdownWinChanceChartModel15315

    private static let humanColors: [Color] = [
        DS.emeraldDark,
        DS.purple,
        DS.amber,
        DS.blueReadable,
        DS.danger,
        DS.kalshiGreen,
    ]

    private var xAxisTicks: [Int] {
        let count = model.cardCount
        guard count > 0 else { return [] }
        if count >= 10 {
            return [1, 5, count]
        }
        if count == 1 {
            return [1]
        }
        return [1, count]
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(DailyGameResultGraphsCopyCall213.winChanceTitle)
                .font(.headline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            legendView

            Chart {
                ForEach(model.series) { item in
                    ForEach(item.points) { point in
                        LineMark(
                            x: .value("Card", point.cardNumber),
                            y: .value("Chance", point.value),
                            series: .value("Seat", point.seriesName)
                        )
                        .foregroundStyle(color(for: item))
                        .lineStyle(
                            item.isPureLuck
                                ? StrokeStyle(lineWidth: 2, dash: [9, 4])
                                : StrokeStyle(lineWidth: 2.5)
                        )
                        .interpolationMethod(.linear)
                    }
                }
            }
            .chartXScale(domain: 1...max(2, model.cardCount))
            .chartYScale(domain: 0...100)
            .chartXAxis {
                AxisMarks(values: xAxisTicks) { value in
                    AxisGridLine(stroke: StrokeStyle(lineWidth: 0.5))
                        .foregroundStyle(DS.border)
                    if let card = value.as(Int.self) {
                        AxisValueLabel(
                            anchor: card == model.cardCount
                                ? .topTrailing
                                : (card == 1 ? .topLeading : .top)
                        ) {
                            Text("card \(card)")
                                .font(.caption2.monospacedDigit())
                                .foregroundStyle(DS.textSecondaryReadable)
                                .padding(.top, 2)
                        }
                    }
                }
            }
            .chartYAxis {
                AxisMarks(position: .leading) { value in
                    AxisGridLine(stroke: StrokeStyle(lineWidth: 0.5))
                        .foregroundStyle(DS.border)
                    AxisValueLabel {
                        if let pct = value.as(Double.self) {
                            Text("\(Int(pct.rounded()))%")
                                .font(.caption2.monospacedDigit())
                                .foregroundStyle(DS.textSecondaryReadable)
                        }
                    }
                }
            }
            .padding(.trailing, 4)
            .frame(height: 168)

            Text(DailyGameResultGraphsCopyCall213.winChanceNote)
                .font(.caption)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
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
        .accessibilityIdentifier("showdown14973.endChart")
    }

    private var legendView: some View {
        ShowdownChartLegendFlowLayout(horizontalSpacing: 14, verticalSpacing: 6) {
            ForEach(model.series) { item in
                HStack(spacing: 6) {
                    if item.isPureLuck {
                        Path { path in
                            path.move(to: CGPoint(x: 0, y: 1.5))
                            path.addLine(to: CGPoint(x: 20, y: 1.5))
                        }
                        .stroke(DS.textSecondaryReadable, style: StrokeStyle(lineWidth: 2, dash: [9, 4]))
                        .frame(width: 20, height: 3)
                    } else {
                        RoundedRectangle(cornerRadius: 1.5, style: .continuous)
                            .fill(color(for: item))
                            .frame(width: 18, height: 3)
                    }
                    Text(item.name)
                        .font(.caption.weight(item.isPureLuck ? .medium : .semibold))
                        .foregroundStyle(item.isPureLuck ? DS.textSecondaryReadable : DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    private func color(for item: ShowdownWinChanceSeries15315) -> Color {
        if item.isPureLuck {
            return DS.textSecondaryReadable
        }
        return Self.humanColors[item.seatIndex % Self.humanColors.count]
    }
}

private struct ShowdownChartLegendFlowLayout: Layout {
    let horizontalSpacing: CGFloat
    let verticalSpacing: CGFloat

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let maxWidth = proposal.width ?? .infinity
        var currentX: CGFloat = 0
        var totalHeight: CGFloat = 0
        var lineHeight: CGFloat = 0

        for view in subviews {
            let size = view.sizeThatFits(.unspecified)
            if currentX > 0 && currentX + size.width > maxWidth {
                totalHeight += lineHeight + verticalSpacing
                currentX = 0
                lineHeight = 0
            }
            currentX += size.width + horizontalSpacing
            lineHeight = max(lineHeight, size.height)
        }
        totalHeight += lineHeight
        let resolvedWidth = proposal.width ?? max(0, currentX - horizontalSpacing)
        return CGSize(width: resolvedWidth, height: totalHeight)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var currentX = bounds.minX
        var currentY = bounds.minY
        var lineHeight: CGFloat = 0

        for view in subviews {
            let size = view.sizeThatFits(.unspecified)
            if currentX > bounds.minX && currentX + size.width > bounds.maxX {
                currentY += lineHeight + verticalSpacing
                currentX = bounds.minX
                lineHeight = 0
            }
            view.place(at: CGPoint(x: currentX, y: currentY), proposal: ProposedViewSize(size))
            currentX += size.width + horizontalSpacing
            lineHeight = max(lineHeight, size.height)
        }
    }
}
