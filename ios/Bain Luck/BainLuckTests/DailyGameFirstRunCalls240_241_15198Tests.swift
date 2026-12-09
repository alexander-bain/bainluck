import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

/// `#15198` (Calls 240 & 241):
/// - Call 240: The finished result states the player's total out of the day's computed max
///   (`You X of M, Pure Luck Y. ...`), where `M` comes from `stepMax` over all steps.
/// - Call 241: Every revealed percentage chance under "The world says" carries the word `"chance"`.
@MainActor
final class DailyGameFirstRunCalls240_241_15198Tests: XCTestCase {

    private func makeEdition(twoWayExtraInMedium: Bool = false) throws -> DailyGameEdition12619 {
        let medExtraCard = twoWayExtraInMedium
            ? #"{"id":"r7","kind":"side","flavor":"side","ours":false,"topic":"Odd stuff","emoji":"🌋","extras":["🛰️","🪨"],"prompt":"Seismic swarm stays below magnitude four","short":"Calm week","context":"Historical vent monitoring.","answer":54}"#
            : #"{"id":"r7","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"🌋","extras":["🛰️","🪨"],"prompt":"Seismic swarm stays below magnitude four","short":"Calm week","context":"Historical vent monitoring.","answer":54,"options":[8,19,39,54]}"#
        let json = """
        {
          "day": "2026-12-03",
          "today_day": "2026-12-03",
          "is_today": true,
          "edition_code": "8K",
          "frozen_at": "2026-12-03T14:00:00Z",
          "pack": {
            "id": "2026-12-03",
            "code": "8K",
            "asOf": "Thu Dec 3, 6:00 AM PT",
            "perRound": 5,
            "steps": [
              {"name": "Easy", "how": "Above or below 50%? Which is more likely? One tap each."},
              {"name": "Medium", "how": "Pick one of four."},
              {"name": "Hard", "how": "Slide to the number. Closest wins."}
            ],
            "coinTaps": [0, 1, 0, 0, 1, 1, 0, 2, 2, 3, null, null, null, null, null],
            "coinSliders": [null, null, null, null, null, null, null, null, null, null, 52, 5, 4560, 62, 41],
            "topics": ["Odd stuff", "Sports", "Stars"],
            "cards": [
              {"id":"r1","kind":"side","flavor":"side","ours":false,"topic":"Odd stuff","emoji":"🌌","extras":["❄️","🧭"],"prompt":"Green aurora visible from downtown Portland tonight","short":"Portland aurora","context":"Solar kp forecast is modest tonight.","answer":18},
              {"id":"r2","kind":"versus","flavor":"versus","ours":true,"topic":"Odd stuff","emoji":"☄️","prompt":"Which is more likely?","short":"Comet vs trench dive","context":"Viewing window vs vessel schedule.","options":[{"label":"Comet seen without binoculars","short":"Comet","emoji":"🔭","percent":66},{"label":"Research sub reaches 10km","short":"Sub dive","emoji":"🌊","percent":29}]},
              {"id":"r3","kind":"side","flavor":"side","ours":false,"topic":"Stars","emoji":"🏛️","extras":["🖼️","🎟️"],"prompt":"Civic art wing opens on schedule in October","short":"Art wing opens","context":"Structural inspection completed.","answer":72},
              {"id":"r4","kind":"versus","flavor":"versus","ours":true,"topic":"Sports","emoji":"⛴️","prompt":"Which happens sooner?","short":"Ferry vs rail line","context":"Municipal transit milestones.","options":[{"label":"Electric harbor ferry launches","short":"Ferry","emoji":"⚡","percent":34},{"label":"Mountain tunnel rail opens","short":"Rail line","emoji":"🚆","percent":61}]},
              {"id":"r5","kind":"side","flavor":"side","ours":false,"topic":"Odd stuff","emoji":"🌉","extras":["🎨","🌤️"],"prompt":"North span repaint finishes ahead of winter","short":"Bridge repaint","context":"Crew progress is halfway.","answer":41},
              {"id":"r6","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"⛳","extras":["🏌️","🏆"],"prompt":"Championship favorite finishes inside top five","short":"Top five finish","context":"Opening round tee times set.","answer":28,"options":[12,28,45,68]},
              \(medExtraCard),
              {"id":"r8","kind":"leader","flavor":"leader","ours":false,"topic":"Stars","emoji":"📚","prompt":"Pick the bestselling fiction imprint","short":"Book imprint","context":"Holiday pre-orders.","independent":false,"options":[{"label":"Oak Press","short":"Oak","emoji":"🌳","percent":44},{"label":"Pine House","short":"Pine","emoji":"🌲","percent":28},{"label":"Birch Books","short":"Birch","emoji":"🍃","percent":17},{"label":"Cedar Editions","short":"Cedar","emoji":"🪵","percent":11}]},
              {"id":"r9","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"🧪","extras":["🔬","⚗️"],"prompt":"Battery pilot passes thousand-cycle target","short":"Cell test","context":"Bench trials mid-run.","answer":14,"options":[14,33,52,76]},
              {"id":"r10","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"⛷️","extras":["🏔️","🌨️"],"prompt":"Summit bowl opens by next weekend","short":"Bowl open","context":"Snowmaking overnight.","answer":48,"options":[16,29,48,63]},
              {"id":"r11","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏹","extras":["🎯","🥇"],"prompt":"Top seed holds overall cup lead through Friday","short":"Seed holds lead","context":"Two stages remaining.","answer":58,"roastHigh":"Way overconfident on the leader.","roastLow":"Underrating a clean lead."},
              {"id":"r12","kind":"count","flavor":"count","ours":false,"topic":"Odd stuff","emoji":"⛈️","extras":["🌧️","🌪️"],"prompt":"How many coastal buoy alerts issue this week","short":"Buoy alerts","context":"Three fronts crossing the basin.","answer":7,"max":12,"stepPenalty":2,"noun":"alerts"},
              {"id":"r13","kind":"duo","flavor":"duo","ours":false,"topic":"Stars","emoji":"🎭","prompt":"Both opening-night shows sell out before curtain","short":"Twin opening nights","context":"Box office pace is brisk.","parts":[{"label":"Main stage matinee","short":"Matinee","emoji":"🎬","answer":62},{"label":"Late cabaret","short":"Cabaret","emoji":"🎷","answer":38}]},
              {"id":"r14","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏄","extras":["🌊","☀️"],"prompt":"Break reaches 20 feet during swell alert","short":"Big swell","context":"Buoy readings climbing.","answer":73,"roastHigh":"Expecting a record wall of water.","roastLow":"Far calmer than the forecast."},
              {"id":"r15","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"🪁","extras":["🌬️","🏖️"],"prompt":"Steady 18-knot breeze on festival Saturday","short":"Festival breeze","context":"Marine layer clearing at noon.","answer":49,"roastHigh":"Stronger winds than most years.","roastLow":"Calmer afternoon expected."}
            ]
          }
        }
        """
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(json.utf8))
    }

    private func makeIsolatedTracker() -> DailyGameReturnPing12619 {
        let suiteName = "DailyGame15198.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
    }

    private func sampleAnswers() -> [Int?] {
        let duoGuess = 60 * DailyGameScoring12619.duoBase + 35
        // Every target card in Call 241 capture misses cleanly so `"The world says"` shows.
        return [1, 1, 1, 1, 0, 0, 3, 1, 0, 2, 55, 6, duoGuess, 70, 48]
    }

    func testCopyAndScoringHelpersEnforceOfNAndChanceAcrossPackMaxes() throws {
        let standard = try makeEdition(twoWayExtraInMedium: false)
        let compact = try makeEdition(twoWayExtraInMedium: true)
        XCTAssertEqual(DailyGameScoring12619.packMaxPoints(standard.pack), 225)
        XCTAssertEqual(DailyGameScoring12619.packMaxPoints(compact.pack), 220)

        XCTAssertEqual(
            DailyGameCopy12619.finishedTotalsSummaryLine(yourTotal: 85, pureLuckTotal: 55, maxPoints: 225),
            "You 85 of 225, Pure Luck 55. You beat Pure Luck by 30."
        )
        XCTAssertEqual(
            DailyGameScoring12619.answerSummaryText(for: standard.pack.cards[0]),
            "Below 50% (18% chance)"
        )
        XCTAssertEqual(
            DailyGameScoring12619.answerSummaryText(for: standard.pack.cards[1]),
            "Comet (66% chance)"
        )
        XCTAssertEqual(
            DailyGameScoring12619.answerSummaryText(for: standard.pack.cards[5]),
            "28% chance"
        )
        XCTAssertEqual(
            DailyGameScoring12619.answerSummaryText(for: standard.pack.cards[7]),
            "Oak (44% chance)"
        )
        XCTAssertEqual(
            DailyGameScoring12619.answerSummaryText(for: standard.pack.cards[10]),
            "58% chance"
        )
        XCTAssertEqual(
            DailyGameScoring12619.answerSummaryText(for: standard.pack.cards[11]),
            "7"
        )
        XCTAssertEqual(
            DailyGameScoring12619.answerSummaryText(for: standard.pack.cards[12]),
            "62% chance / 38% chance"
        )
    }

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
        let env = ProcessInfo.processInfo.environment
        guard let raw = env["BUILDER_C_EXPORT_15198_DIR"] ?? env["TEST_RUNNER_BUILDER_C_EXPORT_15198_DIR"],
              !raw.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: raw, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func renderAndCapture<V: View>(
        _ view: V,
        fileName: String? = nil,
        dynamicType: DynamicTypeSize = .large,
        width: CGFloat = 390,
        height: CGFloat = 1100
    ) throws -> [String] {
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

        if let fileName, let dir = exportDir() {
            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2.0
            fmt.opaque = true
            let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
                _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
            }
            if let data = image.pngData() {
                try data.write(to: dir.appendingPathComponent(fileName))
            }
        }
        return DailyGameAXTreeCall227.strings(in: host)
    }

    func testCall240ResultTotalAlwaysIncludesComputedMaxOfNAndFitsAtAx5() throws {
        let answers = sampleAnswers()

        for (twoWayExtra, expectedMax) in [(false, 225), (true, 220)] {
            let edition = try makeEdition(twoWayExtraInMedium: twoWayExtra)
            let computed = DailyGameScoring12619.packMaxPoints(edition.pack)
            XCTAssertEqual(computed, expectedMax)

            let vm = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished)
            XCTAssertEqual(vm.maxPossiblePoints, expectedMax)

            let expectedPrefix = "You \(vm.totalPoints) of \(expectedMax), Pure Luck \(vm.pureLuckTotalPoints)."

            for (size, suffix, height) in [
                (DynamicTypeSize.large, "", CGFloat(1500)),
                (DynamicTypeSize.accessibility5, "-ax5", CGFloat(2600)),
            ] {
                let fileName = twoWayExtra ? nil : "after-result-390\(suffix).png"
                let strings = try renderAndCapture(
                    NavigationStack { DailyGameView12619(vm: vm) },
                    fileName: fileName,
                    dynamicType: size,
                    width: 390,
                    height: height
                )
                let summaryLine = try XCTUnwrap(
                    strings.first { $0.contains("You \(vm.totalPoints) of ") },
                    "Finished result must state computed 'of \(expectedMax)': \(strings)"
                )
                XCTAssertTrue(summaryLine.hasPrefix(expectedPrefix), "Unexpected summary line: \(summaryLine)")
                XCTAssertFalse(
                    strings.contains { $0.contains("You \(vm.totalPoints), Pure Luck") },
                    "Bare total without 'of \(expectedMax)' must never render: \(strings)"
                )
                XCTAssertFalse(
                    strings.contains { $0.contains("\(vm.totalPoints) / \(expectedMax) pts") },
                    "Removed older pts ratio line must not repeat below summary: \(strings)"
                )
                XCTAssertTrue(
                    strings.contains { $0.contains(DailyGameCopy12619.keptOnPhoneNote) },
                    "Expected kept-on-phone note below summary: \(strings)"
                )
            }
        }
    }

    func testCall241EveryRevealedWorldPercentSaysChanceAndNothingClipsAtAx5() throws {
        let edition = try makeEdition()
        let answers = sampleAnswers()

        let barePercentRegex = try NSRegularExpression(pattern: #"\d+%(?!\s+chance)"#)
        func hasBarePercent(_ string: String) -> Bool {
            let range = NSRange(string.startIndex..<string.endIndex, in: string)
            return barePercentRegex.firstMatch(in: string, options: [], range: range) != nil
        }

        let kinds: [(index: Int, name: String, expectsChance: Bool)] = [
            (0, "side", true),
            (1, "versus", true),
            (5, "four", true),
            (7, "leader", true),
            (10, "chance", true),
            (11, "count", false),
            (12, "duo", true),
        ]

        for (idx, name, expectsChance) in kinds {
            let card = edition.pack.cards[idx]
            let reveal = DailyGameViewModel12619.CardReveal(
                cardIndex: idx,
                guess: answers[idx],
                points: DailyGameScoring12619.pointsFor(card, guess: answers[idx]),
                timedOut: false,
                coinTapIndex: DailyGameScoring12619.isTap(card) ? (edition.pack.coinTaps?[idx]) : nil
            )
            let vm = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: idx, answers: answers, phase: .revealedCard(reveal))

            let strings = try renderAndCapture(
                NavigationStack { DailyGameView12619(vm: vm) },
                fileName: "after-reveal-\(name)-390.png",
                width: 390,
                height: 1000
            )

            XCTAssertFalse(
                strings.contains(DailyGameCopy12619.lockedHeading),
                "\(name) non-exact reveal must follow Call 249 and omit 'The world says': \(strings)"
            )
            if card.tapOptions.isEmpty {
                let worldSummary = try XCTUnwrap(
                    strings.first { $0.hasPrefix("The world:") },
                    "\(name) must render world summary: \(strings)"
                )
                if expectsChance {
                    let normalizedWorld = worldSummary
                        .replacingOccurrences(of: DailyGameCopy12619.sideBelowLabel, with: "")
                        .replacingOccurrences(of: DailyGameCopy12619.sideAboveLabel, with: "")
                    XCTAssertTrue(
                        worldSummary.contains("% chance"),
                        "\(name) world number must say chance: \(worldSummary)"
                    )
                    XCTAssertFalse(
                        hasBarePercent(normalizedWorld),
                        "\(name) world number rendered bare % without chance: \(worldSummary)"
                    )
                } else {
                    XCTAssertEqual(worldSummary, "The world: \(card.answer ?? 0)")
                    XCTAssertFalse(worldSummary.contains("chance"))
                }
            } else {
                // Row cards (.versus, .leader) follow Call 249: rows show each option's % without "The world:" sentence.
                for opt in card.tapOptions {
                    XCTAssertTrue(
                        strings.contains("\(opt.percent)%"),
                        "\(name) reveal row must show '\(opt.percent)%': \(strings)"
                    )
                }
            }

            if name == "duo" || name == "leader" || name == "versus" {
                let axStrings = try renderAndCapture(
                    NavigationStack { DailyGameView12619(vm: vm) },
                    fileName: name == "leader" ? "after-reveal-leader-390-ax5.png" : nil,
                    dynamicType: .accessibility5,
                    width: 390,
                    height: 2400
                )
                if card.tapOptions.isEmpty {
                    let axSummary = try XCTUnwrap(axStrings.first { $0.hasPrefix("The world:") })
                    let normalizedAxSummary = axSummary
                        .replacingOccurrences(of: DailyGameCopy12619.sideBelowLabel, with: "")
                        .replacingOccurrences(of: DailyGameCopy12619.sideAboveLabel, with: "")
                    XCTAssertTrue(axSummary.contains("% chance"), "\(name) ax5 clipped 'chance': \(axSummary)")
                    XCTAssertFalse(hasBarePercent(normalizedAxSummary))
                } else {
                    for opt in card.tapOptions {
                        XCTAssertTrue(
                            axStrings.contains("\(opt.percent)%"),
                            "\(name) ax5 clipped row '\(opt.percent)%': \(axStrings)"
                        )
                    }
                }
            }
        }
    }
    #endif
}
