import Foundation
import XCTest
@testable import Bain_Luck

@MainActor
final class LabelReviewInboxTests: XCTestCase {
    private func decoded<T: Decodable>(_ value: Any) throws -> T {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(T.self, from: JSONSerialization.data(withJSONObject: value))
    }

    private func progress(receipt: String = "example", invalid: Bool = false, mismatch: String? = nil) throws -> LabelReviewProgress {
        let count = ["correct": 2, "total": 3]
        let own: [String: Any] = [
            "label": "You", "facts": count, "consistency": ["correct": 0, "total": 0],
            "pending": 2, "held": 1, "effects": [["text": "In review", "stage": "proposed"]]
        ]
        let units = receipt.count
        let generated = UUID().uuidString.utf8.reduce(0) { $0 + Int($1) }
        let amount = ["cents": invalid ? -generated : generated]
        var earnings: [String: Any] = [
            "today": amount, "week": amount, "all_time": amount, "since_payment": amount,
            "unpaid": amount, "last_paid_at": NSNull(),
            "by_kind": [["kind": "Search", "count": units, "useful": min(1, units), "amount": amount]]
        ]
        if let mismatch {
            earnings[mismatch] = ["cents": generated - receipt.utf8.count]
        }
        var other = own
        other["label"] = "Helper"
        other["earnings"] = earnings
        other["settlement_id"] = receipt
        return try decoded(["personal": own, "helpers": [other]])
    }

    private func revision() -> String {
        (UUID().uuidString + UUID().uuidString).replacingOccurrences(of: "-", with: "").lowercased()
    }

    private func generatedValues() -> LabelTermsValues {
        func digits() -> String { String(UUID().uuidString.utf8.reduce(0) { $0 + Int($1) }) }
        let minimum = digits()
        return LabelTermsValues(rate: digits() + "." + digits(), dailyCap: digits(),
                                minimumMultiplier: minimum, maximumMultiplier: minimum + digits(),
                                catchBonus: digits())
    }

    private func offer(revision: String, values: Any = NSNull()) throws -> LabelTermsOffer {
        try decoded(["revision": revision, "values": values])
    }

    private func termsReport(revision: String) throws -> LabelReviewProgress {
        let row: [String: Any] = [
            "label": "Reviewer", "facts": ["correct": 0, "total": 0],
            "consistency": ["correct": 0, "total": 0], "pending": 0, "held": 0,
            "effects": [], "earnings": NSNull(), "terms_editor": ["revision": revision, "values": NSNull()]
        ]
        var personal = row
        personal["label"] = "You"
        // Even an unexpected personal offer must never enable editing.
        return try decoded(["personal": personal, "helpers": [row]])
    }

    func testSettingsAreOwnerOnlyAndRequireACurrentHelperOffer() async throws {
        let report = try termsReport(revision: revision())
        let row = report.helpers[0]
        let draft = generatedValues()
        let blocked = LabelProgressModel(owner: false, read: { report }, saveDraft: { _ in
            XCTFail("Reviewer cannot change settings")
            throw URLError(.unsupportedURL)
        })
        await blocked.refresh()
        XCTAssertNil(blocked.data?.personal.termsEditor)
        XCTAssertTrue(blocked.data?.helpers.isEmpty == true)
        XCTAssertNil(blocked.terms(for: row))
        await blocked.saveTerms(draft, for: row)
        let local = LabelProgressModel(localRead: { report })
        await local.refresh()
        XCTAssertNil(local.terms(for: row))
        XCTAssertNil(local.data?.personal.termsEditor)
        let owner = LabelProgressModel(owner: true, read: { report }, saveDraft: { _ in
            XCTFail("Personal or stale settings cannot be submitted")
            throw URLError(.unsupportedURL)
        })
        await owner.refresh()
        XCTAssertNil(owner.terms(for: report.personal))
        XCTAssertNotNil(owner.terms(for: row))
        XCTAssertNil(owner.terms(for: row)?.values)
        XCTAssertFalse(owner.canRecord(row))
        await owner.saveTerms(draft, for: report.personal)
        DailyLabelingStore14562.shared.reset()
        XCTAssertNil(owner.terms(for: row))
        await owner.saveTerms(draft, for: row)
    }

    func testOnlyChangedSettingsBlockOtherEditsAndAllPaymentsUntilDiscardOrSave() async throws {
        var first = try progress(receipt: revision()).helpers[0]
        var other = try progress(receipt: revision()).helpers[0]
        first.termsEditor = try offer(revision: revision())
        other.termsEditor = try offer(revision: revision())
        let report = LabelReviewProgress(personal: try progress().personal, helpers: [first, other])
        var receipts = [String]()
        var revisions = [String]()
        let owner = LabelProgressModel(owner: true, read: { report }, record: { request in
            receipts.append(request.settlementId)
            return .init(status: "ok")
        }, saveDraft: { request in
            revisions.append(request.revision)
            return .init(status: "ok")
        })
        await owner.refresh()
        let original = LabelTermsValues()
        owner.updateTerms(original, for: first)
        XCTAssertTrue(owner.canRecord(other))
        XCTAssertTrue(owner.canEdit(other))
        let values = generatedValues()
        var partial = values
        partial.dailyCap = ""
        owner.updateTerms(partial, for: first)
        XCTAssertTrue(owner.hasEdits)
        XCTAssertTrue(owner.canEdit(first))
        XCTAssertFalse(owner.canEdit(other))
        XCTAssertFalse(owner.canRecord(first))
        XCTAssertFalse(owner.canRecord(other))
        owner.updateTerms(values, for: other)
        await owner.saveTerms(values, for: other)
        await owner.recordPaid(other)
        XCTAssertTrue(receipts.isEmpty && revisions.isEmpty)
        XCTAssertTrue(owner.edits(for: first) == partial)
        XCTAssertNil(owner.edits(for: other))
        owner.updateTerms(original, for: first)
        XCTAssertFalse(owner.hasEdits)
        owner.updateTerms(values, for: first)
        owner.discardEdits()
        XCTAssertNil(owner.edits(for: first))
        XCTAssertTrue(owner.canRecord(other))
        await owner.recordPaid(other)
        XCTAssertTrue(receipts.count == 1 && receipts.first == other.settlementId)
        owner.updateTerms(values, for: other)
        await owner.saveTerms(values, for: other)
        XCTAssertTrue(revisions.count == 1 && revisions.first == other.termsEditor?.revision)
        XCTAssertFalse(owner.hasEdits)
        XCTAssertTrue(owner.canEdit(first))
    }

