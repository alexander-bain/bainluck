import XCTest
import UserNotifications
@testable import Bain_Luck

final class DailyGameMorningReminder14725Tests: XCTestCase {
    private var gregorianUTC: Calendar {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(identifier: "America/Los_Angeles")!
        return cal
    }

    func testBeforeNineUnplayedSchedulesTodayAtNine() throws {
        let cal = gregorianUTC
        let now = try XCTUnwrap(cal.date(from: DateComponents(year: 2026, month: 12, day: 5, hour: 8, minute: 15)))
        let comps = DailyGameMorningReminder14725.nextFireDateComponents(now: now, playedToday: false, calendar: cal)
        XCTAssertEqual(comps.year, 2026)
        XCTAssertEqual(comps.month, 12)
        XCTAssertEqual(comps.day, 5)
        XCTAssertEqual(comps.hour, 9)
        XCTAssertEqual(comps.minute, 0)
    }

    func testBeforeNineAlreadyPlayedSkipsTodayAndSchedulesTomorrow() throws {
        let cal = gregorianUTC
        let now = try XCTUnwrap(cal.date(from: DateComponents(year: 2026, month: 12, day: 5, hour: 8, minute: 15)))
        let comps = DailyGameMorningReminder14725.nextFireDateComponents(now: now, playedToday: true, calendar: cal)
        XCTAssertEqual(comps.year, 2026)
        XCTAssertEqual(comps.month, 12)
        XCTAssertEqual(comps.day, 6)
        XCTAssertEqual(comps.hour, 9)
        XCTAssertEqual(comps.minute, 0)
    }

    func testAfterNineUnplayedSchedulesTomorrowAtNine() throws {
        let cal = gregorianUTC
        let now = try XCTUnwrap(cal.date(from: DateComponents(year: 2026, month: 12, day: 5, hour: 14, minute: 30)))
        let comps = DailyGameMorningReminder14725.nextFireDateComponents(now: now, playedToday: false, calendar: cal)
        XCTAssertEqual(comps.year, 2026)
        XCTAssertEqual(comps.month, 12)
        XCTAssertEqual(comps.day, 6)
        XCTAssertEqual(comps.hour, 9)
        XCTAssertEqual(comps.minute, 0)
    }

    func testEastOfPacificClockEitherSideOfPacificMidnightUsesPacificDay() throws {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = try XCTUnwrap(TimeZone(identifier: "America/New_York"))

        // 01:00 EST on Dec 6 == 22:00 PST on Dec 5 (before Pacific midnight):
        // having played Dec 5's set must still remind at 9:00 AM EST on Dec 6 for Dec 6's set.
        let beforePTMidnight = try XCTUnwrap(cal.date(from: DateComponents(year: 2026, month: 12, day: 6, hour: 1, minute: 0)))
        let eastBeforePlayed = DailyGameMorningReminder14725.nextFireDateComponents(
            now: beforePTMidnight, playedToday: true, calendar: cal
        )
        XCTAssertEqual(eastBeforePlayed.year, 2026)
        XCTAssertEqual(eastBeforePlayed.month, 12)
        XCTAssertEqual(eastBeforePlayed.day, 6)
        XCTAssertEqual(eastBeforePlayed.hour, 9)

        let eastBeforeUnplayed = DailyGameMorningReminder14725.nextFireDateComponents(
            now: beforePTMidnight, playedToday: false, calendar: cal
        )
        XCTAssertEqual(eastBeforeUnplayed.day, 6)
        XCTAssertEqual(eastBeforeUnplayed.hour, 9)

        // 03:30 EST on Dec 6 == 00:30 PST on Dec 6 (after Pacific midnight):
        // Dec 6 is now the active Pacific set, so playedToday skips Dec 6 and picks Dec 7.
        let afterPTMidnight = try XCTUnwrap(cal.date(from: DateComponents(year: 2026, month: 12, day: 6, hour: 3, minute: 30)))
        let eastAfterPlayed = DailyGameMorningReminder14725.nextFireDateComponents(
            now: afterPTMidnight, playedToday: true, calendar: cal
        )
        XCTAssertEqual(eastAfterPlayed.day, 7)
        XCTAssertEqual(eastAfterPlayed.hour, 9)

        let eastAfterUnplayed = DailyGameMorningReminder14725.nextFireDateComponents(
            now: afterPTMidnight, playedToday: false, calendar: cal
        )
        XCTAssertEqual(eastAfterUnplayed.day, 6)
        XCTAssertEqual(eastAfterUnplayed.hour, 9)
    }

