import SwiftUI
#if DEBUG && canImport(Bain_Luck) && !BAINLUCK_WIDGET_EXTENSION
@testable import Bain_Luck
#endif

/// #15195 / 846: A: Watch Futures Detail Page (Look A: Pinned/Leading Hero + Contenders, and Settled Result).
/// Extracted as a pure SwiftUI view included in `BainLuckWatch Watch App` and `BainLuckTests`
/// so real 41 mm / 49 mm layout geometry and overlap checks run deterministically.
struct WatchFutureDetailView15195: View {
    let market: WatchFutureDetail12640
    let explicitOutcomeID: Int?
    let storedChosenOutcomeID: Int?
    let wireOutcomeID: Int?
    let now: Date
    var caseWidth: CGFloat = 176
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private var isCompact41mm: Bool { caseWidth <= 184 }

    private var crispLightInk: Color { Color(red: 0.89, green: 0.91, blue: 0.94) }
    private var cardBackground: Color { Color(red: 0.09, green: 0.11, blue: 0.14) }
    private var borderInk: Color { Color(red: 0.23, green: 0.27, blue: 0.33) }
    private var indigoInk: Color { Color(red: 0.51, green: 0.55, blue: 0.97) }
    private var tealInk: Color { Color(red: 0.18, green: 0.83, blue: 0.75) }
    private var settledGreen: Color { Color(red: 0.29, green: 0.87, blue: 0.50) }
    private var settledFill: Color { Color(red: 0.07, green: 0.27, blue: 0.16) }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(market.name)
                .font(.footnote.weight(.semibold))
                .foregroundStyle(crispLightInk)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("watch.pins.selected.future.title")

