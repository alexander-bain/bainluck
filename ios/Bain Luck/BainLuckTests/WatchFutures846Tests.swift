import SwiftUI
#if canImport(UIKit)
import UIKit
import Vision
#endif
import XCTest
@testable import Bain_Luck

/// #15195 / Decision 846: B (Watch futures complication Look B + detail page Look A, open and settled).
@MainActor
final class WatchFutures846Tests: XCTestCase {
    private let obs = Date(timeIntervalSince1970: 1_794_000_000 - 120)
    private let now = Date(timeIntervalSince1970: 1_794_000_000)

    private func makeOpenMarket() -> WatchFutureDetail12640 {
        WatchFutureDetail12640(
            id: 15195,
            name: "Championship 2027",
            status: "open",
            pricesWithheld: 0,
            leadOutcomeId: 101,
            updatedAt: obs,
            outcomes: [
                WatchFutureOutcome12640(id: 101, name: "Northstars", probability: 0.42, observedAt: obs),
                WatchFutureOutcome12640(id: 102, name: "Harbor City", probability: 0.31, observedAt: obs),
                WatchFutureOutcome12640(id: 103, name: "Redwoods", probability: 0.15, observedAt: obs),
                WatchFutureOutcome12640(id: 104, name: "Coastline", probability: 0.08, observedAt: obs),
            ]
        )
    }

    private func makeSettledMarket() -> WatchFutureDetail12640 {
        WatchFutureDetail12640(
            id: 15195,
            name: "Championship 2027",
            status: "resolved",
            pricesWithheld: 0,
            leadOutcomeId: 101,
            updatedAt: obs,
            outcomes: [
                WatchFutureOutcome12640(id: 101, name: "Northstars", probability: 1.0, isWinner: true, observedAt: obs),
                WatchFutureOutcome12640(id: 102, name: "Harbor City", probability: 0.0, isWinner: false, observedAt: obs),
                WatchFutureOutcome12640(id: 103, name: "Redwoods", probability: 0.0, isWinner: false, observedAt: obs),
                WatchFutureOutcome12640(id: 104, name: "Coastline", probability: 0.0, isWinner: false, observedAt: obs),
            ]
        )
    }

    func testChosenOutcomeBeatsLeaderAcrossComplicationAndDetail() throws {
        let market = makeOpenMarket()

        // Default (no choice) -> leader #101 (Northstars 42%) with runner-ups #102, #103.
        let defaultHero = try XCTUnwrap(market.resolvedOutcome(chosenOutcomeID: nil))
        XCTAssertEqual(defaultHero.id, 101)
        XCTAssertEqual(market.runnerUpOutcomes(excluding: defaultHero.id, limit: 2).map(\.name), ["Harbor City", "Redwoods"])

        // Explicit choice -> Harbor City #102 (31%) with runner-ups Northstars, Redwoods.
        let chosenHero = try XCTUnwrap(market.resolvedOutcome(chosenOutcomeID: 102))
        XCTAssertEqual(chosenHero.id, 102)
        XCTAssertEqual(market.runnerUpOutcomes(excluding: chosenHero.id, limit: 2).map(\.name), ["Northstars", "Redwoods"])

        // Store-equivalent projection from resolvedOutcome + runnerUpOutcomes -> futureSnapshot.
        let chosenRunnerUps = market.runnerUpOutcomes(excluding: chosenHero.id, limit: 2).compactMap { item in
            item.formattedProbability.map {
                WatchFutureComplicationFacts15195.RunnerUp(
                    name: item.name,
                    percent: $0.rounded,
                    subOnePercent: $0.subOne ? true : nil,
                    aboveNinetyNinePercent: $0.aboveNinetyNine ? true : nil
                )
            }
        }
        let snap = try XCTUnwrap(WatchComplicationProjection.futureSnapshot(
            marketID: market.id,
            marketTitle: market.name,
            outcomeName: chosenHero.name,
            probability: try XCTUnwrap(chosenHero.probability),
            observedAt: obs,
            savedAt: now,
            runnerUps: chosenRunnerUps
        ))
        XCTAssertEqual(snap.rectangularReading?.awayName, "Harbor City")
        XCTAssertEqual(snap.rectangularReading?.homePercent, 31)
        XCTAssertEqual(snap.futureFacts?.runnerUps.map(\.name), ["Northstars", "Redwoods"])
        XCTAssertEqual(snap.futureFacts?.runnerUps.map(\.percent), [42, 15])

        #if canImport(UIKit) && canImport(Vision)
        let detailChosen = WatchFutureDetailView15195(
            market: market,
            explicitOutcomeID: 102,
            storedChosenOutcomeID: nil,
            wireOutcomeID: nil,
            now: now,
            caseWidth: 176
        )
        let (_, chosenObs) = try renderFixedView(detailChosen, width: 164)
        let chosenJoined = chosenObs.compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")
        XCTAssertTrue(chosenJoined.contains("Harbor City"), chosenJoined)
        XCTAssertTrue(chosenJoined.contains("31%"), chosenJoined)
        XCTAssertTrue(chosenJoined.contains("Northstars"), chosenJoined)
        #endif
    }

