import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
import Vision
#endif

@MainActor
final class DailyGameScoreCurve704ATests: XCTestCase {
    #if os(iOS)
    override class func setUp() {
        super.setUp()
        setAutomation(true)
    }

    override class func tearDown() {
        setAutomation(false)
        super.tearDown()
    }

    private static func setAutomation(_ enabled: Bool) {
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let symbol = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Int32) -> Void
        unsafeBitCast(symbol, to: SetEnabled.self)(enabled ? 1 : 0)
    }
    #endif

    func testPercentileRoundsDownStrictBeatsAndNeverReads100UnlessStrictlyAboveAll() throws {
        // 8,399 strictly below out of 10,000 -> floor(83.99%) = 83% (must not round up to 84%).
        let countsFloor: [Int: Int] = [60: 8_399, 95: 1_601]
        let floorModel = try XCTUnwrap(DailyGameScoreCurveModel704A.build(
            source: "random_games",
            counts: countsFloor,
            randomGamesCount: 10_000,
            playerCount: 5,
            playerScore: 89
        ))
        XCTAssertEqual(floorModel.beatPercent, 83)
        XCTAssertEqual(
            floorModel.sentence,
            "Pure Luck played today's game 10,000 times. It beat your score 1,601 times."
        )
        XCTAssertEqual(floorModel.markerLabel, "You · 89")
        XCTAssertFalse(floorModel.sentence.contains("%"))
        XCTAssertFalse(floorModel.sentence.localizedCaseInsensitiveContains("random"))
        XCTAssertFalse(floorModel.markerLabel.localizedCaseInsensitiveContains("Pure Luck"))

        // Tie is not a beat: even if no one scored higher, a tie at 100 prevents 100%.
        let countsWithTie: [Int: Int] = [50: 9_999, 100: 1]
        let tiedModel = try XCTUnwrap(DailyGameScoreCurveModel704A.build(
            source: "random_games",
            counts: countsWithTie,
            randomGamesCount: 10_000,
            playerCount: 12,
            playerScore: 100
        ))
        XCTAssertEqual(tiedModel.beatPercent, 99)

        // Strictly above every recorded score -> 100%.
        let topModel = try XCTUnwrap(DailyGameScoreCurveModel704A.build(
            source: "random_games",
            counts: countsWithTie,
            randomGamesCount: 10_000,
            playerCount: 12,
            playerScore: 110
        ))
        XCTAssertEqual(topModel.beatPercent, 100)

        // Players wording at 30+ players, with tie at player's own score (92).
        let playerCounts: [Int: Int] = [
            25: 2, 42: 3, 55: 6, 65: 8, 76: 9, 85: 7, 92: 3, 108: 3, 122: 1
        ]
        let playersModel = try XCTUnwrap(DailyGameScoreCurveModel704A.build(
            source: "players",
            counts: playerCounts,
            randomGamesCount: 10_000,
            playerCount: 42,
            playerScore: 92
        ))
        // Strictly below 92 = 2+3+6+8+9+7 = 35 out of 42 -> floor(3500 / 42) = 83%.
        XCTAssertEqual(playersModel.beatPercent, 83)
        XCTAssertEqual(playersModel.sentence, "You beat 83% of today's players")
        XCTAssertEqual(playersModel.markerLabel, "You · 92")
    }

    func testOwnScoreIsRemovedFromPlayersPercentileWhenBoardNamesMeAtThirtyPlus() throws {
        // Best of 30 players (29 strictly below + own score at 120):
        // without removing own entry -> floor(2900/30) = 96%; removing own entry -> 29/29 = 100%.
        let bestOf30Counts: [Int: Int] = [70: 29, 120: 1]
        let withoutMe = try XCTUnwrap(DailyGameScoreCurveModel704A.build(
            source: "players",
            counts: bestOf30Counts,
            randomGamesCount: 10_000,
            playerCount: 30,
            playerScore: 120,
            excludedOwnScore: nil
        ))
        XCTAssertEqual(withoutMe.beatPercent, 96)

        let withMeExcluded = try XCTUnwrap(DailyGameScoreCurveModel704A.build(
            source: "players",
            counts: bestOf30Counts,
            randomGamesCount: 10_000,
            playerCount: 30,
            playerScore: 120,
            excludedOwnScore: 120
        ))
        XCTAssertEqual(withMeExcluded.beatPercent, 100)
        XCTAssertEqual(withMeExcluded.sentence, "You beat 100% of today's players")

        // Tied for best of 30 (28 strictly below + 2 at 120): subtracting own entry leaves 1 tie
        // among 29 other players -> floor(2800 / 29) = 96% (never 100% on a tie).
        let tiedBestOf30 = try XCTUnwrap(DailyGameScoreCurveModel704A.build(
            source: "players",
            counts: [70: 28, 120: 2],
            randomGamesCount: 10_000,
            playerCount: 30,
            playerScore: 120,
            excludedOwnScore: 120
        ))
        XCTAssertEqual(tiedBestOf30.beatPercent, 96)

        // Under 30 players (`random_games`): excludedOwnScore never subtracts from random counts.
        let randomWithOwnScore = try XCTUnwrap(DailyGameScoreCurveModel704A.build(
            source: "random_games",
            counts: [50: 8_300, 90: 1_700],
            randomGamesCount: 10_000,
            playerCount: 5,
            playerScore: 90,
            excludedOwnScore: 90
        ))
        XCTAssertEqual(randomWithOwnScore.beatPercent, 83)

        // Sole player entry when excluded -> zero remaining opponents -> draws no card (`nil`).
        let solePlayerCurve = DailyGamePublicBoardScoreCurve12619(
            source: "players",
            sampleCount: 1,
            playerCount: 1,
            playerThreshold: 30,
            randomGamesCount: 10_000,
            randomCounts: ["50": 10_000],
            playerCounts: ["90": 1]
        )
        XCTAssertNil(DailyGameScoreCurveModel704A.build(
            scoreCurve: solePlayerCurve,
            playerScore: 90,
            excludedOwnScore: 90
        ))
    }

    func testTenPointBucketsAreExactAndEmptyOrNilScoreCurveReturnsNil() throws {
        XCTAssertNil(DailyGameScoreCurveModel704A.build(scoreCurve: nil, playerScore: 80))

        let emptyCurve = DailyGamePublicBoardScoreCurve12619(
            source: "players",
            sampleCount: 0,
            playerCount: 0,
            playerThreshold: 30,
            randomGamesCount: 10_000,
            randomCounts: ["50": 10_000],
            playerCounts: [:]
        )
        XCTAssertNil(DailyGameScoreCurveModel704A.build(scoreCurve: emptyCurve, playerScore: 80))

        let counts: [Int: Int] = [10: 2, 19: 3, 20: 4, 25: 6, 30: 1]
        let model = try XCTUnwrap(DailyGameScoreCurveModel704A.build(
            source: "players",
            counts: counts,
            randomGamesCount: 10_000,
            playerCount: 32,
            playerScore: 22,
            possibleTopScore: 30
        ))
        // Bins: xMin=10, xMax=30 -> anchor (10,0), bucket[10..<20]=(15,5), bucket[20..30]=(25,11), anchor (30,0)
        XCTAssertEqual(model.bins.map(\.x), [10, 15, 25, 30])
        XCTAssertEqual(model.bins.map(\.count), [0, 5, 11, 0])
        // Linear interpolation at x=22 between (15, 5) and (25, 11): 5 + 0.7 * 6 = 9.2
        XCTAssertEqual(model.playerY, 9.2, accuracy: 0.001)
    }

    func testPureLuckBeatCountTableAndNoPercentOrRandomGuard715A() throws {
        // 1. N >= 2 games strictly above playerScore (thousands comma formatted)
        let manyBeatsModel = try XCTUnwrap(DailyGameScoreCurveModel704A.build(
            source: "random_games",
            counts: [50: 3_788, 95: 6_212],
            randomGamesCount: 10_000,
            playerCount: 5,
            playerScore: 80
        ))
        XCTAssertEqual(
            manyBeatsModel.sentence,
            "Pure Luck played today's game 10,000 times. It beat your score 6,212 times."
        )
        XCTAssertFalse(manyBeatsModel.sentence.contains("%"))
        XCTAssertFalse(manyBeatsModel.sentence.localizedCaseInsensitiveContains("random"))

        // 2. Once (exact 1 game strictly above, plus a tie that must NOT count as a beat)
        let onceModel = try XCTUnwrap(DailyGameScoreCurveModel704A.build(
            source: "random_games",
            counts: [60: 9_990, 80: 9, 95: 1],
            randomGamesCount: 10_000,
            playerCount: 5,
            playerScore: 80
        ))
        XCTAssertEqual(
            onceModel.sentence,
            "Pure Luck played today's game 10,000 times. It beat your score once."
        )
        XCTAssertFalse(onceModel.sentence.contains("%"))
        XCTAssertFalse(onceModel.sentence.localizedCaseInsensitiveContains("random"))

        // 3. Never (0 games strictly above; tie at playerScore does NOT count as a beat)
        let neverModel = try XCTUnwrap(DailyGameScoreCurveModel704A.build(
            source: "random_games",
            counts: [60: 9_995, 100: 5],
            randomGamesCount: 10_000,
            playerCount: 5,
            playerScore: 100
        ))
        XCTAssertEqual(
            neverModel.sentence,
            "Pure Luck played today's game 10,000 times. It never beat your score."
        )
        XCTAssertFalse(neverModel.sentence.contains("%"))
        XCTAssertFalse(neverModel.sentence.localizedCaseInsensitiveContains("random"))

        // 4. 30+ players unchanged
        let playersModel = try XCTUnwrap(DailyGameScoreCurveModel704A.build(
            source: "players",
            counts: [70: 25, 110: 5],
            randomGamesCount: 10_000,
            playerCount: 30,
            playerScore: 90
        ))
        XCTAssertEqual(playersModel.sentence, "You beat 83% of today's players")
    }

    #if os(iOS)
    func testRendersBothStatesAndRangeEndsAt390ptWithCall224Rules() throws {
        var randomCounts: [Int: Int] = [:]
        var weights: [(Int, Double)] = []
        for s in 10...140 {
            let z = (Double(s) - 68.0) / 21.0
            weights.append((s, exp(-0.5 * z * z)))
        }
        let wSum = weights.reduce(0.0) { $0 + $1.1 }
        var assigned = 0
        for (idx, item) in weights.enumerated() {
            let val: Int
            if idx == weights.count - 1 {
                val = max(1, 10_000 - assigned)
            } else {
                val = max(1, Int((item.1 / wSum * 10_000.0).rounded()))
            }
            randomCounts[item.0] = val
            assigned += val
        }
        let excess = randomCounts.values.reduce(0, +) - 10_000
        if excess != 0 {
            randomCounts[68, default: 0] -= excess
        }
        let below89 = randomCounts.filter { $0.key < 89 }.values.reduce(0, +)
        let adjust = 8_350 - below89
        if adjust != 0 {
            randomCounts[70, default: 0] += adjust
            randomCounts[92, default: 0] -= adjust
        }
        XCTAssertEqual(randomCounts.values.reduce(0, +), 10_000)

        let playerCounts: [Int: Int] = [
            25: 2, 42: 3, 55: 6, 65: 8, 76: 9, 85: 7, 92: 3, 108: 3, 122: 1
        ]

        let randomModel = try XCTUnwrap(DailyGameScoreCurveModel704A.build(
            source: "random_games",
            counts: randomCounts,
            randomGamesCount: 10_000,
            playerCount: 3,
            playerScore: 89,
            possibleTopScore: 150
        ))
        XCTAssertEqual(randomModel.beatPercent, 83)

        let playersModel = try XCTUnwrap(DailyGameScoreCurveModel704A.build(
            source: "players",
            counts: playerCounts,
            randomGamesCount: 10_000,
            playerCount: 42,
            playerScore: 92,
            possibleTopScore: 150
        ))
        XCTAssertEqual(playersModel.beatPercent, 83)

        // Boundary ends of range (`xMin` and `xMax`) keep mark label intact without clipping.
        let lowEndModel = try XCTUnwrap(DailyGameScoreCurveModel704A.build(
            source: "random_games",
            counts: randomCounts,
            randomGamesCount: 10_000,
            playerCount: 3,
            playerScore: 10,
            possibleTopScore: 150
        ))
        let highEndModel = try XCTUnwrap(DailyGameScoreCurveModel704A.build(
            source: "random_games",
            counts: randomCounts,
            randomGamesCount: 10_000,
            playerCount: 3,
            playerScore: 150,
            possibleTopScore: 150
        ))

        let randomAx = try hostAndReadAccessibilityText(randomModel)
        let expectedRandomSentence = "Pure Luck played today's game 10,000 times. It beat your score \(randomModel.strictlyAboveCount.formatted(.number.locale(Locale(identifier: "en_US")))) times."
        XCTAssertTrue(randomAx.contains(expectedRandomSentence), "randomAx=[\(randomAx)]")
        XCTAssertTrue(randomAx.contains("You · 89"), "randomAx=[\(randomAx)]")
        XCTAssertTrue(randomAx.contains("10"), "randomAx=[\(randomAx)]")
        XCTAssertTrue(randomAx.contains("80"), "randomAx=[\(randomAx)]")
        XCTAssertTrue(randomAx.contains("150"), "randomAx=[\(randomAx)]")
        XCTAssertFalse(randomAx.contains("Score curve"), "randomAx=[\(randomAx)]")
        XCTAssertFalse(randomAx.contains("%"), "Pure Luck screen reader text must omit %: \(randomAx)")
        XCTAssertFalse(randomAx.localizedCaseInsensitiveContains("random"), "Pure Luck screen reader text must omit 'random': \(randomAx)")

        let playersAx = try hostAndReadAccessibilityText(playersModel)
        XCTAssertTrue(playersAx.contains("You beat 83% of today's players"), "playersAx=[\(playersAx)]")
        XCTAssertTrue(playersAx.contains("You · 92"), "playersAx=[\(playersAx)]")
        XCTAssertTrue(playersAx.contains("20"), "playersAx=[\(playersAx)]")
        XCTAssertTrue(playersAx.contains("85"), "playersAx=[\(playersAx)]")
        XCTAssertTrue(playersAx.contains("150"), "playersAx=[\(playersAx)]")
        XCTAssertFalse(playersAx.contains("Score curve"), "playersAx=[\(playersAx)]")
        XCTAssertFalse(playersAx.contains("42 players"), "playersAx=[\(playersAx)]")
        XCTAssertFalse(playersAx.localizedCaseInsensitiveContains("Pure Luck"), "playersAx=[\(playersAx)]")

        let lowAx = try hostAndReadAccessibilityText(lowEndModel)
        XCTAssertTrue(lowAx.contains("You · 10"), "lowAx=[\(lowAx)]")
        XCTAssertTrue(lowAx.contains("10") && lowAx.contains("80") && lowAx.contains("150"), "lowAx=[\(lowAx)]")

        let highAx = try hostAndReadAccessibilityText(highEndModel)
        XCTAssertTrue(highAx.contains("You · 150"), "highAx=[\(highAx)]")
        XCTAssertTrue(highAx.contains("10") && highAx.contains("80") && highAx.contains("150"), "highAx=[\(highAx)]")

        if let outDir = ProcessInfo.processInfo.environment["SPEED_EXPORT_704A_DIR"], !outDir.isEmpty {
            let dirURL = URL(fileURLWithPath: outDir, isDirectory: true)
            try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
            let randomImg = try render390Card(randomModel)
            let playersImg = try render390Card(playersModel)
            try XCTUnwrap(randomImg.pngData()).write(
                to: dirURL.appendingPathComponent("704a-under-30-players-390.png")
            )
            try XCTUnwrap(playersImg.pngData()).write(
                to: dirURL.appendingPathComponent("704a-30-plus-players-390.png")
            )
        }
    }

    private func hostAndReadAccessibilityText(_ model: DailyGameScoreCurveModel704A) throws -> String {
        let card = DailyGameScoreCurveCard704A(model: model)
            .padding(16)
            .frame(width: 390, alignment: .leading)
            .background(DS.surface)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, .light)
            .environment(\.dynamicTypeSize, .large)

        let host = hostForMeasurement(card, at: .large)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        host.traitOverrides.preferredContentSizeCategory = .large

        let targetSize = host.sizeThatFits(in: CGSize(width: 390, height: CGFloat.greatestFiniteMagnitude))
        let bounds = CGRect(x: 0, y: 0, width: 390, height: max(200, ceil(targetSize.height)))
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
        host.view.frame = bounds
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        return Self.accessibilityText(in: host)
    }

    private func render390Card(_ model: DailyGameScoreCurveModel704A) throws -> UIImage {
        let card = DailyGameScoreCurveCard704A(model: model)
            .padding(16)
            .frame(width: 390, alignment: .leading)
            .background(DS.surface)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, .light)
            .environment(\.dynamicTypeSize, .large)
        let renderer = rendererForMeasurement(card)
        renderer.proposedSize = ProposedViewSize(width: 390, height: nil)
        renderer.scale = 2.0
        return try XCTUnwrap(renderer.uiImage)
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

    func testPlaceholderMatchesCurveCardHeightAt390DefaultAndAX5() throws {
        let model = try XCTUnwrap(DailyGameScoreCurveModel704A.build(
            source: "random_games",
            counts: [40: 2_500, 70: 5_000, 100: 2_500],
            randomGamesCount: 10_000,
            playerCount: 5,
            playerScore: 85,
            possibleTopScore: 150
        ))

        for size in [DynamicTypeSize.large, DynamicTypeSize.accessibility5] {
            let realHost = hostForMeasurement(
                DailyGameScoreCurveCard704A(model: model)
                    .padding(16)
                    .frame(width: 390, alignment: .leading)
                    .environment(\.horizontalSizeClass, .compact),
                at: size
            )
            let placeholderHost = hostForMeasurement(
                DailyGameScoreCurvePlaceholderCard704A()
                    .padding(16)
                    .frame(width: 390, alignment: .leading)
                    .environment(\.horizontalSizeClass, .compact),
                at: size
            )
            let realHeight = realHost.sizeThatFits(in: CGSize(width: 390, height: CGFloat.greatestFiniteMagnitude)).height
            let placeholderHeight = placeholderHost.sizeThatFits(in: CGSize(width: 390, height: CGFloat.greatestFiniteMagnitude)).height
            XCTAssertLessThanOrEqual(
                abs(placeholderHeight - realHeight),
                2.0,
                "Placeholder height \(placeholderHeight) diverged from real curve card height \(realHeight) at \(size)"
            )
        }
    }

    func testFinishedScreenHoldsPlaceWhileBoardLoadsAndCollapsesWithoutCurveOrOnError() async throws {
        let edition = try Self.makeFinishedEdition()
        let answers: [Int?] = [0, 1, 0, 0, 1, 1, 0, 2, 0, 1, 64, 38, 70, 77, 81]
        let curve = DailyGamePublicBoardScoreCurve12619(
            source: "random_games",
            sampleCount: 10_000,
            playerCount: 5,
            playerThreshold: 30,
            randomGamesCount: 10_000,
            randomCounts: ["40": 2_500, "70": 5_000, "100": 2_500]
        )

        let devonEntry = DailyGamePublicBoardEntry12619(entryId: 901, rank: 2, nickname: "Devon", points: 92)
        let boardWithCurve = DailyGamePublicBoardResponse12619(
            day: "2026-12-07",
            editionCode: "4M",
            totalCount: 5,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [devonEntry],
            me: devonEntry,
            scoreCurve: curve
        )
        let boardWithoutCurve = DailyGamePublicBoardResponse12619(
            day: "2026-12-07",
            editionCode: "4M",
            totalCount: 5,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [devonEntry],
            me: devonEntry,
            scoreCurve: nil
        )

        // 1) Loading -> loaded with curve holds the element below the score curve in place (<= 2pt).
        let loadedWithCurveRetryMinY: CGFloat
        do {
            let suiteName = "ScoreCurvePlaceholder.Hold.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suiteName)!
            defaults.removePersistentDomain(forName: suiteName)
            defer { defaults.removePersistentDomain(forName: suiteName) }

            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished)

            let store = DailyGameGroupStore12619(defaults: defaults)
            let groupVM = DailyGameGroupBoardViewModel12619(
                loader: { _, _ in throw URLError(.cannotLoadFromNetwork) },
                submitter: { _, _ in throw URLError(.cannotLoadFromNetwork) }
            )

            var loaderContinuation: CheckedContinuation<DailyGamePublicBoardResponse12619, Error>?
            let pubVM = DailyGamePublicBoardViewModel12619 { _, _, _, _ in
                try await withCheckedThrowingContinuation { cont in
                    loaderContinuation = cont
                }
            }

            let root = NavigationStack {
                DailyGameView12619(
                    vm: vm,
                    isSignedIn: false,
                    groupBoardVM: groupVM,
                    groupStore: store,
                    publicBoardVM: pubVM,
                    boardAutoSender: DailyGameBoardAutoSenderCall211(
                        store: store,
                        tracker: tracker,
                        submitter: { _, _ in throw URLError(.cannotLoadFromNetwork) }
                    ),
                    initialMoreDetailsExpanded15642: true
                )
            }
            .frame(width: 390, height: 844, alignment: .top)
            .background(DS.surface)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, .light)

            let host = hostForMeasurement(root, at: .large)
            host.safeAreaRegions = []
            host.overrideUserInterfaceStyle = .light
            host.traitOverrides.horizontalSizeClass = .compact
            host.traitOverrides.preferredContentSizeCategory = .large

            let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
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
            host.view.frame = bounds
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }

            for _ in 0..<40 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                try await Task.sleep(nanoseconds: 25_000_000)
                if case .loading = pubVM.state,
                   loaderContinuation != nil,
                   Self.accessibilityFrame(matchingText: "Retry posting my score", in: host) != nil {
                    break
                }
            }
            for _ in 0..<6 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                try await Task.sleep(nanoseconds: 20_000_000)
            }

            let loadingStepFrame = try XCTUnwrap(Self.accessibilityFrame(matchingText: DailyGameCopy12619.stepBreakdownHeading, in: host))
            let loadingRetryFrame = try XCTUnwrap(Self.accessibilityFrame(matchingText: "Retry posting my score", in: host))
            let loadingSpan = loadingRetryFrame.minY - loadingStepFrame.minY
            XCTAssertFalse(Self.accessibilityText(in: host).contains("Pure Luck played today's game 10,000 times."))
            if let outDir = ProcessInfo.processInfo.environment["BUILDER_C_EXPORT_704A_PLACEHOLDER_DIR"], !outDir.isEmpty {
                let dirURL = URL(fileURLWithPath: outDir, isDirectory: true)
                try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
                let fmt = UIGraphicsImageRendererFormat()
                fmt.scale = 2.0
                let img = UIGraphicsImageRenderer(bounds: window.bounds, format: fmt).image { ctx in
                    if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) {
                        window.layer.render(in: ctx.cgContext)
                    }
                }
                try XCTUnwrap(img.pngData()).write(to: dirURL.appendingPathComponent("704a-placeholder-loading-390.png"))
            }

            loaderContinuation?.resume(returning: boardWithCurve)
            loaderContinuation = nil
            for _ in 0..<12 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                try await Task.sleep(nanoseconds: 25_000_000)
                if case .loaded = pubVM.state {
                    break
                }
            }
            for _ in 0..<6 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                try await Task.sleep(nanoseconds: 20_000_000)
            }

            let loadedStepFrame = try XCTUnwrap(Self.accessibilityFrame(matchingText: DailyGameCopy12619.stepBreakdownHeading, in: host))
            let loadedRetryFrame = try XCTUnwrap(Self.accessibilityFrame(matchingText: "Retry posting my score", in: host))
            let loadedSpan = loadedRetryFrame.minY - loadedStepFrame.minY
            loadedWithCurveRetryMinY = loadedRetryFrame.minY
            XCTAssertFalse(Self.accessibilityText(in: host).localizedCaseInsensitiveContains("random games"))
            if let outDir = ProcessInfo.processInfo.environment["BUILDER_C_EXPORT_704A_PLACEHOLDER_DIR"], !outDir.isEmpty {
                let dirURL = URL(fileURLWithPath: outDir, isDirectory: true)
                let fmt = UIGraphicsImageRendererFormat()
                fmt.scale = 2.0
                let img = UIGraphicsImageRenderer(bounds: window.bounds, format: fmt).image { ctx in
                    if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) {
                        window.layer.render(in: ctx.cgContext)
                    }
                }
                try XCTUnwrap(img.pngData()).write(to: dirURL.appendingPathComponent("704a-placeholder-loaded-390.png"))
            }
            XCTAssertLessThanOrEqual(
                abs(loadedSpan - loadingSpan),
                2.0,
                "Below-curve span shifted from \(loadingSpan) to \(loadedSpan) when score curve arrived"
            )
        }

        // 2) Loading -> loaded without curve, and Loading -> failed: placeholder closes cleanly.
        for outcome in [Result<DailyGamePublicBoardResponse12619, Error>.success(boardWithoutCurve), .failure(URLError(.timedOut))] {
            let suiteName = "ScoreCurvePlaceholder.Collapse.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suiteName)!
            defaults.removePersistentDomain(forName: suiteName)
            defer { defaults.removePersistentDomain(forName: suiteName) }

            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished)

            let store = DailyGameGroupStore12619(defaults: defaults)
            let groupVM = DailyGameGroupBoardViewModel12619(
                loader: { _, _ in throw URLError(.cannotLoadFromNetwork) },
                submitter: { _, _ in throw URLError(.cannotLoadFromNetwork) }
            )

            var loaderContinuation: CheckedContinuation<DailyGamePublicBoardResponse12619, Error>?
            let pubVM = DailyGamePublicBoardViewModel12619 { _, _, _, _ in
                try await withCheckedThrowingContinuation { cont in
                    loaderContinuation = cont
                }
            }

            let root = NavigationStack {
                DailyGameView12619(
                    vm: vm,
                    isSignedIn: false,
                    groupBoardVM: groupVM,
                    groupStore: store,
                    publicBoardVM: pubVM,
                    boardAutoSender: DailyGameBoardAutoSenderCall211(
                        store: store,
                        tracker: tracker,
                        submitter: { _, _ in throw URLError(.cannotLoadFromNetwork) }
                    ),
                    initialMoreDetailsExpanded15642: true
                )
            }
            .frame(width: 390, height: 844, alignment: .top)
            .background(DS.surface)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, .light)

            let host = hostForMeasurement(root, at: .large)
            host.safeAreaRegions = []
            host.overrideUserInterfaceStyle = .light
            host.traitOverrides.horizontalSizeClass = .compact
            host.traitOverrides.preferredContentSizeCategory = .large

            let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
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
            host.view.frame = bounds
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }

            for _ in 0..<40 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                try await Task.sleep(nanoseconds: 25_000_000)
                if case .loading = pubVM.state,
                   loaderContinuation != nil,
                   Self.accessibilityFrame(matchingText: "Retry posting my score", in: host) != nil {
                    break
                }
            }
            for _ in 0..<6 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                try await Task.sleep(nanoseconds: 20_000_000)
            }
            let loadingStepFrame = try XCTUnwrap(Self.accessibilityFrame(matchingText: DailyGameCopy12619.stepBreakdownHeading, in: host))
            let loadingRetryFrame = try XCTUnwrap(Self.accessibilityFrame(matchingText: "Retry posting my score", in: host))
            let loadingSpan = loadingRetryFrame.minY - loadingStepFrame.minY

            switch outcome {
            case .success(let resp):
                loaderContinuation?.resume(returning: resp)
            case .failure(let err):
                loaderContinuation?.resume(throwing: err)
            }
            loaderContinuation = nil
            for _ in 0..<12 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                try await Task.sleep(nanoseconds: 25_000_000)
                if case .loading = pubVM.state { continue }
                break
            }
            for _ in 0..<6 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                try await Task.sleep(nanoseconds: 20_000_000)
            }

            let collapsedStepFrame = try XCTUnwrap(Self.accessibilityFrame(matchingText: DailyGameCopy12619.stepBreakdownHeading, in: host))
            let collapsedRetryFrame = try XCTUnwrap(Self.accessibilityFrame(matchingText: "Retry posting my score", in: host))
            let collapsedSpan = collapsedRetryFrame.minY - collapsedStepFrame.minY
            XCTAssertFalse(Self.accessibilityText(in: host).contains("Pure Luck played today's game 10,000 times."))
            XCTAssertLessThan(
                collapsedSpan,
                loadingSpan - 120.0,
                "Placeholder did not close when board finished without a curve or failed: beforeSpan=\(loadingSpan), afterSpan=\(collapsedSpan)"
            )
            if case .success = outcome {
                XCTAssertLessThan(
                    collapsedRetryFrame.minY,
                    loadedWithCurveRetryMinY - 120.0,
                    "Retry button below curve did not move up vs loaded-with-curve: withCurve=\(loadedWithCurveRetryMinY), withoutCurve=\(collapsedRetryFrame.minY)"
                )
            }
        }
    }

    private static func accessibilityFrame(matchingText text: String, in root: NSObject) -> CGRect? {
        var queue: [NSObject] = [root]
        var visited: Set<ObjectIdentifier> = [ObjectIdentifier(root)]
        while !queue.isEmpty {
            let current = queue.removeFirst()
            if let label = current.accessibilityLabel, label.contains(text) {
                if let view = current as? UIView {
                    return view.convert(view.bounds, to: view.window)
                }
                return current.accessibilityFrame
            }
            for child in accessibilityChildren(of: current) {
                let id = ObjectIdentifier(child)
                if visited.insert(id).inserted {
                    queue.append(child)
                }
            }
        }
        return nil
    }

    private static func firstAccessibilityText(matching needle: String, in root: NSObject) -> String? {
        var queue: [NSObject] = [root]
        var visited: Set<ObjectIdentifier> = [ObjectIdentifier(root)]
        while !queue.isEmpty {
            let current = queue.removeFirst()
            if let label = current.accessibilityLabel, label.contains(needle) {
                return label
            }
            if let value = current.accessibilityValue, value.contains(needle) {
                return value
            }
            for child in accessibilityChildren(of: current) {
                let id = ObjectIdentifier(child)
                if visited.insert(id).inserted {
                    queue.append(child)
                }
            }
        }
        return nil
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

    func testPureLuckLineRendersWholeWithoutPercentOrRandomAt375ptDefaultAndAX5() throws {
        let model = try XCTUnwrap(DailyGameScoreCurveModel704A.build(
            source: "random_games",
            counts: [50: 3_788, 95: 6_212],
            randomGamesCount: 10_000,
            playerCount: 5,
            playerScore: 80,
            possibleTopScore: 150
        ))
        let expected = "Pure Luck played today's game 10,000 times. It beat your score 6,212 times."
        XCTAssertEqual(model.sentence, expected)

        for (size, tag) in [(DynamicTypeSize.large, "default"), (.accessibility5, "ax5")] {
            let view = DailyGameScoreCurveCard704A(model: model)
                .padding(16)
                .frame(width: 375, alignment: .leading)
                .background(DS.surface)
                .environment(\.horizontalSizeClass, .compact)
                .environment(\.colorScheme, .light)
                .environment(\.dynamicTypeSize, size)

            let renderer = rendererForMeasurement(view, at: size)
            renderer.proposedSize = ProposedViewSize(width: 375, height: nil)
            renderer.scale = 2.0
            let img = try XCTUnwrap(renderer.uiImage)
            let cg = try XCTUnwrap(img.cgImage)

            let req = VNRecognizeTextRequest()
            req.recognitionLevel = .accurate
            req.usesLanguageCorrection = false
            try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
            let ocr = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")

            XCTAssertTrue(ocr.contains("Pure Luck played today's game 10,000 times."), "[\(tag)] ocr=[\(ocr)]")
            XCTAssertTrue(ocr.contains("It beat your score 6,212 times."), "[\(tag)] ocr=[\(ocr)]")
            XCTAssertFalse(ocr.contains("…") || ocr.contains("..."), "[\(tag)] unexpected ellipsis in ocr=[\(ocr)]")
            XCTAssertFalse(ocr.contains("%"), "[\(tag)] unexpected % in ocr=[\(ocr)]")
            XCTAssertFalse(ocr.localizedCaseInsensitiveContains("random"), "[\(tag)] unexpected 'random' in ocr=[\(ocr)]")

            if let outDir = ProcessInfo.processInfo.environment["BUILDER_C_EXPORT_15176_DIR"], !outDir.isEmpty {
                let dirURL = URL(fileURLWithPath: outDir, isDirectory: true)
                try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
                try XCTUnwrap(img.pngData()).write(to: dirURL.appendingPathComponent("15176-curve-\(tag)-375.png"))
            }
        }
    }

    func testCall474MissingCurveExplanationsAndRetryRecovery() async throws {
        // Copy hygiene: no long dashes in any Call 474 notice.
        for message in [
            DailyGameScoreCurveCopy704A.noScoresCurveMessage,
            DailyGameScoreCurveCopy704A.missingDataCurveMessage,
            DailyGameScoreCurveCopy704A.failedLoadCurveMessage,
        ] {
            XCTAssertFalse(message.contains("—"), "Unexpected em dash in: \(message)")
            XCTAssertFalse(message.contains("–"), "Unexpected en dash in: \(message)")
        }

        let edition = try Self.makeFinishedEdition()
        let answers: [Int?] = [0, 1, 0, 0, 1, 1, 0, 2, 0, 1, 64, 38, 70, 77, 81]
        let curve = DailyGamePublicBoardScoreCurve12619(
            source: "random_games",
            sampleCount: 10_000,
            playerCount: 5,
            playerThreshold: 30,
            randomGamesCount: 10_000,
            randomCounts: ["40": 2_500, "70": 5_000, "100": 2_500]
        )
        let devonEntry = DailyGamePublicBoardEntry12619(entryId: 901, rank: 2, nickname: "Devon", points: 92)
        let populated = DailyGamePublicBoardResponse12619(
            day: "2026-12-07",
            editionCode: "4M",
            totalCount: 5,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [devonEntry],
            me: devonEntry,
            scoreCurve: curve
        )
        let emptyNoCurve = DailyGamePublicBoardResponse12619(
            day: "2026-12-07",
            editionCode: "4M",
            totalCount: 0,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [],
            me: nil,
            scoreCurve: nil
        )
        let emptyZeroCurve = DailyGamePublicBoardResponse12619(
            day: "2026-12-07",
            editionCode: "4M",
            totalCount: 0,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [],
            me: nil,
            scoreCurve: DailyGamePublicBoardScoreCurve12619(
                source: "players",
                sampleCount: 0,
                playerCount: 0,
                playerThreshold: 30,
                randomGamesCount: 0,
                randomCounts: [:]
            )
        )
        let populatedNoCurve = DailyGamePublicBoardResponse12619(
            day: "2026-12-07",
            editionCode: "4M",
            totalCount: 5,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [devonEntry],
            me: devonEntry,
            scoreCurve: nil
        )

        func runFinishedScreen(
            label: String,
            expanded: Bool,
            loader: @escaping @Sendable (String?, Int, Int, Int?) async throws -> DailyGamePublicBoardResponse12619,
            afterInitial: (@MainActor (DailyGamePublicBoardViewModel12619, UIWindow, UIViewController) async throws -> Void)? = nil
        ) async throws -> [String] {
            DailyGameAXTreeCall227.ensureAutomationEnabled()
            let suiteName = "Call474.\(label).\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suiteName)!
            defaults.removePersistentDomain(forName: suiteName)
            defer { defaults.removePersistentDomain(forName: suiteName) }

            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished)

            let store = DailyGameGroupStore12619(defaults: defaults)
            let groupVM = DailyGameGroupBoardViewModel12619(
                loader: { _, _ in throw URLError(.cannotLoadFromNetwork) },
                submitter: { _, _ in throw URLError(.cannotLoadFromNetwork) }
            )
            let pubVM = DailyGamePublicBoardViewModel12619(loader: loader)

            let root = NavigationStack {
                DailyGameView12619(
                    vm: vm,
                    isSignedIn: false,
                    groupBoardVM: groupVM,
                    groupStore: store,
                    publicBoardVM: pubVM,
                    boardAutoSender: DailyGameBoardAutoSenderCall211(
                        store: store,
                        tracker: tracker,
                        submitter: { _, _ in throw URLError(.cannotLoadFromNetwork) }
                    ),
                    initialMoreDetailsExpanded15642: expanded
                )
            }
            .frame(width: 390, height: 844, alignment: .top)
            .background(DS.surface)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, .light)

            let host = hostForMeasurement(root, at: .large)
            host.safeAreaRegions = []
            host.overrideUserInterfaceStyle = UIUserInterfaceStyle.light
            host.traitOverrides.horizontalSizeClass = UIUserInterfaceSizeClass.compact

            let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
            window.frame = bounds
            window.overrideUserInterfaceStyle = UIUserInterfaceStyle.light
            window.rootViewController = host
            window.makeKeyAndVisible()
            host.view.frame = bounds
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }

            for _ in 0..<20 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                try await Task.sleep(nanoseconds: 50_000_000)
                if case .loaded = pubVM.state { break }
                if case .failed = pubVM.state { break }
            }
            try await Task.sleep(nanoseconds: 120_000_000)
            host.view.layoutIfNeeded()

            if let afterInitial {
                try await afterInitial(pubVM, window, host)
            }
            return DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
        }

        func saveCall474Capture(window: UIWindow, name: String) throws {
            guard let outDir = ProcessInfo.processInfo.environment["BUILDER_C_EXPORT_474_DIR"], !outDir.isEmpty else { return }
            let dirURL = URL(fileURLWithPath: outDir, isDirectory: true)
            try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
            if let sv = DailyGameAXTreeCall227.firstScrollView(in: window) {
                let targetY = max(0, sv.contentSize.height - sv.bounds.height)
                sv.setContentOffset(CGPoint(x: 0, y: targetY), animated: false)
                RunLoop.main.run(until: Date().addingTimeInterval(0.2))
                let updatedMaxY = max(0, sv.contentSize.height - sv.bounds.height)
                sv.setContentOffset(CGPoint(x: 0, y: updatedMaxY), animated: false)
                RunLoop.main.run(until: Date().addingTimeInterval(0.15))
            }
            window.layoutIfNeeded()
            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2.0
            let img = UIGraphicsImageRenderer(bounds: window.bounds, format: fmt).image { ctx in
                if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) {
                    window.layer.render(in: ctx.cgContext)
                }
            }
            try XCTUnwrap(img.pngData()).write(to: dirURL.appendingPathComponent(name))
        }

        // 1) Collapsed by default (784: A unchanged).
        let collapsed = try await runFinishedScreen(label: "collapsed", expanded: false) { _, _, _, _ in populated }
        XCTAssertTrue(collapsed.contains { $0.contains("Steps, topics, charts, and everyone") })
        XCTAssertFalse(collapsed.contains { $0.contains("Pure Luck played today's game 10,000 times.") })
        XCTAssertFalse(collapsed.contains { $0.contains(DailyGameScoreCurveCopy704A.noScoresCurveMessage) })
        XCTAssertFalse(collapsed.contains { $0.contains(DailyGameScoreCurveCopy704A.failedLoadCurveMessage) })

        // 2) Expanded + populated: charts + curve, no notice.
        let expandedPop = try await runFinishedScreen(label: "populated", expanded: true) { _, _, _, _ in populated }
        XCTAssertTrue(expandedPop.contains { $0.contains("Points, card by card") })
        XCTAssertTrue(expandedPop.contains { $0.contains("Chance of winning, card by card") })
        XCTAssertTrue(expandedPop.contains { $0.contains("Pure Luck played today's game 10,000 times.") })
        XCTAssertFalse(expandedPop.contains { $0.contains(DailyGameScoreCurveCopy704A.noScoresCurveMessage) })
        XCTAssertFalse(expandedPop.contains { $0.contains(DailyGameScoreCurveCopy704A.missingDataCurveMessage) })
        XCTAssertFalse(expandedPop.contains { $0.contains(DailyGameScoreCurveCopy704A.failedLoadCurveMessage) })

        // 3) Expanded + no scores (scoreCurve == nil): charts + noScoresCurveMessage, no failed message.
        let expandedEmpty = try await runFinishedScreen(
            label: "empty",
            expanded: true,
            loader: { _, _, _, _ in emptyNoCurve },
            afterInitial: { _, window, _ in
                try saveCall474Capture(window: window, name: "16138-call474-no-scores-390.png")
            }
        )
        XCTAssertTrue(expandedEmpty.contains { $0.contains("Points, card by card") })
        XCTAssertTrue(expandedEmpty.contains { $0.contains(DailyGameScoreCurveCopy704A.noScoresCurveMessage) })
        XCTAssertFalse(expandedEmpty.contains { $0.contains(DailyGameScoreCurveCopy704A.failedLoadCurveMessage) })
        XCTAssertTrue(expandedEmpty.contains { $0.contains(DailyGameCopy12619.publicBoardEmpty) })

        // 4) Expanded + zero-count curve: charts + noScoresCurveMessage.
        let expandedZero = try await runFinishedScreen(label: "zero", expanded: true) { _, _, _, _ in emptyZeroCurve }
        XCTAssertTrue(expandedZero.contains { $0.contains("Points, card by card") })
        XCTAssertTrue(expandedZero.contains { $0.contains(DailyGameScoreCurveCopy704A.noScoresCurveMessage) })
        XCTAssertFalse(expandedZero.contains { $0.contains(DailyGameScoreCurveCopy704A.failedLoadCurveMessage) })

        // 5) Expanded + non-empty board without curve data: missingDataCurveMessage.
        let expandedNoCurve = try await runFinishedScreen(label: "missing", expanded: true) { _, _, _, _ in populatedNoCurve }
        XCTAssertTrue(expandedNoCurve.contains { $0.contains(DailyGameScoreCurveCopy704A.missingDataCurveMessage) })
        XCTAssertFalse(expandedNoCurve.contains { $0.contains(DailyGameScoreCurveCopy704A.noScoresCurveMessage) })
        XCTAssertFalse(expandedNoCurve.contains { $0.contains(DailyGameScoreCurveCopy704A.failedLoadCurveMessage) })

        // 6) Expanded + failed load -> single existing public-board retry action (no duplicate) -> normal curve after retry.
        final class AttemptBox: @unchecked Sendable {
            private let lock = NSLock()
            private var value = 0
            func next() -> Int {
                lock.lock(); defer { lock.unlock() }
                value += 1
                return value
            }
        }
        let attempts = AttemptBox()
        _ = try await runFinishedScreen(
            label: "failed_then_retry",
            expanded: true,
            loader: { _, _, _, _ in
                if attempts.next() == 1 {
                    throw URLError(.notConnectedToInternet)
                }
                return populated
            },
            afterInitial: { pubVM, window, host in
                let failedStrings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
                XCTAssertTrue(failedStrings.contains { $0.contains("Points, card by card") })
                let noticeIdx = try XCTUnwrap(failedStrings.firstIndex(of: DailyGameScoreCurveCopy704A.failedLoadCurveMessage))
                // Curve notice must NOT place a duplicate Retry button directly next to itself.
                if noticeIdx + 1 < failedStrings.count {
                    XCTAssertNotEqual(failedStrings[noticeIdx + 1], DailyGameCopy12619.publicBoardRetry)
                }
                XCTAssertFalse(failedStrings.contains { $0.contains(DailyGameScoreCurveCopy704A.noScoresCurveMessage) })
                // Exactly one public-board Retry button paired directly with publicBoardLoadError.
                let publicRetryPairs = failedStrings.indices.filter { idx in
                    failedStrings[idx] == DailyGameCopy12619.publicBoardLoadError
                        && idx + 1 < failedStrings.count
                        && failedStrings[idx + 1] == DailyGameCopy12619.publicBoardRetry
                }
                XCTAssertEqual(publicRetryPairs.count, 1, "Expected exactly one public-board Retry pair, found \(publicRetryPairs.count) in \(failedStrings)")
                try saveCall474Capture(window: window, name: "16138-call474-failed-load-390.png")

                // Trigger the same retry load action the existing Everyone today button calls.
                await pubVM.load(day: "2026-12-07", page: 1, entryId: nil)
                for _ in 0..<10 {
                    host.view.setNeedsLayout()
                    host.view.layoutIfNeeded()
                    try await Task.sleep(nanoseconds: 30_000_000)
                }
                let recoveredStrings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
                XCTAssertTrue(recoveredStrings.contains { $0.contains("Pure Luck played today's game 10,000 times.") })
                XCTAssertFalse(recoveredStrings.contains { $0.contains(DailyGameScoreCurveCopy704A.failedLoadCurveMessage) })
                XCTAssertFalse(recoveredStrings.contains { $0.contains(DailyGameScoreCurveCopy704A.noScoresCurveMessage) })
                try saveCall474Capture(window: window, name: "16138-call474-after-retry-390.png")
            }
        )
    }
    #endif
}
