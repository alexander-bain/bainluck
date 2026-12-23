import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
#endif

/// Decision `674: A` (#14973, #14919) — Play tab Door tests:
/// - Exact website sign-in wording ("Sign in to play the Rodeo and Showdown" / "Free. Two more ways to play.")
///   with zero mention of saving runs or other devices.
/// - Before first Daily: Daily card only.
/// - After Daily (signed out): Rodeo & Showdown appear with Sign in ask (Apple black button + Google).
/// - After Daily (signed in): Rodeo & Showdown unlocked, sign-in panel absent.
/// - `390pt` default + `.accessibility5` renders across all three states.
@MainActor
final class PlayDoor14973Tests: XCTestCase {
    #if canImport(UIKit)
    override class func setUp() {
        super.setUp()
        DailyGameAXTreeCall227.ensureAutomationEnabled()
    }
    #endif

    #if os(iOS)
    override func setUp() async throws {
        try await super.setUp()
        DailyGameAXTreeCall227.ensureAutomationEnabled()
    }
    #endif

    func testCopyMatchesDecision674A678AndCall191() {
        XCTAssertEqual(PlayDoorCopy14973.notGamblingVisible, "Gambling")
        XCTAssertEqual(PlayDoorCopy14973.notGamblingAccessibility, "Not gambling")
        XCTAssertEqual(PlayDoorCopy14973.notPredictionMarketVisible, "A prediction market")
        XCTAssertEqual(PlayDoorCopy14973.notPredictionMarketAccessibility, "Not a prediction market")
        XCTAssertEqual(PlayDoorCopy14973.freeDailyGuessingGame, "A free daily guessing game")
        XCTAssertEqual(
            PlayDoorCopy14973.subtitle,
            "Guess what the world thinks will happen. Beat Pure Luck, then beat the people you know."
        )
        XCTAssertEqual(PlayDoorCopy14973.examplesCardTitle, "The world thinks there's…")
        XCTAssertEqual(PlayDoorCopy14973.exampleChanceBridge, "chance that")
        XCTAssertEqual(PlayDoorCopy14973.quizNote, "Nothing to bet, nothing to buy.")
        XCTAssertEqual(RodeoCopy14973.quizNote, "Nothing to bet, nothing to buy. Just a fun quiz.")
        XCTAssertEqual(ShowdownCopy14973.quizNote, "Nothing to bet, nothing to buy. Just a fun quiz.")
        XCTAssertEqual(PlayDoorCopy14973.alreadyHaveAccountSignInLine, "Already have an account? Sign in.")
        XCTAssertEqual(PlayDoorCopy14973.appleSignInButton, "Continue with Apple")
        XCTAssertEqual(PlayDoorCopy14973.googleSignInButton, "Continue with Google")
    }

    func testCall247CrossedOutIntroRowsUseDrawnDangerLineAtLeastThreePointsAndScalingRule() throws {
        // Guard: line thickness scales ~1/10 of text height and is 3 pt at ordinary size.
        XCTAssertEqual(PlayDoorView14973<Text, Text, Text>.crossedOutLineThickness15230(lineHeight: 15), 3.0, accuracy: 0.01)
        XCTAssertEqual(PlayDoorView14973<Text, Text, Text>.crossedOutLineThickness15230(lineHeight: 18), 3.0, accuracy: 0.01)
        XCTAssertEqual(PlayDoorView14973<Text, Text, Text>.crossedOutLineThickness15230(lineHeight: 54), 5.4, accuracy: 0.01)

        // Source guard: PlayDoorView14973 must not revert to SwiftUI's thin `.strikethrough(` on intro rows.
        let viewPath = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck/Views/PlayDoorView14973.swift")
        let source = try String(contentsOf: viewPath, encoding: .utf8)
        XCTAssertFalse(source.contains(".strikethrough("), "Crossed-out intro rows must use a drawn danger line, not .strikethrough")
        XCTAssertTrue(source.contains("crossedOutLineThickness15230"), "Expected drawn Call 247 thickness helper")
    }

