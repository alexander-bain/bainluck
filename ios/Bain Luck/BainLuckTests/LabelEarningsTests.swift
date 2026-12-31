import Foundation
import SwiftUI
import Vision
import XCTest
@testable import Bain_Luck

@MainActor
final class LabelEarningsTests: XCTestCase {
    private func decode<T: Decodable>(_ object: Any) throws -> T {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(T.self, from: JSONSerialization.data(withJSONObject: object))
    }

    private func wire<T: Encodable>(_ value: T) throws -> [String: Any] {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        return try XCTUnwrap(JSONSerialization.jsonObject(with: encoder.encode(value)) as? [String: Any])
    }

    private func token() -> String {
        (UUID().uuidString + UUID().uuidString).replacingOccurrences(of: "-", with: "").lowercased()
    }

    private func units() -> Int { UUID().uuidString.utf8.reduce(0) { $0 + Int($1) } }

    private func example() -> LabelPlan {
        let digits = String(units())
        let low = String(digits.prefix(1))
        let high = String(digits.prefix(2))
        let day = Date(timeIntervalSinceReferenceDate: TimeInterval(units())).formatted(.iso8601.year().month().day())
        return LabelPlan(rates: ["triage": digits + "." + digits, "compare": digits],
                         dailyCap: nil, catchBonus: String(units()), minimumChecks: digits, recentChecks: digits,
                         zeroPercent: low, fullPercent: high, startDay: day)
    }

    private func report(ready: Bool = true, values: LabelPlan? = nil) throws -> LabelReviewProgress {
        let sample = example()
        let closed = ready ? units() : .zero
        let estimated = closed + units()
        let count = ["correct": units().isMultiple(of: 2) ? 1 : 0, "total": 1]
        let detail: [String: Any] = [
            "since_payment": ["cents": estimated], "ready": ["cents": closed],
            "counted": units(), "checks_correct": 1, "checks_total": 2, "accuracy_applies": true,
            "pending_catches": 1, "limit_reached": true, "provisional": true, "unpaid_answers": 1
        ]
        let row: [String: Any] = [
            "label": "Reviewer", "facts": count, "consistency": count, "pending": 0, "held": 0,
            "effects": [], "earning_detail": detail, "settlement_id": token(),
            "hourly": [["kind": "Review", "per_hour": ["cents": units()]], ["kind": "Compare", "per_hour": NSNull()]],
            "catches": [["receipt": token(), "kind": "Review", "day": sample.startDay,
                         "note": "The map shows the wrong river.", "answer": "fix"]],
            "terms_editor": ["revision": token(), "values": NSNull()]
        ]
        let stored: Any
        if let values { stored = try wire(values) } else { stored = NSNull() }
        let editor: [String: Any] = ["revision": token(),
            "kinds": [["key": "triage", "label": "Review"], ["key": "compare", "label": "Compare"]],
            "values": stored]
        return try decode(["personal": row, "helpers": [row], "plan_editor": editor])
    }

    func testOnlyOwnerGetsOneEditorAndOnlyChangedSharedSettingsCanBeSaved() async throws {
        let report = try report()
        let offer = try XCTUnwrap(report.planEditor)
        let row = try XCTUnwrap(report.helpers.first)
        let plan = example()
        let other = try self.report(values: plan)
        var submitted: LabelPlanRequest?
        let model = LabelProgressModel(owner: true, read: { submitted == nil ? report : other }, saveShared: { req in
            submitted = req
            return .init(status: "ok")
        })
        await model.refresh()
        XCTAssertEqual(model.sharedPlan, offer)
        XCTAssertNil(model.data?.personal.catches)
        XCTAssertNil(model.data?.personal.hourly)
        XCTAssertNil(model.data?.personal.settlementId)
        XCTAssertTrue(model.values(for: offer) == LabelPlan())
        await model.savePlan(offer)
        XCTAssertNil(submitted)
        model.editPlan(plan, for: offer)
        XCTAssertTrue(model.hasEdits)
        XCTAssertFalse(model.canRecord(row))
        await model.savePlan(offer)
        XCTAssertFalse(model.hasEdits)
        let request = try wire(XCTUnwrap(submitted))
        XCTAssertEqual(Set(request.keys), ["revision", "values"])
        XCTAssertTrue(request["revision"] as? String == offer.revision)
        let sent = try XCTUnwrap(request["values"] as? [String: Any])
        XCTAssertEqual(Set(sent.keys), ["rates", "daily_cap", "catch_bonus", "minimum_checks", "recent_checks",
                                       "zero_percent", "full_percent", "start_day"])
        XCTAssertTrue(sent["daily_cap"] is NSNull)
        XCTAssertTrue(sent["rates"] as? [String: String] == plan.rates)
        XCTAssertTrue(model.sharedPlan?.values == plan)
        model.editPlan(example(), for: offer)
        XCTAssertFalse(model.hasEdits)
    }

