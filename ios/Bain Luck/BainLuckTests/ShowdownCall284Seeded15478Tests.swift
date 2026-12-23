import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
import Vision
#endif

/// `#15478` Call 284 — Showdown deterministic seeded draw (`showdown:<roundKey>:<card>`),
/// unchanged Call 275 starting table & weight, starting chances shown before card 1 without `"miss 0"`,
/// and each seat's signed per-card change (`currentShown - priorShown`) in ordinary ink.
@MainActor
final class ShowdownCall284Seeded15478Tests: XCTestCase {

    private struct Call284FixtureFile: Decodable {
        struct Case: Decodable {
            let name: String
            let roundKey: String
            let card: Int
            let seed: String
            let seats: [ShowdownSeat14919]
            let remaining: Int
            let answers: [Int]
            let rounds: Int
            let expectedFirst: [Double]
            let expectedSecond: [Double]
            let expectedShownFirst: [Int]
            let expectedShownSecond: [Int]
        }

        let seedRule: String
        let startingMisses: [Int]
        let startingWeight: Double
        let cases: [Case]
    }

    private func loadCall284Fixture() throws -> Call284FixtureFile {
        let url = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .appendingPathComponent("Fixtures", isDirectory: true)
            .appendingPathComponent("showdown_call284_seeded_parity_fixture.json")
        let data = try Data(contentsOf: url)
        return try JSONDecoder().decode(Call284FixtureFile.self, from: data)
    }

    private func makeIsolatedDefaults() -> (UserDefaults, String) {
        let suite = "ShowdownCall284-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return (defaults, suite)
    }

    private func makeSyntheticBank(count: Int = 16) -> [RodeoCard14919] {
        let topics = RodeoTopic14919.allCases
        return (0..<count).map { idx in
            let num = idx + 1
            return RodeoCard14919(
                id: "fx-284-\(num)",
                cardId: 900 + num,
                marketId: 8000 + num,
                outcomeId: 9000 + num,
                topic: topics[idx % topics.count],
                prompt: "Fictional card \(num): Harbor Gulls trial stays steady?",
                sub: "Synthetic trial series \(num).",
                answer: 25 + ((idx * 11) % 60)
            )
        }
    }

    // MARK: - Rules & Shared Parity Fixture

    func testStartingTableAndWeightStayUnchangedCall284() {
        XCTAssertEqual(ShowdownRules14919.startingMisses, [4, 7, 9, 11, 13, 16, 19, 23, 28, 34])
        XCTAssertEqual(ShowdownRules14919.startingWeight, 18.0)
    }

    func testSameRoundStateGivesExactSameNumbersTwice() {
        let seats = [
            ShowdownSeat14919(name: "Maya", misses: [8, 12], isLuck: false),
            ShowdownSeat14919(name: "Devon", misses: [14, 9], isLuck: false),
            ShowdownSeat14919(name: ShowdownRules14919.pureLuck, misses: [30, 15], isLuck: true),
        ]
        let answers = [18, 29, 37, 44, 52, 58, 63, 71, 77, 84]

        let firstA = ShowdownRules14919.placeChancesByCards(
            seats: seats,
            remaining: 8,
            answers: answers,
            random: ShowdownRules14919.seededChanceRandom(roundKey: "round-same", card: 2),
            rounds: 4000
        )
        let firstB = ShowdownRules14919.placeChancesByCards(
            seats: seats,
            remaining: 8,
            answers: answers,
            random: ShowdownRules14919.seededChanceRandom(roundKey: "round-same", card: 2),
            rounds: 4000
        )
        XCTAssertEqual(firstA, firstB)

        let bareA = ShowdownRules14919.placeChancesByCards(
            seats: seats,
            remaining: 8,
            answers: answers,
            rounds: 4000
        )
        let bareB = ShowdownRules14919.placeChancesByCards(
            seats: seats,
            remaining: 8,
            answers: answers,
            rounds: 4000
        )
        XCTAssertEqual(bareA, bareB)
    }

