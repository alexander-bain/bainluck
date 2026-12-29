import Foundation
import SwiftUI

/// #11666 (Item 17, Decide 91-C) — Native Title-Race / Futures Page Presentation (`F1`, `F2`, `F4`).
///
/// Implements the approved Title-Race / Futures Page header, market-shape-adaptive body, and
/// venue-free attribution (`docs/designs/futures-page-2026-11.md`) and carries the non-sport /
/// special-event futures categories (`horse_racing`, `olympics`, `poker`, `entertainment`,
/// `economics`, `weather`) behind `ReleaseSurfaces.isEventPageAtlasEnabled()`:
///
/// - **F1 (`HeaderModel` & `DetailsSheetModel`)**:
///   - Category + market-state eyebrow (`"Politics · Open"`, `"Politics · Settled"`, etc.).
///   - Selected / leading outcome headline:
///     - Open + fresh (`!isStale`): whole-number percentage (`#11990`), 24h movement badge, and
///       `"Opening chance N%"` (`#8313`).
///     - Open + stale (`> 30 min`) or missing quote: `"No recent probability"` (`Decide 10-C`), never
///       substituting an older quote as live.
///     - Settled (`market.status == "resolved"`): Decide `80-A` / `#698` / `#10955` verdict
///       (`"✓ Won"` / `"✗ Lost"` / `"Result not confirmed"`) with `"Opening chance N%"` context —
///       never printing a terminal `100%` or `0%` as a live chance.
///   - Scheduled resolution (`CalendarDeadline.format`) and recorded price timestamp
///     (`FuturesPriceAge.pricesAsOf`).
///   - `(i)` Market & Provenance Details native sheet (`FuturesAtlasDetailsSheetView11666`).
///
/// - **F2 (`MarketShape` & `BodyModel`)**:
///   1. `.twoWayDuel`: Two-sided comparison card (`outcomes.count == 2`, `mutuallyExclusive != false`)
///      with opening vs current/settled columns and a proportional two-sided bar.
///   2. `.mutuallyExclusiveField`: Top-3 named leaders (`outcomes.count > 2`, `mutuallyExclusive != false`)
///      with `"Showing top 3 of N"` (`#3721`), opening/movement context, and `"All outcomes · N"`
///      searchable full-field sheet.
///   3. `.participationField`: Independent qualification / participation field (`mutuallyExclusive == false`)
///      with explicit `"Independent chances · do not add to 100%"` badge, `"Showing top 6 of N"` (`#3721`),
///      unnormalized chances, Decide `80-A` settlement (`ungradeable_result` -> `"Result not confirmed"`,
///      never `"Lost"`), and searchable full-field sheet.
///   4. `.quantityLadder`: Unconnected threshold profile (`Above N` / `Over N` / `N+` rungs) ordered by
///      numeric threshold without normalization, monotonic repair, or invented actual values.
///   5. `.singleLegPredicate`: Single supplied outcome card (`outcomes.count == 1`), never inventing
///      a synthetic second leg.
///
/// - **Chart Agreement (`chartExpectation`)**:
///   - Mounts `EvolutionChartView` with a `VerifiedTitleChartExpectation` that follows the reader's
///     selected outcome (`header.selectedOutcomeId`) and withholds `heroProbability` (`nil`) when the
///     headline reads `"No recent probability"` (`Decide 10-C`).
///
/// - **F4 (`narrativeCopy` & `AttributionModel`)**:
///   - Venue-free narrative copy + attribution-only footer via `SourceLabels.attribution(for:)` and
///     `SourceLabels.sportsbookChips(for:)` — never venue price-comparison rows.
enum FuturesAtlasPresentation11666 {

    /// #13916 — Plain-English explanation shown when a market carries zero options.
    /// Matches `NO_OPTIONS_NOTE` in `backend/app/routes/futures.py` and
    /// `frontend/lib/futuresDetailDisplay.ts` verbatim.
    nonisolated static let noOptionsNote = "No options are available for this market."
    nonisolated static let noLongerOfferedNote = "This market is no longer offered."

    /// Returns the first-screen message for a market with no options, or `nil`
    /// when the market still carries at least one option (`#13916`).
    nonisolated static func emptyOptionsMessage(for market: FuturesMarketDetail) -> String? {
        guard market.outcomes.isEmpty else { return nil }
        let normalizedStatus = (market.status ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased()
        if normalizedStatus == "withdrawn" {
            return noLongerOfferedNote
        }
        return noOptionsNote
    }

    // MARK: - Market Shape (F2)

    enum MarketShape: String, Equatable {
        case twoWayDuel
        case mutuallyExclusiveField
        case participationField
        case quantityLadder
        case numericalScale
        case singleLegPredicate

        var isNumericallyOrdered: Bool {
            self == .quantityLadder || self == .numericalScale
        }
    }

    // MARK: - Row & Header Display Values (170-A, 188 & Decide 80-A)

    enum RowDisplayValue: Equatable {
        case chance(
            percent: Int,
            formattedText: String,
            rawProbability: Double,
            moveText: String?,
            isUp: Bool?,
            asOfText: String? = nil
        )
        case probabilityBound(String)
        case noRecentProbability(lastRecordedText: String?)
        case won
        case lost
        case out
        case resultUnconfirmed(lastRecordedText: String?)
        case voided

        var primaryLabel: String {
            switch self {
            case .chance(_, let formattedText, _, _, _, _), .probabilityBound(let formattedText):
                return formattedText
            case .noRecentProbability:
                return EventAtlasStates11666.noRecentPrice
            case .won:
                return EventAtlasStates11666.wonWithCheck
            case .lost:
                return EventAtlasStates11666.lostWithCross
            case .out:
                return "Out"
            case .resultUnconfirmed:
                return EventAtlasStates11666.resultNotConfirmed
            case .voided:
                return SettledResultDisplay698.voidedWords
            }
        }

        var asOfText: String? {
            if case .chance(_, _, _, _, _, let asOf) = self {
                return asOf
            }
            return nil
        }

        var isWon: Bool {
            if case .won = self { return true }
            return false
        }

        var hasNoRecentProbability: Bool {
            if case .noRecentProbability = self { return true }
            return false
        }

        var rawProbabilityValue: Double? {
            if case .chance(_, _, let prob, _, _, _) = self { return prob }
            return nil
        }
    }

    struct ContenderRow: Equatable, Identifiable {
        let id: Int
        let rank: Int
        let name: String
        let openingText: String?
        let displayValue: RowDisplayValue
        let thresholdValue: Double?
        var isLeading: Bool = false
    }

    // MARK: - Header & Provenance Sheet Models (F1)

    struct HeaderModel: Equatable {
        let eyebrow: String
        let categoryName: String
        let stateLabel: String
        let isResolved: Bool
        let marketTitle: String
        let selectedOutcomeId: Int?
        let selectedOutcomeName: String?
        let primaryDisplay: RowDisplayValue
        let openingChanceText: String?
        let recordedAtText: String?
        let scheduledResolutionText: String?
        let sourcePill: String?
    }

    struct DetailsSheetModel: Equatable {
        let outcomeName: String
        let marketTitle: String
        let openingChanceValue: String?
        let openingChanceNote: String?
        let currentOrSettlementLabel: String
        let currentOrSettlementValue: String
        let currentOrSettlementNote: String?
        let scheduledResolutionValue: String?
        let scheduledResolutionNote: String?
        let attributionSummary: String?
        let attributionChips: [String]
        let settlementRules: String?
    }

    // MARK: - Body & Attribution Models (F2 & F4)

    struct BodyModel: Equatable {
        let shape: MarketShape
        let domainContext: String?
        let sectionTitle: String
        let sliceCaption: String?
        let subtitleBadge: String?
        let primaryRows: [ContenderRow]
        let allRows: [ContenderRow]
        let remainingCount: Int
        var isResolved: Bool = false
        /// #15366: the row that is a finished number market's result, for the first screen.
        var resultRowId: Int? = nil

        var hasAnyLiveNumber: Bool {
            isResolved || allRows.contains { row in
                switch row.displayValue {
                case .chance, .probabilityBound, .won:
                    return true
                case .noRecentProbability, .lost, .out, .resultUnconfirmed, .voided:
                    return false
                }
            }
        }

        var inPlayWithoutRecentPrice: [ContenderRow] {
            allRows.filter { $0.displayValue.hasNoRecentProbability }
        }

        var outRows: [ContenderRow] {
            allRows.filter { $0.displayValue == .out || $0.displayValue == .lost }
        }

        var leadsWithUnpricedInPlay: Bool {
            !isResolved && !hasAnyLiveNumber && !inPlayWithoutRecentPrice.isEmpty
        }

        var listedRows: [ContenderRow] {
            if !isResolved && !hasAnyLiveNumber {
                return []
            }
            return allRows.filter { !$0.displayValue.hasNoRecentProbability }
        }

        var foldedNames: [String] {
            allRows.filter { $0.displayValue.hasNoRecentProbability }.map(\.name)
        }
    }

    struct AttributionModel: Equatable {
        let summary: String
        let chips: [String]
    }

    struct PagePresentation: Equatable {
        let header: HeaderModel
        let narrativeCopy: String?
        let body: BodyModel
        let detailsSheet: DetailsSheetModel
        let attribution: AttributionModel?
    }

    // MARK: - Public Builder

    /// Decision 170-A & Ruling 188: readings older than 30 minutes keep their number
    /// and display `"As of 1:29 PM PT"` (`"As of Nov 12, 4:52 PM PT"` across calendar days);
    /// there is no hard hiding limit for old priced numbers.
    nonisolated static let staleThresholdSeconds: TimeInterval = 30 * 60

    nonisolated static func outcomeObservationDate(_ outcome: FuturesOutcome) -> Date? {
        (outcome.observedAt ?? outcome.lastUpdated)?.asDate
    }

    nonisolated static func isOutcomeStale(_ outcome: FuturesOutcome, now: Date) -> Bool {
        guard let date = outcomeObservationDate(outcome) else {
            return false
        }
        return now.timeIntervalSince(date) > staleThresholdSeconds
    }

    nonisolated static func formatAsOf(
        _ date: Date,
        relativeTo now: Date,
        timeZone: TimeZone = .current
    ) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = timeZone
        if calendar.isDate(date, inSameDayAs: now) {
            formatter.dateFormat = "h:mm a"
        } else if calendar.component(.year, from: date) == calendar.component(.year, from: now) {
            formatter.dateFormat = "MMM d, h:mm a"
        } else {
            formatter.dateFormat = "MMM d, yyyy, h:mm a"
        }
        return "As of \(formatter.string(from: date)) \(clockZoneLabel(for: date, in: timeZone))"
    }

    nonisolated static func outcomeAsOfText(
        _ outcome: FuturesOutcome,
        now: Date,
        timeZone: TimeZone = .current
    ) -> String? {
        guard let date = outcomeObservationDate(outcome),
              now.timeIntervalSince(date) > staleThresholdSeconds else {
            return nil
        }
        return formatAsOf(date, relativeTo: now, timeZone: timeZone)
    }

    nonisolated static func initialOrderedOutcomeIds(for market: FuturesMarketDetail, now: Date = Date()) -> [Int] {
        let shape = classifyShape(market: market)
        let percents = renderedPercentsById(for: market, shape: shape)
        return buildContenderRows(
            market: market,
            shape: shape,
            percents: percents,
            now: now,
            lockedOutcomeOrder: nil
        ).map(\.id)
    }

