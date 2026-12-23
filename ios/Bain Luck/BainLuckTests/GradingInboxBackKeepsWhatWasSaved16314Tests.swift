import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// #16314, the Checker's two cases. A preset Fix reason stays with a reopened card until the reader
/// replaces or clears it. And after a lost reply nothing is called Current until the server says
/// which answer it kept.
@MainActor
final class GradingInboxBackKeepsWhatWasSaved16314Tests: XCTestCase {

    private static let keep = LabelChoiceSpec14562(value: "keep", label: "Keep", hint: "")
    private static let fix = LabelChoiceSpec14562(value: "fix", label: "Fix", hint: "")
    private static let drop = LabelChoiceSpec14562(value: "drop", label: "Drop", hint: "")

    /// Lets a test act while the app is still waiting for the server.
    @MainActor
    private final class Latch {
        private var waiting: [CheckedContinuation<Void, Never>] = []
        private var isOpen = false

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

    /// The server's own rule (`private_card_drafts.submit`, `post_unified_label_answer`): one saved
    /// answer a card. The same answer again is fine, a different one needs `revise`.
    private final class FakeServer {
        struct Row: Equatable {
            let answer: String
            let note: String?
        }

        enum Network {
            case fine
            /// The next request is saved, and its reply never arrives.
            case losesOneReply
            /// The next request never gets there, and nobody can tell from the phone.
            case losesOneRequest
            /// Saves the next request, then answers nothing at all.
            case goesSilentAfterSaving
            case silent
        }

        var rows: [String: Row] = [:]
        var network = Network.fine
        /// Holds back every request that only asks, until the test opens it.
        var latch: Latch?
        private(set) var requests: [UnifiedLabelAnswerRequest14562] = []

        var changes: Int { requests.filter { $0.revise == true }.count }

        private static let lost = APIError.networkError(underlying: URLError(.networkConnectionLost))

