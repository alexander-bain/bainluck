import Foundation

nonisolated let bainLuckFallbackURL = URL(string: "https://bainluck.com") ?? URL(fileURLWithPath: "/")

/// Outgoing share surface (`utm_campaign`), matching `OutgoingShareSurface` in `frontend/lib/types.ts` (#14758).
nonisolated enum OutgoingShareSurface14758: String, CaseIterable, Sendable {
    case card = "card"
    case page = "page"
    case game = "game"
    case myStuff = "my_stuff"
    case menu = "menu"
}

/// Outgoing share content type (`content_type`), matching `OutgoingShareContentType` in `frontend/lib/types.ts` (#14758).
nonisolated enum OutgoingShareContentType14758: String, CaseIterable, Sendable {
    case event = "event"
    case futures = "futures"
    case grid = "grid"
    case collection = "collection"
    case game = "game"
    case scorecard = "scorecard"
    case myOdds = "my_odds"
}

private let outgoingShareReservedQueryKeys14758: Set<String> = [
    "utm_source", "utm_medium", "utm_campaign", "content_type", "item_id",
]

/// #14758 — THE ONE OUTGOING SHARE-LINK BUILDER FOR THE APP.
///
/// Matches `buildOutgoingShareUrl` in `frontend/lib/share.ts`, stamping
/// `utm_medium=native`:
/// - `utm_source=share`
/// - `utm_medium=native`
/// - `utm_campaign=<surface>` (`card` | `page` | `game` | `my_stuff` | `menu`)
/// - `content_type`
/// - `item_id`
///
/// Existing path query parameters, extra `params`, and `fragment` are preserved,
/// while the five attribution parameters are written last so no caller or
/// path query string can override or omit them.
nonisolated func buildOutgoingShareURL14758(
    path: String,
    surface: OutgoingShareSurface14758,
    contentType: OutgoingShareContentType14758,
    itemId: String,
    params: [(String, String?)] = [],
    fragment: String? = nil
) -> URL {
    let trimmedPath = path.trimmingCharacters(in: .whitespacesAndNewlines)
    let normalizedPath = trimmedPath.hasPrefix("/") ? trimmedPath : "/\(trimmedPath)"
    var components = URLComponents(string: "https://bainluck.com\(normalizedPath)")
        ?? URLComponents(string: "https://bainluck.com")!

    var mergedItems: [URLQueryItem] = (components.queryItems ?? []).filter {
        !outgoingShareReservedQueryKeys14758.contains($0.name)
    }
    for (key, rawValue) in params {
        guard !outgoingShareReservedQueryKeys14758.contains(key),
              let rawValue,
              !rawValue.isEmpty else {
            continue
        }
        if let existingIndex = mergedItems.firstIndex(where: { $0.name == key }) {
            mergedItems[existingIndex] = URLQueryItem(name: key, value: rawValue)
        } else {
            mergedItems.append(URLQueryItem(name: key, value: rawValue))
        }
    }

    let normalizedItemId = itemId.trimmingCharacters(in: .whitespacesAndNewlines)
    mergedItems.append(URLQueryItem(name: "utm_source", value: "share"))
    mergedItems.append(URLQueryItem(name: "utm_medium", value: "native"))
    mergedItems.append(URLQueryItem(name: "utm_campaign", value: surface.rawValue))
    mergedItems.append(URLQueryItem(name: "content_type", value: contentType.rawValue))
    mergedItems.append(URLQueryItem(name: "item_id", value: normalizedItemId))
    components.queryItems = mergedItems

    if let rawFragment = fragment?.trimmingCharacters(in: .whitespacesAndNewlines),
       !rawFragment.isEmpty {
        components.fragment = rawFragment.hasPrefix("#") ? String(rawFragment.dropFirst()) : rawFragment
    }

    return components.url ?? bainLuckFallbackURL
}

nonisolated func eventShareURL(_ eventID: Int, surface: OutgoingShareSurface14758 = .card) -> String {
    buildOutgoingShareURL14758(
        path: "/events/\(eventID)",
        surface: surface,
        contentType: .event,
        itemId: String(eventID)
    ).absoluteString
}

/// Share sheet / analytics item name for a matchup event (`<away> vs <home>`), centralized so
/// callers that render `TeamLogoView` do not touch both team-name properties in the same view file.
nonisolated func eventShareDisplayTitle14758(_ event: FeedEventData) -> String {
    "\(event.awayTeam) vs \(event.homeTeam)"
}