    nonisolated static func build(
        market: FuturesMarketDetail,
        selectedOutcomeId: Int? = nil,
        now: Date = Date(),
        timeZone: TimeZone = .current,
        lockedOutcomeOrder: [Int]? = nil
    ) -> PagePresentation {
        let shape = classifyShape(market: market)
        let percents = renderedPercentsById(for: market, shape: shape)
        let allRows = buildContenderRows(
            market: market,
            shape: shape,
            percents: percents,
            now: now,
            timeZone: timeZone,
            lockedOutcomeOrder: lockedOutcomeOrder
        )

        let ladderResult = finishedLadderResult15366(market, shape: shape)
        let selectedOutcome = resolveSelectedOutcome(
            market: market,
            selectedOutcomeId: selectedOutcomeId,
            allRows: allRows,
            ladderResult: ladderResult
        )
        let selectedRow = selectedOutcome.flatMap { outcome in
            allRows.first(where: { $0.id == outcome.id })
        }

        let header = buildHeader(
            market: market,
            selectedOutcome: selectedOutcome,
            selectedRow: selectedRow
        )
        let body = buildBody(
            market: market,
            shape: shape,
            allRows: allRows,
            ladderResultId: ladderResult?.id
        )
        let detailsSheet = buildDetailsSheet(
            market: market,
            selectedOutcome: selectedOutcome,
            selectedRow: selectedRow,
            header: header,
            now: now,
            timeZone: timeZone
        )
        let attribution = buildAttribution(market: market)
        let narrative = sanitizeNarrativeCopy(market.hookDescription)

        return PagePresentation(
            header: header,
            narrativeCopy: narrative,
            body: body,
            detailsSheet: detailsSheet,
            attribution: attribution
        )
    }

    // MARK: - Shape Classification (F2)

    nonisolated static func classifyShape(market: FuturesMarketDetail) -> MarketShape {
        let outcomes = market.outcomes
        if outcomes.count <= 1 {
            return .singleLegPredicate
        }
        if isQuantityLadder(outcomes: outcomes, marketName: market.name) {
            return .quantityLadder
        }
        let isSingleNumericalScale = outcomes.count >= 3 && NumericalMarketScaleOrder228.isNumericalScale(
            labels: outcomes.map(\.name),
            explicitSortKeys: outcomes.map(\.sortKey),
            marketType: market.marketType,
            totalOutcomeCount: outcomes.count
        )
        if isSingleNumericalScale {
            return market.mutuallyExclusive == false ? .quantityLadder : .numericalScale
        }
        if market.mutuallyExclusive == false {
            return .participationField
        }
        if outcomes.count == 2 {
            return .twoWayDuel
        }
        return .mutuallyExclusiveField
    }

    nonisolated static func isQuantityLadder(outcomes: [FuturesOutcome], marketName: String) -> Bool {
        guard outcomes.count >= 3 else { return false }
        let leadIn = sharedLeadIn15366(outcomes.map(\.name))
        let parsedCount = outcomes.filter {
            parseThresholdValue(from: rungText15366($0.name, leadIn: leadIn)) != nil
        }.count
        return Double(parsedCount) / Double(outcomes.count) >= 0.6
    }

    /// #15366: the words every row opens with, up to its last comma ("Quill, " in "Quill, 26+ pts").
    /// Nil unless all rows share them, so rows for different players are never read as one ladder.
    nonisolated static func sharedLeadIn15366(_ names: [String]) -> String? {
        let trimmed = names.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
        guard let first = trimmed.first,
              let comma = first.range(of: ", ", options: .backwards) else { return nil }
        let leadIn = String(first[..<comma.upperBound])
        return trimmed.allSatisfy { $0.hasPrefix(leadIn) } ? leadIn : nil
    }

    /// One row's own words after the shared lead-in: "26+ pts".
    nonisolated static func rungText15366(_ name: String, leadIn: String?) -> String {
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let leadIn, trimmed.hasPrefix(leadIn) else { return trimmed }
        return String(trimmed.dropFirst(leadIn.count))
    }

    /// #15366: the result of a finished ladder is the hardest cutoff that came true: the highest won
    /// row for "44+" or "above", the lowest for "under". Nil for every other market, and when the won
    /// rows differ in more than their number. The website's rule is `pickTightestLadderWinner`.
    nonisolated static func finishedLadderResult15366(
        _ market: FuturesMarketDetail,
        shape: MarketShape
    ) -> FuturesOutcome? {
        guard market.status == "resolved", shape == .quantityLadder else { return nil }
        let leadIn = sharedLeadIn15366(market.outcomes.map(\.name))
        var stems: Set<String> = []
        var best: (outcome: FuturesOutcome, cutoff: Double)? = nil
        for outcome in market.outcomes {
            let value = FuturesDetailRowValue.of(outcome, marketStatus: market.status, marketSource: market.source)
            guard case .verdict(.won) = value else { continue }
            let text = rungText15366(outcome.name, leadIn: leadIn)
            guard let cutoff = thresholdValue15366(text) else { return nil }
            let stem = text.lowercased().replacingOccurrences(
                of: ladderNumberPattern15366, with: "#", options: .regularExpression
            )
            stems.insert(stem)
            let isCap = stem.range(of: ladderCapPattern15366, options: .regularExpression) != nil
            guard let current = best else {
                best = (outcome, cutoff)
                continue
            }
            let isHarder = isCap ? (cutoff < current.cutoff) : (cutoff > current.cutoff)
            if isHarder { best = (outcome, cutoff) }
        }
        return stems.count == 1 ? best?.outcome : nil
    }

    nonisolated private static let ladderNumberPattern15366 = #"-?\d[\d,]*(?:\.\d+)?"#
    /// A cutoff the result must stay under, where the lowest won row is the hardest one.
    nonisolated private static let ladderCapPattern15366 =
        #"<|≤|\b(?:under|below|at\s+most|no\s+more\s+than|up\s+to|(?<!no )(?:less|fewer|lower))\b"#

    nonisolated private static func thresholdValue15366(_ rungText: String) -> Double? {
        parseThresholdValue(from: rungText) ?? NumericalMarketScaleOrder228.parseLabelKey(rungText)?.primary
    }

    nonisolated static func parseThresholdValue(from outcomeName: String) -> Double? {
        let trimmed = outcomeName.trimmingCharacters(in: .whitespacesAndNewlines)
        let patterns = [
            #"(?i)^(?:above|over|under|below|at\s+least|more\s+than|fewer\s+than|less\s+than)\s+(-?\d+(?:\.\d+)?)\b"#,
            #"(?i)^(-?\d+(?:\.\d+)?)\+\s*(?:inches|inch|in\b|points|pts|wins|goals|runs|yards|%|degrees|°)"#,
        ]
        for pattern in patterns {
            guard let regex = try? NSRegularExpression(pattern: pattern) else { continue }
            let range = NSRange(trimmed.startIndex..<trimmed.endIndex, in: trimmed)
            if let match = regex.firstMatch(in: trimmed, range: range),
               match.numberOfRanges > 1,
               let numRange = Range(match.range(at: 1), in: trimmed),
               let value = Double(trimmed[numRange]) {
                return value
            }
        }
        return nil
    }

    // MARK: - Whole-Percent Decision (#11990, #11995, #8097)

    nonisolated static func renderedPercentsById(
        for market: FuturesMarketDetail,
        shape: MarketShape
    ) -> [Int: Int] {
        let outcomes = market.outcomes
        // Decision 6-A (#11995): never normalize independent sets, threshold ladders, or
        // unnormalized server pairs (such as 97% + 2% = 99% on #109085). Only apply
        // half-cent complement rounding when a 2-outcome mutually-exclusive pair sits
        // within 0.005 of 1.000 (e.g. 0.595 + 0.405 = 1.000 -> 60% / 40%, #8097).
        if shape == .twoWayDuel, outcomes.count == 2 {
            let ordered = outcomes.sorted { a, b in
                let lhs = a.probability ?? -1
                let rhs = b.probability ?? -1
                if lhs != rhs { return lhs > rhs }
                return a.id < b.id
            }
            if let p0 = ordered[0].probability, let p1 = ordered[1].probability,
               abs((p0 + p1) - 1.0) < 0.005 {
                let printed = renderedCardPercents([p0, p1])
                var result: [Int: Int] = [:]
                for (idx, outcome) in ordered.enumerated() {
                    if let pct = outcome.renderedPercent ?? printed[idx] {
                        result[outcome.id] = pct
                    }
                }
                return result
            }
        }

        var byId: [Int: Int] = [:]
        for outcome in outcomes {
            if let pct = outcome.renderedPercent ?? renderedPercent(outcome.probability) {
                byId[outcome.id] = pct
            }
        }
        return byId
    }

    // MARK: - Contender Rows Builder (Decide 10-C & Decide 80-A)

    nonisolated static func buildContenderRows(
        market: FuturesMarketDetail,
        shape: MarketShape,
        percents: [Int: Int],
        now: Date,
        timeZone: TimeZone = .current,
        lockedOutcomeOrder: [Int]? = nil
    ) -> [ContenderRow] {
        let orderedOutcomes: [FuturesOutcome]
        let leaderOutcomeId: Int?
        let isResolved = market.status == "resolved"
        let leadIn = sharedLeadIn15366(market.outcomes.map(\.name))
        switch shape {
        case .quantityLadder, .numericalScale:
            if let ordered = NumericalMarketScaleOrder228.orderedAll(
                market.outcomes,
                label: { rungText15366($0.name, leadIn: leadIn) },
                probability: \.probability,
                explicitSortKey: \.sortKey,
                marketType: market.marketType,
                isCumulative: shape == .quantityLadder
            ) {
                orderedOutcomes = ordered.map(\.element)
                leaderOutcomeId = ordered.first(where: \.isLeader)?.element.id
            } else {
                orderedOutcomes = market.outcomes.enumerated().sorted { lhs, rhs in
                    let lVal = parseThresholdValue(from: rungText15366(lhs.element.name, leadIn: leadIn))
                    let rVal = parseThresholdValue(from: rungText15366(rhs.element.name, leadIn: leadIn))
                    switch (lVal, rVal) {
                    case let (l?, r?) where l != r:
                        return l < r
                    case (.some, .none):
                        return true
                    case (.none, .some):
                        return false
                    default:
                        return lhs.offset < rhs.offset
                    }
                }.map(\.element)
                leaderOutcomeId = futuresDetailHeroOutcome(market)?.id
            }
        case .singleLegPredicate:
            orderedOutcomes = market.outcomes
            leaderOutcomeId = orderedOutcomes.first?.id
        case .twoWayDuel, .mutuallyExclusiveField, .participationField:
            let naturalSort: (FuturesOutcome, FuturesOutcome) -> Bool = { a, b in
                let aOut = isSettledOutOnOpenMarket(a, isResolved: isResolved)
                let bOut = isSettledOutOnOpenMarket(b, isResolved: isResolved)
                if aOut != bOut { return !aOut }
                if (a.isWinner == true) != (b.isWinner == true) { return a.isWinner == true }
                let lhs = a.probability ?? -1
                let rhs = b.probability ?? -1
                if lhs != rhs { return lhs > rhs }
                let nameCmp = a.name.localizedCompare(b.name)
                if nameCmp != .orderedSame { return nameCmp == .orderedAscending }
                return a.id < b.id
            }
            let naturallyOrdered = market.outcomes.sorted(by: naturalSort)
            leaderOutcomeId = naturallyOrdered.first?.id

            let isSettled = FuturesPriceReconciliation.isSettled(market)
            let rankById: [Int: Int] = {
                guard !isSettled, let lockedOutcomeOrder, !lockedOutcomeOrder.isEmpty else { return [:] }
                return Dictionary(
                    lockedOutcomeOrder.enumerated().map { ($0.element, $0.offset) },
                    uniquingKeysWith: { first, _ in first }
                )
            }()
            if rankById.isEmpty {
                orderedOutcomes = naturallyOrdered
            } else {
                orderedOutcomes = market.outcomes.sorted { a, b in
                    let aOut = isSettledOutOnOpenMarket(a, isResolved: isResolved)
                    let bOut = isSettledOutOnOpenMarket(b, isResolved: isResolved)
                    if aOut != bOut { return !aOut }
                    let ra = rankById[a.id] ?? Int.max
                    let rb = rankById[b.id] ?? Int.max
                    if ra != rb { return ra < rb }
                    return naturalSort(a, b)
                }
            }
        }

        return orderedOutcomes.enumerated().map { index, outcome in
            let openingText = FuturesReadableOpening8313.of(outcome).map { opening in
                "Opening chance \(DiscoverRoundupCardModel.probabilityText(probability: opening, renderedPercent: nil))"
            }
            let threshold = thresholdValue15366(rungText15366(outcome.name, leadIn: leadIn))
            let displayValue = resolveRowDisplayValue(
                outcome: outcome,
                market: market,
                isResolved: isResolved,
                renderedPercent: percents[outcome.id],
                now: now,
                timeZone: timeZone
            )
            return ContenderRow(
                id: outcome.id,
                rank: index + 1,
                name: outcome.name,
                openingText: openingText,
                displayValue: displayValue,
                thresholdValue: threshold,
                isLeading: leaderOutcomeId != nil ? (outcome.id == leaderOutcomeId) : (index == 0)
            )
        }
    }