    func testInMemoryEditFollowsItsRevisionThroughRefreshButNeverAnotherOfferOrSession() async throws {
        let original = try termsReport(revision: revision())
        let first = original.helpers[0]
        let other = try termsReport(revision: revision()).helpers[0]
        var next = original
        var offline = false
        let owner = LabelProgressModel(owner: true, read: {
            if offline { throw URLError(.notConnectedToInternet) }
            return next
        })
        await owner.refresh()
        let values = generatedValues()
        owner.updateTerms(values, for: first)
        offline = true
        await owner.refresh()
        XCTAssertNil(owner.data)
        XCTAssertNil(owner.edits(for: first))
        offline = false
        next = .init(personal: original.personal, helpers: [other, first])
        await owner.refresh()
        XCTAssertTrue(owner.edits(for: first) == values)
        XCTAssertNil(owner.edits(for: other))
        next = .init(personal: original.personal, helpers: [other])
        await owner.refresh()
        XCTAssertFalse(owner.hasEdits)
        XCTAssertTrue(owner.message?.contains("not saved") == true)
        XCTAssertNil(owner.edits(for: other))
        owner.updateTerms(values, for: other)
        XCTAssertTrue(owner.hasEdits)
        DailyLabelingStore14562.shared.reset()
        XCTAssertFalse(owner.hasEdits)
        XCTAssertNil(owner.edits(for: other))
        XCTAssertFalse(owner.canEdit(other))
    }

    func testTermsRejectMalformedOffersAndValidateExactDecimals() throws {
        let token = revision()
        for invalid in ["", String(token.dropLast()), token + token, String(repeating: "F", count: token.count)] {
            XCTAssertNil(try offer(revision: invalid).revision)
        }
        let missing: LabelTermsOffer = try decoded(["revision": token])
        XCTAssertNil(missing.revision)
        XCTAssertNil(try offer(revision: token, values: [:] as [String: String]).revision)
        XCTAssertNil(try offer(revision: token, values: ["rate": false]).revision)
        var draft = generatedValues()
        XCTAssertNil(draft.validationMessage)
        let integer = draft.minimumMultiplier
        draft.maximumMultiplier = integer
        XCTAssertNil(draft.validationMessage)
        let extended = integer + "." + integer + integer + integer + integer + integer + integer + integer + integer + integer
        draft.maximumMultiplier = extended
        draft.minimumMultiplier = extended + integer
        XCTAssertNotNil(draft.validationMessage)
        draft.minimumMultiplier = extended
        XCTAssertNil(draft.validationMessage)
        for malformed in ["", "0" + integer, "+" + integer, "-" + integer, integer + "e" + integer, integer + ".", integer + "\n", " " + integer] {
            draft.rate = malformed
            XCTAssertNotNil(draft.validationMessage)
        }
    }

    func testSavingSettingsSendsOnlyOpaqueRevisionAndValuesAndRefreshes() async throws {
        let token = revision()
        let report = try termsReport(revision: token)
        let draft = generatedValues()
        let row = report.helpers[0]
        var reads = 0
        var saves = 0
        var next = report
        let owner = LabelProgressModel(owner: true, read: { reads += 1; return next }, saveDraft: { request in
            saves += 1
            let encoder = JSONEncoder()
            encoder.keyEncodingStrategy = .convertToSnakeCase
            let body = try XCTUnwrap(JSONSerialization.jsonObject(with: encoder.encode(request)) as? [String: Any])
            XCTAssertEqual(Set(body.keys), ["revision", "values"])
            XCTAssertTrue(body["revision"] as? String == token)
            let fields = try XCTUnwrap(body["values"] as? [String: String])
            XCTAssertEqual(Set(fields.keys), ["rate", "daily_cap", "minimum_multiplier", "maximum_multiplier", "catch_bonus"])
            let reloaded = try self.offer(revision: self.revision(), values: fields)
            XCTAssertTrue(reloaded.values == draft)
            var updated = row
            updated.termsEditor = reloaded
            next = .init(personal: report.personal, helpers: [updated])
            return .init(status: "ok")
        })
        await owner.refresh()
        await owner.saveTerms(LabelTermsValues(), for: row)
        XCTAssertEqual(saves, 0)
        await owner.saveTerms(draft, for: row)
        XCTAssertEqual(saves, 1)
        XCTAssertEqual(reads, 2)
        XCTAssertTrue(owner.terms(for: next.helpers[0])?.values == draft)
        XCTAssertNil(owner.data?.helpers.first?.earnings)
        XCTAssertNil(owner.terms(for: row))
        await owner.saveTerms(draft, for: next.helpers[0])
        XCTAssertEqual(saves, 1)
    }

    func testSettingsConflictRefreshesWithoutRetryOrEchoingResponseBody() async throws {
        let original = try termsReport(revision: revision())
        let updated = try termsReport(revision: revision())
        let draft = generatedValues()
        var saves = 0
        let owner = LabelProgressModel(owner: true, read: { saves == 0 ? original : updated }, saveDraft: { _ in
            saves += 1
            throw APIError.httpError(statusCode: 409, body: draft.rate)
        })
        await owner.refresh()
        owner.updateTerms(draft, for: original.helpers[0])
        await owner.saveTerms(draft, for: original.helpers[0])
        XCTAssertFalse(owner.hasEdits)
        XCTAssertNil(owner.terms(for: original.helpers[0]))
        XCTAssertNotNil(owner.terms(for: updated.helpers[0]))
        XCTAssertTrue(owner.message?.contains("changed") == true)
        XCTAssertFalse(owner.message?.contains(draft.rate) == true)
        await owner.saveTerms(draft, for: original.helpers[0])
        XCTAssertEqual(saves, 1)
    }