/// Normalizes whitespace and builds the title prefix for market and set share sentences:
/// - Question titles keep `?` followed by a space (never adding `?.` or `:`).
/// - Non-question titles strip trailing `.`/`:` and append `: `.
nonisolated func shareTitlePrefix656A(_ rawTitle: String) -> String {
    let cleaned = rawTitle
        .components(separatedBy: .whitespacesAndNewlines)
        .filter { !$0.isEmpty }
        .joined(separator: " ")
    guard !cleaned.isEmpty else { return "" }
    if cleaned.hasSuffix("?") {
        return "\(cleaned) "
    }
    var stripped = cleaned
    while let last = stripped.last, last == "." || last == ":" {
        stripped.removeLast()
    }
    stripped = stripped.trimmingCharacters(in: .whitespacesAndNewlines)
    return stripped.isEmpty ? "" : "\(stripped): "
}

/// Decision 656: A + Call 159 fallback sentence when no share probability or result can be quoted:
/// - Question titles stay as the bare question (`"Will Kimi IPO by June 30, 2027?"`).
/// - Non-question titles read `"<Title> on Bain Luck."`.
nonisolated func formatMarketShareFallback656A(_ rawTitle: String) -> String {
    var cleaned = rawTitle
        .components(separatedBy: .whitespacesAndNewlines)
        .filter { !$0.isEmpty }
        .joined(separator: " ")
    while let last = cleaned.last, last == "." || last == ":" {
        cleaned.removeLast()
    }
    cleaned = cleaned.trimmingCharacters(in: .whitespacesAndNewlines)
    if cleaned.hasSuffix("?") {
        return cleaned
    }
    return cleaned.isEmpty ? "Check this out on Bain Luck." : "\(cleaned) on Bain Luck."
}

/// Clamps an open integer share percentage to the Decision 656: A boundary forms (`<1%` / `>99%`).
nonisolated func formatOpenSharePercent656A(_ intPercent: Int?) -> String? {
    guard let intPercent else { return nil }
    if intPercent <= 0 { return belowOnePercent }
    if intPercent >= 100 { return ">99%" }
    return "\(intPercent)%"
}

/// Formats a raw `0...1` probability (with optional served `renderedPercent`) for an open share sentence.
func formatOpenShareProbability656A(_ probability: Double?, renderedPercent: Int? = nil) -> String? {
    guard let probability, probability.isFinite, probability > 0 else { return nil }
    let pct = probability * 100
    if pct < 1 || renderedPercent == 0 {
        return belowOnePercent
    }
    if pct > 99 || (renderedPercent ?? 0) >= 100 {
        return ">99%"
    }
    if let renderedPercent {
        return "\(renderedPercent)%"
    }
    let rounded = Int(pct.rounded())
    if rounded <= 0 { return belowOnePercent }
    if rounded >= 100 { return ">99%" }
    return "\(rounded)%"
}

/// Normalizes an already-formatted percentage label (e.g. `"0%"` -> `"<1%"`, `"100%"` -> `">99%"`)
/// for an open share sentence.
nonisolated func formatOpenSharePercentText656A(_ rawText: String?) -> String? {
    guard let rawText else { return nil }
    let compact = rawText
        .trimmingCharacters(in: .whitespacesAndNewlines)
        .replacingOccurrences(of: " ", with: "")
    guard !compact.isEmpty else { return nil }
    if compact == belowOnePercent || compact == ">99%" {
        return compact
    }
    guard compact.hasSuffix("%") else { return nil }
    let numberPart = String(compact.dropLast())
    guard let value = Double(numberPart), value.isFinite else { return nil }
    let rounded = Int(value.rounded())
    if rounded <= 0 { return belowOnePercent }
    if rounded >= 100 { return ">99%" }
    return "\(rounded)%"
}

/// Truncates a share sentence cleanly at word boundaries to `maxLength`.
nonisolated func truncateShareSentence656A(_ text: String, maxLength: Int = 180) -> String {
    let cleaned = text.trimmingCharacters(in: .whitespacesAndNewlines)
    guard cleaned.count > maxLength, maxLength > 1 else { return cleaned }
    let endIdx = cleaned.index(cleaned.startIndex, offsetBy: maxLength - 1)
    let slice = String(cleaned[..<endIdx])
    if let lastSpace = slice.lastIndex(of: " "),
       cleaned.distance(from: cleaned.startIndex, to: lastSpace) > maxLength / 2 {
        return "\(slice[..<lastSpace].trimmingCharacters(in: .whitespacesAndNewlines))…"
    }
    return "\(slice.trimmingCharacters(in: .whitespacesAndNewlines))…"
}

