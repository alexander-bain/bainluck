import XCTest
import UserNotifications
@testable import Bain_Luck

final class LabelerDailyReminder14562Tests: XCTestCase {
    private var gregorianPT: Calendar {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(identifier: "America/Los_Angeles")!
        return cal
    }

    private var gregorianET: Calendar {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(identifier: "America/New_York")!
        return cal
    }

    func testSignedOutOrUnlistedReaderNeverSchedulesAndCancels() async {
        let suiteName = "LabelerDailyReminder14562Tests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var added: [UNNotificationRequest] = []
        var canceledBatches: [[String]] = []
        let reminder = LabelerDailyReminder14562(
            defaults: defaults,
            addRequestHandler: { req in added.append(req) },
            cancelRequestsHandler: { ids in canceledBatches.append(ids) },
            authorizationStatusHandler: { .authorized }
        )

        reminder.setEnabled(true, for: 901)
        let signedOut = await reminder.sync(userId: nil, isListedLabeler: true, remainingCount: 4)
        XCTAssertFalse(signedOut)

        let unlisted = await reminder.sync(userId: 901, isListedLabeler: false, remainingCount: 4)
        XCTAssertFalse(unlisted)
        XCTAssertTrue(added.isEmpty)
        XCTAssertGreaterThanOrEqual(canceledBatches.count, 2)
        for batch in canceledBatches {
            XCTAssertTrue(batch.contains(LabelerDailyReminder14562.notificationIdentifier))
            for id in LabelerDailyReminder14562.notificationIdentifiers {
                XCTAssertTrue(batch.contains(id))
            }
        }
    }

    func testSevenConsecutiveMorningsAtNineFifteenDefaultAndTodayIncludedWhenBeforeWithRemaining() async throws {
        let suiteName = "LabelerDailyReminder14562Tests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var pendingById: [String: UNNotificationRequest] = [:]
        let reminder = LabelerDailyReminder14562(
            defaults: defaults,
            addRequestHandler: { req in pendingById[req.identifier] = req },
            cancelRequestsHandler: { ids in
                for id in ids { pendingById.removeValue(forKey: id) }
            },
            authorizationStatusHandler: { .authorized }
        )

        // Opted-out schedules nothing.
        let optOut = await reminder.sync(userId: 902, isListedLabeler: true, remainingCount: 3)
        XCTAssertFalse(optOut)
        XCTAssertTrue(pendingById.isEmpty)

        // Default chosen time is 9:15 AM (Decision 698: A).
        XCTAssertEqual(
            reminder.reminderTime(for: 902),
            LabelerDailyReminder14562.ReminderTimeOfDay(hour: 9, minute: 15)
        )
        XCTAssertEqual(
            LabelerDailyReminder14562.toggleSubtitle(
                hour: 9,
                minute: 15,
                locale: Locale(identifier: "en_US_POSIX")
            ),
            "One reminder at 9:15 AM that opens Today's Labeling."
        )

        // Fixed anchor 8:30 AM PT Dec 5 with remaining cards -> Dec 5..11 at 9:15 AM.
        reminder.setEnabled(true, for: 902)
        let cal = gregorianPT
        let morning = try XCTUnwrap(cal.date(from: DateComponents(year: 2026, month: 12, day: 5, hour: 8, minute: 30)))
        let scheduled = await reminder.sync(
            userId: 902,
            isListedLabeler: true,
            remainingCount: 3,
            now: morning,
            calendar: cal
        )
        XCTAssertTrue(scheduled)
        XCTAssertEqual(pendingById.count, LabelerDailyReminder14562.scheduledMorningCount)

        for offset in 0..<LabelerDailyReminder14562.scheduledMorningCount {
            let identifier = LabelerDailyReminder14562.notificationIdentifiers[offset]
            let request = try XCTUnwrap(pendingById[identifier], "Missing request \(identifier)")
            XCTAssertEqual(request.content.title, "Today's labeling set is ready")
            XCTAssertEqual(request.content.body, "Open Bain Luck to review today's cards.")
            XCTAssertEqual(request.content.userInfo["route"] as? String, LabelerDailyReminder14562.routeKey)
            let trigger = try XCTUnwrap(request.trigger as? UNCalendarNotificationTrigger)
            XCTAssertFalse(trigger.repeats)
            XCTAssertEqual(trigger.dateComponents.year, 2026)
            XCTAssertEqual(trigger.dateComponents.month, 12)
            XCTAssertEqual(trigger.dateComponents.day, 5 + offset)
            XCTAssertEqual(trigger.dateComponents.hour, 9)
            XCTAssertEqual(trigger.dateComponents.minute, 15)
        }

        // Zero cards remaining leaves today out, starting tomorrow (Dec 6..12).
        _ = await reminder.sync(
            userId: 902,
            isListedLabeler: true,
            remainingCount: 0,
            now: morning,
            calendar: cal
        )
        XCTAssertEqual(pendingById.count, 7)
        for offset in 0..<7 {
            let trigger = try XCTUnwrap(
                pendingById[LabelerDailyReminder14562.notificationIdentifiers[offset]]?.trigger as? UNCalendarNotificationTrigger
            )
            XCTAssertEqual(trigger.dateComponents.day, 6 + offset)
            XCTAssertEqual(trigger.dateComponents.hour, 9)
            XCTAssertEqual(trigger.dateComponents.minute, 15)
        }

        // After today's reminder time with cards remaining also leaves today out (Dec 6..12).
        let afterNineFifteen = try XCTUnwrap(cal.date(from: DateComponents(year: 2026, month: 12, day: 5, hour: 9, minute: 30)))
        _ = await reminder.sync(
            userId: 902,
            isListedLabeler: true,
            remainingCount: 4,
            now: afterNineFifteen,
            calendar: cal
        )
        XCTAssertEqual(pendingById.count, 7)
        for offset in 0..<7 {
            let trigger = try XCTUnwrap(
                pendingById[LabelerDailyReminder14562.notificationIdentifiers[offset]]?.trigger as? UNCalendarNotificationTrigger
            )
            XCTAssertEqual(trigger.dateComponents.day, 6 + offset)
            XCTAssertEqual(trigger.dateComponents.hour, 9)
            XCTAssertEqual(trigger.dateComponents.minute, 15)
        }

        // Route destination unchanged.
        XCTAssertEqual(
            NotificationManager.notificationDestination(
                actionIdentifier: UNNotificationDefaultActionIdentifier,
                userInfo: ["route": LabelerDailyReminder14562.routeKey]
            ),
            .labeling
        )
        XCTAssertEqual(
            NotificationManager.notificationDestination(
                actionIdentifier: UNNotificationDefaultActionIdentifier,
                userInfo: ["kind": LabelerDailyReminder14562.kindKey]
            ),
            .labeling
        )
    }