    func testSettledMarketAdmittedAndEmitsSettledComplicationNeverOpenBainLuck() throws {
        let settled = makeSettledMarket()
        XCTAssertTrue(settled.isSettled)
        XCTAssertEqual(settled.winningOutcome?.name, "Northstars")
        XCTAssertTrue(settled.isAdmittedToWatchPins(chosenOutcomeID: nil, wireOutcomeID: nil))

        let wire = [WatchPinWireItem12640(kind: .future, id: settled.id)]
        let ranked = WatchPinsOrdering12640.rank(
            wireItems: wire,
            events: [:],
            futures: [settled.id: settled],
            chosenOutcomes: [:]
        )
        XCTAssertEqual(ranked.map(\.wireItem.id), [settled.id])

        let snap = try XCTUnwrap(WatchComplicationProjection.settledFutureSnapshot(
            marketID: settled.id,
            marketTitle: settled.name,
            winnerName: "Northstars",
            observedAt: obs,
            savedAt: now
        ))
        let reading = try XCTUnwrap(snap.validatedRectangularReading(now: now))
        XCTAssertEqual(reading.kind, .futureSettled)
        XCTAssertEqual(reading.primaryLine(at: now), "Northstars · Won")
        XCTAssertEqual(reading.metadataLine(at: now), "Final result · Settled")
        XCTAssertFalse(reading.accessibilityDescription(at: now).contains("Open Bain Luck"))

        let small = try XCTUnwrap(snap.smallSlotModel(now: now))
        XCTAssertEqual(small.value, "Won")
        XCTAssertNil(small.gaugeShare)
    }

    func testLegacySnapshotWithoutFutureFactsDecodesCleanly() throws {
        let reading = WatchRectangularReading(
            version: 1,
            eventID: 9303,
            kind: .futureForecast,
            homeName: "Championship 2027",
            awayName: "Northstars",
            home: nil,
            away: nil,
            homePercent: 42,
            homeScore: nil,
            awayScore: nil,
            commenceTime: nil,
            stateLabel: "Market",
            observedAt: obs,
            scoreObservedAt: nil
        )
        let snap = WatchComplicationSnapshot(
            eventID: 9303,
            title: "Championship 2027",
            detail: "Northstars 42%",
            observedAt: obs,
            savedAt: now,
            rectangularReading: reading
        )
        let data = try JSONEncoder().encode(snap)
        let decoded = try JSONDecoder().decode(WatchComplicationSnapshot.self, from: data)
        XCTAssertNil(decoded.futureFacts)
        XCTAssertEqual(decoded.validatedRectangularReading(now: now)?.homePercent, 42)
    }