/// The sentence a shared game card or game page carries (`Decision 656: A` / `SHARE_SENTENCE_TEMPLATES`).
///
/// Mirrors `buildGameShareSentence` in `frontend/lib/share.ts`:
/// - Finished game (with winner or draw): `"<Away> at <Home>: <Winner> won."` / `"<Away> at <Home>: draw."`
/// - Open 2-way game: `"<Home> <H>% chance, <Away> <A>%."`
/// - Open 3-way game: `"<Home> <H>% chance, <Away> <A>%, draw <Draw>%."`
/// - Unpriced / stopped / withheld half-pair: `"<Away> vs <Home> on Bain Luck."`
func eventShareMessage(
    away: String,
    home: String,
    awayPercent: Int?,
    homePercent: Int?,
    drawPercent: Int? = nil,
    isFinished: Bool = false,
    winnerName: String? = nil,
    isDrawResult: Bool = false
) -> String {
    if isFinished {
        if isDrawResult {
            return "\(away) at \(home): draw."
        }
        if let trimmedWinner = winnerName?.trimmingCharacters(in: .whitespacesAndNewlines),
           !trimmedWinner.isEmpty {
            return "\(away) at \(home): \(trimmedWinner) won."
        }
        return "\(away) vs \(home) on Bain Luck."
    }
    guard let awayPercent, let homePercent else {
        return "\(away) vs \(home) on Bain Luck."
    }
    let awayText = formatOpenSharePercent656A(awayPercent) ?? "\(awayPercent)%"
    let homeText = formatOpenSharePercent656A(homePercent) ?? "\(homePercent)%"
    if let drawText = formatOpenSharePercent656A(drawPercent) {
        return "\(home) \(homeText) chance, \(away) \(awayText), draw \(drawText)."
    }
    return "\(home) \(homeText) chance, \(away) \(awayText)."
}

/// Builds the Decision 656: A share sentence for a game card (`FeedEventData`), using the
/// card's displayed short team names, rendered duel pair, and finished result when applicable.
func eventShareMessage(for event: FeedEventData, now: Date = Date()) -> String {
    let sides = TeamShortName.shortPair(
        away: event.awayTeam,
        home: event.homeTeam,
        sportKey: event.sport
    )
    if EventState.isFinished(event.status) {
        let outcome = EventOutcome.resolve(
            status: event.status,
            homeScore: event.homeScore,
            awayScore: event.awayScore
        )
        let winnerName: String? = {
            switch outcome {
            case .away: return sides.away
            case .home: return sides.home
            case .draw, .undecided: return nil
            }
        }()
        return eventShareMessage(
            away: sides.away,
            home: sides.home,
            awayPercent: nil,
            homePercent: nil,
            isFinished: true,
            winnerName: winnerName,
            isDrawResult: outcome == .draw
        )
    }
    if EventState.isSuspendedAndStarted(event.status, commenceTime: event.commenceTime?.asDate, now: now) || event.venueClosedNoWinner == true {
        return "\(sides.away) vs \(sides.home) on Bain Luck."
    }
    let duel = duelPercents(
        away: event.currentOdds?.awayProbability,
        home: event.currentOdds?.homeProbability,
        servedAway: event.currentOdds?.awayRenderedPercent,
        servedHome: event.currentOdds?.homeRenderedPercent
    )
    let awayPercent = DrawPricedWinner.sportPricesADraw(event.sport) ? nil : duel[0]
    return eventShareMessage(
        away: sides.away,
        home: sides.home,
        awayPercent: awayPercent,
        homePercent: duel[1]
    )
}

func eventShareSubject(for event: FeedEventData) -> String {
    let sides = TeamShortName.shortPair(
        away: event.awayTeam,
        home: event.homeTeam,
        sportKey: event.sport
    )
    return "\(sides.away) vs \(sides.home)"
}

