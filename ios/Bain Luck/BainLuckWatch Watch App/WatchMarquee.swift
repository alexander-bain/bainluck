import Foundation
import SwiftUI
#if DEBUG && canImport(Bain_Luck)
@testable import Bain_Luck
#endif

// MARK: - Watch marquee value types + pure selection
//
// The marquee/my-teams value types and the pure feed→story selection logic live
// here (Foundation + SwiftUI only, no WatchKit) so they can be compiled into the
// iOS test bundle and exercised directly — mirroring `WatchGuessPool`. The
// SwiftUI-bound `WatchHomeView` and its WatchKit-touching view model stay in
// `WatchHomeView.swift`; this file carries no `import WatchKit`.

// MARK: Value types

enum WatchStoryBadge: Equatable {
    case live, final, soon, none
}

struct WatchProbSplit {
    let leftAbbr: String
    let leftPct: Int
    let leftColor: String?
    let rightAbbr: String
    let rightPct: Int
    let rightColor: String?
    var leftRawProbability: Double? = nil
    var rightRawProbability: Double? = nil
    var showsMarketPercents: Bool = false

    var leftPercentText: String? {
        ExternalSurfaceProbabilityFormat.openWholePercent(leftPct, probability: leftRawProbability)
    }

    var rightPercentText: String? {
        ExternalSurfaceProbabilityFormat.openWholePercent(rightPct, probability: rightRawProbability)
    }
}

struct WatchTopStory: Identifiable {
    let id: String
    let badge: WatchStoryBadge
    let clock: String?
    let categoryLabel: String?
    let title: String
    let bigLabel: String
    let bigNumber: Int
    let headline: String?
    let split: WatchProbSplit?
    var rawProbability: Double? = nil

    var bigNumberText: String {
        ExternalSurfaceProbabilityFormat.openWholePercent(bigNumber, probability: rawProbability)
            ?? ExternalSurfaceProbabilityFormat.missingProbabilityText
    }

    var accentColor: Color {
        switch badge {
        case .live: return .green
        case .final: return .secondary
        default: return .blue
        }
    }
}

struct WatchTeamGame: Identifiable {
    let id: Int
    let matchup: String
    let split: WatchProbSplit?
    let resultText: String?
    let scoreline: String?
    let live: Bool
    let clock: String?
    let startText: String?
}

// MARK: - Pure marquee/my-teams selection (testable, WatchKit-free)

enum WatchMarquee {

    // MARK: Marquee selection

    /// The top story is the first live game that can render a story, otherwise the
    /// first *renderable* item in rank order (the server already pins marquee
    /// majors to the front).
    ///
    /// L2-200: the old logic tested only `topLive ?? items.first` and returned nil
    /// if that single item was not renderable. A leading concept/tournament (both
    /// unsupported on Watch) or an event without `current_odds` then blanked the
    /// entire marquee even when item two was a perfectly usable event/futures
    /// story. Now we scan: live events take priority (first live event that yields
    /// a story), then the first renderable item of any kind. Concept/tournament
    /// cards carry no Watch-renderable probability, so they are skipped, not fatal.
    static func marquee(from items: [WatchFeedItem], now: Date = Date()) -> WatchTopStory? {
        // Live priority: the first live event that can actually produce a story.
        for item in items where item.event?.isLive == true {
            if let story = story(from: item, now: now) { return story }
        }
        // Otherwise the first renderable item in rank order.
        for item in items {
            if let story = story(from: item, now: now) { return story }
        }
        return nil
    }

