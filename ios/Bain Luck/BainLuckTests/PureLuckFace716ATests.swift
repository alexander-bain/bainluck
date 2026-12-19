import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#elseif canImport(AppKit)
import AppKit
#endif
import XCTest
@testable import Bain_Luck

@MainActor
final class PureLuckFace716ATests: XCTestCase {

    #if canImport(UIKit)
    override class func setUp() { super.setUp(); setAutomation(true) }
    override class func tearDown() { setAutomation(false); super.tearDown() }

    private static func setAutomation(_ enabled: Bool) {
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let symbol = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Int32) -> Void
        unsafeBitCast(symbol, to: SetEnabled.self)(enabled ? 1 : 0)
    }

    private func exportDir() -> URL? {
        guard let raw = ProcessInfo.processInfo.environment["BUILDER_C_EXPORT_15177_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_BUILDER_C_EXPORT_15177_DIR"],
              !raw.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: raw, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func accessibilityChildren(of root: NSObject) -> [NSObject] {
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

    private func collectAccessibilityLabels(in root: NSObject) -> [String] {
        var labels: [String] = []
        var seenLabels = Set<String>()
        var queue: [NSObject] = [root]
        var visited = Set<ObjectIdentifier>([ObjectIdentifier(root)])
        while !queue.isEmpty {
            let current = queue.removeFirst()
            if let label = current.accessibilityLabel, !label.isEmpty, seenLabels.insert(label).inserted {
                labels.append(label)
            }
            for child in accessibilityChildren(of: current) {
                if visited.insert(ObjectIdentifier(child)).inserted {
                    queue.append(child)
                }
            }
        }
        return labels
    }

    private func accessibilityElement(
        in root: NSObject,
        matchingLabel label: String
    ) -> NSObject? {
        var queue: [NSObject] = [root]
        var visited = Set<ObjectIdentifier>([ObjectIdentifier(root)])
        while !queue.isEmpty {
            let current = queue.removeFirst()
            if current.accessibilityLabel == label {
                return current
            }
            for child in accessibilityChildren(of: current) {
                if visited.insert(ObjectIdentifier(child)).inserted {
                    queue.append(child)
                }
            }
        }
        return nil
    }

    private func renderAndCapture<V: View>(
        _ view: V,
        fileName: String? = nil,
        dynamicType: DynamicTypeSize = .large,
        width: CGFloat = 390,
        height: CGFloat = 920
    ) throws -> (image: UIImage, axLabels: [String], host: UIViewController, cleanup: () -> Void) {
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let wrapped = view
            .frame(width: width, height: height, alignment: .top)
            .background(Color.white)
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

        host.view.frame = bounds
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
            _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
        _ = try XCTUnwrap(image.cgImage)

        if let fileName, let dir = exportDir(), let data = image.pngData() {
            try data.write(to: dir.appendingPathComponent(fileName))
        }

        var labels = DailyGameAXTreeCall227.strings(in: host)
        for label in collectAccessibilityLabels(in: host) where !labels.contains(label) {
            labels.append(label)
        }

        let cleanup = {
            window.isHidden = true
            window.rootViewController = nil
        }
        return (image, labels, host, cleanup)
    }
    #endif

    private func makeEdition() throws -> DailyGameEdition12619 {
        // Card 0 (`r1`): side card, answer = 18 -> winning option index is 0 (`Below 50%`); `coinTaps[0] = 0` so Pure Luck gets it right.
        // Card 1 (`r2`): versus card, option 0 has 66%, option 1 has 29% -> winning option index is 0; `coinTaps[1] = 1` so Pure Luck misses.
        let json = """
        {
          "day": "2026-12-04",
          "today_day": "2026-12-04",
          "is_today": true,
          "edition_code": "7Q",
          "frozen_at": "2026-12-04T14:00:00Z",
          "pack": {
            "id": "2026-12-04",
            "code": "7Q",
            "asOf": "Fri Dec 4, 6:00 AM PT",
            "perRound": 5,
            "steps": [
              {"name": "Easy", "how": "Above or below 50%? Which is more likely? One tap each."},
              {"name": "Medium", "how": "Pick one of four."},
              {"name": "Hard", "how": "Slide to the number. Closest wins."}
            ],
            "coinTaps": [0, 1, 0, 0, 1, 1, 0, 2, 2, 3, null, null, null, null, null],
            "topics": ["Odd stuff", "Sports", "Stars"],
            "cards": [
              {"id":"r1","kind":"side","flavor":"side","ours":false,"topic":"Odd stuff","emoji":"🌌","extras":["❄️","🧭"],"prompt":"Green aurora visible from downtown Portland tonight","short":"Portland aurora","context":"Solar kp forecast is modest tonight.","answer":18},
              {"id":"r2","kind":"versus","flavor":"versus","ours":true,"topic":"Odd stuff","emoji":"☄️","prompt":"Which is more likely?","short":"Comet vs trench dive","context":"Viewing window vs vessel schedule.","options":[{"label":"Comet seen without binoculars","short":"Comet","emoji":"🔭","percent":66},{"label":"Research sub reaches 10km","short":"Sub dive","emoji":"🌊","percent":29}]},
              {"id":"r3","kind":"side","flavor":"side","ours":false,"topic":"Stars","emoji":"🏛️","extras":["🖼️","🎟️"],"prompt":"Civic art wing opens on schedule in October","short":"Art wing opens","context":"Structural inspection completed.","answer":72},
              {"id":"r4","kind":"versus","flavor":"versus","ours":true,"topic":"Sports","emoji":"⛴️","prompt":"Which happens sooner?","short":"Ferry vs rail line","context":"Municipal transit milestones.","options":[{"label":"Electric harbor ferry launches","short":"Ferry","emoji":"⚡","percent":34},{"label":"Mountain tunnel rail opens","short":"Rail line","emoji":"🚆","percent":61}]},
              {"id":"r5","kind":"side","flavor":"side","ours":false,"topic":"Odd stuff","emoji":"🌉","extras":["🎨","🌤️"],"prompt":"North span repaint finishes ahead of winter","short":"Bridge repaint","context":"Crew progress is halfway.","answer":41},
              {"id":"r6","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"⛳","extras":["🏌️","🏆"],"prompt":"Championship favorite finishes inside top five","short":"Top five finish","context":"Opening round tee times set.","answer":28,"options":[12,28,45,68]},
              {"id":"r7","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"🌋","extras":["🛰️","🪨"],"prompt":"Seismic swarm stays below magnitude four","short":"Calm week","context":"Historical vent monitoring.","answer":54,"options":[8,19,39,54]},
              {"id":"r8","kind":"leader","flavor":"leader","ours":false,"topic":"Stars","emoji":"📚","prompt":"Pick the bestselling fiction imprint","short":"Book imprint","context":"Holiday pre-orders.","independent":false,"options":[{"label":"Oak Press","short":"Oak","emoji":"🌳","percent":44},{"label":"Pine House","short":"Pine","emoji":"🌲","percent":28},{"label":"Birch Books","short":"Birch","emoji":"🍃","percent":17},{"label":"Cedar Editions","short":"Cedar","emoji":"🪵","percent":11}]},
              {"id":"r9","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"🧪","extras":["🔬","⚗️"],"prompt":"Battery pilot passes thousand-cycle target","short":"Cell test","context":"Bench trials mid-run.","answer":14,"options":[14,33,52,76]},
              {"id":"r10","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"⛷️","extras":["🏔️","🌨️"],"prompt":"Summit bowl opens by next weekend","short":"Bowl open","context":"Snowmaking overnight.","answer":48,"options":[16,29,48,63]},
              {"id":"r11","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏹","extras":["🎯","🥇"],"prompt":"Top seed holds overall cup lead through Friday","short":"Seed holds lead","context":"Two stages remaining.","answer":58,"roastHigh":"Way overconfident on the leader.","roastLow":"Underrating a clean lead."},
              {"id":"r12","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"🚲","extras":["🛣️","🌱"],"prompt":"Bike-share trips top 500k next month","short":"Bike-share goal","context":"Mild autumn weather.","answer":44,"roastHigh":"Hard to hit in rainy weeks.","roastLow":"Ridership already beats last year."},
              {"id":"r13","kind":"chance","flavor":"straight","ours":false,"topic":"Stars","emoji":"🎻","extras":["🎼","🏛️"],"prompt":"Symphony hall sells out opening night","short":"Opening night","context":"Single-ticket sales start Monday.","answer":67,"roastHigh":"Nearly full before doors open.","roastLow":"Suburban subscriptions lag a bit."},
              {"id":"r14","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏄","extras":["🌊","☀️"],"prompt":"Break reaches 20 feet during swell alert","short":"Big swell","context":"Buoy readings climbing.","answer":73,"roastHigh":"Expecting a record wall of water.","roastLow":"Far calmer than the forecast."},
              {"id":"r15","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"🪁","extras":["🌬️","🏖️"],"prompt":"Steady 18-knot breeze on festival Saturday","short":"Festival breeze","context":"Marine layer clearing at noon.","answer":49,"roastHigh":"Stronger winds than most years.","roastLow":"Calmer afternoon expected."}
            ]
          }
        }
        """
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(json.utf8))
    }

    private func makeIsolatedTracker() -> DailyGameReturnPing12619 {
        let suiteName = "PureLuckFace716ATests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
    }

    func testAllSixPosesFullAndHeadAssetsLabelsThresholdAndMinimumSizeClamp() throws {
        let expected: [(PureLuckPose716A, String)] = [
            (.idle, "Pure Luck"),
            (.picking, "Pure Luck, picking with its eyes shut"),
            (.right, "Pure Luck got it right"),
            (.wrong, "Pure Luck missed"),
            (.grumpy, "Pure Luck, grumpy that you beat it"),
            (.ooh, "Pure Luck, surprised it won"),
        ]
        XCTAssertEqual(PureLuckPose716A.allCases.count, expected.count)
        for (pose, expectedLabel) in expected {
            XCTAssertEqual(pose.accessibilityLabel, expectedLabel)
            XCTAssertEqual(PureLuckFaceView716A(pose: pose, size: 24).resolvedAssetName, pose.headAssetName)
            XCTAssertEqual(PureLuckFaceView716A(pose: pose, size: 40).resolvedAssetName, pose.headAssetName)
            XCTAssertEqual(PureLuckFaceView716A(pose: pose, size: 44).resolvedAssetName, pose.assetName)
            XCTAssertEqual(PureLuckFaceView716A(pose: pose, size: 48).resolvedAssetName, pose.assetName)
            #if canImport(UIKit)
            let full = try XCTUnwrap(UIImage(named: pose.assetName), "Missing full asset \(pose.assetName)")
            XCTAssertGreaterThan(full.size.width, 0)
            XCTAssertGreaterThan(full.size.height, 0)
            let head = try XCTUnwrap(UIImage(named: pose.headAssetName), "Missing head asset \(pose.headAssetName)")
            XCTAssertGreaterThan(head.size.width, 0)
            XCTAssertGreaterThan(head.size.height, 0)
            #elseif canImport(AppKit)
            let full = try XCTUnwrap(NSImage(named: pose.assetName), "Missing full asset \(pose.assetName)")
            XCTAssertGreaterThan(full.size.width, 0)
            XCTAssertGreaterThan(full.size.height, 0)
            let head = try XCTUnwrap(NSImage(named: pose.headAssetName), "Missing head asset \(pose.headAssetName)")
            XCTAssertGreaterThan(head.size.width, 0)
            XCTAssertGreaterThan(head.size.height, 0)
            #endif
        }

        XCTAssertEqual(PureLuckPose716A.finalResultPose(playerScore: 95, pureLuckScore: 60), .grumpy)
        XCTAssertEqual(PureLuckPose716A.finalResultPose(playerScore: 60, pureLuckScore: 95), .ooh)
        XCTAssertEqual(PureLuckPose716A.finalResultPose(playerScore: 80, pureLuckScore: 80), .idle)
        XCTAssertEqual(
            PureLuckPose716A.showdownFinalResultPose(playerCardsWon: 6, playerTotalMiss: 90, pureLuckCardsWon: 4, pureLuckTotalMiss: 120),
            .grumpy
        )
        XCTAssertEqual(
            PureLuckPose716A.showdownFinalResultPose(playerCardsWon: 4, playerTotalMiss: 120, pureLuckCardsWon: 6, pureLuckTotalMiss: 90),
            .ooh
        )
        XCTAssertEqual(
            PureLuckPose716A.showdownFinalResultPose(playerCardsWon: 5, playerTotalMiss: 100, pureLuckCardsWon: 5, pureLuckTotalMiss: 100),
            .idle
        )

        #if canImport(UIKit)
        var measuredBoxes: [CGSize] = []
        for pose in PureLuckPose716A.allCases {
            let (_, _, host, cleanup) = try renderAndCapture(
                PureLuckFaceView716A(pose: pose, size: 48),
                dynamicType: .large,
                width: 120,
                height: 120
            )
            defer { cleanup() }
            let el = try XCTUnwrap(accessibilityElement(in: host, matchingLabel: pose.accessibilityLabel))
            measuredBoxes.append(el.accessibilityFrame.size)
        }
        for box in measuredBoxes {
            XCTAssertEqual(box.width, measuredBoxes[0].width, accuracy: 0.5, "All 6 poses must share exact frame width")
            XCTAssertEqual(box.height, measuredBoxes[0].height, accuracy: 0.5, "All 6 poses must share exact frame height")
        }

        for dynamicType in [DynamicTypeSize.large, DynamicTypeSize.accessibility5] {
            for pose in PureLuckPose716A.allCases {
                let (_, _, host, cleanup) = try renderAndCapture(
                    PureLuckFaceView716A(pose: pose, size: 10),
                    dynamicType: dynamicType,
                    width: 120,
                    height: 120
                )
                defer { cleanup() }
                let el = try XCTUnwrap(
                    accessibilityElement(in: host, matchingLabel: pose.accessibilityLabel),
                    "Missing AX element for \(pose)"
                )
                XCTAssertGreaterThanOrEqual(el.accessibilityFrame.width, 21.5, "\(pose) width must stay >= 22pt")
                XCTAssertGreaterThanOrEqual(el.accessibilityFrame.height, 21.5, "\(pose) height must stay >= 22pt")
            }
        }
        #endif
    }

    func testNoCoinFlipDiceWheelOrGuessesAtRandomInDailyGameReaderCopy() {
        XCTAssertEqual(
            DailyGameCopy12619.pureLuckCard1Intro,
            "You're up against Pure Luck, which picks at random. Beat it."
        )
        XCTAssertEqual(RodeoCopy14973.sliderMidLabel, "50% even chance")

        let readerCopySamples: [String] = [
            DailyGameCopy12619.pureLuckCard1Intro,
            RodeoCopy14973.sliderMidLabel,
            DailyGameCopy12619.inPlayPureLuckLabel,
            DailyGameCopy12619.inPlayPureLuckScoreText(45),
            DailyGameCopy12619.coinCompareTitle,
            DailyGameCopy12619.coinSamePick,
            DailyGameCopy12619.cardByCardSummaryLine(playerBetter: 9, pureLuckBetter: 4, level: 2),
            DailyGameCopy12619.finishedTotalsSummaryLine(yourTotal: 110, pureLuckTotal: 80, maxPoints: 225),
            DailyGameCopy12619.finishedTotalsSummaryLine(yourTotal: 80, pureLuckTotal: 110, maxPoints: 225),
            DailyGameCopy12619.finishedTotalsSummaryLine(yourTotal: 80, pureLuckTotal: 80, maxPoints: 225),
            DailyGameCopy12619.stepRunningTotalsLine(yourTotal: 40, pureLuckTotal: 25),
            DailyGameCopy12619.stepRunningTotalsLine(yourTotal: 25, pureLuckTotal: 40),
            DailyGameCopy12619.stepRunningTotalsLine(yourTotal: 25, pureLuckTotal: 25),
        ] + PureLuckPose716A.allCases.map(\.accessibilityLabel)

        let forbidden = ["coin", "flip", "🪙", "dice", "wheel", "guesses at random"]
        for sample in readerCopySamples {
            let lower = sample.lowercased()
            for token in forbidden {
                XCTAssertFalse(lower.contains(token), "Forbidden token '\(token)' in Daily Game copy: \(sample)")
            }
        }
    }

    #if canImport(UIKit)
    func testExportsFourPureLuckStatesAndPublicBoardAt390ptLight() async throws {
        let edition = try makeEdition()
        let forbiddenTokens = ["coin", "flip", "🪙", "dice", "wheel", "guesses at random"]

        func assertNoForbiddenRenderedText(_ labels: [String], context: String) {
            for label in labels {
                let lower = label.lowercased()
                for token in forbiddenTokens {
                    XCTAssertFalse(lower.contains(token), "Found '\(token)' in \(context): \(label)")
                }
            }
        }

        // 1. Card 1 intro (`idle` face + "picks at random") + Card 2 in-play scoreboard (`.picking`)
        do {
            let vm = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 0, phase: .playingCard, secondsRemaining: 12)
            let (_, labels, _, cleanup) = try renderAndCapture(
                NavigationStack { DailyGameView12619(vm: vm) },
                fileName: "15177-1-intro-390.png",
                width: 390,
                height: 844
            )
            defer { cleanup() }
            XCTAssertTrue(labels.contains { $0.contains("picks at random") }, "Missing picks at random intro: \(labels)")
            XCTAssertTrue(labels.contains("Pure Luck"), "Missing .idle Pure Luck face: \(labels)")
            assertNoForbiddenRenderedText(labels, context: "card1-intro")
        }

        do {
            let vm = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 1, answers: [0], phase: .playingCard, secondsRemaining: 12)
            let (_, labels, _, cleanup) = try renderAndCapture(
                NavigationStack { DailyGameView12619(vm: vm) },
                width: 390,
                height: 844
            )
            defer { cleanup() }
            XCTAssertTrue(
                labels.contains { $0.contains("Pure Luck, picking with its eyes shut") },
                "Missing .picking Pure Luck face on card 2: \(labels)"
            )
            assertNoForbiddenRenderedText(labels, context: "card2-picking")
        }

        // 2 & 3. Reveal right (`r1`, coinTaps[0] = 0 matches winning answer 18 < 50) & Reveal wrong (`r2`, coinTaps[1] = 1 misses 66% option 0)
        do {
            let suiteName = "PureLuckFace716ATests.Reveal.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suiteName)!
            defaults.removePersistentDomain(forName: suiteName)
            defer { defaults.removePersistentDomain(forName: suiteName) }

            let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
            tracker.recordBetCheckAnswered()
            let vm = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
            await vm.load(restoreSavedCompletion: false)

            // Card 1 reveal -> Pure Luck got it right
            vm.selectTapOption(0)
            vm.lockInCurrentAnswer()
            do {
                let (_, labels, _, cleanup) = try renderAndCapture(
                    NavigationStack { DailyGameView12619(vm: vm) },
                    fileName: "15177-2-reveal-right-390.png",
                    width: 390,
                    height: 844
                )
                defer { cleanup() }
                XCTAssertTrue(labels.contains("Pure Luck got it right"), "Missing .right Pure Luck face on reveal right: \(labels)")
                XCTAssertTrue(labels.contains { $0.contains("Pure Luck picked") }, "Single-row card without choices must keep Pure Luck summary line: \(labels)")
                assertNoForbiddenRenderedText(labels, context: "reveal-right")
            }

            // Card 2 reveal -> Pure Luck missed (`r2` draws choice rows, so Pure Luck pick appears only in row chip, never repeated below)
            vm.advanceAfterReveal()
            vm.selectTapOption(0)
            vm.lockInCurrentAnswer()
            do {
                let (_, labels, _, cleanup) = try renderAndCapture(
                    NavigationStack { DailyGameView12619(vm: vm) },
                    fileName: "15177-3-reveal-wrong-390.png",
                    width: 390,
                    height: 844
                )
                defer { cleanup() }
                XCTAssertTrue(labels.contains { $0.contains("Pure Luck missed") }, "Missing .wrong Pure Luck face on reveal wrong: \(labels)")
                XCTAssertFalse(labels.contains { $0.contains("Pure Luck picked") }, "Choice-list reveal must not repeat Pure Luck pick below rows: \(labels)")
                assertNoForbiddenRenderedText(labels, context: "reveal-wrong")
            }
        }

        // 4. Finished results (Pure Luck wins -> `.right` + public board `.idle`; Player wins -> no glum `.wrong` face; Tie -> `.idle`)
        do {
            let suiteName = "PureLuckFace716ATests.Finished.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suiteName)!
            defaults.removePersistentDomain(forName: suiteName)
            defer { defaults.removePersistentDomain(forName: suiteName) }

            let emptyGroup = DailyGameGroupBoardResponse12619(day: "2026-12-04", editionCode: "7Q", groupCode: "plgrp", entries: [])
            let pubBoard = DailyGamePublicBoardResponse12619(
                day: "2026-12-04",
                editionCode: "7Q",
                totalCount: 3,
                page: 1,
                pageSize: 20,
                totalPages: 1,
                entries: [
                    DailyGamePublicBoardEntry12619(entryId: 1, rank: 1, nickname: "Sam", points: 140),
                    DailyGamePublicBoardEntry12619(entryId: 2, rank: 2, nickname: "Quinn", points: 110),
                    DailyGamePublicBoardEntry12619(entryId: 3, rank: 3, nickname: "Maya", points: 85),
                ],
                me: DailyGamePublicBoardEntry12619(entryId: 1, rank: 1, nickname: "Sam", points: 140),
                pureLuck: DailyGamePublicBoardPureLuck12619(rank: 2, points: 120)
            )
            let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in emptyGroup }, submitter: { _, _ in emptyGroup })
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubBoard })
            await pubVM.load(day: "2026-12-04", page: 1, entryId: 1)
            let store = DailyGameGroupStore12619(defaults: defaults)

            // 4a. Pure Luck wins (`15177-4-result-390.png`) -> 845: A `.ooh`
            let luckWinsVM = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
            let losingAnswers = [1, 1, 0, 0, 1, 0, 0, 3, 3, 0, 0, 0, 0, 0, 0]
            luckWinsVM.seedForTesting(edition, startAtIndex: 14, answers: losingAnswers, phase: .finished, postResultAsk: .challenge)
            XCTAssertGreaterThan(luckWinsVM.pureLuckTotalPoints, luckWinsVM.totalPoints)
            var luckWinsBeatY: CGFloat = 0
            do {
                let (_, labels, host, cleanup) = try renderAndCapture(
                    NavigationStack {
                        DailyGameView12619(
                            vm: luckWinsVM,
                            isSignedIn: true,
                            playerName: "Sam",
                            groupBoardVM: groupVM,
                            groupStore: store,
                            publicBoardVM: pubVM
                        )
                    },
                    fileName: "15177-4-result-390.png",
                    width: 390,
                    height: 1100
                )
                defer { cleanup() }
                XCTAssertTrue(labels.contains(PureLuckPose716A.ooh.accessibilityLabel), "Missing .ooh Pure Luck face when Pure Luck wins: \(labels)")
                XCTAssertFalse(labels.contains(PureLuckPose716A.grumpy.accessibilityLabel))
                assertNoForbiddenRenderedText(labels, context: "finished-pure-luck-wins")
                let faceEl = try XCTUnwrap(accessibilityElement(in: host, matchingLabel: PureLuckPose716A.ooh.accessibilityLabel))
                XCTAssertEqual(faceEl.accessibilityFrame.size.width, 48, accuracy: 0.5)
                XCTAssertEqual(faceEl.accessibilityFrame.size.height, 48, accuracy: 0.5)
                let nextHours = try XCTUnwrap(
                    accessibilityElement(in: host, matchingLabel: DailyGameCopy12619.hoursUntilNextDailyCards())
                )
                luckWinsBeatY = nextHours.accessibilityFrame.minY
            }

            // 4b. Player wins -> 845: A `.grumpy`, never `.ooh` / `.right` / `.wrong`, zero shift
            let playerWinsVM = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
            let winningAnswers = [0, 0, 1, 1, 0, 1, 3, 0, 0, 2, 58, 44, 67, 73, 49]
            playerWinsVM.seedForTesting(edition, startAtIndex: 14, answers: winningAnswers, phase: .finished, postResultAsk: .challenge)
            XCTAssertGreaterThan(playerWinsVM.totalPoints, playerWinsVM.pureLuckTotalPoints)
            var playerWinsBeatY: CGFloat = 0
            do {
                let (_, labels, host, cleanup) = try renderAndCapture(
                    NavigationStack {
                        DailyGameView12619(
                            vm: playerWinsVM,
                            isSignedIn: true,
                            playerName: "Sam",
                            groupBoardVM: groupVM,
                            groupStore: store,
                            publicBoardVM: pubVM
                        )
                    },
                    fileName: "404-daily-player-wins-390.png",
                    width: 390,
                    height: 600
                )
                defer { cleanup() }
                XCTAssertTrue(labels.contains(PureLuckPose716A.grumpy.accessibilityLabel), "Missing .grumpy face when player beats Pure Luck: \(labels)")
                XCTAssertFalse(labels.contains(PureLuckPose716A.wrong.accessibilityLabel))
                XCTAssertFalse(labels.contains(PureLuckPose716A.ooh.accessibilityLabel))
                assertNoForbiddenRenderedText(labels, context: "finished-player-wins")
                let faceEl = try XCTUnwrap(accessibilityElement(in: host, matchingLabel: PureLuckPose716A.grumpy.accessibilityLabel))
                XCTAssertEqual(faceEl.accessibilityFrame.size.width, 48, accuracy: 0.5)
                XCTAssertEqual(faceEl.accessibilityFrame.size.height, 48, accuracy: 0.5)
                let nextHours = try XCTUnwrap(
                    accessibilityElement(in: host, matchingLabel: DailyGameCopy12619.hoursUntilNextDailyCards())
                )
                playerWinsBeatY = nextHours.accessibilityFrame.minY
            }
            XCTAssertEqual(playerWinsBeatY, luckWinsBeatY, accuracy: 0.5, "Switching between .ooh and .grumpy must hold layout still (0 pt shift)")

            // 4c. Tie with Pure Luck -> `.idle` face (`"Pure Luck"`)
            let tieVM = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
            let tieAnswers = [0, 1, 0, 0, 1, 1, 0, 2, 2, 3, 50, 50, 50, 50, 50]
            tieVM.seedForTesting(edition, startAtIndex: 14, answers: tieAnswers, phase: .finished, postResultAsk: .challenge)
            XCTAssertEqual(tieVM.totalPoints, tieVM.pureLuckTotalPoints)
            do {
                let (_, labels, _, cleanup) = try renderAndCapture(
                    NavigationStack {
                        DailyGameView12619(
                            vm: tieVM,
                            isSignedIn: true,
                            playerName: "Sam",
                            groupBoardVM: groupVM,
                            groupStore: store,
                            publicBoardVM: pubVM
                        )
                    },
                    fileName: "404-daily-tie-390.png",
                    width: 390,
                    height: 600
                )
                defer { cleanup() }
                XCTAssertTrue(labels.contains("Pure Luck"), "Tie must show Pure Luck .idle face: \(labels)")
                XCTAssertFalse(labels.contains(PureLuckPose716A.grumpy.accessibilityLabel))
                XCTAssertFalse(labels.contains(PureLuckPose716A.ooh.accessibilityLabel))
                assertNoForbiddenRenderedText(labels, context: "finished-tie")
            }

            // Direct check of public board card at AX5 ensuring PureLuckFaceView716A is present.
            let (_, pbLabels, _, pbCleanup) = try renderAndCapture(
                DailyGamePublicBoardCard12619(vm: pubVM, currentPlayerEntryId: 1, onPageChange: { _ in }, onRetry: {})
                    .padding(16),
                dynamicType: .accessibility5,
                width: 390,
                height: 900
            )
            defer { pbCleanup() }
            XCTAssertTrue(pbLabels.contains { $0.contains("Pure Luck") }, "Missing Pure Luck row on AX5 public board card: \(pbLabels)")
            assertNoForbiddenRenderedText(pbLabels, context: "public-board-ax5")
        }
    }

    func testShowdownCall404AndRuling845APosesInGuessRevealFinalAndSharedLink() async throws {
        // 1. Pass-and-play Showdown: .picking during guess, .right/.wrong on reveal, .grumpy/.ooh on final, 0 shift.
        let bank: [RodeoCard14919] = (0..<12).map { idx in
            RodeoCard14919(
                id: "sd-\(idx)",
                cardId: idx + 1,
                marketId: nil,
                outcomeId: nil,
                topic: .sports,
                prompt: "Made-up fixture card \(idx + 1)",
                sub: "Sub \(idx + 1).",
                answer: 50,
                tags: nil,
                version: nil,
                cluster: nil
            )
        }
        let makeVM = { () -> ShowdownViewModel14973 in
            let suite = "PureLuckShowdown-\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suite)!
            defaults.removePersistentDomain(forName: suite)
            return ShowdownViewModel14973(
                randomSource: { 0.87 },
                winChanceRounds: 100,
                seenStore: ShowdownSeenStore14973(defaults: defaults),
                initialBank: bank
            )
        }

        // Human wins Showdown -> .grumpy
        let winVM = makeVM()
        winVM.updateTypedName(at: 0, value: "Sam")
        winVM.startRound()
        XCTAssertEqual(winVM.standingsPureLuckPose, .picking)
        do {
            let (_, guessLabels, _, cleanup) = try renderAndCapture(
                NavigationStack { ShowdownView14973(viewModel: winVM) },
                fileName: "404-showdown-guess-390.png",
                width: 390,
                height: 1000
            )
            defer { cleanup() }
            XCTAssertTrue(guessLabels.contains(PureLuckPose716A.picking.accessibilityLabel))
        }
        for _ in 0..<ShowdownRules14919.cardsPerRound {
            winVM.setGuess(50, forSeat: 0) // answer is 50 -> exact 0 miss beats Pure Luck (0.87 -> 87%)
            winVM.revealCurrentCard()
            winVM.advanceAfterReveal()
        }
        XCTAssertEqual(winVM.phase, .final)
        XCTAssertEqual(winVM.finalPureLuckPose, .grumpy)
        var grumpyHeadlineY: CGFloat = 0
        do {
            let (_, finalWinLabels, host, cleanup) = try renderAndCapture(
                NavigationStack { ShowdownView14973(viewModel: winVM) },
                fileName: "404-showdown-final-grumpy-390.png",
                width: 390,
                height: 1100
            )
            defer { cleanup() }
            XCTAssertTrue(finalWinLabels.contains(PureLuckPose716A.grumpy.accessibilityLabel))
            XCTAssertFalse(finalWinLabels.contains(PureLuckPose716A.ooh.accessibilityLabel))
            let el = try XCTUnwrap(accessibilityElement(in: host, matchingLabel: PureLuckPose716A.grumpy.accessibilityLabel))
            XCTAssertEqual(el.accessibilityFrame.size.width, 48, accuracy: 0.5)
            XCTAssertEqual(el.accessibilityFrame.size.height, 48, accuracy: 0.5)
            grumpyHeadlineY = el.accessibilityFrame.minY
        }

        // Pure Luck wins Showdown -> .ooh, identical box position
        let loseVM = makeVM()
        loseVM.updateTypedName(at: 0, value: "Sam")
        loseVM.startRound()
        for _ in 0..<ShowdownRules14919.cardsPerRound {
            loseVM.setGuess(1, forSeat: 0) // 49 miss vs Pure Luck 87% (37 miss) -> Pure Luck wins
            loseVM.setGuess(1, forSeat: 1)
            loseVM.revealCurrentCard()
            loseVM.advanceAfterReveal()
        }
        XCTAssertEqual(loseVM.finalPureLuckPose, .ooh)
        do {
            let (_, finalLoseLabels, host, cleanup) = try renderAndCapture(
                NavigationStack { ShowdownView14973(viewModel: loseVM) },
                fileName: "404-showdown-final-ooh-390.png",
                width: 390,
                height: 1100
            )
            defer { cleanup() }
            XCTAssertTrue(finalLoseLabels.contains(PureLuckPose716A.ooh.accessibilityLabel))
            let el = try XCTUnwrap(accessibilityElement(in: host, matchingLabel: PureLuckPose716A.ooh.accessibilityLabel))
            XCTAssertEqual(el.accessibilityFrame.minY, grumpyHeadlineY, accuracy: 0.5)
        }

        // 2. Link Showdown: played viewer sees .grumpy; non-player shared viewer keeps today's pose (neither .grumpy nor .ooh).
        func decodeLinkState(viewerSeat: Int?) throws -> ShowdownLinkRoundState15350 {
            let viewerLine = viewerSeat.map { "\"viewer_seat\": \($0)," } ?? ""
            let cardsJSON = (0..<10).map { i in
                #"{"id":"sd-\#(i)","card_id":\#(i + 1),"prompt":"Made-up card \#(i + 1)?","sub":"Sub","topic":"Sports","emoji":"🏆","answer":50}"#
            }.joined(separator: ",")
            let json = """
            {
              "round_code": "demoLink404",
              "share_path": "/guess/showdown/r/demoLink404",
              "created_at": "2026-12-16T14:00:00Z",
              "expires_at": "2026-12-23T14:00:00Z",
              "seat_count": 2,
              "seats_remaining": 4,
              \(viewerLine)
              "cards": [\(cardsJSON)],
              "luck_guesses": [90,90,90,90,90,90,90,90,90,90],
              "seats": [
                {"seat_number": 1, "nickname": "Sam", "guesses": [50,50,50,50,50,50,50,50,50,50], "submitted_at": "2026-12-16T14:05:00Z"},
                {"seat_number": 2, "nickname": "Maya", "guesses": [70,70,70,70,70,70,70,70,70,70], "submitted_at": "2026-12-16T14:10:00Z"}
              ],
              "result": {
                "rankings": [
                  {"seat_number": 1, "nickname": "Sam", "cards_won": 10, "total_miss": 0},
                  {"seat_number": 2, "nickname": "Maya", "cards_won": 0, "total_miss": 200}
                ],
                "winner_seat_numbers": [1],
                "is_tie": false,
                "pure_luck": {"total_miss": 400}
              }
            }
            """
            return try JSONDecoder().decode(ShowdownLinkRoundState15350.self, from: Data(json.utf8))
        }

        let suite1 = "PureLuckLink1-\(UUID().uuidString)"
        let defaults1 = UserDefaults(suiteName: suite1)!
        defaults1.removePersistentDomain(forName: suite1)
        let playerLinkVM = ShowdownLinkRoundViewModel15350(
            roundCode: "demoLink404",
            service: StubShowdownLinkService404(state: try decodeLinkState(viewerSeat: 1)),
            store: ShowdownLinkStore15350(defaults: defaults1)
        )
        await playerLinkVM.loadIfNeeded()
        let (_, playedLabels, _, playedCleanup) = try renderAndCapture(
            NavigationStack { ShowdownLinkRoundView15350(viewModel: playerLinkVM) },
            width: 390,
            height: 900
        )
        defer { playedCleanup() }
        XCTAssertTrue(playedLabels.contains(PureLuckPose716A.grumpy.accessibilityLabel))

        let suite2 = "PureLuckLink2-\(UUID().uuidString)"
        let defaults2 = UserDefaults(suiteName: suite2)!
        defaults2.removePersistentDomain(forName: suite2)
        let observerLinkVM = ShowdownLinkRoundViewModel15350(
            roundCode: "demoLink404",
            service: StubShowdownLinkService404(state: try decodeLinkState(viewerSeat: nil)),
            store: ShowdownLinkStore15350(defaults: defaults2)
        )
        await observerLinkVM.loadIfNeeded()
        let (_, observerLabels, _, observerCleanup) = try renderAndCapture(
            NavigationStack { ShowdownLinkRoundView15350(viewModel: observerLinkVM) },
            width: 390,
            height: 900
        )
        defer { observerCleanup() }
        XCTAssertFalse(observerLabels.contains(PureLuckPose716A.grumpy.accessibilityLabel))
        XCTAssertFalse(observerLabels.contains(PureLuckPose716A.ooh.accessibilityLabel))
    }
    #endif
}

private struct StubShowdownLinkService404: ShowdownLinkRoundServiceProtocol15350 {
    let state: ShowdownLinkRoundState15350

    func createShowdownLinkRound15350(createKey: String) async throws -> ShowdownLinkRoundCreateResponse15350 {
        throw ShowdownLinkError15350.unavailable(nil)
    }

    func fetchShowdownLinkRound15350(roundCode: String, seatToken: String?) async throws -> ShowdownLinkRoundState15350 {
        state
    }

    func submitShowdownLinkEntry15350(roundCode: String, submission: ShowdownLinkEntrySubmission15350) async throws -> ShowdownLinkRoundState15350 {
        state
    }

    func createShowdownLinkRematch15350(roundCode: String, seatToken: String) async throws -> ShowdownLinkRematchResponse15350 {
        throw ShowdownLinkError15350.unavailable(nil)
    }
}