    func testChosenTimeMovesAllSevenPreservedAcrossToggleOffAndOnAndUsesDeviceClock698A() async throws {
        let suiteName = "LabelerDailyReminder698A.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var pendingById: [String: UNNotificationRequest] = [:]
        var canceledBatches: [[String]] = []
        let reminder = LabelerDailyReminder14562(
            defaults: defaults,
            addRequestHandler: { req in pendingById[req.identifier] = req },
            cancelRequestsHandler: { ids in
                canceledBatches.append(ids)
                for id in ids { pendingById.removeValue(forKey: id) }
            },
            authorizationStatusHandler: { .authorized }
        )

        let userId = 904
        reminder.setEnabled(true, for: userId)
        let eastCal = gregorianET
        // 7:00 AM ET on Dec 5 -> before default 9:15 AM ET and before 7:45 AM ET.
        let sevenAMEastern = try XCTUnwrap(
            eastCal.date(from: DateComponents(year: 2026, month: 12, day: 5, hour: 7, minute: 0))
        )

        // Default schedules 9:15 AM in device's local timezone (America/New_York).
        let scheduledDefault = await reminder.sync(
            userId: userId,
            isListedLabeler: true,
            remainingCount: 2,
            now: sevenAMEastern,
            calendar: eastCal
        )
        XCTAssertTrue(scheduledDefault)
        XCTAssertEqual(pendingById.count, 7)
        for offset in 0..<7 {
            let trigger = try XCTUnwrap(
                pendingById[LabelerDailyReminder14562.notificationIdentifiers[offset]]?.trigger as? UNCalendarNotificationTrigger
            )
            XCTAssertEqual(trigger.dateComponents.timeZone, eastCal.timeZone)
            XCTAssertEqual(trigger.dateComponents.day, 5 + offset)
            XCTAssertEqual(trigger.dateComponents.hour, 9)
            XCTAssertEqual(trigger.dateComponents.minute, 15)
        }

        // Changing the chosen time cancels what is pending and arms all seven at the new time.
        reminder.setReminderTime(hour: 7, minute: 45, for: userId)
        let cancelsBeforeTimeChange = canceledBatches.count
        let scheduledCustom = await reminder.sync(
            userId: userId,
            isListedLabeler: true,
            remainingCount: 2,
            now: sevenAMEastern,
            calendar: eastCal
        )
        XCTAssertTrue(scheduledCustom)
        XCTAssertGreaterThan(canceledBatches.count, cancelsBeforeTimeChange)
        XCTAssertEqual(pendingById.count, 7)
        for offset in 0..<7 {
            let trigger = try XCTUnwrap(
                pendingById[LabelerDailyReminder14562.notificationIdentifiers[offset]]?.trigger as? UNCalendarNotificationTrigger
            )
            XCTAssertEqual(trigger.dateComponents.timeZone, eastCal.timeZone)
            XCTAssertEqual(trigger.dateComponents.day, 5 + offset)
            XCTAssertEqual(trigger.dateComponents.hour, 7)
            XCTAssertEqual(trigger.dateComponents.minute, 45)
        }
        XCTAssertEqual(
            LabelerDailyReminder14562.toggleSubtitle(
                hour: 7,
                minute: 45,
                locale: Locale(identifier: "en_US_POSIX")
            ),
            "One reminder at 7:45 AM that opens Today's Labeling."
        )

        // Other account still starts at 9:15 AM default.
        XCTAssertEqual(
            reminder.reminderTime(for: 905),
            LabelerDailyReminder14562.ReminderTimeOfDay(hour: 9, minute: 15)
        )

        // Turning toggle off cancels all 7, and turning it back on preserves 7:45 AM.
        reminder.setEnabled(false, for: userId)
        _ = await reminder.sync(
            userId: userId,
            isListedLabeler: true,
            remainingCount: 2,
            now: sevenAMEastern,
            calendar: eastCal
        )
        XCTAssertTrue(pendingById.isEmpty)
        XCTAssertEqual(
            reminder.reminderTime(for: userId),
            LabelerDailyReminder14562.ReminderTimeOfDay(hour: 7, minute: 45)
        )

        reminder.setEnabled(true, for: userId)
        _ = await reminder.sync(
            userId: userId,
            isListedLabeler: true,
            remainingCount: 2,
            now: sevenAMEastern,
            calendar: eastCal
        )
        XCTAssertEqual(pendingById.count, 7)
        for offset in 0..<7 {
            let trigger = try XCTUnwrap(
                pendingById[LabelerDailyReminder14562.notificationIdentifiers[offset]]?.trigger as? UNCalendarNotificationTrigger
            )
            XCTAssertEqual(trigger.dateComponents.hour, 7)
            XCTAssertEqual(trigger.dateComponents.minute, 45)
        }
    }

