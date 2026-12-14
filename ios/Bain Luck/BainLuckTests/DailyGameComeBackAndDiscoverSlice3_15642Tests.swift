import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Guards `#15642` Slice 3 in the app:
/// - Come-back reminder ask with 3 true native reasons (`"A reminder at 9:00 AM..."`,
///   `"A 1 on the icon..."`, `"The crown icon..."`) + `"Remind me at 9:00 AM"` + 3-day `"No thanks"` cooldown.
/// - Side-by-side `"More to play"` cards (`"The Rodeo"` + `"Showdown"`).
/// - `"Every card was a live number"` / `"See what is moving today"` Discover card.
/// - Zero truncation ellipses on 390pt light renders + AX5.
@MainActor
final class DailyGameComeBackAndDiscoverSlice3_15642Tests: XCTestCase {

    func testThreeDayNoThanksCooldownExpiresAfterSeventyTwoHours() {
        let suite = "ComeBackCooldown.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        defer { defaults.removePersistentDomain(forName: suite) }

        let store = DailyGameComeBackDismissStore15642(defaults: defaults)
        let start = Date(timeIntervalSince1970: 1_797_100_000)

        XCTAssertFalse(store.isDismissed(now: start))
        store.dismissForThreeDays(now: start)
        XCTAssertTrue(store.isDismissed(now: start.addingTimeInterval(60)))
        XCTAssertTrue(store.isDismissed(now: start.addingTimeInterval(3 * 24 * 3600 - 1)))
        XCTAssertFalse(store.isDismissed(now: start.addingTimeInterval(3 * 24 * 3600 + 1)))
    }

    func testComeBackReminderMoreToPlaySideBySideAndWhatBainLuckIsRenderAt390AndAX5() async throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let suite = "Slice3Views.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        defer { defaults.removePersistentDomain(forName: suite) }

        var discoverTappedCount = 0
        var remindTappedCount = 0
        var noThanksTappedCount = 0

