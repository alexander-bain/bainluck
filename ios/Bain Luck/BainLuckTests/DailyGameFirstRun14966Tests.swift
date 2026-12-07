import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
import Vision
#endif

/// `#14966` (`678`, `679: A`, `692: C`, Calls 191, 192 & 196):
/// - Item 1 & 2: PlayDoor first screen copy (`"Just for fun"` heavy + regular rest; `"Nothing to bet, nothing to buy."` only directly below it, keeping full `646` sentence on Rodeo & Showdown).
/// - Item 4: Post-result board context line (`"Your score is on today's board."` / `"See how you and <sender> did."`) + `"Two more ways to play"` panel (links in every state; Call 192 short lines in `DS.textPrimary`; Call 196 signed-out ask; no ask signed in).
@MainActor
final class DailyGameFirstRun14966Tests: XCTestCase {
    #if os(iOS)
    override class func setUp() { super.setUp(); setAutomation(true) }
    override class func tearDown() { setAutomation(false); super.tearDown() }

    private static func setAutomation(_ enabled: Bool) {
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let symbol = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Int32) -> Void
        unsafeBitCast(symbol, to: SetEnabled.self)(enabled ? 1 : 0)
    }

    private static func accessibilityElement(
        identifiedBy target: String,
        matchingButtonLabel labelToken: String? = nil,
        in root: NSObject
    ) -> NSObject? {
        if let exact = findExactIdentifier(target, in: root) {
            return exact
        }
        if let labelToken {
            return findInteractiveElement(matchingLabelContains: labelToken, in: root)
        }
        return nil
    }

    private static func findExactIdentifier(_ target: String, in root: NSObject) -> NSObject? {
        if let id = (root as? UIAccessibilityIdentification)?.accessibilityIdentifier, id == target {
            return root
        }
        for child in accessibilityChildren(of: root) {
            if let found = findExactIdentifier(target, in: child) { return found }
        }
        return nil
    }

    private static func findInteractiveElement(matchingLabelContains labelToken: String, in root: NSObject) -> NSObject? {
        if let label = root.accessibilityLabel,
           label.localizedCaseInsensitiveContains(labelToken),
           (root.accessibilityTraits.contains(.button) || root.accessibilityTraits.contains(.link)) {
            return root
        }
        for child in accessibilityChildren(of: root) {
            if let found = findInteractiveElement(matchingLabelContains: labelToken, in: child) { return found }
        }
        return nil
    }

    private static func accessibilityChildren(of root: NSObject) -> [NSObject] {
        var children: [NSObject] = []
        if let elements = root.accessibilityElements as? [NSObject] { children += elements }
        let count = root.accessibilityElementCount()
        if count != NSNotFound, count > 0 {
            children += (0..<count).compactMap { root.accessibilityElement(at: $0) as? NSObject }
        }
        if let view = root as? UIView { children += view.subviews }
        if let vc = root as? UIViewController {
            children.append(vc.view)
            children += vc.children
        }
        return children
    }
    #endif

    func testCopyMatchesDecisions678_679A_692CAndCalls191_192_196() {
        XCTAssertEqual(PlayDoorCopy14973.subtitleLead, "Just for fun")
        XCTAssertEqual(
            PlayDoorCopy14973.subtitle,
            "Just for fun: guess what the world thinks will happen. Beat Pure Luck, then beat the people you know."
        )
        XCTAssertEqual(PlayDoorCopy14973.quizNote, "Nothing to bet, nothing to buy.")
        XCTAssertEqual(RodeoCopy14973.quizNote, "Nothing to bet, nothing to buy. Just a fun quiz.")
        XCTAssertEqual(ShowdownCopy14973.quizNote, "Nothing to bet, nothing to buy. Just a fun quiz.")

        XCTAssertEqual(DailyGameCopy12619.postResultBoardSoloContext, "Your score is on today's board.")
        XCTAssertEqual(DailyGameCopy12619.postResultBoardInviteContext(sender: "Maya"), "See how you and Maya did.")
        XCTAssertEqual(DailyGameCopy12619.postResultMoreWaysHeading, "Two more ways to play")
        XCTAssertEqual(
            DailyGameCopy12619.postResultRodeoLine,
            "Sliders, one after another. Stay within 20 points and the run goes on."
        )
        XCTAssertEqual(
            PlayDoorCopy14973.showdownLine,
            "Ten sliders, one phone, no clock. The lowest average miss wins."
        )
        XCTAssertEqual(DailyGameCopy12619.postResultSignInPlayFreeLine, "Sign in to play. Free.")
        XCTAssertEqual(DailyGameCopy12619.postResultAddAnswersProfileLine, "Add today's answers to your profile.")

        // 695: A (#15061) live examples decoder & owner sentence formatting
        let wrappedJSON = Data(#"{"examples":[{"percent":12,"clause":"the Harbor City Comets win the North Cup"},{"percent":41,"clause":"Orion Seven reaches Mars orbit in 2028"},{"percent":63,"clause":"Cedar Valley wins Best Picture"}]}"#.utf8)
        let decodedWrapped = GuessFirstScreenExample14966.decodeExamples(from: wrappedJSON)
        XCTAssertEqual(decodedWrapped.count, 3)
        XCTAssertEqual(
            PlayDoorCopy14973.examplesSentence(from: decodedWrapped),
            "The world thinks there's a 12% chance that the Harbor City Comets win the North Cup, a 41% chance that Orion Seven reaches Mars orbit in 2028, and a 63% chance that Cedar Valley wins Best Picture."
        )

        let bareJSON = Data(#"[{"percent":12,"clause":"a"},{"percent":41,"clause":"b"},{"percent":63,"clause":"c"}]"#.utf8)
        XCTAssertEqual(GuessFirstScreenExample14966.decodeExamples(from: bareJSON).count, 3)

        let twoJSON = Data(#"{"examples":[{"percent":12,"clause":"a"},{"percent":41,"clause":"b"}]}"#.utf8)
        XCTAssertEqual(GuessFirstScreenExample14966.decodeExamples(from: twoJSON), [])
        XCTAssertNil(PlayDoorCopy14973.examplesSentence(from: Array(decodedWrapped.prefix(2))))

        let zeroJSON = Data(#"{"examples":[{"percent":0,"clause":"a"},{"percent":41,"clause":"b"},{"percent":63,"clause":"c"}]}"#.utf8)
        XCTAssertEqual(GuessFirstScreenExample14966.decodeExamples(from: zeroJSON), [])

        let hundredJSON = Data(#"{"examples":[{"percent":100,"clause":"a"},{"percent":41,"clause":"b"},{"percent":63,"clause":"c"}]}"#.utf8)
        XCTAssertEqual(GuessFirstScreenExample14966.decodeExamples(from: hundredJSON), [])
    }

    #if os(iOS)
    func testSignedOutAndSignedInPanelBothProvideLinksAndCall196SignInChoices() throws {
        // Signed out: both game links present + "Sign in" button opens Apple/Google choices
        var appleTaps = 0
        var googleTaps = 0
        let signedOutPanel = NavigationStack {
            DailyGamePostResultPanel14966(
                isSignedIn: false,
                onAppleSignIn: { appleTaps += 1 },
                onGoogleSignIn: { googleTaps += 1 },
                rodeoDestination: { Text("Rodeo") },
                showdownDestination: { Text("Showdown") }
            )
            .padding(16)
        }
        let (hostOut, windowOut) = try Self.mountWindow(signedOutPanel, width: 390, height: 760, dynamicType: .large)
        defer {
            windowOut.isHidden = true
            windowOut.rootViewController = nil
        }

        let rodeoOut = try XCTUnwrap(Self.waitForElement(identifiedBy: "dailyGame14966.postResult.rodeo", matchingButtonLabel: "Keep going: the Rodeo", in: hostOut))
        let showdownOut = try XCTUnwrap(Self.waitForElement(identifiedBy: "dailyGame14966.postResult.showdown", matchingButtonLabel: "Play it with someone: Showdown", in: hostOut))
        XCTAssertTrue(rodeoOut.accessibilityTraits.contains(.button) || rodeoOut.accessibilityTraits.contains(.link) || (rodeoOut.accessibilityLabel ?? "").contains("Rodeo"))
        XCTAssertTrue(showdownOut.accessibilityTraits.contains(.button) || showdownOut.accessibilityTraits.contains(.link) || (showdownOut.accessibilityLabel ?? "").contains("Showdown"))

        let signInBtn = try XCTUnwrap(Self.waitForElement(identifiedBy: "dailyGame14966.postResult.signInButton", matchingButtonLabel: DailyGameCopy12619.accountSignInCTA, in: hostOut))
        XCTAssertTrue(signInBtn.accessibilityActivate())

        let appleBtn = try XCTUnwrap(Self.waitForElement(identifiedBy: "dailyGame14966.postResult.appleSignIn", matchingButtonLabel: PlayDoorCopy14973.appleSignInButton, in: hostOut))
        let googleBtn = try XCTUnwrap(Self.waitForElement(identifiedBy: "dailyGame14966.postResult.googleSignIn", matchingButtonLabel: PlayDoorCopy14973.googleSignInButton, in: hostOut))
        XCTAssertTrue(appleBtn.accessibilityActivate())
        XCTAssertTrue(googleBtn.accessibilityActivate())
        XCTAssertEqual(appleTaps, 1)
        XCTAssertEqual(googleTaps, 1)

        // Signed in: both game links present, sign-in ask absent
        let signedInPanel = NavigationStack {
            DailyGamePostResultPanel14966(
                isSignedIn: true,
                rodeoDestination: { Text("Rodeo") },
                showdownDestination: { Text("Showdown") }
            )
            .padding(16)
        }
        let (hostIn, windowIn) = try Self.mountWindow(signedInPanel, width: 390, height: 560, dynamicType: .large)
        defer {
            windowIn.isHidden = true
            windowIn.rootViewController = nil
        }
        XCTAssertNotNil(Self.waitForElement(identifiedBy: "dailyGame14966.postResult.rodeo", matchingButtonLabel: "Keep going: the Rodeo", in: hostIn))
        XCTAssertNotNil(Self.waitForElement(identifiedBy: "dailyGame14966.postResult.showdown", matchingButtonLabel: "Play it with someone: Showdown", in: hostIn))
        XCTAssertNil(Self.accessibilityElement(identifiedBy: "dailyGame14966.postResult.signInAsk", matchingButtonLabel: DailyGameCopy12619.accountSignInCTA, in: hostIn))
    }

    func testRendersFirstScreenAndPostResultStatesAt390DefaultAndAX5WithMadeUpNames() async throws {
        let outDir = Self.renderOutDir()

        // 1. Play first screen (390 default + AX5)
        let door = PlayDoorView14973(
            isPlayedToday: false,
            isSignedIn: false,
            dailyDestination: { Text("Daily") },
            rodeoDestination: { Text("Rodeo") },
            showdownDestination: { Text("Showdown") }
        )
        try Self.renderAndVerifyOCR(
            NavigationStack { door },
            fileName: "first-run-play-door-390-light.png",
            width: 390,
            height: 844,
            dynamicType: .large,
            outDir: outDir,
            expected: [
                "Oddly Fun",
                "Just for fun",
                "Beat Pure Luck, then beat the people you know.",
                "Nothing to bet, nothing to buy.",
                "Play today's game",
            ],
            forbidden: ["Just a fun quiz"]
        )
        try Self.renderAndVerifyOCR(
            NavigationStack { door },
            fileName: "first-run-play-door-390-ax5-light.png",
            width: 390,
            height: 1500,
            dynamicType: .accessibility5,
            outDir: outDir,
            expected: ["Oddly Fun", "Just for fun", "Nothing to bet", "Play today's game"],
            forbidden: ["Just a fun quiz"]
        )

        // 1b. Play first screen with three live examples (695: A, made-up examples)
        let doorWithExamples = PlayDoorView14973(
            isPlayedToday: false,
            isSignedIn: false,
            preloadedExamples: [
                GuessFirstScreenExample14966(percent: 12, clause: "the Harbor City Comets win the North Cup"),
                GuessFirstScreenExample14966(percent: 41, clause: "Orion Seven reaches Mars orbit in 2028"),
                GuessFirstScreenExample14966(percent: 63, clause: "Cedar Valley wins Best Picture")
            ],
            dailyDestination: { Text("Daily") },
            rodeoDestination: { Text("Rodeo") },
            showdownDestination: { Text("Showdown") }
        )
        try Self.renderAndVerifyOCR(
            NavigationStack { doorWithExamples },
            fileName: "first-run-play-door-examples-390-light.png",
            width: 390,
            height: 920,
            dynamicType: .large,
            outDir: outDir,
            expected: [
                "Oddly Fun",
                "Just for fun",
                "12% chance",
                "41% chance",
                "63% chance",
                "Nothing to bet, nothing to buy.",
                "Play today's game",
            ],
            forbidden: ["Just a fun quiz"]
        )
        try Self.renderAndVerifyOCR(
            NavigationStack { doorWithExamples },
            fileName: "first-run-play-door-examples-390-ax5-light.png",
            width: 390,
            height: 2900,
            dynamicType: .accessibility5,
            outDir: outDir,
            expected: ["Oddly Fun", "Just for fun", "12% chance", "Nothing to bet", "Play today's game"],
            forbidden: ["Just a fun quiz"]
        )

        // Shared finished edition & board mocks with made-up names only ("Devon", "Maya")
        let edition = try Self.makeFinishedEdition()
        let answers: [Int?] = [0, 1, 0, 0, 1, 1, 0, 2, 0, 1, 64, 38, 70, 77, 81]

        let devonEntry = DailyGamePublicBoardEntry12619(entryId: 901, rank: 2, nickname: "Devon", points: 158)
        let mayaEntry = DailyGamePublicBoardEntry12619(entryId: 900, rank: 1, nickname: "Maya", points: 171)
        let soloPublicBoard = DailyGamePublicBoardResponse12619(
            day: "2026-12-07",
            editionCode: "4M",
            totalCount: 12,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [mayaEntry, devonEntry],
            me: devonEntry
        )

        // 2. Daily result signed out
        do {
            let suiteName = "FirstRun14966.SignedOut.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suiteName)!
            defaults.removePersistentDomain(forName: suiteName)
            defer { defaults.removePersistentDomain(forName: suiteName) }

            let store = DailyGameGroupStore12619(defaults: defaults)
            store.saveBoardName("Devon")
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in soloPublicBoard })
            await pubVM.load(day: "2026-12-07", page: 1, entryId: 901)

            let vm = DailyGameViewModel12619(runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished, backTomorrowChoice: .yes, postResultAsk: .done)

            let emptyGroupBoard = DailyGameGroupBoardResponse12619(
                day: "2026-12-07",
                editionCode: "4M",
                groupCode: "solo0",
                entries: []
            )
            let groupVM = DailyGameGroupBoardViewModel12619(
                loader: { _, _ in emptyGroupBoard },
                submitter: { _, _ in emptyGroupBoard }
            )

            let view = NavigationStack {
                DailyGameView12619(
                    vm: vm,
                    isSignedIn: false,
                    playerName: "Devon",
                    groupBoardVM: groupVM,
                    groupStore: store,
                    publicBoardVM: pubVM
                )
            }
            try Self.renderAndVerifyOCR(
                view,
                fileName: "first-run-result-signedout-390-light.png",
                width: 390,
                height: 1550,
                dynamicType: .large,
                outDir: outDir,
                expected: [
                    "Your score is on today's board.",
                    "Devon",
                    "You",
                    "Two more ways to play",
                    "Keep going: the Rodeo",
                    "Sliders, one after another. Stay within 20 points and the run goes on.",
                    "Play it with someone: Showdown",
                    "Ten sliders, one phone, no clock.",
                    "Sign in to play. Free.",
                    "Add today's answers to your profile.",
                    "Sign in",
                ],
                forbidden: ["Make Bain Luck yours", "Discover", "teams"]
            )
            try Self.renderAndVerifyOCR(
                view,
                fileName: "first-run-result-signedout-390-ax5-light.png",
                width: 390,
                height: 5100,
                dynamicType: .accessibility5,
                outDir: outDir,
                expected: [
                    "Your score is on today's board.",
                    "Two more ways to play",
                    "Sign in to play. Free.",
                    "Add today's answers",
                    "Sign in",
                ],
                forbidden: ["Make Bain Luck yours"]
            )
        }

        // 3. Daily result signed in (no sign-in ask)
        do {
            let suiteName = "FirstRun14966.SignedIn.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suiteName)!
            defaults.removePersistentDomain(forName: suiteName)
            defer { defaults.removePersistentDomain(forName: suiteName) }

            let store = DailyGameGroupStore12619(defaults: defaults)
            store.saveBoardName("Devon")
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in soloPublicBoard })
            await pubVM.load(day: "2026-12-07", page: 1, entryId: 901)

            let vm = DailyGameViewModel12619(runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished, backTomorrowChoice: .yes, postResultAsk: .done)

            let emptyGroupBoard = DailyGameGroupBoardResponse12619(
                day: "2026-12-07",
                editionCode: "4M",
                groupCode: "solo0",
                entries: []
            )
            let groupVM = DailyGameGroupBoardViewModel12619(
                loader: { _, _ in emptyGroupBoard },
                submitter: { _, _ in emptyGroupBoard }
            )

            let view = NavigationStack {
                DailyGameView12619(
                    vm: vm,
                    isSignedIn: true,
                    playerName: "Devon",
                    groupBoardVM: groupVM,
                    groupStore: store,
                    publicBoardVM: pubVM
                )
            }
            try Self.renderAndVerifyOCR(
                view,
                fileName: "first-run-result-signedin-390-light.png",
                width: 390,
                height: 1550,
                dynamicType: .large,
                outDir: outDir,
                expected: [
                    "Your score is on today's board.",
                    "Devon",
                    "Two more ways to play",
                    "Keep going: the Rodeo",
                    "Play it with someone: Showdown",
                ],
                forbidden: ["Sign in to play", "Add today's answers", "Make Bain Luck yours"]
            )
            try Self.renderAndVerifyOCR(
                view,
                fileName: "first-run-result-signedin-390-ax5-light.png",
                width: 390,
                height: 4700,
                dynamicType: .accessibility5,
                outDir: outDir,
                expected: ["Your score is on today's board.", "Two more ways to play", "Rodeo", "Showdown"],
                forbidden: ["Sign in to play", "Add today's answers", "Make Bain Luck yours"]
            )
        }

        // 4. Daily result from an invite ("See how you and Maya did.")
        do {
            let suiteName = "FirstRun14966.Invite.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suiteName)!
            defaults.removePersistentDomain(forName: suiteName)
            defer { defaults.removePersistentDomain(forName: suiteName) }

            let store = DailyGameGroupStore12619(defaults: defaults)
            let code = "maya9001"
            store.saveBoardName("Devon")
            store.saveKeptGroupCode(code)
            store.saveSenderNickname("Maya", forGroupCode: code)
            store.recordSubmitted(groupCode: code, dayPT: "2026-12-07", nickname: "Devon")

            let inviteBoard = DailyGameGroupBoardResponse12619(
                day: "2026-12-07",
                editionCode: "4M",
                groupCode: code,
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 1, nickname: "Maya", points: 171, totalTimeSeconds: 42),
                    DailyGameGroupBoardEntry12619(entryId: 2, nickname: "Devon", points: 158, totalTimeSeconds: 48),
                ]
            )
            let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in inviteBoard }, submitter: { _, _ in inviteBoard })
            await groupVM.load(groupCode: code, day: "2026-12-07")
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in soloPublicBoard })
            await pubVM.load(day: "2026-12-07", page: 1, entryId: 901)

            let vm = DailyGameViewModel12619(runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished, backTomorrowChoice: .yes, postResultAsk: .done)

            let view = NavigationStack {
                DailyGameView12619(
                    vm: vm,
                    isSignedIn: false,
                    playerName: "Devon",
                    groupCode: code,
                    groupBoardVM: groupVM,
                    groupStore: store,
                    publicBoardVM: pubVM
                )
            }
            try Self.renderAndVerifyOCR(
                view,
                fileName: "first-run-result-invite-390-light.png",
                width: 390,
                height: 2050,
                dynamicType: .large,
                outDir: outDir,
                expected: [
                    "See how you and Maya did.",
                    "Maya",
                    "sent the link",
                    "Devon (You)",
                    "Two more ways to play",
                    "Sign in to play. Free.",
                    "Add today's answers to your profile.",
                ],
                forbidden: ["Make Bain Luck yours"]
            )
            try Self.renderAndVerifyOCR(
                view,
                fileName: "first-run-result-invite-390-ax5-light.png",
                width: 390,
                height: 5400,
                dynamicType: .accessibility5,
                outDir: outDir,
                expected: ["See how you and Maya did.", "Maya", "Devon", "Two more ways to play"],
                forbidden: ["Make Bain Luck yours"]
            )
        }
    }

    // MARK: - Helpers

    private static func renderOutDir() -> URL? {
        guard let raw = ProcessInfo.processInfo.environment["BL_SAVE_14966_RENDERS_DIR"], !raw.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: raw)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private static func mountWindow<V: View>(
        _ view: V,
        width: CGFloat,
        height: CGFloat,
        dynamicType: DynamicTypeSize
    ) throws -> (UIViewController, UIWindow) {
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let host = hostForMeasurement(
            view.frame(width: width, height: height, alignment: .top)
                .background(DS.surface)
                .environment(\.colorScheme, .light)
                .environment(\.horizontalSizeClass, .compact),
            at: dynamicType
        )
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.frame = bounds
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }
        return (host, window)
    }

    private static func waitForElement(
        identifiedBy target: String,
        matchingButtonLabel labelToken: String? = nil,
        in host: UIViewController,
        timeout: TimeInterval = 1.0
    ) -> NSObject? {
        let deadline = Date().addingTimeInterval(timeout)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            if let found = accessibilityElement(identifiedBy: target, matchingButtonLabel: labelToken, in: host) {
                return found
            }
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        } while Date() < deadline
        return accessibilityElement(identifiedBy: target, matchingButtonLabel: labelToken, in: host)
    }

    private static func renderAndVerifyOCR<V: View>(
        _ view: V,
        fileName: String,
        width: CGFloat,
        height: CGFloat,
        dynamicType: DynamicTypeSize,
        outDir: URL?,
        expected: [String],
        forbidden: [String]
    ) throws {
        let (host, window) = try mountWindow(view, width: width, height: height, dynamicType: dynamicType)
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = height > 2400 ? 1.0 : 2.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: CGSize(width: width, height: height), format: fmt).image { ctx in
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }
        if let outDir, let data = image.pngData() {
            try data.write(to: outDir.appendingPathComponent(fileName))
        }
        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        let joined = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")

        for token in expected {
            XCTAssertTrue(joined.localizedCaseInsensitiveContains(token), "Missing '\(token)' in \(fileName): \(joined)")
        }
        for bad in forbidden {
            XCTAssertFalse(joined.localizedCaseInsensitiveContains(bad), "Unexpected '\(bad)' in \(fileName): \(joined)")
        }
        let normalizedForTruncation = joined.replacingOccurrences(of: "Loading group standings...", with: "")
        XCTAssertFalse(normalizedForTruncation.contains("…") || normalizedForTruncation.contains("..."), "Truncation in \(fileName): \(joined)")
    }

    private static func makeFinishedEdition() throws -> DailyGameEdition12619 {
        let json = """
        {
          "day": "2026-12-07",
          "today_day": "2026-12-07",
          "is_today": true,
          "edition_code": "4M",
          "frozen_at": "2026-12-07T14:00:00Z",
          "pack": {
            "id": "2026-12-07",
            "code": "4M",
            "asOf": "Mon Dec 7, 6:00 AM PT",
            "perRound": 5,
            "steps": [
              {"name": "Easy", "how": "Pick higher or lower."},
              {"name": "Medium", "how": "Pick one of four."},
              {"name": "Hard", "how": "Slide to the number."}
            ],
            "coinTaps": [0, 1, 0, 1, 0, 2, 1, 0, 3, 1, null, null, null, null, null],
            "topics": ["Sports", "Stars", "Odd stuff"],
            "cards": [
              {"id":"e1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"⚽","extras":["🥅"],"prompt":"Home side wins opening match","short":"Home opener","context":"Fixture line.","answer":24},
              {"id":"e2","kind":"versus","flavor":"versus","ours":true,"topic":"Sports","emoji":"🏀","prompt":"Which is more likely?","short":"A or B","context":"Season projections.","options":[{"label":"Team A wins","short":"Team A","emoji":"🏀","percent":31},{"label":"Team B wins","short":"Team B","emoji":"⚾","percent":62}]},
              {"id":"e3","kind":"side","flavor":"side","ours":false,"topic":"Odd stuff","emoji":"🛰️","extras":["🚀"],"prompt":"Launch occurs before Friday","short":"Rocket launch","context":"Manifest.","answer":12},
              {"id":"e4","kind":"versus","flavor":"versus","ours":true,"topic":"Stars","emoji":"🎬","prompt":"Which happens first?","short":"Film vs Show","context":"Box office.","options":[{"label":"Film tops $100M","short":"Film","emoji":"🍿","percent":70},{"label":"Show wins award","short":"Show","emoji":"🏆","percent":18}]},
              {"id":"e5","kind":"side","flavor":"side","ours":false,"topic":"Stars","emoji":"🎵","extras":["🎤"],"prompt":"Tour opens in June","short":"Summer tour","context":"Schedule.","answer":74},
              {"id":"m1","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"⛳","extras":["🏆"],"prompt":"Player wins tournament","short":"Golf open","context":"Odds.","answer":15,"options":[7,15,28,42]},
              {"id":"m2","kind":"leader","flavor":"leader","ours":false,"topic":"Sports","emoji":"🏈","prompt":"Pick the conference favorite","short":"Favorite","context":"Odds.","independent":false,"options":[{"label":"North","short":"North","emoji":"🔴","percent":32},{"label":"South","short":"South","emoji":"🔵","percent":26},{"label":"East","short":"East","emoji":"🟣","percent":18},{"label":"West","short":"West","emoji":"🟠","percent":11}]},
              {"id":"m3","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"❄️","extras":["🌡️"],"prompt":"First snow before month end","short":"First snow","context":"Forecast.","answer":68,"options":[35,51,68,84]},
              {"id":"m4","kind":"leader","flavor":"leader","ours":false,"topic":"Stars","emoji":"📺","prompt":"Highest rated finale","short":"Finale","context":"Ratings.","independent":false,"options":[{"label":"One","short":"One","emoji":"⭐","percent":41},{"label":"Two","short":"Two","emoji":"🌙","percent":24},{"label":"Three","short":"Three","emoji":"🎬","percent":19},{"label":"Four","short":"Four","emoji":"🎭","percent":10}]},
              {"id":"m5","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"🚆","extras":["🗺️"],"prompt":"Ridership exceeds target","short":"Transit","context":"Report.","answer":21,"options":[9,21,36,52]},
              {"id":"h1","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏒","extras":["🥅"],"prompt":"Home club reaches playoffs","short":"Playoffs","context":"Standings.","answer":64,"roastHigh":"Bullish.","roastLow":"Conservative."},
              {"id":"h2","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"⚡","extras":["🔋"],"prompt":"Grid share tops 12%","short":"Grid share","context":"Quarterly data.","answer":38,"roastHigh":"Optimistic.","roastLow":"Cautious."},
              {"id":"h3","kind":"chance","flavor":"straight","ours":false,"topic":"Stars","emoji":"🎮","extras":["📀"],"prompt":"Game ships 10M copies","short":"10M copies","context":"Tracking.","answer":73,"roastHigh":"Confident.","roastLow":"Reserved."},
              {"id":"h4","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"⚾","extras":["🏟️"],"prompt":"Club repeats division title","short":"Division title","context":"Projection.","answer":77,"roastHigh":"Steady.","roastLow":"Longshot take."},
              {"id":"h5","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"🌧️","extras":["☔"],"prompt":"Rain measured Friday","short":"Friday rain","context":"Forecast.","answer":81,"roastHigh":"Likely wet.","roastLow":"Dry bet."}
            ]
          }
        }
        """
        let data = try XCTUnwrap(json.data(using: .utf8))
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: data)
    }
    #endif
}