/// Builds the Decision 656: A share sentence for a game detail page (`EventDetail` + headline model),
/// supporting open 2-way, open 3-way (draw), finished winner/draw, and fallback.
func eventPageShareMessage(
    for event: EventDetail,
    headlineModel: EventSportHeadlines12472.Model? = nil,
    now: Date = Date()
) -> String {
    let sides = TeamShortName.shortPair(
        away: event.awayTeam,
        home: event.homeTeam,
        sportKey: event.sport
    )
    let resolvedHeadline = headlineModel ?? EventDetailView.resolvedHeadlineModel(for: event)
    let awayLabel = resolvedHeadline.rows.first(where: { $0.role == .away })?.shortName ?? sides.away
    let homeLabel = resolvedHeadline.rows.first(where: { $0.role == .home })?.shortName ?? sides.home

    if EventState.isFinished(event.status) {
        let outcome = EventOutcome.resolve(
            status: event.status,
            homeScore: event.homeScore,
            awayScore: event.awayScore,
            servedResult: event.heroSettledResult
        )
        let drawRowWon = resolvedHeadline.rows.contains(where: { $0.role == .draw && $0.won == true })
        if outcome == .draw || drawRowWon {
            return eventShareMessage(
                away: awayLabel,
                home: homeLabel,
                awayPercent: nil,
                homePercent: nil,
                isFinished: true,
                isDrawResult: true
            )
        }
        let winnerName: String? = {
            if let wonRow = resolvedHeadline.rows.first(where: { $0.role != .draw && $0.won == true }) {
                return wonRow.shortName
            }
            switch outcome {
            case .away: return awayLabel
            case .home: return homeLabel
            case .draw, .undecided: return nil
            }
        }()
        return eventShareMessage(
            away: awayLabel,
            home: homeLabel,
            awayPercent: nil,
            homePercent: nil,
            isFinished: true,
            winnerName: winnerName,
            isDrawResult: false
        )
    }

    let isVenueSettled = EventState.showsVenueSettledVerdict(
        event.status,
        venueSettled: event.venueSettled,
        commenceTime: event.commenceTime?.asDate,
        now: now
    )
    let isClosedNoWinner = EventState.showsVenueClosedNoWinner(
        event.status,
        venueSettled: event.venueSettled,
        venueClosedNoWinner: event.venueClosedNoWinner,
        commenceTime: event.commenceTime?.asDate,
        now: now
    )
    if isVenueSettled || isClosedNoWinner || EventState.isSuspendedAndStarted(event.status, commenceTime: event.commenceTime?.asDate, now: now) {
        return "\(awayLabel) vs \(homeLabel) on Bain Luck."
    }

    if let probColIdx = resolvedHeadline.columns.firstIndex(where: { $0.role == .now || $0.role == .chance }),
       resolvedHeadline.rows.count >= 2 {
        if resolvedHeadline.rows.count >= 3,
           let drawRow = resolvedHeadline.rows.first(where: { $0.role == .draw }),
           let firstRow = resolvedHeadline.rows.first(where: { $0.role != .draw }),
           let secondRow = resolvedHeadline.rows.filter({ $0.role != .draw }).dropFirst().first,
           let firstPct = firstRow.cells.indices.contains(probColIdx) ? formatOpenSharePercentText656A(firstRow.cells[probColIdx]) : nil,
           let secondPct = secondRow.cells.indices.contains(probColIdx) ? formatOpenSharePercentText656A(secondRow.cells[probColIdx]) : nil,
           let drawPct = drawRow.cells.indices.contains(probColIdx) ? formatOpenSharePercentText656A(drawRow.cells[probColIdx]) : nil {
            return "\(firstRow.shortName) \(firstPct) chance, \(secondRow.shortName) \(secondPct), draw \(drawPct)."
        }

        let orderedCompetitors = resolvedHeadline.rows.filter { $0.role != .draw }
        if orderedCompetitors.count >= 2 {
            let first = orderedCompetitors[0]
            let second = orderedCompetitors[1]
            let firstPct = first.cells.indices.contains(probColIdx) ? formatOpenSharePercentText656A(first.cells[probColIdx]) : nil
            let secondPct = second.cells.indices.contains(probColIdx) ? formatOpenSharePercentText656A(second.cells[probColIdx]) : nil
            if let firstPct, let secondPct {
                return "\(first.shortName) \(firstPct) chance, \(second.shortName) \(secondPct)."
            }
        }
    }

    let duel = duelPercents(
        away: event.heroProbabilityAway ?? event.currentOdds?.awayProbability,
        home: event.heroProbability ?? event.currentOdds?.homeProbability,
        servedAway: event.currentOdds?.awayRenderedPercent,
        servedHome: event.currentOdds?.homeRenderedPercent
    )
    let awayPercent = DrawPricedWinner.sportPricesADraw(event.sport) ? nil : duel[0]
    return eventShareMessage(
        away: awayLabel,
        home: homeLabel,
        awayPercent: awayPercent,
        homePercent: duel[1]
    )
}

