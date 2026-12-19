import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

@MainActor
final class DailyGameSlice1Postgame12619Tests: XCTestCase {

    private func repoRoot(filePath: StaticString = #filePath) -> URL {
        URL(fileURLWithPath: "\(filePath)")
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
    }

    private func makeFixtureJSON(
        returnForecastLine: String = "",
        includeFollowTargets: Bool = true
    ) -> String {
        let targetsE1 = includeFollowTargets
            ? #","follow_targets":[{"market_id":101,"short":"Sharks playoffs","topic":"Sports"},{"market_id":102,"short":"Fed rate cut","topic":"Economics"}]"#
            : ""
        let targetsE2 = includeFollowTargets
            ? #","follow_targets":[{"market_id":101,"short":"Sharks playoffs","topic":"Sports"},{"market_id":103,"short":"Oscars Best Picture","topic":"Stars"},{"market_id":104,"short":"NYC snow","topic":"Odd stuff"},{"market_id":0,"short":"Invalid Zero","topic":"Odd stuff"}]"#
            : ""
        return """
        {
          "day": "2026-12-04",
          "today_day": "2026-12-04",
          "is_today": true,
          "edition_code": "4M",
          "frozen_at": "2026-12-04T14:00:00Z"\(returnForecastLine),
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
            "topics": ["Sports", "Stars", "Odd stuff"],
            "cards": [
              {"id":"e1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"🦈","extras":["🏒","🥅"],"prompt":"The San Jose Sharks make the playoffs this season","short":"Sharks make the playoffs","context":"Sixteen of 32 teams qualify.","answer":24\(targetsE1)},
              {"id":"e2","kind":"versus","flavor":"versus","ours":true,"topic":"Sports","emoji":"🌉","prompt":"Which is more likely?","short":"49ers or Warriors","context":"NFC title game vs NBA playoffs.","options":[{"label":"49ers reach NFC Championship","short":"49ers","emoji":"🏈","percent":31},{"label":"Warriors make the playoffs","short":"Warriors","emoji":"🏀","percent":62}]\(targetsE2)},
              {"id":"e3","kind":"side","flavor":"side","ours":false,"topic":"Odd stuff","emoji":"📱","extras":["🍎","📦"],"prompt":"Apple releases plain iPhone 18 by February","short":"iPhone 18 by Feb","context":"Usually released in September.","answer":12},
              {"id":"e4","kind":"versus","flavor":"versus","ours":true,"topic":"Stars","emoji":"🎬","prompt":"Which happens first?","short":"Film A vs Film B","context":"Box office totals.","options":[{"label":"Film A tops $100M","short":"Film A","emoji":"🍿","percent":70},{"label":"Film B wins Best Picture","short":"Film B","emoji":"🏆","percent":18}]},
              {"id":"e5","kind":"side","flavor":"side","ours":false,"topic":"Stars","emoji":"🎵","extras":["🎤","✨"],"prompt":"Headliner announces tour before June","short":"Tour announcement","context":"Summer stadium schedule.","answer":74},

              {"id":"m1","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"⛳","extras":["🏌️","🏆"],"prompt":"World chance Rory McIlroy wins the Masters","short":"McIlroy Masters","context":"Augusta tournament odds.","answer":15,"options":[7,15,28,42]},
              {"id":"m2","kind":"leader","flavor":"leader","ours":false,"topic":"Sports","emoji":"🏈","prompt":"Pick the AFC favorite","short":"AFC favorite","context":"Conference winner odds.","independent":false,"options":[{"label":"Chiefs","short":"Chiefs","emoji":"🔴","percent":32},{"label":"Bills","short":"Bills","emoji":"🔵","percent":26},{"label":"Ravens","short":"Ravens","emoji":"🟣","percent":18},{"label":"Bengals","short":"Bengals","emoji":"🟠","percent":11}]},
              {"id":"m3","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"🛰️","extras":["🚀","🌕"],"prompt":"Orbital launch occurs this quarter","short":"Orbital launch","context":"Scheduled manifest.","answer":68,"options":[35,51,68,84]},
              {"id":"m4","kind":"leader","flavor":"leader","ours":false,"topic":"Stars","emoji":"📺","prompt":"Highest-rated finale in December","short":"December finale","context":"Nielsen projections.","independent":false,"options":[{"label":"Show A","short":"Show A","emoji":"⭐","percent":41},{"label":"Show B","short":"Show B","emoji":"🌙","percent":24},{"label":"Show C","short":"Show C","emoji":"🎬","percent":19},{"label":"Show D","short":"Show D","emoji":"🎭","percent":10}]},
              {"id":"m5","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"❄️","extras":["🌡️","🗽"],"prompt":"White Christmas in New York","short":"White Christmas NYC","context":"Historic snow climatology.","answer":21,"options":[9,21,36,52]},

              {"id":"h1","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏀","extras":["🔥","🏟️"],"prompt":"Celtics win 55+ regular season games","short":"Celtics 55+ wins","context":"82-game schedule.","answer":64,"roastHigh":"High expectations in Boston.","roastLow":"Tougher on the champs than the market is."},
              {"id":"h2","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"⚡","extras":["🔋","🚗"],"prompt":"EV share exceeds 12% of Q1 US sales","short":"Q1 EV share","context":"Quarterly registrations.","answer":38,"roastHigh":"Very bullish on winter EV demand.","roastLow":"Below current trend."},
              {"id":"h3","kind":"chance","flavor":"straight","ours":false,"topic":"Stars","emoji":"🎮","extras":["🕹️","📀"],"prompt":"Top sequel hits 10M sales in week one","short":"Sequel 10M week 1","context":"Pre-order tracking.","answer":73,"roastHigh":"Near certainty.","roastLow":"Sold 12M last outing."},
              {"id":"h4","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"⚾","extras":["🧢","🏟️"],"prompt":"Dodgers repeat as NL West winner","short":"Dodgers NL West","context":"Preseason division odds.","answer":77,"roastHigh":"Not even 90% gets higher here.","roastLow":"Betting against LA at home?"},
              {"id":"h5","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"🌧️","extras":["☔","🌁"],"prompt":"Seattle gets measurable rain on Friday","short":"Seattle rain Friday","context":"NWS 48h forecast.","answer":81,"roastHigh":"Safe to pack the umbrella.","roastLow":"Bold sunny bet for Seattle."}
            ]
          }
        }
        """
    }

