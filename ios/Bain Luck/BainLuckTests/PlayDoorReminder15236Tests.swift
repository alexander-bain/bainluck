import Foundation
import SwiftUI
import UserNotifications
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

/// `#15236` Play tab reminder offer after today's game finishes:
/// - When `isPlayedToday` and notifications are not authorized (`.notDetermined` or `.denied`),
///   draws `"Want to know when tomorrow's game is ready?"` + `"Remind me tomorrow"` under `"See today's game"`.
/// - When notifications are authorized or today's game is not finished, hides both.
/// - Both the Play tab and the end screen call `DailyGameView12619.performReminderOptIn14725`.
@MainActor
final class PlayDoorReminder15236Tests: XCTestCase {

    func testSharedHelperAsksPermissionOnNotDeterminedOpensSettingsOnDeniedAndCountsReminderYes() async throws {
        let suiteName = "PlayDoorReminder15236.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var addedRequests: [UNNotificationRequest] = []
        let reminder = DailyGameMorningReminder14725(
            defaults: defaults,
            addRequestHandler: { req in addedRequests.append(req) },
            cancelRequestsHandler: { _ in },
            authorizationStatusHandler: { .authorized },
            dailyGameEnabledProvider: { true }
        )

        var reminderChoices: [Bool] = []
        let tracker = DailyGameReturnPing12619(
            defaults: defaults,
            endpointURLProvider: { nil },
            deliveryAllowed: { false }
        )
        let funnel = DailyGameFunnelRecorder12619(
            recordFirstCardAnswered: {},
            recordEasyFinished: {},
            recordAllFifteenFinished: {},
            recordInviteSent: {},
            recordReminderChoice: { accepted in reminderChoices.append(accepted) },
            recordAccountChoice: { _ in }
        )
        let vm = DailyGameViewModel12619(tracker: tracker, funnel: funnel, runClockLoop: false)

        // 1. Denied -> opens Settings, never runs system prompt, never counts reminder_yes or schedules.
        var promptCalls = 0
        var settingsCalls = 0
        let deniedResult = await DailyGameView12619.performReminderOptIn14725(
            vm: vm,
            isSignedIn: false,
            playedToday: true,
            onRequestReminder: {
                promptCalls += 1
                return true
            },
            morningReminder: reminder,
            authorizationStatusProvider: { .denied },
            openSettingsHandler: { settingsCalls += 1 },
            advancePostResultAsk: false
        )
        XCTAssertFalse(deniedResult)
        XCTAssertEqual(settingsCalls, 1)
        XCTAssertEqual(promptCalls, 0)
        XCTAssertTrue(addedRequests.isEmpty)
        XCTAssertTrue(reminderChoices.isEmpty)

        // 2. Never asked -> runs system ask, counts `reminder_yes`, and schedules tomorrow's reminder.
        let askedResult = await DailyGameView12619.performReminderOptIn14725(
            vm: vm,
            isSignedIn: false,
            playedToday: true,
            onRequestReminder: {
                promptCalls += 1
                return true
            },
            morningReminder: reminder,
            authorizationStatusProvider: { .notDetermined },
            openSettingsHandler: { settingsCalls += 1 },
            advancePostResultAsk: false
        )
        XCTAssertTrue(askedResult)
        XCTAssertEqual(promptCalls, 1)
        XCTAssertEqual(settingsCalls, 1)
        XCTAssertEqual(reminderChoices, [true])
        XCTAssertEqual(addedRequests.count, 1)
    }

