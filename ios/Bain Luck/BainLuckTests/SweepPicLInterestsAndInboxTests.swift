import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: Your Interests, the grading inbox with Back, a saved Game card, and a
/// market the venue called off. All made up. Draws on both trees; a step that has no button is skipped.
@MainActor
final class SweepPicLInterestsAndInboxTests: XCTestCase {
    private func settle(_ shot: SweepShot1223, _ seconds: Double = 0.8) async { await shot.wait(seconds) }

    private func element(_ shot: SweepShot1223, id: String) -> NSObject? {
        DailyGameAXTreeCall227.element(identifiedBy: id, in: shot.host)
    }

    private func element(_ shot: SweepShot1223, words: String) -> NSObject? {
        DailyGameAXTreeCall227.element(in: shot.host.view, matchingLabel: { $0.contains(words) })
    }

    private func signedIn() -> AuthManager {
        let auth = AuthManager(restoreOnInit: false)
        auth.setAuthenticatedUserForTest14562(
            AuthUser(id: 14346, email: nil, displayName: "Sample Reader", photoUrl: nil, onboardingCompleted: true, createdAt: nil),
            accessLevel: "labeler")
        return auth
    }

    /// Moves the page so the line that carries `words` stands under the title bar.
    private func scroll(_ shot: SweepShot1223, to words: String) async {
        guard let line = element(shot, words: words),
              let list = DailyGameAXTreeCall227.firstScrollView(in: shot.host.view) else { return }
        let most = max(0, list.contentSize.height - list.bounds.height)
        let target = min(most, max(0, list.contentOffset.y + line.accessibilityFrame.minY - 150))
        list.setContentOffset(CGPoint(x: 0, y: target), animated: false)
        await settle(shot, 0.6)
    }

    private func look(_ scheme: ColorScheme) -> String { scheme == .dark ? "dark" : "light" }

    func testYourInterests() async throws {
        let prefs = PreferencesResponse(
            homeLocation: nil, sportAffinities: ["nba": 1.0, "nfl": 1.0], onboardingCompleted: true, favorites: [])
        for scheme in [ColorScheme.light, .dark] {
            let page = NavigationStack { PreferencesView(loadedPrefsForTest: prefs) }.environmentObject(signedIn())
            let shot = SweepShot1223(page, height: 844, scheme: scheme, loops: 6)
            await settle(shot, 1)
            await scroll(shot, to: "Your Interests")
            try shot.save("interests-1-as-the-page-opens-\(look(scheme))")
            shot.close()
        }
    }

    // MARK: - The grading inbox

    private func inboxModel() throws -> DailyLabelingViewModel14562 {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let titles = ["Will it snow in Larkmoor on New Year's Day?", "Who wins the Larkmoor Open final?", "Will the Harbor Bridge open before spring?"]
        var items: [UnifiedLabelItem14562] = []
        for (index, title) in titles.enumerated() {
            items.append(try decoder.decode(UnifiedLabelItem14562.self, from: Data("""
            {"item_key": "card-\(index + 1)", "position": \(index + 1), "kind": "keep_fix_drop",
             "prompt": "Keep, fix, or drop this card?",
             "card": {"title": "\(title)", "category": "Weather", "layout": "rows",
                      "preview_rows": [{"label": "Yes", "percent": 64}, {"label": "No", "percent": 36}]}}
            """.utf8)))
        }
        let choices = [
            LabelChoiceSpec14562(value: "keep", label: "Keep", hint: "Good as it is"),
            LabelChoiceSpec14562(value: "fix", label: "Fix", hint: "Good idea, wrong words"),
            LabelChoiceSpec14562(value: "drop", label: "Drop", hint: "Not worth a card"),
        ]
        let detail = UnifiedBatchDetailResponse14562(
            batchId: "label-triage-example", surface: "label_triage", questionKind: "keep_fix_drop",
            title: "Example cards", shortLabel: "Example", intro: "Check each card.", instructions: [],
            choices: choices, examples: [], totalItems: 3, alreadyCompleted: 0, checkScore: nil, dailyStreak: nil,
            flaggedResolvedCount: nil, flaggedResolvedMessage: nil, items: items)
        let summary = UnifiedBatchSummaryOption14562(
            batchId: detail.batchId, surface: detail.surface, questionKind: detail.questionKind, title: detail.title,
            shortLabel: detail.shortLabel, intro: detail.intro, exampleCount: 0, totalItems: 3, completedCount: 0)
        return DailyLabelingViewModel14562(
            fetchBatchesHandler: {
                UnifiedBatchListResponse14562(
                    grader: "helper", allowedCategories: nil, dailyStreak: nil, flaggedResolvedCount: nil,
                    flaggedResolvedMessage: nil, dailyStatusMessage: nil, batches: [summary])
            },
            fetchBatchDetailHandler: { _ in detail },
            submitAnswerHandler: { request in
                UnifiedLabelAnswerResponse14562(
                    status: "ok", batchId: request.batchId, surface: "label_triage", itemKey: request.itemKey,
                    position: request.position, answer: request.answer, grader: "helper", expert: false,
                    checkFeedback: AnswerCheckFeedback14562(
                        isCheck: false, checkKind: nil, caught: nil, expectedAnswer: nil, line: nil),
                    checkScore: nil, dailyStreak: nil)
            })
    }