            if market.isSettled {
                settledContent
            } else {
                openContent
            }
        }
    }

    // MARK: - Open Look A (Chosen/Leader Hero + Top Contenders)

    @ViewBuilder
    private var openContent: some View {
        if let outcome = market.resolvedOutcome(
            chosenOutcomeID: explicitOutcomeID ?? storedChosenOutcomeID,
            wireOutcomeID: wireOutcomeID
        ), let formatted = outcome.formattedProbability {
            let heroShare = shareValue(for: outcome, formatted: formatted)
            let runnerUps = market.runnerUpOutcomes(excluding: outcome.id, limit: 2)

            VStack(alignment: .leading, spacing: 6) {
                Text(outcome.name)
                    .font(.headline.weight(.bold))
                    .foregroundStyle(.white)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("watch.pins.selected.future.outcome")

                Text(formatted.display)
                    .font(
                        dynamicTypeSize.isAccessibilitySize
                            ? .title2.weight(.black)
                            : .system(size: isCompact41mm ? 30 : 34, weight: .black, design: .rounded)
                    )
                    .monospacedDigit()
                    .foregroundStyle(.cyan)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityLabel(spokenProbabilityText(formatted.display))
                    .accessibilityIdentifier("watch.pins.selected.future.probability")

                WatchFutureMeterBar15195(
                    share: heroShare,
                    fillColor: .cyan,
                    trackColor: Color.cyan.opacity(0.22),
                    height: 6
                )
                .accessibilityIdentifier("watch.pins.selected.future.hero-bar")

                freshnessText(for: outcome)
            }
            .padding(10)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                RoundedRectangle(cornerRadius: 14, style: .continuous)
                    .fill(cardBackground)
            )
            .overlay(
                RoundedRectangle(cornerRadius: 14, style: .continuous)
                    .stroke(Color.cyan, lineWidth: 1.5)
            )

            ForEach(Array(runnerUps.enumerated()), id: \.element.id) { index, contender in
                if let contenderFormatted = contender.formattedProbability {
                    let accent = index == 0 ? indigoInk : tealInk
                    let contenderShare = shareValue(for: contender, formatted: contenderFormatted)
                    contenderRow(
                        name: contender.name,
                        percentText: contenderFormatted.display,
                        share: contenderShare,
                        accentColor: accent,
                        index: index
                    )
                }
            }
        }
    }

    private func contenderRow(
        name: String,
        percentText: String,
        share: CGFloat,
        accentColor: Color,
        index: Int
    ) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text(name)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(.white)
                        .lineLimit(1)
                    Spacer(minLength: 4)
                    Text(percentText)
                        .font(.subheadline.weight(.bold).monospacedDigit())
                        .foregroundStyle(.white)
                        .fixedSize(horizontal: true, vertical: false)
                }
                VStack(alignment: .leading, spacing: 2) {
                    Text(name)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(.white)
                        .fixedSize(horizontal: false, vertical: true)
                    Text(percentText)
                        .font(.subheadline.weight(.bold).monospacedDigit())
                        .foregroundStyle(accentColor)
                }
            }

            WatchFutureMeterBar15195(
                share: share,
                fillColor: accentColor,
                trackColor: accentColor.opacity(0.24),
                height: 4
            )
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .fill(cardBackground)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .stroke(borderInk, lineWidth: 1)
        )
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(name), \(spokenProbabilityText(percentText))")
        .accessibilityIdentifier("watch.pins.selected.future.contender.\(index)")
    }

    @ViewBuilder
    private func freshnessText(for outcome: WatchFutureOutcome12640) -> some View {
        if let obs = outcome.effectiveObservedAt ?? market.updatedAt {
            let ageLine: String = {
                if now.timeIntervalSince(obs) > WatchRectangularReading.liveAgeThresholdSeconds {
                    return "As of \(WatchRectangularReading.asOfClock(obs))"
                }
                return WatchRectangularReading.compactAge(observedAt: obs, now: now)
                    ?? "As of \(WatchRectangularReading.asOfClock(obs))"
            }()
            let spokenClock: String = {
                if now.timeIntervalSince(obs) > WatchRectangularReading.liveAgeThresholdSeconds {
                    return "As of \(WatchRectangularReading.asOfClock(obs))"
                }
                return WatchRectangularReading.spokenAge(observedAt: obs, now: now).map { "Observed \($0)" } ?? ageLine
            }()
            Text("Combined chance · \(ageLine)")
                .font(.caption2.weight(.medium))
                .foregroundStyle(crispLightInk)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityLabel("Combined chance, \(spokenClock)")
                .accessibilityIdentifier("watch.pins.selected.future.clock")
        }
    }

    // MARK: - Settled State (Zero Probability Bars)

    @ViewBuilder
    private var settledContent: some View {
        if let winner = market.winningOutcome {
            let totalCount = max(market.outcomes.count, 1)
            let runnerUps = market.runnerUpOutcomes(excluding: winner.id, limit: 2)

            VStack(alignment: .leading, spacing: 5) {
                Text("SETTLED RESULT")
                    .font(.caption2.weight(.bold))
                    .foregroundStyle(settledGreen)

                Text("\(winner.name) · Won")
                    .font(.headline.weight(.bold))
                    .foregroundStyle(.white)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("watch.pins.selected.future.outcome")

                Text("Verified final · All \(totalCount) settled")
                    .font(.caption2.weight(.medium))
                    .foregroundStyle(crispLightInk)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("watch.pins.selected.future.clock")
            }
            .padding(10)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                RoundedRectangle(cornerRadius: 14, style: .continuous)
                    .fill(settledFill)
            )
            .overlay(
                RoundedRectangle(cornerRadius: 14, style: .continuous)
                    .stroke(settledGreen, lineWidth: 1.5)
            )

            ForEach(Array(runnerUps.enumerated()), id: \.element.id) { index, runnerUp in
                ViewThatFits(in: .horizontal) {
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Text(runnerUp.name)
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(.white)
                            .lineLimit(1)
                        Spacer(minLength: 4)
                        Text("Lost")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(crispLightInk)
                            .fixedSize(horizontal: true, vertical: false)
                    }
                    VStack(alignment: .leading, spacing: 2) {
                        Text(runnerUp.name)
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(.white)
                            .fixedSize(horizontal: false, vertical: true)
                        Text("Lost")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(crispLightInk)
                    }
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 8)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .fill(cardBackground)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .stroke(borderInk, lineWidth: 1)
                )
                .accessibilityElement(children: .ignore)
                .accessibilityLabel("\(runnerUp.name), Lost")
                .accessibilityIdentifier("watch.pins.selected.future.settled-runner.\(index)")
            }
        }
    }

    private func shareValue(for outcome: WatchFutureOutcome12640, formatted: WatchPinsPercent12640.Formatted) -> CGFloat {
        if formatted.subOne { return 0.01 }
        if formatted.aboveNinetyNine { return 0.99 }
        if let raw = outcome.probability, raw.isFinite, raw > 0, raw < 1 {
            return CGFloat(raw)
        }
        return CGFloat(formatted.rounded) / 100.0
    }
}

private struct WatchFutureMeterBar15195: View {
    let share: CGFloat
    let fillColor: Color
    let trackColor: Color
    let height: CGFloat

    var body: some View {
        GeometryReader { geo in
            let w = max(1, geo.size.width)
            let clamped = min(max(share, 0.01), 0.99)
            ZStack(alignment: .leading) {
                Capsule()
                    .fill(trackColor)
                    .frame(width: w, height: height)
                Capsule()
                    .fill(fillColor)
                    .frame(width: max(height, w * clamped), height: height)
            }
        }
        .frame(height: height)
    }
}