    private func decodeEdition(
        returnForecastLine: String = "",
        includeFollowTargets: Bool = true
    ) throws -> DailyGameEdition12619 {
        let json = makeFixtureJSON(
            returnForecastLine: returnForecastLine,
            includeFollowTargets: includeFollowTargets
        )
        let data = try XCTUnwrap(json.data(using: .utf8))
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: data)
    }

    private func makeIsolatedFollowManager(suiteName: String) -> FollowManager295A {
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return FollowManager295A(defaults: defaults, initialSubjects: [])
    }

    private let completeAnswers: [Int?] = [0, 1, 0, 0, 1, 1, 0, 2, 0, 1, 64, 38, 70, 77, 81]

    // MARK: - Unit Tests

    func testFollowTargetsDecodeDeduplicateAndCapAtThree() throws {
        let edition = try decodeEdition(includeFollowTargets: true)
        let vm = DailyGameViewModel12619(runClockLoop: false)
        vm.seedForTesting(edition, startAtIndex: 14, answers: completeAnswers, phase: .finished)

        XCTAssertEqual(vm.followBridgeTargets.map(\.marketId), [101, 102, 103])
        XCTAssertEqual(vm.followBridgeTargets.map(\.short), ["Sharks playoffs", "Fed rate cut", "Oscars Best Picture"])

        let manager = makeIsolatedFollowManager(suiteName: "DailyGameSlice1.FollowTest.\(UUID().uuidString)")
        for target in vm.followBridgeTargets {
            let subject = try XCTUnwrap(target.toFollowedSubject())
            XCTAssertTrue(manager.toggle(subject))
            XCTAssertTrue(manager.isFollowing(subject))
        }
        XCTAssertEqual(manager.subjects.count, 3)

        let firstSubject = try XCTUnwrap(vm.followBridgeTargets[0].toFollowedSubject())
        XCTAssertFalse(manager.toggle(firstSubject))
        XCTAssertFalse(manager.isFollowing(firstSubject))
        XCTAssertEqual(manager.subjects.count, 2)
    }

    func testReturnForecastRemainsHiddenUntilServerReturnsValidPercent() throws {
        let vmNil = DailyGameViewModel12619(runClockLoop: false)
        vmNil.seedForTesting(try decodeEdition(returnForecastLine: ""), startAtIndex: 14, answers: completeAnswers, phase: .finished)
        XCTAssertNil(vmNil.returnForecastPercent)

        let vmNegative = DailyGameViewModel12619(runClockLoop: false)
        vmNegative.seedForTesting(try decodeEdition(returnForecastLine: #","return_forecast_percent": -1"#), startAtIndex: 14, answers: completeAnswers, phase: .finished)
        XCTAssertNil(vmNegative.returnForecastPercent)

        let vmOver = DailyGameViewModel12619(runClockLoop: false)
        vmOver.seedForTesting(try decodeEdition(returnForecastLine: #","return_forecast_percent": 101"#), startAtIndex: 14, answers: completeAnswers, phase: .finished)
        XCTAssertNil(vmOver.returnForecastPercent)

        let vmValid = DailyGameViewModel12619(runClockLoop: false)
        vmValid.seedForTesting(try decodeEdition(returnForecastLine: #","return_forecast_percent": 68"#), startAtIndex: 14, answers: completeAnswers, phase: .finished)
        XCTAssertEqual(vmValid.returnForecastPercent, 68)
    }

    func testBackTomorrowSelectionAnd633PostResultOrder() throws {
        // With follow targets & signed out: challenge -> follows -> reminder -> account -> done
        let editionWithFollows = try decodeEdition(includeFollowTargets: true)
        let vm = DailyGameViewModel12619(runClockLoop: false)
        vm.seedForTesting(editionWithFollows, startAtIndex: 14, answers: completeAnswers, phase: .finished)

        XCTAssertNil(vm.backTomorrowChoice)
        vm.selectBackTomorrow(.yes)
        XCTAssertEqual(vm.backTomorrowChoice, .yes)
        vm.selectBackTomorrow(.maybe)
        XCTAssertEqual(vm.backTomorrowChoice, .maybe)
        vm.selectBackTomorrow(.no)
        XCTAssertEqual(vm.backTomorrowChoice, .no)

        XCTAssertEqual(vm.postResultAsk, .challenge)
        vm.advancePostResultAsk(isSignedIn: false)
        XCTAssertEqual(vm.postResultAsk, .follows)
        vm.advancePostResultAsk(isSignedIn: false)
        XCTAssertEqual(vm.postResultAsk, .reminder)
        vm.advancePostResultAsk(isSignedIn: false)
        XCTAssertEqual(vm.postResultAsk, .account)
        vm.advancePostResultAsk(isSignedIn: false)
        XCTAssertEqual(vm.postResultAsk, .done)

        // Signed in skips .account; empty follow_targets skips .follows.
        let editionNoFollows = try decodeEdition(includeFollowTargets: false)
        let vmSignedIn = DailyGameViewModel12619(runClockLoop: false)
        vmSignedIn.seedForTesting(editionNoFollows, startAtIndex: 14, answers: completeAnswers, phase: .finished)
        XCTAssertEqual(vmSignedIn.postResultAsk, .challenge)
        vmSignedIn.advancePostResultAsk(isSignedIn: true)
        XCTAssertEqual(vmSignedIn.postResultAsk, .reminder)
        vmSignedIn.advancePostResultAsk(isSignedIn: true)
        XCTAssertEqual(vmSignedIn.postResultAsk, .done)
    }

    func testBackTomorrowPersistsPerDayDispatchesSelectionAndUpdatesForecast14893() async throws {
        let suiteName = "BackTomorrow14893.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let edition = try decodeEdition(includeFollowTargets: false)
        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        var capturedCalls: [(String, DailyGameBackTomorrowChoice12619, Bool)] = []

        let vm = DailyGameViewModel12619(
            loader: { edition },
            tracker: tracker,
            backTomorrowSender: { dayPT, choice, isSignedIn in
                await MainActor.run {
                    capturedCalls.append((dayPT, choice, isSignedIn))
                }
                return isSignedIn ? 82 : nil
            },
            runClockLoop: false,
            todayDayPT: "2026-12-04"
        )
        vm.seedForTesting(edition, startAtIndex: 14, answers: completeAnswers, phase: .finished)
        vm.selectBackTomorrow(.maybe, isSignedIn: true)
        for _ in 0..<25 where capturedCalls.isEmpty || vm.liveReturnForecastPercent == nil {
            try await Task.sleep(nanoseconds: 20_000_000)
        }

        XCTAssertEqual(capturedCalls.count, 1)
        XCTAssertEqual(capturedCalls.first?.0, "2026-12-04")
        XCTAssertEqual(capturedCalls.first?.1, .maybe)
        XCTAssertEqual(capturedCalls.first?.2, true)
        XCTAssertEqual(vm.returnForecastPercent, 82)
        XCTAssertEqual(tracker.loadBackTomorrowChoice(for: "2026-12-04"), .maybe)
        XCTAssertEqual(
            DailyGameCopy12619.backTomorrowConfirmation(for: .maybe),
            "Saved. We'll be here if you stop by."
        )

        // Restoring today's finished completion restores the saved choice.
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: "2026-12-04",
                answers: completeAnswers,
                timedOutIndices: []
            )
        )
        let restored = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false, todayDayPT: "2026-12-04")
        await restored.load(restoreSavedCompletion: true, expectedDayPT: "2026-12-04")
        XCTAssertEqual(restored.phase, .finished)
        XCTAssertEqual(restored.backTomorrowChoice, .maybe)
    }

    func testSecondDaysResultCannotRecordAnotherFirstSessionPrediction() throws {
        let suite = "ReturnPrompt.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil })
        let edition = try decodeEdition()
        tracker.recordPlayedToday(dayPT: "2026-12-02")
        let vm = DailyGameViewModel12619(
            tracker: tracker, anonymousBackTomorrowRecorder: { _ in }, runClockLoop: false
        )
        vm.seedForTesting(edition, phase: .finished)
        vm.selectBackTomorrow(.yes)
        XCTAssertNil(vm.backTomorrowChoice, "A second-day finish cannot start a fresh return forecast")
    }

    func testZeroCoinsCurrencyCopyAndFeatureSwitchFailsClosed() throws {
        XCTAssertFalse(ReleaseSurfaces.isDailyGameEnabled(infoDictionary: ["BLDailyGameEnabled": false]))
        XCTAssertTrue(ReleaseSurfaces.isDailyGameEnabled(infoDictionary: ["BLDailyGameEnabled": true]))
        let root = repoRoot()
        let copyURL = root.appendingPathComponent("ios/Bain Luck/Bain Luck/Utilities/DailyGameCopy12619.swift")
        let viewURL = root.appendingPathComponent("ios/Bain Luck/Bain Luck/Views/DailyGameView12619.swift")
        for url in [copyURL, viewURL] {
            let source = try String(contentsOf: url, encoding: .utf8)
            XCTAssertFalse(
                source.localizedCaseInsensitiveContains("9 Coins")
                    || source.localizedCaseInsensitiveContains("coins earned")
                    || source.localizedCaseInsensitiveContains("earned coins")
                    || source.localizedCaseInsensitiveContains("coin reward")
                    || source.localizedCaseInsensitiveContains("coin bonus")
                    || source.contains("🪙"),
                "Coins currency copy must not exist in \(url.lastPathComponent)"
            )
            XCTAssertNil(
                source.range(of: #"\bcoins\b"#, options: [.regularExpression, .caseInsensitive]),
                "Plural 'coins' currency word must not exist in \(url.lastPathComponent)"
            )
            XCTAssertFalse(
                source.contains("Sent — Next"),
                "Challenge completion funnel must fire only from ShareLink, never an extra Sent button: \(url.lastPathComponent)"
            )
        }
    }

    func testFunnelStepsDoNotRefireOnPracticeReplay() throws {
        let edition = try decodeEdition(includeFollowTargets: true)
        let suiteName = "DailyGameSlice1.FunnelReplay.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })

        let lock = NSLock()
        final class CounterBox: @unchecked Sendable {
            var events: [String] = []
        }
        let box = CounterBox()
        let spyFunnel = DailyGameFunnelRecorder12619(
            recordFirstCardAnswered: { lock.withLock { box.events.append("first_card_answered") } },
            recordEasyFinished: { lock.withLock { box.events.append("easy_finished") } },
            recordAllFifteenFinished: { lock.withLock { box.events.append("all_fifteen_finished") } },
            recordInviteSent: { lock.withLock { box.events.append("invite_sent") } },
            recordReminderChoice: { accepted in lock.withLock { box.events.append(accepted ? "reminder_yes" : "reminder_no") } },
            recordAccountChoice: { accepted in lock.withLock { box.events.append(accepted ? "account_yes" : "account_no") } }
        )

        let vm = DailyGameViewModel12619(tracker: tracker, funnel: spyFunnel, runClockLoop: false)
        vm.seedForTesting(edition, startAtIndex: 0, phase: .playingCard)

        for idx in 0..<edition.pack.cards.count {
            if DailyGameScoring12619.isTap(edition.pack.cards[idx]) {
                vm.selectTapOption(0)
            } else {
                vm.updateSliderGuess(50)
            }
            vm.lockInCurrentAnswer()
            vm.advanceAfterReveal()
            if case .stepComplete = vm.phase {
                vm.advanceToNextStep()
            }
        }
        XCTAssertEqual(vm.phase, .finished)
        XCTAssertEqual(
            box.events,
            ["first_card_answered", "easy_finished", "all_fifteen_finished"]
        )

        // Restart in practice mode and complete all 15 cards again: playthrough funnel counters must NOT re-fire.
        vm.restartLocallyForPractice()
        XCTAssertTrue(vm.isPracticeReplay)
        for idx in 0..<edition.pack.cards.count {
            if DailyGameScoring12619.isTap(edition.pack.cards[idx]) {
                vm.selectTapOption(0)
            } else {
                vm.updateSliderGuess(50)
            }
            vm.lockInCurrentAnswer()
            vm.advanceAfterReveal()
            if case .stepComplete = vm.phase {
                vm.advanceToNextStep()
            }
        }
        XCTAssertEqual(vm.phase, .finished)
        XCTAssertEqual(
            box.events,
            ["first_card_answered", "easy_finished", "all_fifteen_finished"]
        )

        // Post-result explicit outcomes emit exact boolean choices.
        vm.recordChallengeInviteSent()
        vm.recordReminderOutcome(accepted: false)
        vm.recordReminderOutcome(accepted: true)
        vm.recordAccountOutcome(accepted: false)
        vm.recordAccountOutcome(accepted: true)
        XCTAssertEqual(
            Array(box.events.dropFirst(3)),
            ["invite_sent", "reminder_no", "reminder_yes", "account_no", "account_yes"]
        )
    }

    // MARK: - Snapshot & OCR Verification (`390pt Light` + AX5 visual pass)

    #if canImport(UIKit)
    private struct Slice1Harness {
        let host: UIViewController
        let window: UIWindow
        let bounds: CGRect

        @MainActor
        func snapshot(loops: Int = 8) -> UIImage {
            host.view.frame = bounds
            for _ in 0..<loops {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(0.03))
            }
            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2.0
            fmt.opaque = true
            return UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
                _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
            }
        }

        @MainActor
        func tearDown() {
            window.isHidden = true
            window.rootViewController = nil
        }
    }

    private func mountHarness<V: View>(
        _ view: V,
        dynamicType: DynamicTypeSize = .large,
        width: CGFloat = 390,
        height: CGFloat = 844
    ) -> Slice1Harness {
        let host = UIHostingController(
            rootView: view
                .environment(\.colorScheme, .light)
                .environment(\.horizontalSizeClass, .compact)
                .environment(\.dynamicTypeSize, dynamicType)
                .frame(width: width, height: height)
        )
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        host.view.frame = bounds
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        return Slice1Harness(host: host, window: window, bounds: bounds)
    }

    func testNewResultBoardOpensAtTodaysLeadersAfterPagingYesterday() async throws {
        let edition = try decodeEdition()
        let today = try XCTUnwrap(edition.day)
        let todaysPage = expectation(description: "Fetched the new result board")
        todaysPage.assertForOverFulfill = false
        let board = DailyGamePublicBoardViewModel12619 { day, page, _, _ in
            if day == today {
                XCTAssertEqual(page, 1, "A new day starts at the leaders")
                todaysPage.fulfill()
            }
            return .init(day: day ?? "", editionCode: "fixture", totalCount: 40,
                         page: page, pageSize: 20, totalPages: 2, entries: [])
        }
        await board.load(day: "2026-12-02", page: 2)
        let vm = DailyGameViewModel12619(runClockLoop: false)
        vm.seedForTesting(edition, startAtIndex: 14, answers: completeAnswers, phase: .finished,
                          isPracticeReplay: true)
        let h = mountHarness(DailyGameView12619(vm: vm, publicBoardVM: board))
        defer { h.tearDown() }
        await fulfillment(of: [todaysPage], timeout: 8)
    }

    private func renderOutDir() -> URL? {
        guard let dir = ProcessInfo.processInfo.environment["BL_12619_SLICE1_RENDER_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_BL_12619_SLICE1_RENDER_DIR"]
            ?? ProcessInfo.processInfo.environment["DAILY_GAME_12619_SLICE1_RENDER_DIR"],
              !dir.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: dir, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    func testReturningAccountChecksForItsGradeBeforeAnotherGame() async throws {
        let suite = "FirstReturn.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil })
        tracker.recordPlayedToday(dayPT: "2026-12-02")
        let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
        vm.seedForTesting(try decodeEdition(), phase: .playingCard, betCheckCompletedOnDevice: true)
        ProductionNetworkBlockerURLProtocol15087.resetRecordedBlockedRequests()
        let h = mountHarness(
            DailyGameView12619(vm: vm, isSignedIn: true, accountUserId: "fixture-account")
        )
        defer { h.tearDown() }
        let checkedForGrade = NSPredicate { _, _ in
            ProductionNetworkBlockerURLProtocol15087.recordedBlockedRequests.contains {
                $0.method == "GET" && URL(string: $0.urlString)?.path == "/api/guess/return-forecast"
            }
        }
        await fulfillment(of: [XCTNSPredicateExpectation(predicate: checkedForGrade, object: nil)], timeout: 5)
        XCTAssertFalse(ProductionNetworkBlockerURLProtocol15087.recordedBlockedRequests.contains {
            $0.method == "POST" && URL(string: $0.urlString)?.path == "/api/guess/return-forecast/activity"
        }, "A grade that could not load must stay available for another visit")
    }

    func testCaptures390ptLightPostResultScreensAndAX5Layout() async throws {
        let edition = try decodeEdition(returnForecastLine: "", includeFollowTargets: true)
        let outDir = renderOutDir()
        let followManager = makeIsolatedFollowManager(suiteName: "DailyGameSlice1.Render.\(UUID().uuidString)")
        if let firstTarget = edition.pack.cards.first?.followTargets.first?.toFollowedSubject() {
            _ = followManager.toggle(firstTarget)
        }

        let emptyGroup = DailyGameGroupBoardResponse12619(day: "2026-12-03", editionCode: "4M", groupCode: "slice1test", entries: [])
        let emptyPublic = DailyGamePublicBoardResponse12619(day: "2026-12-03", editionCode: "4M", totalCount: 0, page: 1, pageSize: 20, totalPages: 1, entries: [], me: nil)
        let makeGroupVM = { DailyGameGroupBoardViewModel12619(loader: { _, _ in emptyGroup }, submitter: { _, _ in emptyGroup }) }
        let makePublicVM = { DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in emptyPublic }) }
        let suiteName = "DailyGameSlice1.Board.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        // 1: Default Light 390pt — Result + Back tomorrow? + Challenge first (no server forecast)
        do {
            let vm = DailyGameViewModel12619(runClockLoop: false)
            vm.seedForTesting(
                edition,
                startAtIndex: 14,
                answers: completeAnswers,
                phase: .finished,
                backTomorrowChoice: .maybe,
                postResultAsk: .challenge
            )
            let h = mountHarness(
                NavigationStack {
                    DailyGameView12619(
                        vm: vm,
                        groupBoardVM: makeGroupVM(),
                        groupStore: DailyGameGroupStore12619(defaults: defaults),
                        publicBoardVM: makePublicVM()
                    )
                }
                .environment(\.followManager295A, followManager)
            )
            let img = h.snapshot()
            let ocr = DailyGameAXTreeCall227.collectScrollAwareStrings(in: h.host)
            let joined = ocr.joined(separator: " | ")
            XCTAssertTrue(
                joined.contains("beat Pure Luck.") || joined.contains("Pure Luck wins. Ouch.") || joined.contains("tied Pure Luck."),
                "Missing solo result headline: \(ocr)"
            )
            XCTAssertTrue(joined.contains("Back tomorrow?"), "Missing 627:A Back tomorrow?: \(ocr)")
            XCTAssertTrue(joined.contains("Yes") && joined.contains("Maybe") && joined.contains("No"), "Missing Yes/Maybe/No buttons: \(ocr)")
            XCTAssertTrue(joined.contains("Which friend could beat"), "Missing 633 challenge heading: \(ocr)")
            XCTAssertTrue(joined.contains("Send challenge"), "Missing challenge CTA: \(ocr)")
            XCTAssertFalse(joined.contains("Chance you're back tomorrow"), "Forecast must remain hidden until server returns it: \(ocr)")
            XCTAssertFalse(joined.contains("Set 4M"), "Internal edition code must stay off player screen: \(ocr)")
            XCTAssertFalse(joined.localizedCaseInsensitiveContains("coins"), "No coins currency copy allowed: \(ocr)")
            if let outDir { try img.pngData()?.write(to: outDir.appendingPathComponent("12619-slice1-result-challenge-default-390.png")) }
            h.tearDown()
        }

        // 2: Default Light 390pt — Bridge follow targets (up to 3)
        do {
            let vm = DailyGameViewModel12619(runClockLoop: false)
            vm.seedForTesting(
                edition,
                startAtIndex: 14,
                answers: completeAnswers,
                phase: .finished,
                backTomorrowChoice: .maybe,
                postResultAsk: .follows
            )
            let h = mountHarness(
                NavigationStack {
                    DailyGameView12619(
                        vm: vm,
                        groupBoardVM: makeGroupVM(),
                        groupStore: DailyGameGroupStore12619(defaults: defaults),
                        publicBoardVM: makePublicVM()
                    )
                }
                .environment(\.followManager295A, followManager)
            )
            let img = h.snapshot()
            let ocr = DailyGameAXTreeCall227.collectScrollAwareStrings(in: h.host)
            let joined = ocr.joined(separator: " | ")
            XCTAssertTrue(joined.contains("Follow what you picked"), "Missing follow bridge heading: \(ocr)")
            XCTAssertTrue(joined.contains("Sharks playoffs"), "Missing target 1: \(ocr)")
            XCTAssertTrue(joined.contains("Fed rate cut"), "Missing target 2: \(ocr)")
            XCTAssertTrue(joined.contains("Oscars Best Picture"), "Missing target 3: \(ocr)")
            XCTAssertTrue(joined.contains("Following") && joined.contains("Follow"), "Missing Follow/Following pills: \(ocr)")
            if let outDir { try img.pngData()?.write(to: outDir.appendingPathComponent("12619-slice1-follows-default-390.png")) }
            h.tearDown()
        }

        // 3: Default Light 390pt — Tomorrow reminder ask
        do {
            let vm = DailyGameViewModel12619(runClockLoop: false)
            vm.seedForTesting(
                edition,
                startAtIndex: 14,
                answers: completeAnswers,
                phase: .finished,
                backTomorrowChoice: .maybe,
                postResultAsk: .reminder
            )
            let h = mountHarness(
                NavigationStack {
                    DailyGameView12619(
                        vm: vm,
                        groupBoardVM: makeGroupVM(),
                        groupStore: DailyGameGroupStore12619(defaults: defaults),
                        publicBoardVM: makePublicVM()
                    )
                }
                .environment(\.followManager295A, followManager)
            )
            let img = h.snapshot()
            let ocr = DailyGameAXTreeCall227.collectScrollAwareStrings(in: h.host)
            let joined = ocr.joined(separator: " | ")
            XCTAssertTrue(joined.contains("Tomorrow's game, on time."), "Missing reminder heading: \(ocr)")
            let spaced = ocr.joined(separator: " ")
            XCTAssertTrue(spaced.contains("A reminder at 9:00 AM when the cards are ready"), "Reminder body must match 9:00 AM copy: \(ocr)")
            XCTAssertTrue(joined.contains("Remind me at 9:00 AM"), "Missing reminder CTA: \(ocr)")
            if let outDir { try img.pngData()?.write(to: outDir.appendingPathComponent("12619-slice1-reminder-default-390.png")) }
            h.tearDown()
        }

        // 4: Default Light 390pt — Account ask (signed out) + server-supplied return forecast
        do {
            let editionWithForecast = try decodeEdition(
                returnForecastLine: #","return_forecast_percent": 68"#,
                includeFollowTargets: true
            )
            let vm = DailyGameViewModel12619(runClockLoop: false)
            vm.seedForTesting(
                editionWithForecast,
                startAtIndex: 14,
                answers: completeAnswers,
                phase: .finished,
                backTomorrowChoice: .maybe,
                postResultAsk: .account
            )
            let h = mountHarness(
                NavigationStack {
                    DailyGameView12619(
                        vm: vm,
                        isSignedIn: false,
                        groupBoardVM: makeGroupVM(),
                        groupStore: DailyGameGroupStore12619(defaults: defaults),
                        publicBoardVM: makePublicVM()
                    )
                }
                .environment(\.followManager295A, followManager)
            )
            let img = h.snapshot()
            let ocr = DailyGameAXTreeCall227.collectScrollAwareStrings(in: h.host)
            let joined = ocr.joined(separator: " | ")
            XCTAssertTrue(joined.contains("Chance you're back tomorrow: 68%"), "Missing server forecast text: \(ocr)")
            XCTAssertTrue(joined.contains("Save your score"), "Missing account heading: \(ocr)")
            XCTAssertTrue(joined.contains("Sign in"), "Missing Sign in button: \(ocr)")
            if let outDir { try img.pngData()?.write(to: outDir.appendingPathComponent("12619-slice1-account-forecast-default-390.png")) }
            h.tearDown()
        }

        // 5: AX5 Largest text visual/reachability render (no OCR/text-reading assertions on largest size).
        do {
            let vm = DailyGameViewModel12619(runClockLoop: false)
            vm.seedForTesting(
                edition,
                startAtIndex: 14,
                answers: completeAnswers,
                phase: .finished,
                backTomorrowChoice: .yes,
                postResultAsk: .challenge
            )
            let h = mountHarness(
                NavigationStack {
                    DailyGameView12619(
                        vm: vm,
                        groupBoardVM: makeGroupVM(),
                        groupStore: DailyGameGroupStore12619(defaults: defaults),
                        publicBoardVM: makePublicVM()
                    )
                }
                .environment(\.followManager295A, followManager),
                dynamicType: .accessibility5,
                width: 390,
                height: 2100
            )
            let img = h.snapshot()
            XCTAssertGreaterThan(img.size.width, 0)
            if let outDir { try img.pngData()?.write(to: outDir.appendingPathComponent("12619-slice1-result-challenge-largest-390.png")) }
            h.tearDown()
        }
    }
    #endif
}
