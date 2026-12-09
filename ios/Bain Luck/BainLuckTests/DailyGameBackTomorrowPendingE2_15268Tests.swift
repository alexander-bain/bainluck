import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
#if canImport(Vision)
import Vision
#endif
import XCTest
@testable import Bain_Luck

@MainActor
final class DailyGameBackTomorrowPendingE2_15268Tests: XCTestCase {

    private func makeDefaults() -> (UserDefaults, String) {
        let suite = "DailyGameE2_15268.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return (defaults, suite)
    }

    private func makeEdition() throws -> DailyGameEdition12619 {
        let json = """
        {
          "day": "2026-12-04",
          "today_day": "2026-12-04",
          "is_today": true,
          "edition_code": "4M",
          "frozen_at": "2026-12-04T14:00:00Z",
          "pack": {
            "id": "2026-12-04",
            "code": "4M",
            "asOf": "Fri Dec 4, 6:00 AM PT",
            "perRound": 5,
            "steps": [
              {"name": "Easy", "how": "Above or below 50%? Which is more likely? One tap each."},
              {"name": "Medium", "how": "Pick one of four."},
              {"name": "Hard", "how": "Slide to the number. Closest wins."}
            ],
            "coinTaps": [0, 1, 0, 1, 0, 2, 1, 0, 3, 1],
            "topics": ["Civic", "Science", "Odd stuff"],
            "cards": [
              {"id":"e1","kind":"side","flavor":"side","ours":false,"topic":"Civic","emoji":"⛴️","extras":["🌊","🌉"],"prompt":"Northline Ferry opens a winter pier route","short":"Northline Ferry winter route","context":"Regional transit schedule.","answer":24},
              {"id":"e2","kind":"versus","flavor":"versus","ours":true,"topic":"Science","emoji":"🔭","prompt":"Which happens first?","short":"Comet or launch","context":"Sky calendar.","options":[{"label":"Comet brightens past magnitude 4","short":"Comet mag 4","emoji":"☄️","percent":31},{"label":"Moon orbiter reaches polar track","short":"Moon orbiter","emoji":"🛰️","percent":62}]},
              {"id":"e3","kind":"side","flavor":"side","ours":false,"topic":"Odd stuff","emoji":"❄️","extras":["🏔️","🌲"],"prompt":"Early thaw on Cedar Pass before March","short":"Cedar Pass thaw","context":"Mountain snowpack reading.","answer":12},
              {"id":"e4","kind":"versus","flavor":"versus","ours":true,"topic":"Civic","emoji":"🚋","prompt":"Which hits milestone first?","short":"Rail or bridge","context":"Public works timeline.","options":[{"label":"East rail opens south spur","short":"East rail","emoji":"🚆","percent":70},{"label":"Harbor span repaint finishes","short":"Harbor span","emoji":"🎨","percent":18}]},
              {"id":"e5","kind":"side","flavor":"side","ours":false,"topic":"Science","emoji":"🌧️","extras":["☁️","🌡️"],"prompt":"Coast buoy tops wave height mark","short":"Coast buoy mark","context":"Offshore weather record.","answer":74},

              {"id":"m1","kind":"four","flavor":"four","ours":false,"topic":"Civic","emoji":"🏛️","extras":["📜","⚖️"],"prompt":"Civic charter measure passes cleanly","short":"Charter measure","context":"Local ballot projections.","answer":15,"options":[7,15,28,42]},
              {"id":"m2","kind":"leader","flavor":"leader","ours":false,"topic":"Odd stuff","emoji":"⛵","prompt":"Pick the Pacific regatta leader","short":"Regatta leader","context":"Wind forecast rankings.","independent":false,"options":[{"label":"Silver Tern","short":"Silver Tern","emoji":"🕊️","percent":32},{"label":"Harbor Fox","short":"Harbor Fox","emoji":"🦊","percent":26},{"label":"North Gale","short":"North Gale","emoji":"🌬️","percent":18},{"label":"Bay Wren","short":"Bay Wren","emoji":"🐦","percent":11}]},
              {"id":"m3","kind":"four","flavor":"four","ours":false,"topic":"Science","emoji":"🛰️","extras":["🚀","🌕"],"prompt":"Orbital payload deploys on window one","short":"Orbital deploy","context":"Scheduled manifest.","answer":68,"options":[35,51,68,84]},
              {"id":"m4","kind":"leader","flavor":"leader","ours":false,"topic":"Civic","emoji":"🎭","prompt":"Highest-attended winter festival night","short":"Festival night","context":"Ticket pace.","independent":false,"options":[{"label":"Friday","short":"Friday","emoji":"⭐","percent":41},{"label":"Saturday","short":"Saturday","emoji":"🌙","percent":24},{"label":"Sunday","short":"Sunday","emoji":"🎆","percent":19},{"label":"Thursday","short":"Thursday","emoji":"🎵","percent":10}]},
              {"id":"m5","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"🌫️","extras":["🌡️","🏙️"],"prompt":"Dense fog advisory issued twice","short":"Fog advisory","context":"Bay climatology.","answer":21,"options":[9,21,36,52]},

              {"id":"h1","kind":"chance","flavor":"straight","ours":false,"topic":"Science","emoji":"🔋","extras":["⚡","☀️"],"prompt":"Grid solar hits new monthly peak","short":"Grid solar peak","context":"Clear-sky outlook.","answer":64},
              {"id":"h2","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"🚗","extras":["🔌","🛣️"],"prompt":"Electric bus share tops 12%","short":"Bus EV share","context":"Fleet delivery pace.","answer":38},
              {"id":"h3","kind":"chance","flavor":"straight","ours":false,"topic":"Civic","emoji":"📚","extras":["🏛️","📖"],"prompt":"Central library tops 1M loans","short":"Library 1M loans","context":"Annual circulation.","answer":73},
              {"id":"h4","kind":"chance","flavor":"straight","ours":false,"topic":"Science","emoji":"🌲","extras":["🦌","💧"],"prompt":"Reservoir fills above 75% by April","short":"Reservoir fill","context":"Watershed tracking.","answer":77},
              {"id":"h5","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"🌧️","extras":["☔","🌁"],"prompt":"Measurable rain recorded Friday","short":"Friday rain","context":"Coast 48h outlook.","answer":81}
            ]
          }
        }
        """
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(json.utf8))
    }

    private let completeAnswers: [Int?] = [0, 1, 0, 1, 0, 15, 32, 68, 41, 21, 64, 38, 73, 77, 81]

    func testDecodeReturnForecastActivityResponseRequiresRecordedTrue() throws {
        let notRecorded = Data(#"{"recorded":false,"predicted_pct":77}"#.utf8)
        let decodedFalse = try APIClient.decodeReturnForecastActivityResponse15268(from: notRecorded)
        XCTAssertFalse(decodedFalse.recorded)
        XCTAssertFalse(decodedFalse.isNotApplicable)
        XCTAssertEqual(decodedFalse.predictedPct, 77)

        let returningPlayerNoOp = Data(#"{"recorded":false,"day":"2026-12-04","stage":"signal_update"}"#.utf8)
        let decodedReturning = try APIClient.decodeReturnForecastActivityResponse15268(from: returningPlayerNoOp)
        XCTAssertFalse(decodedReturning.recorded)
        XCTAssertTrue(decodedReturning.isNotApplicable)

        let missingRecorded = Data(#"{"predicted_pct":77}"#.utf8)
        let decodedMissing = try APIClient.decodeReturnForecastActivityResponse15268(from: missingRecorded)
        XCTAssertFalse(decodedMissing.recorded)
        XCTAssertFalse(decodedMissing.isNotApplicable)

        let recordedOK = Data(#"{"recorded":true,"day":"2026-12-04","stage":"signal_update","predicted_pct":84}"#.utf8)
        let decodedTrue = try APIClient.decodeReturnForecastActivityResponse15268(from: recordedOK)
        XCTAssertTrue(decodedTrue.recorded)
        XCTAssertEqual(decodedTrue.predictedPct, 84)

        let invalidPct = Data(#"{"recorded":true,"predicted_pct":150}"#.utf8)
        let decodedInvalidPct = try APIClient.decodeReturnForecastActivityResponse15268(from: invalidPct)
        XCTAssertTrue(decodedInvalidPct.recorded)
        XCTAssertNil(decodedInvalidPct.predictedPct)
    }

    func testSignedInRecordedFalseKeepsPendingShowsNotSavedAndDoesNotRecordGuestFunnel() async throws {
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let edition = try makeEdition()
        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        var guestRecorded: [DailyGameBackTomorrowChoice12619] = []
        var serverCalls: [(String, DailyGameBackTomorrowChoice12619)] = []

        let vm = DailyGameViewModel12619(
            loader: { edition },
            tracker: tracker,
            signedInBackTomorrowSender: { dayPT, choice in
                await MainActor.run { serverCalls.append((dayPT, choice)) }
                return APIClient.ReturnForecastSelectionResult15268(recorded: false, predictedPct: 80)
            },
            anonymousBackTomorrowRecorder: { choice in
                Task { @MainActor in guestRecorded.append(choice) }
            },
            runClockLoop: false,
            todayDayPT: "2026-12-04"
        )
        vm.seedForTesting(edition, startAtIndex: 14, answers: completeAnswers, phase: .finished)

        vm.selectBackTomorrow(.yes, isSignedIn: true)
        for _ in 0..<30 where vm.backTomorrowSyncState == .saving {
            try await Task.sleep(nanoseconds: 20_000_000)
        }

        XCTAssertEqual(serverCalls.count, 1)
        XCTAssertEqual(vm.backTomorrowChoice, .yes)
        XCTAssertEqual(vm.backTomorrowSyncState, .failed)
        XCTAssertEqual(tracker.loadPendingBackTomorrowChoice(for: "2026-12-04"), .yes)
        XCTAssertTrue(guestRecorded.isEmpty, "Signed-in write failure must NOT fall back to guest local funnel")
        XCTAssertNil(vm.liveReturnForecastPercent)
    }

    func testReturningPlayerRecordedFalseWithDayAndStageClearsPendingWithoutError() async throws {
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let edition = try makeEdition()
        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        var serverCalls = 0
        var guestRecorded: [DailyGameBackTomorrowChoice12619] = []

        let vm = DailyGameViewModel12619(
            loader: { edition },
            tracker: tracker,
            signedInBackTomorrowSender: { _, _ in
                await MainActor.run { serverCalls += 1 }
                let returningPayload = Data(#"{"recorded":false,"day":"2026-12-04","stage":"signal_update"}"#.utf8)
                return try APIClient.decodeReturnForecastActivityResponse15268(from: returningPayload)
            },
            anonymousBackTomorrowRecorder: { choice in
                Task { @MainActor in guestRecorded.append(choice) }
            },
            runClockLoop: false,
            todayDayPT: "2026-12-04"
        )
        vm.seedForTesting(edition, startAtIndex: 14, answers: completeAnswers, phase: .finished)

        vm.selectBackTomorrow(.yes, isSignedIn: true)
        for _ in 0..<30 where vm.backTomorrowSyncState == .saving {
            try await Task.sleep(nanoseconds: 20_000_000)
        }

        XCTAssertEqual(serverCalls, 1)
        XCTAssertEqual(vm.backTomorrowChoice, .yes)
        XCTAssertEqual(vm.backTomorrowSyncState, .saved)
        XCTAssertNil(tracker.loadPendingBackTomorrowChoice(for: "2026-12-04"))
        XCTAssertTrue(guestRecorded.isEmpty)
        XCTAssertNil(vm.liveReturnForecastPercent)

        vm.flushPendingBackTomorrowIfNeeded(isSignedIn: true)
        try await Task.sleep(nanoseconds: 30_000_000)
        XCTAssertEqual(serverCalls, 1, "Terminal returning-player response must not trigger retries")
    }

    func testSignedInNetworkErrorKeepsPendingAndManualRetryClearsOnRecordedTrue() async throws {
        struct OfflineError: Error {}
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let edition = try makeEdition()
        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        final class MockState: @unchecked Sendable {
            private let lock = NSLock()
            var shouldFail = true
            var callCount = 0

            func recordAttemptAndShouldFail() -> Bool {
                lock.lock()
                defer { lock.unlock() }
                callCount += 1
                return shouldFail
            }

            func setShouldFail(_ value: Bool) {
                lock.lock()
                defer { lock.unlock() }
                shouldFail = value
            }

            func totalCalls() -> Int {
                lock.lock()
                defer { lock.unlock() }
                return callCount
            }
        }
        let state = MockState()

        let vm = DailyGameViewModel12619(
            loader: { edition },
            tracker: tracker,
            signedInBackTomorrowSender: { _, _ in
                if state.recordAttemptAndShouldFail() {
                    throw OfflineError()
                }
                return APIClient.ReturnForecastSelectionResult15268(recorded: true, predictedPct: 84)
            },
            anonymousBackTomorrowRecorder: { _ in },
            runClockLoop: false,
            todayDayPT: "2026-12-04"
        )
        vm.seedForTesting(edition, startAtIndex: 14, answers: completeAnswers, phase: .finished)

        vm.selectBackTomorrow(.maybe, isSignedIn: true)
        for _ in 0..<30 where vm.backTomorrowSyncState == .saving {
            try await Task.sleep(nanoseconds: 20_000_000)
        }

        XCTAssertEqual(vm.backTomorrowSyncState, .failed)
        XCTAssertEqual(tracker.loadPendingBackTomorrowChoice(for: "2026-12-04"), .maybe)

        state.setShouldFail(false)
        vm.retryPendingBackTomorrow(isSignedIn: true)
        for _ in 0..<30 where vm.backTomorrowSyncState == .saving {
            try await Task.sleep(nanoseconds: 20_000_000)
        }

        XCTAssertEqual(state.totalCalls(), 2)
        XCTAssertEqual(vm.backTomorrowSyncState, .saved)
        XCTAssertNil(tracker.loadPendingBackTomorrowChoice(for: "2026-12-04"))
        XCTAssertEqual(vm.liveReturnForecastPercent, 84)
    }

    func testPendingChoiceSurvivesRelaunchAndFlushesOnReconnect() async throws {
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let edition = try makeEdition()
        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: "2026-12-04",
                answers: completeAnswers,
                timedOutIndices: []
            )
        )
        tracker.saveBackTomorrowChoice(.no, for: "2026-12-04")
        tracker.savePendingBackTomorrowChoice(.no, for: "2026-12-04")

        var flushedChoices: [DailyGameBackTomorrowChoice12619] = []
        let relaunchedVM = DailyGameViewModel12619(
            loader: { edition },
            tracker: tracker,
            signedInBackTomorrowSender: { _, choice in
                await MainActor.run { flushedChoices.append(choice) }
                return APIClient.ReturnForecastSelectionResult15268(recorded: true, predictedPct: 79)
            },
            anonymousBackTomorrowRecorder: { _ in },
            runClockLoop: false,
            todayDayPT: "2026-12-04"
        )

        await relaunchedVM.load(restoreSavedCompletion: true)
        XCTAssertEqual(relaunchedVM.phase, .finished)
        XCTAssertEqual(relaunchedVM.backTomorrowChoice, .no)
        XCTAssertEqual(relaunchedVM.backTomorrowSyncState, .failed)
        XCTAssertEqual(tracker.loadPendingBackTomorrowChoice(for: "2026-12-04"), .no)

        relaunchedVM.flushPendingBackTomorrowIfNeeded(isSignedIn: true)
        for _ in 0..<30 where relaunchedVM.backTomorrowSyncState == .saving {
            try await Task.sleep(nanoseconds: 20_000_000)
        }

        XCTAssertEqual(flushedChoices, [.no])
        XCTAssertEqual(relaunchedVM.backTomorrowSyncState, .saved)
        XCTAssertNil(tracker.loadPendingBackTomorrowChoice(for: "2026-12-04"))
        XCTAssertEqual(relaunchedVM.liveReturnForecastPercent, 79)
    }

    func testSignedOutChoiceNeverQueuesSignedInPendingState() async throws {
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let edition = try makeEdition()
        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        var signedInCalls = 0
        var guestRecorded: [DailyGameBackTomorrowChoice12619] = []

        let vm = DailyGameViewModel12619(
            loader: { edition },
            tracker: tracker,
            signedInBackTomorrowSender: { _, _ in
                await MainActor.run { signedInCalls += 1 }
                return APIClient.ReturnForecastSelectionResult15268(recorded: true, predictedPct: nil)
            },
            anonymousBackTomorrowRecorder: { choice in
                Task { @MainActor in guestRecorded.append(choice) }
            },
            runClockLoop: false,
            todayDayPT: "2026-12-04"
        )
        vm.seedForTesting(edition, startAtIndex: 14, answers: completeAnswers, phase: .finished)

        vm.selectBackTomorrow(.yes, isSignedIn: false)
        try await Task.sleep(nanoseconds: 40_000_000)

        XCTAssertEqual(signedInCalls, 0)
        XCTAssertEqual(guestRecorded, [.yes])
        XCTAssertNil(tracker.loadPendingBackTomorrowChoice(for: "2026-12-04"))
        XCTAssertEqual(vm.backTomorrowSyncState, .saved)
    }

    #if canImport(UIKit)
    override class func setUp() { super.setUp(); setAutomation(true) }
    override class func tearDown() { setAutomation(false); super.tearDown() }

    private static func setAutomation(_ enabled: Bool) {
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let symbol = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Int32) -> Void
        unsafeBitCast(symbol, to: SetEnabled.self)(enabled ? 1 : 0)
    }

    private func exportDir() -> URL? {
        let env = ProcessInfo.processInfo.environment
        guard let raw = env["BUILDER_C_EXPORT_15268_DIR"] ?? env["TEST_RUNNER_BUILDER_C_EXPORT_15268_DIR"],
              !raw.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: raw, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func firstScrollView(in view: UIView) -> UIScrollView? {
        if let sv = view as? UIScrollView { return sv }
        for sub in view.subviews {
            if let found = firstScrollView(in: sub) { return found }
        }
        return nil
    }

    #if canImport(Vision)
    private func visibleOCRText(in image: UIImage) -> String {
        guard let cg = image.cgImage else { return "" }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .fast
        req.usesLanguageCorrection = false
        try? VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
    }
    #endif

    @MainActor
    private func accessibilityIdentifiers(in root: NSObject) -> Set<String> {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        var queue: [NSObject] = [root]
        var visited: Set<ObjectIdentifier> = [ObjectIdentifier(root)]
        var identifiers: Set<String> = []
        let selector = NSSelectorFromString("accessibilityIdentifier")
        while !queue.isEmpty {
            let current = queue.removeFirst()
            let ident = (current as? UIAccessibilityIdentification)?.accessibilityIdentifier
                ?? (current.responds(to: selector) ? current.value(forKey: "accessibilityIdentifier") as? String : nil)
            if let ident, !ident.isEmpty {
                identifiers.insert(ident)
            }
            for child in DailyGameAXTreeCall227.children(of: current) {
                if visited.insert(ObjectIdentifier(child)).inserted {
                    queue.append(child)
                }
            }
        }
        return identifiers
    }

    private func captureBackTomorrowCard(
        edition: DailyGameEdition12619,
        choice: DailyGameBackTomorrowChoice12619,
        syncState: DailyGameViewModel12619.BackTomorrowSyncState15268,
        dynamicType: DynamicTypeSize = .large,
        scrollMatchTerms: [String]
    ) -> (strings: [String], identifiers: Set<String>, hasSavingElement: Bool, checklistVisible: Bool, confirmationVisible: Bool, ocr: String, image: UIImage) {
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let vm = DailyGameViewModel12619(
            loader: { edition },
            tracker: DailyGameReturnPing12619(defaults: defaults, sender: nil),
            runClockLoop: false,
            todayDayPT: "2026-12-04"
        )
        vm.seedForTesting(
            edition,
            startAtIndex: 14,
            answers: completeAnswers,
            phase: .finished,
            backTomorrowChoice: choice,
            backTomorrowSyncState: syncState
        )
        let groupStore = DailyGameGroupStore12619(defaults: defaults)
        let view = NavigationStack {
            DailyGameView12619(
                vm: vm,
                isSignedIn: true,
                playerName: "Sam",
                groupStore: groupStore
            )
        }
        .environment(\.followManager295A, FollowManager295A(defaults: defaults))
        .environment(\.colorScheme, .light)

        let bounds = CGRect(x: 0, y: 0, width: 390, height: dynamicType.isAccessibilitySize ? 1_100 : 844)
        let host = hostForMeasurement(view, at: dynamicType)
        host.overrideUserInterfaceStyle = UIUserInterfaceStyle.light
        host.view.frame = bounds
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = UIUserInterfaceStyle.light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        let fmt = UIGraphicsImageRendererFormat(for: UITraitCollection(traitsFrom: [
            UITraitCollection(displayScale: 2.0),
            UITraitCollection(userInterfaceStyle: UIUserInterfaceStyle.light)
        ]))
        fmt.opaque = true
        func renderCurrentViewport() -> UIImage {
            UIGraphicsImageRenderer(bounds: window.bounds, format: fmt).image { ctx in
                UIColor.white.setFill()
                ctx.fill(window.bounds)
                if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) {
                    window.layer.render(in: ctx.cgContext)
                }
            }
        }

        var capturedImage = renderCurrentViewport()
        if let sv = firstScrollView(in: host.view), sv.contentSize.height > sv.bounds.height {
            let topInset = sv.adjustedContentInset.top
            let startY = -topInset
            let maxOffset = max(startY, sv.contentSize.height + sv.adjustedContentInset.bottom - sv.bounds.height)
            var y = startY
            var foundImage: UIImage?
            while true {
                let clampedY = min(y, maxOffset)
                sv.setContentOffset(CGPoint(x: 0, y: clampedY), animated: false)
                for _ in 0..<4 {
                    host.view.setNeedsLayout()
                    host.view.layoutIfNeeded()
                    RunLoop.current.run(until: Date().addingTimeInterval(0.02))
                }
                let frameImg = renderCurrentViewport()
                #if canImport(Vision)
                let ocr = visibleOCRText(in: frameImg)
                if scrollMatchTerms.allSatisfy({ ocr.localizedCaseInsensitiveContains($0) }) {
                    foundImage = frameImg
                    break
                }
                #endif
                if clampedY >= maxOffset - 0.5 { break }
                y += 200
            }
            if let foundImage {
                capturedImage = foundImage
            }
        }

        let strings = DailyGameAXTreeCall227.strings(in: host)
        let ids = accessibilityIdentifiers(in: host)
        let hasSaving = ids.contains("dailyGame12619.backTomorrow.saving")
        let checklistVisible = ids.contains("dailyGame12619.backTomorrow.checklistCount")
            || strings.contains(DailyGameCopy12619.backTomorrowChecklistHeading)
        let confirmationVisible = ids.contains("dailyGame12619.backTomorrow.confirmation")
            || strings.contains(DailyGameCopy12619.backTomorrowConfirmation(for: choice))
        let finalOCR: String
        #if canImport(Vision)
        finalOCR = visibleOCRText(in: capturedImage)
        #else
        finalOCR = ""
        #endif
        return (strings, ids, hasSaving, checklistVisible, confirmationVisible, finalOCR, capturedImage)
    }

    func testBackTomorrowSavingStateDrawsSameRowsAsSavedWithoutSavingElement() throws {
        let edition = try makeEdition()

        let yesSaving = captureBackTomorrowCard(
            edition: edition,
            choice: .yes,
            syncState: .saving,
            scrollMatchTerms: ["Back tomorrow", DailyGameCopy12619.backTomorrowChecklistHeading]
        )
        let yesSaved = captureBackTomorrowCard(
            edition: edition,
            choice: .yes,
            syncState: .saved,
            scrollMatchTerms: ["Back tomorrow", DailyGameCopy12619.backTomorrowChecklistHeading]
        )
        XCTAssertTrue(yesSaving.identifiers.contains("dailyGame12619.backTomorrow.yes"), "Expected accessibility identifiers to populate in tree: \(yesSaving.identifiers)")
        XCTAssertFalse(yesSaving.hasSavingElement, "Must not render dailyGame12619.backTomorrow.saving while saving")
        XCTAssertTrue(yesSaving.checklistVisible, "Yes while saving must show the checklist immediately")
        XCTAssertEqual(yesSaving.strings, yesSaved.strings, "Saving after Yes must draw the exact same rows as saved")
        XCTAssertEqual(yesSaving.checklistVisible, yesSaved.checklistVisible)
        #if canImport(Vision)
        XCTAssertTrue(
            yesSaving.ocr.localizedCaseInsensitiveContains(DailyGameCopy12619.backTomorrowChecklistHeading),
            "Rendered checklist missing while saving after Yes: \(yesSaving.ocr)"
        )
        #endif

        let noSaving = captureBackTomorrowCard(
            edition: edition,
            choice: .no,
            syncState: .saving,
            scrollMatchTerms: ["Back tomorrow", DailyGameCopy12619.backTomorrowConfirmation(for: .no)]
        )
        let noSaved = captureBackTomorrowCard(
            edition: edition,
            choice: .no,
            syncState: .saved,
            scrollMatchTerms: ["Back tomorrow", DailyGameCopy12619.backTomorrowConfirmation(for: .no)]
        )
        XCTAssertTrue(noSaving.identifiers.contains("dailyGame12619.backTomorrow.no"), "Expected accessibility identifiers to populate in tree: \(noSaving.identifiers)")
        XCTAssertFalse(noSaving.hasSavingElement, "Must not render dailyGame12619.backTomorrow.saving while saving")
        XCTAssertTrue(noSaving.confirmationVisible, "No while saving must show the confirmation line immediately")
        XCTAssertEqual(noSaving.strings, noSaved.strings, "Saving after No must draw the exact same confirmation row as saved")
        #if canImport(Vision)
        XCTAssertTrue(
            noSaving.ocr.localizedCaseInsensitiveContains(DailyGameCopy12619.backTomorrowConfirmation(for: .no)),
            "Rendered confirmation line missing while saving after No: \(noSaving.ocr)"
        )
        #endif
    }

    func testBackTomorrowFailedStateRendersCall248NotSavedCopyAt390ptAndAX5() throws {
        let edition = try makeEdition()

        for (dynamicType, fileName) in [
            (DynamicTypeSize.large, "15268-back-tomorrow-not-saved-390.png"),
            (DynamicTypeSize.accessibility5, "15268-back-tomorrow-not-saved-ax5-390.png"),
        ] {
            let captured = captureBackTomorrowCard(
                edition: edition,
                choice: .yes,
                syncState: .failed,
                dynamicType: dynamicType,
                scrollMatchTerms: ["Back tomorrow", "Not saved"]
            )
            let strings = captured.strings.joined(separator: " | ")
            XCTAssertFalse(captured.hasSavingElement)
            XCTAssertTrue(
                strings.contains(DailyGameCopy12619.backTomorrowPrompt),
                "Missing Back tomorrow? prompt: \(strings)"
            )
            XCTAssertTrue(
                strings.contains(DailyGameCopy12619.cardRatingNotSaved),
                "Expected Call 248 'Not saved. Tap again.' when pending save fails: \(strings)"
            )
            XCTAssertFalse(
                strings.contains(DailyGameCopy12619.backTomorrowConfirmation(for: .yes)),
                "Must not claim Saved when Back tomorrow sync failed: \(strings)"
            )
            #if canImport(Vision)
            XCTAssertTrue(
                captured.ocr.localizedCaseInsensitiveContains("Not saved"),
                "Rendered viewport missing 'Not saved. Tap again.': \(captured.ocr)"
            )
            #endif

            if let dir = exportDir(), let data = captured.image.pngData() {
                try data.write(to: dir.appendingPathComponent(fileName))
            }
        }
    }
    #endif
}
