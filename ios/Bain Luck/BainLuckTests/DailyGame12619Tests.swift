import Combine
import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

@MainActor
final class DailyGame12619Tests: XCTestCase {
    #if canImport(UIKit)
    override class func setUp() {
        super.setUp()
        DailyGameAXTreeCall227.ensureAutomationEnabled()
    }
    #endif

    private func repoRoot(filePath: StaticString = #filePath) -> URL {
        // .../ios/Bain Luck/BainLuckTests/DailyGame12619Tests.swift -> repo root
        URL(fileURLWithPath: "\(filePath)")
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
    }

    private func makeSampleEditionJSON(day: String = "2026-12-03") -> String {
        """
        {
          "day": "\(day)",
          "today_day": "\(day)",
          "is_today": true,
          "edition_code": "4M",
          "frozen_at": "\(day)T14:00:00Z",
          "pack": {
            "id": "\(day)",
            "code": "4M",
            "asOf": "Thu Dec 3, 6:00 AM PT",
            "perRound": 5,
            "steps": [
              {"name": "Easy", "how": "Above or below 50%? Which is more likely? One tap each."},
              {"name": "Medium", "how": "Pick one of four."},
              {"name": "Hard", "how": "Slide to the number. Closest wins."}
            ],
            "coinTaps": [0, 1, 0, 1, 0, 2, 1, 0, 3, 1],
            "topics": ["Sports", "Stars", "Odd stuff"],
            "cards": [
              {"id":"e1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"🦈","extras":["🏒","🥅"],"prompt":"The San Jose Sharks make the playoffs this season","short":"Sharks make the playoffs","context":"Sixteen of 32 teams qualify.","answer":24},
              {"id":"e2","kind":"versus","flavor":"versus","ours":true,"topic":"Sports","emoji":"🌉","prompt":"Which is more likely?","short":"49ers or Warriors","context":"NFC title game vs NBA playoffs.","options":[{"label":"49ers reach NFC Championship","short":"49ers","emoji":"🏈","percent":31},{"label":"Warriors make the playoffs","short":"Warriors","emoji":"🏀","percent":62}]},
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

    private func makeEdition(day: String = "2026-12-03") throws -> DailyGameEdition12619 {
        let data = Data(makeSampleEditionJSON(day: day).utf8)
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: data)
    }

    func testTemporaryEditionFailureAndUnscheduledDayGiveDifferentAdvice() async {
        for (body, message) in [
            (#"{"detail":"Edition temporarily unavailable"}"#, APIError.httpError(statusCode: 503, body: nil).errorDescription!),
            (#"{"reason":"unscheduled","detail":"No cards"}"#, DailyGameCopy12619.unscheduledDetailFallback)
        ] {
            let vm = DailyGameViewModel12619(loader: { throw APIError.httpError(statusCode: 503, body: body) }, runClockLoop: false)
            await vm.load()
            XCTAssertEqual(vm.phase, .failed(message))
        }
    }

    func testRelaunchKeepsFirstGameAnswersAtOneFiveTenAndFifteen() async throws {
        let edition = try makeEdition()
        let suite = "dailyInterruption.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
        tracker.recordBetCheckAnswered()
        var vm = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
        await vm.load()
        for index in edition.pack.cards.indices {
            let card = edition.pack.cards[index]
            if DailyGameScoring12619.isTap(card) { vm.selectTapOption(0) }
            vm.advanceClock(by: 4)
            vm.lockInCurrentAnswer()
            if [1, 5, 10, 15].contains(index + 1) {
                let answers = vm.answers
                let times = vm.stepTimes
                vm = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
                await vm.load()
                XCTAssertEqual(vm.answers, answers)
                XCTAssertEqual(vm.stepTimes, times)
                guard vm.answers.count == index + 1 else { return }
                if index == 14 { XCTAssertEqual(vm.phase, .finished) }
            } else {
                vm.advanceAfterReveal()
            }
            if case .stepComplete = vm.phase { vm.advanceToNextStep() }
        }
    }

    func testFiveSlowAnswersKeepTheSameDecisionTimeAsWeb() async throws {
        let edition = try makeEdition()
        let suite = "firstDailyElapsed.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
        let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
        vm.seedForTesting(edition, phase: .playingCard)
        for seconds in [200, 40, 40, 40, 40] {
            vm.advanceClock(by: seconds)
            vm.selectTapOption(0)
            vm.lockInCurrentAnswer()
            vm.advanceAfterReveal()
        }
        let expected = 120 + 4 * 40
        XCTAssertEqual(vm.submissionStepTimes[0], expected)

        tracker.saveLocalCompletion(.init(
            dayPT: edition.pack.id, answers: Array(repeating: 0, count: edition.pack.cards.count),
            timedOutIndices: [], stepTimes: [expected, 20, 30]
        ))
        let sender = DailyGameBoardAutoSenderCall211(
            store: DailyGameGroupStore12619(defaults: defaults), tracker: tracker,
            submitter: { code, submission in
                XCTAssertEqual(submission.stepTimes, [expected, 20, 30])
                return DailyGameGroupBoardResponse12619(day: edition.pack.id, editionCode: edition.pack.code, groupCode: code, entries: [])
            }
        )
        guard case .sent = await sender.catchUpTodayIfNeeded(pack: edition.pack) else {
            return XCTFail("The same-day saved finish should be posted")
        }
    }

    func testPlayDoorNeedsFifteenAnswersEvenAfterEasyEarnsPlayedToday() throws {
        let suite = "firstDailyDoor.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
        let date = Date(timeIntervalSince1970: 1_800_000_000)
        let day = DailyGameBadge625A.pacificDayString(for: date)
        tracker.recordPlayedToday(dayPT: day)
        let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false, todayDayPT: day)
        XCTAssertTrue(vm.isPlayedToday)
        XCTAssertFalse(vm.hasCompletedTodayOnDevice(date: date))
        XCTAssertFalse(vm.hasFinishedAnyGameOnDevice(date: date))
        tracker.saveLocalCompletion(.init(dayPT: day, answers: Array(repeating: 0, count: 15), timedOutIndices: []))
        XCTAssertTrue(vm.hasCompletedTodayOnDevice(date: date))
        XCTAssertTrue(vm.hasFinishedAnyGameOnDevice(date: date))
    }

    // MARK: - Condition 1 & 4: Feature-flag parsing, view isolation, old quiz preserved

    func testDailyGameSwitchFollowsBuildSettingAndIsolatesLegacyQuizViews() throws {
        XCTAssertTrue(ReleaseSurfaces.isDailyGameEnabled(infoDictionary: ["BLDailyGameEnabled": true]))
        XCTAssertTrue(ReleaseSurfaces.isDailyGameEnabled(infoDictionary: ["BLDailyGameEnabled": "YES"]))
        XCTAssertFalse(ReleaseSurfaces.isDailyGameEnabled(infoDictionary: ["BLDailyGameEnabled": false]))
        XCTAssertFalse(ReleaseSurfaces.isDailyGameEnabled(infoDictionary: ["BLDailyGameEnabled": "NO"]))
        XCTAssertFalse(ReleaseSurfaces.isDailyGameEnabled(infoDictionary: ["BLDailyGameEnabled": "$(BL_DAILY_GAME_ENABLED)"]))
        XCTAssertFalse(ReleaseSurfaces.isDailyGameEnabled(infoDictionary: [:]))
        XCTAssertFalse(ReleaseSurfaces.isDailyGameEnabled(infoDictionary: nil))
        XCTAssertTrue(
            ReleaseSurfaces.dailyGameEnabled,
            "Active build setting BL_DAILY_GAME_ENABLED = YES enables the game in tonight's builds"
        )

        let root = repoRoot()
        let appRoot = root.appendingPathComponent("ios/Bain Luck/Bain Luck")
        let fm = FileManager.default
        let enumerator = fm.enumerator(at: appRoot, includingPropertiesForKeys: nil)
        var screensThatBuildTheGame: [String] = []
        while let url = enumerator?.nextObject() as? URL {
            guard url.pathExtension == "swift" else { continue }
            let name = url.lastPathComponent
            if name.contains("12619") || name == "ReleaseSurfaces.swift" { continue }
            let text = try String(contentsOf: url, encoding: .utf8)
            if text.contains("DailyGameView12619") || text.contains("DailyGameViewModel12619") {
                screensThatBuildTheGame.append(name)
            }
        }
        // The game has shipped. The Play tab and the Mac window open it through `DailyGameTabHost12619`;
        // the first step of the first-run checklist (836: A) is the one screen that builds it itself.
        // One name more is a door nobody decided on (an old quiz screen, for instance), one less a lost door.
        XCTAssertEqual(
            screensThatBuildTheGame.sorted(),
            ["FirstRunChecklistRootView364A.swift"],
            "The screens that build the Daily themselves have changed"
        )

        // Condition 4: old held quiz files stay intact on disk for now.
        let preserved = [
            "Views/DailyChallengeView.swift",
            "Components/DailyChallengeCard.swift",
            "Components/ResolutionCard.swift",
            "Views/PredictionStatsView.swift",
        ]
        for rel in preserved {
            let exists = fm.fileExists(atPath: appRoot.appendingPathComponent(rel).path)
            XCTAssertTrue(exists, "Old quiz file \(rel) must not be deleted in PR 1 (condition 4)")
        }
    }

    // MARK: - Decoding & Scoring Parity

    func testDecodeDailyEditionAndScoringParityAcrossAllKinds() throws {
        let edition = try makeEdition()
        XCTAssertEqual(edition.day, "2026-12-03")
        XCTAssertEqual(edition.editionCode, "4M")
        XCTAssertEqual(edition.pack.cards.count, 15)
        XCTAssertEqual(edition.pack.steps.count, 3)

        let sideLow = edition.pack.cards[0] // answer 24 -> below (0)
        XCTAssertEqual(DailyGameScoring12619.pointsFor(sideLow, guess: 0), 10)
        XCTAssertEqual(DailyGameScoring12619.pointsFor(sideLow, guess: 1), 0)

        let versus = edition.pack.cards[1] // 31 vs 62 -> index 1
        XCTAssertEqual(DailyGameScoring12619.pointsFor(versus, guess: 1), 10)
        XCTAssertEqual(DailyGameScoring12619.pointsFor(versus, guess: 0), 0)
        XCTAssertEqual(DailyGameScoring12619.pointsFor(versus, guess: 99), 0)

        let four = edition.pack.cards[5] // options [7, 15, 28, 42], answer 15 -> index 1
        XCTAssertEqual(four.percentOptions, [7, 15, 28, 42])
        XCTAssertEqual(DailyGameScoring12619.pointsFor(four, guess: 1), 15)
        XCTAssertEqual(DailyGameScoring12619.pointsFor(four, guess: 2), 0)

        let leader = edition.pack.cards[6] // Chiefs 32% at index 0
        XCTAssertEqual(DailyGameScoring12619.pointsFor(leader, guess: 0), 15)
        XCTAssertEqual(DailyGameScoring12619.pointsFor(leader, guess: 1), 0)

        let chance = edition.pack.cards[10] // answer 64
        XCTAssertEqual(DailyGameScoring12619.pointsFor(chance, guess: 64), 20)
        XCTAssertEqual(DailyGameScoring12619.pointsFor(chance, guess: 59), 15)
        XCTAssertEqual(DailyGameScoring12619.pointsFor(chance, guess: 10), 0)
        XCTAssertEqual(DailyGameScoring12619.pointsFor(chance, guess: nil), 0)
    }

    // MARK: - 30s Clock, Zero Speed Bonus, and 5-Card Easy Milestone (`570: A`)

    func testThirtySecondClockLocksAtZeroWithZeroSpeedBonusAndFiveEasyMarksPlayedToday() async throws {
        let edition = try makeEdition()
        let suiteName = "DailyGame12619.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
        tracker.recordBetCheckAnswered()
        let vm = DailyGameViewModel12619(
            loader: { edition },
            tracker: tracker,
            runClockLoop: false
        )
        await vm.load(restoreSavedCompletion: false)

        // Card 1: lock quickly (2s elapsed) vs slow answer past 30s (45s elapsed -> still answerable under 703: A)
        XCTAssertEqual(vm.cardElapsedSeconds, 0)
        vm.advanceClock(by: 2)
        XCTAssertEqual(vm.cardElapsedSeconds, 2)
        vm.selectTapOption(0) // correct on Sharks (<50)
        vm.lockInCurrentAnswer()
        guard case .revealedCard(let revealFast) = vm.phase else {
            return XCTFail("Expected revealedCard after fast lock-in")
        }
        XCTAssertEqual(revealFast.points, 10)
        XCTAssertFalse(revealFast.timedOut)
        XCTAssertEqual(vm.stepTimes[0], 2)
        XCTAssertFalse(vm.isPlayedToday)
        vm.advanceAfterReveal()

        // Card 2: leaving card open past 30s keeps it in .playingCard and still answerable (`703: A`)
        vm.advanceClock(by: 45)
        XCTAssertEqual(vm.phase, .playingCard, "703: A must never auto-lock at 30s")
        XCTAssertEqual(vm.cardElapsedSeconds, 45)
        vm.selectTapOption(0) // wrong pick (49ers 31% vs Warriors 62%) -> 0 pts
        vm.lockInCurrentAnswer()
        guard case .revealedCard(let revealPastThirty) = vm.phase else {
            return XCTFail("Expected card past 30s to remain answerable")
        }
        XCTAssertFalse(revealPastThirty.timedOut)
        XCTAssertEqual(revealPastThirty.points, 0)
        XCTAssertEqual(vm.stepTimes[0], 47)
        XCTAssertFalse(vm.isPlayedToday)
        vm.advanceAfterReveal()

        // Card 3: slow answer (29s elapsed) earns exact same 10 pts (zero speed bonus)
        vm.advanceClock(by: 29)
        XCTAssertEqual(vm.cardElapsedSeconds, 29)
        vm.selectTapOption(0)
        vm.lockInCurrentAnswer()
        guard case .revealedCard(let revealSlow) = vm.phase else {
            return XCTFail("Expected revealedCard after slow lock-in")
        }
        XCTAssertEqual(revealSlow.points, revealFast.points, "Speed must earn zero bonus under 570: A")
        XCTAssertEqual(vm.stepTimes[0], 76)
        XCTAssertFalse(vm.isPlayedToday)
        vm.advanceAfterReveal()

        // Card 4: still not played today
        vm.selectTapOption(0)
        vm.lockInCurrentAnswer()
        XCTAssertFalse(vm.isPlayedToday)
        vm.advanceAfterReveal()

        // Card 5 (Easy #5): marks played today locally + enters stepComplete(0)
        vm.selectTapOption(1)
        vm.lockInCurrentAnswer()
        XCTAssertTrue(vm.isPlayedToday, "Finishing 5 Easy cards must mark played today (570: A)")
        XCTAssertTrue(tracker.isPlayedToday(dayPT: "2026-12-03"))
        vm.advanceAfterReveal()
        XCTAssertEqual(vm.phase, .stepComplete(0))

        // Hard card slider draft (50%) stays open past 30s and submits player's lock-in + elapsed time
        vm.seedForTesting(edition, startAtIndex: 10, answers: Array(repeating: 0, count: 10), phase: .playingCard)
        XCTAssertEqual(vm.draftGuess, 50)
        vm.advanceClock(by: 35)
        XCTAssertEqual(vm.phase, .playingCard, "703: A slider must stay open past 30s")
        vm.lockInCurrentAnswer()
        guard case .revealedCard(let sliderAfterThirtyFive) = vm.phase else {
            return XCTFail("Expected slider reveal on lock-in past 30s")
        }
        XCTAssertFalse(sliderAfterThirtyFive.timedOut)
        XCTAssertEqual(sliderAfterThirtyFive.guess, 50)
        XCTAssertEqual(sliderAfterThirtyFive.points, 6) // 20 - |50 - 64| = 6
        XCTAssertEqual(vm.submissionStepTimes[2], 35)
    }

    // MARK: - 569: A Day-N Return Ping

    func testReturningAfterMidnightKeepsAnswersUntilThePlayerChoosesToday() async throws {
        let old = try makeEdition(day: "2026-12-03")
        let fresh = try makeEdition(day: "2026-12-04")
        let later = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-04T08:01:00Z"))
        let suite = "DailyGameMidRound.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        var calls = 0
        let model = DailyGameViewModel12619(loader: {
            calls += 1
            return fresh
        }, tracker: tracker, runClockLoop: false)
        model.seedForTesting(old, startAtIndex: 1, answers: [0], phase: .playingCard)
        await model.reloadIfPacificDayChanged(date: later)
        XCTAssertEqual(model.edition?.pack.id, "2026-12-03")
        XCTAssertEqual(model.answers, [0])
        XCTAssertEqual(calls, 0)

        await model.load(expectedDayPT: "2026-12-04")
        XCTAssertEqual(model.edition?.pack.id, "2026-12-04")
        XCTAssertTrue(model.answers.isEmpty)
        XCTAssertEqual(calls, 1)
    }

    func testDayNPingSendsNothingWhenUnconfiguredAndShapesZeroIDPayloadsWhenInjected() {
        let suiteName = "DailyGamePing12619.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        final class CaptureBox: @unchecked Sendable {
            private let lock = NSLock()
            var sentPayloads: [[String: Any]] = []
            func append(_ p: [String: Any]) {
                lock.lock(); sentPayloads.append(p); lock.unlock()
            }
            func count() -> Int {
                lock.lock(); defer { lock.unlock() }; return sentPayloads.count
            }
        }
        let box = CaptureBox()

        // Default unconfigured PR 1 tracker sends ZERO network requests (condition 3).
        let unconfiguredTracker = DailyGameReturnPing12619(
            defaults: defaults,
            deliveryAllowed: { true },
            sender: { payload, _, completion in
                box.append(payload)
                completion(true)
            }
        )
        XCTAssertNil(DailyGameReturnPing12619.defaultEndpointURL)
        let previewPayload = unconfiguredTracker.recordPlayedToday(dayPT: "2026-12-03")
        XCTAssertEqual(box.count(), 0, "PR 1 must send nothing while defaultEndpointURL is nil")
        XCTAssertEqual(previewPayload?["day_n"] as? Int, 0)
        XCTAssertEqual(unconfiguredTracker.firstPlayedDayPT(), "2026-12-03")

        // With an injected endpoint (for unit verification of 569: A contract), assert zero IDs and exact Day N.
        unconfiguredTracker.resetForTests()
        let mockURL = URL(string: "https://example.invalid/api/guess/return-ping")!
        let configured = DailyGameReturnPing12619(
            defaults: defaults,
            endpointURLProvider: { mockURL },
            deliveryAllowed: { true },
            sender: { payload, _, completion in
                box.append(payload)
                completion(true)
            }
        )

        configured.recordPlayedToday(dayPT: "2026-12-03")
        configured.recordPlayedToday(dayPT: "2026-12-03") // same PT day deduped
        configured.recordPlayedToday(dayPT: "2026-12-04")
        configured.recordPlayedToday(dayPT: "2026-12-10")

        XCTAssertEqual(box.count(), 3)
        XCTAssertEqual(box.sentPayloads[0]["first_played_date"] as? String, "2026-12-03")
        XCTAssertEqual(box.sentPayloads[0]["day_n"] as? Int, 0)
        XCTAssertEqual(box.sentPayloads[1]["day_n"] as? Int, 1)
        XCTAssertEqual(box.sentPayloads[2]["day_n"] as? Int, 7)
        for payload in box.sentPayloads {
            XCTAssertEqual(Set(payload.keys), DailyGameReturnPing12619.allowedPayloadKeys)
            XCTAssertEqual(payload["event"] as? String, "daily_game_played")
        }
    }

    // MARK: - Simulator 390pt Light & Dark Visual Verification

    #if os(iOS)
    private struct Harness12619 {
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
        scheme: ColorScheme,
        width: CGFloat = 390,
        height: CGFloat = 844
    ) -> Harness12619 {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let style: UIUserInterfaceStyle = scheme == .dark ? .dark : .light
        let host = UIHostingController(
            rootView: view
                .environment(\.colorScheme, scheme)
                .environment(\.horizontalSizeClass, .compact)
                .frame(width: width, height: height)
        )
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = style
        host.traitOverrides.horizontalSizeClass = .compact
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = style
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        host.view.frame = bounds
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        return Harness12619(host: host, window: window, bounds: bounds)
    }

    func testMorningReminderOnAnOpenPlayDoorPushesTheDailyGame() async throws {
        let coordinator = NavigationCoordinator()
        coordinator.dailyGameEnabledForTabRouting = true
        coordinator.selectedTab = .play
        let root = DailyGameTabHost12619()
            .environmentObject(coordinator)
            .environmentObject(AuthManager(restoreOnInit: false))
        let harness = mountHarness(root, scheme: .light)
        defer { harness.tearDown() }
        func stack(_ vc: UIViewController) -> UINavigationController? {
            if let nav = vc as? UINavigationController { return nav }
            return vc.children.lazy.compactMap(stack).first
        }
        let nav = try XCTUnwrap(stack(harness.host))
        XCTAssertEqual(nav.viewControllers.count, 1)
        NotificationManager.routeDestinationOnIOS(
            .dailyGame, navCoordinator: coordinator, closePresentations: { $0() }
        )
        let enteredDaily = XCTNSPredicateExpectation(
            predicate: NSPredicate { _, _ in nav.viewControllers.count == 2 }, object: nil
        )
        await fulfillment(of: [enteredDaily], timeout: 3)
    }

    private func renderOutDir() -> URL? {
        guard let dir = ProcessInfo.processInfo.environment["DAILY_GAME_12619_RENDER_DIR"],
              !dir.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: dir, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    func testCaptures390ptLightDarkCardSliderAndFinishedRenders() async throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        try? await Task.sleep(nanoseconds: 200_000_000)
        let edition = try makeEdition()
        let outDir = renderOutDir()

        // 1 & 2: Easy card (Light + Dark) at 390pt
        for (scheme, fileName) in [
            (ColorScheme.light, "12619-pr1-card-light-390.png"),
            (ColorScheme.dark, "12619-pr1-card-dark-390.png"),
        ] {
            let vm = DailyGameViewModel12619(runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 0, phase: .playingCard, secondsRemaining: 23)
            vm.selectTapOption(0)
            let h = mountHarness(NavigationStack { DailyGameView12619(vm: vm) }, scheme: scheme)
            let img = h.snapshot()
            let ocr = DailyGameAXTreeCall227.collectScrollAwareStrings(in: h.host)
            XCTAssertTrue(ocr.contains { $0.contains("Sharks") }, "Missing card prompt in \(fileName): \(ocr)")
            XCTAssertFalse(
                ocr.contains { $0.contains("30s card clock") || $0.contains("0:23") || $0.contains("locks at 0:00") },
                "Countdown clock must be removed under 703: A in \(fileName): \(ocr)"
            )
            XCTAssertTrue(ocr.contains { $0.contains("Lock in") }, "Missing Lock in CTA in \(fileName): \(ocr)")
            let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: img)
            XCTAssertTrue(ellipses.isEmpty, "Unexpected truncation in \(fileName): \(ellipses)")
            if let outDir { try img.pngData()?.write(to: outDir.appendingPathComponent(fileName)) }
            h.tearDown()
        }

        // 3: Hard slider card (Light 390pt)
        do {
            let vm = DailyGameViewModel12619(runClockLoop: false)
            vm.seedForTesting(
                edition,
                startAtIndex: 10,
                answers: Array(repeating: 0, count: 10),
                phase: .playingCard,
                secondsRemaining: 19
            )
            vm.updateSliderGuess(62)
            let h = mountHarness(NavigationStack { DailyGameView12619(vm: vm) }, scheme: .light)
            let img = h.snapshot()
            let ocr = DailyGameAXTreeCall227.collectScrollAwareStrings(in: h.host)
            XCTAssertTrue(ocr.contains { $0.contains("62%") }, "Missing slider percentage: \(ocr)")
            XCTAssertTrue(ocr.contains { $0.contains("Played today") }, "Missing Played today pill after Easy: \(ocr)")
            if let outDir { try img.pngData()?.write(to: outDir.appendingPathComponent("12619-pr1-slider-light-390.png")) }
            h.tearDown()
        }

        // 4: Finished summary (Light 390pt)
        do {
            let suiteName = "DailyGame12619Tests.Finished.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suiteName)!
            defaults.removePersistentDomain(forName: suiteName)
            defer { defaults.removePersistentDomain(forName: suiteName) }

            let board = DailyGameGroupBoardResponse12619(day: "2026-12-03", editionCode: "4M", groupCode: "grp12619", entries: [])
            let pubBoard = DailyGamePublicBoardResponse12619(day: "2026-12-03", editionCode: "4M", totalCount: 0, page: 1, pageSize: 20, totalPages: 1, entries: [], me: nil)
            let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in board }, submitter: { _, _ in board })
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubBoard })
            let store = DailyGameGroupStore12619(defaults: defaults)

            let vm = DailyGameViewModel12619(runClockLoop: false)
            let completeAnswers: [Int?] = [0, 1, 0, 0, 1, 1, 0, 2, 0, 1, 64, 38, 70, 77, 81]
            vm.seedForTesting(edition, startAtIndex: 14, answers: completeAnswers, phase: .finished)
            let h = mountHarness(
                NavigationStack {
                    DailyGameView12619(
                        vm: vm,
                        groupBoardVM: groupVM,
                        groupStore: store,
                        publicBoardVM: pubVM
                    )
                },
                scheme: .light
            )
            let img = h.snapshot()
            let ocr = DailyGameAXTreeCall227.collectScrollAwareStrings(in: h.host)
            XCTAssertTrue(
                ocr.contains { $0.contains("You beat Pure Luck.") || $0.contains("Pure Luck wins. Ouch.") || $0.contains("You tied Pure Luck.") },
                "Missing finished headline: \(ocr)"
            )
            XCTAssertTrue(ocr.contains { $0.contains("Played today") }, "Missing Played today pill: \(ocr)")
            XCTAssertTrue(
                ocr.contains { $0.contains("New cards in ") && !$0.contains("Pacific") },
                "Missing #15642 hours countdown line: \(ocr)"
            )
            let finishedEllipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: img)
            XCTAssertTrue(finishedEllipses.isEmpty, "Unexpected truncation on finished summary: \(finishedEllipses)")
            if let outDir { try img.pngData()?.write(to: outDir.appendingPathComponent("12619-pr1-finished-light-390.png")) }
            h.tearDown()
        }
    }

    func testEarlierDailyBannerAndHasPlayedCurrentPacificDayRenderCleanlyAt390AndAX5() async throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let outDir = (ProcessInfo.processInfo.environment["BL_15395_RENDER_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_BL_15395_RENDER_DIR"])
            .map { URL(fileURLWithPath: $0, isDirectory: true) }
        if let outDir {
            try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)
        }

        let old = try makeEdition(day: "2026-12-03")
        let later = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-04T08:01:00Z"))
        let suite = "DailyGameEarlierBanner.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(dayPT: "2026-12-03", answers: Array(repeating: 0, count: 15), timedOutIndices: [])
        )
        let vm = DailyGameViewModel12619(loader: { old }, tracker: tracker, runClockLoop: false)
        vm.seedForTesting(old, startAtIndex: 1, answers: [0], phase: .playingCard)
        await vm.reloadIfPacificDayChanged(date: later)
        XCTAssertTrue(vm.newerDailyAvailable)
        XCTAssertFalse(vm.hasPlayedCurrentPacificDay, "Current Pacific day is unplayed even though the open game rolled past midnight")

        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        for (size, suffix) in [
            (DynamicTypeSize.large, "default"),
            (DynamicTypeSize.accessibility5, "ax5"),
        ] {
            let root = NavigationStack {
                DailyGameView12619(vm: vm)
            }
            .environment(\.colorScheme, .light)
            .environment(\.horizontalSizeClass, .compact)
            .frame(width: 390, height: 844)
            let host = hostForMeasurement(root, at: size)
            host.safeAreaRegions = []
            host.overrideUserInterfaceStyle = .light
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
            window.frame = bounds
            window.overrideUserInterfaceStyle = .light
            window.rootViewController = host
            window.isHidden = false
            window.makeKeyAndVisible()
            for _ in 0..<8 {
                host.view.frame = bounds
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.main.run(until: Date().addingTimeInterval(0.03))
            }
            let img = UIGraphicsImageRenderer(bounds: bounds).image { _ in
                _ = host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
            }
            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
            XCTAssertTrue(strings.contains { $0.contains("This is an earlier Daily.") }, "Missing banner copy at \(suffix): \(strings)")
            XCTAssertTrue(strings.contains { $0.contains("Play today") }, "Missing Play today's Daily CTA at \(suffix): \(strings)")
            let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: img)
            XCTAssertTrue(ellipses.isEmpty, "Unexpected truncation in earlier-Daily banner at \(suffix): \(ellipses)")
            if let outDir {
                try img.pngData()?.write(to: outDir.appendingPathComponent("15429-earlier-daily-banner-\(suffix)-390.png"))
            }
            window.isHidden = true
            window.rootViewController = nil
        }
    }

    func testEarlierDailyAndNonTodayRecapOmitNewCardsMidnightPacificLine() async throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let old = try makeEdition(day: "2026-12-03")
        let later = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-04T08:01:00Z"))
        let suite = "DailyGameMidnightLineOmitted.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        tracker.recordBetCheckAnswered()
        let vm = DailyGameViewModel12619(loader: { old }, tracker: tracker, runClockLoop: false)
        vm.seedForTesting(old, startAtIndex: 14, answers: Array(repeating: 0, count: 14), phase: .playingCard)
        await vm.reloadIfPacificDayChanged(date: later)
        XCTAssertTrue(vm.newerDailyAvailable)
        vm.updateSliderGuess(50)
        vm.lockInCurrentAnswer()
        vm.advanceAfterReveal()
        XCTAssertEqual(vm.phase, .finished)
        XCTAssertTrue(vm.newerDailyAvailable)
        XCTAssertFalse(vm.isShowingTodaysDaily)

        let h1 = mountHarness(NavigationStack { DailyGameView12619(vm: vm) }, scheme: .light)
        let strings1 = DailyGameAXTreeCall227.collectScrollAwareStrings(in: h1.host)
        XCTAssertTrue(strings1.contains { $0.contains("This is an earlier Daily.") }, "Expected earlier-Daily banner: \(strings1)")
        XCTAssertTrue(strings1.contains { $0.contains("Play today") }, "Expected Play today CTA: \(strings1)")
        XCTAssertFalse(
            strings1.contains { $0.contains("New cards in ") },
            "Recap after midnight rollover must omit hours countdown line: \(strings1)"
        )
        h1.tearDown()

        let nonToday = DailyGameEdition12619(
            day: "2026-12-02",
            todayDay: "2026-12-03",
            isToday: false,
            editionCode: old.editionCode,
            frozenAt: old.frozenAt,
            pack: old.pack
        )
        let vm2 = DailyGameViewModel12619(loader: { nonToday }, tracker: tracker, runClockLoop: false)
        vm2.seedForTesting(nonToday, startAtIndex: 14, answers: Array(repeating: 0, count: 15), phase: .finished)
        XCTAssertFalse(vm2.isShowingTodaysDaily)

        let h2 = mountHarness(NavigationStack { DailyGameView12619(vm: vm2) }, scheme: .light)
        let strings2 = DailyGameAXTreeCall227.collectScrollAwareStrings(in: h2.host)
        XCTAssertFalse(
            strings2.contains { $0.contains("New cards in ") },
            "Server-marked non-today recap must omit hours countdown line: \(strings2)"
        )
        h2.tearDown()
    }

    func testPartialSecondsAcrossCardsCountTowardsTheBoardTime() async throws {
        let suite = "DailyGameTimeFractions.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        tracker.recordBetCheckAnswered()
        let edition = try makeEdition(day: "2026-12-04")
        let model = DailyGameViewModel12619(loader: { edition }, tracker: tracker)
        let harness = mountHarness(
            DailyGameView12619(vm: model, isSignedIn: false).environment(\.scenePhase, .active),
            scheme: .light
        )
        defer { harness.tearDown() }
        await model.load(expectedDayPT: "2026-12-04")

        // Keep consecutive actions on the main actor, so even a slow simulator
        // cannot run an unrelated whole-second timer callback between them.
        func answerAfterPartOfASecond() {
            Thread.sleep(forTimeInterval: 0.6)
            model.selectTapOption(0)
            model.lockInCurrentAnswer()
            model.advanceAfterReveal()
        }
        answerAfterPartOfASecond()
        answerAfterPartOfASecond()
        XCTAssertEqual(model.answers.count, 2)
        XCTAssertGreaterThanOrEqual(model.submissionStepTimes[0], 1)
    }

    func testReturningPlayersBoardClockStartsWhenDailyIsVisible() async throws {
        let suite = "DailyGameVisibleClock.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        tracker.recordBetCheckAnswered()
        let edition = try makeEdition(day: "2026-12-04")
        let model = DailyGameViewModel12619(loader: { edition }, tracker: tracker)

        // The Play menu preloads this returning player's game without opening it.
        await model.load(expectedDayPT: "2026-12-04")
        XCTAssertEqual(model.phase, .playingCard)
        let hiddenTick = expectation(description: "offscreen menu time never counts")
        hiddenTick.isInverted = true
        let hidden = model.$cardElapsedSeconds.first(where: { $0 > 0 }).sink { _ in hiddenTick.fulfill() }
        await fulfillment(of: [hiddenTick], timeout: 1.5)
        hidden.cancel()
        XCTAssertEqual(model.cardElapsedSeconds, 0)

        let shown = expectation(description: "the first visible card starts recording time")
        let start = model.cardElapsedSeconds
        let visible = model.$cardElapsedSeconds.first(where: { $0 > start }).sink { _ in shown.fulfill() }
        let harness = mountHarness(
            DailyGameView12619(vm: model, isSignedIn: false).environment(\.scenePhase, .active),
            scheme: .light
        )
        defer { harness.tearDown() }
        await fulfillment(of: [shown], timeout: 4)
        visible.cancel()
    }

    func testDailyRequestStartsWhileOptionalDoorExamplesAreStillLoading() async throws {
        let store = PlayDoorExamplesStore14966.shared
        let original = store.examples
        store.seedForTesting([])
        defer { store.seedForTesting(original) }
        let started = expectation(description: "examples are waiting")
        var release: CheckedContinuation<Void, Never>?
        let examples = Task {
            await store.prefetch {
                await withCheckedContinuation { continuation in
                    release = continuation
                    started.fulfill()
                }
                return []
            }
        }
        await fulfillment(of: [started], timeout: 3)

        let blocker = ProductionNetworkBlockerURLProtocol15087.self
        XCTAssertTrue(blocker.isRunningUnderXCTest)
        blocker.installIfRunningUnderXCTest()
        func requestsForToday() -> Int {
            blocker.recordedBlockedRequests.filter {
                $0.method == "GET" && URL(string: $0.urlString)?.path == "/api/guess/today"
            }.count
        }
        let initialCount = requestsForToday()
        let navigation = NavigationCoordinator()
        navigation.dailyGameEnabledForTabRouting = true
        navigation.selectedTab = .play
        let root = DailyGameTabHost12619()
            .environmentObject(navigation)
            .environmentObject(AuthManager(restoreOnInit: false))
            .environment(\.scenePhase, .active)
        let harness = mountHarness(root, scheme: .light)
        defer { harness.tearDown() }
        let dailyStarted = XCTNSPredicateExpectation(
            predicate: NSPredicate { _, _ in requestsForToday() > initialCount }, object: nil
        )
        await fulfillment(of: [dailyStarted], timeout: 3)
        release?.resume()
        await examples.value
    }
    #endif

    func testOpenFinishedGameChangesAtPacificMidnightWithoutAnotherAppearance() async throws {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = DailyGameReturnPing12619.pacificTimeZone
        let justBeforeMidnight = calendar.startOfDay(for: Date()).addingTimeInterval(-0.1)
        let oldDay = DailyGameBadge625A.pacificDayString(for: justBeforeMidnight)
        let previous = try makeEdition(day: oldDay)
        let suite = "DailyGameOpenMidnight.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        let newRequest = expectation(description: "today loads without switching tabs or reopening")
        let model = DailyGameViewModel12619(loader: {
            let next = try await self.makeEdition(day: DailyGameBadge625A.pacificDayString())
            newRequest.fulfill()
            return next
        }, tracker: tracker)
        model.seedForTesting(previous, startAtIndex: 14, answers: Array(repeating: 0, count: 15), phase: .finished)
        await model.reloadIfPacificDayChanged(date: justBeforeMidnight)
        XCTAssertEqual(model.phase, .finished)
        await fulfillment(of: [newRequest], timeout: 2)
        XCTAssertNotEqual(model.edition?.pack.id, oldDay)
    }

    func testPureLuckNamingReplacesTheCoin647C() throws {
        XCTAssertEqual(DailyGameCopy12619.coinCompareTitle, "Pure Luck picked")
        XCTAssertEqual(DailyGameCopy12619.coinSamePick, "Pure Luck picked the same")
        XCTAssertEqual(
            DailyGameCopy12619.cardByCardSummaryLine(playerBetter: 9, pureLuckBetter: 4, level: 2),
            "Card by card: you did better on 9, Pure Luck on 4, level on 2."
        )

        let appRoot = repoRoot().appendingPathComponent("ios/Bain Luck/Bain Luck")
        let fm = FileManager.default
        let enumerator = fm.enumerator(at: appRoot, includingPropertiesForKeys: nil)
        var oldNameHits: [String] = []
        while let url = enumerator?.nextObject() as? URL {
            guard url.pathExtension == "swift" else { continue }
            let raw = try String(contentsOf: url, encoding: .utf8)
            let stripped = raw
                .replacingOccurrences(of: #"/\*[\s\S]*?\*/"#, with: "", options: .regularExpression)
                .replacingOccurrences(of: #"(?m)//.*$"#, with: "", options: .regularExpression)
            if stripped.contains("The Coin") {
                oldNameHits.append(url.lastPathComponent)
            }
        }
        XCTAssertTrue(oldNameHits.isEmpty, "Decision 647: C forbids 'The Coin' in app code: \(oldNameHits)")
    }

    func testIsPlayedTodayInitializedFromLocalCompletionBeforeNetworkCall() {
        let suiteName = "DailyGame12619Tests.Item18.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        let todayPT = "2026-12-04"

        let unplayedVM = DailyGameViewModel12619(
            tracker: tracker,
            runClockLoop: false,
            todayDayPT: todayPT
        )
        XCTAssertFalse(unplayedVM.isPlayedToday)

        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: todayPT,
                answers: Array(repeating: 0, count: 15),
                timedOutIndices: []
            )
        )
        let playedVM = DailyGameViewModel12619(
            tracker: tracker,
            runClockLoop: false,
            todayDayPT: todayPT
        )
        XCTAssertTrue(
            playedVM.isPlayedToday,
            "isPlayedToday must reflect today's saved completion immediately before load() hits the network"
        )
    }

    func testRequestStartedYesterdayCannotReplaceTodaysEdition() async throws {
        let yesterday = try makeEdition(day: "2026-12-03")
        let today = try makeEdition(day: "2026-12-04")
        let before = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-04T07:59:59Z"))
        let after = before.addingTimeInterval(2)
        let suite = "DailyGameRollOver.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let started = expectation(description: "yesterday's request started")
        var release: CheckedContinuation<DailyGameEdition12619, Never>?
        var calls = 0
        let model = DailyGameViewModel12619(
            loader: {
                calls += 1
                if calls > 1 { return today }
                return await withCheckedContinuation {
                    release = $0
                    started.fulfill()
                }
            },
            tracker: DailyGameReturnPing12619(defaults: defaults, sender: nil),
            runClockLoop: false
        )
        let first = Task { await model.reloadIfPacificDayChanged(date: before) }
        await fulfillment(of: [started], timeout: 2)
        await model.reloadIfPacificDayChanged(date: after)
        release?.resume(returning: yesterday)
        await first.value
        XCTAssertEqual(model.edition?.pack.id, "2026-12-04")
        XCTAssertEqual(calls, 2)
    }

    func testReloadIfPacificDayChangedRefreshesFinishedYesterdayEdition() async throws {
        let suiteName = "DailyGame12619Tests.Piece1b.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        tracker.recordBetCheckAnswered()
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: "2026-12-03",
                answers: Array(repeating: 0, count: 15),
                timedOutIndices: []
            )
        )

        let day1Edition = try JSONDecoder().decode(
            DailyGameEdition12619.self,
            from: Data(makeSampleEditionJSON(day: "2026-12-03").utf8)
        )
        let day2Edition = try JSONDecoder().decode(
            DailyGameEdition12619.self,
            from: Data(makeSampleEditionJSON(day: "2026-12-04").utf8)
        )

        var currentServedDay = "2026-12-03"
        var loadCount = 0
        let vm = DailyGameViewModel12619(
            loader: {
                loadCount += 1
                return currentServedDay == "2026-12-03" ? day1Edition : day2Edition
            },
            tracker: tracker,
            runClockLoop: false
        )

        var ptCalendar = Calendar(identifier: .gregorian)
        ptCalendar.timeZone = TimeZone(identifier: "America/Los_Angeles")!
        let dec3Morning = try XCTUnwrap(ptCalendar.date(from: DateComponents(year: 2026, month: 12, day: 3, hour: 9, minute: 0)))
        let dec3Late = try XCTUnwrap(ptCalendar.date(from: DateComponents(year: 2026, month: 12, day: 3, hour: 23, minute: 55)))
        let dec4AfterMidnight = try XCTUnwrap(ptCalendar.date(from: DateComponents(year: 2026, month: 12, day: 4, hour: 0, minute: 1)))

        // Initial load on Dec 3 restores yesterday's finished game.
        await vm.reloadIfPacificDayChanged(date: dec3Morning)
        XCTAssertEqual(loadCount, 1)
        if case .finished = vm.phase {} else {
            XCTFail("Expected finished phase on Dec 3 load, got \(vm.phase)")
        }
        XCTAssertEqual(vm.edition?.pack.id, "2026-12-03")

        // Returning later the same Pacific day does not re-fetch.
        await vm.reloadIfPacificDayChanged(date: dec3Late)
        XCTAssertEqual(loadCount, 1)
        if case .finished = vm.phase {} else {
            XCTFail("Expected finished phase on same-day reload check, got \(vm.phase)")
        }

        // Crossing into the next Pacific day reloads today's new game.
        currentServedDay = "2026-12-04"
        await vm.reloadIfPacificDayChanged(date: dec4AfterMidnight)
        XCTAssertEqual(loadCount, 2)
        XCTAssertEqual(vm.edition?.pack.id, "2026-12-04")
        if case .playingCard = vm.phase {} else {
            XCTFail("Expected playingCard phase after midnight rollover, got \(vm.phase)")
        }
        XCTAssertFalse(vm.isPlayedToday)

        // Guard against stripping the host's day-change wiring.
        let hostSource = try String(
            contentsOf: repoRoot().appendingPathComponent("ios/Bain Luck/Bain Luck/Views/DailyGameView12619.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(hostSource.contains("vm.reloadIfPacificDayChanged()"))
    }

    func testDecodesRealFifteenCardServerSetWithNullSliderCoinTapsAndComputesPureLuckCount() async throws {
        // Matches `GET /api/guess/today` output from `guess_daily.py`:
        // 15 cards (`side: 3, versus: 2, four: 4, leader: 1, chance: 5`) and 15 `coinTaps`
        // where the 5 Hard slider cards carry JSON `null`.
        let serverShapeJSON = """
        {
          "day": "2026-12-04",
          "today_day": "2026-12-04",
          "is_today": true,
          "edition_code": "7Q",
          "frozen_at": "2026-12-04T14:00:00Z",
          "return_forecast_percent": 68,
          "pack": {
            "id": "2026-12-04",
            "code": "7Q",
            "asOf": "Fri Dec 4, 6:00 AM PT",
            "perRound": 5,
            "steps": [
              {"name": "Easy", "how": "Above or below 50%? Which is more likely? One tap each."},
              {"name": "Medium", "how": "Pick one of four."},
              {"name": "Hard", "how": "Slide to the number. Closest wins."}
            ],
            "coinTaps": [0, 0, 0, 0, 1, 1, 0, 2, 2, 3, null, null, null, null, null],
            "topics": ["Odd stuff", "Sports", "Stars"],
            "cards": [
              {"id":"r1","kind":"side","flavor":"side","ours":false,"topic":"Odd stuff","emoji":"🌌","extras":["❄️","🧭"],"prompt":"Green aurora visible from downtown Portland tonight","short":"Portland aurora","context":"Solar kp forecast is modest.","answer":18,"follow_targets":[{"market_id":91001,"short":"Portland aurora","topic":"Odd stuff"}]},
              {"id":"r2","kind":"versus","flavor":"versus","ours":true,"topic":"Odd stuff","emoji":"☄️","prompt":"Which is more likely?","short":"Comet vs trench dive","context":"Viewing window vs vessel schedule.","options":[{"label":"Comet seen without binoculars","short":"Comet","emoji":"🔭","percent":66},{"label":"Research sub reaches 10km","short":"Sub dive","emoji":"🌊","percent":29}],"follow_targets":[{"market_id":91002,"short":"Comet","topic":"Odd stuff"},{"market_id":91003,"short":"Sub dive","topic":"Odd stuff"}]},
              {"id":"r3","kind":"side","flavor":"side","ours":false,"topic":"Stars","emoji":"🏛️","extras":["🖼️","🎟️"],"prompt":"Civic art wing opens on schedule in October","short":"Art wing opens","context":"Structural inspection completed.","answer":72,"follow_targets":[{"market_id":91004,"short":"Art wing","topic":"Stars"}]},
              {"id":"r4","kind":"versus","flavor":"versus","ours":true,"topic":"Sports","emoji":"⛴️","prompt":"Which happens sooner?","short":"Ferry vs rail line","context":"Municipal transit milestones.","options":[{"label":"Electric harbor ferry launches","short":"Ferry","emoji":"⚡","percent":34},{"label":"Mountain tunnel rail opens","short":"Rail line","emoji":"🚆","percent":61}],"follow_targets":[{"market_id":91005,"short":"Ferry","topic":"Sports"},{"market_id":91006,"short":"Rail line","topic":"Sports"}]},
              {"id":"r5","kind":"side","flavor":"side","ours":false,"topic":"Odd stuff","emoji":"🌉","extras":["🎨","🌤️"],"prompt":"North span repaint finishes ahead of winter","short":"Bridge repaint","context":"Crew progress is halfway.","answer":41,"follow_targets":[{"market_id":91007,"short":"Bridge repaint","topic":"Odd stuff"}]},

              {"id":"r6","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"⛵","extras":["💨","🏁"],"prompt":"Chance coastal regatta finishes under four hours","short":"Regatta speed","context":"Trade winds steady at 14 knots.","answer":27,"options":[12,27,45,68],"follow_targets":[{"market_id":91008,"short":"Regatta speed","topic":"Sports"}]},
              {"id":"r7","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"🌋","extras":["🛰️","🪨"],"prompt":"Seismic swarm stays below magnitude four","short":"Calm week","context":"Historical vent monitoring.","answer":54,"options":[8,19,39,54],"follow_targets":[{"market_id":91009,"short":"Calm week","topic":"Odd stuff"}]},
              {"id":"r8","kind":"leader","flavor":"leader","ours":false,"topic":"Stars","emoji":"📚","prompt":"Pick the bestselling fiction imprint","short":"Book imprint","context":"Holiday pre-orders.","independent":false,"options":[{"label":"Oak Press","short":"Oak","emoji":"🌳","percent":44},{"label":"Pine House","short":"Pine","emoji":"🌲","percent":28},{"label":"Birch Books","short":"Birch","emoji":"🍃","percent":17},{"label":"Cedar Editions","short":"Cedar","emoji":"🪵","percent":11}],"follow_targets":[{"market_id":91010,"short":"Book imprint","topic":"Stars"}]},
              {"id":"r9","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"🧪","extras":["🔬","⚗️"],"prompt":"Battery pilot passes thousand-cycle target","short":"Cell test","context":"Bench trials mid-run.","answer":14,"options":[14,33,52,76],"follow_targets":[{"market_id":91011,"short":"Cell test","topic":"Odd stuff"}]},
              {"id":"r10","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"⛷️","extras":["🏔️","🌨️"],"prompt":"Summit bowl opens by next weekend","short":"Bowl open","context":"Snowmaking overnight.","answer":48,"options":[16,29,48,63],"follow_targets":[{"market_id":91012,"short":"Bowl open","topic":"Sports"}]},

              {"id":"r11","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏹","extras":["🎯","🥇"],"prompt":"Top seed holds overall cup lead","short":"Seed holds lead","context":"Two stages remaining.","answer":58,"roastHigh":"Way overconfident on the leader.","roastLow":"Underrating a clean lead.","follow_targets":[{"market_id":91013,"short":"Seed lead","topic":"Sports"}]},
              {"id":"r12","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"🚲","extras":["🛣️","🌱"],"prompt":"Bike-share trips top 500k next month","short":"Bike-share goal","context":"Mild autumn weather.","answer":44,"roastHigh":"Hard to hit in rainy weeks.","roastLow":"Ridership already beats last year.","follow_targets":[{"market_id":91014,"short":"Bike-share","topic":"Odd stuff"}]},
              {"id":"r13","kind":"chance","flavor":"straight","ours":false,"topic":"Stars","emoji":"🎻","extras":["🎼","🏛️"],"prompt":"Symphony hall sells out opening night","short":"Opening night","context":"Single-ticket sales start Monday.","answer":67,"roastHigh":"Nearly full before doors open.","roastLow":"Suburban subscriptions lag a bit.","follow_targets":[{"market_id":91015,"short":"Opening night","topic":"Stars"}]},
              {"id":"r14","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏄","extras":["🌊","☀️"],"prompt":"Break reaches 20 feet during swell alert","short":"Big swell","context":"Buoy readings climbing.","answer":73,"roastHigh":"Expecting a record wall of water.","roastLow":"Far calmer than the forecast.","follow_targets":[{"market_id":91016,"short":"Big swell","topic":"Sports"}]},
              {"id":"r15","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"🪁","extras":["🌬️","🏖️"],"prompt":"Steady 18-knot breeze on festival Saturday","short":"Festival breeze","context":"Marine layer clearing at noon.","answer":49,"roastHigh":"Stronger winds than most years.","roastLow":"Calmer afternoon expected.","follow_targets":[{"market_id":91017,"short":"Festival breeze","topic":"Odd stuff"}]}
            ]
          }
        }
        """

        let data = Data(serverShapeJSON.utf8)
        let edition = try JSONDecoder().decode(DailyGameEdition12619.self, from: data)
        XCTAssertEqual(edition.pack.cards.count, 15)
        XCTAssertEqual(edition.pack.coinTaps?.count, 15)
        let coinTaps = try XCTUnwrap(edition.pack.coinTaps)
        XCTAssertTrue(coinTaps.prefix(10).allSatisfy { $0 != nil })
        XCTAssertTrue(coinTaps.suffix(5).allSatisfy { $0 == nil })

        let counts = Dictionary(grouping: edition.pack.cards, by: \.kind).mapValues(\.count)
        XCTAssertEqual(counts[.chance], 5)
        XCTAssertEqual(counts[.four], 4)
        XCTAssertEqual(counts[.side], 3)
        XCTAssertEqual(counts[.versus], 2)
        XCTAssertEqual(counts[.leader], 1)

        let suiteName = "DailyGame12619Tests.NullableCoinTaps.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
        tracker.recordBetCheckAnswered()
        let vm = DailyGameViewModel12619(
            loader: { edition },
            tracker: tracker,
            runClockLoop: false
        )
        await vm.load(restoreSavedCompletion: false)

        // Tap 10 tap cards (player hits 4: indices 0, 1, 2, 5; misses 3, 4, 6, 7, 8, 9)
        // and lock in 5 slider cards (indices 10..14).
        let playerGuesses = [0, 0, 1, 0, 1, 1, 0, 1, 1, 0, 55, 42, 63, 70, 48]
        for (idx, guess) in playerGuesses.enumerated() {
            if DailyGameScoring12619.isTap(edition.pack.cards[idx]) {
                vm.selectTapOption(guess)
                vm.lockInCurrentAnswer()
                if case let .revealedCard(reveal) = vm.phase {
                    XCTAssertEqual(reveal.coinTapIndex, coinTaps[idx])
                } else {
                    XCTFail("Expected revealedCard for tap card \(idx)")
                }
            } else {
                vm.updateSliderGuess(guess)
                vm.lockInCurrentAnswer()
                if case let .revealedCard(reveal) = vm.phase {
                    XCTAssertNil(reveal.coinTapIndex, "Slider card \(idx) must reveal nil coinTapIndex")
                } else {
                    XCTFail("Expected revealedCard for slider card \(idx)")
                }
            }
            vm.advanceAfterReveal()
            if case .stepComplete = vm.phase {
                vm.advanceToNextStep()
            }
        }

        let comparison = try XCTUnwrap(vm.coinComparison)
        XCTAssertEqual(comparison.totalCards, 15)
        XCTAssertEqual(comparison.playerBetter + comparison.coinBetter + comparison.level, 15)
        XCTAssertTrue(
            DailyGameCopy12619.cardByCardSummaryLine(
                playerBetter: comparison.playerBetter,
                pureLuckBetter: comparison.coinBetter,
                level: comparison.level
            ).hasPrefix("Card by card: you did better on ")
        )
    }
}
