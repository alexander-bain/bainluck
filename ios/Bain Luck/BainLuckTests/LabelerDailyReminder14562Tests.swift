import XCTest
import UserNotifications
@testable import Bain_Luck

final class LabelerDailyReminder14562Tests: XCTestCase {
    private var gregorianPT: Calendar {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(identifier: "America/Los_Angeles")!
        return cal
    }

    func testSignedOutOrUnlistedReaderNeverSchedulesAndCancels() async {
        let suiteName = "LabelerDailyReminder14562Tests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var added: [UNNotificationRequest] = []
        var canceledCount = 0
        let reminder = LabelerDailyReminder14562(
            defaults: defaults,
            addRequestHandler: { req in added.append(req) },
            cancelRequestsHandler: { _ in canceledCount += 1 },
            authorizationStatusHandler: { .authorized }
        )

        reminder.setEnabled(true, for: 901)
        let signedOut = await reminder.sync(userId: nil, isListedLabeler: true, remainingCount: 4)
        XCTAssertFalse(signedOut)

        let unlisted = await reminder.sync(userId: 901, isListedLabeler: false, remainingCount: 4)
        XCTAssertFalse(unlisted)
        XCTAssertTrue(added.isEmpty)
        XCTAssertGreaterThanOrEqual(canceledCount, 2)
    }