    private func detail(_ batchId: String = "label-cu-example", search: Bool = false, played: String? = nil, secondTitle: String = "Snow") throws -> UnifiedBatchDetailResponse14562 {
        func choice(_ value: String) -> [String: String] {
            ["value": value, "label": value, "hint": ""]
        }
        var item: [String: Any] = [
            "item_key": "words", "position": 1, "kind": "assigned_card",
            "prompt": "What would you type?", "card": ["title": "Example forecast"],
            "choices": [choice(search ? "preview" : "typed"), choice("skip")]
        ]
        if let played {
            item["choices"] = ["great", "good", "meh", "bad", "skip"].map(choice)
            item["card"] = ["title": "A made-up past play", "category": "Rodeo", "date_line": played]
        }
        if batchId.hasPrefix("label-triage-") {
            // Older sets can offer Skip alongside ordinary votes at the set level.
            item = [
                "item_key": "forecast", "position": 1, "kind": "keep_fix_drop",
                "prompt": "Worth showing?", "card": ["title": "Example forecast"]
            ]
        }
        let comparison: [String: Any] = [
            "item_key": "match", "position": 2, "kind": "compare_pair",
            "prompt": "Best match?", "choices": ["a", "tie", "b", "neither", "skip"].map(choice),
            "card": [
                "card_a": ["title": "Rain", "label": "A", "layout": "bars"],
                "card_b": ["title": secondTitle, "label": "B", "layout": "rows"]
            ]
        ]
        let fallback: [String: Any] = [
            "item_key": "collection", "position": 3, "kind": "keep_fix_drop",
            "prompt": "Worth showing?", "card": ["title": "Example set"]
        ]
        let batch: [String: Any] = [
            "batch_id": batchId, "title": "Check", "short_label": "Review",
            "surface": "label_compare", "question_kind": "compare_pair",
            "intro": "Check a few examples.", "instructions": [], "examples": [],
            "choices": ["keep", "fix", "drop", "skip"].map(choice),
            "total_items": 3, "already_completed": 0, "items": [item, comparison, fallback]
        ]
        return try decoded(batch)
    }

    func testMissingEarningsAndNoRepeatHistoryAreDistinctFromZero() throws {
        let report = try progress()
        XCTAssertEqual(report.personal.facts.ratio, "2 of 3")
        XCTAssertEqual(report.personal.facts.score, "2 of 3 · 67%")
        XCTAssertNil(report.personal.consistency.ratio)
        XCTAssertNil(report.personal.earnings)
        XCTAssertEqual(report.personal.pending, 2)
        XCTAssertEqual(report.personal.held, 1)
        XCTAssertEqual(report.personal.effects.first?.stage, "proposed")
        XCTAssertEqual(report.helpers.first?.earnings?.paidDate, "None recorded")
        XCTAssertEqual(report.helpers.first?.earnings?.byKind.first?.useful, 1)
    }

    func testPersonalOnlyReadCannotShowHelpersOrRecordPayment() async throws {
        let full = try progress()
        let unexpected = LabelReviewProgress(personal: full.helpers[0], helpers: full.helpers)
        var reads = 0
        let vm = LabelProgressModel(localRead: {
            reads += 1
            return unexpected
        })
        XCTAssertEqual(reads, 0)
        await vm.refresh()
        XCTAssertEqual(reads, 1)
        XCTAssertEqual(vm.data?.helpers, [])
        XCTAssertNil(vm.data?.personal.settlementId)
        XCTAssertEqual(vm.data?.personal.facts.score, full.personal.facts.score)
        XCTAssertFalse(vm.canRecord(unexpected.personal))
        await vm.recordPaid(unexpected.personal)
        XCTAssertEqual(reads, 1)
    }

    func testDismissingLocalProgressDropsEvenALateRead() async throws {
        let snapshot = try progress()
        var pending: CheckedContinuation<LabelReviewProgress, Never>?
        let model = LabelProgressModel(localRead: {
            await withCheckedContinuation { pending = $0 }
        })
        let reading = Task { await model.refresh() }
        while pending == nil { await Task.yield() }
        model.dismissLocalProgress()
        pending?.resume(returning: snapshot)
        await reading.value
        XCTAssertFalse(model.loading)
        XCTAssertNil(model.data)
        XCTAssertNil(model.message)
    }

    func testProgressSeparatesMissingChecksMissesAndProposals() throws {
        let own = try progress().personal
        XCTAssertEqual(LabelProgressPanel.summary(own), "2 of 3 fact checks right · 2 pending")
        let empty = try windowReport(NSNull(), right: 0, total: 0).personal
        XCTAssertEqual(LabelProgressPanel.summary(empty), "No assigned checks scored yet · 3 pending")
        XCTAssertEqual(own.facts.misses, "1 miss on checked facts.")
        XCTAssertNil(own.consistency.misses)
        XCTAssertEqual(own.reviewLine, "0 verified · 1 awaiting verification")
        XCTAssertTrue(own.verified.isEmpty)
        XCTAssertEqual(LabelReviewProgress.Count(correct: 0, total: 2).misses, "2 misses on checked facts.")
        XCTAssertNil(LabelReviewProgress.Count(correct: 2, total: 2).misses)
        XCTAssertNil(LabelReviewProgress.Count(correct: 3, total: 2).misses)
    }

    private func windowReport(_ windows: Any, right: Int = 15, total: Int = 20) throws -> LabelReviewProgress {
        let personal: [String: Any] = [
            "label": "You", "facts": ["correct": right, "total": total],
            "consistency": ["correct": 1, "total": 2], "held": 0, "pending": 3,
            "effects": [], "fact_windows": windows
        ]
        return try decoded(["personal": personal, "helpers": []])
    }

    func testCompletedFactGroupsSurviveLocalProjectionAndUseOnlyCheckedFacts() async throws {
        let sample = try windowReport(["recent": 9, "previous": 6], right: 17, total: 25)
        let model = LabelProgressModel(localRead: { sample })
        await model.refresh()
        XCTAssertEqual(model.data?.personal.factComparison, "Most recent 9 of 10 · Previous 6 of 10")
        XCTAssertEqual(model.data?.personal.facts.ratio, "17 of 25")
        let edge = try windowReport(["recent": 0, "previous": 10], right: 10)
        XCTAssertEqual(edge.personal.factComparison, "Most recent 0 of 10 · Previous 10 of 10")
    }

