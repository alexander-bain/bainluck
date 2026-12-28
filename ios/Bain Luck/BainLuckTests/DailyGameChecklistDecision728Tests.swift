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

/// `#15229` & `#15234` (Decision 728):
/// - `"Back tomorrow?"` = Yes opens the 3-row checklist in place (`Sign in`, `Turn on notifications`,
///   `Challenge a friend`), while `No` / `Maybe` leave today's behavior unchanged.
/// - Already-done steps start checked; all done shows 3 checks and zero checklist action buttons.
/// - Challenge sent persists across reload alongside the `"Back tomorrow?"` choice.
/// - `#15234`: a 1-person group board draws no standings table and draws the Row 3 invitation once.
@MainActor
final class DailyGameChecklistDecision728Tests: XCTestCase {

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

    #if os(iOS)
    func testUnsentFirstScoreOffersRetryWhenTheBoardItselfLoaded() throws {
        let edition = try loadServerBuiltEdition()
        let (tracker, defaults, suite) = makeIsolatedTracker()
        let (store, storeDefaults, storeSuite) = makeIsolatedGroupStore()
        defer {
            defaults.removePersistentDomain(forName: suite)
            storeDefaults.removePersistentDomain(forName: storeSuite)
        }
        let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
        vm.seedForTesting(edition, startAtIndex: 14, answers: Array(repeating: 0, count: 15), phase: .finished)
        let sender = DailyGameBoardAutoSenderCall211(store: store, tracker: tracker, submitter: { _, _ in
            throw URLError(.cannotConnectToHost)
        })
        let publicBoard = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
            DailyGamePublicBoardResponse12619(
                day: edition.pack.id, editionCode: edition.pack.code, totalCount: 0,
                page: 1, pageSize: 20, totalPages: 1, entries: [], me: nil
            )
        })
        let groupBoard = DailyGameGroupBoardViewModel12619(loader: { code, _ in
            DailyGameGroupBoardResponse12619(day: edition.pack.id, editionCode: edition.pack.code, groupCode: code, entries: [])
        })
        let result = DailyGameView12619(
            vm: vm, isSignedIn: false, groupBoardVM: groupBoard, groupStore: store,
            publicBoardVM: publicBoard, boardAutoSender: sender
        )
        let (img, labels, text) = try Self.renderPhoneScrolledTo(
            result, dynamicType: .large, uiSize: .large, matchingAnyOf: ["Retry posting my score", DailyGameCopy12619.finishedTitle]
        )
        let screen = (labels + [text]).joined(separator: " ")
        XCTAssertTrue(screen.contains("Could not add your score right now."))
        XCTAssertTrue(screen.contains("Retry posting my score"))

        let failedShareView = DailyGameView12619(
            vm: vm, isSignedIn: false, groupBoardVM: groupBoard, groupStore: store,
            publicBoardVM: publicBoard, initialChallengeShareFailed: true
        )
        let (shareImg, shareLabels, shareText) = try Self.renderPhoneScrolledTo(
            failedShareView, dynamicType: .large, uiSize: .large, matchingAnyOf: [DailyGameCopy12619.backTomorrowPrompt]
        )
        XCTAssertTrue((shareLabels + [shareText]).joined(separator: " ").contains("The challenge couldn’t be sent. Try sending it again."))

        if let exportDir = ProcessInfo.processInfo.environment["EXPORT_15329_C4_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_15329_C4_DIR"],
           !exportDir.isEmpty {
            try FileManager.default.createDirectory(atPath: exportDir, withIntermediateDirectories: true)
            if let png1 = img.pngData() {
                try png1.write(to: URL(fileURLWithPath: exportDir).appendingPathComponent("15329-f11-public-score-retry-390.png"))
            }
            if let png2 = shareImg.pngData() {
                try png2.write(to: URL(fileURLWithPath: exportDir).appendingPathComponent("15329-f20-challenge-share-failed-390.png"))
            }
        }
    }
    #endif

    private func loadServerBuiltEdition() throws -> DailyGameEdition12619 {
        let url = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .appendingPathComponent("Fixtures", isDirectory: true)
            .appendingPathComponent("ServerBuilt", isDirectory: true)
            .appendingPathComponent("guess_today.json")
        let data = try Data(contentsOf: url)
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: data)
    }

    private func makeIsolatedTracker() -> (DailyGameReturnPing12619, UserDefaults, String) {
        let suiteName = "Decision728.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return (DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false }), defaults, suiteName)
    }

    private func makeIsolatedGroupStore() -> (DailyGameGroupStore12619, UserDefaults, String) {
        let suiteName = "Decision728Group.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return (DailyGameGroupStore12619(defaults: defaults), defaults, suiteName)
    }

    private func makePreloadedBoards(
        dayPT: String,
        editionCode: String,
        groupStore: DailyGameGroupStore12619,
        tracker: DailyGameReturnPing12619
    ) async -> (DailyGameGroupBoardViewModel12619, DailyGamePublicBoardViewModel12619, DailyGameBoardAutoSenderCall211) {
        let soloBoard = DailyGameGroupBoardResponse12619(
            day: dayPT,
            editionCode: editionCode,
            groupCode: "solo728xyz",
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 901, nickname: "Sam", points: 135, totalTimeSeconds: 40),
            ]
        )
        let publicBoard = DailyGamePublicBoardResponse12619(
            day: dayPT,
            editionCode: editionCode,
            totalCount: 0,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [],
            me: nil
        )
        groupStore.saveBoardName("Sam")
        groupStore.saveKeptGroupCode("solo728xyz")
        groupStore.recordSubmitted(groupCode: "solo728xyz", dayPT: dayPT, nickname: "Sam")

        let soloBoardVM = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in soloBoard },
            submitter: { _, _ in soloBoard }
        )
        await soloBoardVM.load(groupCode: "solo728xyz", day: dayPT)

        let publicBoardVM = DailyGamePublicBoardViewModel12619(
            loader: { _, _, _, _ in publicBoard }
        )
        await publicBoardVM.load(day: dayPT, page: 1, entryId: 901)

        let autoSender = DailyGameBoardAutoSenderCall211(
            store: groupStore,
            tracker: tracker,
            submitter: { _, _ in soloBoard }
        )
        return (soloBoardVM, publicBoardVM, autoSender)
    }

    func testUnsuccessfulReminderPromptLeavesTheCurrentInvitationAvailable() async throws {
        let (tracker, defaults, suite) = makeIsolatedTracker()
        defer { defaults.removePersistentDomain(forName: suite) }
        let edition = try loadServerBuiltEdition()
        let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
        vm.seedForTesting(edition, startAtIndex: 14, answers: Array(repeating: 0, count: 15),
                          phase: .finished, backTomorrowChoice: .yes, postResultAsk: .reminder)
        let result = await DailyGameView12619.performChecklistReminderOptIn728(
            notificationsAuthorized: false, vm: vm, isSignedIn: false, playedToday: true,
            onRequestReminder: { false })
        XCTAssertFalse(result.accepted)
        XCTAssertFalse(result.reminderEnabled)
        XCTAssertEqual(vm.postResultAsk, .reminder)
    }

    #if os(iOS)
    func testReminderPermissionAndSchedulingFailureMessagesRenderAt390ptOrdinarySize() throws {
        let edition = try loadServerBuiltEdition()
        let (tracker, defaults, suite) = makeIsolatedTracker()
        defer { defaults.removePersistentDomain(forName: suite) }
        let answers = edition.pack.cards.map { Optional(DailyGameScoring12619.fullGuess($0)) }
        let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
        vm.seedForTesting(edition, startAtIndex: answers.count - 1, answers: answers, phase: .finished,
                          backTomorrowChoice: .yes, postResultAsk: .reminder)
        let exportDir = ProcessInfo.processInfo.environment["EXPORT_15329_C3_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_15329_C3_DIR"]

        let permNote = "Couldn’t turn on the reminder. Try again."
        let permView = DailyGameView12619(
            vm: vm, isSignedIn: false,
            initialNotificationsAuthorized: false,
            initialMorningReminderEnabled: false,
            initialReminderPermissionNote: permNote
        )
        let (permImg, permLabels, permOcr) = try Self.renderPhoneScrolledTo(
            permView, dynamicType: .large, uiSize: .large, matchingAnyOf: [DailyGameCopy12619.backTomorrowPrompt]
        )
        XCTAssertTrue((permLabels + [permOcr]).joined(separator: " ").contains(permNote), "\(permLabels)")

        let schedNote = "Couldn’t turn on the reminder. Try again."
        let schedView = DailyGameView12619(
            vm: vm, isSignedIn: false,
            initialNotificationsAuthorized: true,
            initialMorningReminderEnabled: false,
            initialReminderSchedulingFailed: true
        )
        let (schedImg, schedLabels, schedOcr) = try Self.renderPhoneScrolledTo(
            schedView, dynamicType: .large, uiSize: .large, matchingAnyOf: [DailyGameCopy12619.backTomorrowPrompt]
        )
        XCTAssertTrue((schedLabels + [schedOcr]).joined(separator: " ").contains(schedNote), "\(schedLabels)")

        if let exportDir, !exportDir.isEmpty {
            try FileManager.default.createDirectory(atPath: exportDir, withIntermediateDirectories: true)
            if let png1 = permImg.pngData() {
                try png1.write(to: URL(fileURLWithPath: exportDir).appendingPathComponent("15329-f12-permission-error-390.png"))
            }
            if let png2 = schedImg.pngData() {
                try png2.write(to: URL(fileURLWithPath: exportDir).appendingPathComponent("15329-f23-scheduler-failure-390.png"))
            }
        }
    }
    #endif

    func testBackTomorrowYesAndChallengeSentPersistAcrossReload() async throws {
        let edition = try loadServerBuiltEdition()
        let (tracker, defaults, suiteName) = makeIsolatedTracker()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let answers = [0, 0, 1, 1, 0, 1, 3, 0, 0, 2, 58, 44, 67, 73, 49]
        let dayPT = edition.day

        let vm = DailyGameViewModel12619(
            loader: { edition },
            tracker: tracker,
            backTomorrowSender: { _, _, _ in nil },
            runClockLoop: false,
            todayDayPT: dayPT
        )
        vm.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished)
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: dayPT,
                answers: answers,
                timedOutIndices: [],
                stepTimes: [20, 25, 30]
            )
        )

        vm.selectBackTomorrow(.yes, isSignedIn: false)
        XCTAssertEqual(vm.backTomorrowChoice, .yes)
        XCTAssertFalse(vm.hasSentChallengeToday)

        vm.recordChallengeInviteSent()
        XCTAssertTrue(vm.hasSentChallengeToday)
        XCTAssertTrue(tracker.hasSentChallengeInvite(for: dayPT))

        // Fresh VM simulating reload with persisted UserDefaults.
        let reloadedTracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
        let reloaded = DailyGameViewModel12619(
            loader: { edition },
            tracker: reloadedTracker,
            backTomorrowSender: { _, _, _ in nil },
            runClockLoop: false,
            todayDayPT: dayPT
        )
        await reloaded.load(restoreSavedCompletion: true)
        XCTAssertEqual(reloaded.phase, .finished)
        XCTAssertEqual(reloaded.backTomorrowChoice, .yes)
        XCTAssertTrue(reloaded.hasSentChallengeToday)
    }

    func testShareDismissAdvancesForFinishedAndCancelledAndSkipsForFailed() {
        XCTAssertTrue(DailyGameView12619.shouldAdvancePostResultAskOnShareDismiss(.finished))
        XCTAssertTrue(DailyGameView12619.shouldAdvancePostResultAskOnShareDismiss(.cancelled))
        XCTAssertFalse(DailyGameView12619.shouldAdvancePostResultAskOnShareDismiss(.failed))
    }

    #if os(iOS)
    func testShareServiceFailureIsNotReportedAsUserCancellation() async {
        let sent = expectation(description: "share completed")
        var receipts: [Bool] = []
        let sheet = DailyGameShareSheet12619(text: "Play this game") { completed in
            receipts.append(completed)
            if completed { sent.fulfill() }
        }
        let activity = sheet.makeActivityViewController()
        activity.completionWithItemsHandler?(nil, false, nil, URLError(.cannotConnectToHost))
        await Task.yield()
        activity.completionWithItemsHandler?(nil, false, nil, nil)
        await Task.yield()
        activity.completionWithItemsHandler?(.message, true, nil, nil)
        await fulfillment(of: [sent], timeout: 3)
        XCTAssertEqual(receipts, [false, true])
    }
    #endif

    func testShareCancellationLeavesRow3UntickedAndCompletedShareTicksIt() async throws {
        let edition = try loadServerBuiltEdition()
        let (tracker, defaults, suiteName) = makeIsolatedTracker()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let answers = [0, 0, 1, 1, 0, 1, 3, 0, 0, 2, 58, 44, 67, 73, 49]
        let dayPT = edition.day

        let vm = DailyGameViewModel12619(
            loader: { edition },
            tracker: tracker,
            backTomorrowSender: { _, _, _ in nil },
            runClockLoop: false,
            todayDayPT: dayPT
        )
        vm.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished)
        vm.selectBackTomorrow(.yes, isSignedIn: false)
        XCTAssertFalse(vm.hasSentChallengeToday)

        // Cancelled share leaves Row 3 unticked.
        DailyGameView12619.handleChallengeShareCompletion728(completed: false, vm: vm)
        XCTAssertFalse(vm.hasSentChallengeToday)
        XCTAssertFalse(tracker.hasSentChallengeInvite(for: dayPT))

        // Real UIActivityViewController completion handler respects completed == false vs true.
        #if os(iOS)
        let sheet = DailyGameShareSheet12619(text: "Challenge text") { completed in
            DailyGameView12619.handleChallengeShareCompletion728(completed: completed, vm: vm)
        }
        let activityVC = sheet.makeActivityViewController()
        activityVC.completionWithItemsHandler?(.postToFacebook, false, nil, nil)
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertFalse(vm.hasSentChallengeToday)
        XCTAssertFalse(tracker.hasSentChallengeInvite(for: dayPT))

        activityVC.completionWithItemsHandler?(.message, true, nil, nil)
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertTrue(vm.hasSentChallengeToday)
        XCTAssertTrue(tracker.hasSentChallengeInvite(for: dayPT))
        #else
        DailyGameView12619.handleChallengeShareCompletion728(completed: true, vm: vm)
        XCTAssertTrue(vm.hasSentChallengeToday)
        XCTAssertTrue(tracker.hasSentChallengeInvite(for: dayPT))
        #endif
    }

    func testRow2RequiresBothPermissionAndReminderEnabledAndEnablesWithoutRepromptingPermission() async throws {
        XCTAssertEqual(DailyGameCopy12619.backTomorrowChecklistHeading, "Get set for tomorrow")

        let edition = try loadServerBuiltEdition()
        let (tracker, defaults, suiteName) = makeIsolatedTracker()
        let (groupStore, groupDefaults, groupSuite) = makeIsolatedGroupStore()
        let remSuite = "Decision728Reminder.\(UUID().uuidString)"
        let remDefaults = UserDefaults(suiteName: remSuite)!
        remDefaults.removePersistentDomain(forName: remSuite)
        defer {
            defaults.removePersistentDomain(forName: suiteName)
            groupDefaults.removePersistentDomain(forName: groupSuite)
            remDefaults.removePersistentDomain(forName: remSuite)
        }

        var syncedRequests = 0
        var permissionPrompts = 0
        let reminder = DailyGameMorningReminder14725(
            defaults: remDefaults,
            addRequestHandler: { _ in syncedRequests += 1 },
            cancelRequestsHandler: { _ in },
            authorizationStatusHandler: { .authorized },
            dailyGameEnabledProvider: { true }
        )
        XCTAssertFalse(reminder.isEnabled)

        let answers = [0, 0, 1, 1, 0, 1, 3, 0, 0, 2, 58, 44, 67, 73, 49]
        let dayPT = edition.day
        let (soloBoardVM, publicBoardVM, boardAutoSender) = await makePreloadedBoards(
            dayPT: dayPT,
            editionCode: edition.pack.code,
            groupStore: groupStore,
            tracker: tracker
        )
        let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false, todayDayPT: dayPT)
        vm.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished, backTomorrowChoice: .yes, hasSentChallengeToday: false, postResultAsk: .done)

        // Direction 1: Notifications allowed + reminder off -> Row 2 stays open ("Turn on" present) and uncounted ("0 of 3").
        let allowedReminderOffView = NavigationStack {
            DailyGameView12619(
                vm: vm,
                isSignedIn: false,
                playerName: "Sam",
                groupCode: "solo728xyz",
                groupBoardVM: soloBoardVM,
                groupStore: groupStore,
                publicBoardVM: publicBoardVM,
                boardAutoSender: boardAutoSender,
                morningReminder: reminder,
                initialNotificationsAuthorized: true
            )
        }
        let (_, offLabels, offOcr) = try Self.renderPhoneScrolledTo(
            allowedReminderOffView,
            dynamicType: .large,
            uiSize: .large,
            matchingAnyOf: ["Get set for tomorrow", "0 of 3"]
        )
        let offFlat = "\(offLabels.joined(separator: " ")) \(offOcr)"
        XCTAssertTrue(offFlat.contains("Get set for tomorrow"))
        XCTAssertTrue(offFlat.contains("0 of 3"))
        XCTAssertTrue(offLabels.contains(DailyGameCopy12619.checklistNotificationsCTA), "Row 2 must remain open when reminder is disabled: \(offLabels)")

        // Tapping "Turn on" when authorized enables + syncs reminder without asking permission again.
        let result = await DailyGameView12619.performChecklistReminderOptIn728(
            notificationsAuthorized: true,
            vm: vm,
            isSignedIn: false,
            playedToday: true,
            onRequestReminder: {
                permissionPrompts += 1
                return true
            },
            morningReminder: reminder
        )
        XCTAssertTrue(result.accepted)
        XCTAssertTrue(result.authorized)
        XCTAssertTrue(result.reminderEnabled)
        XCTAssertTrue(reminder.isEnabled)
        XCTAssertEqual(syncedRequests, 1)
        XCTAssertEqual(permissionPrompts, 0, "Must not re-prompt OS notification permission when already authorized")

        // Direction 2: Notifications allowed + reminder on -> Row 2 opens ticked ("1 of 3", no "Turn on" CTA).
        let allowedReminderOnView = NavigationStack {
            DailyGameView12619(
                vm: vm,
                isSignedIn: false,
                playerName: "Sam",
                groupCode: "solo728xyz",
                groupBoardVM: soloBoardVM,
                groupStore: groupStore,
                publicBoardVM: publicBoardVM,
                boardAutoSender: boardAutoSender,
                morningReminder: reminder,
                initialNotificationsAuthorized: true
            )
        }
        let (_, onLabels, onOcr) = try Self.renderPhoneScrolledTo(
            allowedReminderOnView,
            dynamicType: .large,
            uiSize: .large,
            matchingAnyOf: ["Get set for tomorrow", "1 of 3"]
        )
        let onFlat = "\(onLabels.joined(separator: " ")) \(onOcr)"
        XCTAssertTrue(onFlat.contains("1 of 3"))
        XCTAssertFalse(onLabels.contains(DailyGameCopy12619.checklistNotificationsCTA), "Row 2 must open ticked when authorized and reminder is enabled: \(onLabels)")
    }

    #if os(iOS)
    func testYesShowsTheChecklistAsTheOnlyPostResultInvitation() throws {
        let edition = try loadServerBuiltEdition()
        let (tracker, defaults, suite) = makeIsolatedTracker()
        defer { defaults.removePersistentDomain(forName: suite) }
        let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
        let answers = edition.pack.cards.map { Optional(DailyGameScoring12619.fullGuess($0)) }
        for choice in [DailyGameBackTomorrowChoice12619.maybe, .yes] {
            vm.seedForTesting(edition, startAtIndex: answers.count - 1, answers: answers, phase: .finished,
                              backTomorrowChoice: choice, postResultAsk: .challenge)
            let view = DailyGameView12619(vm: vm, isSignedIn: false,
                                         initialNotificationsAuthorized: false, initialMorningReminderEnabled: false)
            let heading = DailyGameCopy12619.challengeHeading(score: vm.totalPoints)
            let (image, labels, _) = try Self.renderPhoneScrolledTo(view, dynamicType: .large, uiSize: .large,
                                                                matchingAnyOf: [DailyGameCopy12619.backTomorrowPrompt])
            if choice == .yes,
               let exportDir = ProcessInfo.processInfo.environment["EXPORT_15329_C1_DIR"]
                ?? ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_15329_C1_DIR"],
               let png = image.pngData() {
                try FileManager.default.createDirectory(atPath: exportDir, withIntermediateDirectories: true)
                try png.write(to: URL(fileURLWithPath: exportDir).appendingPathComponent("15329-f04-yes-single-invite-390.png"))
            }
            XCTAssertTrue(labels.contains(where: { $0.contains(heading) }), "Send-first top hero stays present on finished view")
            XCTAssertEqual(labels.filter { $0.contains(DailyGameCopy12619.checklistChallengeTitle) }.count, choice == .yes ? 1 : 0)
        }
    }

    func testYesOpensChecklistNoDoesNotCheckedStatesAllDoneAndSoloBoardAt390ptDefaultAndAX5() async throws {
        let edition = try loadServerBuiltEdition()
        let (tracker, defaults, suiteName) = makeIsolatedTracker()
        let (groupStore, groupDefaults, groupSuite) = makeIsolatedGroupStore()
        defer {
            defaults.removePersistentDomain(forName: suiteName)
            groupDefaults.removePersistentDomain(forName: groupSuite)
        }

        let answers = [0, 0, 1, 1, 0, 1, 3, 0, 0, 2, 58, 44, 67, 73, 49]
        let dayPT = edition.day
        let (soloBoardVM, publicBoardVM, boardAutoSender) = await makePreloadedBoards(
            dayPT: dayPT,
            editionCode: edition.pack.code,
            groupStore: groupStore,
            tracker: tracker
        )
        let exportDir = ProcessInfo.processInfo.environment["EXPORT_15229_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_15229_DIR"]

        // 1. Selecting No keeps existing confirmation and does NOT open checklist.
        let noVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false, todayDayPT: dayPT)
        noVM.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished, backTomorrowChoice: .no, postResultAsk: .done)
        let noView = NavigationStack {
            DailyGameView12619(
                vm: noVM,
                isSignedIn: false,
                playerName: "Sam",
                groupCode: "solo728xyz",
                groupBoardVM: soloBoardVM,
                groupStore: groupStore,
                publicBoardVM: publicBoardVM,
                boardAutoSender: boardAutoSender,
                initialNotificationsAuthorized: false
            )
        }
        let (_, noLabels, _) = try Self.renderPhoneScrolledTo(
            noView,
            dynamicType: .large,
            uiSize: .large,
            matchingAnyOf: [DailyGameCopy12619.backTomorrowPrompt]
        )
        let noFlat = noLabels.joined(separator: " | ")
        XCTAssertTrue(noFlat.contains(DailyGameCopy12619.backTomorrowConfirmation(for: .no)))
        XCTAssertFalse(noFlat.contains(DailyGameCopy12619.backTomorrowChecklistHeading))
        XCTAssertFalse(noFlat.contains(DailyGameCopy12619.checklistNotificationsTitle))

        // 2. Just opened (Yes, 0 of 3 done) — default & AX5, plus optional export.
        let openVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false, todayDayPT: dayPT)
        openVM.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished, backTomorrowChoice: .yes, hasSentChallengeToday: false, postResultAsk: .done)
        let openView = NavigationStack {
            DailyGameView12619(
                vm: openVM,
                isSignedIn: false,
                playerName: "Sam",
                groupCode: "solo728xyz",
                groupBoardVM: soloBoardVM,
                groupStore: groupStore,
                publicBoardVM: publicBoardVM,
                boardAutoSender: boardAutoSender,
                initialNotificationsAuthorized: false
            )
        }
        let (openImg, openLabels, openOcr) = try Self.renderPhoneScrolledTo(
            openView,
            dynamicType: .large,
            uiSize: .large,
            matchingAnyOf: [DailyGameCopy12619.backTomorrowChecklistHeading, "0 of 3"]
        )
        let openFlat = "\(openLabels.joined(separator: " ")) \(openOcr)"
        XCTAssertTrue(openFlat.contains(DailyGameCopy12619.backTomorrowChecklistHeading))
        XCTAssertTrue(openFlat.contains("0 of 3"))
        XCTAssertEqual(DailyGameCopy12619.checklistSignInLine, "Keeps your scores day to day.")
        XCTAssertTrue(openFlat.contains(DailyGameCopy12619.checklistSignInLine))
        XCTAssertFalse(openFlat.contains("Unlocks the Rodeo and Showdown."))
        XCTAssertTrue(openFlat.contains(DailyGameCopy12619.checklistNotificationsTitle))
        XCTAssertTrue(openFlat.contains(DailyGameCopy12619.checklistChallengeTitle))
        XCTAssertTrue(openFlat.contains(DailyGameCopy12619.checklistNotificationsCTA))
        XCTAssertTrue(openFlat.contains(DailyGameCopy12619.checklistChallengeCTA))
        XCTAssertEqual(openOcr.split(separator: "\n").map(String.init).filter { $0.contains("…") || $0.contains("...") }, [])

        let (openAx5Img, openAx5Labels, openAx5Ocr) = try Self.renderPhoneScrolledTo(
            openView,
            dynamicType: .accessibility5,
            uiSize: .accessibilityExtraExtraExtraLarge,
            matchingAnyOf: [DailyGameCopy12619.backTomorrowChecklistHeading, "0 of 3"]
        )
        let openAx5Flat = "\(openAx5Labels.joined(separator: " ")) \(openAx5Ocr)"
        XCTAssertTrue(openAx5Flat.contains("0 of 3"))
        XCTAssertTrue(openAx5Flat.contains(DailyGameCopy12619.checklistNotificationsTitle))

        // 3. One done (1 of 3 — notifications allowed + reminder turned on).
        let oneDoneView = NavigationStack {
            DailyGameView12619(
                vm: openVM,
                isSignedIn: false,
                playerName: "Sam",
                groupCode: "solo728xyz",
                groupBoardVM: soloBoardVM,
                groupStore: groupStore,
                publicBoardVM: publicBoardVM,
                boardAutoSender: boardAutoSender,
                initialNotificationsAuthorized: true,
                initialMorningReminderEnabled: true
            )
        }
        let (oneImg, oneLabels, oneOcr) = try Self.renderPhoneScrolledTo(
            oneDoneView,
            dynamicType: .large,
            uiSize: .large,
            matchingAnyOf: ["1 of 3", DailyGameCopy12619.backTomorrowChecklistHeading]
        )
        let oneFlat = "\(oneLabels.joined(separator: " ")) \(oneOcr)"
        XCTAssertTrue(oneFlat.contains("1 of 3"))
        XCTAssertFalse(oneLabels.contains(DailyGameCopy12619.checklistNotificationsCTA))
        XCTAssertTrue(oneFlat.contains(DailyGameCopy12619.checklistChallengeCTA))
        XCTAssertEqual(oneOcr.split(separator: "\n").map(String.init).filter { $0.contains("…") || $0.contains("...") }, [])

        // 4. All done (3 of 3) — all 3 checked, zero checklist buttons.
        let allDoneVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false, todayDayPT: dayPT)
        allDoneVM.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished, backTomorrowChoice: .yes, hasSentChallengeToday: true, postResultAsk: .done)
        let allDoneView = NavigationStack {
            DailyGameView12619(
                vm: allDoneVM,
                isSignedIn: true,
                playerName: "Sam",
                groupCode: "solo728xyz",
                groupBoardVM: soloBoardVM,
                groupStore: groupStore,
                publicBoardVM: publicBoardVM,
                boardAutoSender: boardAutoSender,
                initialNotificationsAuthorized: true,
                initialMorningReminderEnabled: true
            )
        }
        let (allImg, allLabels, allOcr) = try Self.renderPhoneScrolledTo(
            allDoneView,
            dynamicType: .large,
            uiSize: .large,
            matchingAnyOf: ["3 of 3", DailyGameCopy12619.backTomorrowChecklistHeading]
        )
        let allFlat = "\(allLabels.joined(separator: " ")) \(allOcr)"
        XCTAssertTrue(allFlat.contains("3 of 3"))
        XCTAssertFalse(allLabels.contains(DailyGameCopy12619.checklistNotificationsCTA))
        XCTAssertFalse(allLabels.contains(DailyGameCopy12619.checklistChallengeCTA))
        XCTAssertEqual(allOcr.split(separator: "\n").map(String.init).filter { $0.contains("…") || $0.contains("...") }, [])

        let (allAx5Img, _, allAx5Ocr) = try Self.renderPhoneScrolledTo(
            allDoneView,
            dynamicType: .accessibility5,
            uiSize: .accessibilityExtraExtraExtraLarge,
            matchingAnyOf: ["3 of 3", DailyGameCopy12619.backTomorrowChecklistHeading]
        )
        XCTAssertTrue(allAx5Ocr.contains("3 of 3") || allLabels.contains("3 of 3"))

        let soloCard = VStack(alignment: .leading, spacing: 12) {
            DailyGameGroupBoardCard12619(
                vm: soloBoardVM,
                groupCode: "solo728xyz",
                day: dayPT,
                currentPlayerNickname: "Sam",
                onChangeName: {},
                onJoinFriendInput: { _ in nil },
                onChallengeFriend: {}
            )
        }
        .padding(16)

        let (soloImg, soloLabels, soloOcr) = try Self.renderPhoneScrolledTo(
            soloCard,
            dynamicType: .large,
            uiSize: .large,
            matchingAnyOf: [DailyGameCopy12619.checklistChallengeTitle, DailyGameCopy12619.checklistChallengeCTA]
        )
        let soloJoined = "\(soloLabels.joined(separator: " | ")) \(soloOcr)"
        // #14822 Row 09: 1-person solo board still shows that player's row ('You') alongside the invite.
        XCTAssertTrue(soloJoined.contains("You"), "Solo board must still draw 1-person table row: \(soloJoined)")
        XCTAssertFalse(soloJoined.contains("Sam (You)"), "Solo board reader row must say 'You': \(soloJoined)")
        XCTAssertTrue(soloJoined.contains("135 points"), "Solo board must still draw player points row: \(soloJoined)")
        XCTAssertTrue(soloJoined.contains(DailyGameCopy12619.checklistChallengeTitle))
        XCTAssertTrue(soloJoined.contains(DailyGameCopy12619.checklistChallengeLine))
        XCTAssertTrue(soloJoined.contains(DailyGameCopy12619.checklistChallengeCTA))
        XCTAssertTrue(soloOcr.split(separator: "\n").map(String.init).filter { $0.contains("…") || $0.contains("...") }.isEmpty)

        // 6. Decision 728 / #15253 refinement: when checklist is open (Yes) and board has 1 row,
        // the board card keeps its slot with 1 plain line ("You're the first score on today's board.")
        // and NO second "Challenge a friend" heading or "Send" button — offered once on the page.
        let wholePageView = NavigationStack {
            DailyGameView12619(
                vm: openVM,
                isSignedIn: false,
                playerName: "Sam",
                groupCode: "solo728xyz",
                groupBoardVM: soloBoardVM,
                groupStore: groupStore,
                publicBoardVM: publicBoardVM,
                boardAutoSender: boardAutoSender,
                initialNotificationsAuthorized: false
            )
        }
        let (wholeImg, wholeLabels, wholeOcr) = try Self.renderPhoneScrolledTo(
            wholePageView,
            dynamicType: .large,
            uiSize: .large,
            matchingAnyOf: [DailyGameCopy12619.soloBoardWaitingLine],
            viewportHeight: 1350
        )
        let wholeJoined = "\(wholeLabels.joined(separator: " | ")) \(wholeOcr)"
        XCTAssertTrue(wholeJoined.contains(DailyGameCopy12619.soloBoardWaitingLine), "Expected solo waiting line in whole page: \(wholeJoined)")
        XCTAssertTrue(wholeJoined.contains("You"), "Solo board in open checklist must still draw 1-person row: \(wholeJoined)")
        XCTAssertFalse(wholeJoined.contains("Sam (You)"), "Solo board reader row must say 'You': \(wholeJoined)")
        XCTAssertTrue(wholeJoined.contains("135 points"), "Solo board in open checklist must still draw points row: \(wholeJoined)")
        XCTAssertEqual(
            wholeLabels.filter { $0 == DailyGameCopy12619.checklistChallengeTitle }.count,
            1,
            "Challenge a friend should appear exactly once on the page when checklist is open: \(wholeLabels)"
        )
        XCTAssertEqual(
            wholeLabels.filter { $0 == DailyGameCopy12619.checklistChallengeCTA }.count,
            1,
            "Send CTA should appear exactly once for Challenge a friend when checklist is open: \(wholeLabels)"
        )
        let wholeEllipsis = wholeOcr.split(separator: "\n").map(String.init).filter { $0.contains("…") || $0.contains("...") }
        XCTAssertTrue(wholeEllipsis.isEmpty, "Unexpected ellipsis lines: \(wholeEllipsis)")

        if let exportDir {
            try FileManager.default.createDirectory(atPath: exportDir, withIntermediateDirectories: true)
            let dirURL = URL(fileURLWithPath: exportDir, isDirectory: true)
            try XCTUnwrap(openImg.pngData()).write(to: dirURL.appendingPathComponent("15229-just-opened-390.png"))
            try XCTUnwrap(openAx5Img.pngData()).write(to: dirURL.appendingPathComponent("15229-just-opened-ax5-390.png"))
            try XCTUnwrap(oneImg.pngData()).write(to: dirURL.appendingPathComponent("15229-one-done-390.png"))
            try XCTUnwrap(allImg.pngData()).write(to: dirURL.appendingPathComponent("15229-all-done-390.png"))
            try XCTUnwrap(allAx5Img.pngData()).write(to: dirURL.appendingPathComponent("15229-all-done-ax5-390.png"))
            try XCTUnwrap(soloImg.pngData()).write(to: dirURL.appendingPathComponent("15234-solo-board-390.png"))
            try XCTUnwrap(wholeImg.pngData()).write(to: dirURL.appendingPathComponent("15234-whole-page-checklist-open-solo-board-390.png"))
        }
    }

    private static func renderPhoneScrolledTo<V: View>(
        _ view: V,
        dynamicType: DynamicTypeSize,
        uiSize: UIContentSizeCategory,
        matchingAnyOf needles: [String],
        viewportHeight: CGFloat = 950
    ) throws -> (image: UIImage, labels: [String], ocr: String) {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let wrapped = view
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, .light)
            .environment(\.dynamicTypeSize, dynamicType)
        let host = hostForMeasurement(wrapped, at: dynamicType)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        host.traitOverrides.preferredContentSizeCategory = uiSize

        let bounds = CGRect(x: 0, y: 0, width: 390, height: viewportHeight)
        host.view.frame = bounds

        let window: UIWindow
        if let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first {
            window = UIWindow(windowScene: scene)
        } else {
            window = UIWindow(frame: bounds)
        }
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        }

        let minDeadline = Date().addingTimeInterval(0.05)
        let maxDeadline = Date().addingTimeInterval(3.0)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        } while Date() < maxDeadline && (Date() < minDeadline || DailyGameAXTreeCall227.strings(in: host).isEmpty)

        // Single non-OCR scroll pass collects all AX strings AND locates the exact visible
        // offset for any target needle via element accessibilityFrame so OCR runs once (#16647).
        var labels = DailyGameAXTreeCall227.strings(in: host)
        var seen = Set(labels)
        let sv = DailyGameAXTreeCall227.firstScrollView(in: host.view)
        var targetOffset: CGFloat = 0

        if let sv, sv.contentSize.height > sv.bounds.height + 10 {
            let topInset = sv.adjustedContentInset.top
            let startY = -topInset
            let maxOffset = max(startY, sv.contentSize.height + sv.adjustedContentInset.bottom - sv.bounds.height)
            let step = max(550, sv.bounds.height - max(160, topInset + 60))
            var foundOffset: CGFloat? = nil
            var y = startY
            while true {
                let clampedY = min(y, maxOffset)
                sv.setContentOffset(CGPoint(x: 0, y: clampedY), animated: false)
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(0.02))
                let sliceStrings = DailyGameAXTreeCall227.strings(in: host)
                for s in sliceStrings where seen.insert(s).inserted {
                    labels.append(s)
                }
                if foundOffset == nil,
                   let match = DailyGameAXTreeCall227.element(in: host.view, matchingLabel: { lbl in
                       needles.contains(where: { lbl.contains($0) })
                   }) {
                    let frame = match.accessibilityFrame
                    if !frame.isEmpty && frame.height > 0 {
                        let localY = frame.midY - sv.convert(sv.bounds, to: nil).minY + sv.contentOffset.y
                        if localY.isFinite {
                            foundOffset = max(startY, min(maxOffset, localY - sv.bounds.height * 0.35))
                        }
                    }
                }
                if clampedY >= maxOffset - 0.5 { break }
                y += step
            }
            targetOffset = foundOffset ?? 0
            sv.setContentOffset(CGPoint(x: 0, y: targetOffset), animated: false)
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true

        func capture() throws -> (UIImage, String) {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
            let img = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
                host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
            }
            return (img, try ocrText(in: img))
        }

        var (bestImg, bestOcr) = try capture()
        if needles.contains(where: { bestOcr.contains($0) }) {
            return (bestImg, labels, bestOcr)
        }

        if let sv {
            let maxOffset = max(0, sv.contentSize.height - sv.bounds.height)
            let fallbackStep = max(550, sv.bounds.height - 200)
            var offset: CGFloat = 0
            while offset <= maxOffset + 1 {
                let clamped = min(offset, maxOffset)
                if abs(clamped - targetOffset) > 10 {
                    sv.setContentOffset(CGPoint(x: 0, y: clamped), animated: false)
                    let (img, ocr) = try capture()
                    bestImg = img
                    bestOcr = ocr
                    if needles.contains(where: { ocr.contains($0) }) {
                        break
                    }
                }
                if offset >= maxOffset { break }
                offset += fallbackStep
            }
        }

        return (bestImg, labels, bestOcr)
    }

    private static func ocrText(in image: UIImage) throws -> String {
        guard let cg = image.cgImage else { return "" }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.recognitionLanguages = ["en-US"]
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")
    }
    #endif
}
