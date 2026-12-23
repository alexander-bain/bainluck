import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged, and only for the branch that adds these (#16314): what a grader sees after a
/// reply was lost. The cards are made up, and the server is a stand-in with the real server's own rule.
@MainActor
final class SweepPicNSavedAnswerTests: XCTestCase {
    private static let keep = LabelChoiceSpec14562(value: "keep", label: "Keep", hint: "Good as it is")
    private static let fix = LabelChoiceSpec14562(value: "fix", label: "Fix", hint: "Good idea, wrong words")
    private static let drop = LabelChoiceSpec14562(value: "drop", label: "Drop", hint: "Not worth a card")

    /// Holds the app's question to the server until the test opens it.
    @MainActor
    private final class Gate {
        private var waiting: [CheckedContinuation<Void, Never>] = []
        private var isOpen = false

        var isHolding: Bool { !waiting.isEmpty }

        func wait() async {
            if isOpen { return }
            await withCheckedContinuation { waiting.append($0) }
        }

        func open() {
            isOpen = true
            waiting.forEach { $0.resume() }
            waiting = []
        }
    }

    /// One saved answer a card: the same answer again is fine, a different one needs `revise`.
    private final class Keeper {
        struct Row: Equatable {
            let answer: String
            let note: String?
        }

        var rows: [String: Row] = [:]
        var losesNextRequest = false
        var savesNextButLosesTheReplyAndGoesSilent = false
        var isSilent = false
        var gate: Gate?

        private static let lost = APIError.networkError(underlying: URLError(.networkConnectionLost))

        func answer(_ request: UnifiedLabelAnswerRequest14562) throws -> UnifiedLabelAnswerResponse14562 {
            if isSilent { throw Self.lost }
            if losesNextRequest {
                losesNextRequest = false
                throw Self.lost
            }
            let row = Row(answer: request.answer, note: request.note)
            if let saved = rows[request.itemKey], saved != row, request.revise != true {
                throw APIError.httpError(statusCode: 409, body: "{\"detail\":\"Card already graded.\"}")
            }
            if rows[request.itemKey] == nil, request.revise == true {
                throw APIError.httpError(statusCode: 409, body: "{\"detail\":\"No previous grade to revise.\"}")
            }
            rows[request.itemKey] = row
            if savesNextButLosesTheReplyAndGoesSilent {
                savesNextButLosesTheReplyAndGoesSilent = false
                isSilent = true
                throw Self.lost
            }
            return UnifiedLabelAnswerResponse14562(
                status: "ok", batchId: request.batchId, surface: "label_triage", itemKey: request.itemKey,
                position: request.position, answer: request.answer, grader: "helper", expert: false,
                checkFeedback: nil, checkScore: nil, dailyStreak: nil)
        }
    }

    override func setUp() {
        super.setUp()
        DailyLabelingStore14562.shared.reset()
    }

    override func tearDown() {
        DailyLabelingStore14562.shared.reset()
        super.tearDown()
    }

    private func signedIn() -> AuthManager {
        let auth = AuthManager(restoreOnInit: false)
        auth.setAuthenticatedUserForTest14562(
            AuthUser(id: 14346, email: nil, displayName: "Sample Reader", photoUrl: nil, onboardingCompleted: true, createdAt: nil),
            accessLevel: "labeler")
        return auth
    }

    private func item(_ position: Int) throws -> UnifiedLabelItem14562 {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(UnifiedLabelItem14562.self, from: Data("""
        {"item_key": "card-\(position)", "position": \(position), "kind": "keep_fix_drop",
         "prompt": "Keep, fix, or drop this card?",
         "card": {"title": "Made-up market \(position)", "category": "Weather", "layout": "rows",
                  "preview_rows": [{"label": "Yes", "percent": 64}, {"label": "No", "percent": 36}]}}
        """.utf8))
    }

    private func detail(saved: Set<String>) throws -> UnifiedBatchDetailResponse14562 {
        let all = try (1...3).map { try item($0) }
        return UnifiedBatchDetailResponse14562(
            batchId: "label-triage-example", surface: "label_triage", questionKind: "keep_fix_drop",
            title: "Example cards", shortLabel: "Example", intro: "Check each card.", instructions: [],
            choices: [Self.keep, Self.fix, Self.drop], examples: [], totalItems: 3, alreadyCompleted: saved.count,
            checkScore: nil, dailyStreak: nil, flaggedResolvedCount: nil, flaggedResolvedMessage: nil,
            items: all.filter { !saved.contains($0.itemKey) })
    }

    private func makeModel(_ server: Keeper) async throws -> DailyLabelingViewModel14562 {
        let summary = UnifiedBatchSummaryOption14562(
            batchId: "label-triage-example", surface: "label_triage", questionKind: "keep_fix_drop",
            title: "Example cards", shortLabel: "Example", intro: "Check each card.",
            exampleCount: 0, totalItems: 3, completedCount: 0)
        let vm = DailyLabelingViewModel14562(
            fetchBatchesHandler: {
                UnifiedBatchListResponse14562(
                    grader: "helper", allowedCategories: nil, dailyStreak: nil, flaggedResolvedCount: nil,
                    flaggedResolvedMessage: nil, dailyStatusMessage: nil, batches: [summary])
            },
            fetchBatchDetailHandler: { _ in try self.detail(saved: Set(server.rows.keys)) },
            submitAnswerHandler: { request in
                if request.revise != true, let gate = server.gate { await gate.wait() }
                return try server.answer(request)
            },
            pacificDayProvider: { "2020-07-26" })
        await vm.load()
        return vm
    }

    private func waitUntilHeld(_ gate: Gate) async {
        for _ in 0..<1_000 where !gate.isHolding { await Task.yield() }
    }

    private func show(
        _ model: DailyLabelingViewModel14562, _ scheme: ColorScheme, height: CGFloat = 1000, size: DynamicTypeSize = .large
    ) async -> SweepShot1223 {
        let page = NavigationStack { DailyLabelingView14562(viewModelForTest: model, showIntroForTest: false) }
            .environmentObject(signedIn())
        let shot = SweepShot1223(page, height: height, scheme: scheme, loops: 6, size: size)
        await shot.wait(1.2)
        return shot
    }

    private func save(_ shot: SweepShot1223, _ name: String, _ scheme: ColorScheme) throws {
        try shot.save("\(name)-\(scheme == .dark ? "dark" : "light")")
        if scheme == .light { try SweepShot1223.saveText(shot.spokenStops(), "\(name)-spoken") }
    }

    /// Card 1 was kept, then changed to Drop, and that change never got there. The grader has gone on: card 2
    /// is kept too, and card 3 is on screen when the app learns that the change was lost.
    private func cardThreeAfterALostChange() async throws -> DailyLabelingViewModel14562 {
        let server = Keeper()
        let vm = try await makeModel(server)
        await vm.submit(choice: Self.keep)
        vm.goBack()
        let gate = Gate()
        server.gate = gate
        server.losesNextRequest = true
        await vm.submit(choice: Self.drop)
        await waitUntilHeld(gate)
        vm.leaveRevision()
        server.gate = nil
        await vm.submit(choice: Self.keep)
        gate.open()
        await vm.savedCheck?.value
        return vm
    }

    func testTheLineOnTheNextCardAndTheCardItOpens() async throws {
        for scheme in [ColorScheme.light, .dark] {
            DailyLabelingStore14562.shared.reset()
            let vm = try await cardThreeAfterALostChange()
            let shot = await show(vm, scheme)
            try save(shot, "inbox-5-not-saved-line-on-card-3", scheme)
            if let button = DailyGameAXTreeCall227.element(
                identifiedBy: "daily-labeling-open-unsaved-1-16314", in: shot.host) {
                _ = button.accessibilityActivate()
            }
            await shot.wait(1)
            try save(shot, "inbox-6-card-1-after-open-that-card", scheme)
            shot.close()
        }
    }

    func testTheLineAtTheLargestTextSize() async throws {
        let vm = try await cardThreeAfterALostChange()
        let shot = await show(vm, .light, height: 3000, size: .accessibility5)
        try save(shot, "inbox-9-not-saved-line-largest-text", .light)
        shot.close()
    }

    /// A Fix is saved with a reason, a change to Keep never got there, and the card is opened again while the
    /// app still asks which answer the server has.
    func testTheFixBoxBeforeAndAfterTheAnswerIsConfirmed() async throws {
        for scheme in [ColorScheme.light, .dark] {
            DailyLabelingStore14562.shared.reset()
            let server = Keeper()
            let vm = try await makeModel(server)
            vm.fixNoteText = "Say which team"
            await vm.saveFix(Self.fix, reason: DailyLabelFixReasons14562.options[0])
            vm.goBack()
            server.losesNextRequest = true
            await vm.submit(choice: Self.keep)
            await vm.savedCheck?.value
            vm.leaveRevision()
            let gate = Gate()
            server.gate = gate
            vm.goBack()
            await waitUntilHeld(gate)
            await vm.triggerChoice(Self.fix)
            let shot = await show(vm, scheme)
            try save(shot, "inbox-7-fix-box-while-the-app-asks", scheme)
            gate.open()
            await vm.savedCheck?.value
            await shot.wait(1)
            try save(shot, "inbox-8-fix-box-after-the-answer", scheme)
            shot.close()
        }
    }

    func testACardWhoseSavedAnswerCannotBeRead() async throws {
        let server = Keeper()
        let vm = try await makeModel(server)
        await vm.submit(choice: Self.keep)
        vm.goBack()
        server.savesNextButLosesTheReplyAndGoesSilent = true
        await vm.submit(choice: Self.drop)
        await vm.savedCheck?.value
        let shot = await show(vm, .light)
        try save(shot, "inbox-4-nothing-current-after-a-lost-reply", .light)
        shot.close()
    }
}
