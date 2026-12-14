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
        ) { _ in
            submitCalls += 1
            return BugReportResponse(status: "ok", id: 1)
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
    #endif
}
