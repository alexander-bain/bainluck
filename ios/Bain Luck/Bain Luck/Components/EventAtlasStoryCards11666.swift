import SwiftUI

/// #11666 (Step E3) — Native event-page atlas story cards: mark-grammar keys,
/// settled winner/verdict badges (`✓ Won`, `✓ Happened` / `✗ Did not happen`), `"No recent probability"`
/// staleness copy, and shared `EventAtlasDetailsSheet11666` wiring for finish,
/// player milestone, and NBA ladder cards, gated behind
/// `ReleaseSurfaces.isEventPageAtlasEnabled()`.
nonisolated enum EventAtlasStoryCards11666 {

    /// A single item in a story card's mark-grammar key.
    nonisolated enum MarkGlyph11666: String, Equatable, Sendable {
        case hollowCircle
        case filledCircle
        case hollowSquare
        case filledSquare
        case changeLine
        case verticalBar
        case cross
        case wonCheck
        case hitMissVerdict
    }

    nonisolated struct MarkKeyItem11666: Equatable, Identifiable, Sendable {
        var id: String { "\(glyph.rawValue)-\(label)" }
        let glyph: MarkGlyph11666
        let label: String
    }

    /// Accessibility summary string for a story card's mark-grammar key.
    static func markKeyAccessibilitySummary(_ items: [MarkKeyItem11666]) -> String {
        guard !items.isEmpty else { return "" }
        let spoken = items.map { item -> String in
            item.label
                .replacingOccurrences(of: "✓ Happened / ✗ Did not happen", with: "happened or did not happen")
                .replacingOccurrences(of: "✓ Won / ✗ Lost", with: "won or lost")
                .replacingOccurrences(of: "✓ ", with: "")
                .replacingOccurrences(of: "✗ ", with: "")
        }
        return "Mark key: \(spoken.joined(separator: ", "))"
    }

    /// Builds the mark-grammar key items for a finish card (`NFLFinishCard9483`).
    static func finishMarkKey(for card: NFLFinishCard9483) -> [MarkKeyItem11666] {
        let initialLabel = card.namesDistinctBasis ? NFLFinishCard9483.earlierForecast : "Pregame"
        var items: [MarkKeyItem11666] = [
            MarkKeyItem11666(glyph: .hollowSquare, label: initialLabel)
        ]
        if card.projectedNow != nil && card.final == nil {
            items.append(MarkKeyItem11666(glyph: .filledSquare, label: "Recorded"))
            items.append(MarkKeyItem11666(glyph: .changeLine, label: "Change"))
        }
        if let final = card.final {
            items.append(MarkKeyItem11666(glyph: .cross, label: "Final"))
            if final.home != final.away {
                items.append(MarkKeyItem11666(glyph: .wonCheck, label: "✓ Won"))
            }
        }
        return items
    }

    /// Returns `"✓ Won"` for the winning side on a finished card (nil on ties or unfinished).
    static func finishWinnerBadge(for card: NFLFinishCard9483, isHome: Bool) -> String? {
        guard let final = card.final, final.home != final.away else { return nil }
        let homeWon = final.home > final.away
        return homeWon == isHome ? "✓ Won" : nil
    }

    /// Builds the mark-grammar key items for a player milestone card (`NFLMilestoneCard9483`).
    static func milestoneMarkKey(for card: NFLMilestoneCard9483) -> [MarkKeyItem11666] {
        var items: [MarkKeyItem11666] = [
            MarkKeyItem11666(glyph: .hollowCircle, label: "Pregame")
        ]
        if card.actual != nil {
            items.append(MarkKeyItem11666(glyph: .verticalBar, label: "Actual"))
        }
        if card.rungs.contains(where: { $0.hit != nil }) {
            items.append(MarkKeyItem11666(glyph: .hitMissVerdict, label: "✓ Happened / ✗ Did not happen"))
        }
        return items
    }

    /// Staleness copy for a milestone rung with `chance == nil`.
    static func milestoneNoChanceLabel(basis: NFLMilestoneCard9483.Basis) -> String {
        basis == .pregamePrice ? "No recent probability" : "No pregame chance"
    }

    /// Verdict label for a milestone rung under Atlas (`✓ Happened` / `✗ Did not happen`).
    static func milestoneVerdict(
        _ rung: NFLMilestoneCard9483.Rung,
        basis: NFLMilestoneCard9483.Basis,
        expanded: Bool
    ) -> String {
        let more = expanded ? " · details" : ""
        switch rung.hit {
        case true?:
            return "✓ Happened" + more
        case false?:
            return "✗ Did not happen" + more
        case nil:
            if rung.chance == nil {
                return !expanded ? "" : (basis == .pregamePrice ? "Last quote in details" : "Details")
            }
            return (basis == .pregamePrice ? "Pregame chance" : "Before kickoff") + more
        }
    }

    /// Builds the mark-grammar key items for an NBA ladder card (`NBALadderCard9483`).
    static func ladderMarkKey(for card: NBALadderCard9483) -> [MarkKeyItem11666] {
        var items: [MarkKeyItem11666] = [
            MarkKeyItem11666(glyph: .hollowCircle, label: "Pregame")
        ]
        if card.points.contains(where: { $0.now != nil }) {
            items.append(MarkKeyItem11666(glyph: .filledCircle, label: "Recorded"))
            items.append(MarkKeyItem11666(glyph: .changeLine, label: "Change"))
        }
        if card.actual != nil {
            items.append(MarkKeyItem11666(glyph: .verticalBar, label: "Actual"))
        }
        if card.forecast != nil {
            items.append(MarkKeyItem11666(glyph: .hollowSquare, label: "Projected"))
        }
        if card.points.contains(where: { $0.result != nil }) {
            items.append(MarkKeyItem11666(glyph: .hitMissVerdict, label: "✓ Happened / ✗ Did not happen"))
        }
        return items
    }

    /// Readout `(main, sub)` for an NBA ladder option under Atlas (`✓ Happened` / `✗ Did not happen`
    /// and `"No recent probability"`).
    static func ladderReadout(
        _ card: NBALadderCard9483,
        _ point: NBALadderCard9483.Point
    ) -> (main: String, sub: String) {
        let main: String
        if let chance = point.chance {
            main = "\(point.label) · \(formatProbability(chance))"
        } else {
            main = card.phase == .before ? "\(point.label) · No recent probability" : point.label
        }
        var parts: [String] = []
        if point.chance != nil {
            parts.append(card.phase == .before ? "Pregame chance" : "Before \(card.startWord)")
        } else if card.phase == .after && card.points.contains(where: { $0.chance != nil }) {
            parts.append("Pregame chance unavailable")
        }
        if let result = point.result {
            parts.append(result ? "✓ Happened" : "✗ Did not happen")
        }
        if let now = point.now {
            parts.append("now \(formatProbability(now))")
        }
        return (main, parts.joined(separator: " · "))
    }

    // MARK: - Shared Details Sheet Models (#11666 E3)

    /// Builds an `EventAtlasDetailsSheetModel11666` for a finish card (`NFLFinishCard9483`).
    static func detailsModel(
        for finish: NFLFinishCard9483,
        awayName: String,
        homeName: String
    ) -> EventAtlasDetailsSheetModel11666 {
        let pregameText = "\(awayName) \(NFLFinishCardView9483.pregameText(finish.pregame.away, whole: finish.printsPregameWhole)) · \(homeName) \(NFLFinishCardView9483.pregameText(finish.pregame.home, whole: finish.printsPregameWhole))"
        let primaryLabel: String
        let primaryValue: String
        if let final = finish.final {
            primaryLabel = "Final score"
            let winnerSuffix: String
            if final.home != final.away {
                winnerSuffix = " · \(final.home > final.away ? homeName : awayName) ✓ Won"
            } else {
                winnerSuffix = ""
            }
            primaryValue = "\(awayName) \(NFLFinishCardView9483.points(final.away)) – \(homeName) \(NFLFinishCardView9483.points(final.home))\(winnerSuffix)"
        } else if let now = finish.projectedNow {
            primaryLabel = "Projected now"
            primaryValue = "\(awayName) \(NFLFinishCardView9483.points(now.away)) · \(homeName) \(NFLFinishCardView9483.points(now.home))"
        } else {
            primaryLabel = "Projected finish"
            primaryValue = pregameText
        }
        let observedDate = finish.final?.at ?? finish.projectedNow?.at ?? finish.pregame.at
        let observedText = observedDate.map { EventAtlasChartMarks11666.formatExactTimestampPT($0) }
        return EventAtlasDetailsSheetModel11666(
            id: "finish-details",
            outcomeTitle: finish.headline(awayName: awayName, homeName: homeName),
            marketTitle: "\(awayName) at \(homeName) · \(finish.kicker)",
            primaryReadingLabel: primaryLabel,
            primaryReadingValue: primaryValue,
            pregameBaseline: pregameText,
            observedAtText: observedText,
            statusSummary: finish.missingCurrentNote,
            statusLabel: "Delivery",
            sourceLabel: nil
        )
    }

    /// Builds an `EventAtlasDetailsSheetModel11666` for a player milestone prop row.
    static func detailsModel(
        for prop: GameMarketPlayerProp?,
        card: NFLMilestoneCard9483? = nil,
        rowID: String
    ) -> EventAtlasDetailsSheetModel11666 {
        let rung = card?.rungs.first(where: { $0.rowID == rowID })
        let hit = prop?.hit ?? rung?.hit
        let pregameProb: Double? = card?.basis == .pregamePrice
            ? nil
            : (rung?.chance ?? prop?.pregameMark)
        let pregameText = pregameProb.map { formatProbability($0) }
        let primaryLabel: String
        let primaryValue: String
        if let hit {
            primaryLabel = "Result"
            let actualPart = (prop?.actual ?? card?.actual).map { " · Final \(NFLFinishCardView9483.points($0))" } ?? ""
            primaryValue = (hit ? "✓ Happened" : "✗ Did not happen") + actualPart
        } else if let quote = prop?.overProbability ?? (card?.basis == .pregamePrice ? rung?.chance : nil) {
            primaryLabel = "Last quote"
            primaryValue = formatProbability(quote)
        } else if let pregameText {
            primaryLabel = "Pregame chance"
            primaryValue = pregameText
        } else {
            primaryLabel = "Reading"
            primaryValue = EventAtlasStates11666.noRecentPrice
        }

        let outcomeTitle: String
        if let prop {
            outcomeTitle = prop.outcomeName
        } else if let card, let rung {
            outcomeTitle = "\(card.player): \(PlayerPropsFamily.targetLabel(rung.threshold))"
        } else {
            outcomeTitle = "Player milestone"
        }

        let marketTitle: String
        if let prop {
            marketTitle = prop.marketName
        } else if let card {
            marketTitle = "\(card.player) · \(card.stat)"
        } else {
            marketTitle = "Player prop"
        }

        let rawObserved = prop?.observedAt ?? rung?.observedAt
        let observedText = rawObserved.flatMap { SourceAge.preciseStamp($0) }
        let sourceLabel = EventAtlasHeadline11666.sourceAttribution(
            source: prop?.source,
            sourceCount: 1
        )
        return EventAtlasDetailsSheetModel11666(
            id: "milestone-\(rowID)",
            outcomeTitle: outcomeTitle,
            marketTitle: marketTitle,
            primaryReadingLabel: primaryLabel,
            primaryReadingValue: primaryValue,
            pregameBaseline: pregameText,
            observedAtText: observedText,
            statusSummary: nil,
            sourceLabel: sourceLabel
        )
    }

    /// Builds an `EventAtlasDetailsSheetModel11666` for an NBA ladder option detail.
    static func detailsModel(
        for detail: NBALadderCard9483.Detail,
        card: NBALadderCard9483? = nil,
        point: NBALadderCard9483.Point? = nil
    ) -> EventAtlasDetailsSheetModel11666 {
        let baselineProb = detail.baseline ?? (card?.phase == .before ? point?.chance : nil)
        let pregameText = baselineProb.map { prob in
            let stamp = SourceAge.preciseStamp(detail.baselineObservedAt)
            return stamp.map { "\(formatProbability(prob)) · \($0)" } ?? formatProbability(prob)
        }
        let primaryLabel: String
        let primaryValue: String
        if let result = detail.result {
            primaryLabel = "Result"
            let actualPart = card?.actual.map { " · Final \(card?.words($0) ?? "")" } ?? ""
            primaryValue = (result ? "✓ Happened" : "✗ Did not happen") + actualPart
        } else if let now = point?.now ?? detail.quoted {
            primaryLabel = "Last quote"
            primaryValue = formatProbability(now)
        } else if let baselineProb {
            primaryLabel = "Pregame baseline"
            primaryValue = formatProbability(baselineProb)
        } else {
            primaryLabel = "Reading"
            primaryValue = "No recent probability"
        }

        let observedText = SourceAge.preciseStamp(detail.observedAt)
        let sourceLabel: String?
        if detail.source == nil && detail.sourceCount > 1 {
            sourceLabel = "\(detail.sourceCount) sources, not combined"
        } else {
            sourceLabel = EventAtlasHeadline11666.sourceAttribution(
                source: detail.source,
                sourceCount: 1
            )
        }
        return EventAtlasDetailsSheetModel11666(
            id: "ladder-\(detail.label)",
            outcomeTitle: detail.label,
            marketTitle: detail.marketName,
            primaryReadingLabel: primaryLabel,
            primaryReadingValue: primaryValue,
            pregameBaseline: pregameText,
            observedAtText: observedText,
            statusSummary: nil,
            sourceLabel: sourceLabel
        )
    }

    /// Resolves a reader details sheet (`NFLCardReader9483`) for a given `rowID`
    /// when `ReleaseSurfaces.isEventPageAtlasEnabled()` is active, including MLB
    /// story card originals (`#11666` Step E6a).
    static func readerDetailsModel(
        rowID: String,
        cards: [NFLEventCard9483],
        rows: [String: GameMarketPlayerProp],
        awayName: String,
        homeName: String
    ) -> EventAtlasDetailsSheetModel11666? {
        if let mlbOriginal = MLBFinalDeck11284.original(rowID, in: cards) {
            return EventAtlasMlbCards11666.detailsModel(for: mlbOriginal)
        }
        for card in cards {
            if case .nhlScoring(let scoring) = card,
               let entry = scoring.entries.first(where: { $0.id == rowID || $0.rowId == rowID }) {
                return EventAtlasNhlCards11666.detailsModel(for: entry, card: scoring)
            }
            if case .soccerThreeWay(let threeWay) = card,
               let leg = threeWay.legs.first(where: { $0.id == rowID }) {
                return EventAtlasSoccerCards11666.detailsModel(for: leg, card: threeWay)
            }
            if case .soccerBothTeams(let bothTeams) = card,
               let leg = bothTeams.legs.first(where: { $0.id == rowID }) {
                return EventAtlasSoccerCards11666.detailsModel(for: leg, card: bothTeams)
            }
            if case .soccerFirstTeam(let firstTeam) = card,
               let leg = firstTeam.legs.first(where: { $0.id == rowID }) {
                return EventAtlasSoccerCards11666.detailsModel(for: leg, card: firstTeam)
            }
            if case .soccerHalves(let halves) = card {
                for section in halves.sections {
                    if let leg = section.legs.first(where: { $0.id == rowID }) {
                        return EventAtlasSoccerCards11666.detailsModel(for: leg, section: section, card: halves)
                    }
                }
            }
            if case .soccerExactScore(let exactScore) = card {
                if let cell = exactScore.cells.first(where: { $0.id == rowID || $0.key == rowID }) {
                    return EventAtlasSoccerCards11666.detailsModel(for: cell, card: exactScore)
                }
                if let otherCell = exactScore.otherCell,
                   (otherCell.id == rowID || otherCell.key == rowID) {
                    return EventAtlasSoccerCards11666.detailsModel(for: otherCell, card: exactScore)
                }
            }
            if case .tennisSets(let tennisSets) = card {
                for step in tennisSets.sets {
                    if step.home.id == rowID {
                        return EventAtlasTennisCards11666.detailsModel(for: step.home, card: tennisSets)
                    }
                    if step.away.id == rowID {
                        return EventAtlasTennisCards11666.detailsModel(for: step.away, card: tennisSets)
                    }
                }
            }
            if case .tennisExactScore(let tennisExactScore) = card,
               let outcome = tennisExactScore.outcomes.first(where: { $0.id == rowID || $0.key == rowID }) {
                return EventAtlasTennisCards11666.detailsModel(for: outcome, card: tennisExactScore)
            }
            if case .nflPeriodWinners(let periodWinners) = card {
                for panel in periodWinners.panels {
                    if let leg = panel.legs.first(where: { $0.id == rowID }) {
                        return EventAtlasFootballCards11666.detailsModel(for: leg, panel: panel, card: periodWinners)
                    }
                }
            }
            if case .nflPairedMilestones(let pairedMilestones) = card {
                for group in pairedMilestones.groups {
                    if let away = group.away, away.id == rowID {
                        return EventAtlasFootballCards11666.detailsModel(for: away, card: pairedMilestones)
                    }
                    if let home = group.home, home.id == rowID {
                        return EventAtlasFootballCards11666.detailsModel(for: home, card: pairedMilestones)
                    }
                }
            }
        }
        if rowID == "finish" {
            for card in cards {
                if case .finish(let finish) = card {
                    return detailsModel(for: finish, awayName: awayName, homeName: homeName)
                }
            }
        }
        if rows[rowID] == nil,
           let detail = NFLCardReaderHold9483.ladderDetail(rowID, in: cards) {
            var matchedCard: NBALadderCard9483?
            var matchedPoint: NBALadderCard9483.Point?
            for card in cards {
                if case .ladder(let ladder) = card,
                   let pt = ladder.points.first(where: { $0.optionKey == rowID }) {
                    matchedCard = ladder
                    matchedPoint = pt
                    break
                }
            }
            return detailsModel(for: detail, card: matchedCard, point: matchedPoint)
        }
        var matchedMilestone: NFLMilestoneCard9483?
        for card in cards {
            if case .milestone(let milestone) = card,
               milestone.rungs.contains(where: { $0.rowID == rowID }) {
                matchedMilestone = milestone
                break
            }
            if case .nflCombinedYards(let combined) = card,
               combined.milestone.rungs.contains(where: { $0.rowID == rowID }) {
                matchedMilestone = combined.milestone
                break
            }
        }
        return detailsModel(for: rows[rowID], card: matchedMilestone, rowID: rowID)
    }
}

