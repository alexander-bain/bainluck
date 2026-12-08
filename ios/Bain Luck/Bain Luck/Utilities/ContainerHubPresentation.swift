import Foundation
import SwiftUI

/// #13417 — Two-column layout geometry for set pages (`ContainerHubView`),
/// keeping compact widths (iPhone, Split View, Slide Over) and accessibility
/// text sizes single-column so no card text cuts off.
enum ContainerHubGridLayout13417 {
    static let spacing: CGFloat = 16
    static let minimumTwoColumnCardWidth: CGFloat = 340
    static let maxContentWidth: CGFloat = 900
    static let contentHorizontalPadding: CGFloat = 18

    nonisolated static func innerContentWidth(containerWidth: CGFloat) -> CGFloat {
        guard containerWidth.isFinite, containerWidth > 0 else { return 0 }
        return max(0, min(containerWidth, maxContentWidth) - contentHorizontalPadding * 2)
    }

    nonisolated static func columnCount(
        horizontalSizeClass: UserInterfaceSizeClass?,
        dynamicTypeSize: DynamicTypeSize,
        availableWidth: CGFloat? = nil
    ) -> Int {
        guard horizontalSizeClass == .regular else { return 1 }
        if dynamicTypeSize.isAccessibilitySize { return 1 }
        if let availableWidth {
            let perColumnWidth = (availableWidth - spacing) / 2
            if perColumnWidth < minimumTwoColumnCardWidth {
                return 1
            }
        }
        return 2
    }
}

