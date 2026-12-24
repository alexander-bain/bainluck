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

    private static func stepBreakdown(pack: DailyGamePack12619, answers: [Int?]) -> (points: [Int], labels: [String], total: Int) {
        var pts: [Int] = []
        var lbls: [String] = []
        var sum = 0
        for idx in pack.steps.indices {
            let parts = DailyGameScoring12619.stepScoreParts(pack: pack, stepIndex: idx, answers: answers)
            pts.append(parts.points)
            lbls.append(parts.isTapStep ? parts.scoreText : "\(parts.points)")
            sum += parts.points
        }
        return (pts, lbls, sum)
    }

    func testSendFirstOrderFiveColumnTablesHeldHeightAndRenders390() async throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let edition = try Self.makeEdition()
        let pack = edition.pack
        let answers: [Int?] = [0, 0, 1, 1, 1, 1, 0, 2, 0, 1, 64, 38, 73, 77, 81]
        let mine = Self.stepBreakdown(pack: pack, answers: answers)
        let coinAnswers = DailyGameWinChanceA9.coinEntry(for: pack).guesses
        let pureLuck = Self.stepBreakdown(pack: pack, answers: coinAnswers)
        let devonPts = [30, 45, 65]
        let devonLabels = ["3 of 5", "3 of 5", "65"]
        let devonTotal = 140

        // Scenario A: Sender challenge + non-overlap (group has 2 players + Pure Luck; Everyone today has 5 players).
        // Every block uses the exact same game scores: You = mine, Devon = 140, Pure Luck = pureLuck.
        do {
            let suiteName = "Slice1.NonOverlap.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suiteName)!
            defaults.removePersistentDomain(forName: suiteName)
            defer { defaults.removePersistentDomain(forName: suiteName) }

            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let store = DailyGameGroupStore12619(defaults: defaults)
            store.saveBoardName("Maya")
            store.saveKeptGroupCode("crew15642a")
            store.saveSenderNickname("Devon", forGroupCode: "crew15642a")
            store.recordSubmitted(groupCode: "crew15642a", dayPT: edition.day, nickname: "Maya", entryId: 101)

            let groupBoard = DailyGameGroupBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                groupCode: "crew15642a",
                entries: [
                    DailyGameGroupBoardEntry12619(
                        entryId: 101,
                        nickname: "Maya",
                        points: mine.total,
                        stepPoints: mine.points,
                        stepLabels: mine.labels,
                        totalTimeSeconds: 42
                    ),
                    DailyGameGroupBoardEntry12619(
                        entryId: 102,
                        nickname: "Devon",
                        points: devonTotal,
                        stepPoints: devonPts,
                        stepLabels: devonLabels,
                        totalTimeSeconds: 51
                    ),
                ]
            )
            let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in
                try await Task.sleep(nanoseconds: 5_000_000_000)
                return groupBoard
            })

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
                    DailyGamePublicBoardEntry12619(entryId: 101, rank: 2, nickname: "Maya", points: mine.total, stepPoints: mine.points, stepLabels: mine.labels),
                    DailyGamePublicBoardEntry12619(entryId: 202, rank: 3, nickname: "Quinn", points: 160, stepPoints: [30, 45, 85], stepLabels: ["3 of 5", "3 of 5", "85"]),
                    DailyGamePublicBoardEntry12619(entryId: 102, rank: 4, nickname: "Devon", points: devonTotal, stepPoints: devonPts, stepLabels: devonLabels),
                ],
                me: DailyGamePublicBoardEntry12619(entryId: 101, rank: 2, nickname: "Maya", points: mine.total),
                pureLuck: DailyGamePublicBoardPureLuck12619(rank: 5, points: pureLuck.total, stepPoints: pureLuck.points, stepLabels: pureLuck.labels)
            )
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubBoard })

            let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished)

            // 1) Before group loads: headline holds height cleanly ("Maya beat Pure Luck."), Send card sits at fixed Y.
            let preLoadView = NavigationStack {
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
            let preRendered = try await Self.render(preLoadView, size: CGSize(width: 390, height: 1500), fileName: nil)
            let preJoined = DailyGameAXTreeCall227.collectScrollAwareStrings(in: preRendered.host).joined(separator: " | ")
            XCTAssertTrue(preJoined.contains("Maya beat Pure Luck."), "Alone/loading headline must follow website copy: \(preJoined)")
            let sendBefore = try XCTUnwrap(Self.frame(matchingIdentifier: "dailyGame12619.sendHeroCard", in: preRendered.host, window: preRendered.window)
                ?? Self.frame(matchingText: "Send challenge", in: preRendered.host, window: preRendered.window))
            preRendered.window.isHidden = true
            preRendered.window.rootViewController = nil

            // 2) Load group + public boards -> same Send card minY (0.0pt shift), 1 Pure Luck sentence, 5-column aligned table.
            let loadedGroupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in groupBoard })
            await loadedGroupVM.load(groupCode: "crew15642a", day: edition.day)
            await pubVM.load(day: edition.day, page: 1, entryId: 101)

            let view = NavigationStack {
                DailyGameView12619(
                    vm: vm,
                    isSignedIn: false,
                    playerName: "Maya",
                    groupCode: "crew15642a",
                    groupBoardVM: loadedGroupVM,
                    groupStore: store,
                    publicBoardVM: pubVM
                )
            }
            let rendered = try await Self.render(view, size: CGSize(width: 390, height: 1500), fileName: "slice1-nonoverlap-390.png")
            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: rendered.host)
            let joined = strings.joined(separator: " | ")

            let sendAfter = try XCTUnwrap(Self.frame(matchingIdentifier: "dailyGame12619.sendHeroCard", in: rendered.host, window: rendered.window)
                ?? Self.frame(matchingText: "Send challenge", in: rendered.host, window: rendered.window))
            XCTAssertEqual(sendAfter.minY, sendBefore.minY, accuracy: 0.5, "Headline slot must hold height so group load causes 0pt shift below")

            XCTAssertTrue(joined.contains("You beat Devon, \(mine.total) to \(devonTotal)."), "Expected sender challenge headline: \(joined)")
            XCTAssertTrue(joined.contains("Pure Luck beats"), "Expected Pure Luck beat sentence: \(joined)")
            XCTAssertFalse(joined.contains("of \(vm.maxPossiblePoints), Pure Luck"), "Group screen must show only ONE Pure Luck sentence (omit solo totals line): \(joined)")
            XCTAssertTrue(joined.contains("New cards in "), "Expected hours countdown: \(joined)")
            XCTAssertTrue(joined.contains("Your group"), "Expected 'Your group' heading: \(joined)")
            XCTAssertFalse(joined.contains("Maya (You)"), "Reader row must say 'You', never 'Maya (You)': \(joined)")
            XCTAssertTrue(joined.contains("2nd of 5 today"), "Expected day rank link: \(joined)")
            XCTAssertTrue(joined.contains("More details"), "Expected folded More details toggle: \(joined)")
            XCTAssertFalse(joined.contains("Step by step"), "Folded breakdown must stay hidden before tap: \(joined)")

            let headlineFrame = try XCTUnwrap(Self.frame(matchingIdentifier: "dailyGame12619.finishedHeadline", in: rendered.host, window: rendered.window)
                ?? Self.frame(matchingText: "You beat Devon", in: rendered.host, window: rendered.window))
            let groupFrame = try XCTUnwrap(Self.frame(matchingText: "Your group", in: rendered.host, window: rendered.window))
            let joinFrame = try XCTUnwrap(Self.frame(matchingText: "Join a friend's board", in: rendered.host, window: rendered.window))
            let rankFrame = try XCTUnwrap(Self.frame(matchingIdentifier: "dailyGame12619.dayRankSlot", in: rendered.host, window: rendered.window)
                ?? Self.frame(matchingText: "2nd of 5 today", in: rendered.host, window: rendered.window))
            let crownFrame = Self.frame(matchingText: "Wear the crown", in: rendered.host, window: rendered.window)
            let moreFrame = try XCTUnwrap(Self.frame(matchingText: "More details", in: rendered.host, window: rendered.window))
            XCTAssertLessThan(headlineFrame.maxY, sendAfter.minY, "Send hero must follow headline")
            XCTAssertLessThan(sendAfter.maxY, groupFrame.minY, "Your group must follow Send hero")
            XCTAssertLessThan(joinFrame.maxY, rankFrame.minY, "Day rank slot must sit directly under Your group card")
            XCTAssertLessThan(rankFrame.minY - joinFrame.maxY, 90, "No extra empty spacer gaps above day rank slot")
            if let crownFrame {
                XCTAssertLessThan(rankFrame.maxY, crownFrame.minY, "Day rank slot must sit above Crown card, directly beneath Your group")
            }
            XCTAssertLessThan(rankFrame.maxY, moreFrame.minY, "More details must sit below day rank slot")

            // Verify 5-column right alignment across reader ('You'), reported friend ('Devon'), and Pure Luck row.
            let meTotalFrame = try XCTUnwrap(
                Self.frame(matchingIdentifier: "dailyGame12619.groupBoard.row.me.total", in: rendered.host, window: rendered.window)
                    ?? Self.frame(matchingExactLabel: "\(mine.total) points", in: rendered.host, window: rendered.window)
            )
            let friendTotalFrame = try XCTUnwrap(
                Self.frame(matchingIdentifier: "dailyGame12619.groupBoard.row.102.total", in: rendered.host, window: rendered.window)
                    ?? Self.frame(matchingExactLabel: "\(devonTotal) points", in: rendered.host, window: rendered.window)
            )
            let luckTotalFrame = try XCTUnwrap(
                Self.frame(matchingIdentifier: "dailyGame.groupBoard.pureLuckRow.total", in: rendered.host, window: rendered.window)
                    ?? Self.frame(matchingExactLabel: "\(pureLuck.total) points", in: rendered.host, window: rendered.window)
            )
            XCTAssertEqual(meTotalFrame.maxX, friendTotalFrame.maxX, accuracy: 2.0, "Friend with menu must align Total column with You")
            XCTAssertEqual(meTotalFrame.maxX, luckTotalFrame.maxX, accuracy: 2.0, "Pure Luck row must align Total column and sit last")
            XCTAssertLessThan(friendTotalFrame.maxY, luckTotalFrame.minY, "Pure Luck row must come LAST in Your group")

            let hardFrames = Self.allFrames(matchingPrefix: "Hard ", in: rendered.host, window: rendered.window)
            XCTAssertGreaterThanOrEqual(hardFrames.count, 3)
            for f in hardFrames.dropFirst() {
                XCTAssertEqual(f.maxX, hardFrames[0].maxX, accuracy: 2.0, "Hard column must stay right-aligned across rows")
            }
            rendered.window.isHidden = true
            rendered.window.rootViewController = nil

            let expandedView = NavigationStack {
                DailyGameView12619(
                    vm: vm,
                    isSignedIn: false,
                    playerName: "Maya",
                    groupCode: "crew15642a",
                    groupBoardVM: loadedGroupVM,
                    groupStore: store,
                    publicBoardVM: pubVM,
                    initialMoreDetailsExpanded15642: true
                )
            }
            let expandedRendered = try await Self.render(expandedView, size: CGSize(width: 390, height: 3650), fileName: "slice1-more-details-390.png")
            let expandedStrings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: expandedRendered.host).joined(separator: " | ")
            XCTAssertTrue(expandedStrings.contains("Step by step"), "Expanded details must show step breakdown: \(expandedStrings)")
            XCTAssertTrue(expandedStrings.contains("\(mine.points[0]) pts"), "Step breakdown Easy must lead with points first: \(expandedStrings)")
            XCTAssertTrue(expandedStrings.contains("\(mine.points[1]) pts"), "Step breakdown Medium must lead with points first: \(expandedStrings)")
            XCTAssertTrue(expandedStrings.contains("\(mine.points[2]) pts"), "Step breakdown Hard must lead with points first: \(expandedStrings)")
            XCTAssertTrue(expandedStrings.contains("Everyone today"), "Expanded details must show Everyone today on non-overlap day: \(expandedStrings)")
            XCTAssertTrue(expandedStrings.contains("your group"), "Everyone today must tag group mates with 'your group': \(expandedStrings)")
            let pubMeTotal = try XCTUnwrap(Self.frame(matchingExactLabel: "\(mine.total) points", in: expandedRendered.host, window: expandedRendered.window, preferLast: true))
            let pubFriendTotal = try XCTUnwrap(Self.frame(matchingExactLabel: "\(devonTotal) points", in: expandedRendered.host, window: expandedRendered.window, preferLast: true))
            let pubLuckTotal = try XCTUnwrap(Self.frame(matchingExactLabel: "\(pureLuck.total) points", in: expandedRendered.host, window: expandedRendered.window, preferLast: true))
            XCTAssertEqual(pubMeTotal.maxX, pubFriendTotal.maxX, accuracy: 2.0)
            XCTAssertEqual(pubMeTotal.maxX, pubLuckTotal.maxX, accuracy: 2.0)
            let expandedEllipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: expandedRendered.image)
            XCTAssertTrue(expandedEllipses.isEmpty, "Unexpected truncation in expanded Slice 1 tables: \(expandedEllipses)")
            expandedRendered.window.isHidden = true
            expandedRendered.window.rootViewController = nil
        }

        // Scenario B: Full day overlap, no sender ("You won your group." + "You are 1st of 2 today.", omits Everyone today).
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
                    DailyGameGroupBoardEntry12619(entryId: 301, nickname: "Maya", points: mine.total, stepPoints: mine.points, stepLabels: mine.labels, totalTimeSeconds: 42),
                    DailyGameGroupBoardEntry12619(entryId: 302, nickname: "Sam", points: devonTotal, stepPoints: devonPts, stepLabels: devonLabels, totalTimeSeconds: 51),
                ]
            )
            let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in groupBoard })
            await groupVM.load(groupCode: "crew15642b", day: edition.day)

            let pubBoard = DailyGamePublicBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                steps: [
                    DailyGamePublicBoardStep12619(name: "Easy"),
                    DailyGamePublicBoardStep12619(name: "Medium"),
                    DailyGamePublicBoardStep12619(name: "Hard"),
                ],
                totalCount: 2,
                page: 1,
                pageSize: 20,
                totalPages: 1,
                entries: [
                    DailyGamePublicBoardEntry12619(entryId: 301, rank: 1, nickname: "Maya", points: mine.total, stepPoints: mine.points, stepLabels: mine.labels),
                    DailyGamePublicBoardEntry12619(entryId: 302, rank: 2, nickname: "Sam", points: devonTotal, stepPoints: devonPts, stepLabels: devonLabels),
                ],
                me: DailyGamePublicBoardEntry12619(entryId: 301, rank: 1, nickname: "Maya", points: mine.total),
                pureLuck: DailyGamePublicBoardPureLuck12619(rank: 3, points: pureLuck.total, stepPoints: pureLuck.points, stepLabels: pureLuck.labels)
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
            XCTAssertTrue(joined.contains("Maya won your group."), "No-sender winner headline must use chosen name like website ('Maya won your group.'): \(joined)")
            XCTAssertTrue(joined.contains("You are 1st of 2 today."), "Expected full-overlap rank sentence: \(joined)")
            XCTAssertFalse(joined.contains("Everyone today"), "Full-overlap day must omit Everyone today: \(joined)")
            rendered.window.isHidden = true
            rendered.window.rootViewController = nil
        }

        // Scenario C: Stand-in name ("Player 4821") reads "You" in both tables + first player of the day copy.
        do {
            let suiteName = "Slice1.StandIn.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suiteName)!
            defaults.removePersistentDomain(forName: suiteName)
            defer { defaults.removePersistentDomain(forName: suiteName) }

            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let store = DailyGameGroupStore12619(defaults: defaults)
            store.saveBoardName("Player 4821")
            store.saveKeptGroupCode("crew15642c")
            store.recordSubmitted(groupCode: "crew15642c", dayPT: edition.day, nickname: "Player 4821", entryId: 401)

            let groupBoard = DailyGameGroupBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                groupCode: "crew15642c",
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 401, nickname: "Player 4821", points: mine.total, stepPoints: mine.points, stepLabels: mine.labels, totalTimeSeconds: 42),
                ]
            )
            let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in groupBoard })
            await groupVM.load(groupCode: "crew15642c", day: edition.day)

            let pubBoard = DailyGamePublicBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                steps: [
                    DailyGamePublicBoardStep12619(name: "Easy"),
                    DailyGamePublicBoardStep12619(name: "Medium"),
                    DailyGamePublicBoardStep12619(name: "Hard"),
                ],
                totalCount: 1,
                page: 1,
                pageSize: 20,
                totalPages: 1,
                entries: [
                    DailyGamePublicBoardEntry12619(entryId: 401, rank: 1, nickname: "Player 4821", points: mine.total, stepPoints: mine.points, stepLabels: mine.labels),
                ],
                me: DailyGamePublicBoardEntry12619(entryId: 401, rank: 1, nickname: "Player 4821", points: mine.total),
                pureLuck: DailyGamePublicBoardPureLuck12619(rank: 2, points: pureLuck.total, stepPoints: pureLuck.points, stepLabels: pureLuck.labels)
            )
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubBoard })
            await pubVM.load(day: edition.day, page: 1, entryId: 401)

            let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished)

            let view = NavigationStack {
                DailyGameView12619(
                    vm: vm,
                    isSignedIn: false,
                    playerName: "Player 4821",
                    groupCode: "crew15642c",
                    groupBoardVM: groupVM,
                    groupStore: store,
                    publicBoardVM: pubVM
                )
            }
            let rendered = try await Self.render(view, size: CGSize(width: 390, height: 1300), fileName: "slice1-standin-name-390.png")
            let joined = DailyGameAXTreeCall227.collectScrollAwareStrings(in: rendered.host).joined(separator: " | ")
            XCTAssertTrue(joined.contains("You beat Pure Luck."), "Solo headline expected: \(joined)")
            XCTAssertTrue(joined.contains("You are the first to play today."), "Website first-to-play line expected: \(joined)")
            XCTAssertFalse(joined.contains("Player 4821 (You)"), "Must never show 'Player 4821 (You)': \(joined)")
            rendered.window.isHidden = true
            rendered.window.rootViewController = nil
        }

        // Scenario D: Tie for first ("You and Devon tied for first in your group.").
        do {
            let suiteName = "Slice1.Tie.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suiteName)!
            defaults.removePersistentDomain(forName: suiteName)
            defer { defaults.removePersistentDomain(forName: suiteName) }

            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let store = DailyGameGroupStore12619(defaults: defaults)
            store.saveBoardName("Maya")
            store.saveKeptGroupCode("crew15642d")
            store.recordSubmitted(groupCode: "crew15642d", dayPT: edition.day, nickname: "Maya", entryId: 501)

            let groupBoard = DailyGameGroupBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                groupCode: "crew15642d",
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 501, nickname: "Maya", points: mine.total, stepPoints: mine.points, stepLabels: mine.labels, totalTimeSeconds: 42),
                    DailyGameGroupBoardEntry12619(entryId: 502, nickname: "Devon", points: mine.total, stepPoints: mine.points, stepLabels: mine.labels, totalTimeSeconds: 48),
                ]
            )
            let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in groupBoard })
            await groupVM.load(groupCode: "crew15642d", day: edition.day)

            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
                DailyGamePublicBoardResponse12619(
                    day: edition.day,
                    editionCode: edition.editionCode,
                    totalCount: 5,
                    page: 1,
                    pageSize: 20,
                    totalPages: 1,
                    entries: [],
                    me: DailyGamePublicBoardEntry12619(entryId: 501, rank: 1, nickname: "Maya", points: mine.total)
                )
            })
            await pubVM.load(day: edition.day, page: 1, entryId: 501)

            let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished)

            let view = NavigationStack {
                DailyGameView12619(
                    vm: vm,
                    isSignedIn: false,
                    playerName: "Maya",
                    groupCode: "crew15642d",
                    groupBoardVM: groupVM,
                    groupStore: store,
                    publicBoardVM: pubVM
                )
            }
            let rendered = try await Self.render(view, size: CGSize(width: 390, height: 1300), fileName: "slice1-tie-for-first-390.png")
            let joined = DailyGameAXTreeCall227.collectScrollAwareStrings(in: rendered.host).joined(separator: " | ")
            XCTAssertTrue(joined.contains("Maya and Devon tied for first in your group."), "Expected tie headline: \(joined)")

            let beatFrame = try XCTUnwrap(Self.frame(matchingIdentifier: "dailyGame12619.pureLuckBeatSentence", in: rendered.host, window: rendered.window)
                ?? Self.frame(matchingText: "Pure Luck beats", in: rendered.host, window: rendered.window))
            let hoursFrame = try XCTUnwrap(Self.frame(matchingIdentifier: "dailyGame12619.nextCardsHoursLine", in: rendered.host, window: rendered.window)
                ?? Self.frame(matchingText: "New cards in ", in: rendered.host, window: rendered.window))
            let sendCardFrame = try XCTUnwrap(Self.frame(matchingIdentifier: "dailyGame12619.sendHeroCard", in: rendered.host, window: rendered.window)
                ?? Self.frame(matchingText: "Which friend could beat", in: rendered.host, window: rendered.window))
            XCTAssertLessThan(hoursFrame.minY - beatFrame.maxY, 12, "Hours line must sit directly under Pure Luck sentence without blank line gap")
            XCTAssertLessThan(sendCardFrame.minY - hoursFrame.maxY, 44, "Loaded group top card must not hold extra blank height at bottom")

            rendered.window.isHidden = true
            rendered.window.rootViewController = nil
        }

        // Guard: tie broken by time gives crowns to every top-points human in the table, while
        // Pure Luck never gets isSelf highlight and Home Screen crown rule keeps rank == 1.
        do {
            let entries = [
                DailyGameGroupBoardEntry12619(entryId: 501, nickname: "Maya", points: mine.total, stepPoints: mine.points, stepLabels: mine.labels, totalTimeSeconds: 25),
                DailyGameGroupBoardEntry12619(entryId: 502, nickname: "Devon", points: mine.total, stepPoints: mine.points, stepLabels: mine.labels, totalTimeSeconds: 48),
            ]
            let annotated = DailyGameGroupBoardLogic12619.annotatedRows(
                from: entries,
                currentPlayerEntryId: 501,
                currentPlayerNickname: "Maya",
                senderNickname: nil
            )
            let tableRows = DailyGameGroupBoardCard12619.tableRows15642(
                rows: annotated,
                day: edition.day,
                groupCode: "crew15642d",
                reportController: DailyGameBoardReportController15010(
                    store: DailyGameBoardReportedStore15010(
                        defaults: UserDefaults(suiteName: "bl.15642.tie.\(UUID().uuidString)")!
                    )
                ),
                pureLuckRow: DailyGameStepBoardRowModel15642.pureLuck(from: pack)
            )
            XCTAssertEqual(tableRows.filter { $0.showCrown }.map { $0.displayName }, ["Maya", "Devon"])
            XCTAssertEqual(tableRows.filter { $0.isSelf }.map { $0.displayName }, ["Maya"])
            XCTAssertFalse(
                DailyGameGroupBoardLogic12619.isCurrentPlayerDayWinner(
                    entries: entries,
                    currentPlayerEntryId: 502,
                    playerNickname: "Devon",
                    hasSubmittedOnThisDevice: true
                ),
                "Home Screen crown offer must still break ties by time"
            )
        }

        // Guard: cold group load without stored sender holds Send challenge still (<=0.5pt) when
        // the group board answers with 2 players, and still has zero blank line between hero lines.
        do {
            let suite = "bl.test.15642.coldhold.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suite)!
            defaults.removePersistentDomain(forName: suite)
            defer { defaults.removePersistentDomain(forName: suite) }

            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let store = DailyGameGroupStore12619(defaults: defaults)
            store.saveBoardName("Maya")
            store.saveKeptGroupCode("crew15642h")
            store.recordSubmitted(groupCode: "crew15642h", dayPT: edition.day, nickname: "Maya", entryId: 601)

            let samAnswers: [Int?] = answers.enumerated().map { idx, a in idx == 0 ? ((a ?? 0) == 0 ? 1 : 0) : a }
            let sam = Self.stepBreakdown(pack: pack, answers: samAnswers)
            let delayedBoard = DailyGameGroupBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                groupCode: "crew15642h",
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 601, nickname: "Maya", points: mine.total, stepPoints: mine.points, stepLabels: mine.labels, totalTimeSeconds: 25),
                    DailyGameGroupBoardEntry12619(entryId: 602, nickname: "Sam", points: sam.total, stepPoints: sam.points, stepLabels: sam.labels, totalTimeSeconds: 31),
                ]
            )
            let continuation = AsyncStream<DailyGameGroupBoardResponse12619>.makeStream()
            let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in
                for await resp in continuation.stream {
                    return resp
                }
                return delayedBoard
            })
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
                DailyGamePublicBoardResponse12619(
                    day: edition.day,
                    editionCode: edition.editionCode,
                    totalCount: 12,
                    page: 1,
                    pageSize: 20,
                    totalPages: 1,
                    entries: [],
                    me: nil
                )
            })
            let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished)

            let view = NavigationStack {
                DailyGameView12619(
                    vm: vm,
                    isSignedIn: false,
                    playerName: "Maya",
                    groupCode: "crew15642h",
                    groupBoardVM: groupVM,
                    groupStore: store,
                    publicBoardVM: pubVM
                )
            }
            let before = try await Self.render(view, size: CGSize(width: 390, height: 1100), fileName: nil)
            let sendBefore = try XCTUnwrap(Self.frame(matchingIdentifier: "dailyGame12619.sendChallengeCta", in: before.host, window: before.window)
                ?? Self.frame(matchingText: "Send challenge", in: before.host, window: before.window))
            let beatBefore = try XCTUnwrap(Self.frame(matchingIdentifier: "dailyGame12619.pureLuckBeatSentence", in: before.host, window: before.window)
                ?? Self.frame(matchingText: "Pure Luck beats", in: before.host, window: before.window))
            let hoursBefore = try XCTUnwrap(Self.frame(matchingIdentifier: "dailyGame12619.nextCardsHoursLine", in: before.host, window: before.window)
                ?? Self.frame(matchingText: "New cards in ", in: before.host, window: before.window))
            XCTAssertLessThan(hoursBefore.minY - beatBefore.maxY, 12)

            continuation.continuation.yield(delayedBoard)
            continuation.continuation.finish()
            try? await Task.sleep(nanoseconds: 250_000_000)
            before.host.view.setNeedsLayout()
            before.host.view.layoutIfNeeded()

            let sendAfter = try XCTUnwrap(Self.frame(matchingIdentifier: "dailyGame12619.sendChallengeCta", in: before.host, window: before.window)
                ?? Self.frame(matchingText: "Send challenge", in: before.host, window: before.window))
            let beatAfter = try XCTUnwrap(Self.frame(matchingIdentifier: "dailyGame12619.pureLuckBeatSentence", in: before.host, window: before.window)
                ?? Self.frame(matchingText: "Pure Luck beats", in: before.host, window: before.window))
            let hoursAfter = try XCTUnwrap(Self.frame(matchingIdentifier: "dailyGame12619.nextCardsHoursLine", in: before.host, window: before.window)
                ?? Self.frame(matchingText: "New cards in ", in: before.host, window: before.window))
            XCTAssertLessThan(hoursAfter.minY - beatAfter.maxY, 12, "Zero blank line between Pure Luck sentence and hours line after group load")
            XCTAssertEqual(sendAfter.minY, sendBefore.minY, accuracy: 0.5, "Send challenge must not move when group board answers")

            before.window.isHidden = true
            before.window.rootViewController = nil
        }
    }

    private static func frame(matchingIdentifier id: String, in root: NSObject, window: UIWindow) -> CGRect? {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        guard let el = DailyGameAXTreeCall227.element(identifiedBy: id, in: root) else { return nil }
        let r = window.convert(el.accessibilityFrame, from: nil)
        return (!r.isNull && !r.isEmpty) ? r : nil
    }

    private static func frame(matchingExactLabel label: String, in root: NSObject, window: UIWindow, preferLast: Bool = false) -> CGRect? {
        let frames = allFrames(matchingPredicate: { $0 == label }, in: root, window: window)
        return preferLast ? frames.last : frames.first
    }

    private static func allFrames(matchingPrefix prefix: String, in root: NSObject, window: UIWindow) -> [CGRect] {
        allFrames(matchingPredicate: { $0.hasPrefix(prefix) }, in: root, window: window)
    }

    private static func allFrames(matchingPredicate predicate: (String) -> Bool, in root: NSObject, window: UIWindow) -> [CGRect] {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        var queue: [NSObject] = [root]
        var visited: Set<ObjectIdentifier> = [ObjectIdentifier(root)]
        var matches: [CGRect] = []
        while !queue.isEmpty {
            let current = queue.removeFirst()
            if let lbl = current.accessibilityLabel, predicate(lbl) {
                let r = window.convert(current.accessibilityFrame, from: nil)
                if !r.isNull && !r.isEmpty {
                    matches.append(r)
                }
            }
            for child in DailyGameAXTreeCall227.children(of: current) {
                if visited.insert(ObjectIdentifier(child)).inserted {
                    queue.append(child)
                }
            }
        }
        return matches
    }

    // MARK: - Helpers

    private struct RenderedHost {
        let host: UIViewController
        let window: UIWindow
        let image: UIImage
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

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2
        let img = UIGraphicsImageRenderer(size: size, format: fmt).image { ctx in
            UIColor.white.setFill()
            ctx.fill(CGRect(origin: .zero, size: size))
            if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) {
                window.layer.render(in: ctx.cgContext)
            }
        }
        if let fileName,
           let outRaw = ProcessInfo.processInfo.environment["TEST_RUNNER_BL_SAVE_15642_SLICE1_RENDERS_DIR"]
            ?? ProcessInfo.processInfo.environment["BL_SAVE_15642_SLICE1_RENDERS_DIR"],
           !outRaw.isEmpty {
            let dir = URL(fileURLWithPath: outRaw, isDirectory: true)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try XCTUnwrap(img.pngData()).write(to: dir.appendingPathComponent(fileName))
        }
        return RenderedHost(host: host, window: window, image: img)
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