    /// Settled means settled (#15378): an open-market option whose venue grade is lost
    /// reads as `.out`, never as a live `0%` row with an "As of" timestamp.
    nonisolated static func isSettledOutOnOpenMarket(_ outcome: FuturesOutcome, isResolved: Bool) -> Bool {
        if outcome.isOut == true { return true }
        return !isResolved && outcome.isWinner == false && OutcomeVerdict.isAuthoritative(outcome.resolutionSource)
    }

    nonisolated private static func resolveRowDisplayValue(
        outcome: FuturesOutcome,
        market: FuturesMarketDetail,
        isResolved: Bool,
        renderedPercent: Int?,
        now: Date,
        timeZone: TimeZone
    ) -> RowDisplayValue {
        if isSettledOutOnOpenMarket(outcome, isResolved: isResolved) { return .out }
        let rowValue = FuturesDetailRowValue.of(
            outcome,
            marketStatus: market.status,
            marketSource: market.source
        )
        switch rowValue {
        case .verdict(.won):
            return .won
        case .verdict(.lost):
            return .lost
        case .resultUnknown(let lastRecorded):
            let lastText = lastRecorded.map { formatProbability($0, renderedPercent: renderedPercent) }
            return .resultUnconfirmed(lastRecordedText: lastText)
        case .voided:
            return .voided
        case .price(let prob):
            if isResolved {
                let lastText = formatProbability(prob, renderedPercent: renderedPercent)
                return .resultUnconfirmed(lastRecordedText: lastText)
            }
            // Decision 170-A & Ruling 188 (#12633): an open outcome whose price was last
            // read more than 30 minutes ago keeps its number and shows `"As of 1:29 PM"`
            // (never `"checked"`, never `"stale"`, and never hidden by an age cutoff).
            let pct = renderedPercent ?? Int((prob * 1000 / 10).rounded())
            let formatted = DiscoverRoundupCardModel.probabilityText(
                probability: prob,
                renderedPercent: renderedPercent
            )
            let moveText = outcome.probabilityChange24h.flatMap { futuresHeroMoveText($0) }
            let isUp = outcome.probabilityChange24h.map { $0 > 0 }
            let asOfText = outcomeAsOfText(outcome, now: now, timeZone: timeZone)
            return .chance(
                percent: pct,
                formattedText: formatted,
                rawProbability: prob,
                moveText: moveText,
                isUp: isUp,
                asOfText: asOfText
            )
        case .none:
            if isResolved {
                return .resultUnconfirmed(lastRecordedText: nil)
            }
            if let bound = outcome.openProbabilityBound(marketStatus: market.status) {
                return .probabilityBound(bound)
            }
            return .noRecentProbability(lastRecordedText: nil)
        }
    }

    // MARK: - Selected Outcome & Header Builder (F1)

    nonisolated private static func resolveSelectedOutcome(
        market: FuturesMarketDetail,
        selectedOutcomeId: Int?,
        allRows: [ContenderRow],
        ladderResult: FuturesOutcome?
    ) -> FuturesOutcome? {
        if let selectedOutcomeId,
           let matched = market.outcomes.first(where: { $0.id == selectedOutcomeId }) {
            return matched
        }
        if let ladderResult { return ladderResult }
        // For settled markets, prefer the authoritative winner if present.
        if market.status == "resolved",
           let winnerRow = allRows.first(where: { $0.displayValue.isWon }),
           let winner = market.outcomes.first(where: { $0.id == winnerRow.id }) {
            return winner
        }
        return futuresDetailHeroOutcome(market)
    }

    nonisolated private static func buildHeader(
        market: FuturesMarketDetail,
        selectedOutcome: FuturesOutcome?,
        selectedRow: ContenderRow?
    ) -> HeaderModel {
        let rawCategory = market.llmSportCategory ?? market.category ?? market.sport ?? "Market"
        let categoryName = sportCategoryDisplayName(rawCategory)
        let isResolved = market.status == "resolved"
        let stateLabel = isResolved ? "Settled" : "Open"
        let eyebrow = "\(categoryName) · \(stateLabel)"

        let primaryDisplay = selectedRow?.displayValue ?? (
            isResolved ? .resultUnconfirmed(lastRecordedText: nil) : .noRecentProbability(lastRecordedText: nil)
        )
        let openingChanceText = selectedRow?.openingText

        // #12633 (170-A): the headline carries its own `"As of …"` tag when the selected
        // outcome is older than 30 minutes, rather than attributing `FuturesPriceAge.pricesAsOf`
        // (an unrelated sibling's oldest clock) or printing `"Settled <last_updated>"` in the footer.
        let recordedAtText: String? = nil

        let scheduledResolutionText: String? = CalendarDeadline.format(
            market.resolutionDate,
            style: .monthDayYear
        ).map { text in
            "Scheduled resolution \(text)"
        }

        let sourcePill = VerifiedTitlePresentation.heroSourcePill(market, hero: selectedOutcome)

        return HeaderModel(
            eyebrow: eyebrow,
            categoryName: categoryName,
            stateLabel: stateLabel,
            isResolved: isResolved,
            marketTitle: market.name,
            selectedOutcomeId: selectedOutcome?.id,
            selectedOutcomeName: selectedOutcome?.name,
            primaryDisplay: primaryDisplay,
            openingChanceText: openingChanceText,
            recordedAtText: recordedAtText,
            scheduledResolutionText: scheduledResolutionText,
            sourcePill: sourcePill
        )
    }

    // MARK: - Body Builder (F2 & 16d-3 Domain Framing)

