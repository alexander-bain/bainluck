import XCTest
@testable import Bain_Luck

/// #16314: the grading inbox has a Back that reopens the last answered card, shows the saved
/// choice, and changes it in place. The count, the badge and the first answer do not move.
@MainActor
final class GradingInboxBack16314Tests: XCTestCase {

    private static let keep = LabelChoiceSpec14562(value: "keep", label: "Keep", hint: "")
    private static let fix = LabelChoiceSpec14562(value: "fix", label: "Fix", hint: "")
    private static let drop = LabelChoiceSpec14562(value: "drop", label: "Drop", hint: "")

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

    private func detail(cards: Int, batchId: String) throws -> UnifiedBatchDetailResponse14562 {
        let items = try (1...cards).map { try item($0) }
        return UnifiedBatchDetailResponse14562(
            batchId: batchId,
            surface: "label_triage",
            questionKind: "keep_fix_drop",
            title: "Example cards",
            shortLabel: "Example",
            intro: "Check each card.",
            instructions: [],
            choices: [Self.keep, Self.fix, Self.drop],
            examples: [],
            totalItems: cards,
            alreadyCompleted: 0,
            checkScore: nil,
            dailyStreak: nil,
            flaggedResolvedCount: nil,
            flaggedResolvedMessage: nil,
            items: items
        )
    }

    private func saved(_ request: UnifiedLabelAnswerRequest14562, isCheck: Bool = false) -> UnifiedLabelAnswerResponse14562 {
        UnifiedLabelAnswerResponse14562(
            status: "ok",
            batchId: request.batchId,
            surface: "label_triage",
            itemKey: request.itemKey,
            position: request.position,
            answer: request.answer,
            grader: "helper",
            expert: false,
            checkFeedback: AnswerCheckFeedback14562(
                isCheck: isCheck, checkKind: nil, caught: nil, expectedAnswer: nil, line: nil
            ),
            checkScore: nil,
            dailyStreak: nil
        )
    }

    private func makeModel(
        cards: Int = 3,
        batchId: String = "label-triage-example",
        answer: @escaping (UnifiedLabelAnswerRequest14562) async throws -> UnifiedLabelAnswerResponse14562
    ) async throws -> DailyLabelingViewModel14562 {
        let loaded = try detail(cards: cards, batchId: batchId)
        let summary = UnifiedBatchSummaryOption14562(
            batchId: loaded.batchId, surface: loaded.surface, questionKind: loaded.questionKind,
            title: loaded.title, shortLabel: loaded.shortLabel, intro: loaded.intro,
            exampleCount: 0, totalItems: cards, completedCount: 0
        )
        let vm = DailyLabelingViewModel14562(
            fetchBatchesHandler: {
                UnifiedBatchListResponse14562(
                    grader: "helper", allowedCategories: nil, dailyStreak: nil, flaggedResolvedCount: nil,
                    flaggedResolvedMessage: nil, dailyStatusMessage: nil, batches: [summary]
                )
            },
            fetchBatchDetailHandler: { _ in loaded },
            submitAnswerHandler: answer
        )
        await vm.load()
        return vm
    }

