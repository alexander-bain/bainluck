import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import UserNotifications
#if canImport(Vision)
import Vision
#endif
import XCTest
@testable import Bain_Luck

/// Guards for:
/// - #15314: Morning reminder notification carries `badge = 1` when reminder is ON and today is unplayed;
///   finished game leaves icon badge `0` (scheduling tomorrow's reminder with `1`); reminder-off leaves `0` and cancels.
/// - #14822 Row 16: Preferences Daily reminder switch cancels pending reminder immediately and cancels
///   any in-flight/late request landing after the switch went off.
@MainActor
final class DailyGameMorningReminderBadge15314Tests: XCTestCase {

    private nonisolated final class AsyncGate: @unchecked Sendable {
        private let lock = NSLock()
        private var opened = false
        private var waiters: [CheckedContinuation<Void, Never>] = []

        func open() {
            let pending = lock.withLock { () -> [CheckedContinuation<Void, Never>] in
                opened = true
                let w = waiters
                waiters = []
                return w
            }
            pending.forEach { $0.resume() }
        }

        func wait() async {
            await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
                let shouldResume = lock.withLock { () -> Bool in
                    if opened { return true }
                    waiters.append(cont)
                    return false
                }
                if shouldResume { cont.resume() }
            }
        }
    }

    private func makeDefaults() -> (UserDefaults, String) {
        let suite = "bainluck.tests.15314.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return (defaults, suite)
    }

    private func makePacificClock(_ iso: String) throws -> Date {
        let fmt = DateFormatter()
        fmt.locale = Locale(identifier: "en_US_POSIX")
        fmt.timeZone = DailyGameReturnPing12619.pacificTimeZone
        fmt.dateFormat = "yyyy-MM-dd HH:mm"
        return try XCTUnwrap(fmt.date(from: iso))
    }

    func testScheduledMorningReminderCarriesBadgeOneWhenEnabledAndAuthorized() async throws {
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        var added: [UNNotificationRequest] = []
        var cancelled: [[String]] = []
        let reminder = DailyGameMorningReminder14725(
            defaults: defaults,
            addRequestHandler: { req in
                await MainActor.run { added.append(req) }
            },
            cancelRequestsHandler: { ids in
                cancelled.append(ids)
            },
            authorizationStatusHandler: { .authorized },
            dailyGameEnabledProvider: { true }
        )

        reminder.setEnabled(true)
        let now = try makePacificClock("2026-12-09 08:15")
        var pacificCalendar = Calendar(identifier: .gregorian)
        pacificCalendar.timeZone = DailyGameReturnPing12619.pacificTimeZone

        let scheduled = await reminder.sync(playedToday: false, streak: 3, now: now, calendar: pacificCalendar)
        XCTAssertTrue(scheduled)
        XCTAssertEqual(added.count, 1)
        let req = try XCTUnwrap(added.first)
        XCTAssertEqual(req.content.badge, NSNumber(value: 1), "Morning reminder must carry badge 1 (#15314)")
        XCTAssertEqual(req.trigger as? UNCalendarNotificationTrigger != nil, true)
        XCTAssertTrue(cancelled.isEmpty)
    }

    func testFinishedGameLeavesZeroBadgeWhileReminderOffNeverGetsBadgeOrRequest() async throws {
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        var appliedBadges: [Int] = []
        await DailyGameBadge625A.syncAppIconBadge(
            dailyGameEnabled: true,
            isPlayedToday: true,
            dailyReminderEnabled: true,
            applier: { appliedBadges.append($0) }
        )
        await DailyGameBadge625A.syncAppIconBadge(
            dailyGameEnabled: true,
            isPlayedToday: false,
            dailyReminderEnabled: false,
            applier: { appliedBadges.append($0) }
        )
        XCTAssertEqual(appliedBadges, [0, 0])

        var added: [UNNotificationRequest] = []
        var cancelled: [[String]] = []
        let reminder = DailyGameMorningReminder14725(
            defaults: defaults,
            addRequestHandler: { req in
                await MainActor.run { added.append(req) }
            },
            cancelRequestsHandler: { ids in
                cancelled.append(ids)
            },
            authorizationStatusHandler: { .authorized },
            dailyGameEnabledProvider: { true }
        )

        // Reminder OFF never schedules a request and cancels any existing one.
        reminder.setEnabled(false)
        let scheduledOff = await reminder.sync(playedToday: false, streak: 2)
        XCTAssertFalse(scheduledOff)
        XCTAssertTrue(added.isEmpty)
        XCTAssertTrue(cancelled.contains([DailyGameMorningReminder14725.notificationIdentifier]))

        // Turning reminder ON after finishing today keeps live icon badge at 0 and schedules tomorrow with badge 1.
        reminder.setEnabled(true)
        let beforeNine = try makePacificClock("2026-12-09 08:30")
        var pacificCalendar = Calendar(identifier: .gregorian)
        pacificCalendar.timeZone = DailyGameReturnPing12619.pacificTimeZone
        let scheduledTomorrow = await reminder.sync(playedToday: true, streak: 2, now: beforeNine, calendar: pacificCalendar)
        XCTAssertTrue(scheduledTomorrow)
        let tomorrowReq = try XCTUnwrap(added.last)
        XCTAssertEqual(tomorrowReq.content.badge, NSNumber(value: 1))
        let calTrigger = try XCTUnwrap(tomorrowReq.trigger as? UNCalendarNotificationTrigger)
        XCTAssertEqual(calTrigger.dateComponents.day, 10)
    }

    func testFailedRefreshKeepsAnAlreadyScheduledMorningReminder() async throws {
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }
        var pending: UNNotificationRequest?
        var reject = false
        let reminder = DailyGameMorningReminder14725(
            defaults: defaults,
            addRequestHandler: { request in
                try await MainActor.run {
                    if reject { throw CocoaError(.fileWriteUnknown) }
                    pending = request
                }
            },
            cancelRequestsHandler: { _ in pending = nil },
            authorizationStatusHandler: { .authorized },
            dailyGameEnabledProvider: { true }
        )
        reminder.setEnabled(true)
        let first = await reminder.sync(playedToday: false, now: try makePacificClock("2026-12-10 08:00"))
        XCTAssertTrue(first)
        let original = try XCTUnwrap(pending)
        reject = true
        let refreshed = await reminder.sync(playedToday: false, now: try makePacificClock("2026-12-10 08:10"))
        XCTAssertFalse(refreshed)
        XCTAssertTrue(pending === original)
    }

    func testFailedFinishedGameSyncCancelsTodaysUnplayedReminderInsteadOfFiringIt() async throws {
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }
        var pending: UNNotificationRequest?
        var reject = false
        let reminder = DailyGameMorningReminder14725(
            defaults: defaults,
            addRequestHandler: { request in
                try await MainActor.run {
                    if reject { throw CocoaError(.fileWriteUnknown) }
                    pending = request
                }
            },
            cancelRequestsHandler: { _ in pending = nil },
            authorizationStatusHandler: { .authorized },
            dailyGameEnabledProvider: { true }
        )
        reminder.setEnabled(true)
        let first = await reminder.sync(playedToday: false, now: try makePacificClock("2026-12-10 08:00"))
        XCTAssertTrue(first)
        XCTAssertNotNil(pending)
        reject = true
        let finishedSync = await reminder.sync(playedToday: true, now: try makePacificClock("2026-12-10 08:10"))
        XCTAssertFalse(finishedSync)
        XCTAssertNil(pending, "Today's unplayed reminder must be cancelled if scheduling tomorrow's reminder fails after finishing")
    }

    func testOldUnplayedRefreshCannotReplaceTomorrowsReminderAfterFinishing() async throws {
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }
        let started = AsyncGate()
        let release = AsyncGate()
        var checks = 0
        var pending: UNNotificationRequest?
        let reminder = DailyGameMorningReminder14725(
            defaults: defaults,
            addRequestHandler: { request in await MainActor.run { pending = request } },
            cancelRequestsHandler: { _ in pending = nil },
            authorizationStatusHandler: {
                let isFirst = await MainActor.run {
                    checks += 1
                    return checks == 1
                }
                if isFirst {
                    started.open()
                    await release.wait()
                }
                return .authorized
            },
            dailyGameEnabledProvider: { true }
        )
        reminder.setEnabled(true)
        let now = try makePacificClock("2026-12-10 08:10")
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = DailyGameReturnPing12619.pacificTimeZone
        let older = Task { await reminder.sync(playedToday: false, now: now, calendar: calendar) }
        await started.wait()
        let saved = await reminder.sync(playedToday: true, now: now, calendar: calendar)
        XCTAssertTrue(saved)
        release.open()
        _ = await older.value
        let trigger = try XCTUnwrap(pending?.trigger as? UNCalendarNotificationTrigger)
        XCTAssertEqual(trigger.dateComponents.day, 11)
    }

    func testTurningSwitchOffCancelsImmediatelyAndRemovesLateLandingRequest() async {
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        var cancelCalls: [[String]] = []
        let addStarted = AsyncGate()
        let allowAddFinish = AsyncGate()
        let authStarted = AsyncGate()
        let allowAuthFinish = AsyncGate()

        // Case 1: setEnabled(false) cancels immediately without calling sync.
        let immediateReminder = DailyGameMorningReminder14725(
            defaults: defaults,
            addRequestHandler: { _ in },
            cancelRequestsHandler: { ids in cancelCalls.append(ids) },
            authorizationStatusHandler: { .authorized },
            dailyGameEnabledProvider: { true }
        )
        immediateReminder.setEnabled(true)
        XCTAssertTrue(cancelCalls.isEmpty)
        immediateReminder.setEnabled(false)
        XCTAssertEqual(cancelCalls, [[DailyGameMorningReminder14725.notificationIdentifier]])

        // Case 2: Switch turned off while authorization check is in flight -> cancels and never adds request.
        var authRaceAdded = 0
        var authRaceCancelled: [[String]] = []
        let authRaceReminder = DailyGameMorningReminder14725(
            defaults: defaults,
            addRequestHandler: { _ in authRaceAdded += 1 },
            cancelRequestsHandler: { ids in authRaceCancelled.append(ids) },
            authorizationStatusHandler: {
                authStarted.open()
                await allowAuthFinish.wait()
                return .authorized
            },
            dailyGameEnabledProvider: { true }
        )
        authRaceReminder.setEnabled(true)
        let authTask = Task { await authRaceReminder.sync(playedToday: false, streak: 0) }
        await authStarted.wait()
        authRaceReminder.setEnabled(false)
        allowAuthFinish.open()
        let authResult = await authTask.value
        XCTAssertFalse(authResult)
        XCTAssertEqual(authRaceAdded, 0)
        XCTAssertGreaterThanOrEqual(authRaceCancelled.count, 2)

        // Case 3: Switch turned off while addRequestHandler is awaiting -> removes the late-landing request.
        var addRaceCancelled: [[String]] = []
        var addRaceAdded = 0
        let addRaceReminder = DailyGameMorningReminder14725(
            defaults: defaults,
            addRequestHandler: { _ in
                addStarted.open()
                await allowAddFinish.wait()
                addRaceAdded += 1
            },
            cancelRequestsHandler: { ids in addRaceCancelled.append(ids) },
            authorizationStatusHandler: { .authorized },
            dailyGameEnabledProvider: { true }
        )
        addRaceReminder.setEnabled(true)
        let addTask = Task { await addRaceReminder.sync(playedToday: false, streak: 1) }
        await addStarted.wait()
        addRaceCancelled.removeAll()
        addRaceReminder.setEnabled(false)
        XCTAssertEqual(addRaceCancelled.count, 1, "Switch off must remove existing pending request immediately")
        allowAddFinish.open()
        let addResult = await addTask.value
        XCTAssertFalse(addResult)
        XCTAssertEqual(addRaceAdded, 1)
        XCTAssertEqual(addRaceCancelled.count, 2, "Late-landing add request must be removed immediately after settling")
    }

    #if canImport(UIKit)
    private func hasAccessibilityIdentifier(_ target: String, in root: NSObject) -> Bool {
        var queue: [NSObject] = [root]
        var visited: Set<ObjectIdentifier> = [ObjectIdentifier(root)]
        let selector = NSSelectorFromString("accessibilityIdentifier")
        while !queue.isEmpty {
            let current = queue.removeFirst()
            let direct = (current as? UIAccessibilityIdentification)?.accessibilityIdentifier
            let kvc = direct ?? (current.responds(to: selector) ? current.value(forKey: "accessibilityIdentifier") as? String : nil)
            if kvc == target {
                return true
            }
            for child in DailyGameAXTreeCall227.children(of: current) {
                if visited.insert(ObjectIdentifier(child)).inserted {
                    queue.append(child)
                }
            }
        }
        return false
    }

    func testPreferencesNotificationsSectionShowsDailyReminderSwitchAt390pt() throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let auth = AuthManager()
        auth.user = nil
        let nav = NavigationCoordinator()

        let view = NavigationStack {
            PreferencesView(gameAlertsEnabledForTest: false, notificationAuthStatusForTest: .authorized)
        }
        .environmentObject(auth)
        .environmentObject(nav)
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, .light)

        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        let host = hostForMeasurement(view, at: .large)
        host.overrideUserInterfaceStyle = .light
        host.view.frame = bounds
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        let fmt = UIGraphicsImageRendererFormat(for: UITraitCollection(traitsFrom: [
            UITraitCollection(displayScale: 2.0),
            UITraitCollection(userInterfaceStyle: .light)
        ]))
        fmt.opaque = true
        let img = UIGraphicsImageRenderer(bounds: window.bounds, format: fmt).image { ctx in
            UIColor.white.setFill()
            ctx.fill(window.bounds)
            if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) {
                window.layer.render(in: ctx.cgContext)
            }
        }

        let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).joined(separator: " | ")
        XCTAssertTrue(strings.contains("Notifications"), "Missing Notifications header: \(strings)")
        XCTAssertTrue(strings.contains("Daily reminder"), "Missing Daily reminder switch in Preferences: \(strings)")
        XCTAssertTrue(
            hasAccessibilityIdentifier("preferences.dailyReminderToggle", in: host),
            "Missing preferences.dailyReminderToggle in Preferences AX tree: \(strings)"
        )

        #if canImport(Vision)
        if let cg = img.cgImage {
            let req = VNRecognizeTextRequest()
            req.recognitionLevel = .fast
            req.usesLanguageCorrection = false
            try? VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
            let ocr = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
            XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Daily reminder"), "Rendered Preferences missing Daily reminder: \(ocr)")
        }
        #endif
    }
    #endif
}