    func testMissingOrMalformedComparisonLeavesOrdinaryProgressAvailable() throws {
        XCTAssertNil(try progress().personal.factComparison)
        let invalid: [Any] = [
            NSNull(), "unavailable", [9, 6], ["recent": 9], ["previous": 6],
            ["recent": 9, "previous": "6"] as [String: Any],
            ["recent": 9, "previous": NSNull()] as [String: Any],
            ["recent": true, "previous": 6] as [String: Any],
            ["recent": 9.5, "previous": 6], ["recent": 11, "previous": 4],
            ["recent": -1, "previous": 6]
        ]
        for value in invalid {
            let report = try windowReport(value)
            XCTAssertTrue(report.personal.isValid)
            XCTAssertNil(report.personal.factComparison)
            XCTAssertEqual(report.personal.facts.ratio, "15 of 20")
            XCTAssertEqual(report.personal.pending, 3)
        }
    }

    func testFactGroupsMustFitLifetimeRightsAndMisses() throws {
        let groups = ["recent": 7, "previous": 8]
        for (right, total) in [(15, 19), (14, 21), (17, 21)] {
            let row = try windowReport(groups, right: right, total: total).personal
            XCTAssertTrue(row.isValid)
            XCTAssertNil(row.factComparison)
        }
    }

    private func trialReport(_ value: Any) throws -> LabelReviewProgress {
        let row: [String: Any] = [
            "label": "You", "facts": ["correct": 15, "total": 20],
            "fact_windows": ["recent": 9, "previous": 6],
            "consistency": ["correct": 1, "total": 2], "pending": 2, "held": 0,
            "effects": [], "trial_counts": value
        ]
        return try decoded(["personal": row, "helpers": [row]])
    }

    func testOnlyAnOwnerCanDisplayOfflineCountsEvenIfIncludedInTheResponse() async throws {
        let report = try trialReport(["kept": 1, "discarded": 2, "waiting": 0, "excluded": 3])
        for owner in [false, true] {
            let model = LabelProgressModel(owner: owner, read: { report })
            await model.refresh()
            XCTAssertEqual(model.trialCounts != nil, owner)
            XCTAssertEqual(model.data?.personal.facts.correct, report.personal.facts.correct)
        }
    }

    func testOfflineCountsSurvivePersonalProjectionWithoutHelpers() async throws {
        let report = try trialReport(["kept": 1, "discarded": 2, "waiting": 0, "excluded": 3])
        let model = LabelProgressModel(localRead: { report })
        await model.refresh()
        let personal = try XCTUnwrap(model.data?.personal)
        XCTAssertEqual(model.data?.helpers, [])
        XCTAssertNil(personal.settlementId)
        XCTAssertEqual(personal.trialCounts?.values, .init(kept: 1, discarded: 2, waiting: 0, excluded: 3))
        XCTAssertEqual(personal.factComparison, "Most recent 9 of 10 · Previous 6 of 10")
    }

    func testOfflineCountsAreOptionalAndMustBeCompleteAndNonnegative() throws {
        XCTAssertNil(try progress().personal.trialCounts)
        let blank = ["kept": 0, "discarded": 0, "waiting": 0, "excluded": 0]
        var invalid: [Any] = [NSNull(), "unavailable", blank, [1, 2, 3, 4]]
        for key in blank.keys {
            var valid = blank
            valid[key] = 1
            XCTAssertNotNil(try trialReport(valid).personal.trialCounts?.values)
            for value: Any? in [nil, NSNull(), true, -1, "1", 1.5] {
                var row: [String: Any] = ["kept": 1, "discarded": 2, "waiting": 3, "excluded": 4]
                row[key] = value
                invalid.append(row)
            }
        }
        for value in invalid {
            let personal = try trialReport(value).personal
            XCTAssertTrue(personal.isValid)
            XCTAssertNil(personal.trialCounts?.values)
            XCTAssertEqual(personal.facts.ratio, "15 of 20")
            XCTAssertNotNil(personal.factComparison)
        }
    }

    func testSincePaymentNeedsValidDate() throws {
        let prior = try XCTUnwrap(progress().helpers.first?.earnings)
        XCTAssertFalse(prior.hasRecordedPayment)
        func balance(_ date: String) -> LabelReviewProgress.Earnings {
            .init(today: prior.today, week: prior.week, allTime: prior.allTime,
                  sincePayment: prior.sincePayment, unpaid: prior.unpaid,
                  lastPaidAt: date, byKind: prior.byKind)
        }
        for date in ["unknown", "0", "2038-02-31T12:00:00Z", "2038-02-08T00:00:00"] {
            XCTAssertFalse(balance(date).isValid)
        }
        XCTAssertTrue(balance("2038-02-08T01:30:00.123456+00:00").isValid)
        let paid = balance("2038-02-08T01:30:00Z")
        XCTAssertTrue(paid.isValid)
        XCTAssertTrue(paid.hasRecordedPayment)
    }

    func testInvalidLedgerNeverAllowsConfirmation() async throws {
        let invalid = try progress(invalid: true)
        let model = LabelProgressModel(owner: true, read: { invalid })
        await model.refresh()
        XCTAssertNil(model.data)
        XCTAssertFalse(model.canRecord(invalid.helpers[0]))
    }

    func testMismatchedUnpaidOrLifetimeBalanceCannotBeConfirmed() async throws {
        for field in ["since_payment", "all_time"] {
            let report = try progress(mismatch: field)
            let helper = try XCTUnwrap(report.helpers.first)
            let model = LabelProgressModel(owner: true, read: { report }, record: { _ in
                XCTFail("An inconsistent balance must never be submitted")
                throw URLError(.unsupportedURL)
            })
            await model.refresh()
            XCTAssertNil(model.data)
            XCTAssertFalse(model.canRecord(helper))
            await model.recordPaid(helper)
        }
    }

    func testReviewerNeverSeesOrConfirmsAnotherBalance() async throws {
        let response = try progress()
        let vm = LabelProgressModel(owner: false, read: { response }, record: { _ in
            XCTFail("Only the owner can record a payment")
            throw URLError(.badServerResponse)
        })
        await vm.refresh()
        XCTAssertEqual(vm.data?.helpers, [])
        await vm.recordPaid(response.helpers[0])
        XCTAssertFalse(vm.canRecord(response.helpers[0]))
    }

