import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

@MainActor
final class LabelAssignedSetTests: XCTestCase {
    private final class OfflineSink: TelemetrySink {
        func setAnalyticsCollectionEnabled(_ enabled: Bool) {}
        func setCrashlyticsCollectionEnabled(_ enabled: Bool) {}
        func resetAnalyticsData() {}
    }

    func testSheetTrackingIsStaticOncePerPresentationAndNeverForLocalPractice() throws {
        let suite = "LabelAssignedSetTests.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        let consent = TelemetryConsent.shared
        let priorEmitter = AnalyticsService.eventEmitterForTests
        var events: [[String: String]] = []
        defer {
            consent.resetForTests(sink: FirebaseTelemetrySink(), defaults: .standard)
            AnalyticsService.eventEmitterForTests = priorEmitter
            defaults.removePersistentDomain(forName: suite)
        }
        AnalyticsService.eventEmitterForTests = { event, params in
            guard event == "screen_view" else { return }
            XCTAssertEqual(Set((params ?? [:]).keys), ["screen_name", "page_type"])
            events.append(params as? [String: String] ?? [:])
        }
        consent.resetForTests(sink: OfflineSink(), defaults: defaults)
        consent.initialize()
        var progress = false
        var searches = false
        LabelProgressPanel.trackAppearance(local: true, tracked: &progress)
        OwnerSearchInboxRow.trackAppearance(owner: false, tracked: &searches)
        XCTAssertTrue(HeldAnalyticsQueue417C.shared.snapshot().isEmpty)
        consent.set(.analytics)
        LabelProgressPanel.trackAppearance(local: true, tracked: &progress)
        OwnerSearchInboxRow.trackAppearance(owner: false, tracked: &searches)
        XCTAssertTrue(events.isEmpty)
        for _ in 0..<3 {
            LabelProgressPanel.trackAppearance(local: false, tracked: &progress)
            OwnerSearchInboxRow.trackAppearance(owner: true, tracked: &searches)
        }
        XCTAssertEqual(events, [
            ["screen_name": "labeling_progress", "page_type": "labeling"],
            ["screen_name": "labeling_searches", "page_type": "labeling"]
        ])
        progress = false
        LabelProgressPanel.trackAppearance(local: false, tracked: &progress)
        XCTAssertEqual(events.count, 3)
        consent.set(.none)
        searches = false
        OwnerSearchInboxRow.trackAppearance(owner: true, tracked: &searches)
        XCTAssertEqual(events.count, 3)
    }

    private func decode<T: Decodable>(_ object: Any) throws -> T {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(T.self, from: JSONSerialization.data(withJSONObject: object))
    }

    private var sample: [String: Any] {
        ["batch_id": "label-cu-example", "surface": "test", "question_kind": "keep_fix_drop",
         "title": "Collections", "short_label": "Collections", "intro": "Check each card",
         "total_items": 1, "used_for": "Choose groups to review."]
    }

    func testAssignmentKeepsPurposeAndRevealsOnlyScoredFactsOnCompletion() async throws {
        let score = CheckScoreSummary14562(checksCorrect: 1, checksTotal: 1, accuracyPct: 100)
        let change = ["title": "Example", "day": "2000-02-29", "action": "fix", "change": "changed"]
        var summary = sample
        summary["example_count"] = 0
        summary["completed_count"] = 0
        summary["check_score"] = ["checks_correct": 1, "checks_total": 1]
        let list: UnifiedBatchListResponse14562 = try decode(["batches": [summary], "flagged_changes": [change]])
        XCTAssertEqual(list.batches.first?.summaryLine, "1 left")
        var detail = sample
        detail["already_completed"] = 0
        detail["instructions"] = []
        detail["examples"] = []
        detail["choices"] = ["keep", "fix", "dull", "drop", "skip"].map { ["value": $0, "label": $0.capitalized, "hint": ""] }
        detail["items"] = [["item_key": "sample", "position": 1, "kind": "keep_fix_drop", "prompt": "Keep?", "card": ["title": "Example"]]]
        let loaded: UnifiedBatchDetailResponse14562 = try decode(detail)
        let state = DailyLabelingStore14562.shared
        defer { state.reset() }
        var summaryLoads = 0
        let model = DailyLabelingViewModel14562(fetchBatchesHandler: { list }, fetchBatchDetailHandler: { _ in loaded }, submitAnswerHandler: { request in
            XCTAssertEqual(request.answer, "dull")
            XCTAssertNil(request.note)
            return .init(status: "ok", batchId: request.batchId, surface: loaded.surface, itemKey: request.itemKey,
                         position: request.position, answer: request.answer, grader: "test", expert: false,
                         checkFeedback: nil, checkScore: nil, dailyStreak: nil)
        }, fetchSummaryHandler: { id in
            summaryLoads += 1
            return LabelAssignmentSummary(batchId: id, doneCount: 1, answeredCount: 1, skippedCount: 0, checkScore: score)
        })
        await model.load()
        XCTAssertEqual(summaryLoads, 0)
        XCTAssertEqual(model.flaggedChanges.count, 1)
        XCTAssertEqual(model.activeChoices.map(\.value), ["keep", "fix", "dull", "drop", "skip"])
        XCTAssertNil(model.batches.first?.checkScore)
        await model.submit(choice: loaded.choices[2])
        XCTAssertEqual(model.answerScrollTarget, "finished")
        XCTAssertEqual(model.checkScore?.line, "1 of 1 checks right")
        XCTAssertEqual(model.batches.first?.summaryLine, "Done · 1 answered · 0 skipped · 1 of 1 checks right")
        XCTAssertEqual(model.batches.first?.usedFor, loaded.usedFor)
        XCTAssertEqual(summaryLoads, 1)
        XCTAssertEqual(state.batches.first?.usedFor, loaded.usedFor)
        XCTAssertEqual(state.batches.first?.remainingCount, 0)
        XCTAssertEqual(state.remainingDailyCount, 0)
    }