    func testPlayTabAndEndScreenCallSameSharedReminderFunctionAndCopyMatches() throws {
        XCTAssertEqual(PlayDoorCopy14973.reminderPromptLine, "Want to know when tomorrow's game is ready?")
        XCTAssertEqual(PlayDoorCopy14973.reminderButton, "Remind me tomorrow")
        XCTAssertEqual(DailyGameCopy12619.reminderAcceptCTA, "Remind me tomorrow")

        let sourceURL = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck/Views/DailyGameView12619.swift")
        let source = try String(contentsOf: sourceURL, encoding: .utf8)
        let callMatches = source.components(separatedBy: "performReminderOptIn14725(").count - 1
        // 1 definition + 1 checklist caller (`performChecklistReminderOptIn728`)
        // + 1 end-screen caller (`triggerReminderOptIn`) + 1 Play tab caller (`onRemindMeTomorrow`).
        XCTAssertEqual(callMatches, 4, "Expected checklist, end screen, and Play tab to share performReminderOptIn14725")
    }

    #if os(iOS)
    func testPlayTabDrawsPromptForNeverAskedAndRefusedHidesWhenAuthorizedOrUnplayedAt390pt() throws {
        let outDir = ProcessInfo.processInfo.environment["EXPORT_15236_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_15236_DIR"]
        if let outDir {
            try FileManager.default.createDirectory(atPath: outDir, withIntermediateDirectories: true)
        }

        let examples3: [GuessFirstScreenExample14966] = [
            GuessFirstScreenExample14966(percent: 18, clause: "the Harbor City Comets win the North Cup", emoji: "🏒"),
            GuessFirstScreenExample14966(percent: 27, clause: "a mild winter hits the valley", emoji: "❄️"),
            GuessFirstScreenExample14966(percent: 44, clause: "Cedar Valley wins Best Picture", emoji: "🎬"),
        ]

        let states: [(
            slug: String,
            isPlayedToday: Bool,
            authStatus: UNAuthorizationStatus,
            expectOffer: Bool,
            dynamicType: DynamicTypeSize,
            uiSize: UIContentSizeCategory
        )] = [
            ("15236-state1-never-asked-390", true, .notDetermined, true, .large, .large),
            ("15236-state2-refused-390", true, .denied, true, .large, .large),
            ("15236-state3-notifications-on-390", true, .authorized, false, .large, .large),
            ("15236-unplayed-not-determined", false, .notDetermined, false, .large, .large),
            ("15236-state1-never-asked-ax5-390", true, .notDetermined, true, .accessibility5, .accessibilityExtraExtraExtraLarge),
        ]

        for s in states {
            let view = NavigationStack {
                PlayDoorView14973(
                    isPlayedToday: s.isPlayedToday,
                    hasFinishedAnyGame: s.isPlayedToday,
                    isSignedIn: true,
                    notificationAuthorizationStatus: s.authStatus,
                    preloadedExamples: examples3,
                    dailyDestination: { Text("Daily") },
                    rodeoDestination: { Text("Rodeo") },
                    showdownDestination: { Text("Showdown") }
                )
            }
            let (img, joined, host) = Self.renderPhone(
                view,
                dynamicType: s.dynamicType,
                uiSize: s.uiSize
            )
            XCTAssertFalse(joined.isEmpty, "\(s.slug) collected no text")
            if s.isPlayedToday {
                XCTAssertTrue(joined.contains("See today's game"), "\(s.slug) missing See today's game: \(joined)")
            }
            if s.expectOffer {
                XCTAssertTrue(joined.contains("Want to know when tomorrow's game is ready?"), "\(s.slug) missing reminder prompt: \(joined)")
                XCTAssertTrue(joined.contains("Remind me tomorrow"), "\(s.slug) missing Remind me tomorrow: \(joined)")
                XCTAssertNotNil(Self.findElement(identifiedBy: "playDoor14973.remindMeTomorrow", in: host), "\(s.slug) missing button id")
            } else {
                XCTAssertFalse(joined.contains("Want to know when tomorrow's game is ready?"), "\(s.slug) must hide reminder prompt: \(joined)")
                XCTAssertFalse(joined.contains("Remind me tomorrow"), "\(s.slug) must hide Remind me tomorrow: \(joined)")
            }

            let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(
                in: img,
                ignoring: [
                    PlayDoorCopy14973.examplesCardTitle,
                    PlayDoorCopy14973.examplesCardTitle.replacingOccurrences(of: "…", with: "..."),
                ]
            )
            XCTAssertTrue(ellipses.isEmpty, "\(s.slug) truncated: \(ellipses)")

            if let outDir, s.slug.hasSuffix("-390") {
                let url = URL(fileURLWithPath: outDir).appendingPathComponent("\(s.slug).png")
                try XCTUnwrap(img.pngData()).write(to: url)
            }
        }
    }