    nonisolated static func domainContextLabel(for market: FuturesMarketDetail) -> String? {
        let rawCat = (market.llmSportCategory ?? market.category ?? market.sport ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased()
        let lowerTitle = market.name.lowercased()
        switch rawCat {
        case "horse_racing", "horseracing", "equestrian":
            return "Race Field"
        case "olympics", "winter_olympics", "summer_olympics":
            return "Medal & Podium Outlook"
        case "poker", "wsop":
            return "Bracelet & Table Field"
        case "awards", "oscars":
            return "Ceremony & Release Outlook"
        case "entertainment":
            let ceremonyOrReleaseWords = [
                "oscar", "academy award", "grammy", "emmy", "tony", "golden globe",
                "bafta", "sag award", "box office", "opening weekend", "gross",
                "album", "movie", "film", "soundtrack", "billboard", "chart",
                "release", "premiere", "award", "ceremony", "best picture",
                "best actor", "best actress", "best director", "best song",
                "nobel", "pulitzer", "booker",
            ]
            return ceremonyOrReleaseWords.contains(where: { lowerTitle.contains($0) })
                ? "Ceremony & Release Outlook"
                : nil
        case "economics", "finance", "macro", "earnings":
            let isEarnings = lowerTitle.contains("earnings")
                || lowerTitle.contains("revenue")
                || lowerTitle.contains("eps")
                || lowerTitle.contains("guidance")
                || lowerTitle.contains("consensus")
            return isEarnings ? "Earnings & Release Outlook" : "Macro & Policy Outlook"
        case "weather", "climate":
            return "Forecast & Threshold Outlook"
        default:
            return nil
        }
    }

    nonisolated private static func buildBody(
        market: FuturesMarketDetail,
        shape: MarketShape,
        allRows: [ContenderRow],
        ladderResultId: Int?
    ) -> BodyModel {
        let domainContext = domainContextLabel(for: market)
        let isResolved = market.status == "resolved"
        switch shape {
        case .twoWayDuel:
            return BodyModel(
                shape: .twoWayDuel,
                domainContext: domainContext,
                sectionTitle: "Side-by-side comparison",
                sliceCaption: nil,
                subtitleBadge: nil,
                primaryRows: Array(allRows.prefix(2)),
                allRows: allRows,
                remainingCount: 0,
                isResolved: isResolved
            )
        case .mutuallyExclusiveField:
            let primary = Array(allRows.prefix(3))
            let remaining = max(0, allRows.count - primary.count)
            // #3721: never present a slice as the whole field; name `Showing top K of N`.
            let sliceCaption = remaining > 0 ? "Showing top \(primary.count) of \(allRows.count)" : nil
            return BodyModel(
                shape: .mutuallyExclusiveField,
                domainContext: domainContext,
                sectionTitle: "Leading contenders",
                sliceCaption: sliceCaption,
                subtitleBadge: nil,
                primaryRows: primary,
                allRows: allRows,
                remainingCount: remaining,
                isResolved: isResolved
            )
        case .participationField:
            let primary = Array(allRows.prefix(6))
            let remaining = max(0, allRows.count - primary.count)
            let sliceCaption = remaining > 0 ? "Showing top \(primary.count) of \(allRows.count)" : nil
            return BodyModel(
                shape: .participationField,
                domainContext: domainContext,
                sectionTitle: "Qualification field",
                sliceCaption: sliceCaption,
                subtitleBadge: "Independent chances · do not add to 100%",
                primaryRows: primary,
                allRows: allRows,
                remainingCount: remaining,
                isResolved: isResolved
            )
        case .quantityLadder:
            return BodyModel(
                shape: .quantityLadder,
                domainContext: domainContext,
                sectionTitle: "Threshold profile",
                sliceCaption: nil,
                subtitleBadge: "Each threshold has its own probability · do not add to 100%",
                primaryRows: allRows,
                allRows: allRows,
                remainingCount: 0,
                isResolved: isResolved,
                resultRowId: ladderResultId
            )
        case .numericalScale:
            return BodyModel(
                shape: .numericalScale,
                domainContext: domainContext,
                sectionTitle: "Outcomes",
                sliceCaption: nil,
                subtitleBadge: nil,
                primaryRows: allRows,
                allRows: allRows,
                remainingCount: 0,
                isResolved: isResolved,
                resultRowId: isResolved ? allRows.first(where: { $0.displayValue.isWon })?.id : nil
            )
        case .singleLegPredicate:
            return BodyModel(
                shape: .singleLegPredicate,
                domainContext: domainContext,
                sectionTitle: "Market outcome",
                sliceCaption: nil,
                subtitleBadge: nil,
                primaryRows: Array(allRows.prefix(1)),
                allRows: allRows,
                remainingCount: 0,
                isResolved: isResolved
            )
        }
    }

    // MARK: - Provenance & Details Sheet Builder (F1)

    nonisolated private static func buildDetailsSheet(
        market: FuturesMarketDetail,
        selectedOutcome: FuturesOutcome?,
        selectedRow: ContenderRow?,
        header: HeaderModel,
        now: Date,
        timeZone: TimeZone
    ) -> DetailsSheetModel {
        let outcomeName = selectedOutcome?.name ?? market.name
        let openingValue: String? = selectedOutcome
            .flatMap(FuturesReadableOpening8313.of)
            .map { DiscoverRoundupCardModel.probabilityText(probability: $0, renderedPercent: nil) }

        let currentLabel: String
        let currentValue: String
        let currentNote: String?
        if header.isResolved {
            currentLabel = "Settlement"
            currentValue = header.primaryDisplay.primaryLabel
            currentNote = "Authoritative venue result. A result is not another historical probability."
        } else {
            currentLabel = "Current reading"
            currentValue = header.primaryDisplay.primaryLabel
            currentNote = selectedOutcome
                .flatMap(outcomeObservationDate)
                .map { formatAsOf($0, relativeTo: now, timeZone: timeZone) }
        }

        let resolutionValue = CalendarDeadline.format(market.resolutionDate, style: .monthDayYear)
        let attributionSummary = SourceLabels.attribution(for: market.bookmakers ?? [])
            ?? header.sourcePill
        let attributionChips = SourceLabels.sportsbookChips(for: market.bookmakers ?? [])
        let trimmedRules = market.description?.trimmingCharacters(in: .whitespacesAndNewlines)
        let rules = (trimmedRules?.isEmpty == false) ? trimmedRules : nil

        return DetailsSheetModel(
            outcomeName: outcomeName,
            marketTitle: market.name,
            openingChanceValue: openingValue,
            openingChanceNote: nil,
            currentOrSettlementLabel: currentLabel,
            currentOrSettlementValue: currentValue,
            currentOrSettlementNote: currentNote,
            scheduledResolutionValue: resolutionValue,
            scheduledResolutionNote: nil,
            attributionSummary: attributionSummary,
            attributionChips: attributionChips,
            settlementRules: rules
        )
    }

    // MARK: - Attribution & Narrative Sanitiser (F4)

    nonisolated private static func buildAttribution(market: FuturesMarketDetail) -> AttributionModel? {
        guard let summary = SourceLabels.attribution(for: market.bookmakers ?? []) else {
            return nil
        }
        let chips = SourceLabels.sportsbookChips(for: market.bookmakers ?? [])
        return AttributionModel(summary: summary, chips: chips)
    }

    nonisolated static func sanitizeNarrativeCopy(_ hook: String?) -> String? {
        guard let trimmed = hook?.trimmingCharacters(in: .whitespacesAndNewlines),
              !trimmed.isEmpty else {
            return nil
        }
        return trimmed
    }

    // MARK: - Chart Agreement Expectation (EvolutionChartView #9387 + Decide 10-C)

    /// Builds the `VerifiedTitleChartExpectation` handed to `EvolutionChartView` on the Atlas
    /// futures page:
    /// - Follows the currently selected or leading headline outcome (`presentation.header.selectedOutcomeId`).
    /// - Withholds `heroProbability` (`nil`) when the headline outcome is stale (`Decide 10-C`:
    ///   `.noRecentProbability`) so a verified-title chart does not claim agreement with a stale
    ///   current probability column.
    nonisolated static func chartExpectation(
        market: FuturesMarketDetail,
        presentation: PagePresentation,
        representation: FuturesRepresentation
    ) -> VerifiedTitleChartExpectation? {
        guard representation != .source else { return nil }
        let selectedOutcome = market.outcomes.first(where: { $0.id == presentation.header.selectedOutcomeId })
            ?? futuresDetailHeroOutcome(market)
        let effectiveProbability: Double?
        switch presentation.header.primaryDisplay {
        case .noRecentProbability, .out, .probabilityBound:
            effectiveProbability = nil
        default:
            effectiveProbability = selectedOutcome?.probability
        }
        return VerifiedTitleChartExpectation(
            representation: market.effectiveRepresentation,
            heroOutcomeId: selectedOutcome?.id,
            heroProbability: effectiveProbability,
            heroContributors: selectedOutcome?.contributingSources ?? []
        )
    }

    /// Outcome IDs whose current probability is withheld in the Atlas header/body (`Decide 10-C`
    /// `.noRecentProbability` after 30 minutes, or `Decide 80-A` settled states `.won`, `.lost`,
    /// `.resultUnconfirmed`). Handed to `EvolutionChartView` so its `Prob` leaderboard column
    /// withholds the current probability (`"—"`) for the exact same outcomes across both `.source`
    /// (`108629`) and `.verifiedTitle` markets.
    nonisolated static func withheldCurrentOutcomeIds(
        presentation: PagePresentation
    ) -> Set<Int> {
        var ids = Set<Int>()
        for row in presentation.body.allRows {
            if case .chance = row.displayValue {
                continue
            }
            ids.insert(row.id)
        }
        if let selectedId = presentation.header.selectedOutcomeId {
            if case .chance = presentation.header.primaryDisplay {
                // Fresh open probability
            } else {
                ids.insert(selectedId)
            }
        }
        return ids
    }

    // MARK: - Ruling 192-A First-Screen Headline & Field Link Helpers

    nonisolated static let firstScreenHeadlineLimit192A = 4

    nonisolated static func isPropMarket192A(_ market: FuturesMarketDetail) -> Bool {
        let hay = "\(market.name) \(market.category ?? "") \(market.llmSportCategory ?? "") \(market.externalId ?? "")".lowercased()
        let propWords = [
            "prop", "touchdown", "scorer", "1+ td", "anytime td", "specials",
            "passing yards", "rushing yards", "receiving yards", "rebounds",
            "assists", "strikeouts", "home run", "shots on goal",
        ]
        return propWords.contains { hay.contains($0) }
    }

    /// #15366: a finished number market has no prices left to choose its four rows by, so it shows
    /// the result with its neighbours: one more cutoff that was reached and two that were not.
    nonisolated private static func rowsAroundResult15366(_ rows: [ContenderRow], resultRowId: Int?) -> [ContenderRow]? {
        guard let resultRowId, let index = rows.firstIndex(where: { $0.id == resultRowId }) else { return nil }
        let wonRowFollows = index + 1 < rows.count && rows[index + 1].displayValue.isWon
        let start = max(0, min(index - (wonRowFollows ? 2 : 1), rows.count - firstScreenHeadlineLimit192A))
        return Array(rows.dropFirst(start).prefix(firstScreenHeadlineLimit192A))
    }

    nonisolated static func firstScreenHeadlineRows192A(for body: BodyModel) -> [ContenderRow] {
        let listedRows = body.listedRows
        if let around = rowsAroundResult15366(listedRows, resultRowId: body.resultRowId) { return around }
        switch body.shape {
        case .twoWayDuel:
            return Array(listedRows.prefix(2))
        case .singleLegPredicate:
            return Array(listedRows.prefix(1))
        case .mutuallyExclusiveField, .participationField:
            return Array(listedRows.prefix(firstScreenHeadlineLimit192A))
        case .quantityLadder:
            guard listedRows.count > firstScreenHeadlineLimit192A else { return listedRows }
            let pickedIds = Set(
                listedRows.enumerated().sorted { lhs, rhs in
                    let lp = lhs.element.displayValue.rawProbabilityValue
                    let rp = rhs.element.displayValue.rawProbabilityValue
                    switch (lp, rp) {
                    case let (l?, r?):
                        let ld = abs(l - 0.5)
                        let rd = abs(r - 0.5)
                        if abs(ld - rd) > 1e-9 { return ld < rd }
                        if abs(l - r) > 1e-9 { return l > r }
                        return lhs.offset < rhs.offset
                    case (.some, .none): return true
                    case (.none, .some): return false
                    case (.none, .none): return lhs.offset < rhs.offset
                    }
                }
                .prefix(firstScreenHeadlineLimit192A)
                .map(\.element.id)
            )
            return listedRows.filter { pickedIds.contains($0.id) }
        case .numericalScale:
            guard listedRows.count > firstScreenHeadlineLimit192A else { return listedRows }
            let pickedIds = Set(
                listedRows.enumerated().sorted { lhs, rhs in
                    let lp = lhs.element.displayValue.rawProbabilityValue ?? -1
                    let rp = rhs.element.displayValue.rawProbabilityValue ?? -1
                    if abs(lp - rp) > 1e-9 { return lp > rp }
                    return lhs.offset < rhs.offset
                }
                .prefix(firstScreenHeadlineLimit192A)
                .map(\.element.id)
            )
            return listedRows.filter { pickedIds.contains($0.id) }
        }
    }

    /// `#15378` Fault 4: the names the chart draws. While a market is open, an option that is
    /// out has no line; a settled market keeps the lines of its result.
    nonisolated static func chartContenderNames15378(for body: BodyModel) -> [String] {
        let rows = firstScreenHeadlineRows192A(for: body)
        guard !body.isResolved else { return rows.map(\.name) }
        return rows.compactMap { row -> String? in
            switch row.displayValue {
            case .out, .lost:
                return nil
            default:
                return row.name
            }
        }
    }

    /// #14373 — First-screen inline chart only plots the headline contenders (<= 4).
    /// Request `top = 10` instead of `50` whenever all headline contenders sit inside
    /// the top 10 by probability, avoiding a 6.5x slower 50-outcome timeline rebuild.
    nonisolated static func firstScreenTimelineTop192A(
        market: FuturesMarketDetail,
        headlineRows: [ContenderRow]
    ) -> Int {
        guard !headlineRows.isEmpty else { return 10 }
        let top10Ids = Set(
            market.outcomes
                .sorted { lhs, rhs in
                    let lp = lhs.probability ?? -1
                    let rp = rhs.probability ?? -1
                    if abs(lp - rp) > 1e-9 { return lp > rp }
                    return lhs.id < rhs.id
                }
                .prefix(10)
                .map(\.id)
        )
        return headlineRows.allSatisfy { top10Ids.contains($0.id) } ? 10 : 50
    }

    nonisolated static func allFieldLinkLabel192A(
        market: FuturesMarketDetail,
        body: BodyModel
    ) -> String? {
        let headlineRows = firstScreenHeadlineRows192A(for: body)
        let totalListedCount: Int
        let shownCount: Int
        if body.leadsWithUnpricedInPlay {
            let inPlayCount = body.inPlayWithoutRecentPrice.count
            guard inPlayCount > firstScreenHeadlineLimit192A else { return nil }
            totalListedCount = body.allRows.count
            shownCount = min(firstScreenHeadlineLimit192A, inPlayCount)
        } else {
            totalListedCount = body.listedRows.count
            shownCount = headlineRows.count
            guard totalListedCount > shownCount else { return nil }
        }
        let noun: String
        if isPropMarket192A(market) {
            noun = "props"
        } else if body.shape == .quantityLadder {
            noun = "thresholds"
        } else {
            let cat = (market.llmSportCategory ?? market.category ?? market.sport ?? "").lowercased()
            let title = market.name.lowercased()
            let teamSports: Set<String> = ["football", "basketball", "baseball", "hockey", "soccer"]
            let playerAwardWords = ["mvp", "heisman", "rookie", "coach", "cy young", "hart", "vezina", "ballon", "player"]
            if teamSports.contains(cat) && !playerAwardWords.contains(where: { title.contains($0) }) {
                noun = "teams"
            } else {
                noun = "outcomes"
            }
        }
        return "All \(totalListedCount) \(noun) ›"
    }

    nonisolated private static let sportsChampionshipCategories192A: Set<String> = [
        "basketball", "football", "baseball", "hockey", "soccer",
        "golf", "mma", "boxing", "tennis", "cricket", "motorsports", "motorsport",
        "americanfootball", "icehockey", "olympics", "rugby", "rugbyleague",
        "rugbyunion", "aussierules", "afl", "lacrosse", "esports", "wrestling",
        "cycling", "rodeo", "pickleball", "sports",
        "ufc", "bellator", "pfl", "f1", "formula1", "motogp", "nascar", "indycar",
    ]

    /// #14488 item 3: `"Title Odds History"` is strictly for sports championship markets,
    /// never non-sports `"winner"` or `"title"` markets (e.g. politics elections or entertainment).
    nonisolated static func isSportsChampionshipCategory192A(_ market: FuturesMarketDetail) -> Bool {
        let candidates = [market.llmSportCategory, market.category, market.sport]
        for raw in candidates {
            guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(),
                  !trimmed.isEmpty else { continue }
            let root = trimmed.split(separator: "_").first.map(String.init) ?? trimmed
            if sportsChampionshipCategories192A.contains(trimmed)
                || sportsChampionshipCategories192A.contains(root) {
                return true
            }
        }
        return false
    }

    nonisolated static func chartCardTitle192A(
        market: FuturesMarketDetail,
        shape: MarketShape
    ) -> String {
        let lower = market.name.lowercased()
        if isPropMarket192A(market) {
            if lower.contains("touchdown") { return "Touchdown Chance" }
            return "Prop History"
        }
        let playerAwardWords = ["mvp", "heisman", "rookie", "coach", "cy young", "hart", "vezina", "ballon", "player"]
        if shape == .mutuallyExclusiveField
            && isSportsChampionshipCategory192A(market)
            && !playerAwardWords.contains(where: { lower.contains($0) })
            && (lower.contains("champion") || lower.contains("winner") || lower.contains("title")) {
            return "Title Odds History"
        }
        return "Chance over time"
    }

    /// What the card says under the chart about how its lines go together, or nil when there is
    /// nothing to say. The range on screen is the chart's own caption (#14007): only the chart
    /// knows what came back.
    nonisolated static func chartFooterCaption192A(
        market: FuturesMarketDetail,
        shape: MarketShape
    ) -> String? {
        if isPropMarket192A(market) && shape == .participationField {
            return "Each player graded independently"
        }
        switch shape {
        case .participationField:
            return "Independent chances"
        case .quantityLadder:
            return "Each threshold has its own probability"
        case .twoWayDuel, .mutuallyExclusiveField, .numericalScale, .singleLegPredicate:
            return nil
        }
    }

    // MARK: - Formatting Helpers

    nonisolated private static let timestampFormatter: DateFormatter = {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = TimeZone(identifier: "America/Los_Angeles") ?? .current
        formatter.dateFormat = "MMM d, h:mm a 'PT'"
        return formatter
    }()
}

// MARK: - SwiftUI Views (F1, F2, F4 + Ruling 192-A First Screen)

struct FuturesAtlasPageView11666: View {
    let market: FuturesMarketDetail
    let marketId: Int
    let shareMessage: String
    let onShare: () -> Void
    let golfTournamentStart: String?
    let golfTournamentEnd: String?
    let chartRefreshToken: Int
    let representation: FuturesRepresentation
    var pairedMetricSet: PairedMetricSet? = nil
    var preloadedPairedImages: [String: PairedPlatformImage] = [:]
    var preloadedTimeline: ProbabilityTimelineResponse? = nil
    var referenceNow: Date? = nil
    var lockedOutcomeOrder: [Int] = []