    #if canImport(UIKit) && canImport(Vision)
    private func renderFixedView(
        _ view: some View,
        width: CGFloat,
        height: CGFloat? = nil
    ) throws -> (UIImage, [VNRecognizedTextObservation]) {
        let framed: AnyView = if let height {
            AnyView(
                view
                    .frame(width: width, height: height, alignment: .leading)
                    .padding(6)
                    .background(Color.black)
                    .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.white.opacity(0.22), lineWidth: 1))
                    .environment(\.colorScheme, .dark)
                    .environment(\.widgetRenderingMode, .fullColor)
            )
        } else {
            AnyView(
                view
                    .frame(width: width, alignment: .leading)
                    .padding(8)
                    .background(Color.black)
                    .environment(\.colorScheme, .dark)
            )
        }

        let host = hostForMeasurement(framed, at: .large)
        host.overrideUserInterfaceStyle = .dark
        host.safeAreaRegions = []
        let totalW = width + (height == nil ? 16 : 12)
        let targetH: CGFloat = if let height {
            height + 12
        } else {
            max(host.sizeThatFits(in: CGSize(width: totalW, height: 1200)).height, 44)
        }
        host.view.frame = CGRect(origin: .zero, size: CGSize(width: ceil(totalW), height: ceil(targetH)))

        let window = UIWindow(frame: host.view.frame)
        window.overrideUserInterfaceStyle = .dark
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        let until = Date().addingTimeInterval(0.18)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.015))
        } while Date() < until

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        let img = UIGraphicsImageRenderer(bounds: host.view.bounds, format: fmt).image { ctx in
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        try VNImageRequestHandler(cgImage: XCTUnwrap(img.cgImage), options: [:]).perform([req])
        return (img, req.results ?? [])
    }

    func testBuiltScreens41mmAnd49mmOpenAndSettledRenderWithZeroCutoffOrOverlap() throws {
        let market = makeOpenMarket()
        let settled = makeSettledMarket()

        let openSnap = try XCTUnwrap(WatchComplicationProjection.futureSnapshot(
            marketID: market.id,
            marketTitle: market.name,
            outcomeName: "Northstars",
            probability: 0.42,
            observedAt: obs,
            savedAt: now,
            runnerUps: [
                .init(name: "Harbor City", percent: 31),
                .init(name: "Redwoods", percent: 15),
            ]
        ))
        let settledSnap = try XCTUnwrap(WatchComplicationProjection.settledFutureSnapshot(
            marketID: settled.id,
            marketTitle: settled.name,
            winnerName: "Northstars",
            observedAt: obs,
            savedAt: now
        ))

        let outDirPath = ProcessInfo.processInfo.environment["BAINLUCK_WATCH_15195_RENDER_DIR"]
        if let outDirPath, !outDirPath.isEmpty {
            try FileManager.default.createDirectory(at: URL(fileURLWithPath: outDirPath), withIntermediateDirectories: true)
        }
        func maybeSave(_ filename: String, _ image: UIImage) throws {
            guard let outDirPath, !outDirPath.isEmpty else { return }
            let data = try XCTUnwrap(image.pngData())
            try data.write(to: URL(fileURLWithPath: outDirPath).appendingPathComponent(filename))
        }

        for spec in [(tag: "41mm", compW: CGFloat(150), compH: CGFloat(62), caseW: CGFloat(176)),
                     (tag: "49mm", compW: CGFloat(182), compH: CGFloat(76), caseW: CGFloat(208))] {
            // 1. Complication Look B - Open
            let (openCompImg, openCompObs) = try renderFixedView(
                WatchSavedComplicationContent(snapshot: openSnap, now: now),
                width: spec.compW,
                height: spec.compH
            )
            try maybeSave("built-comp-look-b-\(spec.tag)-open.png", openCompImg)
            let openCompLines = openCompObs.compactMap { $0.topCandidates(1).first?.string }
            let openCompJoined = openCompLines.joined(separator: "\n")
            XCTAssertFalse(openCompLines.contains(where: { $0.contains("…") || $0.contains("...") }), "\(spec.tag) open comp ellipsis: \(openCompJoined)")
            XCTAssertTrue(openCompJoined.contains("42%"), "\(spec.tag) open comp missing 42%: \(openCompJoined)")
            XCTAssertTrue(openCompJoined.contains("Northstars"), "\(spec.tag) open comp missing Northstars: \(openCompJoined)")
            XCTAssertTrue(openCompJoined.contains("Next:"), "\(spec.tag) open comp missing Next: \(openCompJoined)")

            // 2. Complication - Settled
            let (setCompImg, setCompObs) = try renderFixedView(
                WatchSavedComplicationContent(snapshot: settledSnap, now: now),
                width: spec.compW,
                height: spec.compH
            )
            try maybeSave("built-comp-\(spec.tag)-settled.png", setCompImg)
            let setCompLines = setCompObs.compactMap { $0.topCandidates(1).first?.string }
            let setCompJoined = setCompLines.joined(separator: "\n")
            XCTAssertFalse(setCompLines.contains(where: { $0.contains("…") || $0.contains("...") }), "\(spec.tag) settled comp ellipsis: \(setCompJoined)")
            XCTAssertTrue(setCompJoined.contains("Won"), "\(spec.tag) settled comp missing Won: \(setCompJoined)")
            XCTAssertFalse(setCompJoined.contains("Open Bain Luck"), "\(spec.tag) settled comp fell back to launcher")

            // 3. Detail Page Look A - Open
            let detailOpen = WatchFutureDetailView15195(
                market: market,
                explicitOutcomeID: nil,
                storedChosenOutcomeID: nil,
                wireOutcomeID: nil,
                now: now,
                caseWidth: spec.caseW
            )
            let (detailOpenImg, detailOpenObs) = try renderFixedView(detailOpen, width: spec.caseW - 12)
            try maybeSave("built-detail-look-a-\(spec.tag)-open.png", detailOpenImg)
            let detailOpenLines = detailOpenObs.compactMap { $0.topCandidates(1).first?.string }
            let detailOpenJoined = detailOpenLines.joined(separator: "\n")
            XCTAssertFalse(detailOpenLines.contains(where: { $0.contains("…") || $0.contains("...") }), "\(spec.tag) open detail ellipsis: \(detailOpenJoined)")
            XCTAssertTrue(detailOpenJoined.contains("42%"), "\(spec.tag) open detail missing 42%: \(detailOpenJoined)")
            XCTAssertTrue(detailOpenJoined.contains("Harbor City"), "\(spec.tag) open detail missing runner-up: \(detailOpenJoined)")
            // Verify "42%" and "Combined chance" sit cleanly separated in vertical coordinates (bar lives in between).
            if let pctBox = detailOpenObs.first(where: { $0.topCandidates(1).first?.string.contains("42%") == true })?.boundingBox,
               let clockBox = detailOpenObs.first(where: { $0.topCandidates(1).first?.string.contains("Combined") == true })?.boundingBox {
                XCTAssertGreaterThan(pctBox.minY - clockBox.maxY, 0.02, "\(spec.tag) pct too close to clock/bar")
            }

            // 4. Detail Page - Settled
            let detailSettled = WatchFutureDetailView15195(
                market: settled,
                explicitOutcomeID: nil,
                storedChosenOutcomeID: nil,
                wireOutcomeID: nil,
                now: now,
                caseWidth: spec.caseW
            )
            let (detailSetImg, detailSetObs) = try renderFixedView(detailSettled, width: spec.caseW - 12)
            try maybeSave("built-detail-\(spec.tag)-settled.png", detailSetImg)
            let detailSetLines = detailSetObs.compactMap { $0.topCandidates(1).first?.string }
            let detailSetJoined = detailSetLines.joined(separator: "\n")
            XCTAssertFalse(detailSetLines.contains(where: { $0.contains("…") || $0.contains("...") }), "\(spec.tag) settled detail ellipsis: \(detailSetJoined)")
            XCTAssertTrue(detailSetJoined.contains("SETTLED RESULT"), "\(spec.tag) settled detail missing header: \(detailSetJoined)")
            XCTAssertTrue(detailSetJoined.contains("Won"), "\(spec.tag) settled detail missing Won: \(detailSetJoined)")
            XCTAssertTrue(detailSetJoined.contains("Lost"), "\(spec.tag) settled detail missing Lost: \(detailSetJoined)")
        }
    }

    func testLongSingleWordAndMultiWordRunnerUpsRenderCompletePercentagesWithoutMidWordCutsAt41And49mm() throws {
        // 1. Unit contract: wholeWordFutureOutcome never slices a single long word mid-word.
        XCTAssertNil(
            WatchRectangularReading.wholeWordFutureOutcome("Meadowflower", percentText: "16%", limit: 13),
            "12-letter single word must not be sliced mid-word"
        )
        XCTAssertEqual(
            WatchRectangularReading.wholeWordFutureOutcome("Before November", percentText: "16%", limit: 13),
            "Before"
        )
        XCTAssertEqual(
            WatchRectangularReading.wholeWordFutureOutcome("Mountain Valley Ridge", percentText: "16%", limit: 13),
            "Ridge"
        )
        XCTAssertEqual(
            WatchRectangularReading.wholeWordFutureOutcome("Harbor", percentText: "16%", limit: 13),
            "Harbor"
        )

        // 2. Rendered OCR across 41 mm (150x62 pt) and 49 mm (182x76 pt):
        // Two 12-letter single-word runner-ups must fall cleanly to "Next: <first> <pct>"
        // with the entire percentage readable and zero ellipsis.
        let market = makeOpenMarket()
        let twoLongSingleWords = try XCTUnwrap(WatchComplicationProjection.futureSnapshot(
            marketID: market.id,
            marketTitle: market.name,
            outcomeName: "Northstars",
            probability: 0.42,
            observedAt: obs,
            savedAt: now,
            runnerUps: [
                .init(name: "Meadowflower", percent: 16),
                .init(name: "Harborbridge", percent: 11),
            ]
        ))

        // Multi-word long runner-ups should keep whole words and complete percentages without ellipsis.
        let multiWordLong = try XCTUnwrap(WatchComplicationProjection.futureSnapshot(
            marketID: market.id,
            marketTitle: market.name,
            outcomeName: "Northstars",
            probability: 0.42,
            observedAt: obs,
            savedAt: now,
            runnerUps: [
                .init(name: "Mountain Valley Ridge", percent: 24),
                .init(name: "Coastal Harbor Point", percent: 13),
            ]
        ))

        // Extreme single word exceeding even single-item width must omit Next: cleanly instead of clipping percentage.
        let extremeSingleWord = try XCTUnwrap(WatchComplicationProjection.futureSnapshot(
            marketID: market.id,
            marketTitle: market.name,
            outcomeName: "Northstars",
            probability: 0.42,
            observedAt: obs,
            savedAt: now,
            runnerUps: [
                .init(name: "Supercalifragilisticexpialidocious", percent: 19),
            ]
        ))

        for spec in [(tag: "41mm", compW: CGFloat(150), compH: CGFloat(62)),
                     (tag: "49mm", compW: CGFloat(182), compH: CGFloat(76))] {
            let (_, longObs) = try renderFixedView(
                WatchSavedComplicationContent(snapshot: twoLongSingleWords, now: now),
                width: spec.compW,
                height: spec.compH
            )
            let longLines = longObs.compactMap { $0.topCandidates(1).first?.string }
            let longJoined = longLines.joined(separator: "\n")
            XCTAssertFalse(longLines.contains(where: { $0.contains("…") || $0.contains("...") }), "\(spec.tag) long single-word ellipsis: \(longJoined)")
            XCTAssertTrue(longJoined.contains("Next:"), "\(spec.tag) long single-word omitted Next: \(longJoined)")
            XCTAssertTrue(longJoined.contains("Meadowflower"), "\(spec.tag) long single-word sliced word: \(longJoined)")
            XCTAssertTrue(longJoined.contains("16%"), "\(spec.tag) long single-word lost complete 16%: \(longJoined)")

            let (_, multiObs) = try renderFixedView(
                WatchSavedComplicationContent(snapshot: multiWordLong, now: now),
                width: spec.compW,
                height: spec.compH
            )
            let multiLines = multiObs.compactMap { $0.topCandidates(1).first?.string }
            let multiJoined = multiLines.joined(separator: "\n")
            XCTAssertFalse(multiLines.contains(where: { $0.contains("…") || $0.contains("...") }), "\(spec.tag) multi-word ellipsis: \(multiJoined)")
            XCTAssertTrue(multiJoined.contains("Next:"), "\(spec.tag) multi-word omitted Next: \(multiJoined)")
            XCTAssertTrue(multiJoined.contains("24%"), "\(spec.tag) multi-word lost complete 24%: \(multiJoined)")

            let (_, extremeObs) = try renderFixedView(
                WatchSavedComplicationContent(snapshot: extremeSingleWord, now: now),
                width: spec.compW,
                height: spec.compH
            )
            let extremeLines = extremeObs.compactMap { $0.topCandidates(1).first?.string }
            let extremeJoined = extremeLines.joined(separator: "\n")
            XCTAssertFalse(extremeLines.contains(where: { $0.contains("…") || $0.contains("...") }), "\(spec.tag) extreme word ellipsis: \(extremeJoined)")
            XCTAssertFalse(extremeJoined.contains("Next:"), "\(spec.tag) extreme word rendered clipped Next: \(extremeJoined)")
            XCTAssertTrue(extremeJoined.contains("42%"), "\(spec.tag) extreme word lost primary 42%: \(extremeJoined)")
        }
    }
    #endif
}