    func testTheGradingInboxAfterOneAnswer() async throws {
        defer { DailyLabelingStore14562.shared.reset() }
        for scheme in [ColorScheme.light, .dark] {
            DailyLabelingStore14562.shared.reset()
            let model = try inboxModel()
            await model.load()
            await model.submit(choice: LabelChoiceSpec14562(value: "keep", label: "Keep", hint: "Good as it is"))
            let page = NavigationStack { DailyLabelingView14562(viewModelForTest: model, showIntroForTest: false) }
                .environmentObject(signedIn())
            let shot = SweepShot1223(page, height: 844, scheme: scheme, loops: 6)
            await settle(shot, 1.2)
            try shot.save("inbox-1-after-one-answer-\(look(scheme))")
            if let back = element(shot, id: "daily-labeling-back-16314") {
                _ = back.accessibilityActivate()
                await settle(shot, 1)
                try shot.save("inbox-2-after-back-\(look(scheme))")
                if scheme == .light { try SweepShot1223.saveText(shot.spokenStops(), "inbox-2-after-back-spoken") }
            }
            shot.close()
        }
    }

    private func savedCard(_ title: String, _ rows: String, layout: String = "rows", source: String = "guess") throws -> UnifiedCardPayload14562 {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(UnifiedCardPayload14562.self, from: Data("""
        {"title": "\(title)", "headline": "\(title)", "source": "\(source)", "category": "Soccer",
         "date_line": "2027-02-14", "layout": "\(layout)", "footer_note": "Birch won it last time.",
         "preview_rows": [\(rows)]}
        """.utf8))
    }

    private func drawSaved(_ card: UnifiedCardPayload14562, _ name: String, press: String? = nil) async throws {
        for scheme in [ColorScheme.light, .dark] {
            let view = ScrollView {
                UnifiedLabelCard14562(kind: "keep_fix_drop", prompt: "Great, keep, fix, or drop?", card: card).padding(16)
            }
            .background(Color(UIColor.systemGroupedBackground))
            let shot = SweepShot1223(view, height: 560, scheme: scheme, loops: 6)
            await settle(shot)
            try shot.save("\(name)-\(look(scheme))")
            if let press, let pick = element(shot, id: press) {
                _ = pick.accessibilityActivate()
                await settle(shot)
                try shot.save("\(name)-after-a-guess-\(look(scheme))")
            }
            shot.close()
        }
    }

    func testSavedCards() async throws {
        let four = """
        {"label": "Aqua", "percent": 21}, {"label": "Birch", "percent": 37}, {"label": "Cedar", "percent": 33}, {"label": "Dune", "percent": 9}
        """
        try await drawSaved(
            savedCard("Who wins the Larkmoor Cup?", four), "saved-four-teams", press: "label-game-choice-1-16316")
        try await drawSaved(
            savedCard("Who wins the Larkmoor Open final?", #"{"label": "Marlow Finch", "percent": 58}, {"label": "Juniper Vale", "percent": 42}"#),
            "saved-two-names")
        try await drawSaved(
            savedCard("How likely is snow in Larkmoor on New Year's Day?", """
            {"label": "What the player does", "display_value": "Slide 0–100%"}, {"label": "The answer", "percent": 62}
            """), "saved-slider")
        try await drawSaved(savedCard("Who wins the Larkmoor Cup?", four, source: "discover"), "saved-discover-card")
    }

    // MARK: - A market the venue called off (#12656)

    private nonisolated final class Market: FuturesDetailProviding, @unchecked Sendable {
        let detail: FuturesMarketDetail
        init(_ detail: FuturesMarketDetail) { self.detail = detail }
        nonisolated func fetchFuturesDetail(id: Int) async throws -> FuturesMarketDetail { detail }
    }

    private final class Quiet: LiveStreamHandle, @unchecked Sendable {
        var isClosed = false
        func on(_ event: String, _ callback: @escaping @MainActor (String) -> Void) {}
        func close() { isClosed = true }
    }

    func testAMarketTheVenueCalledOff() async throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let detail = try decoder.decode(FuturesMarketDetail.self, from: Data("""
        {"id": 126561, "name": "Larkmoor Open: Marlow Finch vs Juniper Vale", "status": "resolved", "source": "polymarket",
         "outcome_count": 2, "outcomes": [
           {"id": 11, "name": "Marlow Finch", "probability": 0.5, "is_winner": false, "resolution_source": "api_settlement",
            "settlement_display": {"verdict": "void", "basis": "venue_voided"}},
           {"id": 12, "name": "Juniper Vale", "probability": 0.5, "is_winner": false, "resolution_source": "api_settlement",
            "settlement_display": {"verdict": "void", "basis": "venue_voided"}}]}
        """.utf8))
        let timeline = try decoder.decode(ProbabilityTimelineResponse.self, from: Data("""
        {"market_id": 126561, "market_name": "Larkmoor Open: Marlow Finch vs Juniper Vale", "hours": 168, "top": 0,
         "bucket_seconds": 3600, "timeline": [], "outcomes": []}
        """.utf8))
        for scheme in [ColorScheme.light, .dark] {
            let model = FuturesDetailViewModel(marketId: 126561, client: Market(detail), makeStreamHandle: { _ in Quiet() })
            await model.load()
            let page = NavigationStack {
                FuturesDetailView(marketId: 126561, viewModelForTest: model, preloadedTimelineForTest: timeline)
            }
            let shot = SweepShot1223(page, height: 760, scheme: scheme, loops: 6)
            await settle(shot, 1.2)
            try shot.save("voided-market-page-\(look(scheme))")
            model.setVisible(false)
            shot.close()
        }
    }
}