    func testFeedbackTakesPriorityOverNextCardAndCompletionForBothKindsOfSet() async throws {
        defer { DailyLabelingStore14562.shared.reset() }
        for id in ["label-cu-example", "label-claim-v1"] {
            var fields = sample
            fields["batch_id"] = id
            fields["question_kind"] = "claim_truth"
            fields["instructions"] = []
            fields["examples"] = []
            fields["already_completed"] = 0
            fields["total_items"] = 3
            fields["choices"] = [["value": "true", "label": "True", "hint": "Supported"]]
            fields["items"] = (1...3).map { position -> [String: Any] in
                ["item_key": "pier-\(position)", "position": position, "kind": "claim_truth",
                 "prompt": "Does this match?", "card": ["title": "Ferry stop \(position)", "claim_text": "The ferry stops here."]]
            }
            let detail: UnifiedBatchDetailResponse14562 = try decode(fields)
            let model = DailyLabelingViewModel14562(fetchBatchDetailHandler: { _ in detail }, submitAnswerHandler: { request in
                let feedback = AnswerCheckFeedback14562(isCheck: true, checkKind: nil, caught: false,
                                                        expectedAnswer: nil, line: "Check the ferry route.")
                return .init(status: "ok", batchId: id, surface: detail.surface, itemKey: request.itemKey,
                             position: request.position, answer: request.answer, grader: "test", expert: false,
                             checkFeedback: request.position == 2 ? nil : feedback, checkScore: nil, dailyStreak: nil)
            })
            try await model.selectBatch(id)
            let choice = try XCTUnwrap(model.activeChoices.first)
            await model.submit(choice: choice)
            XCTAssertEqual(model.currentItem?.id, "pier-2")
            XCTAssertEqual(model.answerScrollTarget, DailyLabelingViewModel14562.feedbackAnchor)
            await model.submit(choice: choice)
            XCTAssertNil(model.lastFeedbackLine)
            XCTAssertEqual(model.answerScrollTarget, id == "label-cu-example" ? "pier-3" : nil)
            await model.submit(choice: choice)
            XCTAssertNil(model.currentItem)
            XCTAssertEqual(model.answerScrollTarget, DailyLabelingViewModel14562.feedbackAnchor)
        }
    }

    func testOrdinaryBatchListShowsOnlyConfirmedFinishedScores() throws {
        func fields(_ id: String, title: String, completed: Int, correct: Int, checks: Int) -> [String: Any] {
            ["batch_id": id, "surface": "test", "question_kind": "keep_fix_drop",
             "title": title, "short_label": title, "intro": "Review these cards.", "example_count": 0,
             "used_for": "Choose cards to feature.", "total_items": 3, "completed_count": completed,
             "check_score": ["checks_correct": correct, "checks_total": checks]]
        }
        var done = fields("label-triage-v1", title: "Ferry routes", completed: 3, correct: 1, checks: 2)
        let list: UnifiedBatchListResponse14562 = try decode(["batches": [
            done,
            fields("label-claim-v1", title: "Ferry stops", completed: 2, correct: 1, checks: 2),
            fields("label-ships-v1", title: "Ferry names", completed: 3, correct: 1, checks: 4)
        ]])
        XCTAssertEqual(list.batches.map(\.summaryLine), ["Done · 1 of 2 checks right", "1 left", "Done"])
        try Self.capture("ordinary-scores") {
            LabelInboxRows(batches: list.batches, selectedId: nil, searchesLeft: nil, open: { _ in }) { EmptyView() }
        }
        var row = list.batches[0]
        for (correct, checks) in [(-1, 2), (3, 2), (0, 0), (0, -1), (1, 4)] {
            row.checkScore = .init(checksCorrect: correct, checksTotal: checks, accuracyPct: nil)
            XCTAssertEqual(row.summaryLine, "Done")
        }
        row.checkScore = .init(checksCorrect: 0, checksTotal: 3, accuracyPct: nil)
        XCTAssertEqual(row.summaryLine, "Done · 0 of 3 checks right")
        row.answeredCount = 3
        row.skippedCount = 1
        XCTAssertEqual(row.summaryLine, "Done")
        row.completedCount = 4
        XCTAssertEqual(row.summaryLine, "Progress unavailable")
        row.completedCount = .min
        XCTAssertEqual(row.summaryLine, "Progress unavailable")
        XCTAssertEqual(row.remainingCount, 3)

        done["already_completed"] = 3
        done["instructions"] = []
        done["examples"] = []
        done["choices"] = []
        done["items"] = []
        done.removeValue(forKey: "check_score")
        let detail: UnifiedBatchDetailResponse14562 = try decode(done)
        var finished = list.batches[0]
        finished.sync(detail)
        XCTAssertEqual(finished.summaryLine, "Done · 1 of 2 checks right")
        finished.completedCount = 2
        finished.sync(detail)
        XCTAssertEqual(finished.summaryLine, "Done")
    }

    func testAssignedChecksCannotOutnumberAnswersAfterSkips() throws {
        var fields = sample
        fields["example_count"] = 0
        fields["total_items"] = 3
        fields["completed_count"] = 3
        fields["done_count"] = 3
        fields["answered_count"] = 1
        fields["skipped_count"] = 2
        fields["check_score"] = ["checks_correct": 1, "checks_total": 2]
        let row: UnifiedBatchSummaryOption14562 = try decode(fields)
        let summary: LabelAssignmentSummary = try decode(fields)
        XCTAssertEqual(row.summaryLine, "Done · 1 answered · 2 skipped")
        XCTAssertFalse(summary.matches(batch: row.batchId, completed: 3))

        fields["check_score"] = ["checks_correct": 1, "checks_total": 1]
        let valid: UnifiedBatchSummaryOption14562 = try decode(fields)
        XCTAssertEqual(valid.summaryLine, "Done · 1 answered · 2 skipped · 1 of 1 checks right")
    }

    func testSkipChangesOnlySkippedAndLegacyCountsAreNotInvented() throws {
        var fields = sample
        fields["example_count"] = 0
        fields["completed_count"] = 0
        var row: UnifiedBatchSummaryOption14562 = try decode(fields)
        XCTAssertEqual(row.summaryLine, "1 left")
        row.answeredCount = 0
        row.skippedCount = 0
        row.answered(score: nil, skipped: true)
        XCTAssertEqual(row.answerBreakdown, "0 answered · 1 skipped")
        row.answered(score: nil, skipped: false)
        XCTAssertEqual(row.answerBreakdown, "0 answered · 1 skipped")
        row.skippedCount = 2
        XCTAssertNil(row.answerBreakdown)
    }