    func testWestOfPacificClockEitherSideOfPacificMidnightUsesPacificDay() throws {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = try XCTUnwrap(TimeZone(identifier: "Pacific/Honolulu"))

        // 21:30 HST on Dec 5 == 23:30 PST on Dec 5 (before Pacific midnight):
        // Dec 5 PT played -> Dec 6 9:00 AM HST (== Dec 6 11:00 AM PST) is the next Pacific day.
        let beforePTMidnight = try XCTUnwrap(cal.date(from: DateComponents(year: 2026, month: 12, day: 5, hour: 21, minute: 30)))
        let westBeforePlayed = DailyGameMorningReminder14725.nextFireDateComponents(
            now: beforePTMidnight, playedToday: true, calendar: cal
        )
        XCTAssertEqual(westBeforePlayed.day, 6)
        XCTAssertEqual(westBeforePlayed.hour, 9)

        let westBeforeUnplayed = DailyGameMorningReminder14725.nextFireDateComponents(
            now: beforePTMidnight, playedToday: false, calendar: cal
        )
        XCTAssertEqual(westBeforeUnplayed.day, 6)
        XCTAssertEqual(westBeforeUnplayed.hour, 9)

        // 22:30 HST on Dec 5 == 00:30 PST on Dec 6 (after Pacific midnight):
        // Dec 6 PT is already active and played -> next reminder must wait until Dec 7 (not Dec 6).
        let afterPTMidnight = try XCTUnwrap(cal.date(from: DateComponents(year: 2026, month: 12, day: 5, hour: 22, minute: 30)))
        let westAfterPlayed = DailyGameMorningReminder14725.nextFireDateComponents(
            now: afterPTMidnight, playedToday: true, calendar: cal
        )
        XCTAssertEqual(westAfterPlayed.day, 7)
        XCTAssertEqual(westAfterPlayed.hour, 9)

        let westAfterUnplayed = DailyGameMorningReminder14725.nextFireDateComponents(
            now: afterPTMidnight, playedToday: false, calendar: cal
        )
        XCTAssertEqual(westAfterUnplayed.day, 6)
        XCTAssertEqual(westAfterUnplayed.hour, 9)
    }

    func testStrip7CopyWithAndWithoutStreakContainsNoRuledWords() {
        let zero = DailyGameMorningReminder14725.notificationContent(streak: 0)
        XCTAssertEqual(zero.title, "Oddly Fun is ready")
        XCTAssertEqual(zero.body, "See what the world thinks today.")

        let streak = DailyGameMorningReminder14725.notificationContent(streak: 6)
        XCTAssertEqual(streak.title, "Oddly Fun is ready")
        XCTAssertEqual(streak.body, "Keep your 6-day streak going.")

        for text in [zero.title, zero.body, streak.title, streak.body] {
            XCTAssertFalse(text.lowercased().contains("coin"))
            XCTAssertFalse(text.lowercased().contains("bet"))
            XCTAssertFalse(text.lowercased().contains("price"))
        }
    }