    /// Build a marquee story from a single feed item, or nil if it carries nothing
    /// the Watch can render (concept/tournament hubs, or an event/futures card
    /// missing its probability). Pure so `marquee(from:)` can scan for the first
    /// item that qualifies.
    static func story(from item: WatchFeedItem, now: Date = Date()) -> WatchTopStory? {
        if let e = item.event, !e.isSettled, let home = e.currentHomeProbability {
            return eventStory(item, e, homeProb: home)
        }
        // L2-225: a settled market carries a normal-looking price and no badge, so
        // without this it could become the wrist's TOP STORY — the single biggest
        // number on the watch face's feed — for a question already decided. Skipped,
        // not fatal: `marquee(from:)` scans on to the next renderable item, the same
        // way it already steps over concept/tournament hubs (L2-200).
        if let f = item.futures, !f.isSettled(now: now),
           let leader = f.topOutcomes?.first, let p = leader.probability {
            let twoOutcomes: (o0: WatchFeedOutcome, o1: WatchFeedOutcome, ordered: (CanonicalTwoOutcomeEntry15205, CanonicalTwoOutcomeEntry15205))? = {
                guard (f.outcomeCount ?? f.topOutcomes?.count) == 2,
                      let outcomes = f.topOutcomes,
                      outcomes.count == 2,
                      let ordered = canonicalTwoOutcomeOrder15205(
                        names: outcomes.map(\.name),
                        probabilities: outcomes.map(\.probability),
                        renderedPercents: outcomes.map(\.renderedPercent)
                      ) else {
                    return nil
                }
                return (outcomes[ordered.0.originalIndex], outcomes[ordered.1.originalIndex], ordered)
            }()

            if let pair = twoOutcomes {
                return WatchTopStory(
                    id: item.id,
                    badge: .none,
                    clock: nil,
                    categoryLabel: f.llmSportCategory,
                    title: f.name,
                    bigLabel: shortName(pair.ordered.0.name),
                    bigNumber: pair.ordered.0.renderedPercent,
                    headline: item.headline,
                    split: WatchProbSplit(
                        leftAbbr: pair.ordered.0.name,
                        leftPct: pair.ordered.0.renderedPercent,
                        leftColor: "#2563eb",
                        rightAbbr: pair.ordered.1.name,
                        rightPct: pair.ordered.1.renderedPercent,
                        rightColor: "#94a3b8",
                        leftRawProbability: pair.ordered.0.probability,
                        rightRawProbability: pair.ordered.1.probability,
                        showsMarketPercents: true
                    ),
                    rawProbability: pair.ordered.0.probability
                )
            }

            let pctVal = leader.renderedPercent ?? pct(p)
            return WatchTopStory(
                id: item.id,
                badge: .none,
                clock: nil,
                categoryLabel: f.llmSportCategory,
                title: f.name,
                bigLabel: shortName(leader.name),
                bigNumber: pctVal,
                headline: item.headline,
                split: nil,
                rawProbability: p
            )
        }
        return nil
    }

    private static func eventStory(_ item: WatchFeedItem, _ e: WatchFeedEvent, homeProb: Double) -> WatchTopStory {
        let homePct = pct(homeProb)
        let awayPct = 100 - homePct
        let homeAbbr = e.homeAbbrev()
        let awayAbbr = e.awayAbbrev()
        let homeLeads = homePct >= awayPct
        let badge: WatchStoryBadge = e.isLive ? .live : (e.isSettled ? .final : .soon)

        return WatchTopStory(
            id: item.id,
            badge: badge,
            clock: e.clockText,
            categoryLabel: e.sportName ?? e.sport,
            title: "\(awayAbbr) @ \(homeAbbr)",
            bigLabel: homeLeads ? homeAbbr : awayAbbr,
            bigNumber: max(homePct, awayPct),
            headline: item.headline,
            split: eventSplit(e, homePct: homePct, awayAbbr: awayAbbr, homeAbbr: homeAbbr),
            rawProbability: homeLeads ? homeProb : (1.0 - homeProb)
        )
    }

    private static func eventSplit(
        _ event: WatchFeedEvent, homePct: Int, awayAbbr: String, homeAbbr: String
    ) -> WatchProbSplit {
        WatchProbSplit(
            leftAbbr: awayAbbr, leftPct: 100 - homePct, leftColor: event.awayTeamData?.primaryColor,
            rightAbbr: homeAbbr, rightPct: homePct, rightColor: event.homeTeamData?.primaryColor
        )
    }

    // MARK: My-teams mapping

    static func teamGames(from items: [WatchFeedItem]) -> [WatchTeamGame] {
        items.compactMap { item -> WatchTeamGame? in
            guard let e = item.event else { return nil }
            let homeAbbr = e.homeAbbrev()
            let awayAbbr = e.awayAbbrev()
            if e.isSettled {
                return WatchTeamGame(
                    id: e.id,
                    matchup: "\(awayAbbr) @ \(homeAbbr)",
                    split: nil,
                    resultText: e.scoreline.map { "FINAL · \($0)" } ?? "FINAL",
                    scoreline: nil,
                    live: false,
                    clock: nil,
                    startText: nil
                )
            }
            guard e.currentOdds?.homeProbability != nil else { return nil }
            let split = e.currentHomeProbability.map {
                eventSplit(e, homePct: pct($0), awayAbbr: awayAbbr, homeAbbr: homeAbbr)
            }
            return WatchTeamGame(
                id: e.id,
                matchup: "\(awayAbbr) @ \(homeAbbr)",
                split: split,
                resultText: nil,
                scoreline: split == nil ? e.scoreline : nil,
                live: e.isLive,
                clock: e.clockText,
                startText: e.isLive ? nil : startText(e.commenceTime)
            )
        }
    }

