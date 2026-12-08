import Foundation
import SwiftUI

// MARK: - Served Payload Contract (#14581 / #14555)

nonisolated struct ServedBoxOfficeRange14555: Decodable, Equatable, Sendable {
    let outcomeId: Int?
    let label: String
    let displayLabel: String?
    let probability: Double?
    let renderedPercent: Int?
    let isLeader: Bool?

    private enum CodingKeys: String, CodingKey {
        case outcomeId
        case outcomeIdSnake = "outcome_id"
        case label
        case displayLabel
        case displayLabelSnake = "display_label"
        case probability
        case renderedPercent
        case renderedPercentSnake = "rendered_percent"
        case isLeader
        case isLeaderSnake = "is_leader"
    }

    init(
        outcomeId: Int? = nil,
        label: String,
        displayLabel: String? = nil,
        probability: Double? = nil,
        renderedPercent: Int? = nil,
        isLeader: Bool? = nil
    ) {
        self.outcomeId = outcomeId
        self.label = label
        self.displayLabel = displayLabel
        self.probability = probability
        self.renderedPercent = renderedPercent
        self.isLeader = isLeader
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        outcomeId = (try? c.decodeIfPresent(Int.self, forKey: .outcomeId))
            ?? (try? c.decodeIfPresent(Int.self, forKey: .outcomeIdSnake))
        label = (try? c.decodeIfPresent(String.self, forKey: .label)) ?? ""
        displayLabel = (try? c.decodeIfPresent(String.self, forKey: .displayLabel))
            ?? (try? c.decodeIfPresent(String.self, forKey: .displayLabelSnake))
        probability = try? c.decodeIfPresent(Double.self, forKey: .probability)
        renderedPercent = (try? c.decodeIfPresent(Int.self, forKey: .renderedPercent))
            ?? (try? c.decodeIfPresent(Int.self, forKey: .renderedPercentSnake))
        isLeader = (try? c.decodeIfPresent(Bool.self, forKey: .isLeader))
            ?? (try? c.decodeIfPresent(Bool.self, forKey: .isLeaderSnake))
    }
}