    func testOptedInListedLabelerSchedulesNineFifteenAndRoutesToDailyLabeling() async throws {
        let suiteName = "LabelerDailyReminder14562Tests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var added: [UNNotificationRequest] = []
        let reminder = LabelerDailyReminder14562(
            defaults: defaults,
            addRequestHandler: { req in added.append(req) },
            cancelRequestsHandler: { _ in },
            authorizationStatusHandler: { .authorized }
        )

        let optOut = await reminder.sync(userId: 902, isListedLabeler: true, remainingCount: 3)
        XCTAssertFalse(optOut)
        XCTAssertTrue(added.isEmpty)

        reminder.setEnabled(true, for: 902)
        let cal = gregorianPT
        let morning = try XCTUnwrap(cal.date(from: DateComponents(year: 2026, month: 12, day: 5, hour: 8, minute: 30)))
        let scheduled = await reminder.sync(userId: 902, isListedLabeler: true, remainingCount: 3, now: morning, calendar: cal)
        XCTAssertTrue(scheduled)
        XCTAssertEqual(added.count, 1)
        XCTAssertEqual(added[0].content.title, "Today's labeling set is ready")
        XCTAssertEqual(added[0].content.body, "Open Bain Luck to review today's cards.")
        XCTAssertEqual(added[0].content.userInfo["route"] as? String, LabelerDailyReminder14562.routeKey)
        let contentCopy = LabelerDailyReminder14562.notificationContent()
        XCTAssertEqual(contentCopy.title, "Today's labeling set is ready")
        XCTAssertEqual(contentCopy.body, "Open Bain Luck to review today's cards.")

        let trigger = try XCTUnwrap(added[0].trigger as? UNCalendarNotificationTrigger)
        XCTAssertEqual(trigger.dateComponents.day, 5)
        XCTAssertEqual(trigger.dateComponents.hour, 9)
        XCTAssertEqual(trigger.dateComponents.minute, 15)

        let zero = LabelerDailyReminder14562.nextFireDateComponents(now: morning, hasRemainingToday: false, calendar: cal)
        XCTAssertEqual(zero.day, 6)
        XCTAssertEqual(zero.hour, 9)
        XCTAssertEqual(zero.minute, 15)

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

    @MainActor
    func testSceneActiveUnresolvedAndUnknownLevelDoNotCancelWhileLabelerSyncsAndReaderOrSignOutCancels() async throws {
        let suiteName = "LabelerDailyReminderLifecycle14562.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var pendingCount = 1
        var added: [UNNotificationRequest] = []
        var cancelCalls = 0
        let reminder = LabelerDailyReminder14562(
            defaults: defaults,
            addRequestHandler: { req in
                added.append(req)
                pendingCount = 1
            },
            cancelRequestsHandler: { _ in
                cancelCalls += 1
                pendingCount = 0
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

        // 1. Access unresolved at scene-active (cold launch): must NOT cancel pending request.
        let scheduledAtScene = await LabelerDailyReminder14562.syncOnSceneActiveIfListed(
            userId: user.id,
            isListedLabeler: false,
            remainingCount: 2,
            reminder: reminder
        )
        XCTAssertFalse(scheduledAtScene)
        XCTAssertEqual(cancelCalls, 0)
        XCTAssertEqual(pendingCount, 1, "Unresolved scene-active must keep existing pending request")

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
        XCTAssertEqual(cancelCalls, 0, "Unknown access level after network failure must never cancel")
        XCTAssertEqual(pendingCount, 1)

        // 2. Unresolved then resolved to listed labeler ends with 1 scheduled request.
        let fixedMorning = try XCTUnwrap(
            gregorianPT.date(from: DateComponents(year: 2026, month: 12, day: 5, hour: 8, minute: 30))
        )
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
        XCTAssertEqual(added.count, 1)
        XCTAssertEqual(pendingCount, 1, "Resolving to labeler must schedule the 9:15 AM reminder")

        // Cold launch with cached listed level keeps the reminder on relaunch.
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
        XCTAssertEqual(added.count, 2)
        XCTAssertEqual(pendingCount, 1)

        // 3. Resolved to reader cancels pending reminder.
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
        XCTAssertEqual(pendingCount, 0)

        // Re-schedule as listed labeler, then verify opt-out and sign-out both cancel.
        _ = await reminder.sync(userId: user.id, isListedLabeler: true, remainingCount: 1, now: fixedMorning, calendar: gregorianPT)
        XCTAssertEqual(pendingCount, 1)
        reminder.setEnabled(false, for: user.id)
        let afterOptOut = await reminder.sync(userId: user.id, isListedLabeler: true, remainingCount: 1, now: fixedMorning, calendar: gregorianPT)
        XCTAssertFalse(afterOptOut)
        XCTAssertEqual(pendingCount, 0)

        // 4. Sign-out clears pending reminder.
        reminder.setEnabled(true, for: user.id)
        _ = await reminder.sync(userId: user.id, isListedLabeler: true, remainingCount: 1, now: fixedMorning, calendar: gregorianPT)
        XCTAssertEqual(pendingCount, 1)
        coldRelaunch.setAuthenticatedUserForTest14562(nil, accessLevel: nil)
        await coldRelaunch.refreshAccessLevel(
            trigger: .foreground,
            badgeStore: store,
            reminderStore: reminder,
            defaults: defaults
        )
        XCTAssertEqual(pendingCount, 0)

        // Structural guard: Bain_LuckApp scene-active path does not cancel unlisted state directly.
        let testFileURL = URL(fileURLWithPath: #filePath)
        let rootURL = testFileURL.deletingLastPathComponent().deletingLastPathComponent()
        let appSource = try String(contentsOf: rootURL.appendingPathComponent("Bain Luck/Bain_LuckApp.swift"), encoding: .utf8)
        XCTAssertTrue(appSource.contains("LabelerDailyReminder14562.syncOnSceneActiveIfListed"))
        XCTAssertFalse(appSource.contains("LabelerDailyReminder14562.shared.cancelAll()"))
    }

    func testEastCoastDeviceSchedulesNineFifteenPacificAfterSevenFifteenSetCaptureAndCopyDropsOnDeviceJargon() async throws {
        let suiteName = "LabelerDailyReminderEastern.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var eastCal = Calendar(identifier: .gregorian)
        eastCal.timeZone = try XCTUnwrap(TimeZone(identifier: "America/New_York"))

        // 10:00 AM ET on Dec 5 = 7:00 AM PT -> before 9:15 AM PT, so fire today at 9:15 AM PT (12:15 PM ET).
        let tenAMEastern = try XCTUnwrap(
            eastCal.date(from: DateComponents(year: 2026, month: 12, day: 5, hour: 10, minute: 0))
        )
        let todayFire = LabelerDailyReminder14562.nextFireDateComponents(
            now: tenAMEastern,
            hasRemainingToday: true,
            calendar: eastCal
        )
        XCTAssertEqual(todayFire.timeZone, LabelerDailyReminder14562.pacificTimeZone)
        XCTAssertEqual(todayFire.day, 5)
        XCTAssertEqual(todayFire.hour, 9)
        XCTAssertEqual(todayFire.minute, 15)

        let fireDate = try XCTUnwrap(LabelerDailyReminder14562.pacificCalendar.date(from: todayFire))
        XCTAssertEqual(eastCal.component(.hour, from: fireDate), 12)
        XCTAssertEqual(eastCal.component(.minute, from: fireDate), 15)

        // 1:00 PM ET on Dec 5 = 10:00 AM PT -> past 9:15 AM PT, rolls to Dec 6 at 9:15 AM PT.
        let onePMEastern = try XCTUnwrap(
            eastCal.date(from: DateComponents(year: 2026, month: 12, day: 5, hour: 13, minute: 0))
        )
        let tomorrowFire = LabelerDailyReminder14562.nextFireDateComponents(
            now: onePMEastern,
            hasRemainingToday: true,
            calendar: eastCal
        )
        XCTAssertEqual(tomorrowFire.timeZone, LabelerDailyReminder14562.pacificTimeZone)
        XCTAssertEqual(tomorrowFire.day, 6)
        XCTAssertEqual(tomorrowFire.hour, 9)
        XCTAssertEqual(tomorrowFire.minute, 15)

        // Toggle subtitle speaks in reader words with explicit PT and zero "on-device" jargon.
        XCTAssertTrue(LabelerDailyReminder14562.toggleSubtitle.contains("9:15 AM PT"))
        XCTAssertFalse(LabelerDailyReminder14562.toggleSubtitle.localizedCaseInsensitiveContains("on-device"))

        let testFileURL = URL(fileURLWithPath: #filePath)
        let rootURL = testFileURL.deletingLastPathComponent().deletingLastPathComponent()
        let labelingSource = try String(contentsOf: rootURL.appendingPathComponent("Bain Luck/Views/DailyLabelingView14562.swift"), encoding: .utf8)
        let prefsSource = try String(contentsOf: rootURL.appendingPathComponent("Bain Luck/Views/PreferencesView.swift"), encoding: .utf8)
        XCTAssertTrue(labelingSource.contains("LabelerDailyReminder14562.toggleSubtitle"))
        XCTAssertTrue(prefsSource.contains("LabelerDailyReminder14562.toggleSubtitle"))
        XCTAssertFalse(labelingSource.contains("One on-device alert"))
        XCTAssertFalse(prefsSource.contains("On-device alert at 9:15 AM"))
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
        XCTAssertEqual(added.count, 1)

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
        XCTAssertEqual(added.count, 2)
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

        for source in [labelingSource, prefsSource] {
            XCTAssertTrue(source.contains("setReminderEnabledFromToggle"))
            XCTAssertTrue(source.contains("LabelerDailyReminderPermissionNotice14562"))
            XCTAssertTrue(source.contains("openNotificationSettings"))
            XCTAssertTrue(source.contains("refreshAfterSettingsReturn"))
        }
        XCTAssertTrue(alertsPrefSource.contains("x-apple.systempreferences:com.apple.Notifications-Settings.extension"))
    }
}