    // MARK: Helpers

    static func pct(_ p: Double) -> Int {
        renderedPercent(p) ?? {
            let scaled = p * 100.0
            return Int(scaled.rounded())
        }()
    }

    static func shortName(_ name: String) -> String {
        name.count <= 16 ? name : String(name.prefix(15)) + "…"
    }

    static func glanceMarket(from f: WatchFeedFutures, now: Date = Date()) -> WatchMarket? {
        guard !f.isSettled(now: now),
              let leader = f.topOutcomes?.first,
              let prob = leader.probability else { return nil }
        if (f.outcomeCount ?? f.topOutcomes?.count) == 2,
           let outcomes = f.topOutcomes,
           outcomes.count == 2,
           let ordered = canonicalTwoOutcomeOrder15205(
            names: outcomes.map(\.name),
            probabilities: outcomes.map(\.probability),
            renderedPercents: outcomes.map(\.renderedPercent)
           ) {
            let firstOutcome = outcomes[ordered.0.originalIndex]
            return WatchMarket(
                id: f.id,
                name: f.name,
                leader: ordered.0.name,
                probability: ordered.0.renderedPercent,
                movement: firstOutcome.movement,
                category: f.llmSportCategory,
                rawProbability: ordered.0.probability,
                secondaryLeader: ordered.1.name,
                secondaryProbability: ordered.1.renderedPercent,
                secondaryRawProbability: ordered.1.probability
            )
        }
        return WatchMarket(
            id: f.id,
            name: f.name,
            leader: leader.name,
            probability: leader.renderedPercent ?? pct(prob),
            movement: leader.movement,
            category: f.llmSportCategory,
            rawProbability: prob
        )
    }

    /// Short "today 7:30 PM" / weekday time from an ISO8601 commence time.
    static func startText(_ iso: String?) -> String? {
        guard let iso, let date = isoFormatter.date(from: iso) ?? isoFormatterNoFraction.date(from: iso) else {
            return nil
        }
        let cal = Calendar.current
        let time = timeFormatter.string(from: date)
        if cal.isDateInToday(date) { return time }
        if cal.isDateInTomorrow(date) { return "Tmrw \(time)" }
        return "\(weekdayFormatter.string(from: date)) \(time)"
    }

    private static let isoFormatter: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f
    }()
    private static let isoFormatterNoFraction: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        return f
    }()
    private static let timeFormatter: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "h:mm a"
        return f
    }()
    private static let weekdayFormatter: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "EEE"
        return f
    }()
}

struct WatchMarket: Identifiable {
    let id: Int
    let name: String
    let leader: String
    let probability: Int
    let movement: Double?
    let category: String?
    var rawProbability: Double? = nil
    var secondaryLeader: String? = nil
    var secondaryProbability: Int? = nil
    var secondaryRawProbability: Double? = nil

    var probabilityText: String {
        ExternalSurfaceProbabilityFormat.openWholePercent(probability, probability: rawProbability)
            ?? ExternalSurfaceProbabilityFormat.missingProbabilityText
    }

    var secondaryProbabilityText: String? {
        guard let secondaryProbability else { return nil }
        return ExternalSurfaceProbabilityFormat.openWholePercent(
            secondaryProbability,
            probability: secondaryRawProbability
        )
    }

    var dotColor: Color {
        switch category?.lowercased() {
        case "basketball", "football", "baseball", "hockey": return .green
        case "politics", "geopolitics": return .purple
        case "economics": return .blue
        case "weather": return .cyan
        case "entertainment": return .orange
        default: return .gray
        }
    }
}

/// Shared SwiftUI row for Watch Glance two-outcome & single-outcome markets (#15205/#15212).
/// Kept in `WatchMarquee.swift` (WatchKit-free) so both Watch UI and `BainLuckTests` render it directly.
struct WatchGlanceRowView15205: View {
    let market: WatchMarket