    func testFirstFrameUsesCachedNotificationStatusAndDrawsOfferWithoutPostLoadJump() throws {
        let suite = "PlayDoorReminderFirstFrame.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }

        let tracker = DailyGameReturnPing12619(
            defaults: defaults,
            endpointURLProvider: { nil },
            deliveryAllowed: { false }
        )
        let editionURL = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .appendingPathComponent("Fixtures")
            .appendingPathComponent("ServerBuilt")
            .appendingPathComponent("guess_today.json")
        let decodedEdition = try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(contentsOf: editionURL))
        let today = DailyGameBadge625A.pacificDayString()
        let edition = DailyGameEdition12619(
            day: today,
            todayDay: today,
            isToday: true,
            editionCode: decodedEdition.editionCode,
            frozenAt: decodedEdition.frozenAt,
            returnForecastPercent: decodedEdition.returnForecastPercent,
            betCheckYesPct: decodedEdition.betCheckYesPct,
            pack: DailyGamePack12619(
                id: today,
                code: decodedEdition.pack.code,
                asOf: decodedEdition.pack.asOf,
                perRound: decodedEdition.pack.perRound,
                steps: decodedEdition.pack.steps,
                coinTaps: decodedEdition.pack.coinTaps,
                coinSliders: decodedEdition.pack.coinSliders,
                topics: decodedEdition.pack.topics,
                cards: decodedEdition.pack.cards
            )
        )

        let nmDefaultsKey = "bainluck_last_known_notification_auth_status_v1"
        let hadSavedStatus = UserDefaults.standard.object(forKey: nmDefaultsKey) != nil
        let previousSavedRaw = UserDefaults.standard.integer(forKey: nmDefaultsKey)
        let previousCachedStatus = NotificationManager.shared.cachedAuthorizationStatus
        defer {
            NotificationManager.shared.recordAuthorizationStatus(previousCachedStatus)
            if !hadSavedStatus {
                UserDefaults.standard.removeObject(forKey: nmDefaultsKey)
            } else {
                UserDefaults.standard.set(previousSavedRaw, forKey: nmDefaultsKey)
            }
        }

        // Hold the async OS status reader suspended so renderPhone inspects Frame 1 directly from cachedAuthorizationStatus.
        let pendingReader: @Sendable () async -> UNAuthorizationStatus = {
            try? await Task.sleep(nanoseconds: 60_000_000_000)
            return .notDetermined
        }

        // First-frame host render with cached `.notDetermined` must already render the offer before any async task finishes.
        NotificationManager.shared.recordAuthorizationStatus(.notDetermined)
        let notDeterminedVM = DailyGameViewModel12619(
            loader: { edition },
            tracker: tracker,
            runClockLoop: false,
            todayDayPT: today
        )
        notDeterminedVM.seedForTesting(
            edition,
            startAtIndex: 14,
            answers: Array(repeating: 50, count: edition.pack.cards.count),
            phase: .finished
        )

        let nav1 = NavigationCoordinator()
        nav1.dailyGameEnabledForTabRouting = true
        nav1.selectedTab = .play
        let hostView1 = DailyGameTabHost12619(
            vm: notDeterminedVM,
            notificationAuthStatusReader: pendingReader
        )
            .environmentObject(nav1)
            .environmentObject(AuthManager(restoreOnInit: false))
        let (_, joined1, root1) = Self.renderPhone(
            hostView1,
            dynamicType: .large,
            uiSize: .large
        )
        XCTAssertTrue(joined1.contains("Want to know when tomorrow's game is ready?"), "First frame missing offer prompt: \(joined1)")
        XCTAssertTrue(joined1.contains("Remind me tomorrow"), "First frame missing offer button: \(joined1)")
        XCTAssertNotNil(Self.findElement(identifiedBy: "playDoor14973.reminderOffer", in: root1.view))