    func testHelperOrPracticeCannotReadPrivateSettingsNotesOrMakeWrites() async throws {
        let full = try report()
        let row = try XCTUnwrap(full.helpers.first)
        let item = try XCTUnwrap(row.catches?.first)
        let offer = try XCTUnwrap(full.planEditor)
        let helper = LabelProgressModel(owner: false, read: { full }, saveShared: { _ in
            XCTFail("No settings write")
            throw URLError(.unsupportedURL)
        }, confirmCatch: { _ in
            XCTFail("No catch write")
            throw URLError(.unsupportedURL)
        })
        for model in [helper, LabelProgressModel(localRead: { full })] {
            await model.refresh()
            XCTAssertNil(model.sharedPlan)
            XCTAssertNil(model.data?.planEditor)
            XCTAssertNil(model.data?.personal.catches)
            XCTAssertNil(model.data?.personal.hourly)
            XCTAssertTrue(model.data?.helpers.isEmpty == true)
            model.editPlan(example(), for: offer)
            XCTAssertFalse(model.hasEdits)
            await model.savePlan(offer)
            await model.markCatch(item, for: row)
            XCTAssertFalse(model.canConfirm(item, for: row))
            XCTAssertFalse(model.canRecord(row))
        }
    }

    func testPlanValidationRequiresEveryKindExactPercentOrderWholeCountsAndCalendarDay() throws {
        let offer = try XCTUnwrap(report().planEditor)
        var plan = example()
        XCTAssertNil(plan.validationMessage(for: offer.kinds))
        plan.dailyCap = String(units())
        XCTAssertNil(plan.validationMessage(for: offer.kinds))
        plan.dailyCap = "-" + String(units())
        XCTAssertNotNil(plan.validationMessage(for: offer.kinds))
        plan = example()
        plan.rates.removeValue(forKey: "compare")
        XCTAssertNotNil(plan.validationMessage(for: offer.kinds))
        plan = example()
        plan.rates["unexpected"] = plan.catchBonus
        XCTAssertNotNil(plan.validationMessage(for: offer.kinds))
        plan = example()
        plan.recentChecks += "." + String(units())
        XCTAssertNotNil(plan.validationMessage(for: offer.kinds))
        plan = example()
        plan.minimumChecks = ""
        XCTAssertNotNil(plan.validationMessage(for: offer.kinds))
        plan = example()
        plan.fullPercent = plan.zeroPercent
        XCTAssertNotNil(plan.validationMessage(for: offer.kinds))
        plan.fullPercent = String(units())
        XCTAssertNotNil(plan.validationMessage(for: offer.kinds))
        plan = example()
        plan.rates["triage"] = String(repeating: String(units()), count: 4)
        XCTAssertNotNil(plan.validationMessage(for: offer.kinds))
        plan = example()
        plan.minimumChecks = String(repeating: String(units()), count: 4)
        XCTAssertNotNil(plan.validationMessage(for: offer.kinds))
        plan = example()
        plan.zeroPercent += "." + String(repeating: String(units()), count: 6)
        plan.fullPercent = plan.zeroPercent + String(units())
        XCTAssertNil(plan.validationMessage(for: offer.kinds))
        plan.fullPercent += String(repeating: String(units()), count: 2)
        XCTAssertNotNil(plan.validationMessage(for: offer.kinds))
        plan = example()
        plan.startDay += "T"
        XCTAssertNotNil(plan.validationMessage(for: offer.kinds))
    }

