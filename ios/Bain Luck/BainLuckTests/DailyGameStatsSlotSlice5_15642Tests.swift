import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Guards `#15642` Slice 5 ("You, over time" fixed-height stats card & signed-out ask placement)
/// and `#14341` late stats arrival (`0pt` layout shift across loading/unavailable/empty/loaded).
@MainActor
final class DailyGameStatsSlotSlice5_15642Tests: XCTestCase {

    func testStatsLeadFindingRespectsFiveCardMinimumSampleAndSparseRead() throws {
        let strongJSON = Data(#"""
        {
          "available": true,
          "error": null,
          "days_played": 3,
          "current_streak": 3,
          "best_streak": 3,
          "best_score": 912,
          "average_score": 814.6,
          "accuracy_by_topic": {
            "Stars": {"hits": 2, "cards": 2, "earned_points": 180, "max_points": 200, "accuracy": 1.0},
            "Sports": {"hits": 4, "cards": 5, "earned_points": 420, "max_points": 500, "accuracy": 0.8},
            "Culture": {"hits": 5, "cards": 8, "earned_points": 450, "max_points": 800, "accuracy": 0.625}
          },
          "recent_plays": []
        }
        """#.utf8)
        let strong = try DailyGameMyStats15594.decode(from: strongJSON)
        XCTAssertEqual(strong.rankedTopics.first?.topic, "Sports")
        XCTAssertEqual(strong.statsLeadFinding15642, "Strongest on Sports at 80% (4 of 5).")
        XCTAssertEqual(strong.formattedAverageScore, "815")

        let sparseJSON = Data(#"""
        {
          "available": true,
          "error": null,
          "days_played": 1,
          "current_streak": 1,
          "best_streak": 1,
          "best_score": 760,
          "average_score": 760.0,
          "accuracy_by_topic": {
            "Odd stuff": {"hits": 2, "cards": 3, "earned_points": 160, "max_points": 300, "accuracy": 0.667}
          },
          "recent_plays": []
        }
        """#.utf8)
        let sparse = try DailyGameMyStats15594.decode(from: sparseJSON)
        XCTAssertEqual(sparse.statsLeadFinding15642, "Early lead on Odd stuff at 67% (2 of 3).")

        let emptyJSON = Data(#"""
        {
          "available": true,
          "error": null,
          "days_played": 0,
          "current_streak": 0,
          "best_streak": 0,
          "best_score": null,
          "average_score": null,
          "accuracy_by_topic": {},
          "recent_plays": []
        }
        """#.utf8)
        let empty = try DailyGameMyStats15594.decode(from: emptyJSON)
        XCTAssertEqual(empty.statsLeadFinding15642, DailyGameCopy12619.statsSlotTopicsEmptyBody)
    }

    func testLateStatsArrivalCausesZeroShiftAcrossAllSignedInStatesAt390() throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()

        let populatedJSON = Data(#"""
        {
          "available": true,
          "error": null,
          "days_played": 4,
          "current_streak": 3,
          "best_streak": 4,
          "best_score": 912,
          "average_score": 814.6,
          "accuracy_by_topic": {
            "Sports": {"hits": 4, "cards": 5, "earned_points": 420, "max_points": 500, "accuracy": 0.8},
            "Culture": {"hits": 5, "cards": 8, "earned_points": 450, "max_points": 800, "accuracy": 0.625},
            "Odd stuff": {"hits": 1, "cards": 2, "earned_points": 80, "max_points": 200, "accuracy": 0.5}
          },
          "recent_plays": []
        }
        """#.utf8)
        let populated = try DailyGameMyStats15594.decode(from: populatedJSON)
        let empty = DailyGameMyStats15594(
            available: true,
            error: nil,
            daysPlayed: 0,
            currentStreak: 0,
            bestStreak: 0,
            bestScore: nil,
            averageScore: nil,
            accuracyByTopic: [:],
            recentPlays: []
        )

        var measuredAnchorYs: [CGFloat] = []
        let configs: [(stats: DailyGameMyStats15594?, loading: Bool, failed: Bool)] = [
            (nil, true, false),
            (nil, false, true),
            (empty, false, false),
            (populated, false, false),
        ]

        for cfg in configs {
            let stack = VStack(alignment: .leading, spacing: 14) {
                DailyGameStatsSlotCard15642(
                    isSignedIn: true,
                    stats: cfg.stats,
                    isLoading: cfg.loading,
                    loadFailed: cfg.failed,
                    dayPossessive: "today's",
                    isSigningIn: false,
                    authErrorMessage: nil,
                    onClearAuthError: {},
                    onAppleSignIn: {},
                    onGoogleSignIn: {},
                    onRetryStats: {}
                )
                Text("Below Over Time Anchor")
                    .font(.subheadline)
                    .accessibilityIdentifier("dailyGame15642.slice5.anchor")
            }
            .padding(16)
            .background(DS.surface)

            _ = try Self.renderAndCheck(stack, width: 390, height: 420, dynamicType: .large, fileName: nil) { host in
                let anchor = try XCTUnwrap(
                    Self.waitForElement(identifiedBy: "dailyGame15642.slice5.anchor", matchingLabel: "Below Over Time Anchor", in: host)
                )
                measuredAnchorYs.append(anchor.accessibilityFrame.minY)
            }
        }

        XCTAssertEqual(measuredAnchorYs.count, 4)
        let baselineY = try XCTUnwrap(measuredAnchorYs.first)
        for y in measuredAnchorYs {
            XCTAssertLessThan(abs(y - baselineY), 0.5, "Late stats changed anchor Y from \(baselineY) to \(y)")
        }
    }

    func testSignedInLoadedSignedOutSlotAndAX5RenderWithoutTruncation() throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let copyStrings = [
            DailyGameCopy12619.statsSlotHeading,
            DailyGameCopy12619.statsSlotLoadingBadge,
            DailyGameCopy12619.statsSlotLoadingBody,
            DailyGameCopy12619.statsSlotUnavailableFallback,
            DailyGameCopy12619.statsSlotRetryCTA,
            DailyGameCopy12619.statsSlotEmptyBody,
            DailyGameCopy12619.statsSlotTopicsEmptyBody,
            DailyGameCopy12619.statsSlotStreakTile,
            DailyGameCopy12619.statsSlotBestTile,
            DailyGameCopy12619.statsSlotAverageTile,
            DailyGameCopy12619.statsSlotAddAnswersLine(dayPossessive: "today's"),
            DailyGameCopy12619.statsSlotSparseNote(daysPlayed: 1),
        ]
        for str in copyStrings {
            XCTAssertFalse(str.contains("\u{2014}") || str.contains("\u{2013}") || str.contains("--"), "Long dash in: \(str)")
            let lower = str.lowercased()
            for banned in ["bet", "bets", "betting", "wager", "wagers", "sportsbook", "bookmaker", "oddsmaker", "odds"] {
                XCTAssertFalse(lower.range(of: "\\b\(banned)\\b", options: .regularExpression) != nil, "Banned word \(banned) in: \(str)")
            }
        }

        let populatedJSON = Data(#"""
        {
          "available": true,
          "error": null,
          "days_played": 4,
          "current_streak": 3,
          "best_streak": 4,
          "best_score": 912,
          "average_score": 814.6,
          "accuracy_by_topic": {
            "Sports": {"hits": 4, "cards": 5, "earned_points": 420, "max_points": 500, "accuracy": 0.8},
            "Culture": {"hits": 5, "cards": 8, "earned_points": 450, "max_points": 800, "accuracy": 0.625},
            "Odd stuff": {"hits": 1, "cards": 2, "earned_points": 80, "max_points": 200, "accuracy": 0.5}
          },
          "recent_plays": []
        }
        """#.utf8)
        let populated = try DailyGameMyStats15594.decode(from: populatedJSON)

        // 1. Signed-in populated state
        let signedInView = DailyGameStatsSlotCard15642(
            isSignedIn: true,
            stats: populated,
            isLoading: false,
            loadFailed: false,
            dayPossessive: "today's",
            isSigningIn: false,
            authErrorMessage: nil,
            onClearAuthError: {},
            onAppleSignIn: {},
            onGoogleSignIn: {},
            onRetryStats: {}
        )
        .padding(16)
        .background(DS.surface)

        let signedInRendered = try Self.renderAndCheck(signedInView, width: 390, height: 370, dynamicType: .large, fileName: "slice5-you-over-time-signed-in-390.png")
        let signedInText = signedInRendered.strings.joined(separator: " | ")
        XCTAssertTrue(signedInText.contains("You, over time"), signedInText)
        XCTAssertTrue(signedInText.contains("4 days played"), signedInText)
        XCTAssertTrue(signedInText.contains("Strongest on Sports at 80% (4 of 5)."), signedInText)
        XCTAssertTrue(signedInText.contains("3 days"), signedInText)
        XCTAssertTrue(signedInText.contains("912"), signedInText)
        XCTAssertTrue(signedInText.contains("815"), signedInText)

        // 2. Signed-out slot + More to play (no sign-in inside More to play)
        let signedOutStack = NavigationStack {
            VStack(alignment: .leading, spacing: 14) {
                DailyGameStatsSlotCard15642(
                    isSignedIn: false,
                    stats: nil,
                    isLoading: false,
                    loadFailed: false,
                    dayPossessive: "today's",
                    isSigningIn: false,
                    authErrorMessage: nil,
                    onClearAuthError: {},
                    onAppleSignIn: {},
                    onGoogleSignIn: {},
                    onRetryStats: {}
                )
                DailyGamePostResultPanel14966(
                    isSignedIn: false,
                    showsSignInAsk: false,
                    rodeoDestination: { Text("Rodeo") },
                    showdownDestination: { Text("Showdown") }
                )
            }
            .padding(16)
            .background(DS.surface)
        }
        let signedOutRendered = try Self.renderAndCheck(signedOutStack, width: 390, height: 390, dynamicType: .large, fileName: "slice5-you-over-time-signed-out-390.png")
        let signedOutText = signedOutRendered.strings.joined(separator: " | ")
        XCTAssertTrue(signedOutText.contains("You, over time"), signedOutText)
        XCTAssertTrue(signedOutText.contains("Add today's answers to your profile. Free."), signedOutText)
        XCTAssertTrue(signedOutText.contains("More to play"), signedOutText)
        // Exactly one Sign in ask (moved out of More to play)
        let askMatches = signedOutRendered.strings.filter { $0.contains("Add today's answers to your profile. Free.") }
        XCTAssertEqual(askMatches.count, 1)

        // 3. AX5 non-truncation on signed-in populated state
        _ = try Self.renderAndCheck(signedInView, width: 390, height: 1100, dynamicType: .accessibility5, fileName: nil)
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
           let outRaw = ProcessInfo.processInfo.environment["TEST_RUNNER_BL_SAVE_15642_SLICE5_RENDERS_DIR"]
            ?? ProcessInfo.processInfo.environment["BL_SAVE_15642_SLICE5_RENDERS_DIR"],
           !outRaw.isEmpty {
            let dir = URL(fileURLWithPath: outRaw, isDirectory: true)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try XCTUnwrap(img.pngData()).write(to: dir.appendingPathComponent(fileName))
        }
        let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: img)
        XCTAssertTrue(ellipses.isEmpty, "Unexpected truncation in \(fileName ?? "view"): \(ellipses)")
        try afterMount?(host)
        let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
        return (host, strings)
    }

    private static func waitForElement(
        identifiedBy identifier: String,
        matchingLabel token: String,
        in host: UIViewController,
        timeout: TimeInterval = 1.0
    ) -> NSObject? {
        let deadline = Date().addingTimeInterval(timeout)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            if let found = DailyGameAXTreeCall227.element(identifiedBy: identifier, in: host)
                ?? DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0 == token }) {
                return found
            }
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        } while Date() < deadline
        return DailyGameAXTreeCall227.element(identifiedBy: identifier, in: host)
            ?? DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0 == token })
    }
}