nonisolated struct ServedBoxOfficeCard14555: Decodable, Equatable, Sendable {
    let marketId: Int?
    let filmTitle: String
    let shortPillTitle: String?
    let weekendNumber: Int?
    let weekendLabel: String?
    let kicker: String?
    let regionSubtitle: String?
    let weekendDates: String?
    let resolutionDate: String?
    let mostLikelyRangeLabel: String
    let mostLikelyDisplayLabel: String?
    let mostLikelyPercent: Int?
    let art: MachinerySubjectArt?
    let posterUrl: String?
    let ranges: [ServedBoxOfficeRange14555]

    private enum CodingKeys: String, CodingKey {
        case marketId
        case marketIdSnake = "market_id"
        case filmTitle
        case filmTitleSnake = "film_title"
        case shortPillTitle
        case shortPillTitleSnake = "short_pill_title"
        case weekendNumber
        case weekendNumberSnake = "weekend_number"
        case weekendLabel
        case weekendLabelSnake = "weekend_label"
        case kicker
        case regionSubtitle
        case regionSubtitleSnake = "region_subtitle"
        case weekendDates
        case weekendDatesSnake = "weekend_dates"
        case resolutionDate
        case resolutionDateSnake = "resolution_date"
        case mostLikelyRangeLabel
        case mostLikelyRangeLabelSnake = "most_likely_range_label"
        case mostLikelyDisplayLabel
        case mostLikelyDisplayLabelSnake = "most_likely_display_label"
        case mostLikelyPercent
        case mostLikelyPercentSnake = "most_likely_percent"
        case art
        case posterUrl
        case posterUrlSnake = "poster_url"
        case imageUrl
        case imageUrlSnake = "image_url"
        case ranges
    }

    init(
        marketId: Int? = nil,
        filmTitle: String,
        shortPillTitle: String? = nil,
        weekendNumber: Int? = nil,
        weekendLabel: String? = nil,
        kicker: String? = nil,
        regionSubtitle: String? = nil,
        weekendDates: String? = nil,
        resolutionDate: String? = nil,
        mostLikelyRangeLabel: String,
        mostLikelyDisplayLabel: String? = nil,
        mostLikelyPercent: Int? = nil,
        art: MachinerySubjectArt? = nil,
        posterUrl: String? = nil,
        ranges: [ServedBoxOfficeRange14555]
    ) {
        self.marketId = marketId
        self.filmTitle = filmTitle
        self.shortPillTitle = shortPillTitle
        self.weekendNumber = weekendNumber
        self.weekendLabel = weekendLabel
        self.kicker = kicker
        self.regionSubtitle = regionSubtitle
        self.weekendDates = weekendDates
        self.resolutionDate = resolutionDate
        self.mostLikelyRangeLabel = mostLikelyRangeLabel
        self.mostLikelyDisplayLabel = mostLikelyDisplayLabel
        self.mostLikelyPercent = mostLikelyPercent
        self.art = art
        self.posterUrl = posterUrl
        self.ranges = ranges
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        marketId = (try? c.decodeIfPresent(Int.self, forKey: .marketId))
            ?? (try? c.decodeIfPresent(Int.self, forKey: .marketIdSnake))
        filmTitle = (try? c.decodeIfPresent(String.self, forKey: .filmTitle))
            ?? (try? c.decodeIfPresent(String.self, forKey: .filmTitleSnake))
            ?? ""
        shortPillTitle = (try? c.decodeIfPresent(String.self, forKey: .shortPillTitle))
            ?? (try? c.decodeIfPresent(String.self, forKey: .shortPillTitleSnake))
        weekendNumber = (try? c.decodeIfPresent(Int.self, forKey: .weekendNumber))
            ?? (try? c.decodeIfPresent(Int.self, forKey: .weekendNumberSnake))
        weekendLabel = (try? c.decodeIfPresent(String.self, forKey: .weekendLabel))
            ?? (try? c.decodeIfPresent(String.self, forKey: .weekendLabelSnake))
        kicker = try? c.decodeIfPresent(String.self, forKey: .kicker)
        regionSubtitle = (try? c.decodeIfPresent(String.self, forKey: .regionSubtitle))
            ?? (try? c.decodeIfPresent(String.self, forKey: .regionSubtitleSnake))
        weekendDates = (try? c.decodeIfPresent(String.self, forKey: .weekendDates))
            ?? (try? c.decodeIfPresent(String.self, forKey: .weekendDatesSnake))
        resolutionDate = (try? c.decodeIfPresent(String.self, forKey: .resolutionDate))
            ?? (try? c.decodeIfPresent(String.self, forKey: .resolutionDateSnake))
        mostLikelyRangeLabel = (try? c.decodeIfPresent(String.self, forKey: .mostLikelyRangeLabel))
            ?? (try? c.decodeIfPresent(String.self, forKey: .mostLikelyRangeLabelSnake))
            ?? ""
        mostLikelyDisplayLabel = (try? c.decodeIfPresent(String.self, forKey: .mostLikelyDisplayLabel))
            ?? (try? c.decodeIfPresent(String.self, forKey: .mostLikelyDisplayLabelSnake))
        mostLikelyPercent = (try? c.decodeIfPresent(Int.self, forKey: .mostLikelyPercent))
            ?? (try? c.decodeIfPresent(Int.self, forKey: .mostLikelyPercentSnake))
        art = try? c.decodeIfPresent(MachinerySubjectArt.self, forKey: .art)
        posterUrl = (try? c.decodeIfPresent(String.self, forKey: .posterUrl))
            ?? (try? c.decodeIfPresent(String.self, forKey: .posterUrlSnake))
            ?? (try? c.decodeIfPresent(String.self, forKey: .imageUrl))
            ?? (try? c.decodeIfPresent(String.self, forKey: .imageUrlSnake))
        ranges = (try? c.decodeIfPresent([ServedBoxOfficeRange14555].self, forKey: .ranges)) ?? []
    }
}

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
    let kickerOverride: String?
    let weekendDetailOverride: String?
    let posterArt: MachinerySubjectArt?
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
        kickerOverride: String? = nil,
        weekendDetailOverride: String? = nil,
        posterArt: MachinerySubjectArt? = nil,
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
        self.kickerOverride = kickerOverride
        self.weekendDetailOverride = weekendDetailOverride
        self.posterArt = posterArt
        self.ranges = ranges
    }

    /// Validated HTTPS poster URL (`image.tmdb.org` / allowed visual art hosts);
    /// `nil` falls back cleanly to the monogram tile (#15079).
    var verifiedPosterURL: URL? {
        guard let url = posterArt?.verifiedURL,
              let host = url.host?.lowercased(),
              PairedMetricPresentation.allowedVisualArtHosts.contains(host) else {
            return nil
        }
        return url
    }

    var truthKicker: String {
        if let kickerOverride, !kickerOverride.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return kickerOverride
        }
        return FilmBoxOfficeCard14555.kickerText(weekendNumber: weekendNumber)
    }

    var badgeText: String {
        FilmBoxOfficeCard14555.chancePillText(percent: mostLikelyPercent, isOpenMarket: isOpenMarket)
    }

    var weekendDetailLine: String {
        if let weekendDetailOverride, !weekendDetailOverride.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return weekendDetailOverride
        }
        return "\(FilmBoxOfficeCard14555.ordinalWeekendLabel(weekendNumber)) · \(regionSubtitle)"
    }
}

