import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Guards `#15642` Slice 1 (`784: A`), Call 310 (5 faults), Call 312 item 1, and Call 313:
/// Send-first finished order, deterministic Pure Luck beat-chance DP, whole-hours countdown,
/// Your group / Everyone today headings + overlap + step points, compact row-action menus,
/// and normalized `"You"` chart series.
@MainActor
final class DailyResultsRebuild15642Slice1Tests: XCTestCase {

    func testPureLuckBeatChanceDPAndHoursCountdownMatchWebsiteRules() throws {
        // Exact DP matches brute-force outcome distribution on a mixed pack (tap + duo + chance).
        let pack = DailyGamePack12619(
            id: "2026-12-10",
            code: "K9",
            asOf: "Thu Dec 10, 6:00 AM PT",
            perRound: 1,
            steps: [
                DailyGameStepInfo12619(name: "Easy", how: "Tap"),
                DailyGameStepInfo12619(name: "Medium", how: "Pick"),
                DailyGameStepInfo12619(name: "Hard", how: "Slide"),
            ],
            coinTaps: [0, 0, nil],
            coinSliders: [nil, nil, 50],
            topics: ["Sports"],
            cards: [
                DailyGameCard12619(
                    id: "c1", kind: .side, topic: "Sports", emoji: "⚽",
                    prompt: "Side card", short: "Side", context: "Context", answer: 30
                ),
                DailyGameCard12619(
                    id: "c2", kind: .four, topic: "Sports", emoji: "⛳",
                    prompt: "Four card", short: "Four", context: "Context",
                    answer: 25, percentOptions: [10, 25, 40, 60]
                ),
                DailyGameCard12619(
                    id: "c3", kind: .chance, topic: "Sports", emoji: "🏒",
                    prompt: "Slider card", short: "Slider", context: "Context", answer: 60
                ),
            ]
        )

        let zeroChance = DailyGameScoring12619.pureLuckBeatChancePerHundred(pack: pack, targetScore: 100)
        XCTAssertEqual(zeroChance, 0)
        XCTAssertEqual(
            DailyGameCopy12619.pureLuckBeatSentence(pack: pack, targetScore: 100),
            "Pure Luck beats 100 less than once in 100."
        )

        let beatsZero = DailyGameScoring12619.pureLuckBeatChancePerHundred(pack: pack, targetScore: 0)
        XCTAssertEqual(beatsZero, 77)
        XCTAssertEqual(
            DailyGameCopy12619.pureLuckBeatSentence(pack: pack, targetScore: 0),
            "Pure Luck beats 0 about 77 times in 100."
        )

        // Pacific whole-hours countdown (never names a time zone).
        let iso = ISO8601DateFormatter()
        let morning = try XCTUnwrap(iso.date(from: "2026-12-10T14:00:00Z")) // 6:00 AM PST -> 18h left
        let lateNight = try XCTUnwrap(iso.date(from: "2026-12-11T07:35:00Z")) // 11:35 PM PST -> 1h left
        XCTAssertEqual(DailyGameCopy12619.hoursUntilNextDailyCards(now: morning), "New cards in 18 hours.")
        XCTAssertEqual(DailyGameCopy12619.hoursUntilNextDailyCards(now: lateNight), "New cards in 1 hour.")
        XCTAssertFalse(DailyGameCopy12619.hoursUntilNextDailyCards(now: morning).contains("Pacific"))
        XCTAssertFalse(DailyGameCopy12619.hoursUntilNextDailyCards(now: morning).contains("PT"))
    }

    func testCall312NormalizesStandInPlayerLabelToYouOnBothResultCharts() throws {
        let edition = try Self.makeEdition()
        let answers = Array(repeating: 0, count: 15)
        let model = DailyGameResultGraphsModelCall213.build(
            pack: edition.pack,
            playerAnswers: answers,
            playerName: "Player 4821",
            coinSliders: edition.pack.coinSliders
        )
        XCTAssertEqual(model.playerName, "You")
        XCTAssertTrue(model.playerPointMarks.allSatisfy { $0.seriesName == "You" })
        XCTAssertTrue(model.playerWinChanceMarks.allSatisfy { $0.seriesName == "You" })

        let namedModel = DailyGameResultGraphsModelCall213.build(
            pack: edition.pack,
            playerAnswers: answers,
            playerName: "Maya",
            coinSliders: edition.pack.coinSliders
        )
        XCTAssertEqual(namedModel.playerName, "Maya")
    }