    func testStaleSettingsRefreshAndDoNotEchoValuesOrRetry() async throws {
        let old = try report()
        let fresh = try report()
        let plan = example()
        let offer = try XCTUnwrap(old.planEditor)
        var writes = 0
        let model = LabelProgressModel(owner: true, read: { writes == 0 ? old : fresh }, saveShared: { _ in
            writes += 1
            throw APIError.httpError(statusCode: 409, body: plan.catchBonus)
        })
        await model.refresh()
        model.editPlan(plan, for: offer)
        await model.savePlan(offer)
        await model.savePlan(offer)
        XCTAssertEqual(writes, 1)
        XCTAssertTrue(model.sharedPlan == fresh.planEditor)
        XCTAssertFalse(model.hasEdits)
        XCTAssertFalse(model.message?.contains(plan.catchBonus) == true)
    }

    func testClosedDaysOnlyAndOnlyTheCurrentSettlementReceipt() async throws {
        let before = try report()
        let after = try report(ready: false)
        let row = try XCTUnwrap(before.helpers.first)
        let item = try XCTUnwrap(row.earningDetail)
        XCTAssertTrue(item.provisional && item.ready.cents < item.sincePayment.cents)
        XCTAssertTrue(row.payable == item.ready)
        var calls = [LabelSettlementRequest]()
        let model = LabelProgressModel(owner: true, read: { calls.isEmpty ? before : after }, record: {
            calls.append($0)
            return .init(status: "ok")
        })
        await model.refresh()
        XCTAssertTrue(model.canRecord(row))
        await model.recordPaid(row)
        XCTAssertFalse(model.canRecord(row))
        let stillOpen = try XCTUnwrap(model.data?.helpers.first)
        XCTAssertTrue((stillOpen.earningDetail?.sincePayment.cents ?? .zero) > .zero)
        XCTAssertFalse(model.canRecord(stillOpen))
        await model.recordPaid(stillOpen)
        XCTAssertEqual(calls.count, 1)
        let payload = try wire(XCTUnwrap(calls.first))
        XCTAssertEqual(Set(payload.keys), ["settlement_id"])
        XCTAssertTrue(payload["settlement_id"] as? String == row.settlementId)
    }

    func testGoodCatchUsesOnlyReceiptAndRefreshesOnce() async throws {
        let before = try report()
        let after = try report()
        let row = try XCTUnwrap(before.helpers.first)
        let item = try XCTUnwrap(row.catches?.first)
        var calls = [LabelCatchRequest]()
        let model = LabelProgressModel(owner: true, read: { calls.isEmpty ? before : after }, confirmCatch: {
            calls.append($0)
            return .init(status: "ok")
        })
        await model.refresh()
        XCTAssertNotNil(row.hourly?.first?.perHour)
        XCTAssertNil(row.hourly?.last?.perHour)
        XCTAssertTrue(model.canConfirm(item, for: row))
        await model.markCatch(item, for: row)
        await model.markCatch(item, for: row)
        XCTAssertEqual(calls.count, 1)
        let payload = try wire(XCTUnwrap(calls.first))
        XCTAssertEqual(Set(payload.keys), ["receipt"])
        XCTAssertTrue(payload["receipt"] as? String == item.receipt)
        XCTAssertFalse(model.canConfirm(item, for: row))
    }

    func testMissingRateReceiptExplainsTheSaveSeparatelyFromTheDailyLimit() throws {
        var fields = try wire(XCTUnwrap(report().helpers.first?.earningDetail))
        XCTAssertNil(fields["missing_rate"])
        fields["missing_rate"] = true
        fields["limit_reached"] = false
        let notice: LabelEarningDetail = try decode(fields)
        XCTAssertTrue(notice.valid)
        XCTAssertEqual(notice.limitNotice, "Saved without pay. No rate for this kind of card.")
        fields["limit_reached"] = true
        let both: LabelEarningDetail = try decode(fields)
        XCTAssertTrue(both.limitNotice?.contains("Daily limit reached") == true)
        XCTAssertTrue(both.limitNotice?.contains("No rate") == true)
    }