    func testCompletionSummaryMustMatchSetAndItsCount() throws {
        let valid: LabelAssignmentSummary = try decode([
            "batch_id": "label-cu-demo", "answered_count": 3, "skipped_count": 1, "done_count": 4,
            "check_score": ["checks_correct": 1, "checks_total": 2]
        ])
        XCTAssertTrue(valid.matches(batch: "label-cu-demo", completed: 4))
        XCTAssertEqual(valid.checkScore?.line, "1 of 2 checks right")
        XCTAssertFalse(valid.matches(batch: "other", completed: 4))
        XCTAssertFalse(valid.matches(batch: valid.batchId, completed: 2))
        let wrong = LabelAssignmentSummary(batchId: "demo", doneCount: 4, answeredCount: 4, skippedCount: 1, checkScore: nil)
        XCTAssertFalse(wrong.matches(batch: "demo", completed: 4))
    }

    func testUnknownAndImpossibleChangeRecordsDoNotMakeClaims() throws {
        let good = LabelObservedChange(title: "Sample", action: "drop", change: "removed", day: "2000-02-29")
        XCTAssertTrue(try XCTUnwrap(good.line).contains("Drop"))
        XCTAssertTrue(try XCTUnwrap(good.line).contains("later left Discover"))
        XCTAssertNil(LabelObservedChange(title: "Sample", action: "fix", change: "removed", day: "2001-02-29").line)
        XCTAssertNil(LabelObservedChange(title: "Sample", action: "fix", change: "planned", day: good.day).line)
        XCTAssertNil(LabelObservedChange(title: "Sample", action: "keep", change: "changed", day: good.day).line)
        XCTAssertNil(CheckScoreSummary14562(checksCorrect: 2, checksTotal: 1, accuracyPct: nil).line)
        XCTAssertNil(CheckScoreSummary14562(checksCorrect: 0, checksTotal: 0, accuracyPct: nil).line)
    }

    private func makeDeck() throws -> OwnerSearchSet {
        let card: [String: Any] = ["card_id": "option", "title": "Sample", "kind": "team", "subtitle": "Example League",
                                   "category": "sport_key", "outcomes": ["Sample", "Another"]]
        let items: [[String: Any]] = [
            ["item_key": "a", "query": UUID().uuidString, "cards": [card]],
            ["item_key": "b", "query": UUID().uuidString, "cards": []]
        ]
        return try decode(["slate_id": "sample-set", "total": 3, "graded": 1, "items": items, "pass_day_pt": "2000-02-29"])
    }

    func testDisplayDayAndRedactedWordsNeverLeakAsLabels() throws {
        XCTAssertEqual(try makeDeck().displayDay, "Feb 29, 2000")
        XCTAssertNil(LabelDisplay.calendarDay("2001-02-29"))
        XCTAssertNil(LabelDisplay.calendarDay("<day>"))
        let placeholder = " <hidden>  <another> "
        let sample = OwnerSearchSet.Card(cardId: "one", kind: "market", title: "Sample", subtitle: "<redacted> · Open",
                                         category: placeholder, outcomes: ["<hidden>", "<1%", "Sample"])
        XCTAssertEqual(sample.context, "Market · Open")
        XCTAssertEqual(sample.options, "<1%")
        XCTAssertFalse(OwnerSearchSet.Item(itemKey: "a", query: placeholder, cards: [sample]).valid)
        let redacted = OwnerSearchSet.Card(cardId: "two", kind: "market", title: placeholder,
                                           subtitle: nil, category: nil, outcomes: nil)
        XCTAssertFalse(OwnerSearchSet.Item(itemKey: "a", query: UUID().uuidString, cards: [redacted]).valid)
        XCTAssertNil(LabelObservedChange(title: placeholder, action: "fix", change: "changed", day: "2000-02-29").line)
        for blank in ["...", "\u{200b}", "<empty>\u{200b}<missing>"] {
            XCTAssertFalse(OwnerSearchSet.Item(itemKey: "a", query: blank, cards: [sample]).valid)
            XCTAssertNil(LabelObservedChange(title: blank, action: "fix", change: "changed", day: "2000-02-29").line)
        }
        XCTAssertTrue(LabelDisplay.hasText("海岸に雨が降る？"))
        XCTAssertTrue(LabelDisplay.hasText("wind > 3"))
        XCTAssertTrue(LabelDisplay.hasText("<1%"))
    }

    func testAllSharedWordingCasesReachSearchAndAssignmentChecks() throws {
        struct Example: Decodable { let subject: String; let no_words: Bool }
        let url = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("shared/text/no_words_cases_call379.json")
        let examples = try JSONDecoder().decode([Example].self, from: Data(contentsOf: url))
        XCTAssertGreaterThanOrEqual(examples.count, 53)
        for example in examples {
            let card = OwnerSearchSet.Card(cardId: "one", kind: "market", title: example.subject,
                                           subtitle: nil, category: nil, outcomes: nil)
            let item = OwnerSearchSet.Item(itemKey: "key", query: "Harbor", cards: [card])
            XCTAssertEqual(item.valid, !example.no_words)
            XCTAssertEqual(LabelDisplay.hasText(example.subject), !example.no_words)
            XCTAssertEqual(OwnerSearchGrade(item: item, answer: .pick, cardId: "one") == nil, example.no_words)
        }
    }

    func testEmptySearchMissAndExpectedEmptyAreSeparateGrades() throws {
        let deck = try makeDeck()
        let empty = deck.items[1]
        let shown = deck.items[0]
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        for choice in [OwnerSearchGrade.Answer.nothingFits, .missed, .unclear] {
            let grade = try XCTUnwrap(OwnerSearchGrade(item: empty, answer: choice))
            let body = try XCTUnwrap(JSONSerialization.jsonObject(with: encoder.encode(grade)) as? [String: String])
            XCTAssertEqual(body, ["item_key": "b", "answer": choice.rawValue])
        }
        let miss = try XCTUnwrap(OwnerSearchGrade(item: empty, answer: .missed, note: " Harbor "))
        XCTAssertEqual(miss.answer.rawValue, "something_should_have_come_up")
        XCTAssertEqual(miss.note, "Harbor")
        XCTAssertNil(OwnerSearchGrade(item: shown, answer: .missed))
        XCTAssertNil(OwnerSearchGrade(item: empty, answer: .nothingFits, note: "Harbor"))
        XCTAssertNil(OwnerSearchGrade(item: empty, answer: .missed, note: String(repeating: "x", count: 161)))
        XCTAssertNotNil(OwnerSearchGrade(item: shown, answer: .nothingFits))
        let held = OwnerSearchFinish(answered: 0, held: 3, nextSet: nil) {}
        XCTAssertTrue(held.purpose.contains("Search"))
        XCTAssertEqual(held.purpose, OwnerSearchFinish(answered: 3, held: 0, nextSet: nil) {}.purpose)
        XCTAssertTrue(LabelDisplay.finishPurpose("Used", title: "Search wording", answered: 0)
            .contains("No wording was submitted"))
        try Self.capture("search-empty") {
            OwnerSearchCard(item: empty, countLine: "1 left", day: nil) { _, _, _ in }
        }
    }