/// Compact mark-grammar key strip rendered at the top of a story card when
/// `ReleaseSurfaces.isEventPageAtlasEnabled()` is active.
struct EventAtlasStoryCardMarkKeyView11666: View {
    let items: [EventAtlasStoryCards11666.MarkKeyItem11666]
    @ScaledMetric(relativeTo: .caption2) private var glyphSize: CGFloat = 7
    @ScaledMetric(relativeTo: .caption2) private var changeWidth: CGFloat = 10
    @ScaledMetric(relativeTo: .caption2) private var barHeight: CGFloat = 8
    @ScaledMetric(relativeTo: .caption2) private var crossFontSize: CGFloat = 8

    var body: some View {
        if !items.isEmpty {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 10) {
                    ForEach(items) { item in
                        itemRow(item)
                            .fixedSize(horizontal: true, vertical: false)
                    }
                }
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(items) { item in
                        itemRow(item)
                    }
                }
            }
            .accessibilityElement(children: .combine)
            .accessibilityLabel(EventAtlasStoryCards11666.markKeyAccessibilitySummary(items))
            .accessibilityIdentifier("atlas-story-card-mark-key-11666")
        }
    }

    private func itemRow(_ item: EventAtlasStoryCards11666.MarkKeyItem11666) -> some View {
        HStack(spacing: 4) {
            glyphView(item.glyph)
                .accessibilityHidden(true)
            Text(item.label)
                .font(.caption2)
                .foregroundStyle(item.glyph == .wonCheck ? DS.greenReadable : DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    @ViewBuilder
    private func glyphView(_ glyph: EventAtlasStoryCards11666.MarkGlyph11666) -> some View {
        switch glyph {
        case .hollowCircle:
            Circle()
                .strokeBorder(Color.secondary, lineWidth: 1.5)
                .frame(width: glyphSize, height: glyphSize)
        case .filledCircle:
            Circle()
                .fill(Color.primary)
                .frame(width: glyphSize, height: glyphSize)
        case .hollowSquare:
            Rectangle()
                .strokeBorder(Color.secondary, lineWidth: 1.5)
                .frame(width: glyphSize, height: glyphSize)
        case .filledSquare:
            Rectangle()
                .fill(Color.primary)
                .frame(width: glyphSize, height: glyphSize)
        case .changeLine:
            Rectangle()
                .fill(Color.secondary)
                .frame(width: changeWidth, height: 1.5)
        case .verticalBar:
            Rectangle()
                .fill(Color.primary)
                .frame(width: 1.5, height: barHeight)
        case .cross:
            Image(systemName: "plus")
                .font(.system(size: crossFontSize, weight: .bold))
                .foregroundStyle(Color.primary)
        case .wonCheck, .hitMissVerdict:
            EmptyView()
        }
    }
}