    func testDisabledPreferenceCancelsPendingReminderInsteadOfScheduling() async {
        let suiteName = "DailyGameMorningReminder14725Tests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var added: [UNNotificationRequest] = []
        var canceled: [[String]] = []
        let addRequestExpectation = "enabled with switch off must cancel pending reminder (#14782)"
        let reminder = DailyGameMorningReminder14725(
            defaults: defaults,
            addRequestHandler: { req in added.append(req) },
            cancelRequestsHandler: { ids in canceled.append(ids) },
            authorizationStatusHandler: { .authorized },
            dailyGameEnabledProvider: { true }
        )

        let scheduledOff = await reminder.sync(playedToday: false)
        XCTAssertFalse(scheduledOff)
        XCTAssertTrue(added.isEmpty)
        XCTAssertEqual(canceled.last, [DailyGameMorningReminder14725.notificationIdentifier])

        reminder.setEnabled(true)
        let scheduledOn = await reminder.sync(playedToday: true, streak: 3)
        XCTAssertTrue(scheduledOn)
        XCTAssertEqual(added.count, 1)
        XCTAssertEqual(added[0].content.title, "Oddly Fun is ready")
        XCTAssertEqual(added[0].content.body, "Keep your 3-day streak going.")
        XCTAssertEqual(added[0].content.userInfo["route"] as? String, DailyGameMorningReminder14725.routeKey)

        var addedWhileSwitchOff: [UNNotificationRequest] = []
        var canceledWhileSwitchOff: [[String]] = []
        let disabledGameReminder = DailyGameMorningReminder14725(
            defaults: defaults,
            addRequestHandler: { req in addedWhileSwitchOff.append(req) },
            cancelRequestsHandler: { ids in canceledWhileSwitchOff.append(ids) },
            authorizationStatusHandler: { .authorized },
            dailyGameEnabledProvider: { false }
        )
        let scheduledWhenSwitchOff = await disabledGameReminder.sync(playedToday: false)
        XCTAssertFalse(scheduledWhenSwitchOff, addRequestExpectation)
        XCTAssertTrue(addedWhileSwitchOff.isEmpty)
        XCTAssertEqual(canceledWhileSwitchOff.last, [DailyGameMorningReminder14725.notificationIdentifier])
    }

    func testNotificationDestinationRoutesDailyGamePayload() {
        XCTAssertEqual(
            NotificationManager.notificationDestination(
                actionIdentifier: UNNotificationDefaultActionIdentifier,
                userInfo: ["route": DailyGameMorningReminder14725.routeKey]
            ),
            .dailyGame
        )
        XCTAssertEqual(
            NotificationManager.notificationDestination(
                actionIdentifier: UNNotificationDefaultActionIdentifier,
                userInfo: ["kind": DailyGameMorningReminder14725.kindKey]
            ),
            .dailyGame
        )
    }