        // 1. Open state: Come-back reminder ask + More to play (side-by-side) + What Bain Luck is.
        let openStack = NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    DailyGameComeBackReminderCard15642(
                        isBusy: false,
                        isAccepted: false,
                        statusNote: nil,
                        onRemind: { remindTappedCount += 1 },
                        onNoThanks: { noThanksTappedCount += 1 }
                    )
                    DailyGamePostResultPanel14966(
                        isSignedIn: false,
                        rodeoDestination: { Text("Rodeo") },
                        showdownDestination: { Text("Showdown") }
                    )
                    DailyGameWhatBainLuckIsCard15642 {
                        discoverTappedCount += 1
                    }
                }
                .padding(16)
            }
            .background(DS.surface)
        }

        let renderedOpen = try Self.renderAndCheck(openStack, width: 390, height: 820, dynamicType: .large, fileName: "slice3-comeback-more-discover-390.png") { host in
            let rodeoEl = try XCTUnwrap(Self.waitForInteractiveElement(identifiedBy: "dailyGame14966.postResult.rodeo", matchingLabelContains: DailyGameCopy12619.postResultRodeoTitle, in: host))
            let showdownEl = try XCTUnwrap(Self.waitForInteractiveElement(identifiedBy: "dailyGame14966.postResult.showdown", matchingLabelContains: DailyGameCopy12619.postResultShowdownTitle, in: host))
            XCTAssertLessThan(
                abs(rodeoEl.accessibilityFrame.midY - showdownEl.accessibilityFrame.midY),
                12.0,
                "More to play cards must render side by side at 390pt: rodeo=\(rodeoEl.accessibilityFrame), showdown=\(showdownEl.accessibilityFrame)"
            )
            XCTAssertLessThan(rodeoEl.accessibilityFrame.maxX, showdownEl.accessibilityFrame.minX + 1.0)
            let remindEl = try XCTUnwrap(Self.waitForInteractiveElement(identifiedBy: "dailyGame15642.comeBackAsk.remind", matchingLabelContains: DailyGameCopy12619.comeBackReminderCTA, in: host))
            XCTAssertGreaterThanOrEqual(remindEl.accessibilityFrame.height, 44.0)
            let discoverEl = try XCTUnwrap(Self.waitForInteractiveElement(identifiedBy: "dailyGame15642.whatBainLuckIs.discover", matchingLabelContains: DailyGameCopy12619.whatBainLuckIsExploreCTA, in: host))
            XCTAssertGreaterThanOrEqual(discoverEl.accessibilityFrame.height, 44.0)
        }
        let openText = renderedOpen.strings.joined(separator: " | ")
        XCTAssertTrue(openText.contains(DailyGameCopy12619.comeBackReminderHeading), openText)
        for reason in DailyGameCopy12619.comeBackReminderReasons {
            XCTAssertTrue(openText.contains(reason), "Missing reason '\(reason)': \(openText)")
        }
        XCTAssertTrue(openText.contains(DailyGameCopy12619.comeBackReminderCTA), openText)
        XCTAssertTrue(openText.contains(DailyGameCopy12619.postResultMoreWaysHeading), openText)
        XCTAssertTrue(openText.contains(DailyGameCopy12619.whatBainLuckIsHeading), openText)
        XCTAssertTrue(openText.contains(DailyGameCopy12619.whatBainLuckIsExploreCTA), openText)
        _ = (discoverTappedCount, remindTappedCount, noThanksTappedCount)

        // 2. Accepted confirmation note ("Reminder set for 9:00 AM.")
        let acceptedCard = DailyGameComeBackReminderCard15642(
            isBusy: false,
            isAccepted: true,
            statusNote: nil,
            onRemind: {},
            onNoThanks: {}
        )
        .padding(16)
        .background(DS.surface)

        let renderedAccepted = try Self.renderAndCheck(acceptedCard, width: 390, height: 340, dynamicType: .large, fileName: "slice3-comeback-accepted-390.png")
        let acceptedText = renderedAccepted.strings.joined(separator: " | ")
        XCTAssertTrue(acceptedText.contains(DailyGameCopy12619.comeBackReminderDoneNote), acceptedText)
        XCTAssertFalse(acceptedText.contains(DailyGameCopy12619.comeBackReminderNoThanks), acceptedText)

        // 3. AX5 stacking without truncation
        _ = try Self.renderAndCheck(openStack, width: 390, height: 2200, dynamicType: .accessibility5, fileName: nil)
    }

    // MARK: - Helpers

    private static func renderAndCheck<V: View>(
        _ content: V,
        width: CGFloat,
        height: CGFloat,
        dynamicType: DynamicTypeSize,
        fileName: String?,
        afterMount: ((UIViewController) throws -> Void)? = nil
    ) throws -> (host: UIViewController, strings: [String]) {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let wrapped = content
            .environment(\.colorScheme, .light)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.dynamicTypeSize, dynamicType)
            .frame(width: width, height: height, alignment: .top)
            .background(DS.surface)
        let host = hostForMeasurement(wrapped, at: dynamicType)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        host.traitOverrides.preferredContentSizeCategory = dynamicType == .accessibility5
            ? .accessibilityExtraExtraExtraLarge
            : .large

        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = try XCTUnwrap(scenes.first { $0.activationState == .foregroundActive } ?? scenes.first)
        let window = UIWindow(windowScene: scene)
        window.frame = CGRect(x: 0, y: 0, width: width, height: height)
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        host.view.frame = window.bounds
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2
        let img = UIGraphicsImageRenderer(size: CGSize(width: width, height: height), format: fmt).image { ctx in
            UIColor.white.setFill()
            ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))
            if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) {
                window.layer.render(in: ctx.cgContext)
            }
        }
        if let fileName,
           let outRaw = ProcessInfo.processInfo.environment["TEST_RUNNER_BL_SAVE_15642_SLICE3_RENDERS_DIR"]
            ?? ProcessInfo.processInfo.environment["BL_SAVE_15642_SLICE3_RENDERS_DIR"],
           !outRaw.isEmpty {
            let dir = URL(fileURLWithPath: outRaw, isDirectory: true)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try XCTUnwrap(img.pngData()).write(to: dir.appendingPathComponent(fileName))
        }
        let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: img)
        XCTAssertTrue(ellipses.isEmpty, "Unexpected truncation ellipses in \(fileName ?? "view"): \(ellipses)")
        try afterMount?(host)
        let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
        return (host, strings)
    }

    private static func waitForInteractiveElement(
        identifiedBy identifier: String,
        matchingLabelContains token: String,
        in host: UIViewController,
        timeout: TimeInterval = 5.0
    ) -> NSObject? {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let deadline = Date().addingTimeInterval(timeout)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            if let found = DailyGameAXTreeCall227.element(identifiedBy: identifier, in: host)
                ?? DailyGameAXTreeCall227.element(identifiedBy: identifier, in: host.view)
                ?? findInteractiveElement(matchingLabelContains: token, in: host)
                ?? findInteractiveElement(matchingLabelContains: token, in: host.view) {
                return found
            }
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        } while Date() < deadline
        return DailyGameAXTreeCall227.element(identifiedBy: identifier, in: host)
            ?? DailyGameAXTreeCall227.element(identifiedBy: identifier, in: host.view)
            ?? findInteractiveElement(matchingLabelContains: token, in: host)
            ?? findInteractiveElement(matchingLabelContains: token, in: host.view)
    }

    private static func findInteractiveElement(matchingLabelContains token: String, in root: NSObject) -> NSObject? {
        if let label = root.accessibilityLabel,
           label.localizedCaseInsensitiveContains(token),
           (root.accessibilityTraits.contains(.button) || root.accessibilityTraits.contains(.link)) {
            return root
        }
        for child in DailyGameAXTreeCall227.children(of: root) {
            if let found = findInteractiveElement(matchingLabelContains: token, in: child) {
                return found
            }
        }
        return nil
    }
}
