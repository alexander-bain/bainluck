import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
#endif

/// `#14966` (`678`, `679: A`, `692: C`, `709: D/B`, Calls 191, 192 & 196):
/// - PlayDoor first screen: `"Oddly Fun"`, crossed-out `"Gambling"`/`"A prediction market"` (AX `"Not gambling"`/`"Not a prediction market"`), checked `"A free daily guessing game"`, regular subtitle, 3-row examples card with optional `emoji` column when all 3 carry `emoji`, `"Nothing to bet, nothing to buy."` below it, keeping full `646` sentence on Rodeo & Showdown.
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

    private static func accessibilityElementWithLabel(_ target: String, in root: NSObject) -> NSObject? {
        if root.accessibilityLabel == target {
            return root
        }
        for child in accessibilityChildren(of: root) {
            if let found = accessibilityElementWithLabel(target, in: child) { return found }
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

    private static func accessibilityText(in root: NSObject) -> String {
        var queue: [NSObject] = [root]
        var visited: Set<ObjectIdentifier> = [ObjectIdentifier(root)]
        var parts: [String] = []
        while !queue.isEmpty {
            let current = queue.removeFirst()
            if let label = current.accessibilityLabel?
                .trimmingCharacters(in: .whitespacesAndNewlines),
               !label.isEmpty {
                parts.append(label)
            }
            if let value = current.accessibilityValue?
                .trimmingCharacters(in: .whitespacesAndNewlines),
               !value.isEmpty {
                parts.append(value)
            }
            for child in accessibilityChildren(of: current) {
                let id = ObjectIdentifier(child)
                if visited.insert(id).inserted {
                    queue.append(child)
                }
            }
        }
        return parts.joined(separator: " ")
    }
    #endif

    func testCopyMatchesDecisions678_679A_692CAndCalls191_192_196() {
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

        XCTAssertEqual(DailyGameCopy12619.postResultBoardSoloContext, "Your score is on today's board.")
        XCTAssertEqual(DailyGameCopy12619.postResultBoardInviteContext(sender: "Maya"), "See how you and Maya did.")
        XCTAssertEqual(DailyGameCopy12619.postResultMoreWaysHeading, "More to play")
        XCTAssertEqual(DailyGameCopy12619.postResultRodeoTitle, "The Rodeo")
        XCTAssertEqual(
            DailyGameCopy12619.postResultRodeoLine,
            "Stay within 20 points and keep going."
        )
        XCTAssertEqual(DailyGameCopy12619.postResultShowdownTitle, "Showdown")
        XCTAssertEqual(
            DailyGameCopy12619.postResultShowdownLine,
            "Ten cards, one phone. Closest wins."
        )
        XCTAssertEqual(DailyGameCopy12619.postResultAddAnswersProfileLine, "Add today's answers to your profile. Free.")
        XCTAssertEqual(
            DailyGameCopy12619.pureLuckCard1Intro,
            "You're up against Pure Luck, which picks at random. Beat it."
        )
        XCTAssertEqual(DailyGameCopy12619.stepRunningTotalsLine(yourTotal: 35, pureLuckTotal: 20), "You lead Pure Luck, 35 to 20.")
        XCTAssertEqual(DailyGameCopy12619.stepRunningTotalsLine(yourTotal: 20, pureLuckTotal: 35), "Pure Luck leads you, 35 to 20.")
        XCTAssertEqual(DailyGameCopy12619.stepRunningTotalsLine(yourTotal: 20, pureLuckTotal: 20), "You and Pure Luck are level at 20.")
        XCTAssertEqual(
            DailyGameCopy12619.finishedTotalsSummaryLine(yourTotal: 102, pureLuckTotal: 46, maxPoints: 225),
            "You 102 of 225, Pure Luck 46. You beat Pure Luck by 56."
        )
        XCTAssertEqual(
            DailyGameCopy12619.finishedTotalsSummaryLine(yourTotal: 46, pureLuckTotal: 102, maxPoints: 225),
            "You 46 of 225, Pure Luck 102. Pure Luck beat you by 56."
        )
        XCTAssertEqual(
            DailyGameCopy12619.finishedTotalsSummaryLine(yourTotal: 60, pureLuckTotal: 60, maxPoints: 225),
            "You 60 of 225, Pure Luck 60. You tied Pure Luck."
        )
        XCTAssertEqual(
            DailyGameCopy12619.editionSubtitle(asOf: "Mon Dec 7, 6:00 AM PT"),
            "Numbers as of Mon Dec 7, 6:00 AM PT"
        )
        XCTAssertEqual(
            DailyGameCopy12619.editionSubtitle(asOf: "Numbers as of Mon Dec 7, 6:00 AM PT"),
            "Numbers as of Mon Dec 7, 6:00 AM PT"
        )
        XCTAssertEqual(DailyGameCopy12619.editionSubtitle(asOf: "   "), "")
        #if os(macOS)
        XCTAssertFalse(
            DailyGameCopy12619.keptOnPhoneNote.localizedCaseInsensitiveContains("phone"),
            "macOS copy must never say phone: \(DailyGameCopy12619.keptOnPhoneNote)"
        )
        XCTAssertEqual(DailyGameCopy12619.keptOnPhoneNote, "Kept on this Mac for now")
        #else
        XCTAssertEqual(DailyGameCopy12619.keptOnPhoneNote, "Kept on this phone for now")
        #endif

        // 695: A (#15061) & 709: D/B live examples decoder + optional emoji column rules
        let wrappedJSON = Data(#"{"examples":[{"percent":12,"clause":"the Harbor City Comets win the North Cup","emoji":"🏒"},{"percent":41,"clause":"Orion Seven reaches Mars orbit in 2028","emoji":"🚀"},{"percent":63,"clause":"Cedar Valley wins Best Picture","emoji":"🎬"}]}"#.utf8)
        let decodedWrapped = GuessFirstScreenExample14966.decodeExamples(from: wrappedJSON)
        XCTAssertEqual(decodedWrapped.count, 3)
        XCTAssertEqual(decodedWrapped.map(\.emoji), ["🏒", "🚀", "🎬"])
        XCTAssertTrue(GuessFirstScreenExample14966.showsEmojiColumn(for: decodedWrapped))

        let bareJSON = Data(#"[{"percent":12,"clause":"a"},{"percent":41,"clause":"b"},{"percent":63,"clause":"c"}]"#.utf8)
        let decodedBare = GuessFirstScreenExample14966.decodeExamples(from: bareJSON)
        XCTAssertEqual(decodedBare.count, 3)
        XCTAssertFalse(GuessFirstScreenExample14966.showsEmojiColumn(for: decodedBare))

        let partialEmojiJSON = Data(#"{"examples":[{"percent":12,"clause":"a","emoji":"🏒"},{"percent":41,"clause":"b","emoji":"   "},{"percent":63,"clause":"c","emoji":"🎬"}]}"#.utf8)
        let decodedPartial = GuessFirstScreenExample14966.decodeExamples(from: partialEmojiJSON)
        XCTAssertEqual(decodedPartial.count, 3)
        XCTAssertFalse(GuessFirstScreenExample14966.showsEmojiColumn(for: decodedPartial))

        let twoJSON = Data(#"{"examples":[{"percent":12,"clause":"a"},{"percent":41,"clause":"b"}]}"#.utf8)
        XCTAssertEqual(GuessFirstScreenExample14966.decodeExamples(from: twoJSON), [])
        XCTAssertFalse(GuessFirstScreenExample14966.showsEmojiColumn(for: Array(decodedWrapped.prefix(2))))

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

        let rodeoOut = try XCTUnwrap(Self.waitForElement(identifiedBy: "dailyGame14966.postResult.rodeo", matchingButtonLabel: DailyGameCopy12619.postResultRodeoTitle, in: hostOut))
        let showdownOut = try XCTUnwrap(Self.waitForElement(identifiedBy: "dailyGame14966.postResult.showdown", matchingButtonLabel: DailyGameCopy12619.postResultShowdownTitle, in: hostOut))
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
        XCTAssertNotNil(Self.waitForElement(identifiedBy: "dailyGame14966.postResult.rodeo", matchingButtonLabel: DailyGameCopy12619.postResultRodeoTitle, in: hostIn))
        XCTAssertNotNil(Self.waitForElement(identifiedBy: "dailyGame14966.postResult.showdown", matchingButtonLabel: DailyGameCopy12619.postResultShowdownTitle, in: hostIn))
        XCTAssertNil(Self.accessibilityElement(identifiedBy: "dailyGame14966.postResult.signInAsk", matchingButtonLabel: DailyGameCopy12619.accountSignInCTA, in: hostIn))
    }

    func testRendersFirstScreenAndPostResultStatesAt390DefaultAndAX5WithMadeUpNames() async throws {
        let outDir = Self.renderOutDir()

        // 709: D/B — verify the sentence lays out via TextKit at default `.large` inside its 272pt
        // column (on a 390pt screen) without an orphan word on the last line (>= 3 words).
        let subtitleLines = Self.subtitleTextKitLines(width: 272)
        XCTAssertEqual(subtitleLines.count, 3, "Expected three balanced lines at 390pt default: \(subtitleLines)")
        let lastSubtitleWords = (subtitleLines.last ?? "").split(whereSeparator: \.isWhitespace)
        XCTAssertGreaterThanOrEqual(
            lastSubtitleWords.count,
            3,
            "Subtitle last line at 390pt must hold at least 3 words: '\(subtitleLines.last ?? "")' in \(subtitleLines)"
        )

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
                "A free daily guessing game",
                "Guess what the world thinks will happen.",
                "Beat Pure Luck, then beat the people you know.",
                "Nothing to bet, nothing to buy.",
                "Play today's game",
            ],
            forbidden: ["Just for fun", "Just a fun quiz", "The world thinks there's"]
        )
        try Self.renderAndVerifyOCR(
            NavigationStack { door },
            fileName: "first-run-play-door-390-ax5-light.png",
            width: 390,
            height: 1750,
            dynamicType: .accessibility5,
            outDir: outDir,
            expected: ["Oddly Fun", "A free daily guessing game", "Nothing to bet", "today's game"],
            forbidden: ["Just for fun", "Just a fun quiz", "The world thinks there's"]
        )

        // 1b. Play first screen with three live examples + emoji column (709: D/B, made-up examples)
        let doorWithExamples = PlayDoorView14973(
            isPlayedToday: false,
            isSignedIn: false,
            preloadedExamples: [
                GuessFirstScreenExample14966(percent: 12, clause: "the Harbor City Comets win the North Cup", emoji: "🏒"),
                GuessFirstScreenExample14966(percent: 41, clause: "Orion Seven reaches Mars orbit in 2028", emoji: "🚀"),
                GuessFirstScreenExample14966(percent: 63, clause: "Cedar Valley wins Best Picture", emoji: "🎬")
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
                "A free daily guessing game",
                "The world thinks there's",
                "12%",
                "41%",
                "63%",
                "Harbor City Comets",
                "Nothing to bet, nothing to buy.",
                "Play today's game",
            ],
            expectedAccessibility: [
                "Not gambling",
                "Not a prediction market",
                "A free daily guessing game",
            ],
            forbidden: ["Just for fun", "Just a fun quiz"]
        )
        try Self.renderAndVerifyOCR(
            NavigationStack { doorWithExamples },
            fileName: "first-run-play-door-examples-390-ax5-light.png",
            width: 390,
            height: 3100,
            dynamicType: .accessibility5,
            outDir: outDir,
            expected: ["Oddly Fun", "A free daily guessing game", "The world thinks there's", "12%", "Nothing to bet", "Play today's game"],
            forbidden: ["Just for fun", "Just a fun quiz"]
        )

        // 1c. Accessibility rules (709: D/B): crossed-out rows announce "Not gambling" / "Not a prediction market"
        // with marks hidden, and <3 valid examples hides the card completely.
        let (axHost, axWin) = try Self.mountWindow(NavigationStack { doorWithExamples }, width: 390, height: 920, dynamicType: .large)
        axHost.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        let notGamblingEl = try XCTUnwrap(Self.accessibilityElementWithLabel("Not gambling", in: axHost.view))
        XCTAssertEqual(notGamblingEl.accessibilityLabel, "Not gambling")
        let notPredEl = try XCTUnwrap(Self.accessibilityElementWithLabel("Not a prediction market", in: axHost.view))
        XCTAssertEqual(notPredEl.accessibilityLabel, "Not a prediction market")
        let freeGameEl = try XCTUnwrap(Self.accessibilityElementWithLabel("A free daily guessing game", in: axHost.view))
        XCTAssertEqual(freeGameEl.accessibilityLabel, "A free daily guessing game")
        XCTAssertNotNil(Self.accessibilityElementWithLabel("The world thinks there's…", in: axHost.view))
        axWin.isHidden = true
        axWin.rootViewController = nil

        let partialDoor = PlayDoorView14973(
            isPlayedToday: false,
            isSignedIn: false,
            preloadedExamples: [
                GuessFirstScreenExample14966(percent: 12, clause: "only one example", emoji: "🏒"),
                GuessFirstScreenExample14966(percent: 41, clause: "only two examples", emoji: "🚀")
            ],
            dailyDestination: { Text("Daily") },
            rodeoDestination: { Text("Rodeo") },
            showdownDestination: { Text("Showdown") }
        )
        let (partialHost, partialWin) = try Self.mountWindow(NavigationStack { partialDoor }, width: 390, height: 844, dynamicType: .large)
        partialHost.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        XCTAssertNotNil(Self.accessibilityElementWithLabel("Not gambling", in: partialHost.view))
        XCTAssertNil(Self.accessibilityElementWithLabel("The world thinks there's…", in: partialHost.view))
        partialWin.isHidden = true
        partialWin.rootViewController = nil

        // Shared finished edition & board mocks with made-up names only ("Devon", "Maya")
        let edition = try Self.makeFinishedEdition()
        let answers: [Int?] = [0, 1, 0, 0, 1, 1, 0, 2, 0, 1, 64, 38, 70, 77, 81]
        let sampleVM = DailyGameViewModel12619(runClockLoop: false)
        sampleVM.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished)
        let devonPoints = sampleVM.totalPoints
        let pureLuckPoints = sampleVM.pureLuckTotalPoints

        let devonEntry = DailyGamePublicBoardEntry12619(entryId: 901, rank: 2, nickname: "Devon", points: devonPoints)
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
        let syncedSoloGroupBoard = DailyGameGroupBoardResponse12619(
            day: "2026-12-07",
            editionCode: "4M",
            groupCode: "solo9001",
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 901, nickname: "Devon", points: devonPoints, totalTimeSeconds: 48)
            ]
        )

        // 1c. Isolated bet question (699: A) & Card 1 with bet-check reply banner
        do {
            let suiteName = "FirstRun14966.BetGate.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suiteName)!
            defaults.removePersistentDomain(forName: suiteName)
            defer { defaults.removePersistentDomain(forName: suiteName) }

            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let gateVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            gateVM.seedForTesting(edition, startAtIndex: 0, phase: .betCheckGate, betCheckCompletedOnDevice: false)
            let gateView = NavigationStack {
                DailyGameView12619(vm: gateVM, isSignedIn: false, playerName: "Devon")
            }
            try Self.renderAndVerifyOCR(
                gateView,
                fileName: "first-run-bet-check-390-light.png",
                width: 390,
                height: 760,
                dynamicType: .large,
                outDir: outDir,
                expected: ["Quick one before you start: can you bet on anything here?", "Yes", "No"],
                forbidden: ["Start card 1", "Card 1 of 5", "Easy"]
            )
            try Self.renderAndVerifyOCR(
                gateView,
                fileName: "first-run-bet-check-390-ax5-light.png",
                width: 390,
                height: 1200,
                dynamicType: .accessibility5,
                outDir: outDir,
                expected: ["Yes", "No"],
                expectedAccessibility: ["Quick one before you start"],
                forbidden: ["Start card 1"]
            )

            let card1VM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            card1VM.seedForTesting(
                edition,
                startAtIndex: 0,
                phase: .playingCard,
                secondsRemaining: 28,
                betCheckBannerChoice: .no,
                betCheckCompletedOnDevice: true
            )
            let card1View = NavigationStack {
                DailyGameView12619(vm: card1VM, isSignedIn: false, playerName: "Devon")
            }
            try Self.renderAndVerifyOCR(
                card1View,
                fileName: "first-run-card1-390-light.png",
                width: 390,
                height: 844,
                dynamicType: .large,
                outDir: outDir,
                expected: [
                    "Easy",
                    "Easy · 1 of 15",
                    "Card 1: in play",
                    "Card 15: not played yet",
                    "Right: nothing to bet, nothing to buy. You just guess.",
                    "You're up against Pure Luck, which picks at random. Beat it.",
                    "Home side wins opening match"
                ],
                forbidden: ["Start card 1", "Card 1 of 5"]
            )
            try Self.renderAndVerifyOCR(
                card1View,
                fileName: "first-run-card1-390-ax5-light.png",
                width: 390,
                height: 1850,
                dynamicType: .accessibility5,
                outDir: outDir,
                expected: [
                    "Easy",
                    "1 of 15",
                    "Right: nothing to bet, nothing to buy. You just guess.",
                    "You're up against Pure Luck"
                ],
                forbidden: ["Start card 1"]
            )

            // Once Card 1 is answered, Pure Luck intro is gone (never appears on reveal or Card 2)
            let reveal1 = DailyGameViewModel12619.CardReveal(
                cardIndex: 0,
                guess: 0,
                points: 10,
                timedOut: false,
                coinTapIndex: 0
            )
            let revealedVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            revealedVM.seedForTesting(
                edition,
                startAtIndex: 0,
                answers: [0],
                phase: .revealedCard(reveal1),
                betCheckCompletedOnDevice: true
            )
            let revealedView = NavigationStack {
                DailyGameView12619(vm: revealedVM, isSignedIn: false, playerName: "Devon")
            }
            try Self.renderAndVerifyOCR(
                revealedView,
                fileName: "first-run-card1-revealed-390-light.png",
                width: 390,
                height: 844,
                dynamicType: .large,
                outDir: nil,
                expected: ["Next card"],
                forbidden: ["You're up against Pure Luck"]
            )
        }

        // 1d. Short after-Easy screen (702: A + Call 207 + Call 206)
        do {
            let suiteName = "FirstRun14966.AfterEasy.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suiteName)!
            defaults.removePersistentDomain(forName: suiteName)
            defer { defaults.removePersistentDomain(forName: suiteName) }

            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let stepVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            // First 2 right (0 matches 24 < 50; 1 matches Team B 62 > 31), next 3 missed
            let easyAnswers: [Int?] = [0, 1, 1, 1, 0]
            stepVM.seedForTesting(edition, startAtIndex: 4, answers: easyAnswers, phase: .stepComplete(0))
            let stepView = NavigationStack {
                DailyGameView12619(vm: stepVM, isSignedIn: false, playerName: "Devon")
            }
            let expectedTotals = stepVM.runningTotals(upTo: 5)
            let expectedTotalsLine = DailyGameCopy12619.stepRunningTotalsLine(
                yourTotal: expectedTotals.yourTotal,
                pureLuckTotal: expectedTotals.pureLuckTotal
            )
            try Self.renderAndVerifyOCR(
                stepView,
                fileName: "first-run-after-easy-390-light.png",
                width: 390,
                height: 760,
                dynamicType: .large,
                outDir: outDir,
                expected: [
                    expectedTotalsLine,
                    "On to Medium",
                    "Easy",
                    "5 of 15"
                ],
                expectedAccessibility: ["Easy: 2 of 5. 10 cards to go."],
                forbidden: ["Your 15 cards", "Step by step"]
            )
            try Self.renderAndVerifyOCR(
                stepView,
                fileName: "first-run-after-easy-390-ax5-light.png",
                width: 390,
                height: 1500,
                dynamicType: .accessibility5,
                outDir: outDir,
                expected: ["Easy: 2 of 5. 10 cards to go.", expectedTotalsLine, "On to Medium"],
                forbidden: ["Your 15 cards", "Step by step"]
            )
        }

        // 2. Daily result signed out (real synced solo board carries Devon's row)
        do {
            let suiteName = "FirstRun14966.SignedOut.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suiteName)!
            defaults.removePersistentDomain(forName: suiteName)
            defer { defaults.removePersistentDomain(forName: suiteName) }

            let store = DailyGameGroupStore12619(defaults: defaults)
            store.saveBoardName("Devon")
            store.saveKeptGroupCode("solo9001")
            store.recordSubmitted(groupCode: "solo9001", dayPT: "2026-12-07", nickname: "Devon")
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in soloPublicBoard })
            await pubVM.load(day: "2026-12-07", page: 1, entryId: 901)

            let vm = DailyGameViewModel12619(runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished, backTomorrowChoice: .yes, postResultAsk: .done)

            let groupVM = DailyGameGroupBoardViewModel12619(
                loader: { _, _ in syncedSoloGroupBoard },
                submitter: { _, _ in syncedSoloGroupBoard }
            )
            await groupVM.load(groupCode: "solo9001", day: "2026-12-07")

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
            let expectedFinishedLine = DailyGameCopy12619.finishedTotalsSummaryLine(
                yourTotal: devonPoints,
                pureLuckTotal: pureLuckPoints,
                maxPoints: vm.maxPossiblePoints
            )
            try Self.renderAndVerifyOCR(
                view,
                fileName: "first-run-result-signedout-390-light.png",
                width: 390,
                height: 2550,
                dynamicType: .large,
                outDir: outDir,
                expected: [
                    expectedFinishedLine,
                    "Your score is on today's board.",
                    "Devon",
                    "You",
                    "More to play",
                    "The Rodeo",
                    "Stay within 20 points and keep going.",
                    "Showdown",
                    "Ten cards, one phone. Closest wins.",
                    "Every card was a live number",
                    "See what is moving today",
                    "Add today's answers to your profile. Free.",
                    "Sign in",
                    "Your 15 cards",
                    "Show all 15",
                ],
                forbidden: ["Make Bain Luck yours", "Discover", "teams", "Sign in to play. Free."]
            )
            try Self.renderAndVerifyOCR(
                view,
                fileName: "first-run-result-signedout-390-ax5-light.png",
                width: 390,
                height: 6200,
                dynamicType: .accessibility5,
                outDir: outDir,
                expected: [
                    expectedFinishedLine,
                    "Your score is on today's board.",
                    "More to play",
                    "Add today's answers",
                    "Sign in",
                ],
                forbidden: ["Make Bain Luck yours", "Sign in to play. Free."]
            )
        }

        // 3. Daily result signed in (real synced solo board carries Devon's row, no sign-in ask)
        do {
            let suiteName = "FirstRun14966.SignedIn.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suiteName)!
            defaults.removePersistentDomain(forName: suiteName)
            defer { defaults.removePersistentDomain(forName: suiteName) }

            let store = DailyGameGroupStore12619(defaults: defaults)
            store.saveBoardName("Devon")
            store.saveKeptGroupCode("solo9001")
            store.recordSubmitted(groupCode: "solo9001", dayPT: "2026-12-07", nickname: "Devon")
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in soloPublicBoard })
            await pubVM.load(day: "2026-12-07", page: 1, entryId: 901)

            let vm = DailyGameViewModel12619(runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished, backTomorrowChoice: .yes, postResultAsk: .done)

            let groupVM = DailyGameGroupBoardViewModel12619(
                loader: { _, _ in syncedSoloGroupBoard },
                submitter: { _, _ in syncedSoloGroupBoard }
            )
            await groupVM.load(groupCode: "solo9001", day: "2026-12-07")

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
            let expectedFinishedLineIn = DailyGameCopy12619.finishedTotalsSummaryLine(
                yourTotal: devonPoints,
                pureLuckTotal: pureLuckPoints,
                maxPoints: vm.maxPossiblePoints
            )
            try Self.renderAndVerifyOCR(
                view,
                fileName: "first-run-result-signedin-390-light.png",
                width: 390,
                height: 2550,
                dynamicType: .large,
                outDir: outDir,
                expected: [
                    expectedFinishedLineIn,
                    "Your score is on today's board.",
                    "Devon",
                    "More to play",
                    "The Rodeo",
                    "Showdown",
                    "Every card was a live number",
                    "Your 15 cards",
                    "Show all 15",
                ],
                forbidden: ["Sign in to play", "Add today's answers", "Make Bain Luck yours"]
            )
            try Self.renderAndVerifyOCR(
                view,
                fileName: "first-run-result-signedin-390-ax5-light.png",
                width: 390,
                height: 5800,
                dynamicType: .accessibility5,
                outDir: outDir,
                expected: ["Your score is on today's board.", "More to play", "Rodeo", "Showdown"],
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
                height: 2700,
                dynamicType: .large,
                outDir: outDir,
                expected: [
                    "See how you and Maya did.",
                    "Maya",
                    "sent the link",
                    "Devon (You)",
                    "More to play",
                    "Every card was a live number",
                    "Add today's answers to your profile. Free.",
                ],
                forbidden: ["Make Bain Luck yours", "Sign in to play. Free."]
            )
            try Self.renderAndVerifyOCR(
                view,
                fileName: "first-run-result-invite-390-ax5-light.png",
                width: 390,
                height: 6200,
                dynamicType: .accessibility5,
                outDir: outDir,
                expected: ["See how you and Maya did.", "Maya", "Devon", "More to play"],
                forbidden: ["Make Bain Luck yours"]
            )
        }
    }

    func testSoloBoardContextLineRequiresPlayersOwnRowOnLoadedBoard() async throws {
        let edition = try Self.makeFinishedEdition()
        let answers: [Int?] = [0, 1, 0, 0, 1, 1, 0, 2, 0, 1, 64, 38, 70, 77, 81]
        let suiteName = "FirstRun14966.SoloGate.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let store = DailyGameGroupStore12619(defaults: defaults)
        store.saveBoardName("Devon")
        store.saveKeptGroupCode("solo9002")

        let vm = DailyGameViewModel12619(runClockLoop: false)
        vm.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished, backTomorrowChoice: .yes, postResultAsk: .done)
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
            DailyGamePublicBoardResponse12619(
                day: "2026-12-07",
                editionCode: "4M",
                totalCount: 1,
                page: 1,
                pageSize: 20,
                totalPages: 1,
                entries: [],
                me: nil
            )
        })

        // 1. Empty board without player's row -> line is absent
        let emptyBoard = DailyGameGroupBoardResponse12619(day: "2026-12-07", editionCode: "4M", groupCode: "solo9002", entries: [])
        let emptyGroupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in emptyBoard }, submitter: { _, _ in emptyBoard })
        await emptyGroupVM.load(groupCode: "solo9002", day: "2026-12-07")
        let emptyView = NavigationStack {
            DailyGameView12619(vm: vm, isSignedIn: false, playerName: "Devon", groupBoardVM: emptyGroupVM, groupStore: store, publicBoardVM: pubVM)
        }
        try Self.renderAndVerifyOCR(
            emptyView,
            fileName: "first-run-solo-empty-guard-390.png",
            width: 390,
            height: 1900,
            dynamicType: .large,
            outDir: nil,
            expected: [
                "No scores on this group board yet.",
                "Kept on this phone for now",
                "Numbers as of Mon Dec 7, 6:00 AM PT",
            ],
            forbidden: ["Your score is on today's board."]
        )

        // 2. Loaded board with Devon's row -> both the solo line and Devon's row appear, and "Kept on this phone for now" never prints
        let syncedBoard = DailyGameGroupBoardResponse12619(
            day: "2026-12-07",
            editionCode: "4M",
            groupCode: "solo9002",
            entries: [DailyGameGroupBoardEntry12619(entryId: 901, nickname: "Devon", points: vm.totalPoints, totalTimeSeconds: 45)]
        )
        let syncedGroupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in syncedBoard }, submitter: { _, _ in syncedBoard })
        await syncedGroupVM.load(groupCode: "solo9002", day: "2026-12-07")
        let syncedView = NavigationStack {
            DailyGameView12619(vm: vm, isSignedIn: false, playerName: "Devon", groupBoardVM: syncedGroupVM, groupStore: store, publicBoardVM: pubVM)
        }
        try Self.renderAndVerifyOCR(
            syncedView,
            fileName: "first-run-solo-present-guard-390.png",
            width: 390,
            height: 1950,
            dynamicType: .large,
            outDir: nil,
            expected: [
                "Your score is on today's board.",
                "Devon",
                "Numbers as of Mon Dec 7, 6:00 AM PT",
            ],
            forbidden: ["Kept on this phone for now"]
        )
    }

    func testFinisherCanRetryALikedCardWhoseVoteFailed() async throws {
        let suite = "firstDailyLikedCard.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        var attempts = 0
        let controller = DailyGameCardRatingController15018(store: .init(defaults: defaults)) { request in
            attempts += 1
            if attempts == 1 { throw URLError(.notConnectedToInternet) }
            return .init(status: "recorded", day: request.day, cardId: request.cardId,
                         target: request.target, vote: request.vote.rawValue)
        }
        let edition = try Self.makeFinishedEdition()
        let vm = DailyGameViewModel12619(runClockLoop: false)
        vm.seedForTesting(edition, startAtIndex: 14, answers: Array(repeating: 0, count: 15), phase: .finished)
        let day = edition.day
        let cardID = edition.pack.cards[0].id
        await DailyGameView12619.handleLikedCardTap(vm: vm, cardRatingController: controller, day: day, cardId: cardID)?.value
        XCTAssertFalse(vm.likedCardIds.contains(cardID))
        XCTAssertEqual(controller.errorMessage(forDay: day, cardId: cardID), DailyGameCopy12619.cardRatingNotSaved)
        await DailyGameView12619.handleLikedCardTap(vm: vm, cardRatingController: controller, day: day, cardId: cardID)?.value
        XCTAssertTrue(vm.likedCardIds.contains(cardID))
        XCTAssertEqual(controller.vote(forDay: day, cardId: cardID), .up)
    }

    func testLikedCardTapSendsOneUpVoteAndSecondTapChangesLookOnly() async throws {
        let suiteName = "FirstRun14966.LikedCardVote.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var sentRequests: [DailyGameCardRatingRequest15018] = []
        let store = DailyGameCardRatingStore15018(defaults: defaults)
        let controller = DailyGameCardRatingController15018(store: store) { req in
            sentRequests.append(req)
            return DailyGameCardRatingResponse15018(
                status: "recorded",
                day: req.day,
                cardId: req.cardId,
                target: req.target,
                vote: req.vote.rawValue
            )
        }

        let edition = try Self.makeFinishedEdition()
        let answers: [Int?] = [0, 1, 0, 0, 1, 1, 0, 2, 0, 1, 64, 38, 70, 77, 81]
        let vm = DailyGameViewModel12619(runClockLoop: false)
        vm.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished)

        // First tap selects card and sends one `.up` vote through `DailyGameCardRatingController15018`.
        let firstTask = DailyGameView12619.handleLikedCardTap(
            vm: vm,
            cardRatingController: controller,
            day: edition.day,
            cardId: "e1"
        )
        await firstTask?.value

        XCTAssertTrue(vm.likedCardIds.contains("e1"))
        XCTAssertEqual(sentRequests.count, 1)
        XCTAssertEqual(sentRequests.first?.day, "2026-12-07")
        XCTAssertEqual(sentRequests.first?.cardId, "e1")
        XCTAssertEqual(sentRequests.first?.target, "card")
        XCTAssertEqual(sentRequests.first?.vote, .up)
        XCTAssertEqual(controller.vote(forDay: "2026-12-07", cardId: "e1"), .up)

        // Second tap toggles visual state only; sends no second request.
        let secondTask = DailyGameView12619.handleLikedCardTap(
            vm: vm,
            cardRatingController: controller,
            day: edition.day,
            cardId: "e1"
        )
        XCTAssertNil(secondTask)
        XCTAssertFalse(vm.likedCardIds.contains("e1"))
        XCTAssertEqual(sentRequests.count, 1)
        XCTAssertEqual(controller.vote(forDay: "2026-12-07", cardId: "e1"), .up)
    }

    func testReturningToPlayUsesTheNewMarketExamplesWhenAvailable() async {
        let store = PlayDoorExamplesStore14966()
        let previous = ["A", "B", "C"].map { GuessFirstScreenExample14966(percent: 20, clause: $0) }
        let fresh = ["D", "E", "F"].map { GuessFirstScreenExample14966(percent: 40, clause: $0) }
        await store.prefetch { previous }
        XCTAssertEqual(store.examples, previous)
        // The same store receives the app's next foreground prefetch.
        await store.prefetch { fresh }
        XCTAssertEqual(store.examples, fresh)
    }

    func testFailedOrEmptyPrefetchKeepsFreshExamplesAndExpiresAtTenMinutesOrPacificMidnight() async throws {
        var now = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-09T19:00:00Z"))
        let store = PlayDoorExamplesStore14966(nowProvider: { now })
        let good = ["A", "B", "C"].map { GuessFirstScreenExample14966(percent: 25, clause: $0) }
        await store.prefetch { good }
        XCTAssertEqual(store.examples, good)

        // A transient error or empty response within the freshness window must not wipe or re-stamp good examples.
        now = now.addingTimeInterval(300)
        await store.prefetch { throw URLError(.notConnectedToInternet) }
        XCTAssertEqual(store.examples, good)
        await store.prefetch { [] }
        XCTAssertEqual(store.examples, good)

        // Expiry still counts from the last good fetch, not the failed retry.
        now = now.addingTimeInterval(301)
        XCTAssertTrue(store.examples.isEmpty)

        // A Pacific midnight crossing expires the cache even within 10 minutes.
        now = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-10T07:58:00Z")) // 11:58 PM PT
        await store.prefetch { good }
        XCTAssertEqual(store.examples, good)
        now = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-10T08:01:00Z")) // 12:01 AM PT
        XCTAssertTrue(store.examples.isEmpty)
    }

    func testLateExamplesPrefetchDoesNotShiftCurrentAppearanceButNextAppearanceShowsSentence() async throws {
        let store = PlayDoorExamplesStore14966()
        let firstAppearance = NavigationStack {
            PlayDoorView14973(
                isPlayedToday: false,
                isSignedIn: false,
                examplesStore: store,
                dailyDestination: { Text("Daily") },
                rodeoDestination: { Text("Rodeo") },
                showdownDestination: { Text("Showdown") }
            )
        }
        let (host1, window1) = try Self.mountWindow(firstAppearance, width: 390, height: 844, dynamicType: .large)
        defer {
            window1.isHidden = true
            window1.rootViewController = nil
        }

        let firstTextBefore = try Self.ocrJoined(window: window1, height: 844)
        XCTAssertFalse(firstTextBefore.localizedCaseInsensitiveContains("Harbor City Comets"), "Frame 1 began without examples: \(firstTextBefore)")

        // Prefetch finishes AFTER frame 1 of the first appearance
        await store.prefetch {
            [
                GuessFirstScreenExample14966(percent: 12, clause: "the Harbor City Comets win the North Cup", emoji: "🏒"),
                GuessFirstScreenExample14966(percent: 41, clause: "Orion Seven reaches Mars orbit in 2028", emoji: "🚀"),
                GuessFirstScreenExample14966(percent: 63, clause: "Cedar Valley wins Best Picture", emoji: "🎬")
            ]
        }
        for _ in 0..<8 {
            host1.view.setNeedsLayout()
            host1.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }
        let firstTextAfter = try Self.ocrJoined(window: window1, height: 844)
        XCTAssertFalse(firstTextAfter.localizedCaseInsensitiveContains("Harbor City Comets"), "Late loader must not shift already-drawn appearance: \(firstTextAfter)")

        // The next appearance begins with examples already in hand before frame 1
        let secondAppearance = NavigationStack {
            PlayDoorView14973(
                isPlayedToday: false,
                isSignedIn: false,
                examplesStore: store,
                dailyDestination: { Text("Daily") },
                rodeoDestination: { Text("Rodeo") },
                showdownDestination: { Text("Showdown") }
            )
        }
        let (host2, window2) = try Self.mountWindow(secondAppearance, width: 390, height: 920, dynamicType: .large)
        defer {
            window2.isHidden = true
            window2.rootViewController = nil
        }
        host2.view.layoutIfNeeded()
        let secondText = try Self.ocrJoined(window: window2, height: 920)
        XCTAssertTrue(secondText.localizedCaseInsensitiveContains("Harbor City Comets"), "Next appearance must show examples from frame 1: \(secondText)")
    }

    func testMarksBetweenStepsAndLikedCardsContractsIncludingHard() throws {
        let edition = try Self.makeFinishedEdition()
        let answers: [Int?] = [
            0, 0, 1, 1, 1, // Easy: c0 right (24<50->tap0), c1 missed (tap0 vs B 62%), etc.
            1, 0, 2, 0, 1,
            64, 15, 70, 77, 81 // Hard: h1=64 (exact->20pts->right), h2=15 vs 38 (miss 23 -> 0pts < 10 -> missed)
        ]

        // 1. After Card 5 (stepComplete(0)): short headline, running totals, 1 button, no liked-cards
        let stepVM = DailyGameViewModel12619(runClockLoop: false)
        stepVM.seedForTesting(edition, startAtIndex: 4, answers: Array(answers.prefix(5)), phase: .stepComplete(0))
        let stepView = NavigationStack { DailyGameView12619(vm: stepVM, isSignedIn: false) }
        let (stepHost, stepWin) = try Self.mountWindow(stepView, width: 390, height: 844, dynamicType: .large)
        defer { stepWin.isHidden = true; stepWin.rootViewController = nil }

        let continueBtn = try XCTUnwrap(Self.waitForElement(identifiedBy: "dailyGame12619.stepComplete.continue", matchingButtonLabel: "On to Medium", in: stepHost))
        XCTAssertTrue(continueBtn.accessibilityTraits.contains(.button))
        XCTAssertNil(Self.accessibilityElement(identifiedBy: "dailyGame12619.yourCardsPanel", in: stepHost))
        let mark1 = try XCTUnwrap(Self.waitForElement(identifiedBy: "dailyGame12619.progressMark.1", matchingButtonLabel: "Card 1: right", in: stepHost)
            ?? Self.accessibilityElementWithLabel("Card 1: right", in: stepHost))
        let mark2 = try XCTUnwrap(Self.accessibilityElement(identifiedBy: "dailyGame12619.progressMark.2", matchingButtonLabel: "Card 2: missed", in: stepHost)
            ?? Self.accessibilityElementWithLabel("Card 2: missed", in: stepHost))
        XCTAssertEqual(mark1.accessibilityLabel, "Card 1: right")
        XCTAssertEqual(mark2.accessibilityLabel, "Card 2: missed")

        // 2. Playing Hard Card 13 (index 12) after h1 (right) & h2 (missed)
        let hardVM = DailyGameViewModel12619(runClockLoop: false)
        hardVM.seedForTesting(edition, startAtIndex: 12, answers: Array(answers.prefix(12)), phase: .playingCard, betCheckCompletedOnDevice: true)
        let hardView = NavigationStack { DailyGameView12619(vm: hardVM, isSignedIn: false) }
        let (hardHost, hardWin) = try Self.mountWindow(hardView, width: 390, height: 844, dynamicType: .large)
        defer { hardWin.isHidden = true; hardWin.rootViewController = nil }
        let mark11 = try XCTUnwrap(Self.waitForElement(identifiedBy: "dailyGame12619.progressMark.11", in: hardHost)
            ?? Self.accessibilityElementWithLabel("Card 11: right", in: hardHost))
        let mark12 = try XCTUnwrap(Self.accessibilityElement(identifiedBy: "dailyGame12619.progressMark.12", in: hardHost)
            ?? Self.accessibilityElementWithLabel("Card 12: missed", in: hardHost))
        XCTAssertEqual(mark11.accessibilityLabel, "Card 11: right")
        XCTAssertEqual(mark12.accessibilityLabel, "Card 12: missed")
        XCTAssertTrue(DailyGameScoring12619.isCardMarkRight(edition.pack.cards[10], guess: 64))
        XCTAssertFalse(DailyGameScoring12619.isCardMarkRight(edition.pack.cards[11], guess: 15))
    }

    // MARK: - Helpers

    private static func renderOutDir() -> URL? {
        let env = ProcessInfo.processInfo.environment
        guard let raw = env["TEST_RUNNER_BL_SAVE_14966_RENDERS_DIR"] ?? env["BL_SAVE_14966_RENDERS_DIR"],
              !raw.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: raw)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private static func firstScrollView(in root: UIView) -> UIScrollView? {
        if let sv = root as? UIScrollView { return sv }
        for sub in root.subviews {
            if let found = firstScrollView(in: sub) { return found }
        }
        return nil
    }

    private static func ocrJoined(window: UIWindow, height: CGFloat) throws -> String {
        _ = height
        return DailyGameAXTreeCall227.text(in: window, separator: " ")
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

    private static func subtitleTextKitLines(width: CGFloat) -> [String] {
        let traits = UITraitCollection(preferredContentSizeCategory: .large)
        let font = UIFont.preferredFont(forTextStyle: .body, compatibleWith: traits)
        let storage = NSTextStorage(
            string: PlayDoorCopy14973.subtitle,
            attributes: [.font: font]
        )
        let container = NSTextContainer(size: CGSize(width: width, height: .greatestFiniteMagnitude))
        container.lineFragmentPadding = 0
        let layoutManager = NSLayoutManager()
        layoutManager.addTextContainer(container)
        storage.addLayoutManager(layoutManager)
        let fullGlyphRange = layoutManager.glyphRange(for: container)
        var lines: [String] = []
        let nsText = PlayDoorCopy14973.subtitle as NSString
        layoutManager.enumerateLineFragments(forGlyphRange: fullGlyphRange) { _, _, _, glyphRange, _ in
            let charRange = layoutManager.characterRange(forGlyphRange: glyphRange, actualGlyphRange: nil)
            let line = nsText.substring(with: charRange).trimmingCharacters(in: .whitespacesAndNewlines)
            if !line.isEmpty {
                lines.append(line)
            }
        }
        return lines
    }

    private static func renderAndVerifyOCR<V: View>(
        _ view: V,
        fileName: String,
        width: CGFloat,
        height: CGFloat,
        dynamicType: DynamicTypeSize,
        outDir: URL?,
        expected: [String],
        expectedAccessibility: [String] = [],
        forbidden: [String]
    ) throws {
        let windowHeight = min(height, 2200)
        let (host, window) = try mountWindow(view, width: width, height: windowHeight, dynamicType: dynamicType)
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        let axJoined = expectedAccessibility.isEmpty ? "" : accessibilityText(in: host)

        let fmt = UIGraphicsImageRendererFormat(for: UITraitCollection(traitsFrom: [
            UITraitCollection(displayScale: 2.0),
            UITraitCollection(userInterfaceStyle: .light)
        ]))
        fmt.opaque = true

        let image: UIImage
        var axLines: [String] = []
        var axSeen = Set<String>()
        func appendAXStrings() {
            for s in DailyGameAXTreeCall227.strings(in: host) where axSeen.insert(s).inserted {
                axLines.append(s)
            }
        }
        appendAXStrings()
        if let sv = firstScrollView(in: host.view), sv.contentSize.height > sv.bounds.height + 10 {
            let topInset = sv.adjustedContentInset.top
            let startY = -topInset
            let maxOffset = max(startY, sv.contentSize.height + sv.adjustedContentInset.bottom - sv.bounds.height)
            let cappedMaxOffset = min(maxOffset, startY + 5500)
            var slices: [(CGFloat, UIImage)] = []
            var y = startY
            let overlap: CGFloat = max(140, topInset + 80)
            let cropTopPt: CGFloat = max(110, topInset + 20)
            while true {
                let clampedY = min(y, cappedMaxOffset)
                sv.setContentOffset(CGPoint(x: 0, y: clampedY), animated: false)
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(0.03))
                appendAXStrings()
                let slice = UIGraphicsImageRenderer(bounds: window.bounds, format: fmt).image { ctx in
                    UIColor.white.setFill()
                    ctx.fill(window.bounds)
                    if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) {
                        window.layer.render(in: ctx.cgContext)
                    }
                }
                slices.append((clampedY - startY, slice))
                if clampedY >= cappedMaxOffset - 0.5 { break }
                y += max(300, windowHeight - overlap)
            }
            let stitchFmt = UIGraphicsImageRendererFormat(for: UITraitCollection(traitsFrom: [
                UITraitCollection(displayScale: 1.5),
                UITraitCollection(userInterfaceStyle: .light)
            ]))
            stitchFmt.opaque = true
            let fullSize = CGSize(width: width, height: (slices.last?.0 ?? 0) + windowHeight)
            image = UIGraphicsImageRenderer(size: fullSize, format: stitchFmt).image { ctx in
                UIColor.white.setFill()
                ctx.fill(CGRect(origin: .zero, size: fullSize))
                for (index, pair) in slices.enumerated() {
                    let (relOffsetY, slice) = pair
                    if index == 0 {
                        slice.draw(in: CGRect(x: 0, y: 0, width: width, height: windowHeight))
                    } else if let cgSlice = slice.cgImage {
                        let scale = slice.scale
                        let cropRectPx = CGRect(
                            x: 0,
                            y: cropTopPt * scale,
                            width: CGFloat(cgSlice.width),
                            height: CGFloat(cgSlice.height) - cropTopPt * scale
                        )
                        if let cropped = cgSlice.cropping(to: cropRectPx) {
                            UIImage(cgImage: cropped, scale: scale, orientation: .up).draw(
                                in: CGRect(x: 0, y: relOffsetY + cropTopPt, width: width, height: windowHeight - cropTopPt)
                            )
                        }
                    }
                }
            }
        } else {
            let single = UIGraphicsImageRenderer(bounds: window.bounds, format: fmt).image { ctx in
                UIColor.white.setFill()
                ctx.fill(window.bounds)
                if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) {
                    window.layer.render(in: ctx.cgContext)
                }
            }
            image = single
        }
        if let outDir, let data = image.pngData() {
            try data.write(to: outDir.appendingPathComponent(fileName))
        }
        let joined = axLines.joined(separator: " ")

        for token in expected {
            XCTAssertTrue(joined.localizedCaseInsensitiveContains(token), "Missing '\(token)' in \(fileName): \(joined)")
        }
        for token in expectedAccessibility {
            XCTAssertTrue(axJoined.localizedCaseInsensitiveContains(token), "Missing accessibility '\(token)' in \(fileName): \(axJoined)")
        }
        for bad in forbidden {
            XCTAssertFalse(joined.localizedCaseInsensitiveContains(bad), "Unexpected '\(bad)' in \(fileName): \(joined)")
        }
        let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(
            in: image,
            ignoring: [
                "The world thinks there's...",
                "The world thinks there's…",
            ]
        )
        XCTAssertTrue(ellipses.isEmpty, "Truncation in \(fileName): \(ellipses)")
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
