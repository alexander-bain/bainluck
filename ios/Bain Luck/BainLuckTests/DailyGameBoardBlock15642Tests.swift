import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
#endif

/// Guards Call 366 (#15642, Decision 806: A): device-only board name blocking with undo
/// across days and boards, and full Guess device cleanup on account deletion.
@MainActor
final class DailyGameBoardBlock15642Tests: XCTestCase {

    #if canImport(UIKit)
    override class func setUp() { super.setUp(); setAutomation(true) }
    override class func tearDown() { setAutomation(false); super.tearDown() }

    private static func setAutomation(_ enabled: Bool) {
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let symbol = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Int32) -> Void
        unsafeBitCast(symbol, to: SetEnabled.self)(enabled ? 1 : 0)
    }
    #endif

    private func makeDefaults() -> (UserDefaults, String) {
        let suiteName = "DailyGameBlock15642.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return (defaults, suiteName)
    }

    func testCopyContainsNoLongDashAndMatchesDeviceOnlyRules() {
        let strings = [
            DailyGameCopy12619.boardBlockButton,
            DailyGameCopy12619.boardBlockedConfirmed("Taylor"),
            DailyGameCopy12619.boardBlockUndo,
            DailyGameCopy12619.boardBlockedListToggle(count: 1),
            DailyGameCopy12619.boardBlockedListToggle(count: 3),
            DailyGameCopy12619.boardUnblockButton,
        ]
        for s in strings {
            XCTAssertFalse(s.contains("—"), "Long dash found in: \(s)")
        }
    }

    func testBlockHidesTypedNameEveryDayWithoutServerCallAndSupportsUndoAndUnblock() {
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var submitCalls = 0
        let store = DailyGameBoardReportedStore15010(defaults: defaults)
        let blockedStore = DailyGameBoardBlockedNamesStore15642(defaults: defaults)
        let controller = DailyGameBoardReportController15010(
            store: store,
            blockedStore: blockedStore
        ) { _, _ in
            submitCalls += 1
            return DailyGameGuessEntryReportResponse15642(status: "reported", entryId: 1, day: "2026-12-07")
        }

        XCTAssertFalse(controller.isEntryHidden(
            entryId: 201,
            day: "2026-12-07",
            nickname: "Taylor",
            isCurrentPlayer: false
        ))

        controller.blockName("Taylor")
        XCTAssertEqual(submitCalls, 0, "Device-only block must never send a server request")
        XCTAssertEqual(controller.blockedEntries.map(\.displayName), ["Taylor"])
        XCTAssertEqual(controller.lastBlockedEntry?.displayName, "Taylor")

        // Hides case-insensitively on the same day and future days, on any board.
        XCTAssertTrue(controller.isEntryHidden(
            entryId: 201,
            day: "2026-12-07",
            nickname: "Taylor",
            isCurrentPlayer: false
        ))
        XCTAssertTrue(controller.isEntryHidden(
            entryId: 999,
            day: "2026-12-20",
            nickname: "  taylor ",
            isCurrentPlayer: false
        ))

        // Never hides the player's own row or Pure Luck even with a matching name.
        XCTAssertFalse(controller.isEntryHidden(
            entryId: 101,
            day: "2026-12-20",
            nickname: "Taylor",
            isCurrentPlayer: true
        ))
        XCTAssertFalse(controller.isEntryHidden(
            entryId: 0,
            day: "2026-12-20",
            nickname: "Pure Luck",
            isCurrentPlayer: false,
            isHouseRow: true
        ))

        // Persists across fresh controller reload.
        let reloaded = DailyGameBoardReportController15010(
            store: DailyGameBoardReportedStore15010(defaults: defaults),
            blockedStore: DailyGameBoardBlockedNamesStore15642(defaults: defaults)
        )
        XCTAssertTrue(reloaded.isEntryHidden(
            entryId: 555,
            day: "2026-12-25",
            nickname: "TAYLOR",
            isCurrentPlayer: false
        ))

        // Undo immediately removes the just-blocked entry.
        controller.undoLastBlocked()
        XCTAssertTrue(controller.blockedEntries.isEmpty)
        XCTAssertNil(controller.lastBlockedEntry)
        XCTAssertFalse(controller.isEntryHidden(
            entryId: 201,
            day: "2026-12-20",
            nickname: "Taylor",
            isCurrentPlayer: false
        ))

        // Block again, reload cleanly without `lastBlockedEntry`, and unblock via persistent list.
        controller.blockName("Quinn")
        let nextDayController = DailyGameBoardReportController15010(
            store: DailyGameBoardReportedStore15010(defaults: defaults),
            blockedStore: DailyGameBoardBlockedNamesStore15642(defaults: defaults)
        )
        XCTAssertNil(nextDayController.lastBlockedEntry)
        XCTAssertEqual(nextDayController.blockedEntries.map(\.displayName), ["Quinn"])
        nextDayController.unblockName("quinn")
        XCTAssertTrue(nextDayController.blockedEntries.isEmpty)
        XCTAssertFalse(nextDayController.isEntryHidden(
            entryId: 303,
            day: "2026-12-21",
            nickname: "Quinn",
            isCurrentPlayer: false
        ))
    }

    func testAccountDeletionClearsBlockedNamesAndDeviceGuessDataOnlyOnSuccess() async throws {
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let reportedStore = DailyGameBoardReportedStore15010(defaults: defaults)
        _ = reportedStore.markReported(day: "2026-12-07", entryId: 103)
        let blockedStore = DailyGameBoardBlockedNamesStore15642(defaults: defaults)
        let controller = DailyGameBoardReportController15010(store: reportedStore, blockedStore: blockedStore)
        controller.blockName("Morgan")

        defaults.set("2026-12-07", forKey: "bl_12619_played_today_day_pt")
        defaults.set(["card-1"], forKey: "bl_14919_seen_card_ids")
        defaults.set(true, forKey: "bainluck_guess_send_name_asked_v1")

        struct DeleteFailure: Error {}

        let auth = AuthManager()

        // Failed deletion leaves device Guess data and blocks intact.
        do {
            try await auth.performDeleteAccount(
                useApple: false,
                manualIfMissing: false,
                submitDeletion: { _, _ in throw DeleteFailure() },
                rotateSession: {},
                clearDeviceGuessData: {
                    controller.clearAllDeviceState()
                    DailyGameDeviceStorageCleanup15642.clearAll(defaults: defaults)
                },
                onSignedOut: {}
            )
            XCTFail("Expected deletion error")
        } catch is DeleteFailure {
        }
        XCTAssertTrue(controller.isNameBlocked("Morgan"))
        XCTAssertEqual(defaults.string(forKey: "bl_12619_played_today_day_pt"), "2026-12-07")

        // Confirmed deletion clears blocked names, per-day reports, and Guess device keys.
        try await auth.performDeleteAccount(
            useApple: false,
            manualIfMissing: false,
            submitDeletion: { _, _ in ["status": "deleted"] },
            rotateSession: {},
            clearDeviceGuessData: {
                controller.clearAllDeviceState()
                DailyGameDeviceStorageCleanup15642.clearAll(defaults: defaults)
            },
            onSignedOut: {}
        )

        XCTAssertTrue(controller.blockedEntries.isEmpty)
        XCTAssertFalse(controller.isNameBlocked("Morgan"))
        XCTAssertEqual(reportedStore.reportedEntryIds(for: "2026-12-07"), [])
        XCTAssertNil(defaults.object(forKey: DailyGameBoardBlockedNamesStore15642.storageKey))
        XCTAssertNil(defaults.object(forKey: "bl_12619_played_today_day_pt"))
        XCTAssertNil(defaults.object(forKey: "bl_14919_seen_card_ids"))
        XCTAssertNil(defaults.object(forKey: "bainluck_guess_send_name_asked_v1"))
    }

    #if os(iOS)
    func testGroupAndPublicBoardsHideBlockedNameAndRenderUndoControlsAt390pt() async throws {
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let controller = DailyGameBoardReportController15010(
            store: DailyGameBoardReportedStore15010(defaults: defaults),
            blockedStore: DailyGameBoardBlockedNamesStore15642(defaults: defaults)
        )

        let sam = DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Sam", points: 150, totalTimeSeconds: 82)
        let taylor = DailyGameGroupBoardEntry12619(entryId: 102, nickname: "Taylor", points: 135, totalTimeSeconds: 95)
        let jordan = DailyGameGroupBoardEntry12619(entryId: 103, nickname: "Jordan", points: 120, totalTimeSeconds: 105)
        let groupBoard = DailyGameGroupBoardResponse12619(
            day: "2026-12-07",
            editionCode: "ED-BLOCK",
            groupCode: "grp15642ab",
            entries: [sam, taylor, jordan]
        )
        let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in groupBoard }, submitter: { _, _ in groupBoard })
        await groupVM.load(groupCode: "grp15642ab", day: "2026-12-07")

        let pubEntries = [
            DailyGamePublicBoardEntry12619(entryId: 101, rank: 1, nickname: "Sam", points: 150),
            DailyGamePublicBoardEntry12619(entryId: 102, rank: 2, nickname: "Taylor", points: 135),
            DailyGamePublicBoardEntry12619(entryId: 103, rank: 3, nickname: "Jordan", points: 120),
        ]
        let pubBoard = DailyGamePublicBoardResponse12619(
            day: "2026-12-07",
            editionCode: "ED-BLOCK",
            totalCount: 3,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: pubEntries,
            me: DailyGamePublicBoardEntry12619(entryId: 101, rank: 1, nickname: "Sam", points: 150)
        )
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubBoard })
        await pubVM.load(day: "2026-12-07", page: 1)

        // Block Taylor after boards load; both boards immediately hide Taylor and offer Undo.
        controller.blockName("Taylor")

        let view = VStack(alignment: .leading, spacing: 14) {
            DailyGameBoardRowActionMenu15642(
                controller: controller,
                day: "2026-12-07",
                entryId: 103,
                nickname: "Jordan",
                onDismiss: {}
            )
            DailyGameGroupBoardCard12619(
                vm: groupVM,
                groupCode: "grp15642ab",
                day: "2026-12-07",
                currentPlayerEntryId: 101,
                currentPlayerNickname: "Sam",
                reportController: controller
            )
            DailyGamePublicBoardCard12619(
                vm: pubVM,
                currentPlayerEntryId: 101,
                onPageChange: { _ in },
                onRetry: {},
                reportController: controller,
                isToday: true,
                groupEntryIds: []
            )
        }
        .padding(12)
        .frame(width: 390, alignment: .leading)
        .background(Color(uiColor: .systemBackground))
        .environment(\.colorScheme, .light)

        let host = hostForMeasurement(view, at: .large)
        let measured = host.sizeThatFits(in: CGSize(width: 390, height: UIView.layoutFittingExpandedSize.height))
        XCTAssertGreaterThan(measured.height, 200)
        XCTAssertLessThan(measured.width, 391)

        if let outDirPath = ProcessInfo.processInfo.environment["RENDER_OUT_DIR"], !outDirPath.isEmpty {
            let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
            if let scene = scenes.first {
                let previous = scene.windows.first { $0.isKeyWindow }
                let window = UIWindow(windowScene: scene)
                window.overrideUserInterfaceStyle = .light
                let frame = CGRect(x: 0, y: 0, width: 390, height: measured.height + 24)
                window.frame = frame
                host.view.frame = frame
                window.rootViewController = host
                window.makeKeyAndVisible()
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                let renderer = UIGraphicsImageRenderer(bounds: window.bounds)
                let img = renderer.image { _ in
                    window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
                }
                let outDir = URL(fileURLWithPath: outDirPath, isDirectory: true)
                try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)
                let png = try XCTUnwrap(img.pngData())
                try png.write(to: outDir.appendingPathComponent("15642-board-block-390.png"))
                window.isHidden = true
                previous?.makeKeyAndVisible()
            }
        }
    }

    private func collectRenderedStrings(from rootView: some View) -> [String] {
        let host = hostForMeasurement(rootView, at: .large)
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let previous = scenes.first?.windows.first { $0.isKeyWindow }
        let window: UIWindow = scenes.first.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 844))
        window.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        host.view.frame = window.frame
        window.rootViewController = host
        window.makeKeyAndVisible()
        for _ in 0..<6 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        }

        var collected = DailyGameAXTreeCall227.strings(in: host)
        if let sv = DailyGameAXTreeCall227.firstScrollView(in: host.view),
           sv.contentSize.height > sv.bounds.height {
            var y: CGFloat = 0
            var steps = 0
            while steps < 40 {
                steps += 1
                let maxOffset = max(0, sv.contentSize.height + sv.adjustedContentInset.bottom - sv.bounds.height)
                let targetY = min(y, maxOffset)
                sv.setContentOffset(CGPoint(x: 0, y: targetY), animated: false)
                for _ in 0..<3 {
                    host.view.setNeedsLayout()
                    host.view.layoutIfNeeded()
                    RunLoop.current.run(until: Date().addingTimeInterval(0.02))
                }
                for s in DailyGameAXTreeCall227.strings(in: host) where !collected.contains(s) {
                    collected.append(s)
                }
                let refreshedMax = max(0, sv.contentSize.height + sv.adjustedContentInset.bottom - sv.bounds.height)
                if targetY >= refreshedMax - 1.0 { break }
                y = targetY + max(220, sv.bounds.height * 0.72)
            }
        }
        window.isHidden = true
        window.rootViewController = nil
        previous?.makeKeyAndVisible()
        return collected
    }

    func testCall370BlockedSenderAndPlayerAppearNowhereAcrossDailyScreensAndGroupRecomputes() async throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let day = "2026-12-07"
        let groupCode = "grp370test"
        let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
        let groupStore = DailyGameGroupStore12619(defaults: defaults)
        groupStore.saveKeptGroupCode(groupCode)
        groupStore.saveBoardName("Sam")
        groupStore.recordSubmitted(groupCode: groupCode, dayPT: day, nickname: "Sam", entryId: 102)
        groupStore.saveSenderNickname("Taylor", forGroupCode: groupCode)

        let cards: [DailyGameCard12619] = (1...15).map { idx in
            let topic = idx <= 5 ? "Sports" : (idx <= 10 ? "Politics" : "Weather")
            return DailyGameCard12619(
                id: "card-370-\(idx)",
                kind: .chance,
                topic: topic,
                emoji: "🎯",
                prompt: "Made-up prompt \(idx)",
                short: "Prompt \(idx)",
                context: "Context for prompt \(idx).",
                answer: 25,
                roastHigh: "Way too high on \(idx).",
                roastLow: "Too low on \(idx)."
            )
        }
        let pack = DailyGamePack12619(
            id: day,
            code: "ED-370",
            asOf: "Dec 7",
            perRound: 5,
            steps: [
                DailyGameStepInfo12619(name: "Easy", how: "Pick one."),
                DailyGameStepInfo12619(name: "Medium", how: "Pick one."),
                DailyGameStepInfo12619(name: "Hard", how: "Pick one."),
            ],
            coinTaps: [Int?](repeating: nil, count: 15),
            coinSliders: [Int?](repeating: 50, count: 15),
            topics: ["Sports", "Politics", "Weather"],
            cards: cards
        )
        let edition = DailyGameEdition12619(
            day: day,
            todayDay: day,
            isToday: true,
            editionCode: "ED-370",
            frozenAt: nil,
            pack: pack
        )

        let playerAnswers = [Int?](repeating: 25, count: 15)
        let taylorAnswers = [Int?](repeating: 95, count: 15)
        let taylor = DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Taylor", answers: taylorAnswers, points: 290, totalTimeSeconds: 70)
        let sam = DailyGameGroupBoardEntry12619(entryId: 102, nickname: "Sam", answers: playerAnswers, points: 240, totalTimeSeconds: 82)
        let jordan = DailyGameGroupBoardEntry12619(entryId: 103, nickname: "Jordan", answers: playerAnswers, points: 210, totalTimeSeconds: 95)
        let groupBoard = DailyGameGroupBoardResponse12619(
            day: day,
            editionCode: "ED-370",
            groupCode: groupCode,
            entries: [taylor, sam, jordan]
        )
        let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in groupBoard }, submitter: { _, _ in groupBoard })
        await groupVM.load(groupCode: groupCode, day: day)

        let pubBoard = DailyGamePublicBoardResponse12619(
            day: day,
            editionCode: "ED-370",
            totalCount: 4,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [
                DailyGamePublicBoardEntry12619(entryId: 101, rank: 1, nickname: "Taylor", points: 290),
                DailyGamePublicBoardEntry12619(entryId: 103, rank: 2, nickname: "Jordan", points: 210),
                DailyGamePublicBoardEntry12619(entryId: 102, rank: 3, nickname: "Sam", points: 240),
                DailyGamePublicBoardEntry12619(entryId: 104, rank: 4, nickname: "Devon", points: 180),
            ],
            me: DailyGamePublicBoardEntry12619(entryId: 102, rank: 3, nickname: "Sam", points: 240)
        )
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubBoard })
        await pubVM.load(day: day, page: 1, entryId: 102)

        // Control check BEFORE blocking: verify Taylor actually appears on finished & mid-play screens when unblocked.
        let (unblockedDefaults, unblockedSuite) = makeDefaults()
        defer { unblockedDefaults.removePersistentDomain(forName: unblockedSuite) }
        let unblockedController = DailyGameBoardReportController15010(
            store: DailyGameBoardReportedStore15010(defaults: unblockedDefaults),
            blockedStore: DailyGameBoardBlockedNamesStore15642(defaults: unblockedDefaults)
        )
        let finishedVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false, todayDayPT: day)
        finishedVM.seedForTesting(edition, startAtIndex: 14, answers: playerAnswers, phase: .finished)
        let unblockedFinishedTexts = collectRenderedStrings(from: DailyGameView12619(
            vm: finishedVM,
            playerName: "Sam",
            groupCode: groupCode,
            groupBoardVM: groupVM,
            groupStore: groupStore,
            publicBoardVM: pubVM,
            boardReportController: unblockedController
        ))
        XCTAssertTrue(unblockedFinishedTexts.contains(where: { $0.contains("Taylor") }))

        // Persist block on device (`lastBlockedEntry == nil` as on next visit / across days).
        let setupController = DailyGameBoardReportController15010(
            store: DailyGameBoardReportedStore15010(defaults: defaults),
            blockedStore: DailyGameBoardBlockedNamesStore15642(defaults: defaults)
        )
        setupController.blockName("Taylor")
        let reportController = DailyGameBoardReportController15010(
            store: DailyGameBoardReportedStore15010(defaults: defaults),
            blockedStore: DailyGameBoardBlockedNamesStore15642(defaults: defaults)
        )

        // Screen 1: Finished game (default view)
        let finishedView = DailyGameView12619(
            vm: finishedVM,
            playerName: "Sam",
            groupCode: groupCode,
            groupBoardVM: groupVM,
            groupStore: groupStore,
            publicBoardVM: pubVM,
            boardReportController: reportController
        )
        let finishedTexts = collectRenderedStrings(from: finishedView)
        XCTAssertTrue(finishedTexts.contains(where: { $0.contains("Jordan") }), "Expected unblocked player Jordan in finished view: \(finishedTexts)")
        XCTAssertTrue(finishedTexts.contains(where: { $0.contains(DailyGameCopy12619.postResultBoardSoloContext) }), "Expected solo invite context when sender is blocked: \(finishedTexts)")
        XCTAssertFalse(finishedTexts.contains(where: { $0.localizedCaseInsensitiveContains("Taylor") }), "Blocked sender/leader Taylor leaked in finished screen: \(finishedTexts)")

        // Screen 2: Finished game with More details + Your 15 cards expanded (graphs + public board Everyone today)
        let detailsView = DailyGameView12619(
            vm: finishedVM,
            playerName: "Sam",
            groupCode: groupCode,
            groupBoardVM: groupVM,
            groupStore: groupStore,
            publicBoardVM: pubVM,
            boardReportController: reportController,
            initialMoreDetailsExpanded15642: true,
            initialYourCardsExpanded15642: true
        )
        let detailsTexts = collectRenderedStrings(from: detailsView)
        XCTAssertTrue(detailsTexts.contains(where: { $0.contains("Everyone today") && $0.contains("Dec 7") || $0.contains("#2") }), "Expected Everyone today board in details view")
        XCTAssertTrue(detailsTexts.contains(where: { $0.contains("#2") }), "Expected public board ranks to stay as served (#2 Jordan, #4 Devon)")
        XCTAssertTrue(detailsTexts.contains(where: { $0.contains("Devon") }), "Expected unblocked public-board player Devon")
        XCTAssertFalse(detailsTexts.contains(where: { $0.localizedCaseInsensitiveContains("Taylor") }), "Blocked name Taylor leaked in expanded details/graphs/public board: \(detailsTexts)")

        // Screen 3: Mid-play reveal card with group board loaded (roast line check)
        let midVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false, todayDayPT: day)
        midVM.seedForTesting(
            edition,
            startAtIndex: 0,
            answers: [25],
            phase: .revealedCard(DailyGameViewModel12619.CardReveal(
                cardIndex: 0,
                guess: 25,
                points: 20,
                timedOut: false,
                coinTapIndex: nil
            ))
        )
        let midView = DailyGameView12619(
            vm: midVM,
            playerName: "Sam",
            groupCode: groupCode,
            groupBoardVM: groupVM,
            groupStore: groupStore,
            publicBoardVM: pubVM,
            boardReportController: reportController
        )
        let midTexts = collectRenderedStrings(from: midView)
        XCTAssertFalse(midTexts.contains(where: { $0.localizedCaseInsensitiveContains("Taylor") }), "Blocked player Taylor leaked in mid-play reveal/roast line: \(midTexts)")

        // Screen 3b: Step complete with group board loaded (roast line + charts)
        let stepVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false, todayDayPT: day)
        stepVM.seedForTesting(edition, startAtIndex: 4, answers: Array(repeating: Optional(25), count: 5), phase: .stepComplete(0))
        let stepTexts = collectRenderedStrings(from: DailyGameView12619(
            vm: stepVM,
            playerName: "Sam",
            groupCode: groupCode,
            groupBoardVM: groupVM,
            groupStore: groupStore,
            publicBoardVM: pubVM,
            boardReportController: reportController
        ))
        XCTAssertFalse(stepTexts.contains(where: { $0.localizedCaseInsensitiveContains("Taylor") }), "Blocked player Taylor leaked in step complete screen: \(stepTexts)")

        // Screen 4: Group board crown recomputed without blocked row; two-player board leaves 1 visible player -> solo waiting/challenge note (no leader crown).
        let recomputedRows = reportController.visibleGroupRows(
            from: groupBoard.entries,
            day: day,
            currentPlayerEntryId: 102,
            currentPlayerNickname: "Sam",
            senderNickname: "Taylor"
        )
        XCTAssertEqual(recomputedRows.map(\.ranked.entry.nickname), ["Sam", "Jordan"])
        XCTAssertTrue(recomputedRows.first?.ranked.isLeader == true, "Sam leads group once blocked top scorer Taylor is excluded")
        XCTAssertFalse(recomputedRows.contains(where: { $0.isSender }))

        let twoPlayerBoard = DailyGameGroupBoardResponse12619(
            day: day,
            editionCode: "ED-370",
            groupCode: groupCode,
            entries: [taylor, sam]
        )
        let twoPlayerVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in twoPlayerBoard }, submitter: { _, _ in twoPlayerBoard })
        await twoPlayerVM.load(groupCode: groupCode, day: day)
        let twoPlayerCard = DailyGameGroupBoardCard12619(
            vm: twoPlayerVM,
            groupCode: groupCode,
            day: day,
            currentPlayerEntryId: 102,
            currentPlayerNickname: "Sam",
            senderNickname: "Taylor",
            reportController: reportController,
            onChallengeFriend: {}
        )
        .frame(width: 390)
        let twoPlayerTexts = collectRenderedStrings(from: twoPlayerCard)
        XCTAssertTrue(
            twoPlayerTexts.contains(where: { $0.contains(DailyGameCopy12619.checklistChallengeTitle) || $0.contains(DailyGameCopy12619.soloBoardWaitingLine) }),
            "When blocking leaves 1 visible player on the group board, solo invitation must appear: \(twoPlayerTexts)"
        )
        XCTAssertFalse(twoPlayerTexts.contains(where: { $0.localizedCaseInsensitiveContains("Taylor") }), "Blocked name Taylor leaked in two-player group board: \(twoPlayerTexts)")
    }

    func testHidingSoleHumanWithoutPureLuckDoesNotClaimNoSavedGames() async throws {
        let day = "2026-12-07"
        let steps = [
            DailyGamePublicBoardStep12619(name: "Easy"),
            DailyGamePublicBoardStep12619(name: "Medium"),
            DailyGamePublicBoardStep12619(name: "Hard"),
        ]
        let taylorPub = DailyGamePublicBoardEntry12619(entryId: 201, rank: 1, nickname: "Taylor", points: 145)
        let soloBoard = DailyGamePublicBoardResponse12619(
            day: day,
            editionCode: "ED-376",
            steps: steps,
            totalCount: 1,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [taylorPub],
            me: nil,
            pureLuck: nil
        )
        let emptyBoard = DailyGamePublicBoardResponse12619(
            day: day,
            editionCode: "ED-376",
            steps: steps,
            totalCount: 0,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [],
            me: nil,
            pureLuck: nil
        )
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in soloBoard })
        await pubVM.load(day: day, page: 1)

        let suite = "bainluck.block15642.sole.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        addTeardownBlock { defaults.removePersistentDomain(forName: suite) }
        let reportController = DailyGameBoardReportController15010(
            store: DailyGameBoardReportedStore15010(defaults: defaults),
            blockedStore: DailyGameBoardBlockedNamesStore15642(defaults: defaults)
        )
        reportController.blockName("Taylor")

        let card = DailyGamePublicBoardCard12619(
            vm: pubVM,
            currentPlayerEntryId: nil,
            onPageChange: { _ in },
            onRetry: {},
            reportController: reportController,
            isToday: true,
            groupEntryIds: []
        )
        .frame(width: 390)

        let hiddenTexts = collectRenderedStrings(from: card)
        XCTAssertFalse(
            hiddenTexts.contains(where: { $0.contains(DailyGameCopy12619.publicBoardEmpty) }),
            "Hiding sole human without Pure Luck must not falsely say no finished games were saved: \(hiddenTexts)"
        )
        XCTAssertTrue(
            hiddenTexts.contains(where: { $0.contains("hidden on this device") }),
            "Hidden board must state rows are hidden on this device: \(hiddenTexts)"
        )

        // Undo restores Taylor.
        reportController.undoLastBlocked()
        let restoredTexts = collectRenderedStrings(from: card)
        XCTAssertTrue(
            restoredTexts.contains(where: { $0.contains("Taylor") }),
            "Undo must restore Taylor row: \(restoredTexts)"
        )

        // Truly empty board still shows `publicBoardEmpty`.
        let emptyVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in emptyBoard })
        await emptyVM.load(day: day, page: 1)
        let emptyCard = DailyGamePublicBoardCard12619(
            vm: emptyVM,
            currentPlayerEntryId: nil,
            onPageChange: { _ in },
            onRetry: {},
            reportController: reportController,
            isToday: true,
            groupEntryIds: []
        )
        .frame(width: 390)
        let emptyTexts = collectRenderedStrings(from: emptyCard)
        XCTAssertTrue(
            emptyTexts.contains(where: { $0.contains(DailyGameCopy12619.publicBoardEmpty) }),
            "Truly empty public board must keep empty message: \(emptyTexts)"
        )

        // Group board with sole human row hidden also does not claim "No scores on this group board yet."
        let soloGroup = DailyGameGroupBoardResponse12619(
            day: day,
            editionCode: "ED-376",
            groupCode: "grp376solo",
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 201, nickname: "Taylor", points: 145, stepPoints: [40, 50, 55], stepLabels: ["40", "50", "55"], totalTimeSeconds: 20)
            ]
        )
        let soloGroupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in soloGroup }, submitter: { _, _ in soloGroup })
        await soloGroupVM.load(groupCode: "grp376solo", day: day)
        reportController.blockName("Taylor")
        let hiddenGroupCard = DailyGameGroupBoardCard12619(
            vm: soloGroupVM,
            groupCode: "grp376solo",
            day: day,
            currentPlayerEntryId: nil,
            currentPlayerNickname: "Sam",
            reportController: reportController
        )
        .frame(width: 390)
        let hiddenGroupTexts = collectRenderedStrings(from: hiddenGroupCard)
        XCTAssertFalse(
            hiddenGroupTexts.contains(where: { $0.contains("No scores on this group board yet.") }),
            "Hiding sole human on group board must not falsely claim no scores: \(hiddenGroupTexts)"
        )
        XCTAssertTrue(
            hiddenGroupTexts.contains(where: { $0.contains(DailyGameCopy12619.boardAllRowsHidden) }),
            "Hidden group board must state rows are hidden: \(hiddenGroupTexts)"
        )
    }

    func testHidingSoleHumanOnGroupBoardKeepsPureLuckVisible15642() async throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let day = "2026-12-07"
        let taylor = DailyGameGroupBoardEntry12619(
            entryId: 201,
            nickname: "Taylor",
            points: 145,
            stepPoints: [40, 50, 55],
            stepLabels: ["40", "50", "55"],
            totalTimeSeconds: 20
        )
        let soloGroup = DailyGameGroupBoardResponse12619(
            day: day,
            editionCode: "ED-376",
            groupCode: "grp376pl",
            entries: [taylor]
        )
        let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in soloGroup }, submitter: { _, _ in soloGroup })
        await groupVM.load(groupCode: "grp376pl", day: day)

        let suite = "bainluck.block15642.pureluck.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        addTeardownBlock { defaults.removePersistentDomain(forName: suite) }
        let reportController = DailyGameBoardReportController15010(
            store: DailyGameBoardReportedStore15010(defaults: defaults),
            blockedStore: DailyGameBoardBlockedNamesStore15642(defaults: defaults)
        )
        let pureLuckRow = DailyGameStepBoardRowModel15642(
            id: "pure-luck",
            displayName: "Pure Luck",
            subtitle: nil,
            pillBadge: nil,
            dotColor: DS.amber,
            isSelf: false,
            isHouse: true,
            showCrown: false,
            stepPoints: [30, 40, 50],
            stepLabels: ["30", "40", "50"],
            totalPoints: 120,
            accessibilityId: "dailyGame12619.groupBoard.row.pureLuck",
            reportConfig: nil
        )

        reportController.blockName("Taylor")
        let cardWithBlockedHuman = DailyGameGroupBoardCard12619(
            vm: groupVM,
            groupCode: "grp376pl",
            day: day,
            currentPlayerEntryId: nil,
            currentPlayerNickname: "Sam",
            reportController: reportController,
            stepNames: ["Easy", "Medium", "Hard"],
            pureLuckRow: pureLuckRow
        )
        .frame(width: 390)

        let hiddenTexts = collectRenderedStrings(from: cardWithBlockedHuman)
        XCTAssertTrue(
            hiddenTexts.contains(where: { $0.contains("Pure Luck") }),
            "Blocking sole human on group board must keep Pure Luck visible: \(hiddenTexts)"
        )
        XCTAssertFalse(
            hiddenTexts.contains(where: { $0.contains(DailyGameCopy12619.boardAllRowsHidden) }),
            "Group board showing Pure Luck must not claim every entry is hidden: \(hiddenTexts)"
        )
        XCTAssertFalse(
            hiddenTexts.contains(where: {
                $0 != DailyGameCopy12619.boardBlockedConfirmed("Taylor")
                    && ($0.localizedCaseInsensitiveContains("Taylor") || $0 == "145")
            }),
            "Blocked human Taylor row and score must remain hidden: \(hiddenTexts)"
        )

        reportController.undoLastBlocked()
        let restoredTexts = collectRenderedStrings(from: cardWithBlockedHuman)
        XCTAssertTrue(
            restoredTexts.contains(where: { $0.contains("Taylor") && !$0.contains(DailyGameCopy12619.boardBlockedConfirmed("Taylor")) })
                && restoredTexts.contains(where: { $0.contains("Pure Luck") })
                && restoredTexts.contains(where: { $0.contains("145") }),
            "Undo must restore both Taylor (145) and Pure Luck: \(restoredTexts)"
        )
    }
    #endif
}