    func testOwnerSearchGuideStaysWithAccountAndSet() throws {
        let suite = "OwnerSearchGuide.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        var deck = try makeDeck()
        XCTAssertEqual(deck.slateId, "sample-set")
        XCTAssertTrue(deck.needsGuide(for: 1, defaults: defaults))
        deck.acknowledgeGuide(for: 1, defaults: defaults)
        XCTAssertFalse(deck.needsGuide(for: 1, defaults: defaults))
        XCTAssertTrue(deck.needsGuide(for: 2, defaults: defaults))
        let stored = try XCTUnwrap(defaults.persistentDomain(forName: suite))
        XCTAssertEqual(stored.count, 1)
        XCTAssertTrue(stored.values.first as? Bool == true)
        XCTAssertFalse(stored.keys.contains { $0.contains(deck.items[0].query) })
        deck.slateId = "later-set"
        XCTAssertTrue(deck.needsGuide(for: 1, defaults: defaults))
    }

    func testOwnerOnlySearchDeckSendsIDsOnlyAndRequiresValidCandidate() async throws {
        let deck = try makeDeck()
        var reads = 0
        var writes = 0
        let model = OwnerSearchReview(read: { reads += 1; return deck }, write: { grade in
            writes += 1
            let encoder = JSONEncoder()
            encoder.keyEncodingStrategy = .convertToSnakeCase
            let body = try XCTUnwrap(JSONSerialization.jsonObject(with: encoder.encode(grade)) as? [String: String])
            if writes == 1 {
                XCTAssertEqual(body, ["item_key": "a", "answer": "pick", "chosen_card_id": "option"])
            } else {
                XCTAssertEqual(body, ["item_key": "b", "answer": "nothing_fits"])
            }
            return OwnerSearchReceipt(ok: true, itemKey: grade.itemKey, answer: grade.answer, chosenCardId: grade.chosenCardId)
        })
        await model.load(owner: false)
        XCTAssertNil(model.current)
        XCTAssertNil(model.inboxCount)
        XCTAssertEqual(reads, 0)
        await model.load(owner: true)
        XCTAssertEqual(model.remaining, 2)
        XCTAssertEqual(model.inboxCount, 2)
        XCTAssertEqual(model.current?.cards.first?.context, "Team · Example League")
        XCTAssertEqual(model.current?.cards.first?.options, "Another")
        await model.answer(.pick, key: "a", cardId: "option", owner: false)
        await model.answer(.pick, key: "a", cardId: "foreign", owner: true)
        await model.answer(.unclear, key: "a", cardId: "option", owner: true)
        XCTAssertEqual(writes, 0)
        await model.answer(.pick, key: "a", cardId: "option", owner: true)
        await model.answer(.nothingFits, key: "a", owner: true)
        XCTAssertEqual(writes, 1)
        XCTAssertEqual(model.remaining, 1)
        XCTAssertNil(model.answeredAtEnd)
        await model.answer(.nothingFits, key: "b", owner: true)
        XCTAssertEqual(writes, 2)
        XCTAssertEqual(model.remaining, 0)
        XCTAssertEqual(model.inboxCount, 0)
        XCTAssertEqual(model.answeredAtEnd, deck.total)
        XCTAssertNil(model.current)
        DailyLabelingStore14562.shared.reset()
        XCTAssertNil(model.answeredAtEnd)
    }

    func testUnreadableSearchHoldsItsWholeChoiceListButNotOtherSearches() async throws {
        let source = try makeDeck()
        let valid = source.items[0]
        let empty = source.items[1]
        let missing = OwnerSearchSet.Card(cardId: "missing", kind: "market", title: "<hidden>",
                                          subtitle: nil, category: nil, outcomes: nil)
        let blank = OwnerSearchSet.Item(itemKey: "blank", query: "   ", cards: [])
        let mixed = OwnerSearchSet.Item(itemKey: "mixed", query: "Ferry times", cards: valid.cards + [missing])
        let hidden = OwnerSearchSet.Item(itemKey: "hidden", query: "Ferry service", cards: [missing])
        let deck = OwnerSearchSet(total: 6, graded: 1, passDayPt: nil, items: [blank, valid, mixed, empty, hidden])
        var sent: [String] = []
        let model = OwnerSearchReview(read: { deck }, write: { grade in
            sent.append(grade.itemKey)
            return .init(ok: true, itemKey: grade.itemKey, answer: grade.answer, chosenCardId: grade.chosenCardId)
        })
        await model.load(owner: true)
        XCTAssertFalse(model.needsRefresh)
        XCTAssertEqual(model.inboxCount, 2)
        XCTAssertEqual(model.held, 3)
        XCTAssertEqual(model.countLine, "2 left · 3 on hold")
        XCTAssertEqual(model.current?.itemKey, valid.itemKey)
        for item in [blank, mixed, hidden] {
            XCTAssertNil(OwnerSearchGrade(item: item, answer: .nothingFits))
            XCTAssertNil(OwnerSearchGrade(item: item, answer: .unclear))
            await model.answer(.nothingFits, key: item.itemKey, owner: true)
        }
        XCTAssertNil(OwnerSearchGrade(item: mixed, answer: .pick, cardId: valid.cards[0].cardId))
        await model.answer(.pick, key: valid.itemKey, cardId: valid.cards[0].cardId, owner: true)
        XCTAssertEqual(model.current?.itemKey, empty.itemKey)
        XCTAssertTrue(try XCTUnwrap(model.current).cards.isEmpty)
        await model.answer(.nothingFits, key: empty.itemKey, owner: true)
        XCTAssertEqual(sent, [valid.itemKey, empty.itemKey])
        XCTAssertEqual(model.answeredAtEnd, 3)
        XCTAssertEqual(model.countLine, "3 answered · 3 on hold")
        XCTAssertEqual(model.inboxCount, 0)
        XCTAssertNil(model.current)
    }