    func testOnlyChangedSettingsBlockOtherEditsAndAllPaymentsUntilDiscardOrSave() async throws {
        var response = try report()
        let model = LabelProgressModel(owner: true, read: { response })
        await model.refresh()
        let offer = try XCTUnwrap(model.sharedPlan)
        let row = try XCTUnwrap(response.helpers.first)
        let note = try XCTUnwrap(row.catches?.first)
        XCTAssertTrue(model.canRecord(row))
        XCTAssertTrue(model.canConfirm(note, for: row))
        model.editPlan(example(), for: offer)
        await model.refresh()
        XCTAssertTrue(model.hasEdits)
        XCTAssertFalse(model.canRecord(row))
        XCTAssertFalse(model.canConfirm(note, for: row))
        model.discardEdits()
        XCTAssertTrue(model.canRecord(row))
        model.editPlan(example(), for: offer)
        response = try report()
        await model.refresh()
        XCTAssertFalse(model.hasEdits)
        XCTAssertFalse(model.canRecord(row))
        XCTAssertNotEqual(model.sharedPlan, offer)
    }

    func testReviewUsesTheChoiceAndCalendarDay() throws {
        let note = try XCTUnwrap(report().helpers.first?.catches?.first)
        XCTAssertEqual(note.reviewHeading, "Review · Fix · " + (try XCTUnwrap(LabelDisplay.calendarDay(note.day))))
        let drop = LabelCatch(receipt: token(), kind: note.kind, day: note.day, note: note.note, answer: "drop")
        XCTAssertTrue(drop.reviewHeading?.contains(" · Drop · ") == true)
        XCTAssertNil(LabelCatch(receipt: token(), kind: note.kind, day: "invalid", note: note.note, answer: "drop").reviewHeading)
    }

    func testLimitAndEstimateAppearAtPhoneWidth() throws {
        let row = try XCTUnwrap(report().helpers.first)
        let item = try XCTUnwrap(row.earningDetail)
        XCTAssertNotNil(item.limitNotice)
        XCTAssertEqual(item.catchLine, "One note waiting for review")
        try LabelAssignedSetTests.capture("earnings-compact") {
            LabelEarningStrip(detail: item, legacy: nil, loading: false, compact: true)
        }
        try LabelAssignedSetTests.capture("earnings-limit") {
            LabelEarningStrip(detail: item, legacy: nil, loading: false)
            Divider()
            LabelEarningsBreakdown(detail: item)
        }
        try LabelAssignedSetTests.capture("earnings-settings") {
            LabelPlanForm(values: .constant(LabelPlan()), kinds: [], configured: false, changed: false, discard: {}, save: {})
        }
    }

    func testHelperDisplayNameAndNavigationTitleRules() {
        XCTAssertEqual(LabelProgressPanel.displayHelperName("Maya Lin · 1428"), "Maya Lin")
        XCTAssertEqual(LabelProgressPanel.displayHelperName("Devon Park · 9"), "Devon Park")
        XCTAssertEqual(LabelProgressPanel.displayHelperName("Reviewer 1042"), "Helper")
        XCTAssertEqual(LabelProgressPanel.displayHelperName("Maya Lin"), "Maya Lin")
        XCTAssertEqual(LabelProgressPanel.displayHelperName("Team 2027"), "Team 2027")
        XCTAssertEqual(LabelProgressPanel.displayHelperName("Maya · 2026 Review"), "Maya · 2026 Review")

        XCTAssertEqual(LabelProgressPanel.navigationTitle(owner: true, local: false), "Helper progress")
        XCTAssertEqual(LabelProgressPanel.navigationTitle(owner: false, local: false), "Your progress")
        XCTAssertEqual(LabelProgressPanel.navigationTitle(owner: false, local: true), "Practice progress")
    }

