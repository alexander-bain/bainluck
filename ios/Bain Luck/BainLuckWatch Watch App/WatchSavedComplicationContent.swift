import SwiftUI
import WidgetKit
#if DEBUG && canImport(Bain_Luck) && !BAINLUCK_WIDGET_EXTENSION
@testable import Bain_Luck
#endif

/// Selected-game and saved-market complication views (`#4933`, `#13430`):
/// circular and corner slots follow the iPhone small Lock Screen rules (`LockScreenSmallSlotFit13430`),
/// falling back to the bookmark launcher only when no fresh reading exists.
struct WatchSavedComplicationContent: View {
    let snapshot: WatchComplicationSnapshot?
    var now: Date = Date()
    @Environment(\.widgetRenderingMode) private var renderingMode

    private var accentColor: Color { renderingMode == .fullColor ? .cyan : .primary }
    private var settledColor: Color { renderingMode == .fullColor ? Color(red: 0.29, green: 0.87, blue: 0.50) : .primary }

    var body: some View {
        if let snapshot, let reading = snapshot.validatedRectangularReading(now: now) {
            Group {
                if reading.kind == .futureSettled {
                    settledFutureComplicationCard(reading)
                } else if reading.kind == .futureForecast {
                    futureLookBComplicationCard(reading, facts: snapshot.futureFacts)
                } else {
                    ViewThatFits(in: [.horizontal, .vertical]) {
                        readingCard(reading, preferCompact: false)
                        readingCard(reading, preferCompact: true)
                        wrappingFallbackCard(reading)
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(reading.accessibilityDescription(at: now))
            .accessibilityIdentifier("watch.complication.rectangular.reading")
        } else {
            HStack(spacing: 8) {
                Image(systemName: "bookmark").font(.title2)
                VStack(alignment: .leading) {
                    Text("Your game").font(.headline)
                    Text("Open Bain Luck").font(.caption)
                }
            }
            .accessibilityElement(children: .combine)
            .accessibilityLabel("Open your selected game in Bain Luck, or choose a game")
            .accessibilityIdentifier("watch.complication.fallback")
        }
    }

    private func readingCard(_ reading: WatchRectangularReading, preferCompact: Bool) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(reading.headerLine(preferCompact: preferCompact))
                .font(HeadlineStyleTable199.headers(.wristTile, scaledSize: 11))
                .foregroundStyle(.secondary)
                .lineLimit(1)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("watch.complication.rectangular.header")
            Text(reading.primaryLine(preferCompact: preferCompact, at: now))
                .font(HeadlineStyleTable199.secondNumbers(.wristTile, prominent: true, scaledSize: 14))
                .foregroundStyle(
                    (reading.kind == .liveForecast || reading.kind == .scheduledForecast || reading.kind == .futureForecast)
                        ? accentColor : .primary
                )
                .monospacedDigit()
                .lineLimit(preferCompact || reading.kind == .futureForecast ? 1 : 2)
                .minimumScaleFactor(reading.kind == .futureForecast ? 1.0 : 0.85)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("watch.complication.rectangular.primary")
            Text(reading.metadataLine(at: now))
                .font(HeadlineStyleTable199.quietText(.wristTile))
                .foregroundStyle(.secondary)
                .lineLimit(1)
                .minimumScaleFactor(reading.kind == .futureForecast ? 1.0 : 0.85)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("watch.complication.rectangular.metadata")
        }
    }

    /// #15195 / 846: B: Rectangular complication Look B:
    /// market header + age, chosen/leader outcome beside Watch-game-detail-sized percent,
    /// proportional meter bar, and compact "Next:" runner-up line that yields cleanly at 41mm.
    private func futureLookBComplicationCard(
        _ reading: WatchRectangularReading,
        facts: WatchFutureComplicationFacts15195?
    ) -> some View {
        GeometryReader { geo in
            let h = max(geo.size.height, 56)
            let pctSize = min(28, max(21, (h * 0.36).rounded()))
            let headerSize = min(11, max(9.5, (h * 0.145).rounded()))
            let nameSize = min(15, max(12.5, (h * 0.195).rounded()))
            let subSize = min(10.5, max(9.0, (h * 0.135).rounded()))
            let barH: CGFloat = h >= 70 ? 5 : 4
            let stackSpacing: CGFloat = h >= 70 ? 2 : 1
            let pctText = reading.formattedHomePercent ?? ""
            let share: CGFloat = {
                if reading.subOnePercent == true { return 0.01 }
                if reading.aboveNinetyNinePercent == true { return 0.99 }
                return CGFloat(min(max(reading.homePercent ?? 0, 1), 99)) / 100.0
            }()

            VStack(alignment: .leading, spacing: stackSpacing) {
                HStack(alignment: .firstTextBaseline, spacing: 4) {
                    ViewThatFits(in: .horizontal) {
                        Text(reading.headerLine(preferCompact: false))
                            .font(.system(size: headerSize, weight: .semibold))
                            .lineLimit(1)
                        Text(reading.headerLine(preferCompact: true))
                            .font(.system(size: headerSize, weight: .semibold))
                            .lineLimit(1)
                        Text(WatchRectangularReading.compactFutureHeader(reading.homeName, limit: 15))
                            .font(.system(size: headerSize, weight: .semibold))
                            .lineLimit(1)
                            .minimumScaleFactor(0.85)
                    }
                    .foregroundStyle(Color.white.opacity(0.88))
                    .accessibilityIdentifier("watch.complication.rectangular.header")

                    Spacer(minLength: 4)

                    Text(reading.metadataLine(at: now))
                        .font(.system(size: max(8.5, subSize - 0.5), weight: .medium).monospacedDigit())
                        .foregroundStyle(Color.white.opacity(0.82))
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                        .layoutPriority(2)
                        .accessibilityIdentifier("watch.complication.rectangular.metadata")
                }

                HStack(alignment: .lastTextBaseline, spacing: 4) {
                    ViewThatFits(in: .horizontal) {
                        Text(reading.awayName)
                            .font(.system(size: nameSize, weight: .bold))
                            .lineLimit(1)
                        Text(WatchRectangularReading.compactFutureOutcome(reading.awayName, percentText: pctText, limit: 16))
                            .font(.system(size: nameSize, weight: .bold))
                            .lineLimit(1)
                        Text(WatchRectangularReading.compactFutureOutcome(reading.awayName, percentText: pctText, limit: 12))
                            .font(.system(size: nameSize, weight: .bold))
                            .lineLimit(1)
                            .minimumScaleFactor(0.75)
                    }
                    .foregroundStyle(.primary)

                    Spacer(minLength: 4)

                    Text(pctText)
                        .font(.system(size: pctSize, weight: .black, design: .rounded).monospacedDigit())
                        .foregroundStyle(accentColor)
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                        .layoutPriority(3)
                        .widgetAccentable()
                        .accessibilityIdentifier("watch.complication.rectangular.primary")
                }

                ZStack(alignment: .leading) {
                    Capsule()
                        .fill(accentColor.opacity(0.24))
                        .frame(width: max(1, geo.size.width), height: barH)
                    Capsule()
                        .fill(accentColor)
                        .frame(width: max(barH, geo.size.width * share), height: barH)
                        .widgetAccentable()
                }
                .frame(height: barH)

                if let runnerUps = facts?.runnerUps, !runnerUps.isEmpty {
                    futureRunnerUpLine(runnerUps, fontSize: subSize)
                        .accessibilityIdentifier("watch.complication.rectangular.next")
                }
            }
            .frame(width: geo.size.width, height: geo.size.height, alignment: .leading)
        }
    }

    @ViewBuilder
    private func futureRunnerUpLine(
        _ runnerUps: [WatchFutureComplicationFacts15195.RunnerUp],
        fontSize: CGFloat
    ) -> some View {
        let first = runnerUps[0]
        let firstPct = first.formattedPercent ?? ""
        let firstWhole = WatchRectangularReading.wholeWordFutureOutcome(first.name, percentText: firstPct, limit: 13)
        if runnerUps.count >= 2 {
            let second = runnerUps[1]
            let secondPct = second.formattedPercent ?? ""
            let secondWhole = WatchRectangularReading.wholeWordFutureOutcome(second.name, percentText: secondPct, limit: 13)
            ViewThatFits(in: .horizontal) {
                Text("Next: \(first.name) \(firstPct) · \(second.name) \(secondPct)")
                    .font(.system(size: fontSize, weight: .medium).monospacedDigit())
                    .lineLimit(1)
                    .fixedSize(horizontal: true, vertical: false)
                if let firstWhole, let secondWhole,
                   firstWhole != first.name || secondWhole != second.name {
                    Text("Next: \(firstWhole) \(firstPct) · \(secondWhole) \(secondPct)")
                        .font(.system(size: fontSize, weight: .medium).monospacedDigit())
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                }
                Text("Next: \(first.name) \(firstPct)")
                    .font(.system(size: fontSize, weight: .medium).monospacedDigit())
                    .lineLimit(1)
                    .fixedSize(horizontal: true, vertical: false)
                if let firstWhole, firstWhole != first.name {
                    Text("Next: \(firstWhole) \(firstPct)")
                        .font(.system(size: fontSize, weight: .medium).monospacedDigit())
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                }
                // EmptyView produces zero LayoutSubviews in ViewThatFits; zero-sized Color.clear
                // gives ViewThatFits an actual 0x0 fallback when no Next line fits untruncated.
                Color.clear.frame(width: 0, height: 0)
            }
            .foregroundStyle(Color.white.opacity(0.90))
        } else {
            ViewThatFits(in: .horizontal) {
                Text("Next: \(first.name) \(firstPct)")
                    .font(.system(size: fontSize, weight: .medium).monospacedDigit())
                    .lineLimit(1)
                    .fixedSize(horizontal: true, vertical: false)
                if let firstWhole, firstWhole != first.name {
                    Text("Next: \(firstWhole) \(firstPct)")
                        .font(.system(size: fontSize, weight: .medium).monospacedDigit())
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                }
                Color.clear.frame(width: 0, height: 0)
            }
            .foregroundStyle(Color.white.opacity(0.90))
        }
    }

    private func settledFutureComplicationCard(_ reading: WatchRectangularReading) -> some View {
        GeometryReader { geo in
            let h = max(geo.size.height, 56)
            let headerSize = min(11, max(9.5, (h * 0.145).rounded()))
            let winnerSize = min(17, max(14, (h * 0.23).rounded()))
            let footSize = min(10.5, max(9.5, (h * 0.14).rounded()))

            VStack(alignment: .leading, spacing: h >= 70 ? 4 : 2) {
                HStack(alignment: .center, spacing: 4) {
                    ViewThatFits(in: .horizontal) {
                        Text(reading.headerLine(preferCompact: false))
                            .font(.system(size: headerSize, weight: .semibold))
                            .lineLimit(1)
                        Text(reading.headerLine(preferCompact: true))
                            .font(.system(size: headerSize, weight: .semibold))
                            .lineLimit(1)
                        Text(WatchRectangularReading.compactFutureHeader(reading.homeName, limit: 14))
                            .font(.system(size: headerSize, weight: .semibold))
                            .lineLimit(1)
                            .minimumScaleFactor(0.85)
                    }
                    .foregroundStyle(Color.white.opacity(0.88))
                    .accessibilityIdentifier("watch.complication.rectangular.header")

                    Spacer(minLength: 4)

                    Text("FINAL")
                        .font(.system(size: max(8.5, footSize - 1), weight: .bold))
                        .foregroundStyle(settledColor)
                        .padding(.horizontal, 5)
                        .padding(.vertical, 1.5)
                        .background(
                            Capsule()
                                .fill(renderingMode == .fullColor ? Color(red: 0.07, green: 0.27, blue: 0.16) : Color.white.opacity(0.16))
                        )
                        .overlay(
                            Capsule()
                                .stroke(settledColor.opacity(0.75), lineWidth: 1)
                        )
                        .fixedSize(horizontal: true, vertical: false)
                        .layoutPriority(2)
                }

                Spacer(minLength: 0)

                ViewThatFits(in: .horizontal) {
                    Text(reading.primaryLine(preferCompact: false, at: now))
                        .font(.system(size: winnerSize, weight: .bold))
                        .lineLimit(1)
                    Text(reading.primaryLine(preferCompact: true, at: now))
                        .font(.system(size: winnerSize, weight: .bold))
                        .lineLimit(1)
                        .minimumScaleFactor(0.8)
                }
                .foregroundStyle(.primary)
                .accessibilityIdentifier("watch.complication.rectangular.primary")

                Spacer(minLength: 0)

                Text(reading.metadataLine(at: now))
                    .font(.system(size: footSize, weight: .semibold))
                    .foregroundStyle(settledColor)
                    .lineLimit(1)
                    .minimumScaleFactor(0.85)
                    .accessibilityIdentifier("watch.complication.rectangular.metadata")
            }
            .frame(width: geo.size.width, height: geo.size.height, alignment: .leading)
        }
    }

    /// Multi-line fallback when a team lacks a short name so long matchup headers never truncate (#13144).
    /// Inner `ViewThatFits(in: .vertical)` proposes the slot's real width so each tier wraps cleanly
    /// and selects the largest type step whose wrapped height fits inside 41 mm / 45 mm slots.
    private func wrappingFallbackCard(_ reading: WatchRectangularReading) -> some View {
        ViewThatFits(in: .vertical) {
            wrappedReadingCard(reading, headerSize: 10.5, primarySize: 13, metadataSize: 10, spacing: 1.5)
            wrappedReadingCard(reading, headerSize: 9.5, primarySize: 11.5, metadataSize: 9.5, spacing: 1)
            wrappedReadingCard(reading, headerSize: 8.5, primarySize: 10.5, metadataSize: 9, spacing: 1)
            wrappedReadingCard(reading, headerSize: 8, primarySize: 9.5, metadataSize: 8.5, spacing: 0.5)
        }
    }

    private func wrappedReadingCard(
        _ reading: WatchRectangularReading,
        headerSize: CGFloat,
        primarySize: CGFloat,
        metadataSize: CGFloat,
        spacing: CGFloat
    ) -> some View {
        VStack(alignment: .leading, spacing: spacing) {
            Text(reading.headerLine(preferCompact: true).replacingOccurrences(of: " · ", with: "\u{00A0}·\u{00A0}"))
                .font(HeadlineStyleTable199.headers(.wristTile, scaledSize: headerSize))
                .foregroundStyle(.secondary)
                .lineLimit(nil)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("watch.complication.rectangular.header")
            Text(reading.primaryLine(preferCompact: false, at: now))
                .font(HeadlineStyleTable199.secondNumbers(.wristTile, prominent: true, scaledSize: primarySize))
                .foregroundStyle(
                    (reading.kind == .liveForecast || reading.kind == .scheduledForecast || reading.kind == .futureForecast)
                        ? accentColor : .primary
                )
                .monospacedDigit()
                .lineLimit(nil)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("watch.complication.rectangular.primary")
            Text(reading.metadataLine(at: now))
                .font(HeadlineStyleTable199.quietText(.wristTile, scaledSize: metadataSize))
                .foregroundStyle(.secondary)
                .lineLimit(1)
                .minimumScaleFactor(0.8)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("watch.complication.rectangular.metadata")
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

struct WatchSavedCircularComplicationContent: View {
    let snapshot: WatchComplicationSnapshot?
    var now: Date = Date()

    var body: some View {
        if let model = snapshot?.smallSlotModel(now: now) {
            Group {
                if let share = model.gaugeShare, model.isGame {
                    Gauge(value: min(max(share, 0), 1)) {
                        Text(model.subjectLabel)
                            .lineLimit(1)
                            .minimumScaleFactor(0.55)
                    } currentValueLabel: {
                        Text(model.value)
                            .font(.system(size: 14, weight: .bold).monospacedDigit())
                            .lineLimit(1)
                            .minimumScaleFactor(0.5)
                            .padding(.horizontal, 1)
                    }
                    .gaugeStyle(.accessoryCircular)
                    .widgetAccentable()
                } else {
                    ZStack {
                        AccessoryWidgetBackground()
                        VStack(spacing: 0) {
                            Text(LockScreenSmallSlotFit13430.circularSubjectLabel(model.subjectLabel, isGame: model.isGame))
                                .font(.system(size: 9, weight: .semibold))
                                .lineLimit(1)
                                .minimumScaleFactor(0.6)
                            Text(model.value)
                                .font(.system(size: 15, weight: .bold).monospacedDigit())
                                .lineLimit(1)
                                .minimumScaleFactor(0.5)
                                .widgetAccentable()
                        }
                        .padding(4)
                    }
                }
            }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(model.accessibilityText)
            .accessibilityIdentifier("watch.complication.circular.reading")
        } else {
            ZStack {
                AccessoryWidgetBackground()
                Image(systemName: "bookmark")
                    .font(.system(size: 18))
            }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel("Open your selected game in Bain Luck, or choose a game")
            .accessibilityIdentifier("watch.complication.circular.fallback")
        }
    }
}

struct WatchSavedCornerComplicationContent: View {
    let snapshot: WatchComplicationSnapshot?
    var now: Date = Date()
    @Environment(\.showsWidgetLabel) private var showsWidgetLabel

    var body: some View {
        if let model = snapshot?.smallSlotModel(now: now) {
            Group {
                if showsWidgetLabel {
                    Text(model.value)
                        .font(.system(size: 20, weight: .bold, design: .rounded).monospacedDigit())
                        .minimumScaleFactor(0.55)
                        .lineLimit(1)
                        .widgetCurvesContent()
                        .widgetAccentable()
                        .widgetLabel {
                            Text(model.cornerLabel)
                                .lineLimit(1)
                                .minimumScaleFactor(0.6)
                        }
                } else {
                    VStack(spacing: 0) {
                        Text(model.subjectLabel)
                            .font(.system(size: 8.5, weight: .semibold))
                            .lineLimit(1)
                            .minimumScaleFactor(0.55)
                        Text(model.value)
                            .font(.system(size: 14, weight: .bold, design: .rounded).monospacedDigit())
                            .lineLimit(1)
                            .minimumScaleFactor(0.55)
                            .widgetAccentable()
                    }
                    .padding(2)
                }
            }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(model.accessibilityText)
            .accessibilityIdentifier("watch.complication.corner.reading")
        } else {
            Image(systemName: "bookmark")
                .font(.system(size: 18))
                .accessibilityLabel("Open your selected game in Bain Luck, or choose a game")
                .accessibilityIdentifier("watch.complication.corner.fallback")
        }
    }
}

/// #13339 — Distinct rectangular slot view when the reader has chosen a game or market
/// that cannot currently appear on the Watch face, so "no game chosen" and "cannot show your game"
/// never look the same.
struct WatchUnavailableComplicationContent13339: View {
    let status: WatchFaceStatusPayload13339

    var body: some View {
        HStack(alignment: .center, spacing: 6) {
            Image(systemName: "exclamationmark.circle")
                .font(.system(size: 18, weight: .semibold))
                .foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 1) {
                Text(status.title)
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .minimumScaleFactor(0.8)
                Text(status.reason.complicationHeadline)
                    .font(.subheadline.weight(.semibold))
                    .lineLimit(2)
                    .minimumScaleFactor(0.75)
                Text(status.reason.complicationDetail)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .minimumScaleFactor(0.85)
            }
        }
        .dynamicTypeSize(...DynamicTypeSize.xxxLarge)
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(status.reason.accessibilityDescription(title: status.title))
        .accessibilityIdentifier("watch.complication.unavailable")
    }
}
