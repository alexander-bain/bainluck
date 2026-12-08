import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
import Vision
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
            height: 1750,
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
        guard let raw = ProcessInfo.processInfo.environment[envKey], !raw.isEmpty else {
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

        guard let cg = image.cgImage else {
            XCTFail("Missing CGImage for \(fileName)")
            return
        }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        let joined = (req.results ?? [])
            .compactMap { $0.topCandidates(1).first?.string }
            .joined(separator: " ")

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
    #endif
}