    func testStalePaymentConfirmationRefreshesAndDoesNotRetry() async throws {
        let before = try progress()
        let after = try progress(receipt: "changed")
        var calls = 0
        let vm = LabelProgressModel(owner: true, read: { calls == 0 ? before : after }, record: { request in
            calls += 1
            XCTAssertEqual(request.settlementId, before.helpers.first?.settlementId)
            throw APIError.httpError(statusCode: 409, body: nil)
        })
        await vm.refresh()
        XCTAssertFalse(vm.canRecord(before.personal))
        XCTAssertTrue(vm.canRecord(before.helpers[0]))
        await vm.recordPaid(before.helpers[0])
        XCTAssertEqual(vm.data, after)
        XCTAssertTrue(vm.message?.contains("changed") == true)
        await vm.recordPaid(before.helpers[0])
        XCTAssertEqual(calls, 1)
    }

    func testConfirmedPaymentRefreshesFromServer() async throws {
        let initial = try progress(receipt: revision())
        let untouched = try XCTUnwrap(initial.helpers.first)
        let earnings = try XCTUnwrap(progress().helpers.first?.earnings)
        let receipt = revision()
        let cleared = LabelReviewProgress.Amount(cents: .zero)
        let paid = LabelReviewProgress.Earnings(
            today: earnings.today, week: earnings.week, allTime: earnings.allTime,
            sincePayment: cleared, unpaid: cleared, lastPaidAt: "2038-02-08T01:30:00Z", byKind: earnings.byKind
        )
        func row(_ balance: LabelReviewProgress.Earnings, label: String = "You", id: String? = nil) -> LabelReviewProgress.Summary {
            .init(label: label, facts: initial.personal.facts, consistency: initial.personal.consistency,
                  pending: 0, held: 0, effects: [], earnings: balance, settlementId: id, factWindows: nil, trialCounts: nil)
        }
        let selected = row(earnings, label: "Reviewer", id: receipt)
        let settled = row(paid, label: selected.label)
        let before = LabelReviewProgress(personal: initial.personal, helpers: [untouched, selected])
        let after = LabelReviewProgress(personal: initial.personal, helpers: [untouched, settled])
        var sent: LabelSettlementRequest?
        let owner = LabelProgressModel(owner: true, read: { sent == nil ? before : after }, record: { request in
            XCTAssertEqual(request.settlementId, receipt)
            sent = request
            return LabelSettlementResponse(status: "ok")
        })
        let helper = LabelProgressModel(owner: false, read: {
            LabelReviewProgress(personal: row(sent == nil ? earnings : paid), helpers: [])
        })
        await owner.refresh()
        await helper.refresh()
        XCTAssertEqual(helper.data?.personal.earnings, earnings)
        XCTAssertTrue(owner.canRecord(selected))
        await owner.recordPaid(selected)
        XCTAssertEqual(owner.data, after)
        XCTAssertTrue(owner.canRecord(untouched))
        XCTAssertFalse(owner.canRecord(selected))
        XCTAssertFalse(owner.canRecord(settled))
        await helper.refresh()
        let balance = try XCTUnwrap(helper.data?.personal.earnings)
        XCTAssertEqual(balance, owner.data?.helpers.last?.earnings)
        XCTAssertEqual(balance.unpaid, cleared)
        XCTAssertEqual(balance.sincePayment, cleared)
        XCTAssertEqual(balance.allTime, earnings.allTime)
        XCTAssertTrue(balance.hasRecordedPayment)
        XCTAssertEqual(helper.data?.helpers, [])
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        let body = try JSONSerialization.jsonObject(with: encoder.encode(XCTUnwrap(sent))) as? [String: String]
        XCTAssertEqual(body, ["settlement_id": receipt])
    }

    func testProgressReadFailureRemovesStaleAmounts() async throws {
        let before = try progress()
        var failing = false
        let vm = LabelProgressModel(owner: true, read: {
            if failing { throw URLError(.notConnectedToInternet) }
            return before
        })
        await vm.refresh()
        XCTAssertTrue(vm.canRecord(before.helpers[0]))
        failing = true
        await vm.refresh()
        XCTAssertNil(vm.data)
        XCTAssertFalse(vm.canRecord(before.helpers[0]))
        XCTAssertNotNil(vm.message)
    }

    func testClockPausesAndCapsPerCard() {
        var timer = LabelAnswerClock()
        timer.setActive(true, at: 1)
        timer.setActive(false, at: 3)
        timer.setActive(true, at: 70)
        XCTAssertEqual(timer.milliseconds(at: 71), 3_000)
        XCTAssertEqual(timer.milliseconds(at: 150), 60_000)
    }

    func testLegacyTypedOffAndMixedChoicesChangeWithItem() async throws {
        let batch = try detail()
        let vm = DailyLabelingViewModel14562(preloadedDetail: batch)
        XCTAssertTrue(vm.legacyTextTask)
        XCTAssertEqual(vm.activeChoices.map(\.value), ["skip"])
        let submit = LabelChoiceSpec14562(value: "typed", label: "", hint: "")
        vm.noteText = "Snow next week"
        XCTAssertFalse(vm.canSubmit(submit))
        await vm.submit(choice: submit)
        XCTAssertEqual(vm.savedAnswers, 0)
        await vm.submit(choice: vm.activeChoices[0])
        XCTAssertEqual(vm.savedAnswers, 1)
        XCTAssertEqual(vm.noteText, "")
        XCTAssertEqual(vm.currentItem?.card.cardA?.layout, "bars")
        XCTAssertEqual(vm.activeChoices.map(\.value), ["a", "tie", "b", "neither", "skip"])
        XCTAssertFalse(vm.canSubmit(submit))
        await vm.submit(choice: vm.activeChoices[3])
        XCTAssertEqual(vm.activeChoices, batch.choices)
    }

    func testBlankSecondCardCannotReceiveAnAnswer() async throws {
        let batch = try detail(secondTitle: "<empty>\u{200b}<missing>")
        let model = DailyLabelingViewModel14562(preloadedDetail: batch)
        let skip = try XCTUnwrap(model.activeChoices.first)
        await model.submit(choice: skip)
        XCTAssertEqual(model.currentItem?.position, 2)
        let pick = try XCTUnwrap(model.currentItem?.choices?.first)
        XCTAssertTrue(model.activeChoices.isEmpty)
        XCTAssertFalse(model.canSubmit(pick))
        await model.submit(choice: pick)
        XCTAssertEqual(model.savedAnswers, 1)
        XCTAssertEqual(model.currentItem?.position, 2)
    }