/// True when the provided outcome names form a binary Yes/No pair.
nonisolated func isBinaryYesNoOutcomes656A(_ names: [String]) -> Bool {
    guard !names.isEmpty, names.count <= 2 else { return false }
    let lowered = names.map { $0.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() }
    let hasYes = lowered.contains("yes")
    let hasNo = lowered.contains("no")
    return hasYes && (hasNo || names.count == 1)
}

/// Builds the Decision 656: A / Call 159 share sentence for any market, tournament, or concept.
nonisolated func buildMarketShareSentence656A(
    name: String,
    leaderName: String? = nil,
    percentText: String? = nil,
    resolved: Bool = false,
    winner: String? = nil,
    isBinaryYesNo: Bool = false
) -> String {
    if resolved {
        if let trimmedWinner = winner?.trimmingCharacters(in: .whitespacesAndNewlines),
           !trimmedWinner.isEmpty {
            let lowerWinner = trimmedWinner.lowercased()
            if isBinaryYesNo || lowerWinner == "yes" || lowerWinner == "no" {
                if lowerWinner == "yes" {
                    return "\(shareTitlePrefix656A(name))Happened."
                }
                if lowerWinner == "no" {
                    return "\(shareTitlePrefix656A(name))Did not happen."
                }
            }
            return "\(shareTitlePrefix656A(name))\(trimmedWinner) won."
        }
        return formatMarketShareFallback656A(name)
    }
    if let safePercent = formatOpenSharePercentText656A(percentText) {
        let trimmedLeader = leaderName?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        if isBinaryYesNo || trimmedLeader.isEmpty || trimmedLeader.lowercased() == "yes" {
            return "\(shareTitlePrefix656A(name))\(safePercent) chance."
        }
        if trimmedLeader.lowercased() == "no" {
            return formatMarketShareFallback656A(name)
        }
        return "\(shareTitlePrefix656A(name))\(trimmedLeader), \(safePercent) chance."
    }
    return formatMarketShareFallback656A(name)
}

/// Builds the Decision 656: A / Call 159 share sentence for a feed/search/My-Stuff futures market card.
func futuresShareMessage(
    for data: FeedFuturesData,
    renderedLeaderPercent: Int? = nil
) -> String {
    let outcomes = data.topOutcomes ?? []
    let names = outcomes.map(\.name)
    let isBinaryYesNo = isBinaryYesNoOutcomes656A(names)
    let isResolved = DiscoverPriceRefresh.marketIsResolved(data)
    if data.isProbabilityWithheld, !isResolved {
        return buildMarketShareSentence656A(name: data.name)
    }
    if isResolved {
        let winnerName: String? = {
            if let winner = data.winner?.trimmingCharacters(in: .whitespacesAndNewlines),
               !winner.isEmpty,
               winner.lowercased() != "result unknown" {
                return winner
            }
            return nil
        }()
        return buildMarketShareSentence656A(
            name: data.name,
            resolved: true,
            winner: winnerName,
            isBinaryYesNo: isBinaryYesNo
        )
    }

    let cardPercents = discoverFuturesCardPercents(outcomes)
    if isBinaryYesNo,
       let yesIndex = outcomes.firstIndex(where: { $0.name.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == "yes" }) {
        let yesOutcome = outcomes[yesIndex]
        let rendered = yesIndex < cardPercents.count ? cardPercents[yesIndex] : yesOutcome.renderedPercent
        let pctText = formatOpenShareProbability656A(yesOutcome.probability, renderedPercent: rendered)
        return buildMarketShareSentence656A(
            name: data.name,
            leaderName: yesOutcome.name,
            percentText: pctText,
            isBinaryYesNo: true
        )
    }

    if let leader = outcomes.first, let probability = leader.probability {
        let rendered = renderedLeaderPercent ?? cardPercents.first ?? nil ?? leader.renderedPercent
        let pctText = formatOpenShareProbability656A(probability, renderedPercent: rendered)
        return buildMarketShareSentence656A(
            name: data.name,
            leaderName: leader.name,
            percentText: pctText,
            isBinaryYesNo: false
        )
    }
    return buildMarketShareSentence656A(name: data.name)
}