        func answer(_ request: UnifiedLabelAnswerRequest14562) throws -> UnifiedLabelAnswerResponse14562 {
            requests.append(request)
            let mode = network
            switch mode {
            case .silent:
                throw Self.lost
            case .losesOneRequest:
                network = .fine
                throw Self.lost
            case .losesOneReply:
                network = .fine
            case .goesSilentAfterSaving:
                network = .silent
            case .fine:
                break
            }
            let row = Row(answer: request.answer, note: request.note)
            if let saved = rows[request.itemKey] {
                if saved != row {
                    guard request.revise == true else {
                        throw APIError.httpError(statusCode: 409, body: #"{"detail":"Card already graded."}"#)
                    }
                    rows[request.itemKey] = row
                }
            } else {
                guard request.revise != true else {
                    throw APIError.httpError(statusCode: 409, body: #"{"detail":"No previous grade to revise."}"#)
                }
                rows[request.itemKey] = row
            }
            if mode == .losesOneReply || mode == .goesSilentAfterSaving { throw Self.lost }
            return UnifiedLabelAnswerResponse14562(
                status: "ok", batchId: request.batchId, surface: "label_triage", itemKey: request.itemKey,
                position: request.position, answer: request.answer, grader: "helper", expert: false,
                checkFeedback: nil, checkScore: nil, dailyStreak: nil
            )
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

    private func item(_ position: Int) throws -> UnifiedLabelItem14562 {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(UnifiedLabelItem14562.self, from: Data("""
        {
          "item_key": "card-\(position)", "position": \(position), "kind": "keep_fix_drop",
          "prompt": "Keep, fix, or drop this card?",
          "card": {"title": "Made-up market \(position)", "category": "Weather", "layout": "rows"}
        }
        """.utf8))
    }

    /// As the server's reader does it: answered cards are counted and left out, without their answers.
    private func detail(saved: Set<String>) throws -> UnifiedBatchDetailResponse14562 {
        let all = try (1...3).map { try item($0) }
        return UnifiedBatchDetailResponse14562(
            batchId: "label-triage-example", surface: "label_triage", questionKind: "keep_fix_drop",
            title: "Example cards", shortLabel: "Example", intro: "Check each card.", instructions: [],
            choices: [Self.keep, Self.fix, Self.drop], examples: [], totalItems: 3,
            alreadyCompleted: saved.count, checkScore: nil, dailyStreak: nil, flaggedResolvedCount: nil,
            flaggedResolvedMessage: nil, items: all.filter { !saved.contains($0.itemKey) }
        )
    }

    private func makeModel(_ server: FakeServer) async throws -> DailyLabelingViewModel14562 {
        let summary = UnifiedBatchSummaryOption14562(
            batchId: "label-triage-example", surface: "label_triage", questionKind: "keep_fix_drop",
            title: "Example cards", shortLabel: "Example", intro: "Check each card.",
            exampleCount: 0, totalItems: 3, completedCount: 0
        )
        let vm = DailyLabelingViewModel14562(
            fetchBatchesHandler: {
                UnifiedBatchListResponse14562(
                    grader: "helper", allowedCategories: nil, dailyStreak: nil, flaggedResolvedCount: nil,
                    flaggedResolvedMessage: nil, dailyStatusMessage: nil, batches: [summary]
                )
            },
            fetchBatchDetailHandler: { _ in try self.detail(saved: Set(server.rows.keys)) },
            submitAnswerHandler: { request in
                if request.revise != true, let latch = server.latch { await latch.wait() }
                return try server.answer(request)
            },
            pacificDayProvider: { "2020-07-26" }
        )
        await vm.load()
        return vm
    }

    // MARK: - A preset reason stays until it is replaced or cleared

    func testEveryPresetSurvivesAPlainResaveAndAClarification() async throws {
        for preset in DailyLabelFixReasons14562.options {
            for fixText in ["", "Say which team"] {
                for optional in ["", "Seen twice"] {
                    let name = "\(preset.label) / \(fixText) / \(optional)"
                    let server = FakeServer()
                    let vm = try await makeModel(server)
                    vm.fixNoteText = fixText
                    vm.noteText = optional
                    await vm.saveFix(Self.fix, reason: preset)
                    let first = try XCTUnwrap(server.rows["card-1"], name)
                    XCTAssertTrue(first.note?.hasPrefix(preset.tag) == true, name)
                    XCTAssertNil(vm.fixReasonTag, "the next card starts with no reason: \(name)")

                    vm.goBack()
                    XCTAssertEqual(vm.fixReasonTag, preset.tag, name)
                    XCTAssertEqual(vm.fixNoteText, fixText, name)
                    XCTAssertEqual(vm.noteText, optional, name)
                    await vm.saveFix(Self.fix)
                    XCTAssertEqual(server.rows["card-1"], first, "a plain resave changes nothing: \(name)")

                    vm.goBack()
                    vm.fixNoteText = "The city is missing"
                    await vm.saveFix(Self.fix)
                    let clarified = try XCTUnwrap(server.rows["card-1"]?.note, name)
                    XCTAssertTrue(clarified.hasPrefix(preset.tag + " The city is missing"), "\(name): \(clarified)")
                    XCTAssertEqual(clarified.contains("Seen twice"), !optional.isEmpty, name)

                    XCTAssertEqual(server.rows.count, 1, "still one saved answer: \(name)")
                    XCTAssertEqual(vm.remainingCount, 2, name)
                }
            }
        }
    }

    func testAReasonGoesOnlyWhenAnotherIsPickedOrItIsCleared() async throws {
        let server = FakeServer()
        let vm = try await makeModel(server)
        let options = DailyLabelFixReasons14562.options
        await vm.saveFix(Self.fix, reason: options[0])

        vm.goBack()
        await vm.saveFix(Self.fix, reason: options[2])
        XCTAssertEqual(server.rows["card-1"]?.note, options[2].tag, "another reason takes its place")

        vm.goBack()
        vm.clearFixReason()
        vm.fixNoteText = "In my own words"
        await vm.saveFix(Self.fix)
        XCTAssertEqual(server.rows["card-1"]?.note, "In my own words")
        vm.goBack()
        XCTAssertNil(vm.fixReasonTag, "a cleared reason does not come back")

        await vm.saveFix(Self.fix, reason: options[1])
        vm.goBack()
        await vm.submit(choice: Self.keep)
        XCTAssertEqual(server.rows["card-1"], FakeServer.Row(answer: "keep", note: nil), "Keep carries no Fix reason")
        vm.goBack()
        XCTAssertNil(vm.fixReasonTag)
    }

    func testTheOpenCardDoesNotPickUpTheReopenedCardsReason() async throws {
        let server = FakeServer()
        let vm = try await makeModel(server)
        await vm.saveFix(Self.fix, reason: DailyLabelFixReasons14562.options[0])
        vm.goBack()
        vm.leaveRevision()
        XCTAssertNil(vm.fixReasonTag)
        vm.fixNoteText = "Too long"
        await vm.saveFix(Self.fix)
        XCTAssertEqual(server.rows["card-2"]?.note, "Too long")
    }

    // MARK: - Only the server says what is Current

    func testADeliveredReplyIsCurrentAndNothingIsAsked() async throws {
        let server = FakeServer()
        let vm = try await makeModel(server)
        await vm.submit(choice: Self.keep)
        vm.goBack()
        await vm.submit(choice: Self.drop)
        XCTAssertNil(vm.savedCheck)
        XCTAssertEqual(server.requests.count, 2)
        vm.goBack()
        XCTAssertEqual(vm.revising?.answer, "drop")
        XCTAssertEqual(server.rows["card-1"]?.answer, "drop")
    }

    /// The change was saved and only its reply was lost.
    func testALostReplyIsCheckedAndTheSavedChangeIsCurrentAfterNextAndAfterARefresh() async throws {
        for refresh in [false, true] {
            let server = FakeServer()
            let vm = try await makeModel(server)
            await vm.submit(choice: Self.keep)
            vm.goBack()
            let latch = Latch()
            server.latch = latch
            server.network = .losesOneReply
            await vm.submit(choice: Self.drop)
            XCTAssertNotNil(vm.revising)
            XCTAssertNil(vm.revising?.answer, "nothing is Current before the server has said so")
            XCTAssertTrue(vm.isCheckingSaved)
            latch.open()
            await vm.savedCheck?.value

            XCTAssertNil(vm.revising, "the change was saved, so the reader goes on")
            XCTAssertNil(vm.errorMessage)
            XCTAssertEqual(vm.currentItem?.itemKey, "card-2")
            XCTAssertEqual(vm.remainingCount, 2)
            XCTAssertEqual(server.changes, 1, "asking never changes an answer")
            if refresh { try await vm.selectBatch("label-triage-example") }
            vm.goBack()
            XCTAssertEqual(vm.revising?.answer, "drop", "refresh \(refresh)")
            XCTAssertEqual(server.rows["card-1"]?.answer, "drop")
        }
    }

    /// The same loss from the phone's side, but the change never got there.
    func testAChangeThatNeverArrivedLeavesTheEarlierAnswerCurrentAndCanBeSentAgain() async throws {
        let server = FakeServer()
        let vm = try await makeModel(server)
        await vm.submit(choice: Self.keep)
        vm.goBack()
        let latch = Latch()
        server.latch = latch
        server.network = .losesOneRequest
        await vm.submit(choice: Self.drop)
        XCTAssertNil(vm.revising?.answer)
        latch.open()
        await vm.savedCheck?.value
        XCTAssertEqual(vm.revising?.answer, "keep", "the server said so")
        XCTAssertEqual(vm.currentItem?.itemKey, "card-1", "the card stays open to try again")
        XCTAssertNotNil(vm.errorMessage)
        await vm.submit(choice: Self.drop)
        XCTAssertNil(vm.revising)
        XCTAssertEqual(server.rows["card-1"]?.answer, "drop")
    }

    /// The server can be slow: it says it holds the earlier answer, and the change lands after that.
    func testAnEarlierAnswerIsAskedAboutAgainOnTheNextBack() async throws {
        let server = FakeServer()
        let vm = try await makeModel(server)
        await vm.submit(choice: Self.keep)
        vm.goBack()
        server.network = .losesOneRequest
        await vm.submit(choice: Self.drop)
        await vm.savedCheck?.value
        XCTAssertEqual(vm.revising?.answer, "keep")

        server.rows["card-1"] = FakeServer.Row(answer: "drop", note: nil)
        vm.leaveRevision()
        vm.goBack()
        XCTAssertNil(vm.revising?.answer, "not Current on an old word")
        await vm.savedCheck?.value
        XCTAssertEqual(vm.revising?.answer, "drop")
    }

    /// The reader taps Next while the app is still asking.
    func testAnUnsavedChangeIsNotPassedOverInSilence() async throws {
        let cases: [(network: FakeServer.Network, message: String?)] = [
            (.losesOneRequest, DailyLabelingViewModel14562.changeNotSaved),
            (.silent, DailyLabelingViewModel14562.changeUnknown),
            (.losesOneReply, nil),
        ]
        for (network, message) in cases {
            let server = FakeServer()
            let vm = try await makeModel(server)
            await vm.submit(choice: Self.keep)
            vm.goBack()
            let latch = Latch()
            server.latch = latch
            server.network = network
            await vm.submit(choice: Self.drop)
            vm.leaveRevision()
            latch.open()
            await vm.savedCheck?.value
            XCTAssertEqual(vm.currentItem?.itemKey, "card-2")
            XCTAssertEqual(vm.errorMessage, message)
        }
    }

    func testWithNoAnswerFromTheServerNothingIsCurrentUntilItCanBeRead() async throws {
        for refresh in [false, true] {
            let server = FakeServer()
            let vm = try await makeModel(server)
            await vm.submit(choice: Self.keep)
            vm.goBack()
            server.network = .goesSilentAfterSaving
            await vm.submit(choice: Self.drop)
            await vm.savedCheck?.value
            XCTAssertNotNil(vm.revising)
            XCTAssertNil(vm.revising?.answer)
            XCTAssertTrue(vm.savedAnswerUnread, "the reader is told")

            vm.leaveRevision()
            if refresh { try await vm.selectBatch("label-triage-example") }
            vm.goBack()
            await vm.savedCheck?.value
            XCTAssertNil(vm.revising?.answer, "still unknown, refresh \(refresh)")
            XCTAssertTrue(vm.savedAnswerUnread)

            server.network = .fine
            vm.checkSavedAnswer()
            await vm.savedCheck?.value
            XCTAssertEqual(vm.revising?.answer, "drop", "refresh \(refresh)")
            XCTAssertFalse(vm.savedAnswerUnread)
            XCTAssertEqual(server.changes, 1)
        }
    }

    func testAnAnswerChangedSomewhereElseIsNotGuessedAt() async throws {
        let server = FakeServer()
        let vm = try await makeModel(server)
        await vm.submit(choice: Self.keep)
        vm.goBack()
        let latch = Latch()
        server.latch = latch
        server.network = .losesOneRequest
        await vm.submit(choice: Self.drop)
        server.rows["card-1"] = FakeServer.Row(answer: "fix", note: "From another phone")
        latch.open()
        await vm.savedCheck?.value
        XCTAssertNil(vm.revising?.answer)
        XCTAssertTrue(vm.savedAnswerUnread)
        XCTAssertEqual(server.rows["card-1"]?.note, "From another phone", "asking left it alone")
    }

    /// Both cases at once: the same choice, a new detail, and a lost reply.
    func testALostClarificationComesBackWithTheWordsAndReasonTheServerKept() async throws {
        let preset = DailyLabelFixReasons14562.options[1]
        for arrives in [true, false] {
            let server = FakeServer()
            let vm = try await makeModel(server)
            vm.fixNoteText = "Old words"
            await vm.saveFix(Self.fix, reason: preset)
            vm.goBack()
            vm.fixNoteText = "New words"
            server.network = arrives ? .losesOneReply : .losesOneRequest
            await vm.saveFix(Self.fix)
            vm.leaveRevision()
            await vm.savedCheck?.value

            vm.goBack()
            await vm.savedCheck?.value
            XCTAssertEqual(vm.revising?.answer, "fix")
            XCTAssertEqual(vm.fixNoteText, arrives ? "New words" : "Old words")
            XCTAssertEqual(vm.fixReasonTag, preset.tag)
            XCTAssertEqual(server.rows["card-1"]?.note, "\(preset.tag) \(arrives ? "New words" : "Old words")")
        }
    }

    func testOnlyARefusalOrARequestThatNeverLeftIsCertain() {
        let unsure: [Error] = [
            APIError.networkError(underlying: URLError(.networkConnectionLost)),
            APIError.networkError(underlying: URLError(.timedOut)),
            APIError.decodingError(underlying: URLError(.cannotParseResponse)),
            APIError.httpError(statusCode: 503, body: nil),
            APIError.httpError(statusCode: 408, body: nil),
            CancellationError(),
        ]
        for error in unsure { XCTAssertTrue(DailyLabelingViewModel14562.mayHaveSaved(error), "\(error)") }
        let certain: [Error] = [
            APIError.networkError(underlying: URLError(.notConnectedToInternet)),
            URLError(.cannotConnectToHost),
            APIError.httpError(statusCode: 429, body: nil),
            APIError.httpError(statusCode: 403, body: nil),
        ]
        for error in certain { XCTAssertFalse(DailyLabelingViewModel14562.mayHaveSaved(error), "\(error)") }
    }

    // MARK: - On screen

    private func show(_ vm: DailyLabelingViewModel14562) async -> (host: UIViewController, window: UIWindow) {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let auth = AuthManager(restoreOnInit: false)
        auth.setAuthenticatedUserForTest14562(
            AuthUser(
                id: 916, email: "helper@example.com", displayName: "Listed Helper", photoUrl: nil,
                onboardingCompleted: true, createdAt: nil
            ),
            accessLevel: "labeler"
        )
        let view = DailyLabelingView14562(viewModelForTest: vm, showIntroForTest: false).environmentObject(auth)
        let host = hostForMeasurement(view)
        let frame = CGRect(x: 0, y: 0, width: 390, height: 1400)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        window.frame = frame
        window.rootViewController = host
        window.makeKeyAndVisible()
        await settle(host)
        return (host, window)
    }

    private func settle(_ host: UIViewController) async {
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        try? await Task.sleep(nanoseconds: 200_000_000)
        host.view.layoutIfNeeded()
    }

    private func isSelected(_ identifier: String, in host: UIViewController) throws -> Bool {
        try XCTUnwrap(DailyGameAXTreeCall227.element(identifiedBy: identifier, in: host), identifier)
            .accessibilityTraits.contains(.selected)
    }

    func testTheScreenMarksTheSavedChoiceAndNothingAfterALostReply() async throws {
        let server = FakeServer()
        let vm = try await makeModel(server)
        await vm.submit(choice: Self.keep)
        vm.goBack()
        let shown = await show(vm)
        defer { shown.window.isHidden = true }
        XCTAssertTrue(try isSelected("daily-labeling-choice-keep-14562", in: shown.host))
        XCTAssertFalse(try isSelected("daily-labeling-choice-drop-14562", in: shown.host))
        XCTAssertTrue(DailyGameAXTreeCall227.text(in: shown.host).contains("Current"))

        server.network = .goesSilentAfterSaving
        await vm.submit(choice: Self.drop)
        await vm.savedCheck?.value
        await settle(shown.host)
        for choice in ["keep", "fix", "drop"] {
            XCTAssertFalse(try isSelected("daily-labeling-choice-\(choice)-14562", in: shown.host), choice)
        }
        let words = DailyGameAXTreeCall227.text(in: shown.host)
        XCTAssertTrue(words.contains(DailyLabelingViewModel14562.savedAnswerUnknown), words)
        XCTAssertFalse(words.contains("Saved answer:"), words)
        XCTAssertTrue(words.contains("Check again"), words)
    }

    func testTheFixPanelShowsTheKeptReasonAndCanTakeItOff() async throws {
        let server = FakeServer()
        let vm = try await makeModel(server)
        await vm.saveFix(Self.fix, reason: DailyLabelFixReasons14562.options[0])
        vm.goBack()
        await vm.triggerChoice(Self.fix)
        let shown = await show(vm)
        defer { shown.window.isHidden = true }
        XCTAssertTrue(try isSelected("daily-labeling-fix-reason-name-14562", in: shown.host))
        XCTAssertFalse(try isSelected("daily-labeling-fix-reason-fact-14562", in: shown.host))
        XCTAssertTrue(DailyGameAXTreeCall227.text(in: shown.host).contains("Reason kept: Name unclear"))

        let clear = try XCTUnwrap(
            DailyGameAXTreeCall227.element(identifiedBy: "daily-labeling-clear-reason-16314", in: shown.host)
        )
        XCTAssertTrue(clear.accessibilityActivate())
        await settle(shown.host)
        XCTAssertNil(vm.fixReasonTag)
        XCTAssertFalse(try isSelected("daily-labeling-fix-reason-name-14562", in: shown.host))
    }
}
