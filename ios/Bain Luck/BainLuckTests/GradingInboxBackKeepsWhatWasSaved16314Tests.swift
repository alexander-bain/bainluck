import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// #16314, the Checker's cases. A preset Fix reason stays with a reopened card until the reader
/// replaces or clears it, also when the saved answer takes time to confirm. After a lost reply
/// nothing is called Current until the server says which answer it kept. And a lost change names its
/// own card and opens that one.
@MainActor
final class GradingInboxBackKeepsWhatWasSaved16314Tests: XCTestCase {

    private static let keep = LabelChoiceSpec14562(value: "keep", label: "Keep", hint: "")
    private static let fix = LabelChoiceSpec14562(value: "fix", label: "Fix", hint: "")
    private static let drop = LabelChoiceSpec14562(value: "drop", label: "Drop", hint: "")
    private static let firstSet = "label-triage-example"
    private static let otherSet = "label-triage-other"

    /// Lets a test act while the app is still waiting for the server.
    @MainActor
    private final class Latch {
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
            /// No request leaves the phone, and the phone knows it.
            case offline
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
            case .offline:
                throw APIError.networkError(underlying: URLError(.notConnectedToInternet))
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

    private func otherDetail() throws -> UnifiedBatchDetailResponse14562 {
        let only = try item(9)
        return UnifiedBatchDetailResponse14562(
            batchId: Self.otherSet, surface: "label_triage", questionKind: "keep_fix_drop",
            title: "Other cards", shortLabel: "Other", intro: "Check each card.", instructions: [],
            choices: [Self.keep, Self.fix, Self.drop], examples: [], totalItems: 1,
            alreadyCompleted: 0, checkScore: nil, dailyStreak: nil, flaggedResolvedCount: nil,
            flaggedResolvedMessage: nil, items: [only]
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
            fetchBatchDetailHandler: { id in
                if id == Self.otherSet { return try self.otherDetail() }
                return try self.detail(saved: Set(server.rows.keys))
            },
            submitAnswerHandler: { request in
                if request.revise != true, let latch = server.latch { await latch.wait() }
                return try server.answer(request)
            },
            pacificDayProvider: { "2020-07-26" }
        )
        await vm.load()
        return vm
    }