/// Builds the Decision 656: A / Call 159 share sentence for a tournament feed card.
func tournamentShareMessage(for tournament: FeedTournamentData) -> String {
    if tournament.marqueeWhathit == true {
        if let champion = tournament.golfers?.first {
            return buildMarketShareSentence656A(
                name: tournament.name,
                resolved: true,
                winner: champion.name
            )
        }
        return formatMarketShareFallback656A(tournament.name)
    }
    if let leader = tournament.golfers?.first {
        let pctText = formatOpenShareProbability656A(leader.probability, renderedPercent: leader.renderedPercent)
        return buildMarketShareSentence656A(
            name: tournament.name,
            leaderName: leader.name,
            percentText: pctText
        )
    }
    return formatMarketShareFallback656A(tournament.name)
}

/// Builds the Decision 656: A / Call 159 share sentence for a concept feed card.
func conceptShareMessage(for concept: FeedConceptData) -> String {
    if let winner = concept.winner?.trimmingCharacters(in: .whitespacesAndNewlines),
       !winner.isEmpty {
        return buildMarketShareSentence656A(name: concept.name, resolved: true, winner: winner)
    }
    if concept.status == "resolved" || concept.marqueeWhathit == true {
        return formatMarketShareFallback656A(concept.name)
    }
    if let leader = concept.leader {
        let pctText = formatOpenShareProbability656A(leader.probability)
        return buildMarketShareSentence656A(
            name: concept.name,
            leaderName: leader.name,
            percentText: pctText
        )
    }
    return formatMarketShareFallback656A(concept.name)
}

/// One bundle / set member reduced to the fields read by `buildBundleShareText656A`.
nonisolated struct BundleShareMember656A: Equatable, Sendable {
    let name: String
    let leaderLabel: String?
    let percentText: String?
    let isResolved: Bool
    let probability: Double?

    init(
        name: String,
        leaderLabel: String? = nil,
        percentText: String? = nil,
        isResolved: Bool = false,
        probability: Double? = nil
    ) {
        self.name = name
        self.leaderLabel = leaderLabel
        self.percentText = percentText
        self.isResolved = isResolved
        self.probability = probability
    }
}

private nonisolated func looksLikeQuestionTitle656A(_ text: String) -> Bool {
    let lower = text.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    if lower.hasSuffix("?") { return true }
    let prefixes = ["will ", "who ", "which ", "what ", "when ", "where ", "how ", "is ", "are ", "does ", "do ", "can ", "could ", "should ", "would "]
    return prefixes.contains { lower.hasPrefix($0) }
}

private nonisolated func bundleMemberSortPercent656A(
    _ member: BundleShareMember656A,
    safePercent: String
) -> Double {
    if let p = member.probability, p.isFinite, p >= 0 {
        return p * 100
    }
    if safePercent == belowOnePercent { return 0.5 }
    if safePercent == ">99%" { return 99.5 }
    if safePercent.hasSuffix("%"), let parsed = Double(safePercent.dropLast()), parsed.isFinite {
        return parsed
    }
    return 0
}