    func testSharedCall284FixtureParityAcrossAllFiveStates() throws {
        let fixture = try loadCall284Fixture()
        XCTAssertEqual(fixture.seedRule, "showdown:<roundKey>:<card>")
        XCTAssertEqual(fixture.startingMisses, ShowdownRules14919.startingMisses)
        XCTAssertEqual(fixture.startingWeight, ShowdownRules14919.startingWeight)
        XCTAssertEqual(fixture.cases.count, 5)

        for c in fixture.cases {
            XCTAssertEqual(
                ShowdownRules14919.chanceSeed(roundKey: c.roundKey, card: c.card),
                c.seed,
                "\(c.name) seed"
            )
            let out = ShowdownRules14919.placeChancesByCards(
                seats: c.seats,
                remaining: c.remaining,
                answers: c.answers,
                random: ShowdownRules14919.seededChanceRandom(roundKey: c.roundKey, card: c.card),
                rounds: c.rounds
            )
            XCTAssertEqual(out.first.count, c.expectedFirst.count, "\(c.name) first count")
            for (actual, exp) in zip(out.first, c.expectedFirst) {
                XCTAssertEqual(actual, exp, accuracy: 1e-9, "\(c.name) expectedFirst")
            }
            XCTAssertEqual(out.second.count, c.expectedSecond.count, "\(c.name) second count")
            for (actual, exp) in zip(out.second, c.expectedSecond) {
                XCTAssertEqual(actual, exp, accuracy: 1e-9, "\(c.name) expectedSecond")
            }

            let cardsRemain = c.remaining > 0
            let shownFirst = ShowdownRules14919.displayedChances(out.first, cardsRemain: cardsRemain)
            XCTAssertEqual(shownFirst, c.expectedShownFirst, "\(c.name) shownFirst")

            if cardsRemain && c.seats.count >= 3 {
                let shownSecond = ShowdownRules14919.displayedChances(out.second, cardsRemain: true)
                if c.name == "before_card_1_start" {
                    // Call 292 keeps equal-chance seats ([40.625, 40.625, 18.75]) equal at [41, 41, 19].
                    XCTAssertEqual(shownSecond, [41, 41, 19], "\(c.name) Call 292 shownSecond")
                } else {
                    XCTAssertEqual(shownSecond, c.expectedShownSecond, "\(c.name) shownSecond")
                }
            } else {
                XCTAssertTrue(c.expectedShownSecond.isEmpty, "\(c.name) expectedShownSecond empty")
            }
        }
    }

    func testDisplayedChancesCall292KeepsTiedSeatsEqualAcrossThreeCanonicalCases() {
        XCTAssertEqual(
            ShowdownRules14919.displayedChances([47.5, 47.5, 5.0], cardsRemain: true),
            [48, 48, 5]
        )
        XCTAssertEqual(
            ShowdownRules14919.displayedChances([33.4, 33.4, 33.2], cardsRemain: true),
            [33, 33, 33]
        )
        XCTAssertEqual(
            ShowdownRules14919.displayedChances([61.3, 30.3, 8.4], cardsRemain: true),
            [61, 30, 9]
        )
        XCTAssertEqual(
            ShowdownRules14919.displayedChances([40.625, 40.625, 18.75], cardsRemain: true),
            [41, 41, 19]
        )
        XCTAssertEqual(
            ShowdownRules14919.displayedChances([31.25, 31.25, 31.25, 6.25], cardsRemain: true),
            [31, 31, 31, 6]
        )
        XCTAssertEqual(
            ShowdownRules14919.displayedChances([30.5, 20.5, 30.5, 18.5], cardsRemain: true),
            [30, 21, 30, 19]
        )
    }

    func testDisplayedChancesCall292NeverSplitsEqualSeatsAcrossThousandsOfTables() {
        var tested = 0
        // 3-seat and 4-seat tables containing an equal pair (with optional third tied/half-point distractor)
        for pScaled in 20...480 {
            let equalChance = Double(pScaled) / 10.0 // 2.0 ... 48.0 in 0.1 steps
            let remainder = 100.0 - 2.0 * equalChance
            if remainder < 1.0 { continue }

            // 3-seat: [equal, equal, rest] and [rest, equal, equal]
            let threeA = ShowdownRules14919.displayedChances([equalChance, equalChance, remainder], cardsRemain: true)
            XCTAssertEqual(threeA[0], threeA[1], "3-seat pair split for \(equalChance): \(threeA)")
            let threeB = ShowdownRules14919.displayedChances([remainder, equalChance, equalChance], cardsRemain: true)
            XCTAssertEqual(threeB[1], threeB[2], "3-seat pair (trailing) split for \(equalChance): \(threeB)")
            tested += 2

            // 4-seat tables across multiple remainder splits (including .5 half-point remainders)
            for frac in stride(from: 0.05, through: 0.90, by: 0.15) {
                let s3 = ((remainder * frac) * 20.0).rounded() / 20.0
                let s4 = remainder - s3
                guard s3 >= 0.5, s4 >= 0.5 else { continue }
                let interleaved = ShowdownRules14919.displayedChances(
                    [equalChance, s3, equalChance, s4],
                    cardsRemain: true
                )
                XCTAssertEqual(
                    interleaved[0], interleaved[2],
                    "4-seat pair split for [\(equalChance), \(s3), \(equalChance), \(s4)]: \(interleaved)"
                )
                tested += 1
            }

            // 4-seat triple equal: [equal, equal, equal, tail]
            let tripleTail = 100.0 - 3.0 * equalChance
            if tripleTail >= 0.5 {
                let triple = ShowdownRules14919.displayedChances(
                    [equalChance, equalChance, equalChance, tripleTail],
                    cardsRemain: true
                )
                XCTAssertEqual(triple[0], triple[1], "4-seat triple split 0/1: \(triple)")
                XCTAssertEqual(triple[1], triple[2], "4-seat triple split 1/2: \(triple)")
                tested += 1
            }
        }
        XCTAssertGreaterThanOrEqual(tested, 3000)
    }