    @MainActor
    func testFirstDailyReminderCompletesOnlyWhenSchedulingSucceeds() async throws {
        let suite = "firstReminder.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let reminder = DailyGameMorningReminder14725(defaults: defaults,
            addRequestHandler: { _ in throw URLError(.cannotWriteToFile) },
            cancelRequestsHandler: { _ in }, authorizationStatusHandler: { .authorized },
            dailyGameEnabledProvider: { true })
        let vm = DailyGameViewModel12619(runClockLoop: false)
        for alreadyAuthorized in [false, true] {
            let receipt = await DailyGameView12619.performChecklistReminderOptIn728(
                notificationsAuthorized: alreadyAuthorized, vm: vm, isSignedIn: false,
                playedToday: true, onRequestReminder: { true }, morningReminder: reminder)
            XCTAssertTrue(receipt.authorized)
            XCTAssertFalse(receipt.accepted)
            XCTAssertFalse(receipt.reminderEnabled)
            XCTAssertFalse(reminder.isEnabled)
        }
    }

    @MainActor
    func testSharedStorageWithDailyGameBadgeAndHostOnRequestReminderSchedulesNotification() async {
        let suiteName = "DailyGameMorningReminder14725Tests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var added: [UNNotificationRequest] = []
        let reminder = DailyGameMorningReminder14725(
            defaults: defaults,
            addRequestHandler: { req in added.append(req) },
            cancelRequestsHandler: { _ in },
            authorizationStatusHandler: { .authorized },
            dailyGameEnabledProvider: { true }
        )

        XCTAssertFalse(reminder.isEnabled)
        DailyGameBadge625A.setDailyReminderEnabled(true, defaults: defaults)
        XCTAssertTrue(reminder.isEnabled)
        reminder.setEnabled(false)
        XCTAssertFalse(DailyGameBadge625A.isDailyReminderEnabled(defaults: defaults))

        let vm = DailyGameViewModel12619(runClockLoop: false)
        let accepted = await DailyGameView12619.performReminderOptIn14725(
            vm: vm,
            isSignedIn: false,
            playedToday: true,
            onRequestReminder: {
                DailyGameBadge625A.setDailyReminderEnabled(true, defaults: defaults)
                return true
            },
            morningReminder: reminder
        )

        XCTAssertTrue(accepted)
        XCTAssertTrue(reminder.isEnabled)
        XCTAssertTrue(DailyGameBadge625A.isDailyReminderEnabled(defaults: defaults))
        XCTAssertEqual(added.count, 1)
        XCTAssertEqual(added[0].identifier, DailyGameMorningReminder14725.notificationIdentifier)
    }

    #if os(iOS)
    @MainActor
    func testReminderTapBeforeNavigationMountsOpensPlayOnce() throws {
        let queue = IntentRouteHandoff10873()
        NotificationManager.routeDestinationOnIOS(
            .dailyGame,
            navCoordinator: nil,
            closePresentations: { $0() },
            handoff: { queue.post($0) }
        )

        let link = try XCTUnwrap(queue.consume())
        let navigation = NavigationCoordinator()
        navigation.dailyGameEnabledForTabRouting = true
        XCTAssertTrue(navigation.handleURL(link))
        XCTAssertEqual(navigation.selectedTab, .play)
        XCTAssertNil(queue.consume())
    }

    @MainActor
    func testNotificationTapSelectsPlayTabWhenSwitchOnAndDiscoverFallbackWhenOff() async throws {
        let onCoord = NavigationCoordinator()
        onCoord.usesSidebarQuickLinks = false
        onCoord.dailyGameEnabledForTabRouting = true
        onCoord.selectedTab = .discover
        onCoord.pendingRoute = .dailyChallenge

        NotificationManager.routeDestinationOnIOS(
            .dailyGame,
            navCoordinator: onCoord,
            closePresentations: { $0() }
        )
        XCTAssertEqual(onCoord.selectedTab, .play)
        XCTAssertNil(onCoord.pendingRoute)

        let offCoord = NavigationCoordinator()
        offCoord.usesSidebarQuickLinks = false
        offCoord.dailyGameEnabledForTabRouting = false
        offCoord.selectedTab = .feed
        offCoord.pendingRoute = .predictionStats

        NotificationManager.routeDestinationOnIOS(
            .dailyGame,
            navCoordinator: offCoord,
            closePresentations: { $0() }
        )
        XCTAssertEqual(offCoord.selectedTab, .discover)
        XCTAssertNil(offCoord.pendingRoute)
    }
    #endif

    @MainActor
    func testSyncFromDeviceStateAndReminderOptInUseRealConsecutiveStreak() async throws {
        let suiteName = "DailyGameMorningReminder14725Tests.Streak.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        tracker.recordPlayedToday(dayPT: "2026-12-03")
        tracker.recordPlayedToday(dayPT: "2026-12-04")
        tracker.recordPlayedToday(dayPT: "2026-12-05")
        XCTAssertEqual(tracker.currentStreak(on: "2026-12-05"), 3)
        // Skipping Dec 6 while Dec 5 is yesterday preserves streak 3, missing another day resets to 0.
        XCTAssertEqual(tracker.currentStreak(on: "2026-12-06"), 3)
        XCTAssertEqual(tracker.currentStreak(on: "2026-12-07"), 0)

        var added: [UNNotificationRequest] = []
        let reminder = DailyGameMorningReminder14725(
            defaults: defaults,
            addRequestHandler: { req in added.append(req) },
            cancelRequestsHandler: { _ in },
            authorizationStatusHandler: { .authorized },
            dailyGameEnabledProvider: { true }
        )
        reminder.setEnabled(true)

        let cal = gregorianUTC
        let dec5Morning = try XCTUnwrap(cal.date(from: DateComponents(year: 2026, month: 12, day: 5, hour: 10, minute: 0)))
        await reminder.syncFromDeviceState(now: dec5Morning, tracker: tracker)
        XCTAssertEqual(added.count, 1)
        XCTAssertEqual(added[0].content.body, "Keep your 3-day streak going.")

        // Opt-in flow also reads `vm.currentStreak` instead of hardcoding 0.
        let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false, todayDayPT: "2026-12-05")
        XCTAssertEqual(vm.currentStreak, 3)
        let accepted = await DailyGameView12619.performReminderOptIn14725(
            vm: vm,
            isSignedIn: false,
            playedToday: true,
            onRequestReminder: {
                DailyGameBadge625A.setDailyReminderEnabled(true, defaults: defaults)
                return true
            },
            morningReminder: reminder
        )
        XCTAssertTrue(accepted)
        XCTAssertEqual(added.last?.content.body, "Keep your 3-day streak going.")
    }
}