    func testAllSearchesHeldStayOutOfFinishedAndNeverSendGrades() async throws {
        let blank = OwnerSearchSet.Item(itemKey: "held", query: "<missing>", cards: [])
        let deck = OwnerSearchSet(total: 1, graded: 0, passDayPt: nil, items: [blank])
        let model = OwnerSearchReview(read: { deck }, write: { _ in
            XCTFail("Unreadable searches cannot be graded.")
            throw URLError(.unsupportedURL)
        })
        await model.load(owner: true)
        XCTAssertFalse(model.needsRefresh)
        XCTAssertNil(model.current)
        XCTAssertFalse(deck.needsGuide(for: 1))
        XCTAssertEqual(model.inboxCount, 0)
        XCTAssertEqual(model.answeredAtEnd, 0)
        XCTAssertEqual(model.countLine, "0 answered · 1 on hold")
        await model.answer(.nothingFits, key: blank.itemKey, owner: true)
        let rows = LabelInboxRows(batches: [], selectedId: nil, searchesLeft: model.inboxCount,
                                  searchesHeld: model.held, open: { _ in }) {
            LabelSetRow(title: "Searches", purpose: "Choose the first result.", count: model.countLine, selected: false)
        }
        XCTAssertTrue(rows.onlyHeldSearches)
        XCTAssertFalse(rows.hasWaiting)
        try Self.capture("search-held") {
            rows
            OwnerSearchFinish(answered: 0, held: 1, nextSet: nil) {}
        }
    }

    func testStructuralErrorsCannotHideBehindMissingSearchWords() async throws {
        let valid = try makeDeck().items[0]
        let duplicate = OwnerSearchSet.Item(itemKey: valid.itemKey, query: "", cards: [])
        let missingID = OwnerSearchSet.Card(cardId: " ", kind: "market", title: "",
                                           subtitle: nil, category: nil, outcomes: nil)
        for bad in [duplicate, .init(itemKey: "", query: "", cards: []),
                    .init(itemKey: "other", query: "", cards: [missingID]),
                    .init(itemKey: "other", query: "", cards: valid.cards + valid.cards)] {
            let deck = OwnerSearchSet(total: 2, graded: 0, passDayPt: nil, items: [valid, bad])
            let model = OwnerSearchReview(read: { deck })
            await model.load(owner: true)
            XCTAssertTrue(model.needsRefresh)
            XCTAssertNil(model.batch)
        }
        XCTAssertFalse(OwnerSearchSet(total: 3, graded: 0, passDayPt: nil, items: [valid]).hasValidStructure)
        XCTAssertFalse(OwnerSearchSet(total: 1, graded: 2, passDayPt: nil, items: []).hasValidStructure)
    }

    func testUnconfirmedSearchWriteRequiresReadBeforeAnyRetry() async throws {
        let deck = try makeDeck()
        var writes = 0
        let model = OwnerSearchReview(read: { deck }, write: { _ in
            writes += 1
            return .init(ok: true, itemKey: "other", answer: .unclear, chosenCardId: nil)
        })
        await model.load(owner: true)
        await model.answer(.unclear, key: "a", owner: true)
        XCTAssertTrue(model.needsRefresh)
        XCTAssertEqual(model.remaining, 2)
        await model.answer(.unclear, key: "a", owner: true)
        XCTAssertEqual(writes, 1)
        await model.load(owner: true)
        XCTAssertFalse(model.needsRefresh)
        DailyLabelingStore14562.shared.reset()
        XCTAssertNil(model.current)
        await model.answer(.unclear, key: "a", owner: true)
        XCTAssertEqual(writes, 1)
    }

    func testInvalidOrLateDeckIsNeverDisplayed() async throws {
        let deck = try makeDeck()
        let duplicate = OwnerSearchSet(total: 2, graded: 0, passDayPt: nil, items: [deck.items[0], deck.items[0]])
        XCTAssertFalse(duplicate.hasValidStructure)
        let model = OwnerSearchReview(read: {
            DailyLabelingStore14562.shared.reset()
            return deck
        }, write: { _ in throw URLError(.unsupportedURL) })
        await model.load(owner: true)
        XCTAssertNil(model.batch)
    }
    private func inboxSet(_ id: String, title: String, count: Int, done: Int, purpose: String?) -> UnifiedBatchSummaryOption14562 {
        .init(batchId: id, surface: "example", questionKind: "keep_fix_drop",
              title: title, shortLabel: title, intro: "Read each card.", exampleCount: 0,
              totalItems: count, completedCount: done, usedFor: purpose)
    }

    func testSearchShortcutOnlyAfterLastSetForOwnerOnFreshAndResumedWork() async throws {
        defer { DailyLabelingStore14562.shared.reset() }
        for id in ["label-cu-example", "label-triage-v1"] {
            for start in [0, 1] {
                var fields = sample
                fields["batch_id"] = id
                fields["instructions"] = []
                fields["examples"] = []
                fields["already_completed"] = start
                fields["total_items"] = 2
                fields["choices"] = [["value": "keep", "label": "Keep", "hint": ""]]
                fields["items"] = ((start + 1)...2).map { position -> [String: Any] in
                    ["item_key": "stop-\(position)", "position": position, "kind": "keep_fix_drop",
                     "prompt": "Keep?", "card": ["title": "Ferry stop \(position)"]]
                }
                let detail: UnifiedBatchDetailResponse14562 = try decode(fields)
                let row = inboxSet(id, title: "Stops", count: 2, done: start, purpose: nil)
                let model = DailyLabelingViewModel14562(preloadedDetail: detail, batches: [row])
                for _ in start..<2 {
                    XCTAssertNil(model.nextSearchCount(owner: true, remaining: 2))
                    let choice = try XCTUnwrap(model.activeChoices.first)
                    await model.submit(choice: choice)
                }
                XCTAssertEqual(model.nextSearchCount(owner: true, remaining: 2), 2)
                XCTAssertNil(model.nextSearchCount(owner: false, remaining: 2))
                XCTAssertNil(model.nextSearchCount(owner: true, remaining: nil))
                XCTAssertNil(model.nextSearchCount(owner: true, remaining: 0))
                model.batches.append(inboxSet("other", title: "Routes", count: 1, done: 0, purpose: nil))
                XCTAssertNil(model.nextSearchCount(owner: true, remaining: 2))
            }
        }
    }