    var body: some View {
        HStack(alignment: .top, spacing: 6) {
            Circle()
                .fill(market.dotColor)
                .frame(width: 8, height: 8)
                .padding(.top, 5)

            if let secondLeader = market.secondaryLeader,
               let secondPctText = market.secondaryProbabilityText {
                VStack(alignment: .leading, spacing: 3) {
                    Text(market.name)
                        .font(.system(size: 13, weight: .semibold))
                        .fixedSize(horizontal: false, vertical: true)
                    HStack(alignment: .firstTextBaseline, spacing: 4) {
                        Text(market.leader)
                            .font(.system(size: 12))
                            .foregroundStyle(.primary)
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 4)
                        Text(market.probabilityText)
                            .font(.system(size: 13, weight: .bold, design: .rounded).monospacedDigit())
                            .fixedSize(horizontal: true, vertical: false)
                            .accessibilityLabel(spokenProbabilityText(market.probabilityText))
                    }
                    HStack(alignment: .firstTextBaseline, spacing: 4) {
                        Text(secondLeader)
                            .font(.system(size: 12))
                            .foregroundStyle(.primary)
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 4)
                        Text(secondPctText)
                            .font(.system(size: 13, weight: .bold, design: .rounded).monospacedDigit())
                            .fixedSize(horizontal: true, vertical: false)
                            .accessibilityLabel(spokenProbabilityText(secondPctText))
                    }
                }
            } else {
                VStack(alignment: .leading, spacing: 2) {
                    Text(market.name)
                        .font(.system(size: 14, weight: .semibold))
                        .fixedSize(horizontal: false, vertical: true)
                    Text(market.leader)
                        .font(.system(size: 12))
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }

                Spacer(minLength: 2)

                VStack(alignment: .trailing, spacing: 2) {
                    Text(market.probabilityText)
                        .font(.system(size: 22, weight: .bold, design: .rounded))
                        .accessibilityLabel(spokenProbabilityText(market.probabilityText))

                    if let movement = market.movement, movement != 0 {
                        let delta = movement * 100.0
                        let points = abs(Int(delta.rounded()))
                        HStack(spacing: 1) {
                            Image(systemName: movement > 0 ? "arrow.up" : "arrow.down")
                                .font(.system(size: 11, weight: .bold))
                            Text("\(points)")
                                .font(.system(size: 12, weight: .semibold))
                        }
                        .foregroundStyle(movement > 0 ? .green : .red)
                    }
                }
            }
        }
        .padding(.vertical, 6)
        .padding(.horizontal, 8)
        .background(Color.white.opacity(0.05))
        .clipShape(RoundedRectangle(cornerRadius: 10))
    }
}

/// Shared Watch Discover story card content (#15205/#15212), WatchKit-free for direct test rendering.
struct WatchDiscoveryStoryContentView15205: View {
    let reading: WatchDiscoveryReading
    let now: Date

    var body: some View {
        let display = WatchDiscoveryCardDisplay15205(reading: reading, now: now)
        VStack(alignment: .leading, spacing: 4) {
            Text(reading.question)
                .font(.headline)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("watch.discovery.question.\(reading.id)")
            if let result = display.result {
                Text(result).font(.body.bold()).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("watch.discovery.result.\(reading.id)")
            } else if let outcome = display.outcome,
                      let probability = display.probability,
                      let secondOutcome = display.secondaryOutcome,
                      let secondProbability = display.secondaryProbability {
                VStack(alignment: .leading, spacing: 2) {
                    Text("\(outcome) · \(probability)").font(.headline.bold())
                        .fixedSize(horizontal: false, vertical: true)
                    Text("\(secondOutcome) · \(secondProbability)").font(.headline.bold())
                        .fixedSize(horizontal: false, vertical: true)
                }
                .accessibilityLabel("\(outcome), \(spokenProbabilityText(probability)); \(secondOutcome), \(spokenProbabilityText(secondProbability))")
                .accessibilityIdentifier("watch.discovery.probability.\(reading.id)")
            } else if let outcome = display.outcome, let probability = display.probability {
                Text("\(outcome) · \(probability)").font(.title3.bold())
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityLabel("\(outcome), reported probability \(spokenProbabilityText(probability))")
                    .accessibilityIdentifier("watch.discovery.probability.\(reading.id)")
            } else {
                Text(ExternalSurfaceProbabilityFormat.missingProbabilityText).font(.footnote).foregroundStyle(.secondary)
            }
            Text(display.observation).font(.footnote).foregroundStyle(.secondary)
                .accessibilityLabel(display.spokenObservation)
                .accessibilityValue(display.observationValue)
                .accessibilityIdentifier("watch.discovery.age.\(reading.id)")
        }
    }
}
