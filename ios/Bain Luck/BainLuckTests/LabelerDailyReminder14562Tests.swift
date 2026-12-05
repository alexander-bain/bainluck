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
}