    func testInboxComparisonNeverSendsNotes() async throws {
        let batch = try detail()
        var outgoing: [UnifiedLabelAnswerRequest14562] = []
        let vm = DailyLabelingViewModel14562(
            fetchBatchDetailHandler: { _ in batch },
            submitAnswerHandler: { answer in
                outgoing.append(answer)
                return self.saved(answer)
            }
        )
        try await vm.selectBatch(batch.batchId)
        await vm.submit(choice: vm.activeChoices[0])
        vm.noteText = "Private draft"
        await vm.submit(choice: vm.activeChoices[0])
        XCTAssertEqual(outgoing.map(\.answer), ["skip", "a"])
        XCTAssertTrue(outgoing.allSatisfy { $0.note == nil && $0.previewReceipt == nil })
    }

    func testSkipNeverSendsDraftAndAllRealSetsSendElapsedTime() async throws {
        for (id, answer) in [("label-cu-test", "skip"), ("label-triage-v1", "skip"), ("label-triage-v1", "drop")] {
            let batch = try detail(id)
            var request: UnifiedLabelAnswerRequest14562?
            let vm = DailyLabelingViewModel14562(fetchBatchDetailHandler: { _ in batch }, submitAnswerHandler: { input in
                request = input
                throw URLError(.badServerResponse)
            })
            try await vm.selectBatch(id)
            vm.noteText = "Draft"
            let choice = try XCTUnwrap(vm.activeChoices.first { $0.value == answer })
            await vm.submit(choice: choice)
            let sent = try XCTUnwrap(request)
            let encoder = JSONEncoder()
            encoder.keyEncodingStrategy = .convertToSnakeCase
            let body = try XCTUnwrap(JSONSerialization.jsonObject(with: encoder.encode(sent)) as? [String: Any])
            XCTAssertEqual(sent.answer, answer)
            XCTAssertNotNil(body["elapsed_ms"])
            if answer == "skip" {
                XCTAssertNil(body["note"])
            } else {
                XCTAssertEqual(sent.note, "Draft")
            }
            XCTAssertEqual(vm.remainingCount, batch.totalItems)
            XCTAssertEqual(vm.savedAnswers, 0)
        }
    }

    func testRealCardThatHitsLimitPublishesWarningWithTheNextCard() async throws {
        let batch = try detail("label-triage-v1")
        let amount = LabelReviewProgress.Amount(cents: UUID().uuidString.utf8.reduce(0) { $0 + Int($1) })
        let detail = LabelEarningDetail(sincePayment: amount, ready: .init(cents: .zero), counted: 1,
                                        checksCorrect: 0, checksTotal: 0, accuracyApplies: false,
                                        pendingCatches: 1, limitReached: true, provisional: true, unpaidAnswers: 0)
        let model = DailyLabelingViewModel14562(fetchBatchDetailHandler: { _ in batch }, submitAnswerHandler: { req in
            var response = self.saved(req)
            response.earningDetail = detail
            return response
        })
        try await model.selectBatch(batch.batchId)
        let first = model.currentItem
        XCTAssertNil(model.answerEarnings)
        await model.submit(choice: model.activeChoices[0])
        XCTAssertNotEqual(model.currentItem, first)
        XCTAssertTrue(model.answerEarnings?.limitNotice?.contains("without pay") == true)
    }

    func testUnverifiedAnswerNeverAdvancesOrErasesText() async throws {
        let batch = try detail()
        let model = DailyLabelingViewModel14562(
            fetchBatchDetailHandler: { _ in batch },
            submitAnswerHandler: { input in
                UnifiedLabelAnswerResponse14562(
                    status: "ok", batchId: input.batchId, surface: batch.surface,
                    itemKey: input.itemKey, position: input.position, answer: "unverified",
                    grader: "reviewer", expert: false, checkFeedback: nil, checkScore: nil, dailyStreak: nil
                )
            }
        )
        try await model.selectBatch(batch.batchId)
        model.noteText = "Example"
        await model.submit(choice: model.activeChoices[0])
        XCTAssertEqual(model.savedAnswers, 0)
        XCTAssertEqual(model.currentItem, batch.items[0])
        XCTAssertEqual(model.noteText, "Example")
        XCTAssertTrue(model.errorMessage?.contains("refresh") == true)
    }

    func testConflictKeepsDraftOnlyAlongsideItsPrompt() async throws {
        let model = DailyLabelingViewModel14562(
            fetchBatchDetailHandler: { id in try self.detail(id) },
            submitAnswerHandler: { _ in throw APIError.httpError(statusCode: 409, body: nil) }
        )
        try await model.selectBatch("label-cu-open")
        model.noteText = "Example"
        await model.submit(choice: model.activeChoices[0])
        XCTAssertTrue(model.errorMessage?.contains("refresh") == true)
        try await model.selectBatch("label-cu-open")
        XCTAssertEqual(model.noteText, "Example")
        try await model.selectBatch("label-cu-updated")
        XCTAssertEqual(model.noteText, "")
    }

    func testSignOutDropsLateBatchList() async {
        var reset: (() -> Void)?
        let store = DailyLabelingStore14562 {
            reset?()
            return UnifiedBatchListResponse14562(
                grader: nil, allowedCategories: nil, dailyStreak: 4, flaggedResolvedCount: nil,
                flaggedResolvedMessage: "Old update", dailyStatusMessage: nil, batches: []
            )
        }
        reset = { [weak store] in store?.reset() }
        await store.refreshIfListedLabeler(true)
        XCTAssertEqual(store.dailyStreak, 0)
        XCTAssertNil(store.flaggedResolvedMessage)
    }

    private func searchModel(
        preview: @escaping (LabelSearchRequest) async throws -> LabelSearchPreview,
        answer: @escaping (UnifiedLabelAnswerRequest14562) async throws -> UnifiedLabelAnswerResponse14562 = { _ in
            XCTFail("Unexpected verdict")
            throw URLError(.badServerResponse)
        }
    ) async throws -> DailyLabelingViewModel14562 {
        let model = DailyLabelingViewModel14562(
            searchHandlers: .init(preview: preview, answer: answer),
            fetchBatchDetailHandler: { try self.detail($0, search: true) },
            submitAnswerHandler: { _ in
                XCTFail("A search verdict must never use the ordinary answer transport")
                throw URLError(.badServerResponse)
            }
        )
        try await model.selectBatch("label-cu-local")
        return model
    }

