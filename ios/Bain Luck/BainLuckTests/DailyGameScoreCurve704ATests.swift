import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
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
        XCTAssertEqual(floorModel.sentence, "You beat 83% of 10,000 random games")
        XCTAssertEqual(floorModel.markerLabel, "You · 89")
        XCTAssertFalse(floorModel.sentence.localizedCaseInsensitiveContains("Pure Luck"))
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
        XCTAssertTrue(randomAx.contains("You beat 83% of 10,000 random games"), "randomAx=[\(randomAx)]")
        XCTAssertTrue(randomAx.contains("You · 89"), "randomAx=[\(randomAx)]")
        XCTAssertTrue(randomAx.contains("10"), "randomAx=[\(randomAx)]")
        XCTAssertTrue(randomAx.contains("80"), "randomAx=[\(randomAx)]")
        XCTAssertTrue(randomAx.contains("150"), "randomAx=[\(randomAx)]")
        XCTAssertFalse(randomAx.contains("Score curve"), "randomAx=[\(randomAx)]")
        XCTAssertFalse(randomAx.localizedCaseInsensitiveContains("Pure Luck"), "randomAx=[\(randomAx)]")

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
    #endif
}