    #if os(iOS)
    func testQuietSignInLineHiddenBeforeFirstGameShownAfterFirstGameAndHiddenSignedInAt390AndAX5() throws {
        // Call 214: a person who has never finished a game on this device sees NO sign-in link on the first screen.
        let firstTimeSignedOutView = PlayDoorView14973(
            isPlayedToday: false,
            hasFinishedAnyGame: false,
            isSignedIn: false,
            dailyDestination: { Text("Daily") },
            rodeoDestination: { Text("Rodeo") },
            showdownDestination: { Text("Showdown") }
        )
        try renderAndVerify(
            view: firstTimeSignedOutView,
            fileName: "play-door-signin-first-time-390-light.png",
            dynamicType: .large,
            height: 844,
            expectedWords: ["Oddly Fun", "A free daily guessing game", "Nothing to bet, nothing to buy.", "Play today's game", "The Rodeo", "Showdown"],
            forbiddenWords: ["Just for fun", "Already have an account", "Sign in.", "Just a fun quiz"],
            exportEnvKey: "EXPORT_PLAY_DOOR_SIGNIN_DIR"
        )
        try renderAndVerify(
            view: firstTimeSignedOutView,
            fileName: "play-door-signin-first-time-390-ax5-light.png",
            dynamicType: .accessibility5,
            height: 2050,
            expectedWords: ["Oddly Fun", "A free daily guessing game", "Play today's game", "The Rodeo", "Showdown"],
            forbiddenWords: ["Just for fun", "Already have an account", "Sign in.", "Just a fun quiz"],
            exportEnvKey: "EXPORT_PLAY_DOOR_SIGNIN_DIR"
        )

        // Call 214: once they have finished a game before (`hasFinishedAnyGame: true`), quiet sign-in appears while signed out.
        let returningSignedOutView = PlayDoorView14973(
            isPlayedToday: false,
            hasFinishedAnyGame: true,
            isSignedIn: false,
            dailyDestination: { Text("Daily") },
            rodeoDestination: { Text("Rodeo") },
            showdownDestination: { Text("Showdown") }
        )
        try renderAndVerify(
            view: returningSignedOutView,
            fileName: "play-door-signin-returning-signed-out-390-light.png",
            dynamicType: .large,
            height: 844,
            expectedWords: ["Oddly Fun", "A free daily guessing game", "Nothing to bet, nothing to buy.", "Play today's game", "The Rodeo", "Showdown", "Already have an account? Sign in."],
            forbiddenWords: ["Just for fun", "Just a fun quiz"],
            exportEnvKey: "EXPORT_PLAY_DOOR_SIGNIN_DIR"
        )

        let signedInView = PlayDoorView14973(
            isPlayedToday: false,
            isSignedIn: true,
            dailyDestination: { Text("Daily") },
            rodeoDestination: { Text("Rodeo") },
            showdownDestination: { Text("Showdown") }
        )
        try renderAndVerify(
            view: signedInView,
            fileName: "play-door-signin-signed-in-390-light.png",
            dynamicType: .large,
            height: 844,
            expectedWords: [
                "Oddly Fun",
                "Play today's game",
                "A new set every day",
                "The Rodeo",
                "Showdown",
            ],
            forbiddenWords: ["Already have an account", "Sign in."],
            exportEnvKey: "EXPORT_PLAY_DOOR_SIGNIN_DIR"
        )
        try renderAndVerify(
            view: signedInView,
            fileName: "play-door-signin-signed-in-390-ax5-light.png",
            dynamicType: .accessibility5,
            height: 3250,
            expectedWords: ["Oddly Fun", "Play today's game", "The Rodeo", "Showdown"],
            forbiddenWords: ["Already have an account", "Sign in."],
            exportEnvKey: "EXPORT_PLAY_DOOR_SIGNIN_DIR"
        )
    }
    func testAllThreeDoorStatesRenderCleanlyAt390DefaultAndAccessibility5() throws {
        // 1) Before first Daily (signed out): Ruling 819 shows all three doors without scrolling at 390x664
        let beforeView = PlayDoorView14973(
            isPlayedToday: false,
            isSignedIn: false,
            dailyDestination: { Text("Daily") },
            rodeoDestination: { Text("Rodeo") },
            showdownDestination: { Text("Showdown") }
        )
        try renderAndVerify(
            view: beforeView,
            fileName: "door-before-daily-default-390.png",
            dynamicType: .large,
            height: 664,
            expectedWords: ["Oddly Fun", "A free daily guessing game", "Beat Pure Luck", "Nothing to bet, nothing to buy.", "Play today's game", "The Rodeo", "Showdown", "A new set every day"],
            forbiddenWords: ["Just for fun", "Sign in to play", "Just a fun quiz"]
        )
        try renderAndVerify(
            view: beforeView,
            fileName: "door-before-daily-ax5-390.png",
            dynamicType: .accessibility5,
            height: 2250,
            expectedWords: ["Oddly Fun", "A free daily guessing game", "Play today's game", "The Rodeo", "Showdown", "new set every day"],
            forbiddenWords: ["Just for fun", "Sign in to play", "Just a fun quiz"]
        )

        // Verify at 390x664 (without examples) that Daily CTA + Rodeo + Showdown emoji doors sit cleanly without scrolling.
        do {
            DailyGameAXTreeCall227.ensureAutomationEnabled()
            let bounds = CGRect(x: 0, y: 0, width: 390, height: 664)
            let wrapped = NavigationStack {
                beforeView
            }
            .frame(width: 390, height: 664, alignment: .top)
            .background(DS.surface)
            .environment(\.colorScheme, .light)
            .environment(\.horizontalSizeClass, .compact)
            let host = hostForMeasurement(wrapped, at: .large)
            host.safeAreaRegions = []
            host.overrideUserInterfaceStyle = .light
            host.traitOverrides.horizontalSizeClass = .compact
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
            window.frame = bounds
            window.rootViewController = host
            window.isHidden = false
            window.makeKeyAndVisible()
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }
            host.view.frame = bounds
            for _ in 0..<8 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(0.03))
            }
            let dailyBtn = try XCTUnwrap(Self.findAccessibilityElement(identifier: "playDoor14973.playToday", in: host))
            let rodeoBtn = try XCTUnwrap(Self.findAccessibilityElement(identifier: "playDoor14973.rodeo", in: host))
            let showdownBtn = try XCTUnwrap(Self.findAccessibilityElement(identifier: "playDoor14973.showdown", in: host))
            XCTAssertLessThanOrEqual(dailyBtn.accessibilityFrame.maxY, 664, "Play today's game must fit in 390x664 without scrolling: \(dailyBtn.accessibilityFrame)")
            XCTAssertLessThanOrEqual(rodeoBtn.accessibilityFrame.maxY, 664, "Rodeo door must fit in 390x664: \(rodeoBtn.accessibilityFrame)")
            XCTAssertLessThanOrEqual(showdownBtn.accessibilityFrame.maxY, 664, "Showdown door must fit in 390x664: \(showdownBtn.accessibilityFrame)")
            XCTAssertEqual(rodeoBtn.accessibilityFrame.minY, showdownBtn.accessibilityFrame.minY, accuracy: 2.0, "Rodeo and Showdown sit side-by-side at phone default size")
        }

        let beforeWithThreeExamples = PlayDoorView14973(
            isPlayedToday: false,
            isSignedIn: false,
            preloadedExamples: [
                GuessFirstScreenExample14966(percent: 18, clause: "the Harbor City Comets win the North Cup", emoji: "🏒"),
                GuessFirstScreenExample14966(percent: 27, clause: "a mild winter hits the valley"),
                GuessFirstScreenExample14966(percent: 44, clause: "Cedar Valley wins Best Picture", emoji: "🎬")
            ],
            dailyDestination: { Text("Daily") },
            rodeoDestination: { Text("Rodeo") },
            showdownDestination: { Text("Showdown") }
        )
        try renderAndVerify(
            view: beforeWithThreeExamples,
            fileName: "door-before-daily-no-emoji-390.png",
            dynamicType: .large,
            height: 920,
            expectedWords: ["The world thinks there's", "18%", "27%", "44%", "Harbor City Comets", "Play today's game", "The Rodeo", "Showdown"],
            forbiddenWords: ["Just for fun"]
        )

        // 2) After Daily (signed out — #15369 / 748: A: Rodeo & Showdown open directly, no sign-in ask)
        let afterSignedOutView = PlayDoorView14973(
            isPlayedToday: true,
            isSignedIn: false,
            dailyDestination: { Text("Daily") },
            rodeoDestination: { Text("Rodeo") },
            showdownDestination: { Text("Showdown") }
        )
        try renderAndVerify(
            view: afterSignedOutView,
            fileName: "door-after-daily-signedout-default-390.png",
            dynamicType: .large,
            height: 844,
            expectedWords: [
                "See today's game",
                "The Rodeo",
                "Showdown",
            ],
            forbiddenWords: [
                "Sign in to play the Rodeo and Showdown",
                "Free. Two more ways to play.",
                "Sign in",
                "across devices",
            ],
            exportEnvKey: "EXPORT_15369_DIR"
        )
        try renderAndVerify(
            view: afterSignedOutView,
            fileName: "door-after-daily-signedout-ax5-390.png",
            dynamicType: .accessibility5,
            height: 2300,
            expectedWords: [
                "See today's game",
                "The Rodeo",
                "Showdown",
            ],
            forbiddenWords: [
                "Sign in to play the Rodeo and Showdown",
                "Free. Two more ways to play.",
                "Sign in",
                "across devices",
            ]
        )

        // 3) After Daily (signed in — Rodeo & Showdown unlocked, no sign-in ask)
        let afterSignedInView = PlayDoorView14973(
            isPlayedToday: true,
            isSignedIn: true,
            dailyDestination: { Text("Daily") },
            rodeoDestination: { Text("Rodeo") },
            showdownDestination: { Text("Showdown") }
        )
        try renderAndVerify(
            view: afterSignedInView,
            fileName: "door-after-daily-signedin-default-390.png",
            dynamicType: .large,
            height: 844,
            expectedWords: [
                "See today's game",
                "The Rodeo",
                "Showdown",
            ],
            forbiddenWords: ["Sign in to play the Rodeo and Showdown"]
        )
        try renderAndVerify(
            view: afterSignedInView,
            fileName: "door-after-daily-signedin-ax5-390.png",
            dynamicType: .accessibility5,
            height: 2300,
            expectedWords: [
                "See today's game",
                "The Rodeo",
                "Showdown",
            ],
            forbiddenWords: ["Sign in to play the Rodeo and Showdown"]
        )
    }

    func testRuling819ShowsRodeoAndShowdownBeforePlayingEvenWhenSignedOut() throws {
        let beforeSignedIn = PlayDoorView14973(
            isPlayedToday: false,
            isSignedIn: true,
            dailyDestination: { Text("Daily") },
            rodeoDestination: { Text("Rodeo") },
            showdownDestination: { Text("Showdown") }
        )
        try renderAndVerify(
            view: beforeSignedIn,
            fileName: "door-call210-signedin-before-daily-390.png",
            dynamicType: .large,
            height: 920,
            expectedWords: [
                "Play today's game",
                "The Rodeo",
                "Showdown",
            ],
            forbiddenWords: ["Sign in to play", "Already have an account"]
        )

        let beforeSignedOut = PlayDoorView14973(
            isPlayedToday: false,
            hasFinishedAnyGame: false,
            isSignedIn: false,
            dailyDestination: { Text("Daily") },
            rodeoDestination: { Text("Rodeo") },
            showdownDestination: { Text("Showdown") }
        )
        try renderAndVerify(
            view: beforeSignedOut,
            fileName: "door-call210-signedout-before-daily-390.png",
            dynamicType: .large,
            height: 664,
            expectedWords: [
                "Play today's game",
                "The Rodeo",
                "Showdown",
                "Nothing to bet, nothing to buy.",
            ],
            forbiddenWords: ["Already have an account", "Sign in."]
        )
    }

    func testPlayDoorKnowsFinishedGameOnDeviceBeforeDrawingWithoutNetwork() throws {
        let suiteName = "PlayDoorFinishedBeforeDraw.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let fixedDate = Date(timeIntervalSince1970: 1796659200)
        let fixedDayPT = DailyGameBadge625A.pacificDayString(for: fixedDate)
        let emptyTrackerDefaultsName = "PlayDoorEmptyHistory.\(UUID().uuidString)"
        let emptyTrackerDefaults = UserDefaults(suiteName: emptyTrackerDefaultsName)!
        emptyTrackerDefaults.removePersistentDomain(forName: emptyTrackerDefaultsName)
        defer { emptyTrackerDefaults.removePersistentDomain(forName: emptyTrackerDefaultsName) }
        let emptyTracker = DailyGameReturnPing12619(defaults: emptyTrackerDefaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
        let freshDeviceVM = DailyGameViewModel12619(
            loader: { throw URLError(.notConnectedToInternet) },
            tracker: emptyTracker,
            runClockLoop: false,
            todayDayPT: fixedDayPT
        )
        XCTAssertFalse(freshDeviceVM.hasFinishedAnyGameOnDevice(date: fixedDate))

        let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: fixedDayPT,
                answers: Array(repeating: 0, count: 15),
                timedOutIndices: []
            )
        )

        // Fresh ViewModel with no network call yet must know today's game is finished before frame 1.
        let vm = DailyGameViewModel12619(
            loader: { throw URLError(.notConnectedToInternet) },
            tracker: tracker,
            runClockLoop: false,
            todayDayPT: fixedDayPT
        )
        XCTAssertTrue(vm.hasCompletedTodayOnDevice(date: fixedDate))
        XCTAssertTrue(vm.hasFinishedAnyGameOnDevice(date: fixedDate))

        // Even if a later tracker write happened after init, refreshPlayedTodayFromTracker catches it synchronously.
        let delayedTracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
        let staleVM = DailyGameViewModel12619(
            loader: { throw URLError(.notConnectedToInternet) },
            tracker: delayedTracker,
            runClockLoop: false,
            todayDayPT: "1999-01-01"
        )
        XCTAssertFalse(staleVM.isPlayedToday)
        XCTAssertTrue(staleVM.hasCompletedTodayOnDevice(date: fixedDate))
        staleVM.refreshPlayedTodayFromTracker(date: fixedDate)
        XCTAssertTrue(staleVM.isPlayedToday)

        let doorView = PlayDoorView14973(
            isPlayedToday: vm.hasCompletedTodayOnDevice(date: fixedDate),
            isSignedIn: false,
            dailyDestination: { Text("Daily") },
            rodeoDestination: { Text("Rodeo") },
            showdownDestination: { Text("Showdown") }
        )
        try renderAndVerify(
            view: doorView,
            fileName: "door-finished-before-draw-390.png",
            dynamicType: .large,
            height: 980,
            expectedWords: [
                "See today's game",
                "The Rodeo",
                "Showdown",
            ],
            forbiddenWords: ["Play today's game"]
        )
    }

    private func renderOutDir(envKey: String = "BL_SAVE_PLAY_DOOR_RENDERS_DIR") -> URL? {
        let env = ProcessInfo.processInfo.environment
        guard let raw = env["TEST_RUNNER_\(envKey)"] ?? env[envKey], !raw.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: raw)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func renderAndVerify<V: View>(
        view: V,
        fileName: String,
        dynamicType: DynamicTypeSize,
        height: CGFloat,
        expectedWords: [String],
        forbiddenWords: [String],
        exportEnvKey: String = "BL_SAVE_PLAY_DOOR_RENDERS_DIR"
    ) throws {
        let width: CGFloat = 390
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let wrapped = NavigationStack {
            view
        }
        .frame(width: width, height: height, alignment: .top)
        .background(DS.surface)
        .environment(\.colorScheme, .light)
        .environment(\.horizontalSizeClass, .compact)

        let host = hostForMeasurement(wrapped, at: dynamicType)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact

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

        host.view.frame = bounds
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = height > 2400 ? 1.0 : 2.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { ctx in
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }

        if let outDir = renderOutDir(envKey: exportEnvKey), let png = image.pngData() {
            try png.write(to: outDir.appendingPathComponent(fileName))
        }

        guard image.cgImage != nil else {
            XCTFail("Missing CGImage for \(fileName)")
            return
        }
        let joined = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).joined(separator: " ")

        for phrase in expectedWords {
            XCTAssertTrue(
                joined.localizedCaseInsensitiveContains(phrase),
                "Missing '\(phrase)' in \(fileName) OCR: \(joined)"
            )
        }
        for bad in forbiddenWords {
            XCTAssertFalse(
                joined.localizedCaseInsensitiveContains(bad),
                "Unexpected '\(bad)' in \(fileName) OCR: \(joined)"
            )
        }
    }

    func testCall247WrappedRowStrikeFitsLineWidthAndLandsOnGlyphsAtAX5() throws {
        // 1. Per-line geometry guard on "A prediction market" wrapped at AX5:
        //    must produce >= 2 lines, the last line ("market") must be strictly narrower than the first,
        //    and every midY must lie inside the lowercase glyph band (x-height midpoint, never at y == 0 overline).
        let wrappedSegments = CrossedOutLineMetrics15230.segments(
            for: PlayDoorCopy14973.notPredictionMarketVisible,
            availableWidth: 260,
            dynamicTypeSize: .accessibility5
        )
        XCTAssertGreaterThanOrEqual(wrappedSegments.count, 2, "Expected AX5 'A prediction market' to wrap across >= 2 lines: \(wrappedSegments)")
        let firstSeg = try XCTUnwrap(wrappedSegments.first)
        let lastSeg = try XCTUnwrap(wrappedSegments.last)
        XCTAssertLessThan(lastSeg.width, firstSeg.width * 0.78, "Last wrapped line ('market') should not draw full first-line width: first=\(firstSeg.width) last=\(lastSeg.width)")
        XCTAssertGreaterThan(firstSeg.midY, 15, "First line midY should be inside glyphs, not overline: \(firstSeg.midY)")

        // 2. Rendered AX5 pixel guard + 390pt default/AX5 PNG exports for #15257.
        let view = PlayDoorView14973(
            isPlayedToday: false,
            hasFinishedAnyGame: false,
            isSignedIn: false,
            dailyDestination: { Text("Daily") },
            rodeoDestination: { Text("Rodeo") },
            showdownDestination: { Text("Showdown") }
        )

        func snapshotImage(dynamicType: DynamicTypeSize, height: CGFloat, fileName: String) throws -> UIImage {
            DailyGameAXTreeCall227.ensureAutomationEnabled()
            let width: CGFloat = 390
            let bounds = CGRect(x: 0, y: 0, width: width, height: height)
            let wrapped = NavigationStack { view }
                .frame(width: width, height: height, alignment: .top)
                .background(DS.surface)
                .environment(\.colorScheme, .light)
                .environment(\.horizontalSizeClass, .compact)
            let host = hostForMeasurement(wrapped, at: dynamicType)
            host.safeAreaRegions = []
            host.overrideUserInterfaceStyle = .light
            host.traitOverrides.horizontalSizeClass = .compact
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
            host.view.frame = bounds
            for _ in 0..<8 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(0.03))
            }
            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2.0
            fmt.opaque = true
            let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { ctx in
                if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                    host.view.layer.render(in: ctx.cgContext)
                }
            }
            if let outDir = renderOutDir(envKey: "EXPORT_15230_DIR"), let png = image.pngData() {
                try png.write(to: outDir.appendingPathComponent(fileName))
            }
            return image
        }

        _ = try snapshotImage(dynamicType: .large, height: 844, fileName: "15230-after-390.png")
        let ax5Image = try snapshotImage(dynamicType: .accessibility5, height: 1550, fileName: "15230-after-ax5-390.png")
        let cg = try XCTUnwrap(ax5Image.cgImage)
        let w = cg.width
        let h = cg.height
        let bytesPerRow = w * 4
        var buf = [UInt8](repeating: 0, count: h * bytesPerRow)
        let cs = CGColorSpaceCreateDeviceRGB()
        let ctx = try XCTUnwrap(CGContext(
            data: &buf,
            width: w,
            height: h,
            bitsPerComponent: 8,
            bytesPerRow: bytesPerRow,
            space: cs,
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ))
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))

        // Scan rendered danger-red horizontal strike bands on the right side of the icon column (x > 95pt, i.e. > 190px).
        // Ignore the left red xmark circles (x < 95pt) and focus purely on the strike rules over text (190..<760 px).
        // Group consecutive y rows containing >= 40 danger-red pixels in x >= 220..760 into strike bands and measure max x per band.
        func isDangerRed(_ idx: Int) -> Bool {
            let r = Int(buf[idx])
            let g = Int(buf[idx + 1])
            let b = Int(buf[idx + 2])
            return r > 200 && g < 110 && b < 110
        }

        var bands: [(minY: Int, maxY: Int, minX: Int, maxX: Int)] = []
        var activeBand: (minY: Int, maxY: Int, minX: Int, maxX: Int)?
        let scanTopPx = 120
        let scanBottomPx = min(h, 1300)
        for y in scanTopPx..<scanBottomPx {
            var count = 0
            var rowMinX = w
            var rowMaxX = 0
            for x in 200..<min(w, 760) {
                if isDangerRed(y * bytesPerRow + x * 4) {
                    count += 1
                    rowMinX = min(rowMinX, x)
                    rowMaxX = max(rowMaxX, x)
                }
            }
            if count >= 40 {
                if var b = activeBand {
                    b.maxY = y
                    b.minX = min(b.minX, rowMinX)
                    b.maxX = max(b.maxX, rowMaxX)
                    activeBand = b
                } else {
                    activeBand = (y, y, rowMinX, rowMaxX)
                }
            } else if let b = activeBand {
                bands.append(b)
                activeBand = nil
            }
        }
        if let b = activeBand { bands.append(b) }

        // Row 1 ("Gambling") is 1 line; Row 2 ("A prediction market") wraps across >= 2 lines -> at least 3 strike bands total.
        XCTAssertGreaterThanOrEqual(bands.count, 3, "Expected >= 3 red strike bands across Gambling + wrapped A prediction market at AX5: \(bands)")
        let lastBand = try XCTUnwrap(bands.last)
        let firstPredictionBand = bands[1]
        // "market" stops well before the end of "A prediction" and has zero red pixels in the trailing region.
        XCTAssertLessThan(
            lastBand.maxX,
            firstPredictionBand.maxX - 40,
            "Last wrapped strike band ('market') ran too wide: first=\(firstPredictionBand) last=\(lastBand)"
        )
        // Confirm strike line is at least 3pt (6px @2x) tall on AX5.
        XCTAssertGreaterThanOrEqual(lastBand.maxY - lastBand.minY + 1, 6, "Strike band too thin at AX5: \(lastBand)")
    }

    func testPlayTodayButtonPinnedAboveTabBarOnSmallPhonesFirstFrameAndDoesNotMove() throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()

        let examples3: [GuessFirstScreenExample14966] = [
            GuessFirstScreenExample14966(percent: 18, clause: "the Harbor City Comets win the North Cup", emoji: "🏒"),
            GuessFirstScreenExample14966(percent: 27, clause: "a mild winter hits the valley", emoji: "❄️"),
            GuessFirstScreenExample14966(percent: 44, clause: "Cedar Valley wins Best Picture", emoji: "🎬")
        ]

        let configs: [(String, CGFloat, CGFloat, CGFloat, DynamicTypeSize)] = [
            ("se-375x667-large", 667, 20, 49, .large),
            ("se-375x667-ax5", 667, 20, 49, .accessibility5),
            ("13mini-375x812-large", 812, 50, 83, .large),
            ("13mini-375x812-ax5", 812, 50, 83, .accessibility5),
        ]

        for (label, height, topInset, botInset, dtSize) in configs {
            let width: CGFloat = 375
            let tabTop = height - botInset
            let bounds = CGRect(x: 0, y: 0, width: width, height: height)
            let view = PlayDoorView14973(
                isPlayedToday: false,
                hasFinishedAnyGame: false,
                isSignedIn: false,
                preloadedExamples: examples3,
                dailyDestination: { Text("Daily") },
                rodeoDestination: { Text("Rodeo") },
                showdownDestination: { Text("Showdown") }
            )
            let wrapped = NavigationStack {
                view
            }
            .frame(width: width, height: height, alignment: .top)
            .background(DS.surface)
            .environment(\.colorScheme, .light)
            .environment(\.horizontalSizeClass, .compact)

            let host = hostForMeasurement(wrapped, at: dtSize)
            host.safeAreaRegions = []
            host.additionalSafeAreaInsets = UIEdgeInsets(top: topInset, left: 0, bottom: botInset, right: 0)
            host.overrideUserInterfaceStyle = .light
            host.traitOverrides.horizontalSizeClass = .compact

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

            host.view.frame = bounds
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))

            let firstFrames = Self.findAccessibilityFrames(identifier: "playDoor14973.playToday", in: host, window: window)
            XCTAssertEqual(firstFrames.count, 1, "\(label): expected exactly 1 playToday button on first frame")
            let firstFrame = try XCTUnwrap(firstFrames.first, "\(label): missing playToday on first frame")
            XCTAssertGreaterThanOrEqual(firstFrame.minY, 0, "\(label): firstFrame clipped at top: \(firstFrame)")
            XCTAssertLessThanOrEqual(firstFrame.maxY, tabTop + 0.5, "\(label): firstFrame below tab bar (\(tabTop)): \(firstFrame)")
            XCTAssertGreaterThanOrEqual(firstFrame.height, 53.5, "\(label): button height too short: \(firstFrame)")

            for _ in 0..<8 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(0.03))
            }

            let settledFrames = Self.findAccessibilityFrames(identifier: "playDoor14973.playToday", in: host, window: window)
            XCTAssertEqual(settledFrames.count, 1, "\(label): expected exactly 1 playToday button after settle")
            let settledFrame = try XCTUnwrap(settledFrames.first, "\(label): missing playToday after settle")
            XCTAssertLessThanOrEqual(settledFrame.maxY, tabTop + 0.5, "\(label): settledFrame below tab bar (\(tabTop)): \(settledFrame)")
            XCTAssertLessThanOrEqual(
                abs(settledFrame.minY - firstFrame.minY),
                1.0,
                "\(label): playToday moved after first frame (\(firstFrame.minY) -> \(settledFrame.minY))"
            )

            if label == "se-375x667-large",
               let outDir = ProcessInfo.processInfo.environment["BUILDER_C_EXPORT_229_DIR"],
               !outDir.isEmpty {
                let dirURL = URL(fileURLWithPath: outDir, isDirectory: true)
                try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
                let fmt = UIGraphicsImageRendererFormat()
                fmt.scale = 2.0
                fmt.opaque = true
                let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { ctx in
                    if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                        host.view.layer.render(in: ctx.cgContext)
                    }
                    // Draw a visual marker line showing where the 49pt iPhone SE tab bar begins (`y = 618`).
                    UIColor.systemGray4.setFill()
                    ctx.fill(CGRect(x: 0, y: tabTop, width: width, height: botInset))
                }
                try XCTUnwrap(image.pngData()).write(
                    to: dirURL.appendingPathComponent("play-door-229-se-375x667-3ex.png")
                )
            }
        }

        // Verify natural unpinned placement when button already fits (`375x667` with 0 examples at default size).
        do {
            let width: CGFloat = 375
            let height: CGFloat = 667
            let botInset: CGFloat = 49
            let bounds = CGRect(x: 0, y: 0, width: width, height: height)
            let view = PlayDoorView14973(
                isPlayedToday: false,
                hasFinishedAnyGame: false,
                isSignedIn: false,
                preloadedExamples: [],
                dailyDestination: { Text("Daily") },
                rodeoDestination: { Text("Rodeo") },
                showdownDestination: { Text("Showdown") }
            )
            let wrapped = NavigationStack { view }
                .frame(width: width, height: height, alignment: .top)
                .background(DS.surface)
                .environment(\.colorScheme, .light)
                .environment(\.horizontalSizeClass, .compact)

            let host = hostForMeasurement(wrapped, at: .large)
            host.safeAreaRegions = []
            host.additionalSafeAreaInsets = UIEdgeInsets(top: 20, left: 0, bottom: botInset, right: 0)
            host.overrideUserInterfaceStyle = .light
            host.traitOverrides.horizontalSizeClass = .compact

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

            host.view.frame = bounds
            for _ in 0..<8 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(0.03))
            }
            if let outDir = ProcessInfo.processInfo.environment["BUILDER_C_EXPORT_229_DIR"],
               !outDir.isEmpty {
                let dirURL = URL(fileURLWithPath: outDir, isDirectory: true)
                try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
                let fmt = UIGraphicsImageRendererFormat()
                fmt.scale = 2.0
                fmt.opaque = true
                let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { ctx in
                    if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                        host.view.layer.render(in: ctx.cgContext)
                    }
                    UIColor.systemGray4.setFill()
                    ctx.fill(CGRect(x: 0, y: height - botInset, width: width, height: botInset))
                }
                try XCTUnwrap(image.pngData()).write(
                    to: dirURL.appendingPathComponent("play-door-229-se-375x667-0ex.png")
                )
            }
            let frames = Self.findAccessibilityFrames(identifier: "playDoor14973.playToday", in: host, window: window)
            XCTAssertEqual(frames.count, 1)
            let frame = try XCTUnwrap(frames.first)
            // With 0 examples it fits well above the pinned bar slot (`y ~ 466..520` vs pinned bottom `554..608`).
            XCTAssertLessThan(frame.maxY, height - botInset - 30)
        }
    }

    private static func findAccessibilityFrames(
        identifier: String,
        in root: NSObject,
        window: UIWindow
    ) -> [CGRect] {
        var queue: [NSObject] = [root]
        var visited: Set<ObjectIdentifier> = [ObjectIdentifier(root)]
        var matches: [CGRect] = []
        while !queue.isEmpty {
            let cur = queue.removeFirst()
            let accId: String? = (cur as? UIAccessibilityIdentification)?.accessibilityIdentifier
                ?? (cur.responds(to: NSSelectorFromString("accessibilityIdentifier"))
                    ? cur.value(forKey: "accessibilityIdentifier") as? String
                    : nil)
            if accId == identifier {
                let rect: CGRect
                if let view = cur as? UIView {
                    rect = view.convert(view.bounds, to: window)
                } else {
                    rect = cur.accessibilityFrame
                }
                matches.append(rect)
                continue
            }
            if let elements = cur.accessibilityElements as? [NSObject] {
                for el in elements where visited.insert(ObjectIdentifier(el)).inserted { queue.append(el) }
            }
            let count = cur.accessibilityElementCount()
            if count != NSNotFound, count > 0 {
                for idx in 0..<count {
                    if let el = cur.accessibilityElement(at: idx) as? NSObject, visited.insert(ObjectIdentifier(el)).inserted {
                        queue.append(el)
                    }
                }
            }
            if let v = cur as? UIView {
                for s in v.subviews where visited.insert(ObjectIdentifier(s)).inserted { queue.append(s) }
            }
            if let vc = cur as? UIViewController {
                if visited.insert(ObjectIdentifier(vc.view)).inserted { queue.append(vc.view) }
                for c in vc.children where visited.insert(ObjectIdentifier(c)).inserted { queue.append(c) }
            }
        }
        return matches
    }

    private static func accessibilityIdentifier(of object: NSObject) -> String? {
        if let direct = (object as? UIAccessibilityIdentification)?.accessibilityIdentifier, !direct.isEmpty {
            return direct
        }
        if object.responds(to: NSSelectorFromString("accessibilityIdentifier")),
           let kvc = object.value(forKey: "accessibilityIdentifier") as? String,
           !kvc.isEmpty {
            return kvc
        }
        return nil
    }

    private static func findAccessibilityElementNow(identifier: String, in root: NSObject) -> NSObject? {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        var queue: [NSObject] = [root]
        var visited: Set<ObjectIdentifier> = [ObjectIdentifier(root)]
        while !queue.isEmpty {
            let cur = queue.removeFirst()
            if accessibilityIdentifier(of: cur) == identifier {
                return cur
            }
            for child in DailyGameAXTreeCall227.children(of: cur) {
                if visited.insert(ObjectIdentifier(child)).inserted {
                    queue.append(child)
                }
            }
        }
        return nil
    }

    private static func allScrollViews(in view: UIView) -> [UIScrollView] {
        var result: [UIScrollView] = []
        if let sv = view as? UIScrollView, sv.contentSize.height > 100 {
            result.append(sv)
        }
        for sub in view.subviews {
            result.append(contentsOf: allScrollViews(in: sub))
        }
        return result
    }

    private static func findAccessibilityElement(identifier: String, in host: UIViewController) -> NSObject? {
        if let hit = findAccessibilityElementNow(identifier: identifier, in: host) {
            return hit
        }
        for sv in allScrollViews(in: host.view).reversed() where sv.contentSize.height > sv.bounds.height + 10 {
            let topInset = sv.adjustedContentInset.top
            let startY = -topInset
            let maxOffset = max(startY, sv.contentSize.height + sv.adjustedContentInset.bottom - sv.bounds.height)
            let step = max(180, sv.bounds.height - 140)
            var y = startY
            while true {
                let clampedY = min(y, maxOffset)
                sv.setContentOffset(CGPoint(x: 0, y: clampedY), animated: false)
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(0.03))
                if let hit = findAccessibilityElementNow(identifier: identifier, in: host) {
                    return hit
                }
                if clampedY >= maxOffset - 0.5 { break }
                y += step
            }
        }
        return nil
    }

    func testSignedOutPlayDoorOpensRodeoAndShowdownFirstCardAndPostResultSignInStays() throws {
        let suite = "SignedOutRodeoShowdown.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        defer { defaults.removePersistentDomain(forName: suite) }

        let bank: [RodeoCard14919] = (1...12).map { i in
            RodeoCard14919(
                id: "srv-\(900 + i)",
                topic: .sports,
                prompt: "Synthetic card \(i) for signed-out play test",
                sub: "Made-up card context.",
                answer: (30 + i * 4) % 90
            )
        }
        let cardsResponse = RodeoCardsResponse14919(
            cards: bank,
            readAt: "2026-12-09T14:00:00Z",
            count: bank.count,
            byTopic: ["sports": bank.count],
            minPercent: 10,
            maxPercent: 90,
            readyForSwitch: true
        )
        let rodeoStore = RodeoProgressStore14973(defaults: defaults)
        let seenStore = ShowdownSeenStore14973(defaults: defaults)
        let rodeoVM = RodeoViewModel14973(
            cardsFetcher: { cardsResponse },
            progressStore: rodeoStore,
            seenStore: seenStore,
            randomSource: { 0.0 },
            initialBank: bank
        )
        let showdownVM = ShowdownViewModel14973(
            cardsFetcher: { cardsResponse },
            randomSource: { 0.0 },
            winChanceRounds: 50,
            seenStore: seenStore,
            initialBank: bank
        )

        func pump(_ host: UIViewController, rounds: Int = 12) {
            for _ in 0..<rounds {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(0.03))
            }
        }

        // 1. Tapping Rodeo on the signed-out Play door navigates directly to Rodeo's first card.
        do {
            let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
            let view = NavigationStack {
                PlayDoorView14973(
                    isPlayedToday: true,
                    isSignedIn: false,
                    dailyDestination: { Text("Daily") },
                    rodeoDestination: { RodeoView14973(vm: rodeoVM) },
                    showdownDestination: { ShowdownView14973(viewModel: showdownVM) }
                )
            }
            .frame(width: 390, height: 844, alignment: .top)
            .background(DS.surface)
            .environment(\.colorScheme, .light)

            let host = hostForMeasurement(view, at: .large)
            host.safeAreaRegions = []
            host.overrideUserInterfaceStyle = .light
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
            window.frame = bounds
            window.rootViewController = host
            window.isHidden = false
            window.makeKeyAndVisible()
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }
            host.view.frame = bounds
            pump(host)

            XCTAssertNil(Self.findAccessibilityElement(identifier: "playDoor14973.signInCard", in: host))
            let rodeoLink = try XCTUnwrap(Self.findAccessibilityElement(identifier: "playDoor14973.rodeo", in: host))
            XCTAssertTrue(rodeoLink.accessibilityActivate(), "Signed-out Rodeo link should activate")
            pump(host, rounds: 18)

            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).joined(separator: " ")
            XCTAssertTrue(strings.contains("Synthetic card"), "Expected first Rodeo card prompt, got: \(strings)")
            XCTAssertNotNil(
                DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0 == RodeoCopy14973.lockButton }),
                "Expected Rodeo lock button '\(RodeoCopy14973.lockButton)' on first card"
            )
            XCTAssertFalse(strings.localizedCaseInsensitiveContains("Sign in to play"))
        }

        // 2. Tapping Showdown on the signed-out Play door reaches Showdown, and Start opens card 1.
        do {
            let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
            let view = NavigationStack {
                PlayDoorView14973(
                    isPlayedToday: true,
                    isSignedIn: false,
                    dailyDestination: { Text("Daily") },
                    rodeoDestination: { RodeoView14973(vm: rodeoVM) },
                    showdownDestination: { ShowdownView14973(viewModel: showdownVM) }
                )
            }
            .frame(width: 390, height: 844, alignment: .top)
            .background(DS.surface)
            .environment(\.colorScheme, .light)

            let host = hostForMeasurement(view, at: .large)
            host.safeAreaRegions = []
            host.overrideUserInterfaceStyle = .light
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
            window.frame = bounds
            window.rootViewController = host
            window.isHidden = false
            window.makeKeyAndVisible()
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }
            host.view.frame = bounds
            pump(host)

            let showdownLink = try XCTUnwrap(Self.findAccessibilityElement(identifier: "playDoor14973.showdown", in: host))
            XCTAssertTrue(showdownLink.accessibilityActivate(), "Signed-out Showdown link should activate")
            pump(host, rounds: 18)

            let startBtn = try XCTUnwrap(
                DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0 == ShowdownCopy14973.dealTenCardsButton })
            )
            XCTAssertTrue(startBtn.accessibilityActivate())
            pump(host, rounds: 18)

            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).joined(separator: " ")
            XCTAssertTrue(strings.contains("Synthetic card"), "Expected first Showdown card prompt, got: \(strings)")
            XCTAssertFalse(strings.localizedCaseInsensitiveContains("Sign in to play"))
        }

        // 3. The post-result sign-in card earned after a Daily game stays intact when signed out,
        //    and reflects 748: A ("Add today's answers to your profile. Free.", never "Sign in to play. Free.").
        let postResult = DailyGamePostResultPanel14966(isSignedIn: false)
        try renderAndVerify(
            view: postResult,
            fileName: "post-result-sign-in-stays-390.png",
            dynamicType: .large,
            height: 480,
            expectedWords: [
                DailyGameCopy12619.postResultAddAnswersProfileLine,
                DailyGameCopy12619.accountSignInCTA,
            ],
            forbiddenWords: ["Sign in to play"]
        )
    }

    func testSignedInDailyRunStillSavesAndSignedOutRodeoKeepsLocalRunAndHandicap() async throws {
        let suite = "SignedInSaveAndLocalRodeo.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        defer { defaults.removePersistentDomain(forName: suite) }

        // Signed-in Daily save path keeps saving finished runs.
        final class UploadRecorder: @unchecked Sendable {
            var count = 0
        }
        let recorder = UploadRecorder()
        let syncStore = DailyGameAccountSyncStore15290(defaults: defaults)
        let controller = DailyGameAccountSyncController15290(
            store: syncStore,
            saveHandler: { payload in
                recorder.count += 1
                let game = DailyGameSyncedGame15290(
                    id: 700,
                    gameKind: "daily",
                    dayPt: payload.dayPt,
                    clientGameId: payload.clientGameId,
                    editionCode: payload.editionCode,
                    boardEntryId: nil,
                    score: payload.score,
                    correctCount: payload.correctCount,
                    cardsCount: payload.cardsCount,
                    avgMiss: payload.avgMiss,
                    stepTimes: payload.stepTimes,
                    completedAt: "2026-12-09T16:00:00Z"
                )
                return DailyGameSyncSaveResponse15290(status: "saved", game: game)
            }
        )

        let pack = DailyGamePack12619(
            id: "2026-12-09",
            code: "ED-TEST",
            asOf: "Wed Dec 9, 6:00 AM PT",
            perRound: 5,
            steps: [],
            coinTaps: Array(repeating: 0, count: 10),
            topics: ["Sports"],
            cards: (0..<15).map { i in
                DailyGameCard12619(
                    id: "srv-\(100 + i)",
                    kind: i < 10 ? .side : .chance,
                    flavor: i < 10 ? "side" : "straight",
                    topic: "Sports",
                    emoji: "🏟️",
                    prompt: "Synthetic save test card \(i)",
                    short: "Card \(i)",
                    context: "Context \(i)",
                    answer: 60
                )
            }
        )
        let payload = DailyGameAccountSyncBuilder15290.buildDailyPayload(
            pack: pack,
            dayPT: "2026-12-09",
            answers: Array(repeating: 60, count: 15),
            stepTimes: [5, 5, 5],
            source: "device"
        )
        controller.saveFinishedDaily(payload: payload, isSignedIn: true, userId: "42")
        for _ in 0..<30 where controller.state == .saving {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        XCTAssertEqual(controller.state, .saved)
        XCTAssertEqual(recorder.count, 1)

        // Signed-out Rodeo persists best run & handicap in UserDefaults across VM reloads.
        let bank = [
            RodeoCard14919(id: "srv-1", topic: .sports, prompt: "Rodeo card 1", sub: "Ctx 1", answer: 60),
            RodeoCard14919(id: "srv-2", topic: .sports, prompt: "Rodeo card 2", sub: "Ctx 2", answer: 40),
        ]
        let rodeoStore = RodeoProgressStore14973(defaults: defaults)
        let rodeoVM = RodeoViewModel14973(
            progressStore: rodeoStore,
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            randomSource: { 0.0 },
            initialBank: bank
        )
        let target = try XCTUnwrap(rodeoVM.currentCard).answer
        rodeoVM.setGuess(target)
        rodeoVM.lockGuess()
        XCTAssertEqual(rodeoVM.best, 1)
        XCTAssertEqual(try XCTUnwrap(rodeoVM.handicapScore), 0.0, accuracy: 0.01)

        let reloadedRodeo = RodeoViewModel14973(
            progressStore: rodeoStore,
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            randomSource: { 0.0 },
            initialBank: bank
        )
        XCTAssertEqual(reloadedRodeo.best, 1)
        XCTAssertEqual(try XCTUnwrap(reloadedRodeo.handicapScore), 0.0, accuracy: 0.01)
    }
    #endif
}