    private func result(_ req: LabelSearchRequest, title: String? = "Example result") -> LabelSearchPreview {
        .init(batchId: req.batchId, itemKey: req.itemKey, position: req.position,
              receipt: String(repeating: "b", count: 64), firstTitle: title)
    }

    private func saved(_ req: UnifiedLabelAnswerRequest14562) -> UnifiedLabelAnswerResponse14562 {
        .init(status: "ok", batchId: req.batchId, surface: "label_compare", itemKey: req.itemKey,
              position: req.position, answer: req.answer, grader: "reviewer", expert: false,
              checkFeedback: nil, checkScore: nil, dailyStreak: nil)
    }

    func testOwnWordsBeforeResultAndOnlyReceiptWithVerdict() async throws {
        var queries: [LabelSearchRequest] = []
        var verdicts: [UnifiedLabelAnswerRequest14562] = []
        let model = try await searchModel(preview: {
            queries.append($0)
            return self.result($0)
        }, answer: {
            verdicts.append($0)
            return self.saved($0)
        })
        XCTAssertEqual(model.activeChoices.map(\.value), ["skip"])
        for invalid in [" ", " x ", String(repeating: "x", count: 151)] {
            model.editSearch(invalid)
            await model.previewSearch()
        }
        await model.submit(choice: .init(value: "fits", label: "", hint: ""))
        XCTAssertTrue(queries.isEmpty)
        XCTAssertTrue(verdicts.isEmpty)
        for size in [2, 150] {
            model.editSearch(" " + String(repeating: "x", count: size) + " ")
            XCTAssertTrue(model.canPreviewSearch)
        }
        model.editSearch("  snow tomorrow  ")
        await model.previewSearch()
        model.editSearch("different")
        await model.previewSearch()
        XCTAssertEqual(queries.count, 1)
        XCTAssertEqual(model.searchText, "snow tomorrow")
        XCTAssertEqual(model.activeChoices.map(\.value), ["fits", "nothing", "miss", "skip"])
        model.noteText = "No note here"
        await model.submit(choice: model.activeChoices[0])
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        let query = try XCTUnwrap(JSONSerialization.jsonObject(with: encoder.encode(XCTUnwrap(queries.first))) as? [String: Any])
        XCTAssertEqual(Set(query.keys), ["batch_id", "item_key", "position", "query"])
        XCTAssertEqual(query["query"] as? String, "snow tomorrow")
        let verdict = try XCTUnwrap(JSONSerialization.jsonObject(with: encoder.encode(XCTUnwrap(verdicts.first))) as? [String: Any])
        XCTAssertEqual(verdict["answer"] as? String, "fits")
        XCTAssertEqual(verdict["preview_receipt"] as? String, modelReceipt)
        XCTAssertNotNil(verdict["elapsed_ms"])
        XCTAssertNil(verdict["note"])
        XCTAssertNil(verdict["query"])
        XCTAssertEqual(model.savedAnswers, 1)
        XCTAssertEqual(model.sessionTally, "1 saved")
        XCTAssertNil(model.searchPreview)
        XCTAssertEqual(model.searchText, "")
        XCTAssertFalse(model.isSearchTask)
    }

    private var modelReceipt: String { String(repeating: "b", count: 64) }

    func testEmptyPreviewCannotFitAndSkipSendsNeitherQueryNorReceipt() async throws {
        for reveal in [true, false] {
            let model = try await searchModel(preview: {
                self.result($0, title: nil)
            }, answer: {
                XCTAssertEqual($0.answer, "skip")
                XCTAssertNil($0.previewReceipt)
                XCTAssertNil($0.note)
                return self.saved($0)
            })
            model.editSearch("rain next week")
            if reveal {
                await model.previewSearch()
                XCTAssertEqual(model.activeChoices.map(\.value), ["nothing", "miss", "skip"])
                XCTAssertEqual(model.activeChoices[1].label, "I expected a result")
            }
            await model.submit(choice: .init(value: "fits", label: "", hint: ""))
            XCTAssertEqual(model.savedAnswers, 0)
            await model.submit(choice: try XCTUnwrap(model.activeChoices.last))
            XCTAssertEqual(model.savedAnswers, 1)
            XCTAssertEqual(model.sessionTally, "0 saved · 1 skipped")
            XCTAssertEqual(model.searchText, "")
        }
    }

    func testInvalidPreviewNeverRevealsOrUnlocksVerdicts() async throws {
        let valid: [String: Any] = [
            "batch_id": "label-cu-local", "item_key": "words", "position": 1,
            "receipt": modelReceipt, "first_title": NSNull()
        ]
        for (key, wrong) in [
            ("batch_id", "wrong" as Any?), ("item_key", "wrong"), ("position", 2),
            ("receipt", "invalid"), ("receipt", modelReceipt.uppercased()),
            ("first_title", "    "), ("first_title", nil),
            ("first_title", "\u{200b}"), ("first_title", "<hidden> <missing>"), ("first_title", "...")
        ] {
            var payload = valid
            payload[key] = wrong
            let model = try await searchModel(preview: { _ in try self.decoded(payload) })
            model.editSearch("rain tomorrow")
            await model.previewSearch()
            XCTAssertNil(model.searchPreview)
            XCTAssertEqual(model.activeChoices.map(\.value), ["skip"])
            XCTAssertTrue(model.canPreviewSearch)
            XCTAssertNotNil(model.errorMessage)
        }
        let empty: LabelSearchPreview = try decoded(valid)
        XCTAssertNil(empty.firstTitle)
    }

    func testExpiredPreviewMustBeRecheckedAndNoAutomaticRetry() async throws {
        var calls = 0
        let model = try await searchModel(preview: { self.result($0) }, answer: { _ in
            calls += 1
            if calls == 1 { throw URLError(.notConnectedToInternet) }
            throw APIError.httpError(statusCode: 409, body: nil)
        })
        model.editSearch("snow tomorrow")
        await model.previewSearch()
        let choice = model.activeChoices[0]
        await model.submit(choice: choice)
        XCTAssertEqual(calls, 1)
        XCTAssertFalse(model.canEditSearch)
        XCTAssertEqual(model.searchPreview?.receipt, modelReceipt)
        await model.submit(choice: choice)
        XCTAssertNil(model.searchPreview)
        XCTAssertTrue(model.canPreviewSearch)
        XCTAssertTrue(model.errorMessage?.contains("expired") == true)
        await model.submit(choice: choice)
        XCTAssertEqual(calls, 2)
    }