    func testBackReopensTheLastCardAndAChangeIsOneRevisionAtTheSamePlace() async throws {
        var sent: [UnifiedLabelAnswerRequest14562] = []
        let vm = try await makeModel { request in
            sent.append(request)
            return self.saved(request)
        }
        XCTAssertFalse(vm.canGoBack, "there is nothing behind the first card")

        vm.noteText = "Reads well"
        await vm.submit(choice: Self.keep)
        XCTAssertEqual(vm.currentItem?.itemKey, "card-2")
        XCTAssertEqual(vm.remainingCount, 2)
        vm.noteText = "Half a thought"
        let badge = vm.batches.first?.completedCount

        XCTAssertTrue(vm.canGoBack)
        vm.goBack()
        XCTAssertEqual(vm.currentItem?.itemKey, "card-1")
        XCTAssertEqual(vm.revising?.answer, "keep", "the saved choice is the one marked Current")
        XCTAssertEqual(vm.noteText, "Reads well")
        XCTAssertEqual(vm.remainingCount, 2, "going back moves no count")
        XCTAssertFalse(vm.canGoBack)

        vm.noteText = ""
        await vm.submit(choice: Self.drop)
        XCTAssertEqual(sent.map(\.answer), ["keep", "drop"])
        XCTAssertEqual(sent.map(\.position), [1, 1])
        XCTAssertEqual(sent.map(\.revise), [nil, true])
        XCTAssertNil(vm.revising)
        XCTAssertEqual(vm.currentItem?.itemKey, "card-2", "the reader is back on the open card")
        XCTAssertEqual(vm.noteText, "Half a thought", "with what was typed there")
        XCTAssertEqual(vm.remainingCount, 2)
        XCTAssertEqual(vm.batches.first?.completedCount, badge)
        XCTAssertEqual(vm.lastAnswered?.answer, "drop", "a second change of mind starts from the new answer")
    }

    func testNextLeavesTheSavedAnswerAloneAndTheLastCardOfASetCanBeReopened() async throws {
        var sent = 0
        let vm = try await makeModel(cards: 1) { request in
            sent += 1
            return self.saved(request)
        }
        await vm.submit(choice: Self.keep)
        XCTAssertNil(vm.currentItem, "the set is finished")
        XCTAssertTrue(vm.canGoBack)
        vm.goBack()
        XCTAssertEqual(vm.currentItem?.itemKey, "card-1")
        vm.leaveRevision()
        XCTAssertNil(vm.currentItem)
        XCTAssertEqual(sent, 1, "looking back sends nothing")
        XCTAssertEqual(vm.lastAnswered?.answer, "keep")
    }

    func testThereIsNoBackWhereTheServerKeepsTheFirstAnswer() async throws {
        let afterCheck = try await makeModel { request in self.saved(request, isCheck: true) }
        await afterCheck.submit(choice: Self.keep)
        XCTAssertEqual(afterCheck.currentItem?.itemKey, "card-2")
        XCTAssertFalse(afterCheck.canGoBack, "a check card keeps its first answer")

        let assigned = try await makeModel(batchId: "label-cu-example") { request in self.saved(request) }
        await assigned.submit(choice: Self.keep)
        XCTAssertEqual(assigned.currentItem?.itemKey, "card-2")
        XCTAssertFalse(assigned.canGoBack, "an assigned set keeps its first answers")
    }

    func testARefusedChangeKeepsTheEarlierChoiceUntilItCanBeSentAgain() async throws {
        var failure: Error? = nil
        let vm = try await makeModel { request in
            if let failure { throw failure }
            return self.saved(request)
        }
        await vm.submit(choice: Self.keep)

        vm.goBack()
        failure = URLError(.notConnectedToInternet)
        await vm.submit(choice: Self.drop)
        XCTAssertEqual(vm.revising?.answer, "keep")
        XCTAssertEqual(vm.currentItem?.itemKey, "card-1", "the card stays open to try again")
        XCTAssertNotNil(vm.errorMessage)

        // The server holds no earlier answer to change: go on with the open card.
        failure = APIError.httpError(statusCode: 409, body: "No previous grade to revise.")
        await vm.submit(choice: Self.drop)
        XCTAssertNil(vm.revising)
        XCTAssertEqual(vm.currentItem?.itemKey, "card-2")
        XCTAssertFalse(vm.canGoBack)
        XCTAssertNotNil(vm.errorMessage)
    }

    func testAFirstAnswerIsSentExactlyAsBefore() throws {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        var request = UnifiedLabelAnswerRequest14562(
            batchId: "b", grader: nil, expert: false, position: 1, itemKey: "card-1", answer: "keep", note: nil
        )
        let first = try encoder.encode(request)
        XCTAssertFalse(String(decoding: first, as: UTF8.self).contains("revise"))
        request.revise = true
        let changed = try encoder.encode(request)
        XCTAssertTrue(String(decoding: changed, as: UTF8.self).contains(#""revise":true"#))
    }
}