    func testLocalPracticeCannotOpenOwnerSearchesOnCompletion() async throws {
        var fields = sample
        fields["instructions"] = []
        fields["examples"] = []
        fields["already_completed"] = 1
        fields["choices"] = []
        fields["items"] = []
        let detail: UnifiedBatchDetailResponse14562 = try decode(fields)
        let model = DailyLabelingViewModel14562(
            searchHandlers: .init(preview: { _ in throw URLError(.unsupportedURL) },
                                  answer: { _ in throw URLError(.unsupportedURL) }),
            fetchBatchDetailHandler: { _ in detail }
        )
        try await model.selectBatch(detail.batchId)
        XCTAssertNil(model.nextSearchCount(owner: true, remaining: 2))
    }

    func testOneOrdinarySetAndMixedSetsKeepWaitingAndFinishedSeparate() {
        let single = inboxSet("label-triage-v1", title: "Cards", count: 3, done: 1, purpose: nil)
        let only = LabelInboxRows(batches: [single], selectedId: single.id, searchesLeft: nil, open: { _ in }) { EmptyView() }
        XCTAssertEqual(only.waiting.map(\.id), [single.id])
        XCTAssertTrue(only.finished.isEmpty)
        XCTAssertTrue(only.hasWaiting)
        for purpose in [nil, "", "<missing>"] as [String?] {
            let row = LabelSetRow(title: single.title, purpose: purpose, count: single.summaryLine, selected: true)
            XCTAssertEqual(row.purposeLine, "No purpose listed for this set yet.")
        }
        let done = inboxSet("label-cu-done", title: "Groups", count: 4, done: 4, purpose: "Review groups.")
        let assigned = inboxSet("label-cu-active", title: "Charts", count: 2, done: 0, purpose: "Review charts.")
        let rows = LabelInboxRows(batches: [done, single, assigned], selectedId: single.id, searchesLeft: 0, open: { _ in }) { EmptyView() }
        XCTAssertEqual(rows.waiting.map(\.id), [single.id, assigned.id])
        XCTAssertEqual(rows.finished.map(\.id), [done.id])
        for left in [nil, 0, 2] as [Int?] {
            let inbox = LabelInboxRows(batches: [done], selectedId: done.id, searchesLeft: left, open: { _ in }) { EmptyView() }
            XCTAssertEqual(inbox.hasWaiting, left == 2)
        }
    }

    func testServedOrderMakesOneRecommendationAndMovesPastCompletedSets() throws {
        var first = sample
        first["example_count"] = 0
        first["completed_count"] = 0
        first["place"] = 1
        first["start_here"] = true
        first["record_only"] = false
        let decoded: UnifiedBatchListResponse14562 = try decode([
            "batches": [first],
            "inbox_order": [["id": "searches", "place": 2, "start_here": false, "record_only": false]]
        ])
        var main = try XCTUnwrap(decoded.batches.first)
        let linked = try XCTUnwrap(decoded.inboxOrder?.first)
        XCTAssertEqual(main.place, 1)
        XCTAssertEqual(main.startHere, true)
        var daily = inboxSet("label-triage-daily-example", title: "Daily", count: 1, done: 0, purpose: "Check the day.")
        daily.place = 3
        var unused = inboxSet("sample", title: "Screens", count: 1, done: 0, purpose: "Review a screen.")
        unused.recordOnly = true
        func rows(_ left: Int) -> LabelInboxRows<EmptyView> {
            LabelInboxRows(batches: [main, daily, unused], selectedId: nil, searchesLeft: left,
                           searchSlot: linked, open: { _ in }) { EmptyView() }
        }
        XCTAssertEqual(DailyLabelingStore14562.nextOpenBatch(from: [main, daily])?.id, main.id)
        XCTAssertEqual(rows(1).startId, main.id)
        XCTAssertEqual(rows(1).beforeSearch, [main.id])
        XCTAssertEqual(rows(1).recordOnly.map(\.id), [unused.id])
        main.completedCount = main.totalItems
        XCTAssertEqual(rows(1).startId, "searches")
        XCTAssertEqual(rows(0).startId, daily.id)
        daily.completedCount = daily.totalItems
        XCTAssertFalse(rows(0).hasWaiting)
        XCTAssertNil(rows(0).startId)
        XCTAssertEqual(rows(0).finished.map(\.id), [main.id, daily.id])
    }

    func testMainButtonOpensMarkedOrdinarySetWithLinkedSetsWaiting() async throws {
        defer { DailyLabelingStore14562.shared.reset() }
        var ordinary = sample
        ordinary["example_count"] = 0
        ordinary["completed_count"] = 0
        ordinary["place"] = 1
        ordinary["start_here"] = true
        let list: UnifiedBatchListResponse14562 = try decode([
            "batches": [ordinary], "inbox_order": [
                ["id": "searches", "place": 2, "start_here": false, "record_only": false],
                ["id": "discover", "place": 3, "start_here": false, "record_only": false,
                 "title": "Discover cards", "finished": false]
            ]
        ])
        var fields = sample
        fields["already_completed"] = 0
        fields["instructions"] = []
        fields["examples"] = []
        fields["choices"] = [["value": "keep", "label": "Keep", "hint": ""]]
        fields["items"] = [["item_key": "sample", "position": 1, "kind": "keep_fix_drop",
                            "prompt": "Keep?", "card": ["title": "Example"]]]
        let detail: UnifiedBatchDetailResponse14562 = try decode(fields)
        var fetched: [String] = []
        let model = DailyLabelingViewModel14562(fetchBatchesHandler: { list }, fetchBatchDetailHandler: { id in
            fetched.append(id)
            return detail
        })
        await model.load(searchesLeft: 1, owner: true)
        let target = try XCTUnwrap(model.recommendation(owner: true, searchesLeft: 1))
        var opened: [String] = []
        target.open(batch: { opened.append($0) }, searches: { XCTFail("Opened Searches") },
                    discover: { XCTFail("Opened Discover") })
        XCTAssertEqual(opened, [detail.batchId])
        XCTAssertEqual(fetched, opened)
        XCTAssertEqual(model.selectedBatchId, detail.batchId)
        XCTAssertEqual(model.currentItem?.itemKey, "sample")
    }

