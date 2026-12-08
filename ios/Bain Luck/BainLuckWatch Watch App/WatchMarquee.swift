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
            let twoOutcomes: (o0: WatchFeedOutcome, o1: WatchFeedOutcome, p0: Int, p1: Int, raw0: Double, raw1: Double)? = {
                guard (f.outcomeCount ?? f.topOutcomes?.count) == 2,
                      let outcomes = f.topOutcomes,
                      outcomes.count == 2,
                      let p0 = outcomes[0].probability,
                      let p1 = outcomes[1].probability,
                      p0.isFinite, p1.isFinite else {
                    return nil
                }
                if let r0 = outcomes[0].renderedPercent, let r1 = outcomes[1].renderedPercent {
                    return (outcomes[0], outcomes[1], r0, r1, p0, p1)
                }
                let fitted = renderedCardPercents([p0, p1])
                let i0 = fitted.indices.contains(0) ? (fitted[0] ?? pct(p0)) : pct(p0)
                let i1 = fitted.indices.contains(1) ? (fitted[1] ?? pct(p1)) : pct(p1)
                return (outcomes[0], outcomes[1], i0, i1, p0, p1)
            }()

            if let pair = twoOutcomes {
                return WatchTopStory(
                    id: item.id,
                    badge: .none,
                    clock: nil,
                    categoryLabel: f.llmSportCategory,
                    title: f.name,
                    bigLabel: shortName(pair.o0.name),
                    bigNumber: pair.p0,
                    headline: item.headline,
                    split: WatchProbSplit(
                        leftAbbr: shortName(pair.o0.name),
                        leftPct: pair.p0,
                        leftColor: "#2563eb",
                        rightAbbr: shortName(pair.o1.name),
                        rightPct: pair.p1,
                        rightColor: "#94a3b8",
                        leftRawProbability: pair.raw0,
                        rightRawProbability: pair.raw1,
                        showsMarketPercents: true
                    ),
                    rawProbability: pair.raw0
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