    @MainActor
    func testSceneActiveUnresolvedAndUnknownLevelDoNotCancelWhileLabelerSyncsAndReaderOrSignOutCancelsAllSeven() async throws {
        let suiteName = "LabelerDailyReminderLifecycle14562.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var pendingById: [String: UNNotificationRequest] = [:]
        var cancelCalls = 0
        let reminder = LabelerDailyReminder14562(
            defaults: defaults,
            addRequestHandler: { req in pendingById[req.identifier] = req },
            cancelRequestsHandler: { ids in
                cancelCalls += 1
                for id in ids { pendingById.removeValue(forKey: id) }
            },
            authorizationStatusHandler: { .authorized }
        )

        let user = AuthUser(
            id: 903,
            email: "labeler903@example.com",
            displayName: "Listed Labeler",
            photoUrl: nil,
            onboardingCompleted: true,
            createdAt: nil
        )
        reminder.setEnabled(true, for: user.id)
        let fixedMorning = try XCTUnwrap(
            gregorianPT.date(from: DateComponents(year: 2026, month: 12, day: 5, hour: 8, minute: 30))
        )
        _ = await reminder.sync(
            userId: user.id,
            isListedLabeler: true,
            remainingCount: 2,
            now: fixedMorning,
            calendar: gregorianPT
        )
        XCTAssertEqual(pendingById.count, 7)

        // 1. Access unresolved at scene-active (cold launch): must NOT cancel pending requests.
        let cancelsBeforeScene = cancelCalls
        let scheduledAtScene = await LabelerDailyReminder14562.syncOnSceneActiveIfListed(
            userId: user.id,
            isListedLabeler: false,
            remainingCount: 2,
            reminder: reminder,
            now: fixedMorning,
            calendar: gregorianPT
        )
        XCTAssertFalse(scheduledAtScene)
        XCTAssertEqual(cancelCalls, cancelsBeforeScene)
        XCTAssertEqual(pendingById.count, 7, "Unresolved scene-active must keep all seven pending requests")

        // Offline/network failure with unknown level (no cached level) must also NOT cancel.
        let auth = AuthManager(restoreOnInit: false)
        auth.setAuthenticatedUserForTest14562(user, accessLevel: nil)
        let store = DailyLabelingStore14562 {
            UnifiedBatchListResponse14562(
                grader: "helper",
                allowedCategories: ["sports"],
                dailyStreak: 4,
                flaggedResolvedCount: 0,
                flaggedResolvedMessage: nil,
                dailyStatusMessage: nil,
                batches: [
                    UnifiedBatchSummaryOption14562(
                        batchId: "label-triage-daily-2026-12-05",
                        surface: "label_triage",
                        questionKind: "keep_fix_drop",
                        title: "Today's Discover Cards",
                        shortLabel: "Today's set",
                        intro: "Check each Discover card as a casual reader sees it.",
                        exampleCount: 1,
                        totalItems: 5,
                        completedCount: 3
                    )
                ]
            )
        }
        await auth.refreshAccessLevel(
            trigger: .launch,
            fetchAccess: { throw URLError(.notConnectedToInternet) },
            badgeStore: store,
            reminderStore: reminder,
            defaults: defaults
        )
        XCTAssertNil(auth.accessLevel)
        XCTAssertEqual(cancelCalls, cancelsBeforeScene, "Unknown access level after network failure must never cancel")
        XCTAssertEqual(pendingById.count, 7)

        // 2. Resolving to listed labeler arms 7 scheduled requests.
        await auth.refreshAccessLevel(
            trigger: .launch,
            fetchAccess: {
                AccessLevelMeResponse14562(
                    authorized: true,
                    method: "db",
                    email: user.email,
                    displayName: user.displayName,
                    accessLevel: "labeler",
                    userId: user.id
                )
            },
            badgeStore: store,
            reminderStore: reminder,
            defaults: defaults,
            now: fixedMorning
        )
        XCTAssertTrue(auth.isListedLabeler)
        XCTAssertEqual(pendingById.count, 7, "Resolving to labeler must schedule 7 mornings")

        // Cold launch with cached listed level keeps the seven mornings armed on relaunch.
        let coldRelaunch = AuthManager(restoreOnInit: false)
        coldRelaunch.setAuthenticatedUserForTest14562(user, accessLevel: nil)
        await coldRelaunch.refreshAccessLevel(
            trigger: .launch,
            fetchAccess: { throw URLError(.timedOut) },
            badgeStore: store,
            reminderStore: reminder,
            defaults: defaults,
            now: fixedMorning
        )
        XCTAssertTrue(coldRelaunch.isListedLabeler)
        XCTAssertEqual(pendingById.count, 7)

        // 3. Resolved to reader cancels all seven pending requests.
        let cancelsBeforeReader = cancelCalls
        await coldRelaunch.refreshAccessLevel(
            trigger: .foreground,
            fetchAccess: { throw APIError.httpError(statusCode: 403, body: "Forbidden") },
            badgeStore: store,
            reminderStore: reminder,
            defaults: defaults,
            now: fixedMorning
        )
        XCTAssertEqual(coldRelaunch.accessLevel, "reader")
        XCTAssertGreaterThan(cancelCalls, cancelsBeforeReader)
        XCTAssertTrue(pendingById.isEmpty)

        // 4. Sign-out clears all seven pending requests (even if time was customized).
        reminder.setReminderTime(hour: 8, minute: 0, for: user.id)
        _ = await reminder.sync(
            userId: user.id,
            isListedLabeler: true,
            remainingCount: 1,
            now: fixedMorning,
            calendar: gregorianPT
        )
        XCTAssertEqual(pendingById.count, 7)
        coldRelaunch.setAuthenticatedUserForTest14562(nil, accessLevel: nil)
        await coldRelaunch.refreshAccessLevel(
            trigger: .foreground,
            badgeStore: store,
            reminderStore: reminder,
            defaults: defaults
        )
        XCTAssertTrue(pendingById.isEmpty)

        // 5. Denied system notification permission also clears all seven pending requests.
        var deniedPendingCount = 7
        let deniedReminder = LabelerDailyReminder14562(
            defaults: defaults,
            addRequestHandler: { _ in },
            cancelRequestsHandler: { ids in
                if ids.count >= 8 { deniedPendingCount = 0 }
            },
            authorizationStatusHandler: { .denied }
        )
        deniedReminder.setEnabled(true, for: user.id)
        let deniedResult = await deniedReminder.sync(
            userId: user.id,
            isListedLabeler: true,
            remainingCount: 2,
            now: fixedMorning,
            calendar: gregorianPT
        )
        XCTAssertFalse(deniedResult)
        XCTAssertEqual(deniedPendingCount, 0)
    }