    func testMainButtonOpensMarkedDiscoverWithOrdinarySetWaiting() async throws {
        defer { DailyLabelingStore14562.shared.reset() }
        var ordinary = sample
        ordinary["example_count"] = 0
        ordinary["completed_count"] = 0
        ordinary["place"] = 3
        let list: UnifiedBatchListResponse14562 = try decode([
            "batches": [ordinary], "inbox_order": [
                ["id": "discover", "place": 1, "start_here": true, "record_only": false,
                 "title": "Discover cards", "finished": false],
                ["id": "searches", "place": 2, "start_here": false, "record_only": false]
            ]
        ])
        var fetched: [String] = []
        let model = DailyLabelingViewModel14562(fetchBatchesHandler: { list }, fetchBatchDetailHandler: { id in
            fetched.append(id)
            throw URLError(.unsupportedURL)
        })
        await model.load(searchesLeft: 1, owner: true)
        XCTAssertTrue(fetched.isEmpty)
        XCTAssertNil(model.detail)
        let rows = LabelInboxRows(batches: model.batches, selectedId: nil, searchesLeft: 1,
                                  searchSlot: model.searchSlot, discoverSlot: model.discoverSlot,
                                  openDiscover: {}, open: { _ in }) { EmptyView() }
        XCTAssertEqual(rows.waiting.count, 1)
        let target = try XCTUnwrap(model.recommendation(owner: true, searchesLeft: 1))
        XCTAssertEqual(target.id, rows.startId)
        XCTAssertEqual(target.title, "Discover cards")
        var opened: [String] = []
        target.open(batch: { opened.append($0) }, searches: { opened.append("searches") },
                    discover: { opened.append("discover") })
        XCTAssertEqual(opened, ["discover"])
        XCTAssertNil(model.recommendation(owner: false, searchesLeft: 1))

        // A manual choice must still reach the ordinary set.
        let id = try XCTUnwrap(list.batches.first?.batchId)
        await model.load(preferredBatchId: id, searchesLeft: 1, owner: true)
        XCTAssertEqual(fetched, [id])
    }

    func testDiscoverFollowsServedSlotsAndRefreshesWithoutLosingDraft() async throws {
        defer { DailyLabelingStore14562.shared.reset() }
        func response(_ done: Bool) throws -> UnifiedBatchListResponse14562 {
            try decode(["batches": [], "inbox_order": [
                ["id": "searches", "place": 1, "start_here": false, "record_only": false],
                ["id": "discover", "place": 2, "start_here": !done, "record_only": false,
                 "title": "Discover cards", "finished": done]
            ]])
        }
        var current = try response(false)
        let model = DailyLabelingViewModel14562(fetchBatchesHandler: { current })
        func rows() -> LabelInboxRows<EmptyView> {
            LabelInboxRows(batches: [], selectedId: nil, searchesLeft: 0,
                           searchSlot: model.searchSlot, discoverSlot: model.discoverSlot,
                           openDiscover: {}, open: { _ in }) { EmptyView() }
        }
        XCTAssertFalse(rows().hasWaiting)
        await model.load()
        XCTAssertEqual(rows().startId, "discover")
        XCTAssertEqual(rows().beforeSearch, ["discover"])
        var later = inboxSet("daily", title: "Daily", count: 1, done: 0, purpose: nil)
        later.place = 3
        let linked = LabelInboxRows(batches: [later], selectedId: later.id, searchesLeft: 1,
                                    searchSlot: .init(id: "searches", place: 1, startHere: true, recordOnly: false),
                                    discoverSlot: model.discoverSlot, openDiscover: {}, open: { _ in }) { EmptyView() }
        XCTAssertTrue(linked.beforeSearch.isEmpty)
        XCTAssertEqual(linked.startId, "searches")
        let target = try XCTUnwrap(model.recommendation(owner: true, searchesLeft: 1))
        var opened: [String] = []
        target.open(batch: { opened.append($0) }, searches: { opened.append("searches") },
                    discover: { opened.append("discover") })
        XCTAssertEqual(opened, ["searches"])
        XCTAssertEqual(linked.waitingIDs, ["discover", later.id])
        model.noteText = "Draft"
        current = try response(true)
        await model.refreshSlots(searchesLeft: 0)
        XCTAssertEqual(model.noteText, "Draft")
        XCTAssertNil(rows().startId)
        XCTAssertFalse(rows().hasWaiting)
        XCTAssertEqual(rows().finishedIDs, ["discover"])
        current = try response(false)
        await model.refreshSlots(searchesLeft: 0)
        XCTAssertTrue(rows().hasWaiting)
        XCTAssertTrue(rows().finishedIDs.isEmpty)
    }

    func testEmptyMessageNeedsSuccessfulListAndAnyLinkedSearchRead() async throws {
        defer { DailyLabelingStore14562.shared.reset() }
        let empty: UnifiedBatchListResponse14562 = try decode(["batches": []])
        let inbox = DailyLabelingViewModel14562(fetchBatchesHandler: { empty })
        var offline = true
        let searches = OwnerSearchReview(read: {
            if offline { throw URLError(.timedOut) }
            return OwnerSearchSet(total: 0, graded: 0, passDayPt: nil, items: [])
        })
        func showsEmpty(_ linked: OwnerSearchReview?) -> Bool {
            LabelInboxRows(batches: inbox.batches, selectedId: nil, searchesLeft: linked?.inboxCount,
                           countsReady: inbox.hasInboxCounts(searches: linked), open: { _ in }) { EmptyView() }
                .showsEmptyMessage
        }
        XCTAssertFalse(showsEmpty(nil))
        XCTAssertFalse(showsEmpty(searches))
        await inbox.load()
        XCTAssertTrue(showsEmpty(nil))
        XCTAssertFalse(showsEmpty(searches))
        await searches.load(owner: true)
        XCTAssertTrue(searches.needsRefresh)
        XCTAssertFalse(showsEmpty(searches))
        offline = false
        await searches.load(owner: true)
        XCTAssertTrue(showsEmpty(searches))
        inbox.isLoading = true
        XCTAssertFalse(showsEmpty(nil))
        inbox.isLoading = false
        inbox.errorMessage = "Read failed"
        XCTAssertFalse(showsEmpty(nil))
    }