    @State private var selectedOutcomeId: Int? = nil
    @State private var loadedTimelineOutcomes: [TimelineOutcomeMeta]? = nil
    @State private var showDetailsSheet = false
    @State private var showFullFieldSheet = false

    var body: some View {
        let effectiveTimelineOutcomes = preloadedTimeline?.outcomes ?? loadedTimelineOutcomes
        let presentation = FuturesAtlasPresentation11666.build(
            market: market,
            selectedOutcomeId: selectedOutcomeId,
            now: referenceNow ?? Date(),
            lockedOutcomeOrder: lockedOutcomeOrder
        )
        let headlineRows = FuturesAtlasPresentation11666.firstScreenHeadlineRows192A(for: presentation.body)
        let unpricedInPlayRows: [FuturesAtlasPresentation11666.ContenderRow] = presentation.body.leadsWithUnpricedInPlay
            ? Array(presentation.body.inPlayWithoutRecentPrice.prefix(FuturesAtlasPresentation11666.firstScreenHeadlineLimit192A))
            : []
        let outNames: [String] = presentation.body.leadsWithUnpricedInPlay
            ? presentation.body.outRows.map(\.name)
            : []
        let allFieldLabel = FuturesAtlasPresentation11666.allFieldLinkLabel192A(
            market: market,
            body: presentation.body
        )

        VStack(alignment: .leading, spacing: 12) {
            FuturesAtlasHeadlineCard192A(
                market: market,
                header: presentation.header,
                headlineRows: headlineRows,
                allFieldLabel: allFieldLabel,
                isNumericallyOrdered: presentation.body.shape.isNumericallyOrdered,
                timelineOutcomes: effectiveTimelineOutcomes,
                onOpenDetails: { showDetailsSheet = true },
                onOpenFullField: { showFullFieldSheet = true },
                foldedNames: presentation.body.foldedNames,
                unpricedInPlayRows: unpricedInPlayRows,
                outNames: outNames
            )
            .contextualTipHero10876(type: "future", id: marketId, scrollSpace: FuturesDetailView.scrollSpace)

            if market.outcomePricesAreIndependent == true {
                Text("Each row is its own market.")
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondary)
            }

            if let pairedSet = pairedMetricSet, !pairedSet.entries.isEmpty {
                DiscoverPairedMetricCardView(
                    set: pairedSet,
                    form: .pairedBarsTop5Expandable,
                    initialExpanded: true,
                    currentMarketId: marketId,
                    allowsRouteLinks: true,
                    preloadedImages: preloadedPairedImages
                )
            }

            if presentation.body.leadsWithUnpricedInPlay {
                NoRecentProbabilityChartCard15378(
                    title: FuturesAtlasPresentation11666.chartCardTitle192A(
                        market: market,
                        shape: presentation.body.shape
                    )
                )
            } else if !market.outcomes.isEmpty {
                EvolutionChartView(
                    marketId: marketId,
                    hours: 168,
                    height: EvolutionChartView.defaultFirstScreenHeight192A,
                    tournamentStart: golfTournamentStart,
                    tournamentEnd: golfTournamentEnd,
                    refreshToken: chartRefreshToken,
                    representation: representation,
                    expectation: FuturesAtlasPresentation11666.chartExpectation(
                        market: market,
                        presentation: presentation,
                        representation: representation
                    ),
                    withheldCurrentOutcomeIds: FuturesAtlasPresentation11666.withheldCurrentOutcomeIds(
                        presentation: presentation
                    ),
                    firstScreenCompact192A: true,
                    chartTitle192A: FuturesAtlasPresentation11666.chartCardTitle192A(
                        market: market,
                        shape: presentation.body.shape
                    ),
                    headlineContenderNames: FuturesAtlasPresentation11666.chartContenderNames15378(
                        for: presentation.body
                    ),
                    footerCaption192A: FuturesAtlasPresentation11666.chartFooterCaption192A(
                        market: market,
                        shape: presentation.body.shape
                    ),
                    allFieldButtonLabel: allFieldLabel,
                    onOpenAllField: allFieldLabel != nil ? { showFullFieldSheet = true } : nil,
                    preloadedTimeline: preloadedTimeline,
                    referenceNow: referenceNow,
                    onTimelineOutcomesLoaded: { outcomes in
                        loadedTimelineOutcomes = outcomes
                    },
                    firstScreenOutcomeLimit192A: FuturesAtlasPresentation11666.firstScreenTimelineTop192A(
                        market: market,
                        headlineRows: headlineRows
                    )
                )
            }

            if let narrative = presentation.narrativeCopy {
                Text(narrative)
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondary)
                    .lineSpacing(3)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(14)
                    .background(DS.cardBg)
                    .clipShape(RoundedRectangle(cornerRadius: 12))
                    .overlay(
                        RoundedRectangle(cornerRadius: 12)
                            .stroke(DS.border, lineWidth: 0.5)
                    )
            }

            if EventAtlasRacingCards11666.applies(market: market) {
                EventAtlasRacingSectionView11666(market: market)
            }
        }
        .padding(.horizontal, 16)
        .padding(.top, 10)
        .onChange(of: marketId) { _, _ in
            loadedTimelineOutcomes = nil
        }
        .sheet(isPresented: $showDetailsSheet) {
            FuturesAtlasDetailsSheetView11666(details: presentation.detailsSheet)
        }
        .sheet(isPresented: $showFullFieldSheet) {
            FuturesAtlasFullFieldSheetView11666(
                marketTitle: presentation.header.marketTitle,
                subtitleBadge: presentation.body.subtitleBadge,
                rows: presentation.body.allRows,
                selectedOutcomeId: presentation.header.selectedOutcomeId,
                showsRank: !presentation.body.shape.isNumericallyOrdered,
                leadsWithUnpricedInPlay: presentation.body.leadsWithUnpricedInPlay,
                onSelectOutcome: { id in
                    selectedOutcomeId = id
                    showFullFieldSheet = false
                }
            )
        }
    }
}

struct FuturesAtlasHeadlineCard192A: View {
    let market: FuturesMarketDetail
    let header: FuturesAtlasPresentation11666.HeaderModel
    let headlineRows: [FuturesAtlasPresentation11666.ContenderRow]
    let allFieldLabel: String?
    var isNumericallyOrdered: Bool = false
    var timelineOutcomes: [TimelineOutcomeMeta]? = nil
    let onOpenDetails: () -> Void
    let onOpenFullField: () -> Void
    var foldedNames: [String] = []
    var unpricedInPlayRows: [FuturesAtlasPresentation11666.ContenderRow] = []
    var outNames: [String] = []

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private var cleanEyebrow: String {
        if header.isResolved {
            return "\(header.categoryName) · Final"
        }
        if FuturesAtlasPresentation11666.isPropMarket192A(market) {
            return "\(header.categoryName) Props"
        }
        if let domain = FuturesAtlasPresentation11666.domainContextLabel(for: market) {
            return "\(header.categoryName) · \(domain)"
        }
        return header.categoryName
    }

    private func contenderColor(for row: FuturesAtlasPresentation11666.ContenderRow, index: Int) -> Color {
        Color(
            hex: EvolutionOutcomeColour.markHex(
                name: row.name,
                outcomes: timelineOutcomes,
                index: index,
                colorScheme: colorScheme
            )
        )
    }

    /// The letters printed on a contender's colour. White on the deep light-mode colours; the
    /// lighter dark-mode ones take black or white, whichever reads better (#13764).
    private func badgeLetterInk(on color: Color) -> Color {
        colorScheme == .dark ? TeamLogoView.initialsBackdropFill(for: color, isDarkAppearance: true) : .white
    }

    nonisolated static func matchingTimelineOutcome(
        for name: String,
        outcomeId: Int? = nil,
        in timelineOutcomes: [TimelineOutcomeMeta]?
    ) -> TimelineOutcomeMeta? {
        guard let timelineOutcomes else { return nil }
        if let outcomeId, let byId = timelineOutcomes.first(where: { $0.id == outcomeId }) {
            return byId
        }
        return timelineOutcomes.first(where: { $0.name == name })
    }

    /// Prefer the server-served short code (`CAR`, `COL`, `FLA`, `MIL`, `SD`)
    /// from `/probability-timeline` outcomes when present, refusing result words
    /// and falling back to `TeamShortName.futuresBadgeInitials` when absent.
    nonisolated static func resolvedBadgeInitials(
        for name: String,
        outcomeId: Int? = nil,
        sportKey: String? = nil,
        timelineOutcomes: [TimelineOutcomeMeta]?
    ) -> String {
        if let served = matchingTimelineOutcome(for: name, outcomeId: outcomeId, in: timelineOutcomes)?
            .abbreviation?
            .trimmingCharacters(in: .whitespacesAndNewlines),
           !served.isEmpty
        {
            return TeamShortName.refusingResultWord(served, name: name, sportKey: sportKey)
        }
        return TeamShortName.futuresBadgeInitials(name)
    }

    private func badgeInitials(for name: String, outcomeId: Int? = nil) -> String {
        Self.resolvedBadgeInitials(
            for: name,
            outcomeId: outcomeId,
            sportKey: market.sport,
            timelineOutcomes: timelineOutcomes
        )
    }

    var body: some View {
        let emptyOptionsMessage = FuturesAtlasPresentation11666.emptyOptionsMessage(for: market)
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .center, spacing: 8) {
                Text(cleanEyebrow)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.textSecondary)
                    .lineLimit(nil)
                    .multilineTextAlignment(.leading)
                    .fixedSize(horizontal: false, vertical: true)

                Spacer(minLength: 4)

                if !header.isResolved, emptyOptionsMessage == nil, header.primaryDisplay.asOfText == nil {
                    EkgTraceShape(beating: true)
                        .stroke(style: StrokeStyle(lineWidth: 1.5, lineCap: .round, lineJoin: .round))
                        .foregroundStyle(DS.emerald)
                        .frame(width: 26, height: 9)
                        .accessibilityHidden(true)
                }

                Button(action: onOpenDetails) {
                    Image(systemName: "info.circle")
                        .font(.subheadline)
                        .foregroundStyle(DS.textSecondary)
                        .frame(width: 28, height: 28)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Market and provenance details")
            }

