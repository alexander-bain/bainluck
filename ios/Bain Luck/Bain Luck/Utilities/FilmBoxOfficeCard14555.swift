import Foundation
import SwiftUI

// MARK: - Opening Weekend / Box Office Range Columns Model (#14555 / Ruling 603)

nonisolated struct FilmBoxOfficeRange14555: Identifiable, Equatable, Sendable {
    let id: String
    let label: String
    let percent: Int
    let isLeader: Bool

    init(id: String? = nil, label: String, percent: Int, isLeader: Bool = false) {
        self.id = id ?? label
        self.label = label
        self.percent = max(0, min(100, percent))
        self.isLeader = isLeader
    }
}

nonisolated struct FilmPosterPalette14555: Equatable, Sendable {
    let topRed: Double
    let topGreen: Double
    let topBlue: Double
    let bottomRed: Double
    let bottomGreen: Double
    let bottomBlue: Double
    let accentRed: Double
    let accentGreen: Double
    let accentBlue: Double

    static let amberCrimson = FilmPosterPalette14555(
        topRed: 0.706, topGreen: 0.325, topBlue: 0.035,
        bottomRed: 0.471, bottomGreen: 0.208, bottomBlue: 0.059,
        accentRed: 0.984, accentGreen: 0.749, accentBlue: 0.141
    )

    static let crimsonGold = FilmPosterPalette14555(
        topRed: 0.600, topGreen: 0.106, topBlue: 0.106,
        bottomRed: 0.271, bottomGreen: 0.039, bottomBlue: 0.039,
        accentRed: 0.973, accentGreen: 0.443, accentBlue: 0.443
    )

    static let slateIndigo = FilmPosterPalette14555(
        topRed: 0.118, topGreen: 0.227, topBlue: 0.541,
        bottomRed: 0.059, bottomGreen: 0.090, bottomBlue: 0.165,
        accentRed: 0.376, accentGreen: 0.647, accentBlue: 0.980
    )
}

nonisolated struct FilmBoxOfficeCardData14555: Identifiable, Equatable, Sendable {
    let id: String
    let filmTitle: String
    /// Short name supplied by the server for Way B switcher pills so pills never truncate with ellipsis.
    let shortPillTitle: String
    let weekendNumber: Int
    let regionSubtitle: String
    let categoryTag: String
    let posterMonogram: String
    let posterPalette: FilmPosterPalette14555
    let summaryHeading: String
    let mostLikelyRangeLabel: String
    let mostLikelyPercent: Int
    let isOpenMarket: Bool
    let ranges: [FilmBoxOfficeRange14555]

    init(
        id: String,
        filmTitle: String,
        shortPillTitle: String? = nil,
        weekendNumber: Int,
        regionSubtitle: String,
        categoryTag: String,
        posterMonogram: String,
        posterPalette: FilmPosterPalette14555,
        summaryHeading: String,
        mostLikelyRangeLabel: String,
        mostLikelyPercent: Int,
        isOpenMarket: Bool = true,
        ranges: [FilmBoxOfficeRange14555]
    ) {
        self.id = id
        self.filmTitle = filmTitle
        self.shortPillTitle = shortPillTitle ?? filmTitle
        self.weekendNumber = weekendNumber
        self.regionSubtitle = regionSubtitle
        self.categoryTag = categoryTag
        self.posterMonogram = posterMonogram
        self.posterPalette = posterPalette
        self.summaryHeading = summaryHeading
        self.mostLikelyRangeLabel = mostLikelyRangeLabel
        self.mostLikelyPercent = mostLikelyPercent
        self.isOpenMarket = isOpenMarket
        self.ranges = ranges
    }

    var truthKicker: String {
        FilmBoxOfficeCard14555.kickerText(weekendNumber: weekendNumber)
    }

    var badgeText: String {
        FilmBoxOfficeCard14555.chancePillText(percent: mostLikelyPercent, isOpenMarket: isOpenMarket)
    }

    var weekendDetailLine: String {
        "\(FilmBoxOfficeCard14555.ordinalWeekendLabel(weekendNumber)) · \(regionSubtitle)"
    }
}

