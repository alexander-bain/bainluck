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
        XCTAssertEqual(PlayDoorCopy14973.signInHeadline, "Sign in to play the Rodeo and Showdown")
        XCTAssertEqual(PlayDoorCopy14973.signInSubheadline, "Free. Two more ways to play.")
        XCTAssertEqual(PlayDoorCopy14973.alreadyHaveAccountSignInLine, "Already have an account? Sign in.")
        let combinedSignInCopy = "\(PlayDoorCopy14973.signInHeadline) \(PlayDoorCopy14973.signInSubheadline)".lowercased()
        XCTAssertFalse(combinedSignInCopy.contains("save"))
        XCTAssertFalse(combinedSignInCopy.contains("device"))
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
            expectedWords: ["Oddly Fun", "A free daily guessing game", "Nothing to bet, nothing to buy.", "Play today's game"],
            forbiddenWords: ["Just for fun", "Already have an account", "Sign in.", "Keep going: the Rodeo", "Just a fun quiz"],
            exportEnvKey: "EXPORT_PLAY_DOOR_SIGNIN_DIR"
        )
        try renderAndVerify(
            view: firstTimeSignedOutView,
            fileName: "play-door-signin-first-time-390-ax5-light.png",
            dynamicType: .accessibility5,
            height: 1750,
            expectedWords: ["Oddly Fun", "A free daily guessing game", "Play today's game"],
            forbiddenWords: ["Just for fun", "Already have an account", "Sign in.", "Keep going: the Rodeo", "Just a fun quiz"],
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
            expectedWords: ["Oddly Fun", "A free daily guessing game", "Nothing to bet, nothing to buy.", "Play today's game", "Already have an account? Sign in."],
            forbiddenWords: ["Just for fun", "Keep going: the Rodeo", "Just a fun quiz"],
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
                "Keep going: the Rodeo",
                "Play it with someone: Showdown",
            ],
            forbiddenWords: ["Already have an account", "Sign in."],
            exportEnvKey: "EXPORT_PLAY_DOOR_SIGNIN_DIR"
        )
        try renderAndVerify(
            view: signedInView,
            fileName: "play-door-signin-signed-in-390-ax5-light.png",
            dynamicType: .accessibility5,
            height: 3250,
            expectedWords: ["Oddly Fun", "Play today's game", "Keep going: the Rodeo", "Showdown"],
            forbiddenWords: ["Already have an account", "Sign in."],
            exportEnvKey: "EXPORT_PLAY_DOOR_SIGNIN_DIR"
        )
    }
    func testAllThreeDoorStatesRenderCleanlyAt390DefaultAndAccessibility5() throws {
        // 1) Before first Daily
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
            height: 844,
            expectedWords: ["Oddly Fun", "A free daily guessing game", "Beat Pure Luck", "Nothing to bet, nothing to buy.", "Play today's game", "A new set every day"],
            forbiddenWords: ["Just for fun", "Keep going: the Rodeo", "Play it with someone: Showdown", "Sign in to play", "Just a fun quiz"]
        )
        try renderAndVerify(
            view: beforeView,
            fileName: "door-before-daily-ax5-390.png",
            dynamicType: .accessibility5,
            height: 2050,
            expectedWords: ["Oddly Fun", "A free daily guessing game", "Play today's game", "new set every day"],
            forbiddenWords: ["Just for fun", "Keep going: the Rodeo", "Sign in to play", "Just a fun quiz"]
        )

        let beforeWithoutAllEmojis = PlayDoorView14973(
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
            view: beforeWithoutAllEmojis,
            fileName: "door-before-daily-no-emoji-390.png",
            dynamicType: .large,
            height: 920,
            expectedWords: ["The world thinks there's", "18%", "27%", "44%", "Harbor City Comets", "Cedar Valley wins Best Picture"],
            forbiddenWords: ["Just for fun"]
        )

        // 2) After Daily (signed out — asks for sign-in)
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
            height: 980,
            expectedWords: [
                "See today's game",
                "Keep going: the Rodeo",
                "Play it with someone: Showdown",
                "Sign in to play the Rodeo and Showdown",
                "Free. Two more ways to play.",
                "Continue with Apple",
                "Continue with Google",
            ],
            forbiddenWords: ["across devices"]
        )
        try renderAndVerify(
            view: afterSignedOutView,
            fileName: "door-after-daily-signedout-ax5-390.png",
            dynamicType: .accessibility5,
            height: 3150,
            expectedWords: [
                "See today's game",
                "Keep going: the Rodeo",
                "Showdown",
                "Sign in to play",
                "Two more ways to play",
                "Continue",
                "with Apple",
            ],
            forbiddenWords: ["across devices"]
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
                "Keep going: the Rodeo",
                "Play it with someone: Showdown",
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
                "Keep going: the Rodeo",
                "Showdown",
            ],
            forbiddenWords: ["Sign in to play the Rodeo and Showdown"]
        )
    }

    func testCall210SignedInShowsRodeoAndShowdownBeforePlayingWhileSignedOutHidesThem() throws {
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
                "Keep going: the Rodeo",
                "Play it with someone: Showdown",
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
            height: 844,
            expectedWords: [
                "Play today's game",
                "Nothing to bet, nothing to buy.",
            ],
            forbiddenWords: ["Keep going: the Rodeo", "Play it with someone: Showdown", "Already have an account", "Sign in."]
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
                "Keep going: the Rodeo",
                "Play it with someone: Showdown",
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
    #endif
}