        // Cached `.denied` persists across UserDefaults and also draws the offer on frame 1.
        NotificationManager.shared.recordAuthorizationStatus(.denied)
        XCTAssertEqual(UserDefaults.standard.integer(forKey: nmDefaultsKey), UNAuthorizationStatus.denied.rawValue)
        let (_, joinedDenied, rootDenied) = Self.renderPhone(
            DailyGameTabHost12619(vm: notDeterminedVM, notificationAuthStatusReader: pendingReader)
                .environmentObject(nav1)
                .environmentObject(AuthManager(restoreOnInit: false)),
            dynamicType: .large,
            uiSize: .large
        )
        XCTAssertTrue(joinedDenied.contains("Want to know when tomorrow's game is ready?"), "Denied first frame missing offer: \(joinedDenied)")
        XCTAssertNotNil(Self.findElement(identifiedBy: "playDoor14973.reminderOffer", in: rootDenied.view))

        // Cached `.authorized` omits the offer cleanly on frame 1.
        NotificationManager.shared.recordAuthorizationStatus(.authorized)
        let (_, joinedAuthorized, _) = Self.renderPhone(
            DailyGameTabHost12619(vm: notDeterminedVM, notificationAuthStatusReader: pendingReader)
                .environmentObject(nav1)
                .environmentObject(AuthManager(restoreOnInit: false)),
            dynamicType: .large,
            uiSize: .large
        )
        XCTAssertFalse(joinedAuthorized.contains("Want to know when tomorrow's game is ready?"), "Authorized first frame showed offer: \(joinedAuthorized)")
        XCTAssertFalse(joinedAuthorized.contains("Remind me tomorrow"), "Authorized first frame showed offer CTA: \(joinedAuthorized)")
    }

    func testDailyGameTabHostStartsEditionLoadBeforeNotificationAuthStatusResolves() async throws {
        // Measure live UNUserNotificationCenter status lookup latency (XPC round-trip).
        var liveSamplesMs: [Double] = []
        for _ in 0..<3 {
            let t0 = ContinuousClock.now
            _ = await NotificationManager.shared.notificationAuthorizationStatus()
            let dt = ContinuousClock.now - t0
            let ms = Double(dt.components.seconds) * 1000.0 + Double(dt.components.attoseconds) / 1e15
            liveSamplesMs.append(ms)
        }
        print("[PlayTabHostAuthMeasure] NotificationManager cold/warm samples (ms): \(liveSamplesMs)")

        let suiteName = "PlayDoorAuthParallel.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let editionURL = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .appendingPathComponent("Fixtures")
            .appendingPathComponent("ServerBuilt")
            .appendingPathComponent("guess_today.json")
        let decodedEdition = try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(contentsOf: editionURL))
        let today = DailyGameBadge625A.pacificDayString()
        let edition = DailyGameEdition12619(
            day: today,
            todayDay: today,
            isToday: true,
            editionCode: decodedEdition.editionCode,
            frozenAt: decodedEdition.frozenAt,
            returnForecastPercent: decodedEdition.returnForecastPercent,
            betCheckYesPct: decodedEdition.betCheckYesPct,
            pack: DailyGamePack12619(
                id: today,
                code: decodedEdition.pack.code,
                asOf: decodedEdition.pack.asOf,
                perRound: decodedEdition.pack.perRound,
                steps: decodedEdition.pack.steps,
                coinTaps: decodedEdition.pack.coinTaps,
                coinSliders: decodedEdition.pack.coinSliders,
                topics: decodedEdition.pack.topics,
                cards: decodedEdition.pack.cards
            )
        )
        let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
        let mountTime = ContinuousClock.now
        let loaderStartedAt = LockedTimestampBox15236()
        let vm = DailyGameViewModel12619(
            loader: {
                loaderStartedAt.record(since: mountTime)
                return edition
            },
            tracker: tracker,
            runClockLoop: false
        )

        // The answer about notifications stays out until the test lets it go. What counts is the order:
        // the game has to start loading while that answer is still out, however slow this Mac is.
        let permissionAnswer = HeldAnswer12982()
        defer { permissionAnswer.release() }
        let heldAuthReader: @Sendable () async -> UNAuthorizationStatus = {
            await permissionAnswer.wait()
            return .denied
        }

        let nav = NavigationCoordinator()
        nav.dailyGameEnabledForTabRouting = true
        nav.selectedTab = .play
        let hostView = DailyGameTabHost12619(vm: vm, notificationAuthStatusReader: heldAuthReader)
            .environmentObject(nav)
            .environmentObject(AuthManager(restoreOnInit: false))
        let host = hostForMeasurement(hostView, at: .large)
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = try XCTUnwrap(scenes.first { $0.activationState == .foregroundActive } ?? scenes.first)
        let window = UIWindow(windowScene: scene)
        window.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.frame = window.bounds
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        _ = await waitUntil12982({
            loaderStartedAt.elapsedMs != nil && permissionAnswer.wasAskedFor
        }, each: { host.view.layoutIfNeeded() })
        XCTAssertTrue(permissionAnswer.wasAskedFor, "The Play tab never asked about notifications")
        let elapsedMs = try XCTUnwrap(
            loaderStartedAt.elapsedMs,
            "DailyGameTabHost12619 must start the edition load without waiting for the answer about notifications"
        )
        print("[PlayTabHostAuthMeasure] edition loader started after \(elapsedMs) ms, with the answer about notifications still out")
    }

    private final class LockedTimestampBox15236: @unchecked Sendable {
        private let lock = NSLock()
        private var value: Double?
        var elapsedMs: Double? {
            lock.lock()
            defer { lock.unlock() }
            return value
        }
        func record(since start: ContinuousClock.Instant) {
            let dt = ContinuousClock.now - start
            let ms = Double(dt.components.seconds) * 1000.0 + Double(dt.components.attoseconds) / 1e15
            lock.lock()
            if value == nil { value = ms }
            lock.unlock()
        }
    }

    private static func renderPhone<V: View>(
        _ view: V,
        dynamicType: DynamicTypeSize,
        uiSize: UIContentSizeCategory
    ) -> (image: UIImage, joined: String, host: UIViewController) {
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

        let width: CGFloat = 390
        let bounds = CGRect(x: 0, y: 0, width: width, height: dynamicType.isAccessibilitySize ? 1900 : 900)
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

        let minDeadline = Date().addingTimeInterval(0.25)
        let maxDeadline = Date().addingTimeInterval(1.0)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        } while Date() < maxDeadline && (Date() < minDeadline || DailyGameAXTreeCall227.strings(in: host).isEmpty)

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { ctx in
            host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
            _ = ctx
        }
        let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
        return (image, strings.joined(separator: " "), host)
    }

    private static func findElement(identifiedBy identifier: String, in root: NSObject) -> NSObject? {
        var queue: [NSObject] = [root]
        var visited: Set<ObjectIdentifier> = [ObjectIdentifier(root)]
        while !queue.isEmpty {
            let current = queue.removeFirst()
            let direct = (current as? UIAccessibilityIdentification)?.accessibilityIdentifier
            let kvc: String? = direct ?? (
                current.responds(to: NSSelectorFromString("accessibilityIdentifier"))
                    ? current.value(forKey: "accessibilityIdentifier") as? String
                    : nil
            )
            if kvc == identifier {
                return current
            }
            for child in DailyGameAXTreeCall227.children(of: current) {
                if visited.insert(ObjectIdentifier(child)).inserted {
                    queue.append(child)
                }
            }
        }
        return nil
    }
    #endif
}