/// Sensible groups, in the server's order. No bracket, favorite inference,
/// synthesized membership or assembly-result-to-reader-state translation.
nonisolated struct ContainerHubPresentation: Sendable {
    let response: ContainerHubResponse

    var title: String? {
        response.state == .published || response.state == .empty ? response.container?.name : nil
    }
    var subtitle: String? {
        guard response.state == .published,
              let raw = response.subtitle?.trimmingCharacters(in: .whitespacesAndNewlines),
              !raw.isEmpty else {
            return nil
        }
        return raw
    }

    /// #11040 / #13103: One-line plain-English reason directly under the set's title,
    /// matching web's `CollectionHub` (`shown.dek ?? shown.subtitle ?? shown.edition`)
    /// instead of exposing internal pagination counts at the top of the screen.
    var headerReasonLine: String? {
        guard response.state == .published else { return nil }
        if let subtitle { return subtitle }
        if response.edition?.family == "departure" {
            return "When this job might end, and what comes next. Each market keeps its own number, because their rules can differ."
        }
        if response.edition?.isTheme == true {
            switch response.edition?.subject {
            case "oscars":
                return "Nomination and win chances across every Academy Award category."
            case "ai":
                return "Live market chances across AI models, milestones, and regulation."
            default:
                break
            }
        }
        if let edition = response.edition {
            if edition.kind == "mlb_postseason", let season = edition.season {
                return "MLB \(season) Postseason games, results, and championship markets."
            }
            if edition.kind == "nfl_week", let season = edition.season, let week = edition.week {
                let stage = edition.stage == "Regular Season" ? "" : "\((edition.stage ?? "").trimmingCharacters(in: .whitespaces)) "
                return "NFL \(season) \(stage)Week \(week) matchups and related markets."
            }
            if edition.kind == "nfl_season", let season = edition.season {
                return "NFL \(season) weekly slates and championship markets."
            }
        }
        return nil
    }

    /// Decision 656: A outgoing share sentence for this set page (`ContainerHubView`).
    @MainActor
    var shareSentence: String {
        let bundleMembers: [BundleShareMember656A] = members.compactMap { member -> BundleShareMember656A? in
            guard case .question(let feed, let search) = member.card else { return nil }
            let rowName = member.shortLabel ?? search.shortLabel ?? feed.shortLabel ?? feed.name
            let leaderName: String?
            let leaderProb: Double?
            let leaderRendered: Int?
            if let s = search.topOutcomes?.first {
                leaderName = s.name
                leaderProb = s.probability
                leaderRendered = s.renderedPercent
            } else if let f = feed.topOutcomes?.first {
                leaderName = f.name
                leaderProb = f.probability
                leaderRendered = f.renderedPercent
            } else {
                leaderName = nil
                leaderProb = nil
                leaderRendered = nil
            }
            let hasWinnerOutcome = (search.topOutcomes?.contains(where: { $0.isWinner == true }) ?? false)
            let isMemberResolved = isShareMemberSettled656A(
                status: feed.status,
                resolved: feed.resolved,
                winner: feed.winner
            ) || isShareMemberSettled656A(
                status: search.status,
                hasWinnerOutcome: hasWinnerOutcome
            )
            let pctText = formatOpenShareProbability656A(leaderProb, renderedPercent: leaderRendered)
            return BundleShareMember656A(
                name: rowName,
                leaderLabel: leaderName,
                percentText: pctText,
                isResolved: isMemberResolved,
                probability: leaderProb
            )
        }
        return buildCollectionPageShareSentence656A(
            title: title,
            shortName: response.container?.shortName,
            isTheme: response.edition?.isTheme == true,
            isPairedComparison: response.pairedMetricSet != nil,
            members: bundleMembers
        )
    }

    /// Bottom pager count for paginated theme sets, matching web's `CollectionHub` footer pager.
    var pagerCountLabel: String? {
        guard response.state == .published,
              response.edition?.isTheme == true,
              loadedCount > 0 else {
            return nil
        }
        return "\(loadedCount) of \(max(totalCount, loadedCount)) markets"
    }
    var sections: [ContainerHubSection] { response.sections }
    var hasMachinerySections: Bool { sections.contains { $0.visualBlock != nil } }
    var children: [ContainerHubChild] { response.children.filter(\.canOpen) }
    var members: [ContainerHubMember] { sections.flatMap(\.members) }

    nonisolated struct DisplaySection: Identifiable, Sendable {
        let id: Int
        let sectionClass: String
        let title: String?
        let note: String?
        let members: [ContainerHubMember]
        let visualBlock: MachineryVisualBlock?
    }

    /// A question shown under a rendered event has one home on the screen.
    /// Keep the published sections/inventory intact for counts and anchors;
    /// this projection only removes the second, standalone rendering.
    var displaySections: [DisplaySection] {
        let relatedIds = Set(members.flatMap { relatedQuestions(for: $0) }.map(\.id))
        return sections.enumerated().compactMap { index, section in
            if let vb = section.visualBlock {
                return DisplaySection(
                    id: index,
                    sectionClass: section.sectionClass,
                    title: section.title,
                    note: section.note,
                    members: section.members,
                    visualBlock: vb
                )
            }
            let standalone = section.members.filter { !relatedIds.contains($0.id) }
            guard !standalone.isEmpty else { return nil }
            return DisplaySection(
                id: index,
                sectionClass: section.sectionClass,
                title: section.title,
                note: section.note,
                members: standalone,
                visualBlock: nil
            )
        }
    }
    var loadedCount: Int { members.count }
    var totalCount: Int { response.counts?.shownCount ?? response.memberCount }
    var countLabel: String? {
        guard response.state == .published, response.edition?.isTheme == true else { return nil }
        return "\(loadedCount) of \(totalCount) markets loaded"
    }
    func sectionTitle(_ sectionClass: String) -> String {
        if response.edition?.isTheme == true {
            if response.edition?.subject == "oscars" && sectionClass == "title" { return "Award winners" }
            if response.edition?.subject == "oscars" && sectionClass == "advancement" { return "Nominations" }
            return "Markets"
        }
        return Self.sectionTitle(sectionClass)
    }
    func resolvedSectionTitle(_ section: DisplaySection) -> String {
        if let explicit = section.title?.trimmingCharacters(in: .whitespacesAndNewlines), !explicit.isEmpty {
            return explicit
        }
        return sectionTitle(section.sectionClass)
    }
    var isPartial: Bool {
        guard response.state == .published else { return false }
        if hasMachinerySections {
            return response.withheldCount > 0 || !response.withheld.isEmpty
        }
        return response.counts?.inventoryComplete == false
            || (response.counts?.withheldCount.values.reduce(0, +) ?? 0) > 0
            || response.withheldCount > 0
            || !response.withheld.isEmpty
            || sections.contains { $0.unavailableCount > 0 || $0.count != $0.members.count }
            || members.count != response.memberCount
    }

    var note: String? {
        let noun = response.edition?.isTheme == true ? "markets" : "games or markets"
        switch response.state {
        case .unpublished: return response.reason == "building" ? "This collection is being updated. Try again shortly." : "This collection isn't available yet."
        case .withdrawn: return "This collection is no longer available."
        case .empty: return "There are no \(noun) in this collection right now."
        case .unavailable: return "This collection isn't available right now."
        case .published:
            if isPartial { return "Some \(noun) aren't available right now." }
            if hasMachinerySections { return nil }
            return members.isEmpty && children.isEmpty ? "No \(noun) are available right now." : nil
        }
    }

    static func sectionTitle(_ sectionClass: String) -> String {
        switch sectionClass {
        case "match_winner": return "Games and winners"
        case "prop": return "Player and game props"
        case "title": return "Championship"
        case "advancement": return "Advancement"
        // #11547 (Alex: a market is not a "question") — the game page's related
        // tab and this section share one name.
        case "side_question": return "Other markets"
        case "doubles": return "Doubles"
        default: return "More"
        }
    }

    /// A related question is present AND linked to THIS rendered event on both sides of
    /// the published contract. Season-long questions stay in their own section.
    func relatedQuestions(for member: ContainerHubMember) -> [ContainerHubMember] {
        guard case .event = member.card else { return [] }
        let ids = Set(member.questionIds)
        return members.filter { $0.type == "market" && ids.contains($0.memberId) && $0.eventId == member.memberId }
    }

    /// #10146: a game with questions gets one quiet "More on this game" row that opens
    /// the same game page its card opens. No count (the game page applies its own display
    /// rules, so a hub number would overclaim) and no short list (no ranking to back one).
    func moreOnGameRoute(for member: ContainerHubMember) -> Route? {
        relatedQuestions(for: member).isEmpty ? nil : .eventDetail(id: member.memberId)
    }

    static func questionNeedsVerdictRows(_ market: SearchFuturesMarket) -> Bool {
        market.status == "resolved" || market.topOutcomes?.contains { $0.verdict(in: market) != nil } == true
    }

    @MainActor
    static func outcomeLabel(_ outcome: SearchFuturesOutcome, market: SearchFuturesMarket) -> String {
        if let verdict = outcome.verdict(in: market) { return verdict.label }
        if market.status == "resolved" { return "Result unavailable" }
        return outcome.probability.map { formatProbability($0) } ?? "Probability unavailable"
    }
}

/// Held per screen, never globally by slug. Returning revalidates without
/// rebuilding the parent; revision changes only clear a removed anchor.
nonisolated struct ContainerHubReadingContext: Equatable, Sendable {
    private(set) var identity: ContainerHubResponse.Identity?
    var scrollMemberId: String?
    private(set) var selectedMemberId: String?

    mutating func open(_ member: ContainerHubMember) {
        selectedMemberId = member.id
    }

    mutating func accept(_ presentation: ContainerHubPresentation) {
        identity = presentation.response.identity
        let ids = Set(presentation.members.map(\.id) + presentation.children.map { "container:\($0.slug)" })
        if let scrollMemberId, !ids.contains(scrollMemberId) { self.scrollMemberId = nil }
        if let selectedMemberId, !ids.contains(selectedMemberId) { self.selectedMemberId = nil }
    }
}