            if dynamicTypeSize > .large {
                VStack(alignment: .leading, spacing: 4) {
                    Text(header.marketTitle)
                        .font(.headline.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                    if emptyOptionsMessage == nil, let allFieldLabel {
                        Button(action: onOpenFullField) {
                            Text(allFieldLabel)
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(Color.blue)
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("futures-all-field-header-button-192a")
                    }
                }
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(header.marketTitle)
                        .font(.headline.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 6)
                    if emptyOptionsMessage == nil, let allFieldLabel {
                        Button(action: onOpenFullField) {
                            Text(allFieldLabel)
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(Color.blue)
                                .fixedSize(horizontal: true, vertical: false)
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("futures-all-field-header-button-192a")
                    }
                }
            }

            if let emptyOptionsMessage {
                Text(emptyOptionsMessage)
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.top, 2)
                    .accessibilityIdentifier("futures-no-options-note-13916")
            } else if !unpricedInPlayRows.isEmpty {
                VStack(alignment: .leading, spacing: 8) {
                    Text(EventAtlasStates11666.noRecentPrice)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("futures-no-recent-probability-heading")

                    ForEach(Array(unpricedInPlayRows.enumerated()), id: \.element.id) { idx, row in
                        unpricedInPlayRow(row, index: idx)
                        if idx < unpricedInPlayRows.count - 1 {
                            Divider()
                                .overlay(DS.border.opacity(0.6))
                        }
                    }
                }
                .padding(.top, 2)

                OutOutcomesDisclosure15378(names: outNames)
            } else {
                VStack(spacing: 6) {
                    let pricedHeadlineCount = headlineRows.filter {
                        if case .chance = $0.displayValue { return true }
                        return false
                    }.count
                    if MarketChanceLabel14518.showsOutcomeColumnHeading(
                        pricedOutcomeCount: pricedHeadlineCount,
                        isResolved: header.isResolved
                    ) {
                        HStack {
                            Spacer(minLength: 0)
                            Text(MarketChanceLabel14518.outcomeColumnHeading)
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(DS.textSecondaryReadable)
                                .lineLimit(1)
                                .accessibilityAddTraits(.isHeader)
                        }
                    }
                    ForEach(Array(headlineRows.enumerated()), id: \.element.id) { idx, row in
                        contenderHeadlineRow(row, index: idx)
                        if idx < headlineRows.count - 1 {
                            Divider()
                                .overlay(DS.border.opacity(0.6))
                        }
                    }
                }
                .padding(.top, 2)

                NoRecentProbabilityOutcomes(names: foldedNames, hasListedOutcomes: !headlineRows.isEmpty)
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 12)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(DS.border, lineWidth: 0.75)
        )
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("futures-headline-card-192a")
    }

    @ViewBuilder
    private func unpricedInPlayRow(
        _ row: FuturesAtlasPresentation11666.ContenderRow,
        index: Int
    ) -> some View {
        let color = contenderColor(for: row, index: index)
        let timelineMeta = Self.matchingTimelineOutcome(
            for: row.name,
            outcomeId: row.id,
            in: timelineOutcomes
        )
        HStack(spacing: 8) {
            contenderMark(
                name: row.name,
                outcomeId: row.id,
                logoURL: timelineMeta?.logoSmall,
                servedAbbreviation: timelineMeta?.abbreviation,
                color: color
            )
            Text(row.name)
                .font(.subheadline.weight(.medium))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .padding(.vertical, 2)
    }

    @ViewBuilder
    private func contenderHeadlineRow(
        _ row: FuturesAtlasPresentation11666.ContenderRow,
        index: Int
    ) -> some View {
        let color = contenderColor(for: row, index: index)
        let timelineMeta = Self.matchingTimelineOutcome(
            for: row.name,
            outcomeId: row.id,
            in: timelineOutcomes
        )
        let logoURL = timelineMeta?.logoSmall
        let servedAbbreviation = timelineMeta?.abbreviation

        let showChanceWord = headlineRows.count == 1

        if dynamicTypeSize >= .xxLarge {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 8) {
                    contenderMark(
                        name: row.name,
                        outcomeId: row.id,
                        logoURL: logoURL,
                        servedAbbreviation: servedAbbreviation,
                        color: color
                    )
                    Text(row.name)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                HStack(spacing: 8) {
                    rowSecondaryContext(row)
                    Spacer()
                    rowPrimaryValue(row, color: color, showChanceWord: showChanceWord)
                }
            }
            .padding(.vertical, 2)
        } else {
            HStack(spacing: 8) {
                contenderMark(
                    name: row.name,
                    outcomeId: row.id,
                    logoURL: logoURL,
                    servedAbbreviation: servedAbbreviation,
                    color: color
                )
                Text(row.name)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(DS.textPrimary)
                    .lineLimit(1)
                Spacer(minLength: 6)
                rowSecondaryContext(row)
                rowPrimaryValue(row, color: color, showChanceWord: showChanceWord)
                    .frame(minWidth: 46, alignment: .trailing)
            }
            .padding(.vertical, 2)
        }
    }

    @ViewBuilder
    private func contenderMark(
        name: String,
        outcomeId: Int,
        logoURL: String?,
        servedAbbreviation: String?,
        color: Color
    ) -> some View {
        if let logoURL, !logoURL.isEmpty {
            TeamLogoView(
                url: logoURL,
                teamName: name,
                color: color,
                size: 22,
                sportKey: market.sport,
                abbreviation: servedAbbreviation
            )
        } else if isNumericallyOrdered {
            Circle()
                .fill(color)
                .frame(width: 10, height: 10)
                .frame(width: 16, height: 22)
        } else {
            Text(badgeInitials(for: name, outcomeId: outcomeId))
                .font(.system(size: 8.5, weight: .bold))
                .foregroundStyle(badgeLetterInk(on: color))
                .lineLimit(1)
                .minimumScaleFactor(0.65)
                .frame(width: 22, height: 22)
                .background(Circle().fill(color))
        }
    }

    @ViewBuilder
    private func rowSecondaryContext(_ row: FuturesAtlasPresentation11666.ContenderRow) -> some View {
        if let asOfText = row.displayValue.asOfText {
            Text(asOfText)
                .font(.caption2.monospacedDigit())
                .foregroundStyle(DS.textMuted)
        } else if case .chance(_, _, _, let moveText?, let isUp?, _) = row.displayValue {
            Text("\(isUp ? "↑" : "↓")\(moveText)")
                .font(.caption2.weight(.medium).monospacedDigit())
                .foregroundStyle(DS.textMuted)
        }
    }

    @ViewBuilder
    private func rowPrimaryValue(
        _ row: FuturesAtlasPresentation11666.ContenderRow,
        color: Color,
        showChanceWord: Bool
    ) -> some View {
        switch row.displayValue {
        case .chance(_, let formattedText, _, _, _, _):
            Text(showChanceWord ? "\(formattedText) \(MarketChanceLabel14518.unitWord)" : formattedText)
                .font(.callout.weight(.bold).monospacedDigit())
                .foregroundStyle(color)
                .lineLimit(1)
                .fixedSize(horizontal: true, vertical: false)
                .accessibilityLabel(
                    showChanceWord
                        ? "\(spokenProbabilityText(formattedText)) \(MarketChanceLabel14518.unitWord)"
                        : spokenProbabilityText(formattedText)
                )
        case .won:
            Text(row.displayValue.primaryLabel)
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.emerald)
        case .lost, .out, .noRecentProbability, .resultUnconfirmed, .voided:
            Text(row.displayValue.primaryLabel)
                .font(.caption.weight(.medium))
                .foregroundStyle(DS.textSecondary)
        case .probabilityBound(let bound):
            Text(bound)
                .font(.callout.weight(.bold).monospacedDigit())
                .foregroundStyle(color)
                .accessibilityLabel(spokenProbabilityText(bound))
        }
    }
}