    func testLateSearchDoesNotCrossSkipSetOrAccount() async throws {
        for action in ["skip", "switch", "reset"] {
            var change: (() async throws -> Void)?
            let model = try await searchModel(preview: {
                try await change?()
                return self.result($0)
            }, answer: { self.saved($0) })
            change = { [weak model] in
                let vm = try XCTUnwrap(model)
                XCTAssertFalse(vm.canPreviewSearch)
                switch action {
                case "skip": await vm.submit(choice: try XCTUnwrap(vm.activeChoices.last))
                case "switch": try await vm.selectBatch("label-cu-other")
                default: DailyLabelingStore14562.shared.reset()
                }
            }
            model.editSearch("weather tomorrow")
            await model.previewSearch()
            XCTAssertEqual(model.searchText, "")
            XCTAssertNil(model.searchPreview)
            XCTAssertFalse(model.isPreviewing)
        }
    }

    func testLocalInboxOnlySelectsCUAndDoesNotChangeSharedBadge() async throws {
        let ids = ["label-triage-daily-example", "label-cu-example"]
        let summaries = ids.map {
            UnifiedBatchSummaryOption14562(
                batchId: $0, surface: "label_compare", questionKind: "compare_pair",
                title: "Review", shortLabel: "Review", intro: "", exampleCount: 0,
                totalItems: 3, completedCount: 0
            )
        }
        let store = DailyLabelingStore14562.shared
        let original = store.batches
        let model = DailyLabelingViewModel14562(
            searchHandlers: .init(preview: { self.result($0) }, answer: { self.saved($0) }),
            fetchBatchesHandler: {
                UnifiedBatchListResponse14562(
                    grader: nil, allowedCategories: nil, dailyStreak: nil, flaggedResolvedCount: nil,
                    flaggedResolvedMessage: nil, dailyStatusMessage: nil, batches: summaries
                )
            },
            fetchBatchDetailHandler: { try self.detail($0, search: true) }
        )
        await model.load(preferredBatchId: ids[0])
        XCTAssertEqual(model.batches.map(\.batchId), [ids[1]])
        XCTAssertEqual(model.selectedBatchId, ids[1])
        await model.submit(choice: try XCTUnwrap(model.activeChoices.last))
        XCTAssertEqual(model.savedAnswers, 1)
        XCTAssertEqual(store.batches, original)
    }

    func testOrdinaryInboxCannotSendLocalPreviewOrSearchAnswer() async throws {
        let batch = try detail(search: true)
        let model = DailyLabelingViewModel14562(preloadedDetail: batch)
        XCTAssertTrue(model.isSearchTask)
        model.editSearch("weather tomorrow")
        XCTAssertFalse(model.canPreviewSearch)
        await model.previewSearch()
        await model.submit(choice: try XCTUnwrap(model.activeChoices.last))
        XCTAssertEqual(model.searchText, "")
        XCTAssertNil(model.searchPreview)
        XCTAssertEqual(model.savedAnswers, 0)
    }

    func testPastCardChoicesAndReasonsUseLoopbackOnly() async throws {
        var answers: [UnifiedLabelAnswerRequest14562] = []
        for key in ["great", "good", "meh", "bad", "skip"] {
            let vm = DailyLabelingViewModel14562(
                searchHandlers: .init(preview: { _ in throw URLError(.badServerResponse) },
                                      answer: { req in answers.append(req); return self.saved(req) }),
                fetchBatchDetailHandler: { try self.detail($0, played: "2024-05-01") },
                submitAnswerHandler: { _ in XCTFail("Wrong transport"); throw URLError(.badServerResponse) },
                pacificDayProvider: { "2024-05-02" }
            )
            try await vm.selectBatch("label-cu-played")
            XCTAssertTrue(vm.availablePlay)
            XCTAssertEqual(vm.activeChoices.map(\.value), ["great", "good", "meh", "bad", "skip"])
            let pick = try XCTUnwrap(vm.activeChoices.first { $0.value == key })
            await vm.submit(choice: pick, playedReason: "other")
            XCTAssertEqual(vm.savedAnswers, 0)
            vm.requestReason(pick)
            XCTAssertEqual(vm.pendingRating != nil, ["meh", "bad"].contains(key))
            vm.changeRating()
            XCTAssertNil(vm.pendingRating)
            vm.requestReason(pick)
            vm.noteText = "Private"
            await vm.submit(choice: pick, playedReason: key == "bad" ? "too_hard" : nil)
            XCTAssertEqual(vm.savedAnswers, 1)
            XCTAssertNil(vm.pendingRating)
            XCTAssertNil(answers.last?.note)
            XCTAssertEqual(answers.last?.playedReason, key == "bad" ? "too_hard" : nil)
        }
        XCTAssertEqual(answers.map(\.answer), ["great", "good", "meh", "bad", "skip"])
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        let data = try encoder.encode(answers[3])
        XCTAssertTrue(String(decoding: data, as: UTF8.self).contains("played_reason"))
    }

    func testPlayedCardRequiresLocalHistoryAndPastDay() async throws {
        for day in ["2024-05-02", "2024-05-03", "2024-02-31", ""] {
            let vm = DailyLabelingViewModel14562(
                searchHandlers: .init(preview: { _ in throw URLError(.badServerResponse) },
                                      answer: { _ in throw URLError(.badServerResponse) }),
                fetchBatchDetailHandler: { try self.detail($0, played: day) },
                pacificDayProvider: { "2024-05-02" }
            )
            try await vm.selectBatch("label-cu-played")
            XCTAssertTrue(vm.isPlayedTask)
            XCTAssertFalse(vm.availablePlay)
            XCTAssertTrue(vm.activeChoices.isEmpty)
        }
        let offline = DailyLabelingViewModel14562(preloadedDetail: try detail(played: "2024-05-01"))
        XCTAssertTrue(offline.isPlayedTask)
        XCTAssertFalse(offline.availablePlay)
        XCTAssertTrue(offline.activeChoices.isEmpty)
    }
}