nonisolated enum FilmBoxOfficeCard14555 {
    /// Ruling 603 truth kicker: "Opening weekend" only when `weekendNumber <= 1`;
    /// any subsequent weekend reads "Weekend box office".
    static func kickerText(weekendNumber: Int) -> String {
        weekendNumber <= 1 ? "Opening weekend" : "Weekend box office"
    }

    /// 592: A headline pill reads "40% chance", with the same bounds as the columns.
    static func chancePillText(percent: Int, isOpenMarket: Bool = true) -> String {
        "\(columnPercentText(percent, isOpenMarket: isOpenMarket)) chance"
    }

    /// Open-market columns show a bound when the server rounds to an endpoint.
    static func columnPercentText(_ percent: Int, isOpenMarket: Bool = true) -> String {
        let clamped = max(0, min(100, percent))
        switch (isOpenMarket, clamped) {
        case (true, 0): return "<1%"
        case (true, 100): return ">99%"
        default: return "\(clamped)%"
        }
    }

    static func spokenPercentText(_ percent: Int, isOpenMarket: Bool = true) -> String {
        let clamped = max(0, min(100, percent))
        switch (isOpenMarket, clamped) {
        case (true, 0): return "under 1 percent"
        case (true, 100): return "more than 99 percent"
        default: return "\(clamped) percent"
        }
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

    /// Converts Atlas's #14581 served `box_office_card` payload into Drawing 1 UI data,
    /// preferring server-formatted `display_label` and `most_likely_display_label`.
    static func fromServed(
        _ served: ServedBoxOfficeCard14555,
        categoryTag: String = "ENTERTAINMENT",
        paletteIndex: Int = 0
    ) -> FilmBoxOfficeCardData14555? {
        let title = served.filmTitle.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !title.isEmpty, !served.ranges.isEmpty else { return nil }

        let convertedRanges: [FilmBoxOfficeRange14555] = served.ranges.enumerated().compactMap { idx, r in
            let formatted = nonEmpty(r.displayLabel) ?? nonEmpty(r.label)
            guard let label = formatted else { return nil }
            let pct: Int = {
                if let rp = r.renderedPercent { return rp }
                if let p = r.probability, p.isFinite {
                    return Int((min(1.0, max(0.0, p)) * 100.0).rounded())
                }
                return 0
            }()
            let rid = r.outcomeId.map { "outcome-\($0)" } ?? "\(idx)-\(label)"
            return FilmBoxOfficeRange14555(
                id: rid,
                label: label,
                percent: pct,
                isLeader: r.isLeader == true
            )
        }
        guard !convertedRanges.isEmpty else { return nil }

        let leaderIdx = leaderIndex(in: convertedRanges) ?? 0
        let resolvedSummaryRange = nonEmpty(served.mostLikelyDisplayLabel)
            ?? nonEmpty(served.mostLikelyRangeLabel)
            ?? convertedRanges[leaderIdx].label
        let resolvedSummaryPercent = served.mostLikelyPercent ?? convertedRanges[leaderIdx].percent

        let region = nonEmpty(served.regionSubtitle) ?? "US & Canada"
        let resolvedKicker = nonEmpty(served.kicker)
            ?? served.weekendNumber.map { kickerText(weekendNumber: $0) }
            ?? "Weekend box office"
        let isOpening = resolvedKicker.localizedCaseInsensitiveContains("Opening")
            || (served.weekendNumber ?? 2) <= 1
        let summaryHeading = isOpening ? "Most likely opening total" : "Most likely weekend total"

        let weekendPrefix: String = {
            if let label = nonEmpty(served.weekendLabel) { return label }
            if let num = served.weekendNumber { return ordinalWeekendLabel(num) }
            if let dates = nonEmpty(served.weekendDates) { return dates }
            return resolvedKicker
        }()
        let detailLine = nonEmpty(served.weekendDates).map {
            served.weekendLabel != nil || served.weekendNumber != nil
                ? "\(weekendPrefix) · \($0) · \(region)"
                : "\($0) · \(region)"
        } ?? "\(weekendPrefix) · \(region)"

        let palettes: [FilmPosterPalette14555] = [.amberCrimson, .crimsonGold, .slateIndigo]
        let palette = palettes[abs(paletteIndex) % palettes.count]
        let pill = nonEmpty(served.shortPillTitle) ?? title
        let marketKey = served.marketId.map { "served-box-office-\($0)" } ?? "served-box-office-\(title.lowercased())"
        let resolvedPosterArt: MachinerySubjectArt? = {
            if let art = served.art {
                return art
            }
            if let rawURL = nonEmpty(served.posterUrl) {
                return MachinerySubjectArt(url: rawURL, kind: "tmdb_poster")
            }
            return nil
        }()

        return FilmBoxOfficeCardData14555(
            id: marketKey,
            filmTitle: title,
            shortPillTitle: pill,
            weekendNumber: served.weekendNumber ?? (isOpening ? 1 : 2),
            regionSubtitle: region,
            categoryTag: nonEmpty(categoryTag) ?? "ENTERTAINMENT",
            posterMonogram: KitInitials366B.initials(for: title, subjectKind: "film"),
            posterPalette: palette,
            summaryHeading: summaryHeading,
            mostLikelyRangeLabel: resolvedSummaryRange,
            mostLikelyPercent: resolvedSummaryPercent,
            isOpenMarket: true,
            kickerOverride: resolvedKicker,
            weekendDetailOverride: detailLine,
            posterArt: resolvedPosterArt,
            ranges: convertedRanges
        )
    }

    private static func nonEmpty(_ text: String?) -> String? {
        guard let trimmed = text?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        return trimmed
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
