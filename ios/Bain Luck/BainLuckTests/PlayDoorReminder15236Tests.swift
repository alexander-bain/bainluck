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
