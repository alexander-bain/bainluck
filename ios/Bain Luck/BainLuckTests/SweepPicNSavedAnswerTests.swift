import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged, and only for the branch that adds these (#16314): the Fix box with the
/// reason that was kept, and a card whose saved answer cannot be read after a lost reply. Made up.
@MainActor
final class SweepPicNSavedAnswerTests: XCTestCase {
    private static let keep = LabelChoiceSpec14562(value: "keep", label: "Keep", hint: "Good as it is")
    private static let fix = LabelChoiceSpec14562(value: "fix", label: "Fix", hint: "Good idea, wrong words")
    private static let drop = LabelChoiceSpec14562(value: "drop", label: "Drop", hint: "Not worth a card")

    private final class Line {
        var isDown = false
    }

    private func signedIn() -> AuthManager {
        let auth = AuthManager(restoreOnInit: false)
        auth.setAuthenticatedUserForTest14562(
            AuthUser(id: 14346, email: nil, displayName: "Sample Reader", photoUrl: nil, onboardingCompleted: true, createdAt: nil),
            accessLevel: "labeler")
        return auth
    }

    private func inboxModel(_ line: Line) throws -> DailyLabelingViewModel14562 {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let titles = ["Will it snow in Larkmoor on New Year's Day?", "Who wins the Larkmoor Open final?"]
        var items: [UnifiedLabelItem14562] = []
        for (index, title) in titles.enumerated() {
            items.append(try decoder.decode(UnifiedLabelItem14562.self, from: Data("""
            {"item_key": "card-\(index + 1)", "position": \(index + 1), "kind": "keep_fix_drop",
             "prompt": "Keep, fix, or drop this card?",
             "card": {"title": "\(title)", "category": "Weather", "layout": "rows",
                      "preview_rows": [{"label": "Yes", "percent": 64}, {"label": "No", "percent": 36}]}}
            """.utf8)))
        }
        let detail = UnifiedBatchDetailResponse14562(
            batchId: "label-triage-example", surface: "label_triage", questionKind: "keep_fix_drop",
            title: "Example cards", shortLabel: "Example", intro: "Check each card.", instructions: [],
            choices: [Self.keep, Self.fix, Self.drop], examples: [], totalItems: 2, alreadyCompleted: 0,
            checkScore: nil, dailyStreak: nil, flaggedResolvedCount: nil, flaggedResolvedMessage: nil, items: items)
        let summary = UnifiedBatchSummaryOption14562(
            batchId: detail.batchId, surface: detail.surface, questionKind: detail.questionKind, title: detail.title,
            shortLabel: detail.shortLabel, intro: detail.intro, exampleCount: 0, totalItems: 2, completedCount: 0)
        return DailyLabelingViewModel14562(
            fetchBatchesHandler: {
                UnifiedBatchListResponse14562(
                    grader: "helper", allowedCategories: nil, dailyStreak: nil, flaggedResolvedCount: nil,
                    flaggedResolvedMessage: nil, dailyStatusMessage: nil, batches: [summary])
            },
            fetchBatchDetailHandler: { _ in detail },
            submitAnswerHandler: { request in
                if line.isDown { throw APIError.networkError(underlying: URLError(.networkConnectionLost)) }
                return UnifiedLabelAnswerResponse14562(
                    status: "ok", batchId: request.batchId, surface: "label_triage", itemKey: request.itemKey,
                    position: request.position, answer: request.answer, grader: "helper", expert: false,
                    checkFeedback: nil, checkScore: nil, dailyStreak: nil)
            })
    }

    private func draw(_ model: DailyLabelingViewModel14562, _ name: String, _ scheme: ColorScheme) async throws {
        let page = NavigationStack { DailyLabelingView14562(viewModelForTest: model, showIntroForTest: false) }
            .environmentObject(signedIn())
        let shot = SweepShot1223(page, height: 1000, scheme: scheme, loops: 6)
        await shot.wait(1.2)
        try shot.save("\(name)-\(scheme == .dark ? "dark" : "light")")
        if scheme == .light { try SweepShot1223.saveText(shot.spokenStops(), "\(name)-spoken") }
        shot.close()
    }

    func testTheFixBoxWithTheReasonThatWasKept() async throws {
        defer { DailyLabelingStore14562.shared.reset() }
        for scheme in [ColorScheme.light, .dark] {
            DailyLabelingStore14562.shared.reset()
            let model = try inboxModel(Line())
            await model.load()
            model.fixNoteText = "Say which town"
            await model.saveFix(Self.fix, reason: DailyLabelFixReasons14562.options[0])
            model.goBack()
            await model.triggerChoice(Self.fix)
            try await draw(model, "inbox-3-fix-box-with-the-kept-reason", scheme)
        }
    }

    func testACardWhoseSavedAnswerCannotBeRead() async throws {
        defer { DailyLabelingStore14562.shared.reset() }
        for scheme in [ColorScheme.light, .dark] {
            DailyLabelingStore14562.shared.reset()
            let line = Line()
            let model = try inboxModel(line)
            await model.load()
            await model.submit(choice: Self.keep)
            model.goBack()
            line.isDown = true
            await model.submit(choice: Self.drop)
            await model.savedCheck?.value
            try await draw(model, "inbox-4-nothing-current-after-a-lost-reply", scheme)
        }
    }
}