    func testViewsUseSharedReminderCardWithChosenTimeSubtitleAndGatedTimePicker() throws {
        let testFileURL = URL(fileURLWithPath: #filePath)
        let rootURL = testFileURL.deletingLastPathComponent().deletingLastPathComponent()
        let appSource = try String(contentsOf: rootURL.appendingPathComponent("Bain Luck/Bain_LuckApp.swift"), encoding: .utf8)
        XCTAssertTrue(appSource.contains("LabelerDailyReminder14562.syncOnSceneActiveIfListed"))
        XCTAssertFalse(appSource.contains("LabelerDailyReminder14562.shared.cancelAll()"))

        let labelingSource = try String(contentsOf: rootURL.appendingPathComponent("Bain Luck/Views/DailyLabelingView14562.swift"), encoding: .utf8)
        let prefsSource = try String(contentsOf: rootURL.appendingPathComponent("Bain Luck/Views/PreferencesView.swift"), encoding: .utf8)
        XCTAssertTrue(labelingSource.contains("LabelerDailyReminderCard14562"))
        XCTAssertTrue(prefsSource.contains("LabelerDailyReminderCard14562"))
        XCTAssertTrue(labelingSource.contains("LabelerDailyReminder14562.toggleSubtitle("))
        XCTAssertTrue(labelingSource.contains("if reminderEnabled"))
        XCTAssertTrue(labelingSource.contains("DatePicker("))
        XCTAssertFalse(labelingSource.contains("One on-device alert"))
        XCTAssertFalse(prefsSource.contains("On-device alert at 9:15 AM"))
        XCTAssertFalse(LabelerDailyReminder14562.toggleSubtitle.localizedCaseInsensitiveContains("on-device"))
    }

    @MainActor
    func testToggleWhenPermissionDeniedOrNotDeterminedUnticksBoxAndRequestsSettingsAction() async {
        let suiteName = "LabelerDailyReminderToggleDenied.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var added: [UNNotificationRequest] = []
        var canceledCount = 0
        let reminder = LabelerDailyReminder14562(
            defaults: defaults,
            addRequestHandler: { req in added.append(req) },
            cancelRequestsHandler: { _ in canceledCount += 1 },
            authorizationStatusHandler: { .denied }
        )

        // iPhone after user said no before (.denied): box must not stay ticked, notice shows.
        let deniedResult = await reminder.setReminderEnabledFromToggle(
            desired: true,
            userId: 902,
            isListedLabeler: true,
            remainingCount: 3,
            requestPermission: { .denied }
        )
        XCTAssertEqual(deniedResult, LabelerDailyReminderToggleResult14562(isEnabled: false, permissionNotGranted: true))
        XCTAssertFalse(reminder.isEnabled(for: 902))
        XCTAssertTrue(added.isEmpty)
        XCTAssertGreaterThanOrEqual(canceledCount, 1)

        // macOS when user missed/dismissed banner (.notDetermined): same behavior.
        let notDeterminedResult = await reminder.setReminderEnabledFromToggle(
            desired: true,
            userId: 902,
            isListedLabeler: true,
            remainingCount: 3,
            requestPermission: { .notDetermined }
        )
        XCTAssertEqual(notDeterminedResult, LabelerDailyReminderToggleResult14562(isEnabled: false, permissionNotGranted: true))
        XCTAssertFalse(reminder.isEnabled(for: 902))
        XCTAssertTrue(added.isEmpty)
    }

    @MainActor
    func testToggleWhenPermissionGrantedStaysTickedAndRefreshAfterSettingsResolves() async {
        let suiteName = "LabelerDailyReminderToggleGranted.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var authStatus: UNAuthorizationStatus = .authorized
        var added: [UNNotificationRequest] = []
        var canceledCount = 0
        let reminder = LabelerDailyReminder14562(
            defaults: defaults,
            addRequestHandler: { req in added.append(req) },
            cancelRequestsHandler: { _ in canceledCount += 1 },
            authorizationStatusHandler: { authStatus }
        )

        let grantedResult = await reminder.setReminderEnabledFromToggle(
            desired: true,
            userId: 903,
            isListedLabeler: true,
            remainingCount: 2,
            requestPermission: { .authorized }
        )
        XCTAssertEqual(grantedResult, LabelerDailyReminderToggleResult14562(isEnabled: true, permissionNotGranted: false))
        XCTAssertTrue(reminder.isEnabled(for: 903))
        XCTAssertEqual(added.count, LabelerDailyReminder14562.scheduledMorningCount)

        let offResult = await reminder.setReminderEnabledFromToggle(
            desired: false,
            userId: 903,
            isListedLabeler: true,
            remainingCount: 2
        )
        XCTAssertEqual(offResult, LabelerDailyReminderToggleResult14562(isEnabled: false, permissionNotGranted: false))
        XCTAssertFalse(reminder.isEnabled(for: 903))
        XCTAssertGreaterThanOrEqual(canceledCount, 2)

        // User denied, tapped Open Notification Settings, and returned before granting -> stays unticked.
        authStatus = .denied
        let stillDenied = await reminder.refreshAfterSettingsReturn(
            userId: 903,
            isListedLabeler: true,
            remainingCount: 2,
            awaitingSettingsReturn: true,
            authorizationStatus: { .denied }
        )
        XCTAssertEqual(stillDenied, LabelerDailyReminderRefreshResult14562(isEnabled: false, permissionNotGranted: true, resolved: false))
        XCTAssertFalse(reminder.isEnabled(for: 903))

        // User allowed notifications in Settings and returned -> box ticks and reminder schedules.
        authStatus = .authorized
        let resolved = await reminder.refreshAfterSettingsReturn(
            userId: 903,
            isListedLabeler: true,
            remainingCount: 2,
            awaitingSettingsReturn: true,
            authorizationStatus: { .authorized }
        )
        XCTAssertEqual(resolved, LabelerDailyReminderRefreshResult14562(isEnabled: true, permissionNotGranted: false, resolved: true))
        XCTAssertTrue(reminder.isEnabled(for: 903))
        XCTAssertEqual(added.count, 2 * LabelerDailyReminder14562.scheduledMorningCount)
    }

    @MainActor
    func testOpenNotificationSettingsInvokesPlatformSettingsURLAndViewsWireNotice() throws {
        var opened: URL?
        LabelerDailyReminder14562.openNotificationSettings { opened = $0 }
        XCTAssertNotNil(opened)
        XCTAssertEqual(opened, GameAlertsPreference13083.appNotificationSettingsURL)

        let testFileURL = URL(fileURLWithPath: #filePath)
        let rootURL = testFileURL.deletingLastPathComponent().deletingLastPathComponent()
        let labelingSource = try String(contentsOf: rootURL.appendingPathComponent("Bain Luck/Views/DailyLabelingView14562.swift"), encoding: .utf8)
        let prefsSource = try String(contentsOf: rootURL.appendingPathComponent("Bain Luck/Views/PreferencesView.swift"), encoding: .utf8)
        let alertsPrefSource = try String(contentsOf: rootURL.appendingPathComponent("Bain Luck/Services/GameAlertsPreference13083.swift"), encoding: .utf8)

        XCTAssertTrue(labelingSource.contains("setReminderEnabledFromToggle"))
        XCTAssertTrue(labelingSource.contains("LabelerDailyReminderPermissionNotice14562"))
        XCTAssertTrue(labelingSource.contains("openNotificationSettings"))
        XCTAssertTrue(labelingSource.contains("refreshAfterSettingsReturn"))
        XCTAssertTrue(prefsSource.contains("LabelerDailyReminderCard14562"))
        XCTAssertTrue(prefsSource.contains("refreshAfterSettingsReturn"))
        XCTAssertTrue(alertsPrefSource.contains("x-apple.systempreferences:com.apple.Notifications-Settings.extension"))
    }
}