    func testOwnerProgressSingleBannerNoNumericIdsAndRatesFormPolish() async throws {
        let kinds = [
            LabelPlanOffer.Kind(key: "triage", label: "Discover review"),
            LabelPlanOffer.Kind(key: "compare", label: "Compare pair")
        ]
        let editor: [String: Any] = [
            "revision": token(),
            "kinds": [["key": "triage", "label": "Discover review"], ["key": "compare", "label": "Compare pair"]],
            "values": NSNull()
        ]
        let h1: [String: Any] = ["label": "Maya Lin · 1428", "facts": ["correct": 18, "total": 20], "consistency": ["correct": 9, "total": 10], "pending": 3, "held": 0, "effects": []]
        let h2: [String: Any] = ["label": "Devon Park · 1903", "facts": ["correct": 14, "total": 15], "consistency": ["correct": 4, "total": 5], "pending": 1, "held": 0, "effects": []]
        let snap: LabelReviewProgress = try decode(["personal": h1, "helpers": [h1, h2], "plan_editor": editor])
        let model = LabelProgressModel(owner: true, read: { snap })
        await model.refresh()

        func renderAndOCR<V: View>(_ view: V, name: String?, height: CGFloat) throws -> [String] {
            let bounds = CGRect(x: 0, y: 0, width: 390, height: height)
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            let win = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
            win.frame = bounds
            win.overrideUserInterfaceStyle = .light
            let hc = UIHostingController(
                rootView: view
                    .environment(\.colorScheme, .light)
                    .environment(\.scenePhase, .active)
                    .frame(width: 390, height: height)
            )
            hc.view.frame = bounds
            win.rootViewController = hc
            win.makeKeyAndVisible()
            RunLoop.main.run(until: Date().addingTimeInterval(0.35))
            hc.view.layoutIfNeeded()
            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2.0
            let img = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
                hc.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
            }
            if let name,
               let dir = ProcessInfo.processInfo.environment["SLICE1_17021_RENDER_DIR"],
               !dir.isEmpty,
               let data = img.pngData() {
                try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
                try? data.write(to: URL(fileURLWithPath: dir).appendingPathComponent(name))
            }
            win.isHidden = true
            win.rootViewController = nil
            guard let cg = img.cgImage else { return [] }
            let req = VNRecognizeTextRequest()
            req.recognitionLevel = .accurate
            req.recognitionLanguages = ["en-US"]
            let handler = VNImageRequestHandler(cgImage: cg, options: [:])
            try handler.perform([req])
            return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
        }

        let progressStrings = try renderAndOCR(
            LabelProgressDetails(owner: true, local: false, model: model),
            name: "label-progress-after-390.png",
            height: 980
        )
        let joinedProgress = progressStrings.joined(separator: " | ")
        XCTAssertTrue(joinedProgress.contains("Helper progress"), "Owner title must be Helper progress: \(joinedProgress)")
        XCTAssertTrue(joinedProgress.contains("Set rates below to start tracking"), "Single unconfigured banner missing: \(joinedProgress)")
        XCTAssertFalse(joinedProgress.contains("Earnings are unavailable."), "Must not repeat Earnings are unavailable inside helper cards: \(joinedProgress)")
        XCTAssertTrue(joinedProgress.contains("Maya Lin"), "Display name missing: \(joinedProgress)")
        XCTAssertTrue(joinedProgress.contains("Devon Park"), "Second display name missing: \(joinedProgress)")
        XCTAssertFalse(joinedProgress.contains("1428"), "Raw user ID 1428 leaked: \(joinedProgress)")
        XCTAssertFalse(joinedProgress.contains("1903"), "Raw user ID 1903 leaked: \(joinedProgress)")

        let ratesStrings = try renderAndOCR(
            NavigationStack {
                Form {
                    Section("Shared settings") {
                        LabelPlanForm(
                            values: .constant(LabelPlan()),
                            kinds: kinds,
                            configured: false,
                            changed: false,
                            initiallyExpanded: true,
                            discard: {},
                            save: {}
                        )
                    }
                }
            },
            name: "label-rates-after-390.png",
            height: 1680
        )
        let joinedRates = ratesStrings.joined(separator: " | ")
        XCTAssertTrue(joinedRates.contains("$"), "Currency prefix $ missing: \(joinedRates)")
        XCTAssertTrue(joinedRates.contains("0.05") || joinedRates.contains("25.00"), "Numeric placeholder missing: \(joinedRates)")
        XCTAssertTrue(joinedRates.contains("Save for everyone"), "Save button missing: \(joinedRates)")
    }

    func testUseTextFallsBackToTheWorkAndRespectsSuppliedWording() {
        let supplied = "Your notes help us improve maps."
        XCTAssertEqual(LabelDisplay.useSentence(supplied, surface: "", kind: ""), supplied)
        XCTAssertTrue(LabelDisplay.useSentence(nil, surface: "triage", kind: "keep_fix_drop").contains("Discover"))
        XCTAssertTrue(LabelDisplay.useSentence("<hidden>", surface: "", kind: "claim_truth").contains("facts"))
        XCTAssertTrue(LabelDisplay.useSentence(nil, surface: "", kind: "compare_pair").contains("clearer"))
    }
}