struct FuturesAtlasHeaderCardView11666: View {
    let header: FuturesAtlasPresentation11666.HeaderModel
    let marketId: Int
    let marketName: String
    let shareMessage: String
    let onShare: () -> Void
    let onOpenDetails: () -> Void

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private var headerPrimaryText: String {
        if case .chance(_, let formattedText, _, _, _, _) = header.primaryDisplay {
            return "\(formattedText) \(MarketChanceLabel14518.unitWord)"
        }
        return header.primaryDisplay.primaryLabel
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if dynamicTypeSize >= .xxLarge {
                VStack(alignment: .leading, spacing: 8) {
                    Text(header.eyebrow.uppercased())
                        .font(.caption2.weight(.semibold))
                        .tracking(0.6)
                        .foregroundStyle(DS.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)

                    HStack(spacing: 8) {
                        if let pill = header.sourcePill {
                            Text(pill)
                                .font(.caption2.weight(.semibold))
                                .foregroundStyle(DS.textSecondary)
                                .padding(.horizontal, 8)
                                .padding(.vertical, 3)
                                .background(DS.trackBg, in: Capsule())
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        Button(action: onOpenDetails) {
                            HStack(spacing: 4) {
                                Image(systemName: "info.circle")
                                    .font(.caption.weight(.semibold))
                                Text("Details")
                                    .font(.caption.weight(.semibold))
                            }
                            .foregroundStyle(DS.textSecondary)
                            .padding(.horizontal, 8)
                            .padding(.vertical, 4)
                            .background(DS.trackBg, in: Capsule())
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("Market and provenance details")
                    }
                }
            } else {
                HStack(alignment: .center, spacing: 8) {
                    Text(header.eyebrow.uppercased())
                        .font(.caption2.weight(.semibold))
                        .tracking(0.6)
                        .foregroundStyle(DS.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)

                    Spacer(minLength: 4)

                    if let pill = header.sourcePill {
                        Text(pill)
                            .font(.caption2.weight(.semibold))
                            .foregroundStyle(DS.textSecondary)
                            .padding(.horizontal, 8)
                            .padding(.vertical, 3)
                            .background(DS.trackBg, in: Capsule())
                    }

                    Button(action: onOpenDetails) {
                        HStack(spacing: 4) {
                            Image(systemName: "info.circle")
                                .font(.caption.weight(.semibold))
                            Text("Details")
                                .font(.caption.weight(.semibold))
                        }
                        .foregroundStyle(DS.textSecondary)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 4)
                        .background(DS.trackBg, in: Capsule())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Market and provenance details")
                }
            }

            Text(header.marketTitle)
                .font(.title3.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            VStack(alignment: .leading, spacing: 4) {
                if dynamicTypeSize >= .xxLarge {
                    VStack(alignment: .leading, spacing: 4) {
                        HStack(alignment: .firstTextBaseline, spacing: 10) {
                            Text(headerPrimaryText)
                                .font(primaryValueFont)
                                .foregroundStyle(primaryValueColor)
                                .monospacedDigit()
                                .fixedSize(horizontal: false, vertical: true)

                            if case .chance(_, _, _, let moveText?, let isUp?, _) = header.primaryDisplay {
                                HStack(spacing: 2) {
                                    Image(systemName: isUp ? "arrow.up" : "arrow.down")
                                        .font(.caption2.weight(.bold))
                                    Text(moveText)
                                        .font(.caption.weight(.semibold))
                                        .monospacedDigit()
                                }
                                .foregroundStyle(isUp ? DS.emerald : DS.danger)
                                .padding(.horizontal, 6)
                                .padding(.vertical, 2)
                                .background((isUp ? DS.emerald : DS.danger).opacity(0.12), in: Capsule())
                            }
                        }

                        if let asOfText = header.primaryDisplay.asOfText {
                            Text(asOfText)
                                .font(.caption.monospacedDigit())
                                .foregroundStyle(DS.textMuted)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                } else {
                    ViewThatFits(in: .horizontal) {
                        HStack(alignment: .firstTextBaseline, spacing: 10) {
                            Text(headerPrimaryText)
                                .font(primaryValueFont)
                                .foregroundStyle(primaryValueColor)
                                .monospacedDigit()
                                .fixedSize(horizontal: true, vertical: true)

                            if case .chance(_, _, _, let moveText?, let isUp?, _) = header.primaryDisplay {
                                HStack(spacing: 2) {
                                    Image(systemName: isUp ? "arrow.up" : "arrow.down")
                                        .font(.caption2.weight(.bold))
                                    Text(moveText)
                                        .font(.caption.weight(.semibold))
                                        .monospacedDigit()
                                }
                                .foregroundStyle(isUp ? DS.emerald : DS.danger)
                                .padding(.horizontal, 6)
                                .padding(.vertical, 2)
                                .background((isUp ? DS.emerald : DS.danger).opacity(0.12), in: Capsule())
                                .fixedSize(horizontal: true, vertical: true)
                            }

                            if let asOfText = header.primaryDisplay.asOfText {
                                Text(asOfText)
                                    .font(.caption.monospacedDigit())
                                    .foregroundStyle(DS.textMuted)
                                    .fixedSize(horizontal: true, vertical: true)
                            }
                        }

                        VStack(alignment: .leading, spacing: 4) {
                            HStack(alignment: .firstTextBaseline, spacing: 10) {
                                Text(headerPrimaryText)
                                    .font(primaryValueFont)
                                    .foregroundStyle(primaryValueColor)
                                    .monospacedDigit()
                                    .fixedSize(horizontal: false, vertical: true)

                                if case .chance(_, _, _, let moveText?, let isUp?, _) = header.primaryDisplay {
                                    HStack(spacing: 2) {
                                        Image(systemName: isUp ? "arrow.up" : "arrow.down")
                                            .font(.caption2.weight(.bold))
                                        Text(moveText)
                                            .font(.caption.weight(.semibold))
                                            .monospacedDigit()
                                    }
                                    .foregroundStyle(isUp ? DS.emerald : DS.danger)
                                    .padding(.horizontal, 6)
                                    .padding(.vertical, 2)
                                    .background((isUp ? DS.emerald : DS.danger).opacity(0.12), in: Capsule())
                                }
                            }

                            if let asOfText = header.primaryDisplay.asOfText {
                                Text(asOfText)
                                    .font(.caption.monospacedDigit())
                                    .foregroundStyle(DS.textMuted)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                        }
                    }
                }

                if let outcomeName = header.selectedOutcomeName {
                    Text(outcomeName)
                        .font(.headline.weight(.semibold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                }

                if let openingText = header.openingChanceText {
                    Text(openingText)
                        .font(.caption.monospacedDigit())
                        .foregroundStyle(DS.textMuted)
                }
            }

            Divider()
                .overlay(DS.border)

            if dynamicTypeSize >= .xxLarge {
                VStack(alignment: .leading, spacing: 8) {
                    if let recorded = header.recordedAtText {
                        Text(recorded)
                            .font(.caption2.monospacedDigit())
                            .foregroundStyle(DS.textMuted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if let resolution = header.scheduledResolutionText {
                        Text(resolution)
                            .font(.caption2.monospacedDigit())
                            .foregroundStyle(DS.textSecondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    ShareLink(
                        item: URL(string: futuresShareURL(marketId, surface: .page)) ?? bainLuckFallbackURL,
                        subject: Text(marketName),
                        message: Text(shareMessage)
                    ) {
                        Label("Share", systemImage: "square.and.arrow.up")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(DS.textSecondary)
                            .padding(.horizontal, 10)
                            .padding(.vertical, 5)
                            .background(DS.trackBg, in: Capsule())
                    }
                    .recordsShareOpened { onShare() }
                }
            } else {
                HStack(alignment: .center, spacing: 12) {
                    VStack(alignment: .leading, spacing: 2) {
                        if let recorded = header.recordedAtText {
                            Text(recorded)
                                .font(.caption2.monospacedDigit())
                                .foregroundStyle(DS.textMuted)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        if let resolution = header.scheduledResolutionText {
                            Text(resolution)
                                .font(.caption2.monospacedDigit())
                                .foregroundStyle(DS.textSecondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }

                    Spacer(minLength: 4)

                    ShareLink(
                        item: URL(string: futuresShareURL(marketId, surface: .page)) ?? bainLuckFallbackURL,
                        subject: Text(marketName),
                        message: Text(shareMessage)
                    ) {
                        Label("Share", systemImage: "square.and.arrow.up")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(DS.textSecondary)
                            .padding(.horizontal, 10)
                            .padding(.vertical, 5)
                            .background(DS.trackBg, in: Capsule())
                    }
                    .recordsShareOpened { onShare() }
                }
            }
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 14))
        .overlay(
            RoundedRectangle(cornerRadius: 14)
                .stroke(DS.border, lineWidth: 0.75)
        )
    }

    private var primaryValueFont: Font {
        switch header.primaryDisplay {
        case .chance, .probabilityBound:
            return .system(size: 38, weight: .black, design: .rounded)
        case .won, .lost:
            return .title.weight(.bold)
        case .out, .noRecentProbability, .resultUnconfirmed, .voided:
            return .headline.weight(.semibold)
        }
    }

    private var primaryValueColor: Color {
        switch header.primaryDisplay {
        case .chance, .probabilityBound:
            return DS.textPrimary
        case .won:
            return DS.emerald
        case .lost, .out, .noRecentProbability, .resultUnconfirmed, .voided:
            return DS.textSecondary
        }
    }
}

struct FuturesAtlasBodyCardView11666: View {
    let bodyModel: FuturesAtlasPresentation11666.BodyModel
    let selectedOutcomeId: Int?
    let onSelectOutcome: (Int) -> Void
    let onOpenFullField: () -> Void

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let domainContext = bodyModel.domainContext {
                Text(domainContext.uppercased())
                    .font(.caption2.weight(.semibold))
                    .tracking(0.5)
                    .foregroundStyle(DS.textMuted)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if dynamicTypeSize >= .xxLarge {
                VStack(alignment: .leading, spacing: 6) {
                    Text(bodyModel.sectionTitle)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                    if let sliceCaption = bodyModel.sliceCaption {
                        Text(sliceCaption)
                            .font(.caption2)
                            .foregroundStyle(DS.textMuted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if bodyModel.allRows.count > bodyModel.primaryRows.count {
                        Button(action: onOpenFullField) {
                            Text("All outcomes · \(bodyModel.allRows.count)")
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(DS.emerald)
                        }
                        .buttonStyle(.plain)
                    }
                }
            } else {
                HStack(alignment: .firstTextBaseline) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(bodyModel.sectionTitle)
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(DS.textPrimary)
                        if let sliceCaption = bodyModel.sliceCaption {
                            Text(sliceCaption)
                                .font(.caption2)
                                .foregroundStyle(DS.textMuted)
                        }
                    }
                    Spacer()
                    if bodyModel.allRows.count > bodyModel.primaryRows.count {
                        Button(action: onOpenFullField) {
                            Text("All outcomes · \(bodyModel.allRows.count)")
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(DS.emerald)
                        }
                        .buttonStyle(.plain)
                    }
                }
            }

            if let badge = bodyModel.subtitleBadge {
                Text(badge)
                    .font(.caption2.weight(.medium))
                    .foregroundStyle(DS.textSecondary)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 4)
                    .background(DS.trackBg, in: RoundedRectangle(cornerRadius: 6))
                    .fixedSize(horizontal: false, vertical: true)
            }

            switch bodyModel.shape {
            case .twoWayDuel:
                duelView
            case .mutuallyExclusiveField, .participationField:
                contenderListView(showRank: true)
            case .quantityLadder, .numericalScale:
                contenderListView(showRank: false)
            case .singleLegPredicate:
                contenderListView(showRank: false)
            }

            if bodyModel.remainingCount > 0 {
                Button(action: onOpenFullField) {
                    HStack {
                        Text("\(bodyModel.remainingCount) more outcomes")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(DS.textSecondary)
                        Spacer()
                        Text("Search all \(bodyModel.allRows.count) →")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(DS.emerald)
                    }
                    .padding(.horizontal, 12)
                    .padding(.vertical, 10)
                    .background(DS.trackBg, in: RoundedRectangle(cornerRadius: 8))
                }
                .buttonStyle(.plain)
            }
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 14))
        .overlay(
            RoundedRectangle(cornerRadius: 14)
                .stroke(DS.border, lineWidth: 0.75)
        )
    }

    @ViewBuilder
    private var duelView: some View {
        let rows = bodyModel.primaryRows
        if rows.count == 2 {
            let left = rows[0]
            let right = rows[1]

            VStack(alignment: .leading, spacing: 10) {
                if dynamicTypeSize >= .xxLarge {
                    VStack(alignment: .leading, spacing: 10) {
                        duelSideCard(left, isLeading: true)
                        duelSideCard(right, isLeading: false)
                    }
                } else {
                    HStack(alignment: .top, spacing: 10) {
                        duelSideCard(left, isLeading: true)
                        duelSideCard(right, isLeading: false)
                    }
                }

                if case .chance(_, _, let lProb, _, _, _) = left.displayValue,
                   case .chance(_, _, let rProb, _, _, _) = right.displayValue,
                   (lProb + rProb) > 0 {
                    let total = max(lProb + rProb, 0.0001)
                    GeometryReader { geo in
                        let leftWidth = max(4, geo.size.width * CGFloat(lProb / total))
                        HStack(spacing: 2) {
                            RoundedRectangle(cornerRadius: 3)
                                .fill(DS.emerald)
                                .frame(width: min(leftWidth, geo.size.width))
                            RoundedRectangle(cornerRadius: 3)
                                .fill(DS.blue.opacity(0.65))
                                .frame(maxWidth: .infinity)
                        }
                    }
                    .frame(height: 6)
                }
            }
        } else {
            contenderListView(showRank: false)
        }
    }

    private func duelSideCard(
        _ row: FuturesAtlasPresentation11666.ContenderRow,
        isLeading: Bool
    ) -> some View {
        let isSelected = row.id == selectedOutcomeId
        return Button {
            onSelectOutcome(row.id)
        } label: {
            VStack(alignment: .leading, spacing: 6) {
                Text(row.name)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)

                Text(row.displayValue.primaryLabel)
                    .font(.title3.weight(.bold).monospacedDigit())
                    .foregroundStyle(rowColor(row.displayValue, isLeading: isLeading))
                    .fixedSize(horizontal: false, vertical: true)

                if let asOfText = row.displayValue.asOfText {
                    Text(asOfText)
                        .font(.caption2.monospacedDigit())
                        .foregroundStyle(DS.textMuted)
                        .fixedSize(horizontal: false, vertical: true)
                }

                if let opening = row.openingText {
                    Text(opening)
                        .font(.caption2.monospacedDigit())
                        .foregroundStyle(DS.textMuted)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(12)
            .background(DS.trackBg)
            .clipShape(RoundedRectangle(cornerRadius: 10))
            .overlay(
                RoundedRectangle(cornerRadius: 10)
                    .stroke(isSelected ? DS.emerald : DS.border, lineWidth: isSelected ? 1.2 : 0.5)
            )
        }
        .buttonStyle(.plain)
    }

    private func contenderListView(showRank: Bool) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(Array(bodyModel.primaryRows.enumerated()), id: \.element.id) { index, row in
                let isLeading = bodyModel.shape.isNumericallyOrdered ? row.isLeading : (index == 0)
                contenderRowView(row, showRank: showRank, isFirst: isLeading)
                if index < bodyModel.primaryRows.count - 1 {
                    Divider()
                        .overlay(DS.border)
                }
            }
        }
    }

    private func contenderRowView(
        _ row: FuturesAtlasPresentation11666.ContenderRow,
        showRank: Bool,
        isFirst: Bool
    ) -> some View {
        let isSelected = row.id == selectedOutcomeId
        return Button {
            onSelectOutcome(row.id)
        } label: {
            VStack(alignment: .leading, spacing: 6) {
                if dynamicTypeSize >= .xxLarge {
                    VStack(alignment: .leading, spacing: 4) {
                        HStack(spacing: 6) {
                            if showRank && row.displayValue != .out {
                                Text("#\(row.rank)")
                                    .font(.caption.weight(.semibold).monospacedDigit())
                                    .foregroundStyle(isFirst ? DS.emerald : DS.textMuted)
                            }
                            Text(row.name)
                                .font(.subheadline.weight(isFirst ? .semibold : .medium))
                                .foregroundStyle(DS.textPrimary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        Text(row.displayValue.primaryLabel)
                            .font(.subheadline.weight(.bold).monospacedDigit())
                            .foregroundStyle(rowColor(row.displayValue, isLeading: isFirst))
                            .fixedSize(horizontal: false, vertical: true)
                        if let asOfText = row.displayValue.asOfText {
                            Text(asOfText)
                                .font(.caption2.monospacedDigit())
                                .foregroundStyle(DS.textMuted)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        if let opening = row.openingText {
                            Text(opening)
                                .font(.caption2.monospacedDigit())
                                .foregroundStyle(DS.textMuted)
                        }
                    }
                } else {
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        if showRank && row.displayValue != .out {
                            Text("#\(row.rank)")
                                .font(.caption.weight(.semibold).monospacedDigit())
                                .foregroundStyle(isFirst ? DS.emerald : DS.textMuted)
                                .frame(width: 26, alignment: .leading)
                        }
                        VStack(alignment: .leading, spacing: 2) {
                            Text(row.name)
                                .font(.subheadline.weight(isFirst ? .semibold : .medium))
                                .foregroundStyle(DS.textPrimary)
                                .fixedSize(horizontal: false, vertical: true)
                            if let opening = row.openingText {
                                Text(opening)
                                    .font(.caption2.monospacedDigit())
                                    .foregroundStyle(DS.textMuted)
                            }
                        }
                        Spacer(minLength: 6)
                        VStack(alignment: .trailing, spacing: 2) {
                            HStack(alignment: .firstTextBaseline, spacing: 6) {
                                if case .chance(_, _, _, let moveText?, let isUp?, _) = row.displayValue {
                                    Text("\(isUp ? "↑" : "↓")\(moveText)")
                                        .font(.caption2.weight(.semibold).monospacedDigit())
                                        .foregroundStyle(isUp ? DS.emerald : DS.danger)
                                }
                                Text(row.displayValue.primaryLabel)
                                    .font(.subheadline.weight(.bold).monospacedDigit())
                                    .foregroundStyle(rowColor(row.displayValue, isLeading: isFirst))
                            }
                            if let asOfText = row.displayValue.asOfText {
                                Text(asOfText)
                                    .font(.caption2.monospacedDigit())
                                    .foregroundStyle(DS.textMuted)
                                    .fixedSize(horizontal: true, vertical: false)
                            }
                        }
                    }
                }

                if case .chance(_, _, let rawProb, _, _, _) = row.displayValue {
                    DSProbabilityBar(
                        value: rawProb * 100,
                        maxValue: 100,
                        height: 4,
                        color: isSelected || isFirst ? DS.emerald : DS.blue.opacity(0.65)
                    )
                }
            }
            .padding(.vertical, 4)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    private func rowColor(
        _ value: FuturesAtlasPresentation11666.RowDisplayValue,
        isLeading: Bool
    ) -> Color {
        switch value {
        case .won:
            return DS.emerald
        case .lost, .out, .noRecentProbability, .resultUnconfirmed, .voided:
            return DS.textSecondary
        case .chance, .probabilityBound:
            return isLeading ? DS.emerald : DS.textPrimary
        }
    }
}

struct FuturesAtlasAttributionFooterView11666: View {
    let attribution: FuturesAtlasPresentation11666.AttributionModel

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(attribution.summary)
                .font(.caption.weight(.medium))
                .foregroundStyle(DS.textMuted)
                .fixedSize(horizontal: false, vertical: true)

            if !attribution.chips.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) {
                        ForEach(Array(attribution.chips.enumerated()), id: \.offset) { _, name in
                            Text(name)
                                .font(.caption2.weight(.medium))
                                .padding(.horizontal, 8)
                                .padding(.vertical, 3)
                                .background(DS.trackBg, in: Capsule())
                                .foregroundStyle(DS.textSecondary)
                        }
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(14)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(DS.border, lineWidth: 0.5)
        )
    }
}

struct FuturesAtlasDetailsSheetView11666: View {
    let details: FuturesAtlasPresentation11666.DetailsSheetModel
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(details.outcomeName)
                            .font(.headline.weight(.bold))
                            .foregroundStyle(DS.textPrimary)
                        Text(details.marketTitle)
                            .font(.subheadline)
                            .foregroundStyle(DS.textSecondary)
                    }

                    SourceAttributionSentenceView14490()
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(12)
                        .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                        .accessibilityIdentifier("market-details-explanation-14490")

                    if let opening = details.openingChanceValue {
                        detailRow(
                            title: "Opening chance",
                            value: opening,
                            note: details.openingChanceNote
                        )
                    }
                    detailRow(
                        title: details.currentOrSettlementLabel,
                        value: details.currentOrSettlementValue,
                        note: details.currentOrSettlementNote
                    )
                    if let resolution = details.scheduledResolutionValue {
                        detailRow(
                            title: "Scheduled resolution",
                            value: resolution,
                            note: details.scheduledResolutionNote
                        )
                    }

                    if let attribution = details.attributionSummary {
                        detailRow(
                            title: "Attribution",
                            value: attribution,
                            note: details.attributionChips.joined(separator: " · ")
                        )
                    }

                    if let rules = details.settlementRules {
                        detailRow(
                            title: "Settlement rules",
                            value: rules,
                            note: nil
                        )
                    }
                }
                .padding(16)
            }
            .background(DS.trackBg)
            .navigationTitle("Market Details")
            #if os(iOS)
            .navigationBarTitleDisplayMode(.inline)
            #endif
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
        }
    }

    private func detailRow(title: String, value: String, note: String?) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title)
                .font(.caption.weight(.semibold))
                .foregroundStyle(DS.textMuted)
            Text(value)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
            if let note, !note.isEmpty {
                Text(note)
                    .font(.caption2)
                    .foregroundStyle(DS.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 10))
        .overlay(
            RoundedRectangle(cornerRadius: 10)
                .stroke(DS.border, lineWidth: 0.5)
        )
    }
}

struct FuturesAtlasFullFieldSheetView11666: View {
    let marketTitle: String
    let subtitleBadge: String?
    let rows: [FuturesAtlasPresentation11666.ContenderRow]
    let selectedOutcomeId: Int?
    var showsRank: Bool = true
    var leadsWithUnpricedInPlay: Bool = false
    let onSelectOutcome: (Int) -> Void

    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @State private var searchText: String = ""

    private var filteredRows: [FuturesAtlasPresentation11666.ContenderRow] {
        let query = searchText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !query.isEmpty else { return rows }
        return rows.filter { $0.name.localizedCaseInsensitiveContains(query) }
    }

    var body: some View {
        let matches = filteredRows
        let inPlayUnpriced = matches.filter { $0.displayValue.hasNoRecentProbability }
        let outUnpriced = matches.filter { $0.displayValue == .out || $0.displayValue == .lost }
        let listed = matches.filter { !$0.displayValue.hasNoRecentProbability }
        let foldedNames = inPlayUnpriced.map(\.name)
        NavigationStack {
            List {
                Section {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(marketTitle)
                            .font(.title3.weight(.bold))
                            .foregroundStyle(.primary)
                            .lineLimit(nil)
                            .fixedSize(horizontal: false, vertical: true)
                        if let badge = subtitleBadge {
                            Text(badge)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                                .lineLimit(nil)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .listRowBackground(Color.clear)
                    .listRowInsets(EdgeInsets(top: 4, leading: 4, bottom: 4, trailing: 4))
                }
                if leadsWithUnpricedInPlay {
                    Section(EventAtlasStates11666.noRecentPrice) {
                        ForEach(inPlayUnpriced) { row in
                            Button {
                                onSelectOutcome(row.id)
                            } label: {
                                Text(row.name)
                                    .font(.subheadline.weight(row.id == selectedOutcomeId ? .semibold : .regular))
                                    .foregroundStyle(.primary)
                            }
                            .buttonStyle(.plain)
                        }
                        OutOutcomesDisclosure15378(names: outUnpriced.map(\.name))
                    }
                } else {
                    Section("Outcomes · \(listed.count)") {
                        ForEach(listed) { row in
                            Button {
                                onSelectOutcome(row.id)
                            } label: {
                                HStack(alignment: .firstTextBaseline, spacing: 8) {
                                    if showsRank && row.displayValue != .out {
                                        Text("#\(row.rank)")
                                            .font(.caption.weight(.semibold).monospacedDigit())
                                            .foregroundStyle(.secondary)
                                            .lineLimit(1)
                                            .fixedSize(horizontal: true, vertical: false)
                                            .frame(minWidth: 28, alignment: .leading)
                                    }
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(row.name)
                                            .font(.subheadline.weight(row.id == selectedOutcomeId ? .semibold : .regular))
                                            .foregroundStyle(.primary)
                                        if let opening = row.openingText {
                                            Text(opening)
                                                .font(.caption2.monospacedDigit())
                                                .foregroundStyle(.secondary)
                                        }
                                    }
                                    Spacer()
                                    VStack(alignment: .trailing, spacing: 2) {
                                        Text(row.displayValue.primaryLabel)
                                            .font(.subheadline.weight(.bold).monospacedDigit())
                                            .foregroundStyle(row.displayValue.isWon ? DS.emerald : Color.primary)
                                        if let asOfText = row.displayValue.asOfText {
                                            Text(asOfText)
                                                .font(.caption2.monospacedDigit())
                                                .foregroundStyle(.secondary)
                                        }
                                    }
                                }
                            }
                            .buttonStyle(.plain)
                        }
                        NoRecentProbabilityOutcomes(names: foldedNames, hasListedOutcomes: !listed.isEmpty)
                    }
                }
            }
            #if os(iOS)
            .searchable(
                text: $searchText,
                placement: .navigationBarDrawer(displayMode: .always),
                prompt: dynamicTypeSize.isAccessibilitySize ? "Search" : "Search outcomes"
            )
            #else
            .searchable(
                text: $searchText,
                prompt: dynamicTypeSize.isAccessibilitySize ? "Search" : "Search outcomes"
            )
            #endif
            .navigationTitle("")
            #if os(iOS)
            .navigationBarTitleDisplayMode(.inline)
            #endif
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
        }
    }
}

struct NoRecentProbabilityOutcomes: View {
    let names: [String]
    let hasListedOutcomes: Bool
    @State private var isExpanded = false

    var summary: String {
        guard hasListedOutcomes else { return EventAtlasStates11666.noRecentPrice }
        let others = names.count == 1 ? "1 other" : "\(names.count) others"
        return "\(others): no recent probability"
    }

    var body: some View {
        if !names.isEmpty {
            DisclosureGroup(isExpanded: $isExpanded) {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(Array(names.enumerated()), id: \.offset) { _, name in
                        Text(name)
                            .font(.subheadline)
                            .foregroundStyle(DS.textPrimary)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.top, 8)
            } label: {
                Text(summary)
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondary)
            }
            .accessibilityIdentifier("futures-no-recent-probability")
        }
    }
}

struct OutOutcomesDisclosure15378: View {
    let names: [String]
    @State private var isExpanded = false

    var summary: String {
        names.count == 1 ? "1 is out" : "\(names.count) are out"
    }

    var body: some View {
        if !names.isEmpty {
            DisclosureGroup(isExpanded: $isExpanded) {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(Array(names.enumerated()), id: \.offset) { _, name in
                        Text(name)
                            .font(.subheadline)
                            .foregroundStyle(DS.textSecondary)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.top, 8)
            } label: {
                Text(summary)
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondary)
            }
            .accessibilityIdentifier("futures-out-outcomes")
        }
    }
}

/// `#15378` Fault 4: what stands where the chart would be while no option still in play has a
/// recent probability. No line is drawn, least of all for an option that is out.
struct NoRecentProbabilityChartCard15378: View {
    let title: String

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title)
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
            Text(EventAtlasStates11666.noRecentPrice)
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(14)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(DS.border, lineWidth: 0.75)
        )
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("futures-no-recent-probability-chart")
    }
}