private nonisolated func pickBundleComparisonLeader656A(
    shortTitle: String,
    members: [BundleShareMember656A]
) -> (leaderName: String, percentText: String)? {
    let normalizedTitle = shortTitle
        .components(separatedBy: .whitespacesAndNewlines)
        .filter { !$0.isEmpty }
        .joined(separator: " ")
        .lowercased()
    var best: (leaderName: String, percentText: String, sortPercent: Double)?
    for member in members {
        guard !member.isResolved else { continue }
        guard let safePercent = formatOpenSharePercentText656A(member.percentText) else { continue }
        let rawLeader = (member.leaderLabel ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !rawLeader.isEmpty else { continue }
        let lowerLeader = rawLeader.lowercased()
        let pickedName: String?
        if lowerLeader != "yes" && lowerLeader != "no" {
            pickedName = rawLeader
        } else if lowerLeader == "yes" {
            let candidateRowName = member.name
                .components(separatedBy: .whitespacesAndNewlines)
                .filter { !$0.isEmpty }
                .joined(separator: " ")
            if !candidateRowName.isEmpty,
               candidateRowName.count <= 48,
               candidateRowName.lowercased() != normalizedTitle,
               !looksLikeQuestionTitle656A(candidateRowName) {
                pickedName = candidateRowName
            } else {
                pickedName = nil
            }
        } else {
            pickedName = nil
        }
        guard let pickedName else { continue }
        let score = bundleMemberSortPercent656A(member, safePercent: safePercent)
        if best == nil || score > best!.sortPercent {
            best = (pickedName, safePercent, score)
        }
    }
    return best.map { ($0.leaderName, $0.percentText) }
}

/// Decision 656: A bundle / set sentence:
/// - (a) Single comparison with a server short name -> `"<Short Name>: <Leader>, <N>% chance."`
/// - (b) Question-named set whose rows are its outcomes -> `"<Question> <Leader>, <N>% chance."`
/// - (c) Theme or mixed set -> `formatMarketShareFallback656A(title)`
nonisolated func buildBundleShareText656A(
    shortTitle: String,
    members: [BundleShareMember656A],
    isSingleComparison: Bool = false
) -> String {
    let cleanedTitle = shortTitle
        .components(separatedBy: .whitespacesAndNewlines)
        .filter { !$0.isEmpty }
        .joined(separator: " ")
    let canQuoteLeader = cleanedTitle.hasSuffix("?") || isSingleComparison
    if canQuoteLeader,
       let picked = pickBundleComparisonLeader656A(shortTitle: cleanedTitle, members: members) {
        return truncateShareSentence656A(
            "\(shareTitlePrefix656A(cleanedTitle))\(picked.leaderName), \(picked.percentText) chance."
        )
    }
    return truncateShareSentence656A(formatMarketShareFallback656A(cleanedTitle))
}

/// Decision 656: A collection/set page sentence mirroring `buildCollectionPageShareSentence` in `frontend/lib/share.ts`.
nonisolated func buildCollectionPageShareSentence656A(
    title: String?,
    shortName: String? = nil,
    parentName: String? = nil,
    isTheme: Bool = false,
    isPairedComparison: Bool = false,
    members: [BundleShareMember656A]
) -> String {
    let cleanTitle = (title ?? "")
        .components(separatedBy: .whitespacesAndNewlines)
        .filter { !$0.isEmpty }
        .joined(separator: " ")
    let safeTitle = cleanTitle.isEmpty ? "Collection" : cleanTitle
    if isTheme {
        return truncateShareSentence656A(formatMarketShareFallback656A(safeTitle))
    }
    let cleanShortName = (shortName ?? "")
        .components(separatedBy: .whitespacesAndNewlines)
        .filter { !$0.isEmpty }
        .joined(separator: " ")
    if !cleanShortName.isEmpty {
        return buildBundleShareText656A(
            shortTitle: cleanShortName,
            members: members,
            isSingleComparison: true
        )
    }
    if isPairedComparison {
        let fallback = (parentName ?? "")
            .components(separatedBy: .whitespacesAndNewlines)
            .filter { !$0.isEmpty }
            .joined(separator: " ")
        return truncateShareSentence656A(
            formatMarketShareFallback656A(fallback.isEmpty ? safeTitle : fallback)
        )
    }
    return buildBundleShareText656A(shortTitle: safeTitle, members: members)
}

/// Shared settled-member check for bundle/set share sentences: matches the
/// website's settled predicate (`status` in `resolved`/`closed`/`settled`/
/// `finalized`/`final`, `resolved == true`, or a non-empty winner present).
nonisolated func isShareMemberSettled656A(
    status: String?,
    resolved: Bool? = nil,
    winner: String? = nil,
    hasWinnerOutcome: Bool = false
) -> Bool {
    if resolved == true { return true }
    let trimmedStatus = (status ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    if FeedLifecycle.settledStatuses.contains(trimmedStatus) { return true }
    if let winner = winner?.trimmingCharacters(in: .whitespacesAndNewlines), !winner.isEmpty {
        return true
    }
    return hasWinnerOutcome
}

/// Builds the Decision 656: A / Call 159 share sentence for a Discover bundle or group card.
func bundleShareMessage(
    title: String,
    items: [FeedItem],
    kind: String?,
    collectionRef: FeedThemeCollectionRef?,
    isPairedComparison: Bool = false
) -> String {
    let members: [BundleShareMember656A] = items.compactMap { item in
        guard let f = item.futures else { return nil }
        let isMemberResolved = isShareMemberSettled656A(
            status: f.status,
            resolved: f.resolved,
            winner: f.winner
        )
        let percents = discoverFuturesCardPercents(f.topOutcomes ?? [])
        let leader = f.topOutcomes?.first
        let pctText = leader.flatMap {
            formatOpenShareProbability656A($0.probability, renderedPercent: (percents.first ?? nil) ?? $0.renderedPercent)
        }
        return BundleShareMember656A(
            name: f.shortLabel ?? f.name,
            leaderLabel: leader?.name,
            percentText: pctText,
            isResolved: isMemberResolved,
            probability: leader?.probability
        )
    }
    return buildCollectionPageShareSentence656A(
        title: title,
        shortName: collectionRef?.shortName,
        isTheme: kind == "theme",
        isPairedComparison: isPairedComparison,
        members: members
    )
}

/// Builds the Decision 656: A / Call 159 share sentence for any `FeedItem`.
func feedItemShareMessage(_ item: FeedItem) -> String {
    if let e = item.event {
        return eventShareMessage(for: e)
    }
    if let f = item.futures {
        return futuresShareMessage(for: f)
    }
    if let t = item.tournament {
        return tournamentShareMessage(for: t)
    }
    if let c = item.concept {
        return conceptShareMessage(for: c)
    }
    if let b = item.bundle {
        return bundleShareMessage(
            title: b.title,
            items: b.items,
            kind: b.kind,
            collectionRef: b.roundupCollectionRef ?? b.themeCollectionRef,
            isPairedComparison: b.pairedMetricSet != nil || b.roundupContract?.pairedMetricSet != nil
        )
    }
    if let col = item.collection {
        return formatMarketShareFallback656A(col.name)
    }
    return "Bain Luck."
}

nonisolated func futuresShareURL(_ marketID: Int, surface: OutgoingShareSurface14758 = .card) -> String {
    buildOutgoingShareURL14758(
        path: "/futures/\(marketID)",
        surface: surface,
        contentType: .futures,
        itemId: String(marketID)
    ).absoluteString
}

/// Canonical share URL for a set / collection (`bainluck.com/collections/<slug>`, #13103 / #14758).
nonisolated func collectionShareURL(_ slug: String, surface: OutgoingShareSurface14758 = .card) -> String {
    let trimmed = slug.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return "https://bainluck.com" }
    let segmentAllowed = CharacterSet.urlPathAllowed.subtracting(CharacterSet(charactersIn: "/"))
    let encoded = trimmed.addingPercentEncoding(withAllowedCharacters: segmentAllowed) ?? trimmed
    return buildOutgoingShareURL14758(
        path: "/collections/\(encoded)",
        surface: surface,
        contentType: .collection,
        itemId: trimmed
    ).absoluteString
}

/// Validates and parses `/guess/showdown/r/<roundCode>` URLs (#15350).
nonisolated enum ShowdownLinkURL15350 {
    static func isValidRoundCode(_ raw: String) -> Bool {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed.count <= 32 else { return false }
        return trimmed.unicodeScalars.allSatisfy { scalar in
            ("A"..."Z").contains(scalar) ||
            ("a"..."z").contains(scalar) ||
            ("0"..."9").contains(scalar) ||
            scalar == "-" ||
            scalar == "_"
        }
    }

    /// Returns the Showdown round code for `https://[www.]bainluck.com/guess/showdown/r/<roundCode>`
    /// or `bainluck://guess/showdown/r/<roundCode>`.
    static func roundCode(from url: URL) -> String? {
        let components: [String]
        if url.scheme == "bainluck" {
            var list = [url.host].compactMap { $0 }
            list += url.pathComponents.filter { $0 != "/" }
            components = list
        } else if url.host == "bainluck.com" || url.host == "www.bainluck.com" {
            components = url.pathComponents.filter { $0 != "/" }
        } else {
            return nil
        }

        guard components.count == 4,
              components[0] == "guess",
              components[1] == "showdown",
              components[2] == "r",
              isValidRoundCode(components[3]) else {
            return nil
        }
        return components[3]
    }

    static func shareURL(roundCode: String, sharePath: String? = nil) -> URL {
        let trimmedCode = roundCode.trimmingCharacters(in: .whitespacesAndNewlines)
        guard isValidRoundCode(trimmedCode) else { return bainLuckFallbackURL }
        let path: String
        if let sharePath {
            let trimmedPath = sharePath.trimmingCharacters(in: .whitespacesAndNewlines)
            if trimmedPath == "/guess/showdown/r/\(trimmedCode)" {
                path = trimmedPath
            } else {
                path = "/guess/showdown/r/\(trimmedCode)"
            }
        } else {
            path = "/guess/showdown/r/\(trimmedCode)"
        }
        return buildOutgoingShareURL14758(
            path: path,
            surface: .game,
            contentType: .game,
            itemId: "showdown"
        )
    }
}