    // MARK: - ViewModel + 390pt UI Renders

    #if os(iOS)
    private func renderExportDir() -> URL? {
        let raw = ProcessInfo.processInfo.environment["EXPORT_15478_CALL284_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_15478_CALL284_DIR"]
        guard let raw, !raw.isEmpty else { return nil }
        let url = URL(fileURLWithPath: raw, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func renderShowdown(
        _ vm: ShowdownViewModel14973,
        fileName: String,
        dynamicType: DynamicTypeSize = .large,
        height: CGFloat
    ) throws -> (image: UIImage, ocr: String, strings: [String]) {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let bounds = CGRect(x: 0, y: 0, width: 390, height: height)
        let view = NavigationStack {
            ShowdownView14973(viewModel: vm)
        }
        .frame(width: 390, height: height, alignment: .top)
        .background(DS.surface)
        .environment(\.colorScheme, .light)
        .environment(\.horizontalSizeClass, .compact)

        let host = hostForMeasurement(view, at: dynamicType)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        host.view.frame = bounds
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 3.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
            _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }

        if let outDir = renderExportDir(), let png = image.pngData() {
            try png.write(to: outDir.appendingPathComponent(fileName))
        }

        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        let ocr = (req.results ?? [])
            .compactMap { $0.topCandidates(1).first?.string }
            .joined(separator: " ")
        let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
        return (image, ocr, strings)
    }

    func testStartingBoardBeforeCard1AndSignedDeltasAtCard1AndCard3RenderCleanlyAt390pt() throws {
        let (defaults, suite) = makeIsolatedDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        var rngState: UInt64 = 17
        let lcg: () -> Double = {
            rngState = (rngState &* 1_664_525 &+ 1_013_904_223) & 0xffff_ffff
            return Double(rngState) / 4_294_967_296.0
        }

        let vm = ShowdownViewModel14973(
            randomSource: lcg,
            winChanceRounds: 4000,
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            initialBank: makeSyntheticBank()
        )
        vm.updateTypedName(at: 0, value: "Maya")
        vm.updateTypedName(at: 1, value: "Devon")
        vm.startRound()

        // 1. Before card 1: board is visible with starting chances, equal seats equal, no signed delta, and no "miss 0".
        XCTAssertTrue(vm.showBoardInPlay)
        let beforeFirst = try vm.seats.indices.map { try XCTUnwrap(vm.displayedChance(forSeat: $0)) }
        let beforeSecond = try vm.seats.indices.map { try XCTUnwrap(vm.displayedSecondChance(forSeat: $0)) }
        XCTAssertEqual(beforeFirst[0], beforeFirst[1], "Equal seats before card 1 must tie in 1st: \(beforeFirst)")
        XCTAssertEqual(beforeSecond[0], beforeSecond[1], "Equal seats before card 1 must tie in 2nd: \(beforeSecond)")
        XCTAssertTrue((99...101).contains(beforeFirst.reduce(0, +)), "1st column sum under Call 292: \(beforeFirst)")
        XCTAssertTrue((99...101).contains(beforeSecond.reduce(0, +)), "2nd column sum under Call 292: \(beforeSecond)")
        for seat in vm.seats.indices {
            XCTAssertNil(vm.chanceDelta(forSeat: seat))
            XCTAssertNil(vm.secondChanceDelta(forSeat: seat))
        }

        let beforeRender = try renderShowdown(vm, fileName: "showdown-call284-before-card1-390.png", height: 1120)
        XCTAssertTrue(beforeRender.ocr.localizedCaseInsensitiveContains("BEFORE CARD 1"), "Missing BEFORE CARD 1 in OCR: \(beforeRender.ocr)")
        XCTAssertFalse(beforeRender.ocr.localizedCaseInsensitiveContains("miss 0"), "Unexpected 'miss 0' before card 1 in OCR: \(beforeRender.ocr)")
        XCTAssertFalse(beforeRender.strings.joined(separator: " ").localizedCaseInsensitiveContains("miss 0"), "Unexpected 'miss 0' in AX before card 1")
        for seat in vm.seats.indices {
            XCTAssertTrue(beforeRender.strings.contains("\(beforeFirst[seat])%"), "Missing starting 1st % \(beforeFirst[seat])% in \(beforeRender.strings)")
            XCTAssertTrue(beforeRender.strings.contains("\(beforeSecond[seat])%"), "Missing starting 2nd % \(beforeSecond[seat])% in \(beforeRender.strings)")
        }
        XCTAssertTrue(try DailyGameAXTreeCall227.drawnEllipsisLines(in: beforeRender.image).isEmpty)

        // Also check AX5 before card 1 omits "miss 0".
        let beforeAX5 = try renderShowdown(vm, fileName: "showdown-call284-before-card1-ax5-390.png", dynamicType: .accessibility5, height: 2200)
        XCTAssertFalse(beforeAX5.strings.joined(separator: " ").localizedCaseInsensitiveContains("miss 0"), "Unexpected 'miss 0' in AX5 before card 1")

        var prevFirst = beforeFirst
        var prevSecond = beforeSecond

        // 2. Cards 1..3: reveal each card, assert signed delta == currentShown - prevShown, render after card 1 and card 3.
        for cardNum in 1...3 {
            if cardNum > 1 {
                vm.advanceAfterReveal()
            }
            let answer = try XCTUnwrap(vm.currentCard?.answer)
            vm.setGuess(max(1, min(99, answer + (cardNum % 2 == 0 ? 18 : 2))), forSeat: 0)
            vm.setGuess(max(1, min(99, answer - 12)), forSeat: 1)
            vm.revealCurrentCard()

            let curFirst = try vm.seats.indices.map { try XCTUnwrap(vm.displayedChance(forSeat: $0)) }
            let curSecond = try vm.seats.indices.map { try XCTUnwrap(vm.displayedSecondChance(forSeat: $0)) }
            for seat in vm.seats.indices {
                XCTAssertEqual(vm.chanceDelta(forSeat: seat), curFirst[seat] - prevFirst[seat], "Card \(cardNum) seat \(seat) 1st delta")
                XCTAssertEqual(vm.secondChanceDelta(forSeat: seat), curSecond[seat] - prevSecond[seat], "Card \(cardNum) seat \(seat) 2nd delta")
            }

            if cardNum == 1 || cardNum == 3 {
                let render = try renderShowdown(
                    vm,
                    fileName: "showdown-call284-after-card\(cardNum)-390.png",
                    height: 980
                )
                XCTAssertTrue(render.ocr.localizedCaseInsensitiveContains("AFTER CARD \(cardNum)"), "Missing AFTER CARD \(cardNum) in OCR: \(render.ocr)")
                XCTAssertTrue(render.ocr.localizedCaseInsensitiveContains("miss "), "Missing 'miss ' after card \(cardNum) in OCR: \(render.ocr)")
                XCTAssertFalse(
                    render.strings.contains { $0.hasPrefix("up ") || $0.hasPrefix("down ") },
                    "Old up/down delta label still rendered: \(render.strings)"
                )
                for seat in vm.seats.indices {
                    let expectedFirstDelta = ShowdownCopy14973.chanceDeltaLabel(curFirst[seat] - prevFirst[seat])
                    let expectedSecondDelta = ShowdownCopy14973.chanceDeltaLabel(curSecond[seat] - prevSecond[seat])
                    let joinedStrings = render.strings.joined(separator: " ")
                    XCTAssertTrue(
                        joinedStrings.contains("\(curFirst[seat])% \(expectedFirstDelta)"),
                        "Missing 1st '\(curFirst[seat])% \(expectedFirstDelta)' on card \(cardNum) in \(render.strings)"
                    )
                    XCTAssertTrue(
                        joinedStrings.contains("\(curSecond[seat])% \(expectedSecondDelta)"),
                        "Missing 2nd '\(curSecond[seat])% \(expectedSecondDelta)' on card \(cardNum) in \(render.strings)"
                    )
                }
                XCTAssertTrue(try DailyGameAXTreeCall227.drawnEllipsisLines(in: render.image).isEmpty)
            }

            prevFirst = curFirst
            prevSecond = curSecond
        }
    }
    #endif
}