    func testSendFirstOrderFullOverlapAndNonOverlapRenders390() async throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let edition = try Self.makeEdition()
        let answers: [Int?] = [0, 0, 1, 1, 1, 1, 0, 2, 0, 1, 64, 38, 73, 77, 81]

        // Scenario A: Non-overlap (group has 2 players, Everyone today has 5 players).
        do {
            let suiteName = "Slice1.NonOverlap.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suiteName)!
            defaults.removePersistentDomain(forName: suiteName)
            defer { defaults.removePersistentDomain(forName: suiteName) }

            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let store = DailyGameGroupStore12619(defaults: defaults)
            store.saveBoardName("Maya")
            store.saveKeptGroupCode("crew15642a")
            store.recordSubmitted(groupCode: "crew15642a", dayPT: edition.day, nickname: "Maya", entryId: 101)

            let groupBoard = DailyGameGroupBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                groupCode: "crew15642a",
                entries: [
                    DailyGameGroupBoardEntry12619(
                        entryId: 101,
                        nickname: "Maya",
                        points: 175,
                        stepPoints: [40, 60, 75],
                        stepLabels: ["4 of 5", "4 of 5", "75"],
                        totalTimeSeconds: 42
                    ),
                    DailyGameGroupBoardEntry12619(
                        entryId: 102,
                        nickname: "Devon",
                        points: 140,
                        stepPoints: [30, 45, 65],
                        stepLabels: ["3 of 5", "3 of 5", "65"],
                        totalTimeSeconds: 51
                    ),
                ]
            )
            let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in groupBoard })
            await groupVM.load(groupCode: "crew15642a", day: edition.day)

            let pubBoard = DailyGamePublicBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                steps: [
                    DailyGamePublicBoardStep12619(name: "Easy"),
                    DailyGamePublicBoardStep12619(name: "Medium"),
                    DailyGamePublicBoardStep12619(name: "Hard"),
                ],
                totalCount: 5,
                page: 1,
                pageSize: 20,
                totalPages: 1,
                entries: [
                    DailyGamePublicBoardEntry12619(entryId: 201, rank: 1, nickname: "Alex", points: 195, stepPoints: [40, 60, 95], stepLabels: ["4 of 5", "4 of 5", "95"]),
                    DailyGamePublicBoardEntry12619(entryId: 101, rank: 2, nickname: "Maya", points: 175, stepPoints: [40, 60, 75], stepLabels: ["4 of 5", "4 of 5", "75"]),
                    DailyGamePublicBoardEntry12619(entryId: 202, rank: 3, nickname: "Quinn", points: 160, stepPoints: [30, 45, 85], stepLabels: ["3 of 5", "3 of 5", "85"]),
                    DailyGamePublicBoardEntry12619(entryId: 102, rank: 4, nickname: "Devon", points: 140, stepPoints: [30, 45, 65], stepLabels: ["3 of 5", "3 of 5", "65"]),
                ],
                me: DailyGamePublicBoardEntry12619(entryId: 101, rank: 2, nickname: "Maya", points: 175),
                pureLuck: DailyGamePublicBoardPureLuck12619(rank: 5, points: 95, stepPoints: [20, 30, 45], stepLabels: ["2 of 5", "2 of 5", "45"])
            )
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubBoard })
            await pubVM.load(day: edition.day, page: 1, entryId: 101)

            let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished)

            let view = NavigationStack {
                DailyGameView12619(
                    vm: vm,
                    isSignedIn: false,
                    playerName: "Maya",
                    groupCode: "crew15642a",
                    groupBoardVM: groupVM,
                    groupStore: store,
                    publicBoardVM: pubVM
                )
            }
            let rendered = try await Self.render(view, size: CGSize(width: 390, height: 1500), fileName: "slice1-nonoverlap-390.png")
            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: rendered.host)
            let joined = strings.joined(separator: " | ")

            XCTAssertTrue(joined.contains("You beat Devon, 175 to 140."), "Expected Call 313 beat headline: \(joined)")
            XCTAssertTrue(joined.contains("Pure Luck beats"), "Expected Pure Luck beat sentence: \(joined)")
            XCTAssertTrue(joined.contains("New cards in "), "Expected hours countdown: \(joined)")
            XCTAssertTrue(joined.contains("Your group"), "Expected renamed 'Your group' heading: \(joined)")
            XCTAssertFalse(joined.contains("Group standings"), "Must not use old 'Group standings' heading")
            XCTAssertTrue(joined.contains("2nd of 5 today"), "Expected day rank link: \(joined)")
            XCTAssertTrue(joined.contains("Easy 40"), "Expected step column points in group row: \(joined)")
            XCTAssertTrue(joined.contains("More details"), "Expected folded More details toggle: \(joined)")
            XCTAssertFalse(joined.contains("Step by step"), "Folded breakdown must stay hidden before tap: \(joined)")

            let headlineFrame = try XCTUnwrap(Self.frame(matchingText: "You beat Devon", in: rendered.host, window: rendered.window))
            let sendFrame = try XCTUnwrap(Self.frame(matchingText: "Send challenge", in: rendered.host, window: rendered.window))
            let groupFrame = try XCTUnwrap(Self.frame(matchingText: "Your group", in: rendered.host, window: rendered.window))
            let moreFrame = try XCTUnwrap(Self.frame(matchingText: "More details", in: rendered.host, window: rendered.window))
            XCTAssertLessThan(headlineFrame.maxY, sendFrame.minY, "Send hero must follow headline")
            XCTAssertLessThan(sendFrame.maxY, groupFrame.minY, "Your group must follow Send hero")
            XCTAssertLessThan(groupFrame.maxY, moreFrame.minY, "More details must sit below Your group")

            let expandedView = NavigationStack {
                DailyGameView12619(
                    vm: vm,
                    isSignedIn: false,
                    playerName: "Maya",
                    groupCode: "crew15642a",
                    groupBoardVM: groupVM,
                    groupStore: store,
                    publicBoardVM: pubVM,
                    initialMoreDetailsExpanded15642: true
                )
            }
            let expandedRendered = try await Self.render(expandedView, size: CGSize(width: 390, height: 3650), fileName: "slice1-more-details-390.png")
            let expandedStrings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: expandedRendered.host).joined(separator: " | ")
            XCTAssertTrue(expandedStrings.contains("Step by step"), "Expanded details must show step breakdown: \(expandedStrings)")
            XCTAssertTrue(expandedStrings.contains("Everyone today"), "Expanded details must show Everyone today on non-overlap day: \(expandedStrings)")
            XCTAssertTrue(expandedStrings.contains("your group"), "Everyone today must tag group mates with 'your group': \(expandedStrings)")
        }

        // Scenario B: Full day overlap (group contains every human on Everyone today -> omits Everyone today, shows sentence).
        do {
            let suiteName = "Slice1.FullOverlap.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suiteName)!
            defaults.removePersistentDomain(forName: suiteName)
            defer { defaults.removePersistentDomain(forName: suiteName) }

            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let store = DailyGameGroupStore12619(defaults: defaults)
            store.saveBoardName("Maya")
            store.saveKeptGroupCode("crew15642b")
            store.recordSubmitted(groupCode: "crew15642b", dayPT: edition.day, nickname: "Maya", entryId: 301)

            let groupBoard = DailyGameGroupBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                groupCode: "crew15642b",
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 301, nickname: "Maya", points: 175, totalTimeSeconds: 42),
                    DailyGameGroupBoardEntry12619(entryId: 302, nickname: "Sam", points: 140, totalTimeSeconds: 51),
                ]
            )
            let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in groupBoard })
            await groupVM.load(groupCode: "crew15642b", day: edition.day)

            let pubBoard = DailyGamePublicBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                totalCount: 2,
                page: 1,
                pageSize: 20,
                totalPages: 1,
                entries: [
                    DailyGamePublicBoardEntry12619(entryId: 301, rank: 1, nickname: "Maya", points: 175),
                    DailyGamePublicBoardEntry12619(entryId: 302, rank: 2, nickname: "Sam", points: 140),
                ],
                me: DailyGamePublicBoardEntry12619(entryId: 301, rank: 1, nickname: "Maya", points: 175)
            )
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubBoard })
            await pubVM.load(day: edition.day, page: 1, entryId: 301)

            let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished)

            let view = NavigationStack {
                DailyGameView12619(
                    vm: vm,
                    isSignedIn: false,
                    playerName: "Maya",
                    groupCode: "crew15642b",
                    groupBoardVM: groupVM,
                    groupStore: store,
                    publicBoardVM: pubVM
                )
            }
            let rendered = try await Self.render(view, size: CGSize(width: 390, height: 1300), fileName: "slice1-fulloverlap-390.png")
            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: rendered.host)
            let joined = strings.joined(separator: " | ")
            XCTAssertTrue(joined.contains("You are 1st of 2 today."), "Expected full-overlap rank sentence: \(joined)")
            XCTAssertFalse(joined.contains("Everyone today"), "Full-overlap day must omit Everyone today: \(joined)")
        }
    }

    // MARK: - Helpers

    private struct RenderedHost {
        let host: UIViewController
        let window: UIWindow
    }

    private static func render<V: View>(_ content: V, size: CGSize, fileName: String?) async throws -> RenderedHost {
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = try XCTUnwrap(scenes.first { $0.activationState == .foregroundActive } ?? scenes.first)
        let wrapped = content
            .environment(\.colorScheme, .light)
            .environment(\.horizontalSizeClass, .compact)
            .frame(width: size.width, height: size.height, alignment: .top)
            .background(DS.surface)
        let host = hostForMeasurement(wrapped, at: .large)
        host.view.backgroundColor = UIColor.white
        let window = UIWindow(windowScene: scene)
        window.frame = CGRect(origin: .zero, size: size)
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.frame = window.bounds
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        try? await Task.sleep(nanoseconds: 180_000_000)
        host.view.layoutIfNeeded()

        if let fileName,
           let outRaw = ProcessInfo.processInfo.environment["TEST_RUNNER_BL_SAVE_15642_SLICE1_RENDERS_DIR"]
            ?? ProcessInfo.processInfo.environment["BL_SAVE_15642_SLICE1_RENDERS_DIR"],
           !outRaw.isEmpty {
            let dir = URL(fileURLWithPath: outRaw, isDirectory: true)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2
            let img = UIGraphicsImageRenderer(size: size, format: fmt).image { ctx in
                UIColor.white.setFill()
                ctx.fill(CGRect(origin: .zero, size: size))
                if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) {
                    window.layer.render(in: ctx.cgContext)
                }
            }
            try XCTUnwrap(img.pngData()).write(to: dir.appendingPathComponent(fileName))
        }
        return RenderedHost(host: host, window: window)
    }

    private static func frame(matchingText text: String, in root: NSObject, window: UIWindow) -> CGRect? {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        guard let el = DailyGameAXTreeCall227.element(in: root, matchingLabel: { $0.contains(text) }) else { return nil }
        let r = window.convert(el.accessibilityFrame, from: nil)
        return (!r.isNull && !r.isEmpty) ? r : nil
    }

    private static func makeEdition() throws -> DailyGameEdition12619 {
        let day = DailyGameBadge625A.pacificDayString()
        let json = """
        {
          "day": "\(day)",
          "today_day": "\(day)",
          "is_today": true,
          "edition_code": "K9",
          "frozen_at": "\(day)T14:00:00Z",
          "pack": {
            "id": "\(day)",
            "code": "K9",
            "asOf": "Thu Dec 10, 6:00 AM PT",
            "perRound": 5,
            "steps": [
              {"name": "Easy", "how": "Pick higher or lower."},
              {"name": "Medium", "how": "Pick one of four."},
              {"name": "Hard", "how": "Slide to the number."}
            ],
            "coinTaps": [0, 1, 0, 1, 0, 2, 1, 0, 3, 1, null, null, null, null, null],
            "topics": ["Sports", "Stars", "Odd stuff"],
            "cards": [
              {"id":"e1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"⚽","extras":["🥅"],"prompt":"Home side wins opening match","short":"Home opener","context":"Fixture line.","answer":24},
              {"id":"e2","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"🏀","extras":["🏟️"],"prompt":"Team B clears the second round","short":"Round 2","context":"Roster snapshot.","answer":62},
              {"id":"e3","kind":"side","flavor":"side","ours":false,"topic":"Odd stuff","emoji":"🛰️","extras":["🚀"],"prompt":"Launch occurs before Friday","short":"Rocket launch","context":"Manifest.","answer":12},
              {"id":"e4","kind":"side","flavor":"side","ours":false,"topic":"Stars","emoji":"🎬","extras":["🏆"],"prompt":"Film opens above target","short":"Box office","context":"Box office.","answer":70},
              {"id":"e5","kind":"side","flavor":"side","ours":false,"topic":"Stars","emoji":"🎵","extras":["🎤"],"prompt":"Tour opens in June","short":"Summer tour","context":"Schedule.","answer":74},
              {"id":"m1","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"⛳","extras":["🏆"],"prompt":"Player wins tournament","short":"Golf open","context":"Odds.","answer":15,"options":[7,15,28,42]},
              {"id":"m2","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"🏈","extras":["🏟️"],"prompt":"Conference favorite seeded first","short":"Seed one","context":"Odds.","answer":32,"options":[11,18,26,32]},
              {"id":"m3","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"❄️","extras":["🌡️"],"prompt":"First snow before month end","short":"First snow","context":"Forecast.","answer":68,"options":[35,51,68,84]},
              {"id":"m4","kind":"four","flavor":"four","ours":false,"topic":"Stars","emoji":"📺","extras":["⭐"],"prompt":"Series tops weekly chart","short":"Weekly chart","context":"Ratings.","answer":41,"options":[10,19,24,41]},
              {"id":"m5","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"🚆","extras":["🗺️"],"prompt":"Ridership exceeds target","short":"Transit","context":"Report.","answer":21,"options":[9,21,36,52]},
              {"id":"h1","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏒","extras":["🥅"],"prompt":"Home club reaches playoffs","short":"Playoffs","context":"Standings.","answer":64,"roastHigh":"Bullish.","roastLow":"Conservative."},
              {"id":"h2","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"⚡","extras":["🔋"],"prompt":"Grid share tops 12%","short":"Grid share","context":"Quarterly data.","answer":38,"roastHigh":"Optimistic.","roastLow":"Cautious."},
              {"id":"h3","kind":"chance","flavor":"straight","ours":false,"topic":"Stars","emoji":"🎮","extras":["📀"],"prompt":"Game ships 10M copies","short":"10M copies","context":"Tracking.","answer":73,"roastHigh":"Confident.","roastLow":"Reserved."},
              {"id":"h4","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"⚾","extras":["🏟️"],"prompt":"Club repeats division title","short":"Division title","context":"Projection.","answer":77,"roastHigh":"Steady.","roastLow":"Longshot take."},
              {"id":"h5","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"🌧️","extras":["☔"],"prompt":"Rain measured Friday","short":"Friday rain","context":"Forecast.","answer":81,"roastHigh":"Likely wet.","roastLow":"Dry bet."}
            ]
          }
        }
        """
        let data = try XCTUnwrap(json.data(using: .utf8))
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: data)
    }
}
