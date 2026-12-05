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

    func testStrip7CopyWithAndWithoutStreakContainsNoRuledWords() {
        let zero = DailyGameMorningReminder14725.notificationContent(streak: 0)
        XCTAssertEqual(zero.title, "Today's 15 cards are ready")
        XCTAssertEqual(zero.body, "See what the world thinks today.")

        let streak = DailyGameMorningReminder14725.notificationContent(streak: 6)
        XCTAssertEqual(streak.title, "Today's 15 cards are ready")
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
        let reminder = DailyGameMorningReminder14725(
            defaults: defaults,
            addRequestHandler: { req in added.append(req) },
            cancelRequestsHandler: { ids in canceled.append(ids) },
            authorizationStatusHandler: { .authorized }
        )

        let scheduledOff = await reminder.sync(playedToday: false)
        XCTAssertFalse(scheduledOff)
        XCTAssertTrue(added.isEmpty)
        XCTAssertEqual(canceled.last, [DailyGameMorningReminder14725.notificationIdentifier])

        reminder.setEnabled(true)
        let scheduledOn = await reminder.sync(playedToday: true, streak: 3)
        XCTAssertTrue(scheduledOn)
        XCTAssertEqual(added.count, 1)
        XCTAssertEqual(added[0].content.title, "Today's 15 cards are ready")
        XCTAssertEqual(added[0].content.body, "Keep your 3-day streak going.")
        XCTAssertEqual(added[0].content.userInfo["route"] as? String, DailyGameMorningReminder14725.routeKey)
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
}