    func testStartingSetsAt390Points() throws {
        for owner in [true, false] {
            for waiting in [true, false] {
                let role = owner ? "owner" : "helper"
                let state = waiting ? "waiting" : "empty"
                func set(_ id: String, _ title: String, _ purpose: String, _ place: Int) -> UnifiedBatchSummaryOption14562 {
                    var b = inboxSet(id, title: title, count: 6, done: waiting ? 2 : 6, purpose: purpose)
                    b.place = place
                    b.startHere = waiting && place == 1
                    return b
                }
                let game = set("game", "Game cards", "Choose which cards belong in the game.", owner ? 4 : 1)
                let pair = set("pair", "Rodeo head-to-head, part two", "Choose which of two cards to show.", owner ? 1 : 3)
                let daily = set("daily", "Today’s Discover cards", "Choose what belongs on Discover.", owner ? 5 : 2)
                let played = set("live", "Rodeo cards in play", "Check the cards players see now.", 2)
                let done = inboxSet("done", title: "Finished checks", count: 4, done: 4, purpose: "Check a claim.")
                let batches = owner ? [pair, played, game, daily, done] : [game, daily, pair, done]
                let slot = LabelInboxSlot(id: "searches", place: 3, startHere: false, recordOnly: false)
                let rows = LabelInboxRows(batches: batches, selectedId: waiting ? batches.first?.id : nil,
                                          searchesLeft: owner ? (waiting ? 2 : 0) : nil,
                                          searchSlot: owner ? slot : nil, open: { _ in }) {
                    if owner {
                        LabelSetRow(title: "Searches", purpose: "Choose the best first result for each search.",
                                    count: waiting ? "2 left" : "Done", selected: false)
                    }
                }
                XCTAssertEqual(rows.startId, waiting ? batches.first?.id : nil)
                try Self.capture("priority-\(role)-\(state)") { rows }
            }
        }
    }

    func testInboxAndSearchComponentsAt390Points() throws {
        let changes = [
            LabelObservedChange(title: "Will the Cloudberry Fair open early?", action: "fix", change: "changed", day: "2000-02-28"),
            LabelObservedChange(title: "Mooncup opening day", action: "drop", change: "removed", day: "2000-02-25")
        ]
        var daily = inboxSet("daily", title: "Today’s Discover cards", count: 3, done: 0, purpose: "Choose what belongs on Discover.")
        daily.place = 3
        var assigned = inboxSet("label-cu-sample", title: "Assigned reviews", count: 6, done: 6, purpose: "Choose groups to review.")
        assigned.answeredCount = 5
        assigned.skippedCount = 1
        assigned.checkScore = .init(checksCorrect: 2, checksTotal: 2, accuracyPct: nil)
        try Self.capture("inbox-after") {
            LabelInboxRows(batches: [assigned, daily], selectedId: daily.id, searchesLeft: 2,
                           searchSlot: .init(id: "searches", place: 1, startHere: true, recordOnly: false),
                           discoverSlot: .init(id: "discover", place: 2, startHere: false, recordOnly: false,
                                               title: "Discover cards", finished: false),
                           openDiscover: {}, open: { _ in }) {
                LabelSetRow(title: "Searches", purpose: "Choose the best first result for each search.",
                            count: "2 left", selected: false)
            }
            LabelObservedChanges(changes: changes, expanded: true)
        }
        try Self.capture("inbox-single") {
            LabelInboxRows(batches: [daily], selectedId: daily.id, searchesLeft: nil, open: { _ in }) { EmptyView() }
        }
        try Self.capture("search-guide") {
            OwnerSearchGuide(total: 3, countLine: "2 left") {}
        }
        try Self.capture("search-finish") {
            OwnerSearchFinish(answered: 3, held: 0, nextSet: "Assigned reviews") {}
        }
        try Self.capture("search-after") {
            OwnerSearchCard(item: Self.exampleItem, countLine: "2 left", day: LabelDisplay.calendarDay("2000-02-29")) { _, _, _ in }
        }
    }

    static var exampleItem: OwnerSearchSet.Item {
        .init(itemKey: "x", query: "cloudberry fair opening", cards: [
            .init(cardId: "one", kind: "market", title: "Will the Cloudberry Fair open early?",
                  subtitle: "Open", category: "Culture", outcomes: ["Yes", "No"]),
            .init(cardId: "two", kind: "collection", title: "Cloudberry Fair awards",
                  subtitle: "3 markets", category: "Culture", outcomes: [])
        ])
    }

    static func capture<Content: View>(_ name: String, @ViewBuilder content: () -> Content) throws {
        let frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        let root = VStack(alignment: .leading, spacing: 16) { content() }
            .padding(16).frame(width: frame.width, height: frame.height, alignment: .topLeading)
            .background(Color.pageBackground)
        let host = hostForMeasurement(root, at: .large)
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let window = UIWindow(windowScene: scene)
        window.frame = frame
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        defer { window.isHidden = true }
        host.view.frame = frame
        host.view.layoutIfNeeded()
        let format = UIGraphicsImageRendererFormat()
        format.scale = 2
        let image = UIGraphicsImageRenderer(size: frame.size, format: format).image { _ in
            host.view.drawHierarchy(in: frame, afterScreenUpdates: true)
        }
        XCTAssertEqual(image.size.width, 390)
        let env = ProcessInfo.processInfo.environment
        if let output = env["BL_RENDER_DIR_14562"] ?? env["TEST_RUNNER_BL_RENDER_DIR_14562"], !output.isEmpty {
            try FileManager.default.createDirectory(atPath: output, withIntermediateDirectories: true)
            try XCTUnwrap(image.pngData()).write(to: URL(fileURLWithPath: output).appendingPathComponent(name + ".png"))
        }
    }
}