nonisolated enum FilmBoxOfficeCard14555 {
    /// Ruling 603 truth kicker: "Opening weekend" only when `weekendNumber <= 1`;
    /// any subsequent weekend reads "Weekend box office".
    static func kickerText(weekendNumber: Int) -> String {
        weekendNumber <= 1 ? "Opening weekend" : "Weekend box office"
    }

    /// 592: A headline pill reads "40% chance"; open-market `0` reads "<1% chance".
    static func chancePillText(percent: Int, isOpenMarket: Bool = true) -> String {
        let clamped = max(0, min(100, percent))
        return (clamped == 0 && isOpenMarket) ? "<1% chance" : "\(clamped)% chance"
    }

    /// Open-market column percents print `"<1%"` instead of `"0%"` when a range sits at zero.
    static func columnPercentText(_ percent: Int, isOpenMarket: Bool = true) -> String {
        let clamped = max(0, min(100, percent))
        return (clamped == 0 && isOpenMarket) ? "<1%" : "\(clamped)%"
    }

    static func spokenPercentText(_ percent: Int, isOpenMarket: Bool = true) -> String {
        let clamped = max(0, min(100, percent))
        return (clamped == 0 && isOpenMarket) ? "under 1 percent" : "\(clamped) percent"
    }

    /// Fractional horizontal center `[0, 1]` of column `index` within a `count`-column row.
    static func denseLeaderCenterFraction(index: Int, count: Int) -> CGFloat {
        let safeCount = max(1, count)
        let clampedIndex = max(0, min(safeCount - 1, index))
        return (CGFloat(clampedIndex) + 0.5) / CGFloat(safeCount)
    }

    static func ordinalWeekendLabel(_ n: Int) -> String {
        let safe = max(1, n)
        switch safe {
        case 1: return "Opening weekend"
        case 2: return "2nd weekend"
        case 3: return "3rd weekend"
        default: return "\(safe)th weekend"
        }
    }

    /// Resolves which column index is the leader (explicit `isLeader` first,
    /// falling back to the highest-percent range).
    static func leaderIndex(in ranges: [FilmBoxOfficeRange14555]) -> Int? {
        guard !ranges.isEmpty else { return nil }
        if let explicit = ranges.firstIndex(where: \.isLeader) {
            return explicit
        }
        return ranges.indices.max(by: { ranges[$0].percent < ranges[$1].percent })
    }

    /// Fixture matching Drawing 1 (`603`): later weekend (`3rd weekend`) uses `"Weekend box office"`.
    static let hungerGamesThirdWeekendFixture = FilmBoxOfficeCardData14555(
        id: "fixture-hunger-games-3rd-weekend",
        filmTitle: "Hunger Games: Sunrise on the Reaping",
        shortPillTitle: "Hunger Games",
        weekendNumber: 3,
        regionSubtitle: "US & Canada",
        categoryTag: "ENTERTAINMENT",
        posterMonogram: "HG",
        posterPalette: .amberCrimson,
        summaryHeading: "Most likely weekend total",
        mostLikelyRangeLabel: "$22.5M – $25M",
        mostLikelyPercent: 40,
        ranges: [
            FilmBoxOfficeRange14555(label: "Under $20M", percent: 12),
            FilmBoxOfficeRange14555(label: "$20M–22.5M", percent: 27),
            FilmBoxOfficeRange14555(label: "$22.5M–25M", percent: 40, isLeader: true),
            FilmBoxOfficeRange14555(label: "$25M+", percent: 21),
        ]
    )

    /// Opening-weekend fixture (`weekendNumber == 1`) using `"Opening weekend"`.
    static let violentNightOpeningWeekendFixture = FilmBoxOfficeCardData14555(
        id: "fixture-violent-night-2-opening",
        filmTitle: "Violent Night 2",
        shortPillTitle: "Violent Night 2",
        weekendNumber: 1,
        regionSubtitle: "US & Canada",
        categoryTag: "ENTERTAINMENT",
        posterMonogram: "VN2",
        posterPalette: .crimsonGold,
        summaryHeading: "Most likely opening total",
        mostLikelyRangeLabel: "$8M – $10M",
        mostLikelyPercent: 58,
        ranges: [
            FilmBoxOfficeRange14555(label: "Under $8M", percent: 19),
            FilmBoxOfficeRange14555(label: "$8M–$10M", percent: 58, isLeader: true),
            FilmBoxOfficeRange14555(label: "$10M–$12M", percent: 16),
            FilmBoxOfficeRange14555(label: "$12M+", percent: 7),
        ]
    )

    /// Third weekend film fixture for Way B multi-film slate tests.
    static let behemothOpeningWeekendFixture = FilmBoxOfficeCardData14555(
        id: "fixture-behemoth-opening",
        filmTitle: "Behemoth!",
        shortPillTitle: "Behemoth!",
        weekendNumber: 1,
        regionSubtitle: "US & Canada",
        categoryTag: "ENTERTAINMENT",
        posterMonogram: "BM",
        posterPalette: .slateIndigo,
        summaryHeading: "Most likely opening total",
        mostLikelyRangeLabel: "$4M – $6M",
        mostLikelyPercent: 46,
        ranges: [
            FilmBoxOfficeRange14555(label: "Under $4M", percent: 18),
            FilmBoxOfficeRange14555(label: "$4M–$6M", percent: 46, isLeader: true),
            FilmBoxOfficeRange14555(label: "$6M–$8M", percent: 25),
            FilmBoxOfficeRange14555(label: "$8M+", percent: 11),
        ]
    )

    /// Multi-film slate fixture ordered as served (largest expected weekend first).
    static let weekendSlateFixture: [FilmBoxOfficeCardData14555] = [
        hungerGamesThirdWeekendFixture,
        violentNightOpeningWeekendFixture,
        behemothOpeningWeekendFixture,
    ]

    /// Seven-range open-market fixture matching live box-office markets where two
    /// tail ranges read 0 (`"<1%"`), used for 7-column rendering and tap-readout verification.
    static let sevenRangeOpenMarketFixture = FilmBoxOfficeCardData14555(
        id: "fixture-seven-range-open-market",
        filmTitle: "Sleepers",
        shortPillTitle: "Sleepers",
        weekendNumber: 1,
        regionSubtitle: "US & Canada",
        categoryTag: "ENTERTAINMENT",
        posterMonogram: "SL",
        posterPalette: .slateIndigo,
        summaryHeading: "Most likely opening total",
        mostLikelyRangeLabel: "4m–5m",
        mostLikelyPercent: 31,
        ranges: [
            FilmBoxOfficeRange14555(label: "<2m", percent: 0),
            FilmBoxOfficeRange14555(label: "2m–3m", percent: 14),
            FilmBoxOfficeRange14555(label: "3m–4m", percent: 26),
            FilmBoxOfficeRange14555(label: "4m–5m", percent: 31, isLeader: true),
            FilmBoxOfficeRange14555(label: "5m–6m", percent: 19),
            FilmBoxOfficeRange14555(label: "6m–7m", percent: 10),
            FilmBoxOfficeRange14555(label: "7m+", percent: 0),
        ]
    )
}