    /// Waits until the app's question to the server is held.
    private func waitUntilHeld(_ latch: Latch) async {
        for _ in 0..<1_000 where !latch.isHolding { await Task.yield() }
        XCTAssertTrue(latch.isHolding, "the app is asking which answer is saved")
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

    // MARK: - While the saved answer takes time to confirm

    private struct SavedFix {
        let preset: FixReasonOption14562
        let fixText: String
        let optional: String

        /// Three reasons, each with and without the typed words and the optional note.
        static var all: [SavedFix] {
            var cases: [SavedFix] = []
            for preset in DailyLabelFixReasons14562.options {
                for fixText in ["", "Say which team"] {
                    for optional in ["", "Seen twice"] {
                        cases.append(SavedFix(preset: preset, fixText: fixText, optional: optional))
                    }
                }
            }
            return cases
        }

        func note(saying words: String) -> String {
            [preset.tag, words, optional].filter { !$0.isEmpty }.joined(separator: " ")
        }
    }

    /// The Checker's steps: a Fix is saved, a change to another choice never gets there, the app hears
    /// that the Fix is still saved, and the reader goes on. Then Back again, with the question held.
    private func reopen(
        _ saved: SavedFix, after change: LabelChoiceSpec14562, on server: FakeServer, in vm: DailyLabelingViewModel14562
    ) async -> Latch {
        vm.fixNoteText = saved.fixText
        vm.noteText = saved.optional
        await vm.saveFix(Self.fix, reason: saved.preset)
        vm.goBack()
        server.network = .losesOneRequest
        await vm.submit(choice: change)
        await vm.savedCheck?.value
        XCTAssertEqual(vm.revising?.answer, "fix", "the server still holds the Fix")
        vm.leaveRevision()
        let latch = Latch()
        server.latch = latch
        vm.goBack()
        XCTAssertNil(vm.revising?.answer, "not Current on an old word")
        await waitUntilHeld(latch)
        return latch
    }

    func testOpeningFixBeforeTheSavedAnswerIsConfirmedKeepsItsReasonAndWords() async throws {
        for saved in SavedFix.all {
            for change in [Self.keep, Self.drop] {
                for clarifies in [false, true] {
                    let name = "\(saved) / \(change.value) / \(clarifies)"
                    let server = FakeServer()
                    let vm = try await makeModel(server)
                    let latch = await reopen(saved, after: change, on: server, in: vm)
                    let first = try XCTUnwrap(server.rows["card-1"], name)
                    await vm.triggerChoice(Self.fix)
                    latch.open()
                    await vm.savedCheck?.value

                    XCTAssertEqual(vm.revising?.answer, "fix", name)
                    XCTAssertNotNil(vm.pendingFixChoice, "the panel stays open: \(name)")
                    XCTAssertEqual(vm.fixReasonTag, saved.preset.tag, name)
                    XCTAssertEqual(vm.fixNoteText, saved.fixText, name)
                    XCTAssertEqual(vm.noteText, saved.optional, name)
                    if clarifies { vm.fixNoteText = "The city is missing" }
                    await vm.saveFix(Self.fix)
                    let words = clarifies ? "The city is missing" : saved.fixText
                    XCTAssertEqual(server.rows["card-1"]?.note, saved.note(saying: words), name)
                    if !clarifies { XCTAssertEqual(server.rows["card-1"], first, name) }
                    XCTAssertEqual(server.rows.count, 1, "still one saved answer: \(name)")
                    XCTAssertEqual(vm.currentItem?.itemKey, "card-2", name)
                }
            }
        }
    }

    /// The panel is used at once, before the server has said anything.
    func testWhatTheReaderDoesBeforeTheConfirmationStaysAndNothingElseIsLost() async throws {
        enum Act: CaseIterable {
            case savesAtOnce, typesADetail, erasesTheWords, clearsTheReason, changesTheOptionalNote
        }
        let saved = SavedFix(preset: DailyLabelFixReasons14562.options[1], fixText: "Old words", optional: "Seen twice")
        for act in Act.allCases {
            let server = FakeServer()
            let vm = try await makeModel(server)
            let latch = await reopen(saved, after: Self.keep, on: server, in: vm)
            await vm.triggerChoice(Self.fix)
            let expected: String
            switch act {
            case .savesAtOnce:
                await vm.saveFix(Self.fix)
                XCTAssertNil(vm.revising, "it is saved")
                expected = saved.note(saying: "Old words")
            case .typesADetail:
                vm.fixNoteText = "New words"
                expected = saved.note(saying: "New words")
            case .erasesTheWords:
                vm.fixNoteText = ""
                expected = saved.note(saying: "")
            case .clearsTheReason:
                vm.clearFixReason()
                expected = "Old words Seen twice"
            case .changesTheOptionalNote:
                vm.noteText = "Seen once"
                expected = "\(saved.preset.tag) Old words Seen once"
            }
            latch.open()
            await vm.savedCheck?.value
            if act != .savesAtOnce { await vm.saveFix(Self.fix) }
            XCTAssertEqual(server.rows["card-1"]?.note, expected, "\(act)")
            XCTAssertEqual(vm.currentItem?.itemKey, "card-2", "\(act)")
        }
    }

    /// A lost change to Fix, over a saved Keep. Keep has no reason to show, so the lost one stays.
    func testALostFixCanBeSentAgainWithItsReasonAndWords() async throws {
        let server = FakeServer()
        let vm = try await makeModel(server)
        await vm.submit(choice: Self.keep)
        vm.goBack()
        vm.fixNoteText = "New words"
        server.network = .losesOneRequest
        let preset = DailyLabelFixReasons14562.options[2]
        await vm.saveFix(Self.fix, reason: preset)
        vm.leaveRevision()
        await vm.savedCheck?.value

        vm.goBack()
        await vm.savedCheck?.value
        XCTAssertEqual(vm.revising?.answer, "keep")
        XCTAssertEqual(vm.fixNoteText, "New words")
        XCTAssertEqual(vm.fixReasonTag, preset.tag)
        await vm.saveFix(Self.fix)
        XCTAssertEqual(server.rows["card-1"]?.note, "\(preset.tag) New words")
    }

    /// The change was saved, but the reader has started on something else on that card meanwhile.
    func testALateConfirmationDoesNotTakeTheCardAwayFromTheReader() async throws {
        let server = FakeServer()
        let vm = try await makeModel(server)
        await vm.submit(choice: Self.keep)
        vm.goBack()
        let latch = Latch()
        server.latch = latch
        server.network = .losesOneReply
        await vm.submit(choice: Self.drop)
        await vm.triggerChoice(Self.fix)
        vm.fixNoteText = "Half a thought"
        latch.open()
        await vm.savedCheck?.value

        XCTAssertEqual(vm.currentItem?.itemKey, "card-1", "the next tap must not land on the next card")
        XCTAssertEqual(vm.revising?.answer, "drop")
        XCTAssertNotNil(vm.pendingFixChoice)
        XCTAssertEqual(vm.fixNoteText, "Half a thought")
        await vm.saveFix(Self.fix)
        XCTAssertEqual(server.rows["card-1"], FakeServer.Row(answer: "fix", note: "Half a thought"))
        XCTAssertEqual(server.rows.count, 1)
    }

    // MARK: - A lost change opens its own card

    /// Card 1 is answered and changed. The change never gets there, its question is held, and Next is tapped.
    private func loseAChangeToCardOne(
        _ first: LabelChoiceSpec14562, to change: LabelChoiceSpec14562,
        on server: FakeServer, in vm: DailyLabelingViewModel14562
    ) async -> Latch {
        await vm.submit(choice: first)
        vm.goBack()
        let latch = Latch()
        server.latch = latch
        server.network = .losesOneRequest
        await vm.submit(choice: change)
        await waitUntilHeld(latch)
        vm.leaveRevision()
        server.latch = nil
        return latch
    }

    func testALostChangeNamesItsOwnCardAndOpensItAfterTheNextCardIsFinished() async throws {
        for (first, change) in [(Self.keep, Self.drop), (Self.drop, Self.keep)] {
            for second in [Self.keep, Self.drop] {
                for isUnknown in [false, true] {
                    let name = "\(first.value) to \(change.value) / \(second.value) / unknown \(isUnknown)"
                    let server = FakeServer()
                    let vm = try await makeModel(server)
                    let latch = await loseAChangeToCardOne(first, to: change, on: server, in: vm)
                    XCTAssertEqual(vm.unsavedNotices, [], "nobody knows yet: \(name)")
                    await vm.submit(choice: second)
                    XCTAssertEqual(vm.currentItem?.itemKey, "card-3", name)
                    if isUnknown { server.network = .silent }
                    latch.open()
                    await vm.savedCheck?.value
                    server.network = .fine

                    XCTAssertEqual(vm.unsavedNotices.count, 1, name)
                    let notice = try XCTUnwrap(vm.unsavedNotices.first, name)
                    XCTAssertEqual(
                        notice.message,
                        isUnknown
                            ? "We can’t tell if your change to “Made-up market 1” was saved."
                            : "Your change to “Made-up market 1” was not saved.",
                        name
                    )
                    XCTAssertNil(vm.errorMessage, "no words send the reader Back: \(name)")
                    vm.goBack()
                    XCTAssertEqual(vm.currentItem?.itemKey, "card-2", "Back is for the card just finished: \(name)")
                    XCTAssertEqual(vm.revising?.answer, second.value, name)
                    vm.leaveRevision()

                    await vm.openUnsaved(notice)
                    XCTAssertEqual(vm.currentItem?.itemKey, "card-1", name)
                    XCTAssertEqual(vm.unsavedNotices, [], "the card itself says how it stands: \(name)")
                    await vm.savedCheck?.value
                    XCTAssertEqual(vm.revising?.answer, first.value, name)
                    await vm.submit(choice: change)
                    XCTAssertEqual(server.rows["card-1"]?.answer, change.value, name)
                    XCTAssertEqual(server.rows["card-2"]?.answer, second.value, "the next card is not touched: \(name)")
                    XCTAssertEqual(vm.currentItem?.itemKey, "card-3", name)
                    XCTAssertEqual(vm.unsavedNotices, [], name)
                    vm.goBack()
                    XCTAssertEqual(vm.currentItem?.itemKey, "card-2", "Back still leads to the last card: \(name)")
                }
            }
        }
    }

    /// Going back to the next card, or on to another set, does not drop the question about card 1.
    func testALostChangeIsToldWhereverTheReaderHasGone() async throws {
        for leavesTheSet in [false, true] {
            let server = FakeServer()
            let vm = try await makeModel(server)
            let latch = await loseAChangeToCardOne(Self.keep, to: Self.drop, on: server, in: vm)
            await vm.submit(choice: Self.keep)
            if leavesTheSet { try await vm.selectBatch(Self.otherSet) } else { vm.goBack() }
            XCTAssertFalse(vm.isCheckingSaved, "the question is not about the card on screen")
            latch.open()
            await vm.savedCheck?.value
            XCTAssertEqual(vm.currentItem?.itemKey, leavesTheSet ? "card-9" : "card-2")

            let notice = try XCTUnwrap(vm.unsavedNotices.first, "other set \(leavesTheSet)")
            await vm.openUnsaved(notice)
            XCTAssertEqual(vm.detail?.batchId, Self.firstSet)
            XCTAssertEqual(vm.currentItem?.itemKey, "card-1")
            await vm.submit(choice: Self.drop)
            XCTAssertEqual(server.rows["card-1"]?.answer, "drop")
            XCTAssertEqual(server.rows["card-2"]?.answer, "keep")
            XCTAssertNil(server.rows["card-9"])
            XCTAssertEqual(vm.unsavedNotices, [])
        }
    }

    /// "Try again" belongs to the card it was said on.
    func testNextTakesTheRetryWordsOffTheNextCardAndTheReaderCanLeaveTheChange() async throws {
        for network in [FakeServer.Network.losesOneRequest, .offline] {
            let server = FakeServer()
            let vm = try await makeModel(server)
            await vm.submit(choice: Self.keep)
            vm.goBack()
            server.network = network
            await vm.submit(choice: Self.drop)
            await vm.savedCheck?.value
            XCTAssertNotNil(vm.errorMessage)
            XCTAssertEqual(vm.unsavedNotices, [], "said once, on the card itself")

            vm.leaveRevision()
            XCTAssertNil(vm.errorMessage)
            let notice = try XCTUnwrap(vm.unsavedNotices.first)
            XCTAssertEqual(notice.message, "Your change to “Made-up market 1” was not saved.")
            vm.leaveUnsaved(notice)
            XCTAssertEqual(vm.unsavedNotices, [])
            XCTAssertEqual(server.rows["card-1"]?.answer, "keep")
        }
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
            (.losesOneRequest, "Your change to “Made-up market 1” was not saved."),
            (.silent, "We can’t tell if your change to “Made-up market 1” was saved."),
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
            XCTAssertEqual(vm.unsavedNotices.map(\.message), message.map { [$0] } ?? [])
            XCTAssertNil(vm.errorMessage)
            vm.goBack()
            XCTAssertEqual(vm.currentItem?.itemKey, "card-1", "until the next card is finished, Back leads there too")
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

    func testTheOpenFixPanelShowsTheReasonBeforeAndAfterTheConfirmation() async throws {
        let server = FakeServer()
        let vm = try await makeModel(server)
        let saved = SavedFix(preset: DailyLabelFixReasons14562.options[0], fixText: "Say which team", optional: "")
        let latch = await reopen(saved, after: Self.keep, on: server, in: vm)
        await vm.triggerChoice(Self.fix)
        let shown = await show(vm)
        defer { shown.window.isHidden = true }
        XCTAssertTrue(DailyGameAXTreeCall227.text(in: shown.host).contains("Reason kept: Name unclear"))

        latch.open()
        await vm.savedCheck?.value
        await settle(shown.host)
        XCTAssertTrue(DailyGameAXTreeCall227.text(in: shown.host).contains("Reason kept: Name unclear"))
        XCTAssertTrue(try isSelected("daily-labeling-fix-reason-name-14562", in: shown.host))
        XCTAssertEqual(vm.fixNoteText, "Say which team")
    }

    func testTheNoticeStandsOnTheNextCardAndItsButtonOpensTheCardItNames() async throws {
        let server = FakeServer()
        let vm = try await makeModel(server)
        let latch = await loseAChangeToCardOne(Self.keep, to: Self.drop, on: server, in: vm)
        await vm.submit(choice: Self.keep)
        latch.open()
        await vm.savedCheck?.value
        let shown = await show(vm)
        defer { shown.window.isHidden = true }
        let words = DailyGameAXTreeCall227.text(in: shown.host)
        XCTAssertTrue(words.contains("Your change to “Made-up market 1” was not saved."), words)
        XCTAssertFalse(words.contains("Go Back"), words)

        let button = try XCTUnwrap(
            DailyGameAXTreeCall227.element(identifiedBy: "daily-labeling-open-unsaved-1-16314", in: shown.host), words
        )
        XCTAssertTrue(button.accessibilityActivate())
        await settle(shown.host)
        XCTAssertEqual(vm.currentItem?.itemKey, "card-1")
        XCTAssertNil(
            DailyGameAXTreeCall227.element(identifiedBy: "daily-labeling-open-unsaved-1-16314", in: shown.host),
            "the line leaves the screen once its card is open"
        )
        XCTAssertTrue(try isSelected("daily-labeling-choice-keep-14562", in: shown.host))
    }
}
